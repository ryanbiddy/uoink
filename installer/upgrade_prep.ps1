# The Windows installer runs this script from {tmp} before it puts the new helper
# in {app}.
#
# The old helper must release its port so the new helper can bind it.
# Failure to stop recovery or release the port stops setup before it
# replaces files. See %TEMP%\uoink-upgrade-prep.log for the result.
#
# Silent installs skip the finish page checkbox that starts the new helper.
# When the old helper was answering on 5179 before this script stopped it,
# the script writes -RestartMarker so setup starts the new helper again. It
# also relabels the stop file it caused as an upgrade stop, which the new
# supervisor does not treat as a user's Quit. A stop file that was already
# there before setup started is the user's own Quit and is left alone.
#
# An update runs this after copying the new version beside the old one. It then
# moves python.exe away and runs this again with -SweepOnly, to stop a uoink_mcp.py
# that an AI app started in between.
# When a file cannot be moved, -HoldersOf names the programs that have it open,
# for the message setup shows. It stops nothing.

param([string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Uoink'),
      [string]$RestartMarker = '',
      [switch]$SweepOnly,
      [string]$HoldersOf = '',
      [string]$OutFile = '')

$ErrorActionPreference = 'Continue'
$logPath = Join-Path $env:TEMP 'uoink-upgrade-prep.log'

function Write-PrepLog($message) {
    $line = "{0}  {1}" -f ([DateTime]::Now.ToString('s')), $message
    try { $line | Out-File -FilePath $logPath -Append -Encoding utf8 } catch {}
}

function Test-Port5179Bound {
    # Cheap TCP connect with a tight timeout. Returns $true iff something is
    # listening on 127.0.0.1:5179. We avoid Test-NetConnection because it is
    # 5+ seconds slow when nothing answers and is missing on stripped-down
    # Windows SKUs.
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', 5179, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(250)
        if ($ok) {
            try { $client.EndConnect($iar) | Out-Null; return $true } catch { return $false }
        }
        return $false
    } catch { return $false } finally {
        if ($client) { try { $client.Close() } catch {} }
    }
}

function Wait-PortFree($timeoutSeconds) {
    $deadline = (Get-Date).AddSeconds($timeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-Port5179Bound)) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return -not (Test-Port5179Bound)
}

function Test-UserStopFile($path) {
    # A stop file from the user's Quit, or one that cannot be read, is honored.
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    try {
        $stopBody = [System.IO.File]::ReadAllText($path) | ConvertFrom-Json
        return ($stopBody.reason -ne 'upgrade')
    } catch { return $true }
}

function Stop-InstalledPython($roots) {
    try {
        $procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction Stop
    } catch {
        Write-PrepLog ("Get-CimInstance failed (CIM service down?): {0}" -f $_.Exception.Message)
        $procs = @()
    }
    foreach ($p in $procs) {
        $exe = $p.ExecutablePath
        if (-not $exe) { continue }
        $matched = $false
        foreach ($r in $roots) {
            if ($exe.StartsWith($r.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $matched = $true; break }
        }
        if (-not $matched) { continue }
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            Write-PrepLog ("Stop-Process pid={0} exe={1}" -f $p.ProcessId, $exe)
        } catch {
            Write-PrepLog ("Stop-Process pid={0} failed: {1}" -f $p.ProcessId, $_.Exception.Message)
        }
    }
}

function Get-FileHolderNames($path) {
    # Windows' own Restart Manager answers. Empty when it finds no one.
    $source = @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class UoinkFileHolders {
    [StructLayout(LayoutKind.Sequential)]
    struct UniqueProcess { public int Pid; public System.Runtime.InteropServices.ComTypes.FILETIME Started; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct ProcessInfo {
        public UniqueProcess Process;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string AppName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string ServiceName;
        public int AppType; public uint AppStatus; public uint SessionId;
        [MarshalAs(UnmanagedType.Bool)] public bool Restartable;
    }
    [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)]
    static extern int RmStartSession(out uint session, int flags, StringBuilder key);
    [DllImport("rstrtmgr.dll")] static extern int RmEndSession(uint session);
    [DllImport("rstrtmgr.dll", CharSet = CharSet.Unicode)]
    static extern int RmRegisterResources(uint session, uint files, string[] names,
        uint apps, IntPtr processes, uint services, string[] serviceNames);
    [DllImport("rstrtmgr.dll")]
    static extern int RmGetList(uint session, out uint needed, ref uint count,
        [In, Out] ProcessInfo[] list, ref uint reasons);
    public static string[] Find(string path) {
        var names = new List<string>();
        uint session;
        if (RmStartSession(out session, 0, new StringBuilder(64)) != 0) return names.ToArray();
        try {
            if (RmRegisterResources(session, 1, new[] { path }, 0, IntPtr.Zero, 0, null) != 0) return names.ToArray();
            uint needed, count = 32, reasons = 0;
            var list = new ProcessInfo[count];
            if (RmGetList(session, out needed, ref count, list, ref reasons) != 0) return names.ToArray();
            for (int i = 0; i < count; i++)
                if (!string.IsNullOrEmpty(list[i].AppName) && !names.Contains(list[i].AppName)) names.Add(list[i].AppName);
        } finally { RmEndSession(session); }
        return names.ToArray();
    }
}
'@
    Add-Type -TypeDefinition $source -ErrorAction Stop
    return @([UoinkFileHolders]::Find($path) | Select-Object -First 4)
}

if ($HoldersOf) {
    try {
        $names = (Get-FileHolderNames $HoldersOf) -join ' and '
        [System.IO.File]::WriteAllText($OutFile, $names, (New-Object System.Text.UTF8Encoding $false))
        Write-PrepLog ("could not move {0} -- held by: {1}" -f $HoldersOf, $names)
        exit 0
    } catch {
        Write-PrepLog ("could not look up who holds {0}: {1}" -f $HoldersOf, $_.Exception.Message)
        exit 1
    }
}

if ($SweepOnly) {
    Write-PrepLog 'python.exe moved away -- stopping any Uoink python started since'
    # Windows still reports the path they were started from.
    Stop-InstalledPython @(Join-Path $InstallDir 'python')
    exit 0
}

$stopPath = Join-Path $env:LOCALAPPDATA 'Uoink\helper-stop.json'
# Read before --stop below writes its own stop file.
$userStopped = Test-UserStopFile $stopPath

# Stop retrying before probing the old helper or replacing installed files.
# Older installs have no supervisor and continue through the existing flow.
$recoveryScript = Join-Path $InstallDir 'uoink_supervisor.py'
if (Test-Path -LiteralPath $recoveryScript) {
    try {
        $ErrorActionPreference = 'Stop'
        & (Join-Path $InstallDir 'python\python.exe') $recoveryScript --stop
        if ($LASTEXITCODE -ne 0) { throw 'Could not pause helper recovery before upgrade.' }
    } catch {
        Write-PrepLog ('Upgrade stopped: could not pause helper recovery. ' + $_.Exception.Message)
        exit 1
    } finally {
        $ErrorActionPreference = 'Continue'
    }
}
Write-PrepLog '==== upgrade prep start ===='
Write-PrepLog ("LOCALAPPDATA={0}" -f $env:LOCALAPPDATA)
$portStart = Test-Port5179Bound
Write-PrepLog ("port 5179 bound at start? {0}" -f $portStart)
# Written before the helper stops: setup also reads it to start the old helper
# again when the update fails, or on its next run if it was ended.
if ($portStart -and $RestartMarker) {
    try {
        [System.IO.File]::WriteAllText($RestartMarker, 'restart')
        Write-PrepLog 'helper was running before the upgrade -- setup will start it again'
    } catch {
        Write-PrepLog ("could not write the restart marker: {0}" -f $_.Exception.Message)
        # A first install has no folder yet and starts its helper anyway.
        if (Test-Path -LiteralPath $InstallDir) { exit 1 }
    }
}

# ---- Step 1: graceful POST /helper/quit ----------------------------------
# Token lives at <install>\token.txt. We try the Uoink path first, then the
# legacy Yoink path so a user who never touched 2.0/2.1 but jumps Yoink ->
# 2.2 still gets a clean handoff.
$tokenCandidates = @(
    (Join-Path $env:LOCALAPPDATA 'Uoink\token.txt'),
    (Join-Path $env:LOCALAPPDATA 'Yoink\token.txt')
)
$token = $null
foreach ($tp in $tokenCandidates) {
    if (Test-Path $tp) {
        try {
            $token = ([System.IO.File]::ReadAllText($tp)).Trim()
            if ($token) {
                Write-PrepLog ("read token from {0}" -f $tp)
                break
            }
        } catch {
            Write-PrepLog ("could not read {0}: {1}" -f $tp, $_.Exception.Message)
        }
    }
}

if ($token) {
    try {
        $headers = @{ 'X-Uoink-Token' = $token; 'Content-Type' = 'application/json' }
        $resp = Invoke-WebRequest -Uri 'http://127.0.0.1:5179/helper/quit' `
            -Method POST -Headers $headers -Body '{}' -UseBasicParsing `
            -TimeoutSec 3 -ErrorAction Stop
        Write-PrepLog ("POST /helper/quit -> HTTP {0}" -f $resp.StatusCode)
    } catch {
        # Expected if no helper is running, or if it shut down so fast the
        # response never came back. Either way: not fatal.
        Write-PrepLog ("POST /helper/quit failed (often benign): {0}" -f $_.Exception.Message)
    }
} else {
    Write-PrepLog 'no token file found -- skipping graceful quit'
}

# ---- Step 2: wait up to 3 seconds for the port to free -------------------
$freed = Wait-PortFree 3
Write-PrepLog ("port 5179 free after graceful wait? {0}" -f $freed)

# ---- Step 3: hard-kill stale python(w).exe under Yoink/Uoink roots --------
# Do this even when the HTTP port is already free: GUI subprocesses such as
# uoink_splash.py can hold pywebview DLLs open without binding 5179, causing
# Inno to abort while replacing site-packages files.
if (-not $freed) {
    Write-PrepLog 'port still bound -- escalating to Stop-Process under Yoink/Uoink roots'
} else {
    Write-PrepLog 'port is free -- still stopping Yoink/Uoink python processes to unlock GUI DLLs'
}
Stop-InstalledPython @(
    $InstallDir,
    (Join-Path $env:LOCALAPPDATA 'Uoink'),
    (Join-Path $env:LOCALAPPDATA 'Yoink')
)
$freedAfterKill = Wait-PortFree 2
Write-PrepLog ("port 5179 free after Stop-Process wait? {0}" -f $freedAfterKill)
if (-not $freedAfterKill) {
    Write-PrepLog 'Upgrade stopped: port 5179 is still in use. Close Uoink or restart Windows, then run setup again.'
    exit 1
}

# ---- Step 4: hand the stop back to setup ---------------------------------
# The stop file now on disk was written for this upgrade, by --stop or by the
# old helper's /helper/quit. Relabel it so a later login start is not held
# back. BOM-less UTF-8, because the supervisor reads it with Python's json.
if ((-not $userStopped) -and (Test-Path -LiteralPath $stopPath)) {
    try {
        $stopJson = '{{"requested_at": "{0}", "reason": "upgrade"}}' -f ((Get-Date).ToUniversalTime().ToString('s') + '+00:00')
        [System.IO.File]::WriteAllText($stopPath, $stopJson, (New-Object System.Text.UTF8Encoding $false))
        Write-PrepLog 'marked helper-stop.json as an upgrade stop'
    } catch {
        Write-PrepLog ("could not mark helper-stop.json as an upgrade stop: {0}" -f $_.Exception.Message)
    }
}

Write-PrepLog '==== upgrade prep done ===='
exit 0

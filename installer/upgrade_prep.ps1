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
# An update runs this after copying the new version beside the old one, and again
# with -SweepOnly once python.exe is moved away, to stop a uoink_mcp.py that an AI
# app started in between. Setup can be ended while this script still runs, so it
# holds -StopLock and stops nothing unless -Record still names this update.
# In an update, -RestartMarker is written just before the first stop and setup keeps
# it until the helper answers again.
# -HoldersOf and -InstalledNames only answer a question.

param([string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Uoink'),
      [string]$RestartMarker = '',
      [string]$StopLock = '',
      [string]$Record = '',
      [string]$UpdateId = '',
      [switch]$SweepOnly,
      [string]$HoldersOf = '',
      [string]$InstalledNames = '',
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
    # Returns how many matching programs it found.
    $found = 0
    try {
        $procs = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction Stop
    } catch {
        Write-PrepLog ("Get-CimInstance failed (CIM service down?): {0}" -f $_.Exception.Message)
        $procs = Get-Process -Name python, pythonw -ErrorAction SilentlyContinue |
            Select-Object @{n='ExecutablePath'; e={$_.Path}}, @{n='ProcessId'; e={$_.Id}}
    }
    foreach ($p in $procs) {
        $exe = $p.ExecutablePath
        if (-not $exe) { continue }
        $matched = $false
        foreach ($r in $roots) {
            if ($exe.StartsWith($r.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)) { $matched = $true; break }
        }
        if (-not $matched) { continue }
        $found += 1
        try {
            Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
            Write-PrepLog ("Stop-Process pid={0} exe={1}" -f $p.ProcessId, $exe)
        } catch {
            Write-PrepLog ("Stop-Process pid={0} failed: {1}" -f $p.ProcessId, $_.Exception.Message)
        }
    }
    return $found
}

function Write-CheckedList($path, $lines) {
    # The last line proves to setup that the list is whole.
    $body = ($lines | ForEach-Object { $_ + "`r`n" }) -join ''
    $bytes = (New-Object System.Text.UTF8Encoding $false).GetBytes($body)
    $hash = [BitConverter]::ToString([System.Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-', '').ToLowerInvariant()
    [System.IO.File]::WriteAllText($path, $body + 'end ' + $hash + "`r`n", (New-Object System.Text.UTF8Encoding $false))
}

function Get-FileHolderNames($path) {
    # Windows' own Restart Manager answers. Empty when it finds no one else: setup
    # stops what runs from Uoink's own Python.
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
    public static string[] Find(string path, string ownFolder) {
        var names = new List<string>();
        uint session;
        if (RmStartSession(out session, 0, new StringBuilder(64)) != 0) return names.ToArray();
        try {
            if (RmRegisterResources(session, 1, new[] { path }, 0, IntPtr.Zero, 0, null) != 0) return names.ToArray();
            uint needed, count = 32, reasons = 0;
            var list = new ProcessInfo[count];
            if (RmGetList(session, out needed, ref count, list, ref reasons) != 0) return names.ToArray();
            for (int i = 0; i < count; i++) {
                string program = "";
                try { program = System.Diagnostics.Process.GetProcessById(list[i].Process.Pid).MainModule.FileName; } catch { }
                if (program.StartsWith(ownFolder, StringComparison.OrdinalIgnoreCase)) continue;
                if (!string.IsNullOrEmpty(list[i].AppName) && !names.Contains(list[i].AppName)) names.Add(list[i].AppName);
            }
        } finally { RmEndSession(session); }
        return names.ToArray();
    }
}
'@
    if (-not ('UoinkFileHolders' -as [type])) { Add-Type -TypeDefinition $source -ErrorAction Stop }
    return @([UoinkFileHolders]::Find($path, (Join-Path $InstallDir 'python') + '\') | Select-Object -First 4)
}

function Get-InstalledNames {
    # Inno's uninstall log names every file each setup run installed. Only the last
    # run counts: it is the installed version. The log is a 448-byte header, then
    # blocks (size, ~size, crc32, data), then records (type, extra, size, data).
    $source = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
public static class UoinkInstallLog {
    static uint[] table;
    static uint Crc(byte[] data, int count) {
        if (table == null) {
            table = new uint[256];
            for (uint n = 0; n < 256; n++) {
                uint c = n;
                for (int k = 0; k < 8; k++) c = (c & 1) != 0 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
                table[n] = c;
            }
        }
        uint crc = 0xFFFFFFFFu;
        for (int i = 0; i < count; i++) crc = table[(crc ^ data[i]) & 0xFF] ^ (crc >> 8);
        return ~crc;
    }
    static void Need(bool good) { if (!good) throw new InvalidDataException("damaged uninstall log"); }
    static string First(byte[] d) {
        if (d.Length < 1) return "";
        if (d[0] == 0xFE) {
            Need(d.Length >= 5);
            int n = BitConverter.ToInt32(d, 1);
            Need(n > -200000 && n < 200000 && 5 + Math.Abs(n) <= d.Length);
            return n < 0 ? Encoding.Unicode.GetString(d, 5, -n) : Encoding.Default.GetString(d, 5, n);
        }
        if (d[0] < 0xFD) { Need(1 + d[0] <= d.Length); return Encoding.Default.GetString(d, 1, d[0]); }
        return "";
    }
    public static bool IsFor(string path, string appId) {
        using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) {
            var head = new byte[192];
            return file.Read(head, 0, 192) == 192 && Encoding.ASCII.GetString(head, 64, 128).TrimEnd('\0') == appId;
        }
    }
    public static void Read(string path, string root, HashSet<string> names) {
        using (var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite, 1 << 20))
        using (var reader = new BinaryReader(file)) {
            byte[] head = reader.ReadBytes(448);
            Need(head.Length == 448);
            Need(BitConverter.ToUInt32(head, 444) == Crc(head, 444));
            int records = BitConverter.ToInt32(head, 324);
            uint end = BitConverter.ToUInt32(head, 328);
            Need(end == file.Length);
            var last = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var pending = new MemoryStream();
            var block = new byte[65536];
            byte[] rest = new byte[0];
            int seen = 0;
            while (file.Position < end) {
                int size = reader.ReadInt32(), inverse = reader.ReadInt32();
                uint crc = reader.ReadUInt32();
                Need(size == ~inverse && size > 0 && size <= block.Length && reader.Read(block, 0, size) == size && Crc(block, size) == crc);
                var data = new byte[rest.Length + size];
                Buffer.BlockCopy(rest, 0, data, 0, rest.Length);
                Buffer.BlockCopy(block, 0, data, rest.Length, size);
                int at = 0;
                while (data.Length - at >= 10) {
                    int kind = BitConverter.ToUInt16(data, at), length = BitConverter.ToInt32(data, at + 6);
                    Need(length >= 0 && length < 1 << 28);
                    if (data.Length - at - 10 < length) break;
                    seen++;
                    if (kind == 0x10) last.Clear();
                    if (kind == 0x82) {
                        var body = new byte[length];
                        Buffer.BlockCopy(data, at + 10, body, 0, length);
                        string name = First(body);
                        // An update installed its files through the staging folder.
                        if (name.StartsWith(root + ".new-version\\", StringComparison.OrdinalIgnoreCase)) last.Add(name.Substring(root.Length + 13));
                        else if (name.StartsWith(root, StringComparison.OrdinalIgnoreCase)) last.Add(name.Substring(root.Length));
                    }
                    at += 10 + length;
                }
                rest = new byte[data.Length - at];
                Buffer.BlockCopy(data, at, rest, 0, rest.Length);
            }
            Need(rest.Length == 0 && seen == records);
            names.UnionWith(last);
        }
    }
}
'@
    Add-Type -TypeDefinition $source -ErrorAction Stop
    $names = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    $root = (Get-Item -LiteralPath $InstallDir).FullName.TrimEnd('\') + '\'
    $logs = @()
    # Of several logs, only the newest is about the installed version.
    foreach ($log in Get-ChildItem -LiteralPath $InstallDir -Filter 'unins???.dat' -File | Sort-Object LastWriteTimeUtc -Descending) {
        if (-not [UoinkInstallLog]::IsFor($log.FullName, $InstalledNames)) { continue }
        if (-not $logs) {
            # A damaged log proves nothing: then no file counts as setup's. It still moves away.
            try { [UoinkInstallLog]::Read($log.FullName, $root, $names) } catch {
                Write-PrepLog ("{0}: {1}" -f $log.Name, $_.Exception.Message)
            }
        }
        $logs += '*' + $log.Name
    }
    # "*" marks the logs themselves.
    return @($logs) + @($names | Sort-Object)
}

if ($InstalledNames) {
    try {
        $lines = Get-InstalledNames
        Write-CheckedList $OutFile $lines
        Write-PrepLog ("Inno's log names {0} installed files" -f $lines.Count)
        exit 0
    } catch {
        Write-PrepLog ("could not read Inno's log: {0}" -f $_.Exception.Message)
        exit 1
    }
}

if ($HoldersOf) {
    # -HoldersOf is a file with one path per line. Answers with the first path that a
    # program other than Uoink's own has open, and who that is.
    try {
        $answer = ''
        foreach ($path in ([System.IO.File]::ReadAllLines($HoldersOf) | Where-Object { $_ } | Select-Object -First 40)) {
            $names = (Get-FileHolderNames $path) -join ' and '
            if ($names) { $answer = $path + "`r`n" + $names; break }
        }
        [System.IO.File]::WriteAllText($OutFile, $answer, (New-Object System.Text.UTF8Encoding $false))
        Write-PrepLog ("files that cannot be moved are held by: {0}" -f $answer)
        exit 0
    } catch {
        Write-PrepLog ("could not look up who holds a file: {0}" -f $_.Exception.Message)
        exit 1
    }
}

if ($StopLock) {
    $held = $null
    for ($i = 0; $i -lt 60 -and -not $held; $i++) {
        try { $held = [System.IO.File]::Open($StopLock, 'OpenOrCreate', 'ReadWrite', 'None') } catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $held) { Write-PrepLog 'another setup is stopping or restoring Uoink'; exit 1 }
    # Setup renames the record before it starts the old helper again.
    try { $mine = [System.IO.File]::ReadAllLines($Record) -contains ('id=' + $UpdateId) } catch { $mine = $false }
    if (-not $mine) { Write-PrepLog 'this update is over -- stopping nothing'; exit 1 }
}

if ($SweepOnly) {
    Write-PrepLog 'python.exe moved away -- stopping any Uoink python started since'
    # Windows still reports the path they were started from.
    for ($i = 0; $i -lt 20; $i++) {
        if (-not (Stop-InstalledPython @(Join-Path $InstallDir 'python'))) { exit 0 }
        Start-Sleep -Milliseconds 250
    }
    Write-PrepLog 'a Uoink python would not stop'
    exit 1
}

$stopPath = Join-Path $env:LOCALAPPDATA 'Uoink\helper-stop.json'
# Read before --stop below writes its own stop file.
$userStopped = Test-UserStopFile $stopPath

# Stop retrying before probing the old helper or replacing installed files.
# Older installs have no supervisor and continue through the existing flow.
$recoveryScript = Join-Path $InstallDir 'uoink_supervisor.py'
$python = Join-Path $InstallDir 'python\python.exe'
if ($StopLock) {
    # A busy helper can miss one quick look.
    for ($i = 0; $i -lt 3; $i++) {
        if (Test-Port5179Bound) {
            try { [System.IO.File]::WriteAllText($RestartMarker, 'restart') } catch {
                Write-PrepLog ("Upgrade stopped: could not write the restart marker: {0}" -f $_.Exception.Message)
                exit 1
            }
            break
        }
    }
}
if ((Test-Path -LiteralPath $recoveryScript) -and -not (Test-Path -LiteralPath $python)) {
    # A security program can have removed it. Ask the way --stop does.
    Write-PrepLog 'python.exe is missing -- writing the stop file directly'
    try { [System.IO.File]::WriteAllText($stopPath, '{"reason": "upgrade"}') } catch {}
} elseif (Test-Path -LiteralPath $recoveryScript) {
    try {
        $ErrorActionPreference = 'Stop'
        & $python $recoveryScript --stop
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
[void](Stop-InstalledPython @(
    $InstallDir,
    (Join-Path $env:LOCALAPPDATA 'Uoink'),
    (Join-Path $env:LOCALAPPDATA 'Yoink')
))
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
if ($portStart -and $RestartMarker -and -not $StopLock) {
    try {
        [System.IO.File]::WriteAllText($RestartMarker, 'restart')
        Write-PrepLog 'helper was running before the upgrade -- setup will start it again'
    } catch {
        Write-PrepLog ("could not write the restart marker: {0}" -f $_.Exception.Message)
    }
}

Write-PrepLog '==== upgrade prep done ===='
exit 0

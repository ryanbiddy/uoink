param(
    [Parameter(Mandatory = $true)]
    [string]$ExpectedVersion,

    [int]$TimeoutSeconds = 25,

    [switch]$ProbeHealth
)

$ErrorActionPreference = 'Continue'
$logPath = Join-Path $env:TEMP 'uoink-install-verify.log'

function Write-VerifyLog($message) {
    $line = "{0}  {1}" -f ([DateTime]::Now.ToString('s')), $message
    try { $line | Out-File -FilePath $logPath -Append -Encoding utf8 } catch {}
}

Write-VerifyLog '==== install verification start ===='
Write-VerifyLog ("expected version={0}" -f $ExpectedVersion)

$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$versionFile = Join-Path $appDir 'VERSION'
try {
    $fileVersion = ([System.IO.File]::ReadAllText($versionFile)).Trim()
    Write-VerifyLog ("VERSION file={0}" -f $fileVersion)
    if ($fileVersion -ne $ExpectedVersion) {
        Write-VerifyLog ("VERSION mismatch: expected {0}, got {1}" -f $ExpectedVersion, $fileVersion)
        exit 20
    }
} catch {
    Write-VerifyLog ("could not read VERSION file: {0}" -f $_.Exception.Message)
    exit 21
}

# Bundle-presence guard. The v3.2.1 break shipped because new top-level modules
# reached build.ps1 staging but never made it into uoink.iss [Files]. This
# asserts the files that have bitten us (or would) are actually in {app}.
$requiredFiles = @(
    'uoink_supervisor.py',
    'scripts\install-watchdog.ps1',
    'cli\uoink.cmd',
    'cli\uoink',
    'uoink_cli.py',
    'uoink_connect.py',
    'agent_config_writer.py',
    'uoink_agent_runtime.py',
    'source_manifest.py',
    'source_availability.py',
    'transcript_backfill.py',
    'transcript_review.py',
    'library_remember.py',
    'openapi_bridge.py',
    'reddit_extractor.py',
    'hn_extractor.py',
    'x_extractor.py',
    'x_article_extractor.py',
    'x_fulltext.py',
    'x_text_repair.py',
    'page_dom_capture.py',
    'list_imports.py',
    'show_capture.py',
    'timed_cues.py',
    'moments.py',
    'capture_queue.py',
    'shelf_router.py',
    'library_lookup.py',
    'library_pack.py',
    'local_embed.py',
    'research.py',
    'research_verify.py',
    'research_report.py',
    'notes.py',
    'images.py',
    'taste_scoring.py',
    'suggestions.py',
    'asr_worker.py',
    'asr_models.py',
    'uoink_store.py',
    # 3.18: every other top-level module, so the list matches build.ps1,
    # uoink.iss and scripts\mac\payload.json (tests\test_installer_files_complete.py).
    '_platform.py',
    'article_extractor.py',
    'channels.py',
    'claims.py',
    'clips.py',
    'corpus_contract.py',
    'corpus_intelligence.py',
    'corpus_provider.py',
    'discovery_scrapecreators.py',
    'engagement_contract.py',
    'youtube_metadata.py',
    'index.py',
    'library_analysis.py',
    'library_briefs.py',
    'library_cards.py',
    'library_faithfulness.py',
    'library_media.py',
    'caption_repair.py',
    'library_mirror.py',
    'library_mirror_vault_io.py',
    'library_prompts.py',
    'library_resources.py',
    'library_work.py',
    'media_handoff.py',
    'memory_layer.py',
    'migrate_install.py',
    'mobile_playlists.py',
    'page_extractor.py',
    'podcasts.py',
    'provenance.py',
    'research_playbooks.py',
    'scripts.py',
    'server.py',
    'source_subscriptions.py',
    'suite_service.py',
    'uoink_dashboard.py',
    'uoink_install_isolation.py',
    'uoink_mcp.py',
    'uoink_mcp_tools.py',
    'uoink_processes.py',
    'uoink_reliability.py',
    'uoink_splash.py',
    'uoink_tray.py',
    'uoink_usage.py',
    'uoink_setup_status.py',
    'uoink_client_apps.py',
    'usage_meter.py',
    'voice_dna.py',
    'whisper_runner.py',
    'workspaces.py',
    'writer_peer.py',
    'writing_studio.py',
    'yoink_mcp.py',
    'yt_extract.py',
    'uoink_browser.py',
    'extension\store-config.json',
    'defaults\style_anchors.json',
    # 3.21: the newest migrations. tests\test_release_payload_321.py requires
    # the install receipt's CURRENT_SCHEMA_TARGET migration to be named here.
    'migrations\0045_sponsor_reads.sql',
    'migrations\0046_connected_library.sql',
    # 3.16.1: yt-dlp's JavaScript runtime for YouTube.
    'bin\deno.exe',
    # 3.12: the bundled transcription model (scripts\whisper_model_pin.json).
    'models\whisper-bundled\base\model.bin',
    'models\whisper-bundled\base\uoink-model.json',
    # 3.18: the bundled text-embedding model (scripts\embed_model_pin.json).
    'models\embed-bundled\potion-base-8m\model.safetensors',
    'models\embed-bundled\potion-base-8m\tokenizer.json',
    'models\embed-bundled\potion-base-8m\uoink-model.json'
)
foreach ($rf in $requiredFiles) {
    $rfPath = Join-Path $appDir $rf
    if (-not (Test-Path -LiteralPath $rfPath -PathType Leaf)) {
        Write-VerifyLog ("MISSING bundled file: {0}" -f $rf)
        exit 23
    }
}
Write-VerifyLog ("bundled files present: {0}" -f ($requiredFiles -join ', '))

# Check the files directly. The build checks imports and the tests compare these
# lists with the source folders, including files a damaged install cannot name.
$coreModules = @(
    'capture_options.py',
    'channel_history.py',
    'connected.py',
    'connected_store.py',
    'connected_text.py',
    'doctor.py',
    'local_search.py',
    'research_review.py',
    'script_check.py',
    'search_service.py',
    'sponsor_reads.py',
    'storage.py',
    'study_cli.py',
    'workbench.py',
    'x_embed.py',
    'x_evidence.py'
)
$dashboardFiles = @(
    'channel-history.js',
    'connected-library.js',
    'evidence.js',
    'index.html',
    'offline.js',
    'phone.css',
    'phone.html',
    'phone.js',
    'qrcode.js',
    'workbench.css',
    'workbench.js'
)
$payloadFiles = @('uoink_core\__init__.py')
$payloadFiles += $coreModules | ForEach-Object { 'uoink_core\' + $_ }
$payloadFiles += $dashboardFiles | ForEach-Object { 'assets\dashboard\' + $_ }
$missingPayload = $false
foreach ($file in $payloadFiles) {
    if (-not (Test-Path -LiteralPath (Join-Path $appDir $file) -PathType Leaf)) {
        Write-VerifyLog ("MISSING payload file: {0}" -f $file)
        $missingPayload = $true
    }
}
if ($missingPayload) { exit 25 }
Write-VerifyLog ("payload references present: {0} uoink_core modules, {1} dashboard files" -f $coreModules.Count, $dashboardFiles.Count)

# deno.exe must also run. yt-dlp uses it to solve YouTube's player challenges.
try {
    $denoOut = & (Join-Path $appDir 'bin\deno.exe') --version 2>$null
    if ($LASTEXITCODE -ne 0 -or -not ($denoOut -match '^deno \d')) {
        Write-VerifyLog ("deno --version failed: exit={0}" -f $LASTEXITCODE)
        exit 24
    }
    Write-VerifyLog ("deno ok: {0}" -f (@($denoOut)[0]))
} catch {
    Write-VerifyLog ("deno --version could not run: {0}" -f $_.Exception.Message)
    exit 24
}

if (-not $ProbeHealth) {
    Write-VerifyLog 'files-only install verification OK; live health probe skipped'
    exit 0
}

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$lastError = $null
while ((Get-Date) -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri 'http://127.0.0.1:5179/health' -TimeoutSec 2
        $json = $health | ConvertTo-Json -Depth 6 -Compress
        Write-VerifyLog ("health={0}" -f $json)
        if ($health.ok -eq $true -and [string]$health.version -eq $ExpectedVersion) {
            Write-VerifyLog 'install verification OK'
            exit 0
        }
        $lastError = "expected version $ExpectedVersion, got $($health.version)"
    } catch {
        $lastError = $_.Exception.Message
        Write-VerifyLog ("health probe failed: {0}" -f $lastError)
    }
    Start-Sleep -Milliseconds 750
}

Write-VerifyLog ("install verification FAILED: {0}" -f $lastError)
exit 22

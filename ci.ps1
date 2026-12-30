# Windows x64, PowerShell 7. No publishing, no development workspace discovery.
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
$oldTarget = $env:CARGO_TARGET_DIR
$oldLocal = $env:LOCALAPPDATA
$oldHistoryExe = $env:FLOWDECK_HISTORY_EXE
try {
    if (!$oldTarget) {
        $env:CARGO_TARGET_DIR = Join-Path $PSScriptRoot 'target'
    }
    $env:LOCALAPPDATA = Join-Path $env:CARGO_TARGET_DIR ('profile-' + [guid]::NewGuid())
    New-Item -Type Directory -Path $env:LOCALAPPDATA | Out-Null
    python -I -B -c "import PIL, tkinter, docx, lxml; print(PIL.__version__, tkinter.TkVersion, docx.__version__, lxml.__version__)"
    if ($LASTEXITCODE) {throw 'Python setup'}
    python -B -X utf8 verify_banner.py
    if ($LASTEXITCODE) {throw 'isolated banner UI Automation'}
    python -B -X utf8 build_editions.py --test
    if ($LASTEXITCODE) {throw 'Setup UI and version selection'}
    # Only numeric fixtures and pre-playback cancellation. No endpoint access.
    python -B -X utf8 verify_audio_isolation.py
    if ($LASTEXITCODE) {throw 'Audio separation fixtures'}
    ./verify.ps1 -Standalone -Offline:$Offline
    cargo fmt --manifest-path audio/Cargo.toml -- --check
    if($LASTEXITCODE){throw 'Recording helper format'}
    if(!$Offline){
        cargo fetch --manifest-path audio/Cargo.toml --locked --target x86_64-pc-windows-msvc
        if($LASTEXITCODE){throw 'Recording helper dependencies'}
    }
    cargo test --manifest-path audio/Cargo.toml --release --locked --offline
    if($LASTEXITCODE){throw 'Recording helper tests'}
    $bin = Join-Path $env:CARGO_TARGET_DIR 'release/flowdeck-abc.exe'
    python -B -X utf8 build_editions.py --test --tree-worker $bin
    if($LASTEXITCODE){throw 'Native folder preview'}
    $out = Join-Path $env:CARGO_TARGET_DIR 'packages'
    $checksumFile = Join-Path $out 'SHA256SUMS.txt'
    if (Test-Path -LiteralPath $checksumFile) {
        Remove-Item -LiteralPath $checksumFile
    }
    python -B -X utf8 package.py --exe $bin --output $out
    if ($LASTEXITCODE) {throw 'package'}
    $trayHost = [IO.File]::ReadAllText((Join-Path $env:CARGO_TARGET_DIR 'flowdeck-checks/tray-host.txt')).Trim()
    python -B -X utf8 verify_personal_audio.py --connect "$out/FlowDeck-Connect.zip" --tray-host $trayHost
    if ($LASTEXITCODE) {throw 'Connect tray recording with system Python'}
    $env:FLOWDECK_HISTORY_EXE = $bin
    Push-Location -LiteralPath src
    try {
        # Tk objects left by a previous suite must not be finalized by another suite's worker.
        foreach ($suite in @('test_pages_ui','test_layout_drop','test_portable_ui','test_desktop_ui',
                              'test_vdd','test_rename_ui','test_doctor_ui','test_harness','test_handoff','test_selection',
                              'test_scan_original','test_convert_local.SourceChanges.test_scanned_image_examples_remain_literal',
                              'test_local_translate.Offline.test_literal_dose_denominators',
                              'test_local_translate.Offline.test_chinese_unit_guard',
                              'test_local_translate.Offline.test_measurement_statement',
                              'test_note_import','test_result_note','test_video_record','test_app_audio','test_cell_review',
                              'test_siyuan','test_sharehtml','test_private_history','test_visual_transfer')) {
            Write-Host "Running $suite"
            python -B -X utf8 -X faulthandler -m unittest -v $suite
            if ($LASTEXITCODE) {throw "Failed $suite (exit $LASTEXITCODE)"}
        }
    } finally {Pop-Location}
    $checksums = foreach ($archiveName in 'FlowDeck-Connect.zip', 'FlowDeck-Connect-source.zip') {
        $archivePath = Join-Path $out $archiveName
        $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $archivePath).Hash.ToLowerInvariant()
        "$hash  $archiveName"
    }
    Set-Content -LiteralPath $checksumFile -Value $checksums -Encoding ascii
    $checksums
} finally {
    $env:CARGO_TARGET_DIR = $oldTarget
    $env:LOCALAPPDATA = $oldLocal
    $env:FLOWDECK_HISTORY_EXE = $oldHistoryExe
    Pop-Location
}

# PowerShell 7, Windows x64. Temporarily register Ctrl+Alt+Shift+F6–F11 and F24 for
# conflict/recovery checks. No keystroke injection, screen capture or live clipboard.
param([switch]$Full, [switch]$Offline, [switch]$Standalone)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
$oldEncodedFlags=$env:CARGO_ENCODED_RUSTFLAGS
$oldColumns=$env:FLOWDECK_COLUMNS_SAMPLE
try {
    $workspace = if($Standalone){$PSScriptRoot}else{(Resolve-Path ../..).Path}
    $work = Join-Path $workspace 'work'
    if(!$Standalone -and (Test-Path -LiteralPath "$work/cargo/bin/cargo.exe")) {
        $env:CARGO_HOME = "$work/cargo"
        $env:RUSTUP_HOME = "$work/rustup"
        $env:Path = "$work/cargo/bin;$work/msys/mingw64/bin;" + $env:Path
        $env:CARGO_TARGET_DIR = "$work/abc"
    }
    $target=if($env:CARGO_TARGET_DIR){$env:CARGO_TARGET_DIR}else{'target'}
    $out=Join-Path $target 'flowdeck-checks'
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $opts=@('--release','--locked','-j','8')
    if($Offline){$opts+='--offline'}
    # Rust embeds source locations in diagnostics, including generated Slint
    # code and crate sources. Remap the workspace and external build roots.
    $flags = @()
    if ($oldEncodedFlags) { $flags += $oldEncodedFlags }
    elseif ($env:RUSTFLAGS) { $flags += $env:RUSTFLAGS -split '\s+' }
    foreach ($path in @($env:USERPROFILE,$workspace,$env:CARGO_HOME,$env:RUSTUP_HOME,$target)) {
        if ($path -and [IO.Path]::IsPathRooted($path)) {
            $flags += "--remap-path-prefix=$path=/flowdeck"
            $flags += "--remap-path-prefix=$($path.Replace('\','/'))=/flowdeck"
        }
    }
    $env:CARGO_ENCODED_RUSTFLAGS = $flags -join [char]31
    cargo fmt -- --check
    if($LASTEXITCODE){throw 'format'}
    # Apply static CRT only to the final executable. Applying this globally
    # also changes host proc-macro crates used by Slint.
    $compiler = rustc -vV
    if ($LASTEXITCODE) { throw 'compiler identity' }
    $msvc = $compiler -contains 'host: x86_64-pc-windows-msvc'
    if ($msvc) {
        cargo rustc @opts --bin flowdeck-abc -- -C target-feature=+crt-static
    } else {
        cargo build @opts
    }
    if($LASTEXITCODE){throw 'build'}
    if ($Full -and $env:FLOWDECK_TEST_OCR_SAMPLE -and !$oldColumns) {
        Add-Type -AssemblyName System.Drawing
        $img=[Drawing.Bitmap]::new(1540,510)
        $ctx=[Drawing.Graphics]::FromImage($img)
        $font=[Drawing.Font]::new('Arial',39,[Drawing.GraphicsUnit]::Pixel)
        try {
            $ctx.Clear([Drawing.Color]::White)
            $ctx.TextRenderingHint=[Drawing.Text.TextRenderingHint]::AntiAliasGridFit
            foreach ($i in 0..5) {
                $ctx.DrawString("Left sample number $(100+$i)",$font,[Drawing.Brushes]::Black,60,(45+68*$i))
                $ctx.DrawString("Right column item $(700+$i)",$font,[Drawing.Brushes]::Black,880,(45+68*$i))
            }
            $env:FLOWDECK_COLUMNS_SAMPLE=Join-Path $out 'two-columns.png'
            $img.Save($env:FLOWDECK_COLUMNS_SAMPLE,[Drawing.Imaging.ImageFormat]::Png)
        } finally {
            $font.Dispose()
            $ctx.Dispose()
            $img.Dispose()
        }
    }
    # Cross-process z-order checks need a quiet desktop during the fixture.
    cargo test @opts -- --skip auto_pin::tests::relaunch_and_manual_override
    if($LASTEXITCODE){throw 'test'}
    cargo test @opts -- --exact auto_pin::tests::relaunch_and_manual_override
    if($LASTEXITCODE){throw 'auto pin test'}
    if ($Standalone) {
        # Query Cargo for this exact test build, not an older executable in target.
        $artifacts = cargo test @opts --no-run --message-format=json
        if ($LASTEXITCODE) {throw 'Tray test host build'}
        $trayHosts = @($artifacts | ForEach-Object {
            $entry = ConvertFrom-Json -InputObject $_
            if ($entry.reason -eq 'compiler-artifact' -and $entry.target.name -eq 'flowdeck-abc' -and
                $entry.profile.test -and $entry.executable) { $entry.executable }
        })
        if ($trayHosts.Count -ne 1) {throw 'Expected one tray test host'}
        Set-Content -LiteralPath (Join-Path $out 'tray-host.txt') -Value $trayHosts[0] -Encoding utf8
        $oldPython = $env:FLOWDECK_TEST_CELL_PYTHON
        $oldHost = $env:FLOWDECK_CACHE_TEST_HOST
        try {
            $env:FLOWDECK_TEST_CELL_PYTHON = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
            $env:FLOWDECK_CACHE_TEST_HOST = $null
            cargo test @opts notes::mixed_cache_sessions -- --ignored --exact
            if($LASTEXITCODE){throw 'cross-process cache'}
        } finally {
            $env:FLOWDECK_TEST_CELL_PYTHON = $oldPython
            $env:FLOWDECK_CACHE_TEST_HOST = $oldHost
        }
    }
    $exe=Join-Path $target 'release/flowdeck-abc.exe'
    if ($msvc) {
        $binary = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($exe))
        if ($binary -match '(?i)(?:vcruntime|msvcp)\d+(?:_\d+)?\.dll') {
            throw 'Unexpected Visual C++ runtime dependency in FlowDeck.exe'
        }
        $binary = $null
        Write-Host 'PASS MSVC static CRT check'
    }
    $cases=@('overlay.bmp','picker.bmp','join.bmp','bmp','search','turn','system.bmp')
    if($Full){$cases+=@('idle','history')}
    foreach($case in $cases){
        $file=Join-Path $out "smoke.$case"
        $page=if($case -eq 'system.bmp'){1}else{0}
        & $exe --benchmark $file 144 $page | Out-Host
        if($LASTEXITCODE -or !(Test-Path -LiteralPath $file) -or (Get-Item -LiteralPath $file).Length -eq 0){throw "Failed $case"}
        Write-Host "PASS $case"
    }
    Write-Host "Candidate $exe"
    Write-Host "Results $out"
} finally {
    $env:CARGO_ENCODED_RUSTFLAGS=$oldEncodedFlags
    $env:FLOWDECK_COLUMNS_SAMPLE=$oldColumns
    Pop-Location
}

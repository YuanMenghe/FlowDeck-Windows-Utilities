param([string]$Build = (Join-Path $PSScriptRoot '../target/rich-editor'))
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$sdkVersion = '1.0.3405.78'
$sdkHash = 'D035807B2AABA871E8C014759626F566E96934E6CE6F0587056EE81D5228C373'
$root = (New-Item -ItemType Directory -Force -Path $Build).FullName
$stage = Join-Path $root 'build'
$output = Join-Path $root 'editor'
New-Item -ItemType Directory -Force -Path $stage, $output | Out-Null

$archive = Join-Path $stage "webview2-$sdkVersion.zip"
if (!(Test-Path -LiteralPath $archive)) {
    $package = "microsoft.web.webview2.$sdkVersion.nupkg"
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$sdkVersion/$package"
    Invoke-WebRequest -Uri $url -OutFile "$archive.partial"
    Move-Item -LiteralPath "$archive.partial" -Destination $archive
}
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $sdkHash) {
    throw "WebView2 SDK checksum mismatch. Replace $archive with the verified download."
}
$sdk = Join-Path $stage 'webview2'
[IO.Compression.ZipFile]::ExtractToDirectory($archive, $sdk, $true)

foreach ($name in 'package.json', 'package-lock.json', 'editor.js', 'presets.js') {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $stage
}
npm.cmd --prefix $stage ci --ignore-scripts --no-audit --no-fund
$bundle = Join-Path $stage 'bundle.js'
& "$stage/node_modules/.bin/esbuild.cmd" "$stage/editor.js" --bundle --minify "--outfile=$bundle"
$script = [IO.File]::ReadAllText($bundle).Replace('</script','<\/script')
$page = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'page.html')).Replace('/*BUNDLE*/', $script)
[IO.File]::WriteAllText((Join-Path $output 'page.html'), $page)

$lib = Join-Path $sdk 'lib\net462'
$core = Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'
$forms = Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll'
Copy-Item -LiteralPath $core, $forms, "$sdk\runtimes\win-x64\native\WebView2Loader.dll" -Destination $output
Copy-Item -LiteralPath "$sdk\LICENSE.txt" -Destination "$output\WebView2-LICENSE.txt"
Copy-Item -LiteralPath "$stage\node_modules\dompurify\LICENSE" -Destination "$output\DOMPurify-LICENSE.txt"
Copy-Item -LiteralPath "$stage\node_modules\marked\LICENSE.md" -Destination "$output\Marked-LICENSE.md"

$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$source = Join-Path $PSScriptRoot 'Editor.cs'
$exe = Join-Path $output 'FlowDeckEditor.exe'
& $compiler /nologo /target:winexe /platform:x64 /codepage:65001 /optimize+ "/out:$exe" /r:System.Web.Extensions.dll "/r:$core" "/r:$forms" $source
$output

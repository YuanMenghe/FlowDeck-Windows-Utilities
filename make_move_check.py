"""Create a standalone PowerShell 5.1 check for a trusted portable release."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile


def fixture(module, name="CHECK"):
    # Include the very same synthetic exercises as the builder without importing
    # its dependencies or requiring the development tree on the second PC.
    tree = ast.parse(Path(__file__).with_name(module).read_text("utf8"))
    [code] = [ast.literal_eval(node.value) for node in tree.body
              if isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name]
    if not isinstance(code, str) or "\n'@" in code:
        raise ValueError("Invalid fixture")
    compile(code, module, "exec")
    return code


MIGRATION = r"""
    $move = @'
__WORKER__
'@
    foreach ($mode in 'save','apply','read') {
        $stage = "模拟换机，检查六项设置和隐私隔离 ($mode)"
        Write-Host $stage
        $role = if ($mode -eq 'save') { 'source' } else { 'destination' }
        $profileDir = Join-Path $temp "move-$role"
        if ($mode -ne 'read') { [void](New-Item -ItemType Directory -Path $profileDir) }
        Invoke-FlowDeckFixture $move "$mode $role credentials"
    }
"""

SCRIPT = r"""#requires -Version 5.1
# FlowDeck __EDITION__. Run only with the matching trusted ZIP.
param([switch]$SaveReport)
$ErrorActionPreference = 'Stop'
$expected = '__DIGEST__'
$zip = Join-Path $PSScriptRoot 'FlowDeck-__EDITION__.zip'
$stage = '校验 __EDITION__ 便携包'
$ok = $false
$temp = $null
$stream = $null
$media = @'
__VIDEO__
'@
$documents = @'
__DOCS__
'@
function Invoke-FlowDeckFixture([string]$code, [string]$fixtureArgs='') {
    $sample = Join-Path $temp 'fixture.py'
    [IO.File]::WriteAllText($sample, $code, [Text.UTF8Encoding]::new($false))
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = Join-Path $temp 'runtime\python.exe'
    $info.Arguments = "-I -B -X utf8 fixture.py $fixtureArgs"
    $info.WorkingDirectory = $temp
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardError = $true
    $info.StandardErrorEncoding = [Text.UTF8Encoding]::new($false)
    $info.EnvironmentVariables.Clear()
    foreach ($key in 'SystemRoot','WINDIR','COMSPEC') {
        $info.EnvironmentVariables[$key] = [Environment]::GetEnvironmentVariable($key)
    }
    $info.EnvironmentVariables['PATH'] = Join-Path $env:SystemRoot 'System32'
    foreach ($key in 'TEMP','TMP','LOCALAPPDATA','APPDATA','USERPROFILE') {
        $info.EnvironmentVariables[$key] = $profileDir
    }
    $process = [Diagnostics.Process]::Start($info)
    try {
        $diagnostics = $process.StandardError.ReadToEndAsync()
        if (!$process.WaitForExit(240000)) {
            $process.Kill()
            $process.WaitForExit()
            throw '运行超时'
        }
        if ($process.ExitCode -ne 0) {
            $detail = $diagnostics.GetAwaiter().GetResult().Trim()
            if ($detail) { Write-Host $detail }
            throw '样本验证失败'
        }
    } finally { $process.Dispose() }
}
try {
    Write-Host $stage
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stream = [IO.File]::Open($zip,'Open','Read','Read')
    $sha256 = [Security.Cryptography.SHA256]::Create()
    try {
        $digest = [BitConverter]::ToString($sha256.ComputeHash($stream)).Replace('-','')
    } finally { $sha256.Dispose() }
    if ($digest -ne $expected) {
        throw '版本不匹配或文件损坏'
    }
    $stage = '解压临时副本（需要约 1 GB 可用空间）'
    Write-Host $stage
    $parent = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
    $leaf = 'FlowDeck-check-' + [Guid]::NewGuid().ToString('N')
    $dir = New-Item -ItemType Directory -Path (Join-Path $parent $leaf)
    $temp = $dir.FullName
    [IO.Compression.ZipFile]::ExtractToDirectory($zip, $temp)
    $profileDir = (New-Item -ItemType Directory -Path (Join-Path $temp 'user')).FullName
    $stage = '合成画面和静音双音轨输入，编码并读回 MP4'
    Write-Host $stage
    Invoke-FlowDeckFixture $media
    $stage = '__DOCUMENT_STAGE__'
    Write-Host $stage
    Invoke-FlowDeckFixture $documents
__MIGRATION__
    $ok = $true
} catch {
    Write-Host "未通过：$stage"
    Write-Host $_.Exception.Message
} finally {
    if ($stream) { $stream.Dispose() }
    if ($temp) {
        $actual = (Resolve-Path -LiteralPath $temp).ProviderPath
        if ($actual -ne (Join-Path $parent $leaf) -or
            ((Get-Item -LiteralPath $actual).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw '临时路径已改变，停止清理'
        }
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
if ($SaveReport) {
    $report = [ordered]@{
        edition = '__EDITION__'
        expectedSHA256 = $expected
        windowsBuild = [Environment]::OSVersion.Version.Build
        passed = $ok
        lastStage = $stage
        migrationPassed = ($ok -and __HAS_MOVE__)
    }
    $name = 'MoveCheck-' + [Guid]::NewGuid().ToString('N') + '.json'
    [IO.File]::WriteAllText((Join-Path $PSScriptRoot $name), ($report | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Write-Host "检查结果已保存到 $name"
}
if (!$ok) { exit 1 }
Write-Host "通过。测试文件已清理。__EDITION__ SHA256 $expected"
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compact", action="store_true", help="Generate a check for the Compact ZIP")
    args = parser.parse_args()
    root = args.directory
    edition = "Compact" if args.compact else "Personal"
    package = root / f"FlowDeck-{edition}.zip"
    manifest_path=root/"distribution.json"
    manifest = (json.loads(manifest_path.read_text("utf8"))[edition]
                if not args.compact and manifest_path.exists()
                else json.loads(package.with_suffix(".json").read_text("utf8")))
    with package.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
        with ZipFile(archive) as z:
            audio = 'tools/flowdeck-audio.exe' in z.namelist()
            review = (args.compact and 'src/doctor_ui.py' in z.namelist()
                      and '截图校对 · 英文原图' in z.read('src/doctor_ui.py').decode('utf8'))
    if digest != manifest["sha256"]:
        raise SystemExit(f"Unexpected {edition} digest")
    media=fixture("portable_personal.py")
    if audio:
        media+="""
import app_audio, layout_ui
assert app_audio.HELPER == base/'tools/flowdeck-audio.exe'
assert '录音' in layout_ui.DEFAULT[0]
subprocess.run([app_audio.HELPER,'--probe-self'],check=True,timeout=15)
print('PASS application audio initialization only, no recording')
"""
    migration = ""
    if args.compact:
        documents = """
import sys, subprocess
from pathlib import Path
from PIL import Image
base = Path.cwd()
sys.path.insert(0, str(base/'src'))
import video_record as v
""" + fixture("portable_compact.py", "EXTRA_CHECK")
        document_stage = "OCR、PDF 读回、Word、PowerPoint、Excel 和离线翻译缺省检查"
        if review:
            documents += "\nimport doctor_ui\n" + fixture("portable_compact.py", "REVIEW_CHECK")
            worker = fixture("verify_settings_transfer.py", "WORKER")
            guard = "assert base.parent.parent == Path.cwd().parent"
            if worker.count(guard) != 1:
                raise ValueError("Unexpected profile isolation guard")
            worker = worker.replace(guard, "assert base.parent == Path.cwd()/('move-'+sys.argv[2])")
            migration = MIGRATION.replace("__WORKER__", worker)
            document_stage = "中英文截图校对、PDF 和办公文档读回、可选 CLI 缺失提示"
        filename = "FlowDeck-Compact-MoveCheck.ps1"
    else:
        documents = fixture("portable_offline.py")
        document_stage = "中英双向翻译、Word、PowerPoint、Excel、扫描件 OCR、HTML 和 EPUB"
        filename = "FlowDeck-MoveCheck.ps1"
    script = (SCRIPT.replace("__DIGEST__", digest)
              .replace("__EDITION__", edition)
              .replace("__VIDEO__", media)
              .replace("__DOCS__", documents)
              .replace("__MIGRATION__", migration)
              .replace("__HAS_MOVE__", "$true" if migration else "$false")
              .replace("__DOCUMENT_STAGE__", document_stage))
    with (root / filename).open("x", encoding="utf-8-sig") as out:
        out.write(script)


if __name__ == "__main__":
    main()

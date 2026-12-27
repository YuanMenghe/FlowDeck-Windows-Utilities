param(
    [Parameter(Mandatory=$true)][string]$TestBinary,
    [ValidateRange(1,100)][int]$Rounds=5
)
$ErrorActionPreference='Stop'
$binary=(Resolve-Path -LiteralPath $TestBinary).Path
$dll=Join-Path $env:ProgramFiles 'Microsoft Office\root\vfs\ProgramFilesCommonX64\Microsoft Shared\OFFICE16\RICHED20.DLL'
$signature=Get-AuthenticodeSignature -LiteralPath $dll
if($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation(,|$)'){
    throw 'Valid Microsoft Office x64 RichEdit signature required'
}
foreach($round in 1..$Rounds){
    foreach($case in @('native_selection_preview','rich_selection_preview','office_selection_preview')){
        $start=New-Object System.Diagnostics.ProcessStartInfo
        $start.FileName=$binary
        $start.Arguments="--exact suggest::text::$case"
        if($case -eq 'office_selection_preview'){$start.Arguments+=' --ignored'}
        $start.UseShellExecute=$false
        $start.CreateNoWindow=$true
        $start.EnvironmentVariables['FD_TEST_RICHEDIT']=$dll
        $start.EnvironmentVariables.Remove('FD_TEST_PARENT_EDIT')
        $start.RedirectStandardOutput=$true
        $start.RedirectStandardError=$true
        $p=[System.Diagnostics.Process]::Start($start)
        try{
            $out=$p.StandardOutput.ReadToEndAsync()
            $err=$p.StandardError.ReadToEndAsync()
            if(!$p.WaitForExit(45000)){$p.Kill();throw "Timeout $case at round $round"}
            $log=$out.Result+$err.Result
            if($p.ExitCode -ne 0 -or !$log.Contains("test suggest::text::$case ... ok") -or !$log.Contains('test suggest::text::other_process ... ok')){
                throw "$case round $round failed $($p.ExitCode) $log"
            }
        } finally {$p.Dispose()}
    }
    Write-Output "PASS $round/$Rounds EDIT, RichEdit20W, RichEdit50W, RichEditD2DPT"
}

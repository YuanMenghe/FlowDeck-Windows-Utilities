# Embedded by admin.rs. No external scripts, credentials or user-supplied commands.
$ErrorActionPreference = 'Stop'
$exe = $env:FD_ADMIN_EXE
$op = $env:FD_ADMIN_ACTION
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not [Security.Principal.WindowsPrincipal]::new($user).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator required' }
$sid = $user.User.Value
$name = 'FlowDeck-Login-' + $sid
$marker = 'FlowDeck interactive sign-in v1'
$run = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Software\Microsoft\Windows\CurrentVersion\Run', $true)
$prefs = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Software\FlowDeck')
$old = $prefs.GetValue('AdminMode')
$before = $run.GetValue('FlowDeck')
$command = [string][char]34 + $exe + [char]34
if ($op -notin 'enable','disable','upgrade','downgrade','start','stop') { throw 'Invalid action' }
$previous = switch ($op) {
    'disable' { 'manual|' + $exe }
    'start' { 'manual|' + $exe }
    'stop' { 'login|' + $exe }
    'downgrade' { 'login|' + $exe }
}
if ($old -ne $previous -or ($op -eq 'upgrade' -and $before -ne $command) -or ($op -ne 'upgrade' -and $null -ne $before)) { throw 'Startup settings changed' }
$add = $op -in 'upgrade','start'
$remove = $op -in 'downgrade','stop'
$next = if ($add) { 'login|' + $exe } elseif ($op -in 'enable','stop') { 'manual|' + $exe }
function Set-Preference($key,$entry,$value) {
    if ($null -eq $value) { $key.DeleteValue($entry,$false) } else { $key.SetValue($entry,$value) }
    if ($key.GetValue($entry) -ne $value) { throw 'Registry verification failed' }
}
if ($add -or $remove) {
    $dir = [IO.Path]::Combine([Environment]::GetFolderPath('ProgramFiles'),'FlowDeck')
    if ($exe -ne [IO.Path]::Combine($dir,'FlowDeck.exe')) { throw 'Protected installation required' }
    foreach ($path in $dir,$exe) {
        if ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected link' }
    }
    $service = New-Object -ComObject Schedule.Service
    $service.Connect()
    $root = $service.GetFolder('\')
    function Get-AccountSid([string]$account) {
        if ($account -like 'S-1-*') { return $account }
        return [Security.Principal.NTAccount]::new($account).Translate([Security.Principal.SecurityIdentifier]).Value
    }
    function Get-OwnTask {
        try { $t = $root.GetTask($name) }
        catch { if ($_.Exception.HResult -eq -2147024894) { return $null }; throw }
        $d = $t.Definition
        if ($d.RegistrationInfo.Description -ne $marker -or $d.Actions.Count -ne 1 -or
            $d.Actions.Item(1).Path -ne $exe -or $d.Actions.Item(1).Arguments -or
            $d.Principal.LogonType -ne 3 -or $d.Principal.RunLevel -ne 1 -or
            $d.Triggers.Count -ne 1 -or $d.Triggers.Item(1).Type -ne 9 -or
            (Get-AccountSid $d.Principal.UserId) -ne $sid -or
            (Get-AccountSid $d.Triggers.Item(1).UserId) -ne $sid) { throw 'Foreign task' }
        return $t
    }
    $existing = Get-OwnTask
    if ($remove -ne ($null -ne $existing)) { throw 'Task state changed' }
}
$created = $false
try {
    if ($add) {
        $d = $service.NewTask(0)
        $d.RegistrationInfo.Description = $marker
        $d.Principal.UserId = $sid
        $d.Principal.LogonType = 3
        $d.Principal.RunLevel = 1
        $trigger = $d.Triggers.Create(9)
        $trigger.UserId = $sid
        $action = $d.Actions.Create(0)
        $action.Path = $exe
        $action.WorkingDirectory = $dir
        $d.Settings.ExecutionTimeLimit = 'PT0S'
        $d.Settings.DisallowStartIfOnBatteries = $false
        $d.Settings.StopIfGoingOnBatteries = $false
        $d.Settings.MultipleInstances = 2
        $null = $root.RegisterTaskDefinition($name,$d,2,$sid,$null,3)
        $created = $true
        if (-not (Get-OwnTask).Enabled) { throw 'Registration failed' }
    }
    if ($op -eq 'upgrade') { Set-Preference $run 'FlowDeck' $null }
    if ($op -eq 'downgrade') { Set-Preference $run 'FlowDeck' $command }
    Set-Preference $prefs 'AdminMode' $next
    if ($remove) { $root.DeleteTask($name,0) }
} catch {
    if ($created) { $root.DeleteTask($name,0) }
    Set-Preference $prefs 'AdminMode' $old
    Set-Preference $run 'FlowDeck' $before
    throw
}

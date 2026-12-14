# Registers a Windows scheduled task that runs the watcher every N minutes.
# Usage:  powershell -ExecutionPolicy Bypass -File C:\cinema-alert\install_task.ps1 [-Minutes 3]
# Remove: Unregister-ScheduledTask -TaskName CinemaAlert -Confirm:$false
param([int]$Minutes = 3)

$here    = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
$action  = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$here\watcher.py`"" -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
           -RepetitionInterval (New-TimeSpan -Minutes $Minutes)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
           -StartWhenAvailable -MultipleInstances IgnoreNew `
           -ExecutionTimeLimit (New-TimeSpan -Minutes 5)

Register-ScheduledTask -TaskName "CinemaAlert" -Action $action -Trigger $trigger -Settings $settings `
  -Description "Checks GRV Cineplex and Star Cineplex for ticket releases and emails an alert." -Force | Out-Null
Write-Output "CinemaAlert task installed: runs every $Minutes minutes using $pythonw"

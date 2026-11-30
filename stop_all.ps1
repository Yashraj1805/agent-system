# Stops the adk web and watchdog processes started by start_all.ps1.

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

foreach ($name in @("adk_web", "watchdog", "auto_clock_in", "activity_tracker")) {
    $pidFile = "$ProjectRoot\logs\$name.pid"
    if (Test-Path $pidFile) {
        $procId = Get-Content $pidFile
        try {
            Stop-Process -Id $procId -Force -ErrorAction Stop
            Write-Host "Stopped $name (PID $procId)"
        } catch {
            Write-Host "$name (PID $procId) was not running."
        }
        Remove-Item $pidFile -Force
    } else {
        Write-Host "No PID file for $name - nothing to stop."
    }
}

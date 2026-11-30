# Starts the ADK multi-agent web UI + the resource-usage watchdog.
# Safe to run manually, and this is also the script the Windows Startup
# shortcut points to for auto-start at login.

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

New-Item -ItemType Directory -Force -Path "$ProjectRoot\logs" | Out-Null

if (-not (Test-Path "$ProjectRoot\.env")) {
    Write-Host "WARNING: .env not found. Copy .env.example to .env and fill in ANTHROPIC_API_KEY first." -ForegroundColor Yellow
}

# pip installs the `adk` console script under the user's Python Scripts dir,
# which is often not on PATH - resolve it explicitly rather than assuming.
$adkCmd = Get-Command adk -ErrorAction SilentlyContinue
if ($adkCmd) {
    $adkExe = $adkCmd.Source
} else {
    # USER_BASE is not version-specific on Windows (e.g. ...\Roaming\Python),
    # but USER_SITE is (...\Roaming\Python\Python314\site-packages) - Scripts
    # lives as a sibling of site-packages under that same version folder.
    $userSite = (python -c "import site; print(site.USER_SITE)").Trim()
    $pythonVersionDir = Split-Path -Parent $userSite
    $adkExe = Join-Path $pythonVersionDir "Scripts\adk.exe"
}
if (-not (Test-Path $adkExe)) {
    Write-Host "ERROR: could not find adk.exe (looked at $adkExe). Is google-adk installed?" -ForegroundColor Red
    exit 1
}

Write-Host "Starting adk web (agents: web_task_agent, report_agent, coding_agent) on http://localhost:8000 ..."
$adkProcess = Start-Process -FilePath $adkExe -ArgumentList "web", "agents" `
    -WorkingDirectory $ProjectRoot `
    -RedirectStandardOutput "$ProjectRoot\logs\adk_web.log" `
    -RedirectStandardError "$ProjectRoot\logs\adk_web.err.log" `
    -WindowStyle Hidden -PassThru

Write-Host "Starting supervisor watchdog ..."
$watchdogProcess = Start-Process -FilePath "python" -ArgumentList "supervisor\watchdog.py" `
    -WorkingDirectory $ProjectRoot `
    -RedirectStandardOutput "$ProjectRoot\logs\watchdog.out.log" `
    -RedirectStandardError "$ProjectRoot\logs\watchdog.err.log" `
    -WindowStyle Hidden -PassThru

Write-Host "Scheduling auto clock-in (waits for adk web, then clocks in on the timesheet site) ..."
$autoClockInProcess = Start-Process -FilePath "python" -ArgumentList "auto_clock_in.py" `
    -WorkingDirectory $ProjectRoot `
    -RedirectStandardOutput "$ProjectRoot\logs\auto_clock_in.out.log" `
    -RedirectStandardError "$ProjectRoot\logs\auto_clock_in.err.log" `
    -WindowStyle Hidden -PassThru

Write-Host "Starting activity tracker (logs foreground app/window timeline for today) ..."
$activityTrackerProcess = Start-Process -FilePath "python" -ArgumentList "activity_tracker.py" `
    -WorkingDirectory $ProjectRoot `
    -RedirectStandardOutput "$ProjectRoot\logs\activity_tracker.out.log" `
    -RedirectStandardError "$ProjectRoot\logs\activity_tracker.err.log" `
    -WindowStyle Hidden -PassThru

"$($adkProcess.Id)" | Out-File "$ProjectRoot\logs\adk_web.pid" -Encoding ascii
"$($watchdogProcess.Id)" | Out-File "$ProjectRoot\logs\watchdog.pid" -Encoding ascii
"$($autoClockInProcess.Id)" | Out-File "$ProjectRoot\logs\auto_clock_in.pid" -Encoding ascii
"$($activityTrackerProcess.Id)" | Out-File "$ProjectRoot\logs\activity_tracker.pid" -Encoding ascii

Write-Host "adk web PID: $($adkProcess.Id)  |  watchdog PID: $($watchdogProcess.Id)  |  auto clock-in PID: $($autoClockInProcess.Id)  |  activity tracker PID: $($activityTrackerProcess.Id)"
Write-Host "UI: http://localhost:8000"
Write-Host "To stop everything: .\stop_all.ps1"

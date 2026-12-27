<#
.SYNOPSIS
    Register the nightly Lathe run and the morning review, or remove them.

.DESCRIPTION
    Two Windows scheduled tasks:

      Lathe-Bot      starts the bot shortly before the trading session opens
      Lathe-Review   summarises the closed-trade journal the next morning

    The start time is NOT hardcoded. Task Scheduler fires at a local wall-clock
    time and the session is defined in New York time, so schedule_times.py works
    out the local equivalent from config.yaml. On a machine set to New York that
    is 21:55; anywhere else it is something else, and guessing would leave the
    bot idle through the session it was scheduled for.

    The bot attaches to a MetaTrader 5 terminal that is already running and
    signed in, so the task runs in your own desktop session and uses -NoLogin.
    It cannot prompt for a password: a scheduled task has no keyboard.

.EXAMPLE
    .\schedule_lathe.ps1
    Nightly paper run - decisions logged, no orders sent.

.EXAMPLE
    .\schedule_lathe.ps1 -Mode demo
    Nightly run that sends real orders to the demo account MT5 has open.

.EXAMPLE
    .\schedule_lathe.ps1 -Remove
    Remove both tasks.
#>
param(
    [ValidateSet('paper', 'demo', 'live')] [string] $Mode = 'paper',
    [switch] $Remove,
    [int]    $LeadMinutes = 5,
    [string] $ReviewAt = '06:15',
    [switch] $NoReview
)

$ErrorActionPreference = 'Stop'

$BotTask    = 'Lathe-Bot'
$ReviewTask = 'Lathe-Review'

function Fail($message) {
    Write-Host "[schedule] $message" -ForegroundColor Red
    exit 1
}

function Remove-LatheTask($name) {
    if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $name -Confirm:$false
        Write-Host "[schedule] removed $name" -ForegroundColor Yellow
    } else {
        Write-Host "[schedule] $name was not registered" -ForegroundColor DarkGray
    }
}

if ($Remove) {
    Remove-LatheTask $BotTask
    Remove-LatheTask $ReviewTask
    Write-Host "[schedule] done. Nothing is scheduled now." -ForegroundColor Green
    exit 0
}

# --- where we are ------------------------------------------------------------

$repo = $PSScriptRoot
foreach ($needed in 'run.ps1', 'schedule_times.py', 'config.yaml') {
    if (-not (Test-Path -LiteralPath (Join-Path $repo $needed))) {
        Fail "$needed is not beside this script. Keep schedule_lathe.ps1 in the repository root."
    }
}
try { $null = & python --version 2>&1 } catch { Fail 'python is not on PATH.' }

# --- when, in this machine's time ---------------------------------------------

Push-Location $repo
try {
    $startText = (& python schedule_times.py --lead-minutes $LeadMinutes).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $startText) { Fail 'could not work out the start time.' }
    $explain = & python schedule_times.py --lead-minutes $LeadMinutes --explain
} finally {
    Pop-Location
}

try {
    $startAt  = [datetime]::ParseExact($startText, 'HH:mm', $null)
    $reviewAtTime = [datetime]::ParseExact($ReviewAt, 'HH:mm', $null)
} catch {
    Fail "could not read a time from '$startText' or '$ReviewAt'. Use HH:mm."
}

# --- sending real money unattended is a decision, not a default ----------------

if ($Mode -eq 'live') {
    Write-Host ''
    Write-Host 'This schedules REAL MONEY orders with nobody watching.' -ForegroundColor Red
    Write-Host 'Lathe still refuses to start unless config.yaml allows it, but if' -ForegroundColor Red
    Write-Host 'you have allowed it, this will trade your funded account nightly.' -ForegroundColor Red
    $typed = Read-Host 'Type LIVE to continue, anything else to stop'
    if ($typed -cne 'LIVE') { Fail 'stopped. Nothing was scheduled.' }
}

# --- the tasks ----------------------------------------------------------------

# IgnoreNew is belt and braces: trader.py already refuses a second bot on the
# same state file. This stops Task Scheduler from even trying, so the refusal
# does not show up as a failed task every night.
# Deliberately NOT -StartWhenAvailable. It would start a missed night hours
# late, and a run that drifts into the next trigger gets that night ignored by
# the line above - so one missed session would quietly cost two. A session the
# machine slept through should stay missed.
# -ExecutionTimeLimit matters: without it the default is three days, and this
# loop never exits on its own. Nine hours covers 22:00-06:00 plus the lead.
$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 9) `
    -DontStopOnIdleEnd `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

# The terminal lives in the interactive desktop session, so the task has to run
# as you, not as SYSTEM, and only while you are signed in.
$principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

# Sunday through Thursday: the session opens in the evening New York time and
# runs into the next morning, so Sunday night covers Monday's trading.
$botAction = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$repo\run.ps1`" -Bot -NoLogin -Mode $Mode" `
    -WorkingDirectory $repo

$botTrigger = New-ScheduledTaskTrigger -Weekly `
    -DaysOfWeek Sunday, Monday, Tuesday, Wednesday, Thursday `
    -At $startAt

Register-ScheduledTask -TaskName $BotTask -Action $botAction -Trigger $botTrigger `
    -Settings $settings -Principal $principal `
    -Description "Lathe nightly run ($Mode). Needs MetaTrader 5 running and signed in." `
    -Force | Out-Null
Write-Host "[schedule] $BotTask registered" -ForegroundColor Green

if (-not $NoReview) {
    $journal = Join-Path $repo '..\vault\output\trade_closed.jsonl'
    $report  = Join-Path $repo 'whetstone-reports'
    $reviewAction = New-ScheduledTaskAction `
        -Execute 'powershell.exe' `
        -Argument ("-NoProfile -ExecutionPolicy Bypass -Command " +
                   "`"whetstone review --input '$journal' --out '$report'`"") `
        -WorkingDirectory $repo
    $reviewTrigger = New-ScheduledTaskTrigger -Weekly `
        -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday `
        -At $reviewAtTime
    Register-ScheduledTask -TaskName $ReviewTask -Action $reviewAction -Trigger $reviewTrigger `
        -Settings $settings -Principal $principal `
        -Description 'Lathe morning review of the closed-trade journal.' `
        -Force | Out-Null
    Write-Host "[schedule] $ReviewTask registered" -ForegroundColor Green
}

# --- what was actually set up --------------------------------------------------

Write-Host ''
$explain | ForEach-Object { Write-Host "  $_" }
Write-Host ''
Write-Host "  Mode:      $Mode" -ForegroundColor Cyan
Write-Host "  Bot:       $($startAt.ToString('HH:mm')) local, Sunday to Thursday"
if (-not $NoReview) { Write-Host "  Review:    $ReviewAt local, Monday to Friday" }
Write-Host ''
Write-Host '  The bot does NOT start MetaTrader 5. If the terminal is closed or' -ForegroundColor Yellow
Write-Host '  signed out when the task fires, run.ps1 stops with an error and no' -ForegroundColor Yellow
Write-Host '  trading happens that night.' -ForegroundColor Yellow
Write-Host '  -NoLogin means it uses whichever account the terminal has open.' -ForegroundColor Yellow
Write-Host ''
Write-Host '  Check it:  Get-ScheduledTask -TaskName Lathe-*' -ForegroundColor DarkGray
Write-Host '  Run now:   Start-ScheduledTask -TaskName Lathe-Bot' -ForegroundColor DarkGray
Write-Host '  Remove:    .\schedule_lathe.ps1 -Remove' -ForegroundColor DarkGray

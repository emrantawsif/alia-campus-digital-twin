<#
.SYNOPSIS
    Run the ALIA campus twin headless (fast mode, minimised) for a fixed simulated time and keep its console log.

.DESCRIPTION
    twin_core stops the simulation after -Seconds simulated seconds and writes data/test_report.json
    (KPIs, robots, elevators, energy, the event log). While it runs, the dashboard and API are on
    http://127.0.0.1:<Port>/ (the next free port if that one is taken).

.EXAMPLE
    tools\run_headless.ps1 -Seconds 480 -Scale 30 -Start 2026-06-21T11:40
#>
param(
    [string]$Log = (Join-Path $PSScriptRoot '..\data\logs\headless.log'),
    [string]$Seconds = '480',                  # simulated seconds before twin_core quits
    [string]$Scale = '30',                     # campus clock speed-up
    [string]$Port = '8765',
    [string]$Start = '',                       # campus start time, e.g. 2026-06-21T11:40 (default: 2026-06-21T06:30; 'now' for the current time)
    [string]$Weather = '',                     # story | random | live (real time: -Start/-Scale ignored) | manual:<condition> (clear, fog, rain, snow, ...)
    [string]$AutoApprove = '',                 # auto-approve medication tasks after this many seconds
    [string]$Webots = 'C:\Program Files\Webots\msys64\mingw64\bin\webots.exe',
    [string]$World = (Join-Path $PSScriptRoot '..\worlds\alia_campus.wbt'),
    [int]$TimeoutS = 3600
)
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null
$logFull = Join-Path (Resolve-Path -LiteralPath (Split-Path $Log)).Path (Split-Path $Log -Leaf)
$worldFull = (Resolve-Path -LiteralPath $World).Path
$t0 = Get-Date
# A background job whose native output is piped through ForEach-Object into Out-File is the only way found to
# capture Webots' console on Windows (Start-Process redirection and cmd redirection leave the log empty).
$job = Start-Job -ScriptBlock {
    param($log, $sec, $scale, $port, $start, $weather, $approve, $webots, $world)
    $env:ALIA_TEST_SECONDS = $sec; $env:ALIA_SCALE = $scale; $env:ALIA_PORT = $port
    if ($start) { $env:ALIA_START = $start }
    if ($weather) { $env:ALIA_WEATHER = $weather }
    if ($approve) { $env:ALIA_AUTO_APPROVE = $approve }
    & $webots --mode=fast --batch --minimize --stdout --stderr $world 2>&1 |
        ForEach-Object { "$_" } | Out-File -FilePath $log -Encoding utf8
} -ArgumentList $logFull, $Seconds, $Scale, $Port, $Start, $Weather, $AutoApprove, $Webots, $worldFull
Wait-Job $job -Timeout $TimeoutS | Out-Null
"Webots finished: job $($job.State) after $([int]((Get-Date) - $t0).TotalSeconds) s, log $logFull"
Get-Content $logFull -ErrorAction SilentlyContinue | Select-String -Pattern 'TEST REPORT|Traceback|Error' | Select-Object -First 10

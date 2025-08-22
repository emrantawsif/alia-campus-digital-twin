# Acceptance check of the incidents against a running twin: triggers each scenario through the API and
# checks how the campus reacts. Prints PASS / FAIL with the evidence.
#   tools\scenario_check.ps1 -Port 8765
param([int]$Port = 8765)

$base = "http://127.0.0.1:$Port"
$results = @()
function Send-Cmd($obj) {
    $body = $obj | ConvertTo-Json -Compress
    (Invoke-WebRequest -UseBasicParsing -Method POST -Body $body -ContentType 'application/json' "$base/api/command").Content
}
function Get-State { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$base/api/state").Content | ConvertFrom-Json }
function Wait-Until($what, [scriptblock]$cond, $timeoutWall = 240) {
    # poll the state until the condition holds (wall-clock timeout, the real-time factor varies)
    $t0 = Get-Date
    while (((Get-Date) - $t0).TotalSeconds -lt $timeoutWall) {
        $s = Get-State
        $r = & $cond $s
        if ($r) { return @{ ok = $true; s = $s; info = $r } }
        Start-Sleep -Seconds 2
    }
    return @{ ok = $false; s = (Get-State); info = "timeout waiting for $what" }
}
function Report($name, $res, $detail) {
    $tag = if ($res.ok) { 'PASS' } else { 'FAIL' }
    $line = "{0} {1,-26} {2}" -f $tag, $name, $detail
    Write-Host $line
    $script:results += $line
}
function Has-Event($s, $pattern) { @($s.events | Where-Object { $_.text -match $pattern }).Count -gt 0 }

for ($i = 0; $i -lt 90; $i++) { try { Get-State | Out-Null; break } catch { Start-Sleep -Seconds 2 } }
Send-Cmd @{ cmd = 'time_scale'; value = 30 } | Out-Null

# 1. fire drill: alarm, everybody out, elevators recalled, robots parked; then all clear
Send-Cmd @{ cmd = 'scenario'; name = 'fire_drill' } | Out-Null
$r = Wait-Until 'evacuation' { param($s) if ($s.alarm -and $s.alarm.kind -eq 'fire' -and $s.alarm.to_evacuate -gt 0 -and $s.alarm.evacuated -ge $s.alarm.to_evacuate) { "evacuated $($s.alarm.evacuated)/$($s.alarm.to_evacuate)" } }
$s = $r.s
$lifts = ($s.elevators | ForEach-Object { "$($_.id) floor $($_.floor) $($_.mode) doors $($_.doors)" }) -join '; '
$parked = @($s.robots | Where-Object { $_.state -in 'parked', 'idle', 'charging', 'arrived' }).Count
Report 'fire drill: evacuation' $r "$($r.info) | $lifts | robots stopped $parked/$(@($s.robots).Count)"
$r2 = Wait-Until 'fire doors' { param($s) $c = @($s.doors.PSObject.Properties | Where-Object { $_.Name -ne 'MAIN' -and $_.Value -lt 0.05 }).Count; if ($c -ge 15) { "$c wing doors closed" } } 30
Report 'fire drill: fire doors' $r2 $r2.info
Send-Cmd @{ cmd = 'all_clear' } | Out-Null
$r = Wait-Until 'all clear' { param($s) if (-not $s.alarm) { 'alarm cleared' } } 60
Report 'fire drill: all clear' $r $r.info
Start-Sleep -Seconds 20

# 2. fall: radar detects it, the nearest nurse comes, the resident gets up, a robot brings the kit
Send-Cmd @{ cmd = 'scenario'; name = 'fall' } | Out-Null
$r = Wait-Until 'fall alarm' { param($s) if ($s.alarm -and $s.alarm.kind -eq 'fall') { $s.alarm.text } } 120
Report 'fall: detected' $r $r.info
$r = Wait-Until 'nurse' { param($s) if (Has-Event $s 'back on .* feet') { ($s.events | Where-Object { $_.text -match 'nurse|feet' } | Select-Object -Last 2 | ForEach-Object { $_.text }) -join ' / ' } } 360
Report 'fall: nurse, helped up' $r $r.info
$kit = @($r.s.tasks.active + $r.s.tasks.queue + $r.s.tasks.done | Where-Object { $_.kind -eq 'kit' }).Count
Report 'fall: emergency kit task' @{ ok = ($kit -gt 0) } "$kit kit task(s)"

# 3. parcel van: drives to the parcel station, parcels become rover tasks
Send-Cmd @{ cmd = 'scenario'; name = 'parcel_van' } | Out-Null
$r = Wait-Until 'van' { param($s) if (Has-Event $s 'Parcel van arrived') { ($s.events | Where-Object { $_.text -match 'Parcel van arrived' } | Select-Object -Last 1).text } } 360
Report 'parcel van' $r $r.info
$parcels = @($r.s.tasks.active + $r.s.tasks.queue | Where-Object { $_.kind -eq 'parcel' }).Count
Report 'parcel van: parcel tasks' @{ ok = ($parcels -gt 0) } "$parcels parcel task(s)"

# 4. power cut: island mode, E2 out of service, then the grid comes back on all clear
Send-Cmd @{ cmd = 'scenario'; name = 'power_outage' } | Out-Null
$r = Wait-Until 'island mode' { param($s) $e2 = $s.elevators | Where-Object id -eq 'E2'; if (-not $s.energy.grid_ok -and $e2.mode -eq 'out_of_service') { "grid off, E2 $($e2.mode), battery $([int]($s.energy.batt_soc * 100)) %" } } 120
Report 'power cut' $r $r.info
Send-Cmd @{ cmd = 'all_clear' } | Out-Null
$r = Wait-Until 'grid back' { param($s) if ($s.energy.grid_ok) { 'grid back' } } 60
Report 'power cut: restored' $r $r.info

# 5. visitors: three visitors come from the bus stop
Send-Cmd @{ cmd = 'scenario'; name = 'visitors' } | Out-Null
$r = Wait-Until 'visitors' { param($s) $v = @($s.people | Where-Object { $_.role -eq 'visitor' -and $_.activity -ne 'away' -and $_.x -ne $null }); if ($v.Count -ge 3) { ($v | ForEach-Object { "$($_.name): $($_.activity)" }) -join ', ' } } 180
Report 'visitors' $r $r.info

# 6. night round (jumps to 23:00): robots in night mode, a resident wanders
Send-Cmd @{ cmd = 'scenario'; name = 'night_round' } | Out-Null
$r = Wait-Until 'night wander' { param($s) $w = @($s.people | Where-Object { $_.activity -match 'wander|night' }); if ($w.Count -gt 0) { "$($w[0].name): $($w[0].activity) at $($s.clock.local)" } } 180
Report 'night round' $r $r.info

$logDir = Join-Path $PSScriptRoot '..\data\logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
"`n" + ($results -join "`n") | Out-File -FilePath (Join-Path $logDir 'scenario_check.txt') -Encoding utf8

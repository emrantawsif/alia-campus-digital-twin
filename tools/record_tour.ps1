# Record the cinematic camera tour of a running twin as docs/img/<Name>.mp4 (Webots' movie recorder).
#   tools\record_tour.ps1 -Port 8765 -Hour 20.1
# The tour takes ~135 simulated seconds; at x30 that is about an hour on the campus clock, so starting
# at 20:06 in June ends it in the dusk after sunset (21:22) with the lights coming on.
param([int]$Port = 8765, [double]$Hour = 20.1, [string]$Date = '2026-06-21', [string]$Name = 'alia_tour',
      [int]$Width = 1280, [int]$Height = 720, [string]$Weather = 'clear')

$base = "http://127.0.0.1:$Port"
function Send-Cmd($obj) {
    $body = $obj | ConvertTo-Json -Compress
    (Invoke-WebRequest -UseBasicParsing -Method POST -Body $body -ContentType 'application/json' "$base/api/command").Content
}
function Get-State { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$base/api/state").Content | ConvertFrom-Json }
function Wait-Sim($seconds) {
    # wait for simulated (physics) time, whatever the real-time factor. sim_time, not the campus clock: a clock
    # jump sent just before (back by a day, say) would otherwise make this wait for the clock to catch up
    $t0 = [double](Get-State).sim_time
    while (([double](Get-State).sim_time - $t0) -lt $seconds) { Start-Sleep -Milliseconds 500 }
}

for ($i = 0; $i -lt 90; $i++) { try { Get-State | Out-Null; break } catch { Start-Sleep -Seconds 2 } }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = $Weather } | Out-Null
Send-Cmd @{ cmd = 'jump_time'; date = $Date; hour = $Hour } | Out-Null
Send-Cmd @{ cmd = 'time_scale'; value = 30 } | Out-Null
Send-Cmd @{ cmd = 'cutaway'; floor = 3 } | Out-Null
Wait-Sim 3
Send-Cmd @{ cmd = 'record'; on = $true; name = $Name; width = $Width; height = $Height }
Send-Cmd @{ cmd = 'tour'; on = $true } | Out-Null
Wait-Sim 136
Send-Cmd @{ cmd = 'tour'; on = $false } | Out-Null
Send-Cmd @{ cmd = 'record'; on = $false }

# Drive a running twin through the README views and save them as docs/img/readme_<name>.png.
#   tools\readme_shots.ps1 -Port 8765
# Start the twin first (Webots GUI or tools\run_headless.ps1 with a long -Seconds). The 3-D view is
# exported with the supervisor's exportImage, so the shots have the resolution of the Webots window.
param([int]$Port = 8765, [string]$Prefix = 'readme')

$base = "http://127.0.0.1:$Port"
function Send-Cmd($obj) {
    $body = $obj | ConvertTo-Json -Compress
    try { Invoke-WebRequest -UseBasicParsing -Method POST -Body $body -ContentType 'application/json' "$base/api/command" | Out-Null }
    catch { Write-Host "command failed: $body" }
}
function Get-State { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$base/api/state").Content | ConvertFrom-Json }
function Wait-Sim($seconds) {
    # wait for simulated (physics) time, whatever the real-time factor. sim_time, not the campus clock: a clock
    # jump sent just before (back by a day, say) would otherwise make this wait for the clock to catch up
    $t0 = [double](Get-State).sim_time
    while (([double](Get-State).sim_time - $t0) -lt $seconds) { Start-Sleep -Milliseconds 500 }
}
function Shot($name, $settle = 5) {
    Start-Sleep -Seconds $settle
    Send-Cmd @{ cmd = 'screenshot'; name = "$Prefix`_$name" }
    Start-Sleep -Seconds 1
    $s = Get-State
    Write-Host ("{0,-16} {1}  {2,-13} people {3,3}  robots busy {4}" -f $name, $s.clock.local, $s.weather.condition, @($s.people).Count, $s.kpi.robots_busy)
}

for ($i = 0; $i -lt 90; $i++) { try { Get-State | Out-Null; break } catch { Start-Sleep -Seconds 2 } }

# a summer day with the fleet at work
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'clear' }
Send-Cmd @{ cmd = 'jump_time'; date = '2026-06-21'; hour = 11.6 }
Send-Cmd @{ cmd = 'time_scale'; value = 10 }
Wait-Sim 40
Send-Cmd @{ cmd = 'camera'; preset = 'aerial' }
Shot 'day_aerial' 6
Send-Cmd @{ cmd = 'camera'; preset = 'marktplatz' }
Shot 'marktplatz' 6
Send-Cmd @{ cmd = 'camera'; preset = 'custom'; eye = @(0.0, -30.0, 42.0); look = @(0.0, -2.0, 0.0) }
Send-Cmd @{ cmd = 'cutaway'; floor = 0 }
Shot 'cutaway_ground_floor' 6
Send-Cmd @{ cmd = 'cutaway'; floor = 1 }
Shot 'cutaway_first_floor' 4
Send-Cmd @{ cmd = 'cutaway'; floor = 2 }
Shot 'cutaway_second_floor' 4
Send-Cmd @{ cmd = 'cutaway'; floor = 3 }
Send-Cmd @{ cmd = 'camera'; preset = 'follow'; target = 'ALIA-03' }
Shot 'robot_follow' 8
Send-Cmd @{ cmd = 'camera'; preset = 'pasture' }
Shot 'pasture' 6
Send-Cmd @{ cmd = 'camera'; preset = 'park' }
Shot 'park' 6

# golden hour and night
Send-Cmd @{ cmd = 'time_scale'; value = 0 }
Send-Cmd @{ cmd = 'camera'; preset = 'aerial' }
Send-Cmd @{ cmd = 'jump_time'; hour = 19.75 }
Shot 'golden_hour' 8
Send-Cmd @{ cmd = 'jump_time'; hour = 23.2 }
Send-Cmd @{ cmd = 'camera'; preset = 'night_aerial' }
Shot 'night' 8

# weather
Send-Cmd @{ cmd = 'jump_time'; hour = 15.5 }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'thunderstorm' }
Send-Cmd @{ cmd = 'camera'; preset = 'entrance' }
Send-Cmd @{ cmd = 'time_scale'; value = 10 }
Shot 'storm' 10
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'fog' }
Send-Cmd @{ cmd = 'camera'; preset = 'park' }
Shot 'fog' 8
Send-Cmd @{ cmd = 'jump_time'; date = '2027-01-15'; hour = 11.0 }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'snow' }
Send-Cmd @{ cmd = 'camera'; preset = 'aerial' }
Shot 'snow' 10

# fire drill: the building empties to the assembly point
Send-Cmd @{ cmd = 'jump_time'; date = '2026-06-22'; hour = 10.0 }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'partly_cloudy' }
Send-Cmd @{ cmd = 'scenario'; name = 'fire_drill' }
Send-Cmd @{ cmd = 'camera'; preset = 'entrance' }
Wait-Sim 45
Shot 'fire_drill' 2
Send-Cmd @{ cmd = 'all_clear' }
Send-Cmd @{ cmd = 'weather'; mode = 'story' }
Send-Cmd @{ cmd = 'time_scale'; value = 30 }

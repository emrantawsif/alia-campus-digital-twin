# Drive a running twin through times of day and weather and save screenshots (docs/img/<name>.png).
#   powershell -File tools\visual_tour.ps1 -Port 8760
param([int]$Port = 8765, [string]$Prefix = 'tour')

$base = "http://127.0.0.1:$Port"
function Send-Cmd($obj) {
    $body = $obj | ConvertTo-Json -Compress
    try { Invoke-WebRequest -UseBasicParsing -Method POST -Body $body -ContentType 'application/json' "$base/api/command" | Out-Null } catch { Write-Host "command failed: $body" }
}
function Get-State { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 "$base/api/state").Content | ConvertFrom-Json }
function Shot($name, $wait = 4) {
    Start-Sleep -Seconds $wait
    Send-Cmd @{ cmd = 'screenshot'; name = "$Prefix`_$name" }
    Start-Sleep -Seconds 1
    $s = Get-State
    Write-Host ("{0,-14} {1}  {2,-13} sun {3,6:N1}  T {4,5:N1} C  rain {5:N1}  snow {6:N1} cm" -f $name, $s.clock.local, $s.weather.condition, $s.weather.sun_el, $s.weather.temp_c, $s.weather.precip_mm_h, $s.weather.snow_cm)
}

for ($i = 0; $i -lt 60; $i++) { try { Get-State | Out-Null; break } catch { Start-Sleep -Seconds 2 } }
Send-Cmd @{ cmd = 'time_scale'; value = 0 }
Send-Cmd @{ cmd = 'camera'; preset = 'aerial' }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'clear' }
Send-Cmd @{ cmd = 'jump_time'; hour = 10.5 }
Shot 'day_clear' 7
Send-Cmd @{ cmd = 'jump_time'; hour = 20.9 }
Shot 'golden_hour' 6
Send-Cmd @{ cmd = 'jump_time'; hour = 23.0 }
Shot 'night' 6
Send-Cmd @{ cmd = 'cutaway'; floor = 1 }
Shot 'night_cutaway' 5
Send-Cmd @{ cmd = 'cutaway'; floor = 3 }
Send-Cmd @{ cmd = 'jump_time'; hour = 15.5 }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'thunderstorm' }
Shot 'storm' 9
Send-Cmd @{ cmd = 'camera'; preset = 'entrance' }
Shot 'storm_entrance' 6
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'fog' }
Send-Cmd @{ cmd = 'camera'; preset = 'park' }
Shot 'fog_park' 8
Send-Cmd @{ cmd = 'jump_time'; date = '2027-01-15' }
Send-Cmd @{ cmd = 'jump_time'; hour = 11.0 }
Send-Cmd @{ cmd = 'weather'; mode = 'manual'; condition = 'snow' }
Send-Cmd @{ cmd = 'time_scale'; value = 600 }
Shot 'snow_falling' 10
Send-Cmd @{ cmd = 'camera'; preset = 'aerial' }
Shot 'snow_aerial' 8
Send-Cmd @{ cmd = 'time_scale'; value = 30 }
Send-Cmd @{ cmd = 'weather'; mode = 'story' }

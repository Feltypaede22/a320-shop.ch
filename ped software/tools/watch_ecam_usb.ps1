Write-Host "=== ECAM USB-Watcher gestartet ===" -ForegroundColor Cyan
Write-Host "Stecke das ECAM USB-Kabel ein. Beobachte was erscheint..." -ForegroundColor Yellow
Write-Host ""

$seen = @{}
while ($true) {
    $devices = Get-PnpDevice | Where-Object {$_.InstanceId -match 'VID_1B4F|VID_2341'} | 
               Where-Object {$_.Status -ne 'Unknown'}
    
    foreach ($d in $devices) {
        $key = $d.InstanceId
        if (-not $seen.ContainsKey($key)) {
            $seen[$key] = $true
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] NEU ERKANNT: $($d.FriendlyName) | Status: $($d.Status)" -ForegroundColor Green
            Write-Host "  InstanceId: $($d.InstanceId)" -ForegroundColor Gray
            if ($d.InstanceId -match 'PID_9206|PID_0037') {
                Write-Host "  >>> BOOTLOADER erkannt! Hast du den Reset-Button 2x schnell gedrueckt?" -ForegroundColor Red
            } elseif ($d.InstanceId -match 'PID_9205|PID_8036') {
                Write-Host "  >>> FIRMWARE laeuft! Port sollte aktiv sein." -ForegroundColor Green
            }
        }
    }
    
    Start-Sleep -Milliseconds 500
}

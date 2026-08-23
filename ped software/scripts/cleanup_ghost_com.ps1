# Entfernt ausgeblendete/ghost Pro-Micro COM-Geraete (Status Unknown/Error).
# Als Administrator ausfuehren: Rechtsklick -> Mit PowerShell ausfuehren

$ErrorActionPreference = "Stop"

$ghosts = Get-PnpDevice -ErrorAction SilentlyContinue |
    Where-Object {
        ($_.Status -eq "Unknown" -or $_.Status -eq "Error") -and
        ($_.InstanceId -match "VID_1B4F|VID_2341")
    }

Write-Host "Gefundene Ghost-Geraete: $($ghosts.Count)"
if (-not $ghosts) {
    Write-Host "Nichts zu bereinigen."
    exit 0
}

$removed = 0
$ghosts | ForEach-Object {
    Write-Host "Entferne: [$($_.Status)] $($_.FriendlyName)"
    $id = $_.InstanceId
    $ok = $false
    try {
        $proc = Start-Process -FilePath "pnputil.exe" -ArgumentList @("/remove-device", $id) -Wait -PassThru -WindowStyle Hidden
        if ($proc.ExitCode -eq 0) { $ok = $true }
    } catch {}
    if (-not $ok) {
        try {
            Remove-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction Stop
            $ok = $true
        } catch {
            Write-Host "  -> Admin noetig: $($_.Exception.Message)"
        }
    }
    if ($ok) { $script:removed++ }
}

Write-Host ""
Write-Host "Entfernt: $removed von $($ghosts.Count)"
if ($removed -lt $ghosts.Count) {
    Write-Host ""
    Write-Host "WICHTIG: Rechtsklick auf cleanup_ghost_com.bat -> Als Administrator ausfuehren"
}
Write-Host ""
Write-Host "Fertig. Hub 10 s abziehen, Panels neu einstecken."
Write-Host "Dann: python scripts\diagnose_usb.py"


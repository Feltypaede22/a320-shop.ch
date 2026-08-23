# GitHub abmelden (ibiza1993) und als Feltypaede22 neu anmelden + push
# In PowerShell ausfuehren:  .\firmware\github_reauth.ps1

$ErrorActionPreference = "Continue"
Set-Location "C:\Users\skytycoon\Desktop\a320-shop.ch"

Write-Host "=== 1/4 GitHub CLI abmelden ===" -ForegroundColor Cyan
if (Get-Command gh -ErrorAction SilentlyContinue) {
    gh auth logout --hostname github.com 2>$null
    Write-Host "gh auth logout ausgefuehrt."
} else {
    Write-Host "gh nicht installiert - ueberspringe (optional: winget install GitHub.cli)"
}

Write-Host ""
Write-Host "=== 2/4 Gespeicherte Windows-Anmeldungen loeschen ===" -ForegroundColor Cyan
@"
protocol=https
host=github.com

"@ | git credential reject 2>$null

$targets = @(
    "LegacyGeneric:target=git:https://github.com",
    "git:https://github.com",
    "LegacyGeneric:target=GitHub - https://api.github.com/ibiza1993",
    "LegacyGeneric:target=GitHub - https://api.github.com/Feltypaede22"
)
foreach ($t in $targets) {
    cmdkey /delete:$t 2>$null
}

# Alle GitHub-Eintraege aus cmdkey /list entfernen
cmdkey /list 2>$null | ForEach-Object {
    if ($_ -match "Target:\s*(.+)") {
        $target = $Matches[1].Trim()
        if ($target -match "github|GitHub|git:") {
            cmdkey /delete:$target 2>$null
        }
    }
}

Write-Host "Alte Anmeldungen entfernt."

Write-Host ""
Write-Host "=== 3/4 Neu anmelden als Feltypaede22 ===" -ForegroundColor Cyan
git remote set-url origin https://github.com/Feltypaede22/a320-shop.ch.git

if (Get-Command gh -ErrorAction SilentlyContinue) {
    Write-Host "Browser oeffnet sich - bitte Feltypaede22 waehlen (NICHT ibiza1993)!"
    gh auth login --hostname github.com --git-protocol https --web
    gh auth setup-git
} else {
    Write-Host "Ohne gh: beim naechsten git push erscheint ein Login-Fenster."
    Write-Host "Dort Feltypaede22 waehlen."
}

Write-Host ""
Write-Host "=== 4/4 Push ===" -ForegroundColor Cyan
git push -u origin main
$code = $LASTEXITCODE

if ($code -eq 0) {
    Write-Host ""
    Write-Host "Push OK: https://github.com/Feltypaede22/a320-shop.ch" -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host "Push fehlgeschlagen (Exit $code)." -ForegroundColor Red
    Write-Host "Manuell: GitHub.com -> Settings -> Developer settings -> Personal access tokens"
    Write-Host "Token mit 'repo' Recht erstellen, dann in PowerShell:"
    Write-Host '  $env:GITHUB_TOKEN = "ghp_DEIN_TOKEN"'
    Write-Host '  git push https://Feltypaede22:$env:GITHUB_TOKEN@github.com/Feltypaede22/a320-shop.ch.git main'
}

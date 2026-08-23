# GitHub Push — Feltypaede22/a320-shop.ch
# Voraussetzung: Als Feltypaede22 angemeldet (nicht ibiza1993)

$ErrorActionPreference = "Stop"
Set-Location "C:\Users\skytycoon\Desktop\a320-shop.ch"

git remote set-url origin https://github.com/Feltypaede22/a320-shop.ch.git

Write-Host "=== Git Status ===" -ForegroundColor Cyan
git status -sb

Write-Host ""
Write-Host "Wenn Push mit 403 fehlschlägt:" -ForegroundColor Yellow
Write-Host "  1. Windows: Anmeldeinformationsverwaltung -> GitHub-Einträge loeschen"
Write-Host "  2. git push -u origin main"
Write-Host "  3. Browser-Login als Feltypaede22"
Write-Host ""

$push = Read-Host "Jetzt pushen? (j/n)"
if ($push -eq "j") {
    git push -u origin main
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Push OK — firmware/ ist auf GitHub." -ForegroundColor Green
    } else {
        Write-Host "Push fehlgeschlagen — bitte als Feltypaede22 anmelden." -ForegroundColor Red
    }
}

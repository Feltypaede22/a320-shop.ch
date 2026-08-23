# Kurz: altes Konto loeschen + push (ASCII-only, kein Syntax-Fehler)
Set-Location "C:\Users\skytycoon\Desktop\a320-shop.ch"

Write-Host "Loesche github.com Anmeldung..."
$input = "protocol=https`nhost=github.com`n"
$input | git credential reject 2>$null
cmdkey /delete:LegacyGeneric:target=git:https://github.com 2>$null
cmdkey /delete:git:https://github.com 2>$null

git remote set-url origin https://github.com/Feltypaede22/a320-shop.ch.git
Write-Host "Jetzt git push - Login-Fenster: Feltypaede22 waehlen!"
git push -u origin main

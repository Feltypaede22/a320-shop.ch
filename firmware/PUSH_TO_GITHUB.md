# Firmware auf GitHub pushen

Der Ordner `firmware/` liegt **lokal** auf deinem PC. Auf GitHub ([Feltypaede22/a320-shop.ch](https://github.com/Feltypaede22/a320-shop.ch)) erscheint er erst nach dem ersten Push.

## Einmalig (PowerShell im Projektordner)

```powershell
cd "C:\Users\skytycoon\Desktop\a320-shop.ch"

# Git initialisieren (falls noch nicht geschehen)
git init

# Remote setzen
git remote add origin https://github.com/Feltypaede22/a320-shop.ch.git

# Firmware stagen
git add firmware/ .gitignore

git commit -m "Add SkyPanel firmware folder for shop sync"

git branch -M main
git push -u origin main
```

Falls `origin` schon existiert:

```powershell
git remote set-url origin https://github.com/Feltypaede22/a320-shop.ch.git
git push -u origin main
```

## Danach

1. Neue `.hex` unter `firmware/panels/<slug>/` ablegen
2. `firmware/manifest.json` anpassen
3. `git add firmware/` → `git commit` → `git push`
4. Im Shop: Admin → Downloads → «Firmware von GitHub sync»

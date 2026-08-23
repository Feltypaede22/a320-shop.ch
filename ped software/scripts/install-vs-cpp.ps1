#Requires -RunAsAdministrator
$ErrorActionPreference = "Stop"

$vsPath = "C:\Program Files\Microsoft Visual Studio\18\Insiders"
$setup = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\setup.exe"

Write-Host "==> Installiere C++-Workload in Visual Studio 2026..."
& $setup modify `
    --installPath $vsPath `
    --add Microsoft.VisualStudio.Workload.NativeDesktop `
    --add Microsoft.VisualStudio.ComponentGroup.NativeDesktop.Llvm.Clang `
    --passive --norestart --wait

if ($LASTEXITCODE -ne 0) {
    throw "Visual Studio modify fehlgeschlagen (ExitCode $LASTEXITCODE)."
}

$cppProps = Get-ChildItem (Join-Path $vsPath "MSBuild\Microsoft\VC") -Recurse -Filter "Microsoft.Cpp.Default.props" -ErrorAction SilentlyContinue |
    Select-Object -First 1
if (-not $cppProps) {
    throw "C++-Workload installiert, aber Microsoft.Cpp.Default.props fehlt noch."
}
Write-Host "OK: C++-Workload installiert."

$msi = "C:\Users\skytycoon\AppData\Local\Temp\msfs2024_sdk_install\extracted\MSFS2024_SDK_Core_Installer_1.6.9\MSFS2024_SDK_Core_Installer_1.6.9.msi"
if (Test-Path $msi) {
    Write-Host "==> MSFS 2024 SDK reparieren (Platform Toolset)..."
    Start-Process msiexec.exe -ArgumentList "/i `"$msi`" REINSTALL=ALL REINSTALLMODE=vomus /passive /norestart" -Wait
    Write-Host "OK: MSFS SDK-Reinstall gestartet/abgeschlossen."
} else {
    Write-Host "WARN: MSFS SDK MSI nicht gefunden. SDK-Installer manuell erneut ausfuehren."
}

Write-Host "Fertig. Jetzt: cd `"$PSScriptRoot\..`" ; .\scripts\install-msfs-wasm.cmd"

param(
    [string]$MsfsSdk = "C:\MSFS 2024 SDK",
    [ValidateSet("Debug", "Release")]
    [string]$Configuration = "Release"
)

$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent

Write-Host "==> Fenix Panel Bridge WASM build ($Configuration)"

if (-not (Test-Path $MsfsSdk)) {
    throw "MSFS SDK nicht gefunden: $MsfsSdk"
}

function Find-VisualStudio {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $candidates = @()

    if (Test-Path $vswhere) {
        $installs = & $vswhere -all -prerelease -format json 2>$null | ConvertFrom-Json
        if ($installs) {
            if ($installs -isnot [array]) { $installs = @($installs) }
            foreach ($info in $installs) {
                $candidates += [PSCustomObject]@{
                    Path = $info.installationPath
                    Name = $info.displayName
                    Version = $info.installationVersion
                }
            }
        }
    }

    $fallbacks = @(
        "${env:ProgramFiles(x86)}\Microsoft Visual Studio\2022\BuildTools",
        "${env:ProgramFiles}\Microsoft Visual Studio\2022\BuildTools",
        "${env:ProgramFiles}\Microsoft Visual Studio\2022\Community",
        "${env:ProgramFiles}\Microsoft Visual Studio\18\Insiders"
    )
    foreach ($path in $fallbacks) {
        if (Test-Path (Join-Path $path "MSBuild\Current\Bin\MSBuild.exe")) {
            if (-not ($candidates.Path -contains $path)) {
                $candidates += [PSCustomObject]@{ Path = $path; Name = "Visual Studio"; Version = "" }
            }
        }
    }

    foreach ($vs in $candidates) {
        $cppProps = Get-ChildItem (Join-Path $vs.Path "MSBuild\Microsoft\VC") -Recurse -Filter "Microsoft.Cpp.Default.props" -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($cppProps) { return $vs }
    }

    return $candidates | Select-Object -First 1
}

function Get-CMakeGenerator([string]$vsPath) {
    if ($vsPath -match "\\2022\\BuildTools" -or $vsPath -match "\\2022\\") { return "Visual Studio 17 2022" }
    if ($vsPath -match "\\18\\") { return "Visual Studio 18 2026" }
    return "Visual Studio 17 2022"
}

function Build-WasmWithClang([string]$MsfsSdk, [string]$ProjectRoot, [string]$Configuration) {
    $clang = Join-Path $MsfsSdk "WASM\llvm\bin\clang-cl.exe"
    $ld = Join-Path $MsfsSdk "WASM\llvm\bin\wasm-ld.exe"
    if (-not (Test-Path $clang)) {
        throw "MSFS clang-cl nicht gefunden: $clang"
    }

    $sysroot = Join-Path $MsfsSdk "WASM\wasi-sysroot"
    $inc = Join-Path $MsfsSdk "WASM\include"
    $libDir = Join-Path $MsfsSdk "WASM\lib"
    $src = Join-Path $ProjectRoot "msfs-wasm-bridge\src"
    $build = Join-Path $ProjectRoot "msfs-wasm-bridge\build"
    $outDir = Join-Path $ProjectRoot "msfs-wasm-bridge\package\modules"
    $out = Join-Path $outDir "FenixPanelBridge.wasm"
    $simLib = if ($Configuration -eq "Debug") {
        Join-Path $libDir "SimUtils_debug.a"
    } else {
        Join-Path $libDir "SimUtils.a"
    }

    New-Item -ItemType Directory -Force -Path $build, $outDir | Out-Null
    $flags = @(
        "/clang:--target=wasm32-unknown-unknown",
        "/clang:--sysroot=$sysroot",
        "/clang:-I$sysroot\include\c++\v1",
        "/clang:-I$sysroot\include",
        "/EHs-", "/EHa-", "/GR-",
        "/D__wasi__", "/D_STRING_H_CPLUSPLUS_98_CONFORMANCE_",
        "/D_WCHAR_H_CPLUSPLUS_98_CONFORMANCE_", "/D_LIBCPP_HAS_NO_THREADS", "/D_WINDLL",
        "/I$inc", "/I$src"
    )
    if ($Configuration -eq "Release") { $flags += "/O2" }

    foreach ($file in @("bridge_protocol.cpp", "main.cpp")) {
        Write-Host "clang-cl $file"
        $obj = Join-Path $build (($file -replace '\.cpp$', '.o'))
        & $clang @flags /c (Join-Path $src $file) "/Fo$obj"
        if ($LASTEXITCODE -ne 0) { throw "clang-cl fehlgeschlagen: $file" }
    }

    $wasmVersions = Join-Path $MsfsSdk "WASM\WasmVersions\MSFS_WasmVersions.a"
    if (-not (Test-Path $wasmVersions)) {
        throw "MSFS_WasmVersions.a fehlt: $wasmVersions"
    }

    Write-Host "wasm-ld -> $out"
    & $ld --no-entry --allow-undefined `
        --export=module_init --export=module_deinit --export=Update_Standby `
        --export=__wasm_call_patched_ctors --export-dynamic `
        (Join-Path $build "bridge_protocol.o") (Join-Path $build "main.o") $simLib $wasmVersions -o $out
    if ($LASTEXITCODE -ne 0) { throw "wasm-ld fehlgeschlagen." }
    return $out
}

function Test-MsfsPlatformInstalled([string]$VsPath) {
    $platforms = Join-Path $VsPath "MSBuild\Microsoft\VC\v170\Platforms"
    if (-not (Test-Path $platforms)) { return $false }
    return [bool](Get-ChildItem $platforms -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq "MSFS" })
}

$vs = Find-VisualStudio
if (-not $vs) {
    throw "Visual Studio nicht gefunden. VS 2022 Build Tools mit C++ installieren."
}

$msbuild = Join-Path $vs.Path "MSBuild\Current\Bin\MSBuild.exe"
$cppProps = Get-ChildItem (Join-Path $vs.Path "MSBuild\Microsoft\VC") -Recurse -Filter "Microsoft.Cpp.Default.props" -ErrorAction SilentlyContinue |
    Select-Object -First 1

$builtWasm = $null
$wasmSln = Join-Path $root "msfs-wasm-bridge\FenixPanelBridge.sln"
if ($cppProps -and (Test-Path $msbuild) -and (Test-MsfsPlatformInstalled $vs.Path)) {
    Write-Host "Visual Studio: $($vs.Name)"
    Write-Host "MSBuild: $msbuild"
    & $msbuild $wasmSln /p:Configuration=$Configuration /p:Platform=MSFS /m
    if ($LASTEXITCODE -eq 0) {
        $builtWasm = Join-Path $root "msfs-wasm-bridge\$Configuration\FenixPanelBridge.wasm"
        if (-not (Test-Path $builtWasm)) {
            $builtWasm = Get-ChildItem (Join-Path $root "msfs-wasm-bridge") -Recurse -Filter "FenixPanelBridge.wasm" |
                Sort-Object LastWriteTime -Descending |
                Select-Object -First 1 -ExpandProperty FullName
        }
    }
}

if (-not $builtWasm -or -not (Test-Path $builtWasm)) {
    Write-Host "MSFS2024 Platform Toolset nicht in VS -> SDK clang-cl Build"
    $builtWasm = Build-WasmWithClang -MsfsSdk $MsfsSdk -ProjectRoot $root -Configuration $Configuration
}

if (-not $builtWasm -or -not (Test-Path $builtWasm)) {
    throw "FenixPanelBridge.wasm nicht gefunden."
}

$packageModules = Join-Path $root "msfs-wasm-bridge\package\modules"
New-Item -ItemType Directory -Force -Path $packageModules | Out-Null
if ($builtWasm -ne (Join-Path $packageModules "FenixPanelBridge.wasm")) {
    Copy-Item $builtWasm (Join-Path $packageModules "FenixPanelBridge.wasm") -Force
}
Write-Host "OK: $(Join-Path $packageModules 'FenixPanelBridge.wasm')"

if (-not $cppProps) {
    throw "C++-Workload fehlt fuer Bridge Host. VS 2022 Build Tools mit C++ installieren."
}

Write-Host "Visual Studio: $($vs.Name)"
Write-Host "MSBuild: $msbuild"

Write-Host "==> Bridge Host build"
$hostBuild = Join-Path $root "msfs-bridge-host\build"
New-Item -ItemType Directory -Force -Path $hostBuild | Out-Null
Push-Location $hostBuild
$cmakeGen = Get-CMakeGenerator $vs.Path
Write-Host "CMake Generator: $cmakeGen"
cmake -G $cmakeGen -A x64 -DMSFS_SDK="$MsfsSdk" ..
cmake --build . --config $Configuration
Pop-Location

$hostExe = Join-Path $hostBuild "$Configuration\fcp-bridge-host.exe"
if (-not (Test-Path $hostExe)) {
    Write-Host "WARN: fcp-bridge-host.exe nicht gebaut - WASM-Modul ist trotzdem installierbar." -ForegroundColor Yellow
} else {
    Write-Host "OK: $hostExe"
}

#requires -Version 5.1
param(
    [string]$Python = "python",
    [ValidateSet('all', 'single', 'lite')]
    [string]$Variant = 'all',
    [switch]$SkipInstall
)
# Reproducible Windows x64 build (run from anywhere; all paths are repo-relative).
#   single -> dist\YBU-AutoLogin.exe (portable, one file, two processes while running)
#   lite   -> dist\YBU-AutoLogin-Lite-win64.zip (recommended; native guard stays lightweight)
# Both packages bundle native\YBU-Daemon.exe as the background guard.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Tmp = [IO.Path]::GetTempPath()
Push-Location $Root
try {
    if (-not $SkipInstall) {
        & $Python -m pip install --disable-pip-version-check --requirement packaging\requirements-build.txt
        if ($LASTEXITCODE -ne 0) { throw "pip install failed: $LASTEXITCODE" }
    }
    $Dist = Join-Path $Root 'dist'
    New-Item -ItemType Directory -Path $Dist -Force | Out-Null
    $Icon = Join-Path $Root 'assets\ybu.ico'
    $Version = Join-Path $Root 'packaging\version_info.txt'
    $Entry = Join-Path $Root 'ybu_app.py'
    & (Join-Path $PSScriptRoot 'build_native.ps1') -Python $Python
    if ($LASTEXITCODE -ne 0) { throw "Native guard build failed: $LASTEXITCODE" }
    $Native = Join-Path $Root 'native\build\YBU-Daemon.exe'
    if (-not (Test-Path -LiteralPath $Native)) { throw 'Missing native\build\YBU-Daemon.exe' }
    $Common = @('--noconfirm', '--clean', '--windowed', '--name', 'YBU-AutoLogin',
        '--icon', $Icon, '--add-data', ($Icon + ';assets'), '--version-file', $Version,
        '--add-binary', ($Native + ';assets'),
        '--hidden-import', 'ybu_backend', '--log-level', 'WARN')

    if ($Variant -in @('all', 'single')) {
        $Work = Join-Path $Tmp 'ybu-pyi-work\single'
        $Spec = Join-Path $Tmp 'ybu-pyi-spec\single'
        & $Python -m PyInstaller @Common --onefile --distpath $Dist --workpath $Work --specpath $Spec $Entry
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller onefile failed: $LASTEXITCODE" }
        $Exe = Join-Path $Dist 'YBU-AutoLogin.exe'
        if (-not (Test-Path -LiteralPath $Exe)) { throw 'Missing dist\YBU-AutoLogin.exe after build' }
        Write-Host ("Built portable {0} ({1:N2} MiB)" -f $Exe, ((Get-Item -LiteralPath $Exe).Length / 1MB))
    }

    if ($Variant -in @('all', 'lite')) {
        $Work = Join-Path $Tmp 'ybu-pyi-work\lite'
        $Spec = Join-Path $Tmp 'ybu-pyi-spec\lite'
        $LiteDist = Join-Path $Tmp 'ybu-pyi-dist\lite'
        & $Python -m PyInstaller @Common --onedir --distpath $LiteDist --workpath $Work --specpath $Spec $Entry
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller onedir failed: $LASTEXITCODE" }
        $Built = Join-Path $LiteDist 'YBU-AutoLogin'
        if (-not (Test-Path -LiteralPath (Join-Path $Built 'YBU-AutoLogin.exe'))) { throw 'Missing onedir YBU-AutoLogin.exe after build' }
        Copy-Item -LiteralPath $Native -Destination (Join-Path $Built 'YBU-Daemon.exe') -Force
        $StageRoot = Join-Path $Tmp 'ybu-lite-stage'
        $Stage = Join-Path $StageRoot 'YBU-AutoLogin'
        if (Test-Path -LiteralPath $StageRoot) { Remove-Item -LiteralPath $StageRoot -Recurse -Force }
        New-Item -ItemType Directory -Path $Stage -Force | Out-Null
        Copy-Item -Path (Join-Path $Built '*') -Destination $Stage -Recurse -Force
        Copy-Item -LiteralPath (Join-Path $Root 'README.md') -Destination $Stage
        Copy-Item -LiteralPath (Join-Path $Root 'LICENSE') -Destination $Stage
        $Zip = Join-Path $Dist 'YBU-AutoLogin-Lite-win64.zip'
        if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
        Compress-Archive -Path $Stage -DestinationPath $Zip -CompressionLevel Optimal
        Write-Host ("Built lite {0} ({1:N2} MiB)" -f $Zip, ((Get-Item -LiteralPath $Zip).Length / 1MB))
    }

    $Sums = New-Object System.Collections.Generic.List[string]
    foreach ($Name in @('YBU-AutoLogin.exe', 'YBU-AutoLogin-Lite-win64.zip')) {
        $Candidate = Join-Path $Dist $Name
        if (Test-Path -LiteralPath $Candidate) {
            $Hash = (Get-FileHash -LiteralPath $Candidate -Algorithm SHA256).Hash.ToLowerInvariant()
            $Sums.Add($Hash + '  ' + $Name)
        }
    }
    if ($Sums.Count -eq 0) { throw 'No release artifacts were produced' }
    Set-Content -LiteralPath (Join-Path $Dist 'SHA256SUMS.txt') -Value $Sums -Encoding Ascii
    $Sums | ForEach-Object { Write-Host ("SHA256 {0}" -f $_) }
}
finally {
    Pop-Location
}

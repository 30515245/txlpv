# scripts/release.ps1 - Generate v2.1.0 source archive
param([string]$Version = "2.1.0")

$ErrorActionPreference = "Stop"
$root    = Split-Path -Parent $PSScriptRoot
$name    = "pv1-rooftop-detector-" + $Version
$stage   = Join-Path $root (Join-Path "releases" $name)
$zipPath = Join-Path $root (Join-Path "releases" ($name + ".zip"))

# 1) Clean old artifacts
if (Test-Path $stage)   { Remove-Item -Recurse -Force $stage }
if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

# 2) Copy directories (with exclusions)
$dirs = @("src", "config", "docs", "data")
$excludePatterns = @("*.pyc", "__pycache__", ".env", "*.json", "*.log")
foreach ($d in $dirs) {
    $src = Join-Path $root $d
    Get-ChildItem -Path $src -Recurse -File | Where-Object {
        $rel = $_.FullName.Substring($src.Length + 1)
        -not ($excludePatterns | Where-Object { $rel -like $_ })
    } | ForEach-Object {
        $rel = $_.FullName.Substring($src.Length)
        $dst = Join-Path $stage (Join-Path $d $rel)
        $dstDir = Split-Path -Parent $dst
        if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Force -Path $dstDir | Out-Null }
        Copy-Item -Force $_.FullName $dst
    }
}

# 3) Copy top-level files
$files = @("pyproject.toml","setup.py","requirements.txt","Makefile","README.md","CHANGELOG.md","CONTRIBUTING.md","LICENSE",".gitignore")
foreach ($f in $files) {
    $src = Join-Path $root $f
    if (Test-Path $src) { Copy-Item -Force $src $stage }
}

# 4) Write RELEASE.txt
$lines = New-Object System.Collections.Generic.List[string]
[void]$lines.Add("PV1 Rooftop Detector")
[void]$lines.Add("====================")
[void]$lines.Add(("Version : " + $Version))
[void]$lines.Add(("Date    : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss")))
[void]$lines.Add("Commit  : pre-release (git not installed in this env)")
[void]$lines.Add(("Tarball : " + $name + ".zip"))
[void]$lines.Add("")
[void]$lines.Add("Install")
[void]$lines.Add("-------")
[void]$lines.Add("    pip install -r requirements.txt")
[void]$lines.Add("    cp config/.env.example config/.env  # fill in your API keys")
[void]$lines.Add("    python src/init_project.py")
[void]$lines.Add("")
[void]$lines.Add("Run")
[void]$lines.Add("---")
[void]$lines.Add("    python src/pv.py")
Set-Content -Path (Join-Path $stage "RELEASE.txt") -Value $lines -Encoding utf8

# 5) Write MANIFEST.txt
$mf = New-Object System.Collections.Generic.List[string]
[void]$mf.Add(("# MANIFEST - pv1-rooftop-detector " + $Version))
[void]$mf.Add(("# Generated: " + (Get-Date -Format "o")))
[void]$mf.Add("")
$all = Get-ChildItem -Recurse -File $stage | Sort-Object FullName
foreach ($f in $all) {
    $rel = $f.FullName.Substring($stage.Length + 1)
    $sz  = ("{0,10:N0}" -f $f.Length)
    [void]$mf.Add(($sz + "  " + $rel))
}
Set-Content -Path (Join-Path $stage "MANIFEST.txt") -Value $mf -Encoding utf8

# 6) Build zip
Add-Type -AssemblyName "System.IO.Compression.FileSystem"
[System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $zipPath)

# 7) SHA256
$hash  = (Get-FileHash $zipPath -Algorithm SHA256).Hash
$bytes = (Get-Item $zipPath).Length
$sumLine = ($hash + "  " + $name + ".zip  (" + ([math]::Round($bytes/1KB, 1)) + " KB)")
Set-Content -Path (Join-Path $root (Join-Path "releases" ($name + ".zip.sha256"))) -Value $sumLine -Encoding ascii

# 8) Cleanup staging
Remove-Item -Recurse -Force $stage

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host " RELEASE BUILT" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host ("  File   : " + $zipPath)
Write-Host ("  Size   : " + $bytes + " bytes (" + ([math]::Round($bytes/1KB, 1)) + " KB)")
Write-Host ("  SHA256 : " + $hash)
Write-Host ""

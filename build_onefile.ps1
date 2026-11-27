$ErrorActionPreference = "Stop"
try {
    $project = Split-Path -Parent $MyInvocation.MyCommand.Path
    Set-Location -LiteralPath $project
    $appName = (Get-Item -LiteralPath $project).Name
    $exe = Join-Path $project "dist\$appName.exe"
    Write-Host "Building one-file EXE..." -ForegroundColor Cyan
    Get-Process -Name $appName -ErrorAction SilentlyContinue | Stop-Process -Force
    python -m py_compile batch_replace_images.py
    if ($LASTEXITCODE -ne 0) { throw "Python syntax check failed." }
    pyinstaller --noconfirm --clean "$appName-onefile.spec"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed." }
    if (-not (Test-Path -LiteralPath $exe)) { throw "Output not found: $exe" }
    $size = [math]::Round((Get-Item -LiteralPath $exe).Length / 1MB, 2)
    Write-Host "Build complete: $exe ($size MB)" -ForegroundColor Green
    Start-Process explorer.exe "/select,`"$exe`""
}
catch {
    Write-Host "Build failed: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

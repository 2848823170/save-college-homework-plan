$ErrorActionPreference = 'Stop'

try {
    $project = Split-Path -Parent $MyInvocation.MyCommand.Path
    Set-Location -LiteralPath $project

    $appName = '拯救大专课堂作业计划'
    $exe = Join-Path $project "dist\$appName.exe"

    Write-Host "正在打包，请稍候..." -ForegroundColor Cyan
    Get-Process -Name $appName -ErrorAction SilentlyContinue | Stop-Process -Force

    python -m py_compile batch_replace_images.py
    if ($LASTEXITCODE -ne 0) { throw 'Python 语法检查失败。' }

    pyinstaller --noconfirm --clean "$appName-onefile.spec"
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller 打包失败，请查看上方输出。' }

    if (-not (Test-Path -LiteralPath $exe)) {
        throw "构建完成但没有找到输出文件：$exe"
    }

    $size = [math]::Round((Get-Item -LiteralPath $exe).Length / 1MB, 2)
    Write-Host "`n打包完成！" -ForegroundColor Green
    Write-Host "输出文件：$exe"
    Write-Host "大小：$size MB"
    Start-Process explorer.exe "/select,`"$exe`""
}
catch {
    Write-Host "`n打包失败：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

param([ValidateSet('writing','data','hub')][string]$Site='writing')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$localPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $localPython)) { throw '请先按 README 创建 .venv 并安装 requirements.txt。' }
& $localPython run.py --profile $Site

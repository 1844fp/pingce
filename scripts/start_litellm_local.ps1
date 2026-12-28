param([int]$Port = 4000)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$exe = Join-Path $root 'work/optional-evaluators-venv/Scripts/litellm.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'Optional core environment is missing.' }
if ($Port -lt 1024 -or $Port -gt 65535) { throw 'Port must be 1024..65535.' }
# Process-scoped only; no persisted credentials or provider configuration.
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'
$env:LITELLM_TELEMETRY = 'False'
if (-not $env:LITELLM_MASTER_KEY) { $env:LITELLM_MASTER_KEY = 'sk-local-' + [guid]::NewGuid().ToString('N') }
& $exe --host 127.0.0.1 --port $Port --config (Join-Path $root 'infra/observability/litellm.config.yaml')
exit $LASTEXITCODE

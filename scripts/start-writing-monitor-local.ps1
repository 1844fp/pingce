param(
    [Parameter(Mandatory)][string]$Revision,
    [ValidateRange(1024,65535)][int]$Port = 8801,
    [ValidateSet('business','controlled_offline')][string]$Mode = 'business'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$business = 'E:/AI/codex/writing-site'
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw 'The requested local port is already in use.'
}
if ($Revision -notmatch '^[a-zA-Z0-9._-]{1,128}$') { throw 'Invalid source revision.' }
$token = (Get-Content -LiteralPath "$root/infra/langfuse/.local/monitor-token.txt" -Raw).Trim()
if (!$token) { throw 'Writing monitor token is empty.' }
$variables = @{
    PORT = "$Port"
    HOST = '127.0.0.1'
    WRITING_DATA_DIR = "$root/instances/writing/monitor-local-$Port"
    YANXU_WRITING_MONITOR_TOKEN = $token
    YANXU_WRITING_MONITOR_REVISION = $Revision
    YANXU_WRITING_MONITOR_MODE = $Mode
    YANXU_WRITING_MONITOR_SPOOL = "$root/instances/writing/monitor-spool-local-$Port.sqlite"
}
$saved = @{}
foreach ($name in $variables.Keys) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $variables[$name], 'Process')
}
try {
    & node "$business/server.mjs"
    if ($LASTEXITCODE) { throw "Writing process exited with code $LASTEXITCODE." }
} finally {
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
    }
}

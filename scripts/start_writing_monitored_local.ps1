param([int]$Port=18899,[switch]$Offline)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
if(-not $Offline){throw 'Only explicit -Offline is supported by this test launcher'}
if($Port -lt 1024 -or $Port -gt 65535){throw 'Invalid local port'}
if(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue){throw 'Local port is already in use'}
$token=[IO.File]::ReadAllText((Join-Path $root 'infra/langfuse/.local/monitor-token.txt'))
try { Invoke-WebRequest 'http://127.0.0.1:8769/v1/events' -Method Post -ContentType 'application/json' -Body '{"events":[]}' -Headers @{Authorization=('Bearer '+$token)} -TimeoutSec 5 | Out-Null; throw 'Unexpected receiver response' }
catch {if([int]$_.Exception.Response.StatusCode -ne 422){throw 'Authenticated receiver is unavailable'}}
$keys=@('YANXU_WRITING_MONITOR_TOKEN','YANXU_WRITING_MONITOR_REVISION','YANXU_WRITING_MONITOR_MODE','YANXU_WRITING_MONITOR_SPOOL','WRITING_DATA_DIR','HOST','PORT','YANXU_USE_LOCAL_MODEL_ENV','YANXU_DAILY_MODEL_CALLS','YANXU_DAILY_MODEL_TOKENS','YANXU_MODEL_CONFIG','DEEPSEEK_API_KEY','OPENAI_API_KEY','ANTHROPIC_API_KEY','GEMINI_API_KEY')
$saved=@{}
foreach($key in $keys){$saved[$key]=[Environment]::GetEnvironmentVariable($key,'Process')}
try {
$env:YANXU_WRITING_MONITOR_TOKEN=$token
$sourceFiles=@('runtime.mjs','models.mjs','writing-monitor.mjs','workflow-skill-tools.mjs','project-tools-read.mjs','project-tools.mjs','writing-monitor-spool.mjs','node-agent-jobs.mjs','node-project-tools.mjs')
$manifest=@{}
foreach($file in $sourceFiles){$manifest[$file]=(Get-FileHash -LiteralPath (Join-Path 'E:/AI/codex/writing-site/src' $file) -Algorithm SHA256).Hash.ToLowerInvariant()}
$sourceBytes=[Text.Encoding]::UTF8.GetBytes(($sourceFiles | ForEach-Object {$manifest[$_]}) -join '')
$sha=[Security.Cryptography.SHA256]::Create()
try {$sourceHash=[BitConverter]::ToString($sha.ComputeHash($sourceBytes)).Replace('-','').ToLowerInvariant()} finally {$sha.Dispose()}
$env:YANXU_WRITING_MONITOR_REVISION='sha256-'+$sourceHash
$manifest | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root "reports/offline-launch-source-manifest-$Port.json") -Encoding UTF8
$env:YANXU_WRITING_MONITOR_MODE='controlled_offline'
$env:YANXU_WRITING_MONITOR_SPOOL=Join-Path $root "instances/writing/monitor-spool-local-$Port.sqlite"
$env:WRITING_DATA_DIR=Join-Path $root "instances/writing/business-sandbox-$Port"
$env:HOST='127.0.0.1';$env:PORT=[string]$Port
$env:YANXU_USE_LOCAL_MODEL_ENV='0';$env:YANXU_DAILY_MODEL_CALLS='1';$env:YANXU_DAILY_MODEL_TOKENS='1'
$env:YANXU_MODEL_CONFIG=Join-Path $root "instances/writing/no-provider-config-$Port.json"
[IO.File]::WriteAllText($env:YANXU_MODEL_CONFIG,'{}')
foreach($key in @('DEEPSEEK_API_KEY','OPENAI_API_KEY','ANTHROPIC_API_KEY','GEMINI_API_KEY')){[Environment]::SetEnvironmentVariable($key,$null,'Process')}
$preload=([uri](Join-Path $root 'scripts/no_provider_preload.mjs')).AbsoluteUri
node --import $preload 'E:/AI/codex/writing-site/server.mjs'
if($LASTEXITCODE -ne 0){throw 'Offline process exited with an error'}
} finally {
 foreach($key in $keys){[Environment]::SetEnvironmentVariable($key,$saved[$key],'Process')}
}

param([switch]$ValidateOnly)
$ErrorActionPreference='Stop'
Set-Location $PSScriptRoot
$lock=Get-Content -LiteralPath image-lock.json -Raw | ConvertFrom-Json
foreach($entry in $lock.PSObject.Properties){if(-not $entry.Value.verified -or $entry.Value.image -notmatch '@sha256:[0-9a-f]{64}$'){throw 'Unverified image lock'}}
$secretPath=Join-Path $PSScriptRoot '.env.local'
if(-not (Test-Path -LiteralPath $secretPath)){
  function New-Secret { $bytes=New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Fill($bytes); return [Convert]::ToHexString($bytes).ToLowerInvariant() }
  $dbSecret=New-Secret
  $lines=@("POSTGRES_PASSWORD=$dbSecret","DATABASE_URL=postgresql://postgres:${dbSecret}@postgres:5432/postgres")
  foreach($key in @('REDIS_AUTH','CLICKHOUSE_PASSWORD','MINIO_ROOT_PASSWORD','SALT','ENCRYPTION_KEY','NEXTAUTH_SECRET')){$lines+="$key=$(New-Secret)"}
  [IO.File]::WriteAllLines($secretPath,$lines)
}
& docker compose --env-file images.env --env-file .env.local -p evaluation-langfuse -f compose.local.yaml config --quiet
if($LASTEXITCODE -ne 0){throw 'Compose validation failed'}
if($ValidateOnly){Write-Output 'Compose config validated; service runtime not verified';exit 0}
& docker info --format '{{.ServerVersion}}' 2>$null | Out-Null
if($LASTEXITCODE -ne 0){throw 'Docker Engine unavailable; no services started'}
& wsl -d docker-desktop -- sh '/mnt/host/e/Codex/评测中台/infra/langfuse/mount-clickhouse-ext4.sh'
if($LASTEXITCODE -ne 0){throw 'Project ext4 mount failed; not starting services'}
& docker compose --env-file images.env --env-file .env.local -p evaluation-langfuse -f compose.local.yaml -f compose.ext4.yaml up -d
if($LASTEXITCODE -ne 0){throw 'Container startup failed; inspect service health before claiming completion'}

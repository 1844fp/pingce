$ErrorActionPreference = 'Stop'
# Do not print Docker configuration or environment variables.
$engine = & docker info --format '{{.ServerVersion}}' 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Output '{"ready":false,"reason":"docker_engine_unavailable","model_calls":0}'
    exit 1
}
Write-Output '{"ready":false,"reason":"pinned_compose_and_images_pending_verification","model_calls":0}'
exit 2

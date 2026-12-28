[CmdletBinding()]
param([switch]$Apply)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$reportPath = Join-Path $root 'reports/windows-container-prerequisites.json'
$report = [ordered]@{checked_at=(Get-Date).ToUniversalTime().ToString('o'); administrator=$false; applied=$false; status='NOT_CHECKED'; reboot_performed=$false; features_before=@(); features_after=@(); boot_policy_before=@(); boot_policy_after=@()}
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $report.administrator = ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $report.administrator) { $report.status='BLOCKED_ADMINISTRATOR_REQUIRED'; return }
    $features = @('VirtualMachinePlatform', 'Microsoft-Windows-Subsystem-Linux')
    $report.features_before = @($features | ForEach-Object { Get-WindowsOptionalFeature -Online -FeatureName $_ | Select-Object FeatureName,State })
    $report.boot_policy_before = @(& bcdedit.exe /enum '{current}')
    if ($LASTEXITCODE -ne 0) { throw 'BOOT_QUERY_FAILED' }
    if (-not $Apply) { $report.status='INSPECTED_ONLY'; return }
    foreach ($feature in $features) {
        Enable-WindowsOptionalFeature -Online -FeatureName $feature -All -NoRestart | Out-Null
    }
    & bcdedit.exe /set '{current}' hypervisorlaunchtype auto | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'BOOT_UPDATE_FAILED' }
    $report.applied=$true
    $report.features_after = @($features | ForEach-Object { Get-WindowsOptionalFeature -Online -FeatureName $_ | Select-Object FeatureName,State })
    $report.boot_policy_after = @(& bcdedit.exe /enum '{current}')
    if ($LASTEXITCODE -ne 0) { throw 'BOOT_READBACK_FAILED' }
    # A boot policy write cannot activate a missing hypervisor in the current boot.
    $report.status='CHANGES_APPLIED_REBOOT_REQUIRED_BEFORE_ENGINE_CHECK'
} catch {
    $report.status='ERROR'
    $report.error_type=$_.Exception.GetType().Name
} finally {
    $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $reportPath -Encoding UTF8
}

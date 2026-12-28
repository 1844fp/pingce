from pathlib import Path


def test_repair_is_explicit_no_restart_and_no_reset():
    script = (Path(__file__).resolve().parents[1] / 'scripts/repair_windows_container_prerequisites.ps1').read_text(encoding='utf-8')
    assert 'param([switch]$Apply)' in script
    assert "if (-not $report.administrator)" in script
    assert 'Enable-WindowsOptionalFeature -Online -FeatureName $feature -All -NoRestart' in script
    assert "hypervisorlaunchtype auto" in script
    assert 'features_after' in script and 'boot_policy_after' in script
    for prohibited in ('Restart-Computer', 'shutdown.exe', '--unregister', 'docker system prune', 'Remove-Item'):
        assert prohibited not in script

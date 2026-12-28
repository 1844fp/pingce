"""Fixed local observer bridge; payload cannot provide observer events."""
import json
import subprocess
from pathlib import Path


def observe(scenario='references'):
    if scenario not in ('references', 'search_error', 'cancelled', 'missing_material'):
        raise ValueError('unsupported observer scenario')
    process = subprocess.run(['node', str(Path(__file__).with_suffix('.mjs'))],
                             input=json.dumps({'scenario': scenario}), text=True,
                             encoding='utf-8', capture_output=True, timeout=30, check=True)
    return json.loads(process.stdout)

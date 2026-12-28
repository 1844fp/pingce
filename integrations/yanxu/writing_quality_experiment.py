"""Execute fixed synthetic inputs against read-only writing business modules."""
import json
from pathlib import Path
import subprocess


def run_experiment():
    script=Path(__file__).with_suffix('.mjs')
    completed=subprocess.run(['node',str(script)],cwd=script.parents[2],capture_output=True,
                             text=True,encoding='utf-8',timeout=30,check=True)
    return json.loads(completed.stdout)

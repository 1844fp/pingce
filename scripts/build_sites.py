"""Build three independent web artifacts from the shared UI engine."""
import os
from pathlib import Path
import shutil
import subprocess
ROOT=Path(__file__).resolve().parents[1]


def main():
    npm=shutil.which('npm.cmd' if os.name=='nt' else 'npm')
    if not npm:raise SystemExit('npm is required')
    for profile in ('hub','writing','data'):
        directory='dist' if profile=='hub' else 'dist-'+profile
        subprocess.run([npm,'run','build','--','--outDir',directory],cwd=ROOT/'apps/web',env={**os.environ,'VITE_EVAL_PROFILE':profile},check=True)


if __name__=='__main__':main()

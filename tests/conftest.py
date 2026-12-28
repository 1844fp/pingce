"""Set isolation before any application import during test collection."""
import os
import tempfile
from pathlib import Path

WORK=Path(__file__).resolve().parents[1]/'work'
WORK.mkdir(exist_ok=True)
os.environ['EVAL_DB']=os.path.join(tempfile.mkdtemp(prefix='eval-tests-',dir=WORK),'test.db')


def pytest_configure(config):
    # Keep default pytest artifacts inside the user's permanent project root as well.
    if not config.option.basetemp:
        config.option.basetemp=tempfile.mkdtemp(prefix='pytest-',dir=WORK)

"""Create a disposable PostgreSQL cluster with an isolated loopback listener."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time


@contextmanager
def ascii_path(path):
    if os.name != 'nt' or str(path).isascii():
        yield path
        return
    for drive in 'ZYXWVUT':
        alias = f'{drive}:'
        if Path(alias + '/').exists():
            continue
        result = subprocess.run(['subst', alias, str(path)], capture_output=True, timeout=5)
        if result.returncode == 0:
            try:
                yield Path(alias + '/')
            finally:
                subprocess.run(['subst', alias, '/D'], capture_output=True, check=True, timeout=5)
            return
    raise ValueError('No temporary ASCII drive mapping available for PostgreSQL')


@contextmanager
def warehouse(directory, business, env):
    executable = shutil.which('initdb')
    binary_directory = Path(executable).parent if executable else business / 'work/postgres-runtime/pgsql/bin'
    suffix = '.exe' if os.name == 'nt' else ''
    if not all((binary_directory / (name + suffix)).is_file()
               for name in ('initdb', 'postgres', 'pg_ctl', 'pg_isready')):
        raise ValueError('Isolated PostgreSQL binaries unavailable')
    password = secrets.token_hex(24)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    with ExitStack() as stack:
        work = stack.enter_context(ascii_path(directory))
        # Keep bin and share on the same mapped installation root.
        install = stack.enter_context(ascii_path(binary_directory.parent))
        data = work / 'warehouse'
        pid_file = data / 'postmaster.pid'
        password_file = work / 'init-password'
        password_file.write_text(password + '\n', encoding='ascii')
        command_env = dict(env, TEMP=str(work), TMP=str(work), PGPASSWORD=password)

        def run(name, *args, timeout=30):
            result = subprocess.run([str(install / 'bin' / (name + suffix)), *map(str, args)],
                                    cwd=work, env=command_env, capture_output=True, timeout=timeout)
            if result.returncode:
                raise ValueError(f'Isolated PostgreSQL {name} failed')

        process = None
        try:
            run('initdb', '-D', data, '-U', 'eval_owner', '--pwfile', password_file,
                '-A', 'scram-sha-256', '--encoding=UTF8', '--locale=C')
            password_file.unlink()
            with (work / 'warehouse.log').open('wb') as log:
                process = subprocess.Popen([str(install / 'bin' / ('postgres' + suffix)), '-D', str(data),
                                            '-h', '127.0.0.1', '-p', str(port), '-k', ''],
                                           cwd=work, env=command_env, stdout=log, stderr=subprocess.STDOUT)
                deadline = time.monotonic() + 15
                while True:
                    ready = subprocess.run([str(install / 'bin' / ('pg_isready' + suffix)),
                                            '-h', '127.0.0.1', '-p', str(port), '-t', '1'],
                                           env=command_env, capture_output=True, timeout=3)
                    pid = pid_file.read_text(encoding='utf-8').splitlines() if pid_file.is_file() else []
                    if ready.returncode == 0 and process.poll() is None and pid[:1] == [str(process.pid)]:
                        break
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise ValueError('Isolated PostgreSQL did not start')
                    time.sleep(.1)
            yield f'postgresql://eval_owner:{password}@127.0.0.1:{port}/postgres'
        finally:
            password_file.unlink(missing_ok=True)
            if process is not None:
                try:
                    if process.poll() is None and pid_file.is_file():
                        run('pg_ctl', '-D', data, '-m', 'fast', '-t', 15, '-w', 'stop')
                finally:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=10)

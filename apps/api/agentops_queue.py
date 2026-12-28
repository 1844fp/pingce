"""Durable offline replays only. Run one or more workers with -m apps.api.agentops_queue."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from threading import Event, Thread
import time
from uuid import uuid4

from apps.api import agentops
from apps.api.audit import append as audit
from apps.api.profiles import profile

LEASE = 30
PENDING_LIMIT = 20
RUNNING_LIMIT = 2
MAX_ATTEMPTS = 2
clock = time.time


class Conflict(Exception):
    pass


class QueueFull(Exception):
    pass


def revision():
    paths = [agentops.RUNTIME / name for name in
             ('runtime.mts', 'repair.mts', 'package-lock.json', 'package.json')]
    return sha256(b''.join(sha256(p.read_bytes()).digest() for p in
                           paths + [Path(agentops.__file__), Path(__file__)])).hexdigest()


# A worker started before a code update must be restarted, even if the files now match the job.
LOADED_REVISION = revision()


@contextmanager
def transaction(write=True):
    from apps.api.main import connection
    with connection() as db:
        if write:
            db.execute('BEGIN IMMEDIATE')
        yield db


def _public(row):
    if row is None:
        return None
    return {k: row[k] for k in row.keys() if k != 'lease'}


def _read(db, project, rid):
    return db.execute('SELECT * FROM agentops_queue WHERE project=? AND request_id=?',
                      (project, rid)).fetchone()


def get(project, rid):
    with transaction(False) as db:
        return _public(_read(db, project, rid))


def recent(project):
    with transaction(False) as db:
        return [_public(r) for r in db.execute(
            'SELECT * FROM agentops_queue WHERE project=? ORDER BY created DESC, rowid DESC LIMIT 50',
            (project,))]


def enqueue(project, rid, priority, budget):
    with transaction() as db:
        prior = _read(db, project, rid)
        if prior is not None:
            if (prior['priority'], prior['budget_seconds']) != (priority, budget):
                raise Conflict
            return _public(prior)
        count = db.execute("""SELECT COUNT(*) FROM agentops_queue
                              WHERE project=? AND status IN ('RUNNING','QUEUED')""", (project,)).fetchone()[0]
        if count >= PENDING_LIMIT:
            raise QueueFull
        now = clock()
        db.execute("""INSERT INTO agentops_queue
            (project, request_id, priority, budget_seconds, revision, created, updated, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'QUEUED')""",
            (project, rid, priority, budget, LOADED_REVISION, now, now))
        audit(db, project, 'agentops.queued', rid, {'priority': priority, 'budget_seconds': budget})
        return _public(_read(db, project, rid))


def _transition(db, row, status, error=None, report_id=None):
    key = row['project'], row['request_id']
    db.execute("""UPDATE agentops_queue SET status=?, lease=NULL, expires=NULL,
                  updated=?, error=?, report_id=? WHERE project=? AND request_id=?""",
               (status, clock(), error, report_id, *key))
    audit(db, key[0], 'agentops.' + status.lower(), key[1],
          {'attempt': row['attempt'], 'error': error, 'report_id': report_id})


def cancel(project, rid):
    with transaction() as db:
        row = _read(db, project, rid)
        if row and row['status'] in ('QUEUED', 'RUNNING'):
            _transition(db, row, 'CANCELLED')
            return True
        return False


def claim():
    with transaction() as db:
        now = clock()
        expired = db.execute("""SELECT * FROM agentops_queue WHERE status='RUNNING'
                               AND (expires<=? OR deadline<=?)""", (now, now)).fetchall()
        for row in expired:
            if row['deadline'] <= now:
                _transition(db, row, 'ERROR', 'BUDGET_EXCEEDED')
            elif row['attempt'] >= MAX_ATTEMPTS:
                _transition(db, row, 'ERROR', 'LEASE_EXHAUSTED')
            else:
                _transition(db, row, 'QUEUED', 'LEASE_EXPIRED')
        for row in db.execute("""SELECT * FROM agentops_queue WHERE status='QUEUED'
                                AND deadline<=?""", (now,)).fetchall():
            _transition(db, row, 'ERROR', 'BUDGET_EXCEEDED')
        row = db.execute("""SELECT * FROM agentops_queue q WHERE q.status='QUEUED'
            AND (SELECT COUNT(*) FROM agentops_queue r WHERE r.status='RUNNING' AND r.project=q.project) < ?
            ORDER BY q.priority + CAST((? - q.created)/60 AS INTEGER) DESC, q.created, q.rowid LIMIT 1""",
            (RUNNING_LIMIT, now)).fetchone()
        if not row:
            return None
        key = row['project'], row['request_id']
        deadline = row['deadline'] or (now + row['budget_seconds'])
        db.execute("""UPDATE agentops_queue SET status='RUNNING', attempt=attempt+1, lease=?,
                      expires=?, updated=?, deadline=?, error=NULL WHERE project=? AND request_id=?""",
                   (uuid4().hex, min(deadline, now + LEASE), now, deadline, *key))
        audit(db, key[0], 'agentops.claimed', key[1], {'attempt': row['attempt'] + 1})
        return dict(_read(db, *key))


def _owns(db, job, now):
    row = _read(db, job['project'], job['request_id'])
    if not row or row['status'] != 'RUNNING' or row['lease'] != job['lease']:
        return False
    if now >= row['deadline']:
        _transition(db, row, 'ERROR', 'BUDGET_EXCEEDED')
        return False
    return now < row['expires']


def heartbeat(job):
    with transaction() as db:
        now = clock()
        if not _owns(db, job, now):
            return False
        db.execute("""UPDATE agentops_queue SET expires=MIN(?,deadline), updated=?
                      WHERE project=? AND request_id=?""",
                   (now + LEASE, now, job['project'], job['request_id']))
        return True


def finish(job, report=None, error=None):
    with transaction() as db:
        now = clock()
        if not _owns(db, job, now):
            return False
        if error:
            _transition(db, job, 'ERROR', error)
            return True
        if (report['status'] not in ('NEEDS_REVIEW', 'ERROR', 'CANCELLED')
                or report['release_approved'] is not False or report['model_calls'] != 0
                or report['mode'] != 'offline-replay'):
            raise ValueError('unexpected replay output')
        rid = str(uuid4())
        body = json.dumps(dict(report, request_id=job['request_id'], attempt=job['attempt']),
                          ensure_ascii=False, allow_nan=False)
        if len(body) > 2_000_000:
            raise ValueError('oversized replay')
        db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',
                   (rid, job['project'], 'agentops', '写作失败离线回放', body, now))
        audit(db, job['project'], 'agentops.created', rid, {'kind':'agentops'})
        _transition(db, job, report['status'], report_id=rid)
        return True


class _Cancellation(Event):
    """Fence the next stage immediately without interrupting an active subprocess."""
    def __init__(self, job):
        super().__init__()
        self.job = job

    def is_set(self):
        if super().is_set():
            return True
        with transaction(False) as db:
            row = _read(db, self.job['project'], self.job['request_id'])
            return (not row or row['lease'] != self.job['lease']
                    or row['expires'] <= clock())


def _keepalive(job, stop, cancelled):
    while not stop.wait(max(0.05, min(LEASE / 3, job['deadline'] - clock()))):
        try:
            if heartbeat(job):
                continue
        except sqlite3.Error:
            pass
        cancelled.set()
        return


def work_once():
    if profile() == 'data':
        raise RuntimeError('写作回放不能在数据站执行')
    job = claim()
    if job is None:
        return False
    stop, cancelled = Event(), _Cancellation(job)
    thread = Thread(target=_keepalive, args=(job, stop, cancelled), daemon=True)
    thread.start()
    try:
        if job['revision'] != LOADED_REVISION or revision() != LOADED_REVISION:
            finish(job, error='VERSION_CHANGED')
        else:
            report = agentops.run(cancelled)
            if revision() != LOADED_REVISION:
                finish(job, error='VERSION_CHANGED')
            else:
                finish(job, report)
    except Exception as exc:
        finish(job, error=type(exc).__name__)
    finally:
        stop.set()
        thread.join()
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    while True:
        busy = work_once()
        if args.once:
            break
        if not busy:
            time.sleep(1)


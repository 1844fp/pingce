"""Local revision admission ledger. Amounts are integer micro-CNY."""
import argparse
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 2**63-1:
        raise ValueError("invalid integer")
    return value


def digest(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{64}', value):
        raise ValueError("expected SHA-256 manuscript digest")
    return value


def initialize(path, budget, deadline):
    with transaction(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS policy (budget INTEGER, deadline INTEGER)')
        db.execute('''CREATE TABLE IF NOT EXISTS calls (
            request TEXT PRIMARY KEY, chapter TEXT NOT NULL, initial TEXT NOT NULL, reserved INTEGER NOT NULL,
            actual INTEGER, artifact TEXT, issues TEXT, stopped TEXT)''')
        desired = integer(budget), integer(deadline, 1)
        row = db.execute('SELECT budget,deadline FROM policy').fetchone()
        if row is None:
            db.execute('INSERT INTO policy VALUES(?,?)', desired)
        elif tuple(row) != desired:
            raise ValueError('policy already frozen')


def reserve(path, chapter, request, initial, estimate, *, now=None):
    """Only dispatch when granted=True. A repeated pending request needs reconciliation."""
    digest(initial)
    integer(estimate, 1)
    if not chapter.strip() or not request.strip():
        raise ValueError('chapter and request required')
    with transaction(path) as db:
        policy = db.execute('SELECT * FROM policy').fetchone()
        prior = db.execute('SELECT * FROM calls WHERE request=?', (request,)).fetchone()
        def decision(reason, granted=False):
            return dict(granted=granted, reason=reason, request=request, chapter=chapter)
        if prior:
            if (prior['chapter'], prior['initial'], prior['reserved']) != (chapter, initial, estimate):
                raise ValueError('request identity conflict')
            return decision('already_reserved' if prior['actual'] is None else 'already_settled')
        if (time.time() if now is None else now) >= policy['deadline']:
            return decision('deadline')
        if db.execute('SELECT 1 FROM calls WHERE actual > reserved LIMIT 1').fetchone():
            return decision('budget_estimate_breach')
        history = db.execute('SELECT * FROM calls WHERE chapter=? ORDER BY rowid', (chapter,)).fetchall()
        if history:
            last = history[-1]
            if last['actual'] is None:
                return decision('awaiting_reconciliation')
            if last['stopped']:
                return decision(last['stopped'])
            if last['artifact'] != initial:
                raise ValueError('input does not match latest revision')
        if len(history) >= 2:
            return decision('revision_limit')
        consumed = sum(row[0] for row in db.execute('SELECT COALESCE(actual,reserved) FROM calls'))
        if consumed + estimate > policy['budget']:
            return decision('budget')
        db.execute('INSERT INTO calls(request,chapter,initial,reserved) VALUES(?,?,?,?)',
                   (request,chapter,initial,estimate))
        return decision('reserved', True)


def settle(path, request, actual, artifact, issues):
    integer(actual)
    digest(artifact)
    if not isinstance(issues,list) or any(not isinstance(i,str) or not i.strip() for i in issues):
        raise ValueError('issues must be a list of identifiers')
    encoded = json.dumps(sorted(set(issues)), ensure_ascii=False)
    with transaction(path) as db:
        row = db.execute('SELECT * FROM calls WHERE request=?', (request,)).fetchone()
        if row is None:
            raise ValueError('unknown reservation')
        if row['actual'] is not None:
            if (row['actual'],row['artifact'],row['issues']) != (actual, artifact, encoded):
                raise ValueError('settlement conflict')
            return dict(request=request, stopped=row['stopped'])
        previous = db.execute('SELECT issues FROM calls WHERE chapter=? AND actual IS NOT NULL ORDER BY rowid DESC LIMIT 1',
                              (row['chapter'],)).fetchone()
        reason = None
        if actual > row['reserved']:
            reason = 'estimate_exceeded'
        elif not issues:
            reason = 'issues_closed'
        elif artifact == row['initial']:
            reason = 'unchanged_manuscript'
        elif previous and set(json.loads(previous['issues'])).intersection(issues):
            reason = 'unresolved_issue_repeated'
        elif previous:
            reason = 'revision_limit'
        db.execute('UPDATE calls SET actual=?,artifact=?,issues=?,stopped=? WHERE request=?',
                   (actual,artifact,encoded,reason,request))
        return dict(request=request, stopped=reason)


def run_revision(path, chapter, request, initial, estimate, execute):
    """Controlled local adapter. Exceptions retain the reservation for reconciliation."""
    decision = reserve(path, chapter, request, initial, estimate)
    if decision['granted']:
        result = execute()
        decision['settlement'] = settle(path, request, **result)
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db', type=Path)
    parser.add_argument('command', choices=['init','reserve','settle'])
    parser.add_argument('payload',type=Path,help='JSON object with command arguments')
    args = parser.parse_args()
    values = json.loads(args.payload.read_text(encoding='utf-8'))
    if 'now' in values:
        parser.error('deadline uses system time')
    result = {'init':initialize,'reserve':reserve,'settle':settle}[args.command](args.db,**values)
    print(json.dumps(result if result is not None else {'initialized':True}))


if __name__ == '__main__':
    main()

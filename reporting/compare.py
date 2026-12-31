"""Compare semantic multisets without guessing matches among ambiguous duplicates."""
import json
import os
import pathlib
import tempfile

from . import core
from .query import Report, encode


def compare_reports(before, after, destination, *, addresses=False):
    destination = pathlib.Path(destination)
    core.require(not destination.is_symlink(), 'output', 'linked comparison destination')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Report(before, addresses=addresses) as old, Report(after, addresses=addresses) as new:
        connection = old.db
        connection.execute('ATTACH DATABASE ? AS later', (str(new.path),))
        connection.executescript('''
            CREATE TEMP TABLE comparison(side INTEGER, key TEXT, payload TEXT, copies INTEGER,
                PRIMARY KEY(side,key,payload));
            INSERT INTO comparison SELECT 0,r.semantic_key,n.payload,count(*) FROM records r
                JOIN normalized n USING(id) GROUP BY r.semantic_key,n.payload;
            INSERT INTO comparison SELECT 1,r.semantic_key,n.payload,count(*) FROM later.records r
                JOIN later.normalized n USING(id) GROUP BY r.semantic_key,n.payload;
            CREATE TEMP TABLE remaining AS SELECT a.side,a.key,a.payload,
                a.copies-coalesce(b.copies,0) AS copies FROM comparison a
                LEFT JOIN comparison b ON b.side!=a.side AND a.key=b.key AND a.payload=b.payload
                WHERE a.copies>coalesce(b.copies,0);
            CREATE INDEX remaining_keys ON remaining(key,side);
        ''')
        result = dict(added=0, removed=0, changed=0, ambiguous_keys=0,
                      before_status=old.summary['status'], after_status=new.summary['status'])
        with tempfile.TemporaryDirectory(prefix='.report-diff-', dir=destination.parent) as temp:
            path = pathlib.Path(temp) / 'changes.jsonl'
            with path.open('w', encoding='utf-8', newline='\n') as stream:
                stream.write(encode(dict(kind='comparison', schema=1, include_addresses=addresses,
                                         before_scope=old.summary['header'].get('selection', 'all'),
                                         after_scope=new.summary['header'].get('selection', 'all'))) + '\n')
                for key, in connection.execute('SELECT DISTINCT key FROM remaining ORDER BY key'):
                    amounts = dict(connection.execute('SELECT side,sum(copies) FROM remaining WHERE key=? GROUP BY side', (key,)))
                    if amounts.get(0) == amounts.get(1) == 1:
                        previous = json.loads(connection.execute('SELECT payload FROM remaining WHERE key=? AND side=0', (key,)).fetchone()[0])
                        current = json.loads(connection.execute('SELECT payload FROM remaining WHERE key=? AND side=1', (key,)).fetchone()[0])
                        stream.write(encode(dict(change='changed', key=key, before=previous, after=current)) + '\n')
                        result['changed'] += 1
                    else:
                        ambiguous = 0 in amounts and 1 in amounts
                        result['ambiguous_keys'] += int(ambiguous)
                        for side, payload, copies in connection.execute('SELECT side,payload,copies FROM remaining WHERE key=? ORDER BY side,payload', (key,)):
                            change = 'added' if side else 'removed'
                            result[change] += copies
                            stream.write(encode(dict(change=change, key=key, record=json.loads(payload),
                                                     copies=copies, ambiguous_identity=ambiguous)) + '\n')
                stream.write(encode(dict(kind='summary', **result)) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            path.chmod(0o600)
            path.replace(destination)
        return result

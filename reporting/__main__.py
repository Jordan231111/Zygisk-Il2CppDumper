"""Offline declaration reporting, validation and interoperability."""
import argparse
import pathlib
import sqlite3
import sys

from . import core
from .compare import compare_reports
from .evidence import summarize_evidence
from .export import export_report
from .query import Report, Selection, create_index, encode


def selection_arguments(parser):
    for name in ('assembly', 'namespace', 'category', 'visibility', 'member', 'search'):
        parser.add_argument('--' + name)
    parser.add_argument('--warnings', action='store_true', default=None)


def get_selection(args):
    return Selection(**{name: getattr(args, name, None) for name in Selection.__dataclass_fields__})


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest='command', required=True)
    inspect = commands.add_parser('inspect', help='Validate a bundle or JSON Lines report and print its summary')
    inspect.add_argument('source', type=pathlib.Path)
    index = commands.add_parser('index', help='Validate and atomically create a SQLite index')
    index.add_argument('source', type=pathlib.Path)
    index.add_argument('destination', type=pathlib.Path)
    export = commands.add_parser('export', help='Create a new immutable offline export directory')
    export.add_argument('source', type=pathlib.Path)
    export.add_argument('destination', type=pathlib.Path)
    export.add_argument('--format', choices=('jsonl', 'csharp', 'csv', 'tsv', 'html', 'diagnostics'), default='jsonl')
    export.add_argument('--profile', choices=('structured', 'legacy', 'readable', 'diff', 'redacted', 'diagnostics'), default='structured')
    export.add_argument('--split', choices=('type', 'assembly', 'namespace'))
    export.add_argument('--workers', type=int, default=1)
    export.add_argument('--addresses', action='store_true')
    selection_arguments(export)
    query = commands.add_parser('query', help='Search selected declarations; owners remain available as context')
    query.add_argument('source', type=pathlib.Path)
    query.add_argument('--limit', type=int, default=100)
    query.add_argument('--offset', type=int, default=0)
    selection_arguments(query)
    compare = commands.add_parser('compare', help='Write semantic added, removed and changed records')
    compare.add_argument('before', type=pathlib.Path)
    compare.add_argument('after', type=pathlib.Path)
    compare.add_argument('destination', type=pathlib.Path)
    compare.add_argument('--addresses', action='store_true')
    evidence = commands.add_parser('evidence', help='Validate independent version evidence and identify conflicts')
    evidence.add_argument('source', type=pathlib.Path, help='JSON list of kind/value/origin/confidence objects')
    viewer = commands.add_parser('serve', help='Browse and search a report through a local browser')
    viewer.add_argument('source', type=pathlib.Path)
    viewer.add_argument('--port', type=int, default=0, help='Local port; zero chooses an available port')
    history = commands.add_parser('history', help='Add, list or explicitly prune numbered report history')
    actions = history.add_subparsers(dest='action', required=True)
    add = actions.add_parser('add')
    add.add_argument('source', type=pathlib.Path)
    add.add_argument('directory', type=pathlib.Path)
    listing = actions.add_parser('list')
    listing.add_argument('directory', type=pathlib.Path)
    prune = actions.add_parser('prune')
    prune.add_argument('directory', type=pathlib.Path)
    prune.add_argument('--keep', required=True, type=int)
    prune.add_argument('--dry-run', action='store_true')
    cleanup = actions.add_parser('cleanup')
    cleanup.add_argument('directory', type=pathlib.Path)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == 'inspect':
        result = core.inspect_report(args.source)
    elif args.command == 'index':
        result = create_index(args.source, args.destination)
    elif args.command == 'export':
        result = export_report(args.source, args.destination, format=args.format, profile=args.profile,
                               selection=get_selection(args), split=args.split, workers=args.workers,
                               addresses=args.addresses)
    elif args.command == 'query':
        core.require(core.integer(args.limit, 10000) and core.integer(args.offset), 'option', 'query bounds')
        with Report(args.source) as report:
            selected = report.select(get_selection(args))
            print(encode(dict(kind='selection', **selected)))
            rows = report.db.execute('''SELECT r.data FROM records r JOIN selected USING(id)
                JOIN normalized n USING(id) ORDER BY n.stable_id LIMIT ? OFFSET ?''', (args.limit, args.offset))
            for data, in rows:
                print(data)
        return 0
    elif args.command == 'compare':
        result = compare_reports(args.before, args.after, args.destination, addresses=args.addresses)
    elif args.command == 'serve':
        from .viewer import serve
        serve(args.source, args.port)
        return 0
    elif args.command == 'history':
        from .history import add_history, cleanup_history, entries, prune_history
        if args.action == 'add':
            result = add_history(args.source, args.directory)
        elif args.action == 'list':
            result = dict(entries=entries(args.directory))
        elif args.action == 'cleanup':
            result = cleanup_history(args.directory)
        else:
            result = prune_history(args.directory, args.keep, dry_run=args.dry_run)
    else:
        with core.checked_file(args.source, 1024 * 1024) as file:
            result = summarize_evidence(core.parse_json(file.read(1024 * 1024 + 1)))
    print(encode(result))
    if args.command == 'history' and (result.get('publication_failures') or
            (args.action == 'cleanup' and result.get('cleanup_failures'))):
        return 1
    return 0


def entry():
    try:
        return main()
    except KeyboardInterrupt:
        print(encode(dict(status='cancelled', stage='host')), file=sys.stderr)
        return 130
    except (core.ReportError, OSError, sqlite3.Error) as error:
        print(encode(dict(status='failed', stage=getattr(error, 'stage', 'host'), reason=str(error))), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(entry())

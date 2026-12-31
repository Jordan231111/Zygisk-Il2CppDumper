"""Offline declaration reporting, validation and interoperability."""
import argparse
import pathlib
import sqlite3
import sys

from . import core
from .compare import compare_reports
from .evidence import summarize_evidence
from .export import export_report
from .query import Report, Selection, encode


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
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == 'inspect':
        result = core.inspect_report(args.source)
    elif args.command == 'index':
        result = core.import_report(args.source, args.destination)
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
    else:
        with core.checked_file(args.source, 1024 * 1024) as file:
            result = summarize_evidence(core.parse_json(file.read(1024 * 1024 + 1)))
    print(encode(result))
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

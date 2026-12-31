"""Keep owner declarations and observed versions as independent evidence."""
import collections
import re

from . import core

KINDS = {'application-version', 'unity-editor-version', 'metadata-version',
         'runtime-layout', 'architecture', 'platform', 'report-schema'}
UNITY = re.compile(r'([0-9]+)\.([0-9]+)\.([0-9]+)([abfp])([0-9]+)')


def unity_order(value):
    match = UNITY.fullmatch(value)
    core.require(match is not None, 'evidence', f'invalid Unity version {value!r}')
    major, minor, patch, channel, revision = match.groups()
    return int(major), int(minor), int(patch), 'abfp'.index(channel), int(revision)


def summarize_evidence(records):
    core.require(isinstance(records, list) and len(records) <= 10000, 'evidence', 'evidence list limit')
    grouped = collections.defaultdict(list)
    for item in records:
        core.require(isinstance(item, dict) and isinstance(item.get('kind'), str) and
                     item['kind'] in KINDS, 'evidence', 'evidence kind')
        core.require(isinstance(item.get('value'), str) and 0 < len(item['value']) <= 256 and
                     isinstance(item.get('origin'), str) and 0 < len(item['origin']) <= 4096,
                     'evidence', 'value and origin required')
        core.require(item.get('confidence') in ('declared', 'observed', 'inferred', 'unverified'),
                     'evidence', 'confidence required')
        if item['kind'] == 'unity-editor-version':
            unity_order(item['value'])
        if item['kind'] == 'report-schema':
            core.require(item['value'].isdigit(), 'evidence', 'report schema number')
        grouped[item['kind']].append(item)
    result = {}
    for kind in sorted(KINDS):
        candidates = sorted(grouped[kind], key=lambda r: (unity_order(r['value']) if kind == 'unity-editor-version'
                            else (r['value'],), r['origin'], r['confidence']))
        values = {r['value'] for r in candidates}
        result[kind] = dict(state='conflicting' if len(values) > 1 else 'available' if values else 'absent',
                            candidates=candidates)
    return dict(evidence_schema=1, fields=result, qualification='version evidence does not establish runtime-layout compatibility')

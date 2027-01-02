"""Normalize explicit Crossref update-to and OpenAlex citing-work relations without raw identifiers."""
from __future__ import annotations
import hashlib
import json
from base64 import b64decode

PLUGIN_METADATA = {
    "name": "reference-relations",
    "version": "1.0.0",
    "description": "Crossref 更新与 OpenAlex 引用关系归一化（显式关系、仅输出哈希键）",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}


def _key(value):
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()[:16]


def crossref_relations(document):
    message = document.get('message') if isinstance(document, dict) else None
    items = message.get('items') if isinstance(message, dict) else None
    if not isinstance(items, list):
        raise ValueError('Crossref work-list requires message.items')
    rows = []
    for i, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get('DOI'), str):
            raise ValueError('Crossref item requires DOI')
        links = item.get('update-to') or []
        if not isinstance(links, list):
            raise ValueError('Crossref update-to must be an array')
        for j, link in enumerate(links):
            if not isinstance(link, dict) or not isinstance(link.get('DOI'), str):
                raise ValueError('Crossref update-to requires target DOI')
            rows.append({
                'source': 'crossref', 'relation': 'update_to',
                'event': str(link.get('type') or 'unknown'),
                'asserted_by': str(link.get('source') or 'unknown'),
                'update_key': _key(item['DOI']), 'target_key': _key(link['DOI']),
                'item_index': i, 'assertion_index': j,
            })
    return rows


def openalex_relations(document):
    results = document.get('results') if isinstance(document, dict) else None
    if not isinstance(results, list):
        raise ValueError('OpenAlex page requires results')
    rows = []
    for i, item in enumerate(results):
        if not isinstance(item, dict) or not isinstance(item.get('id'), str):
            raise ValueError('OpenAlex result requires id')
        rows.append({
            'source': 'openalex', 'relation': 'cites', 'event': 'citation',
            'cited_work_key': _key(item['id']), 'has_doi': isinstance(item.get('doi'), str),
            'item_index': i,
        })
    return rows


def classify(document, options):
    kind = (options or {}).get('kind')
    if kind == 'crossref_updates' or (not kind and isinstance(document, dict) and 'message' in document):
        return crossref_relations(document)
    if kind == 'openalex_citations' or (not kind and isinstance(document, dict) and 'results' in document):
        return openalex_relations(document)
    raise ValueError('unknown relation page kind')


def handle(operation, payload):
    if operation != 'processor.process':
        return {'operation': operation}
    result = payload['result']
    document = json.loads(b64decode(result['body_b64'], validate=True))
    rows = classify(document, payload.get('options') or {})
    url = result['final_url']
    return {'records': [{'source_url': url, 'record_type': 'reference_relation', 'data': row} for row in rows]}
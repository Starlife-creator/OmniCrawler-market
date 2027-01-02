"""Normalize event evidence (approval, schedule, prediction, actual, gap, withdrawal) without conflating stages."""
from __future__ import annotations
import json
from base64 import b64decode
from datetime import datetime

PLUGIN_METADATA = {
    "name": "event-workbench",
    "version": "1.0.0",
    "description": "事件证据工作台：分列批文/排班/预测/实绩/断流/撤回，保留覆盖与缺测，不把预测或断流当实绩/停运",
    "plugin_types": ["processor"],
    "permissions": [],
    "license": "MIT",
    "execution_mode": "subprocess",
    "dependencies": [],
}
STAGES = {'approval', 'schedule', 'prediction', 'actual', 'feed_gap', 'withdrawal', 'correction'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def observations(document):
    rows = document.get('observations') if isinstance(document, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('event-workbench requires a non-empty observations array')
    clean = []
    seen = set()
    for index, item in enumerate(rows):
        if not isinstance(item, dict):
            raise ValueError('observation must be an object')
        stage = item.get('stage')
        if stage not in STAGES:
            raise ValueError('unknown event stage')
        if not all(_text(item.get(k)) for k in ('event', 'lot', 'source', 'source_key', 'version', 'published_at')):
            raise ValueError('observation needs event, lot, source, source_key, version and published_at')
        try:
            published = datetime.fromisoformat(item['published_at'])
        except (TypeError, ValueError):
            raise ValueError('published_at must be ISO-8601') from None
        if published.tzinfo is None:
            raise ValueError('published_at requires timezone')
        trips = item.get('trips')
        if trips is not None and (type(trips) is not int or trips < 0):
            raise ValueError('trips must be a non-negative integer')
        hours = item.get('coverage_hours')
        service_hours = item.get('service_hours')
        for value in (hours, service_hours):
            if value is not None and (type(value) not in (int, float) or value < 0):
                raise ValueError('hours must be non-negative numbers')
        key = (item['event'], item['lot'], stage, item['source'], item['source_key'], item['version'], trips, hours, service_hours)
        if key in seen:
            continue
        seen.add(key)
        row = {'event': item['event'], 'lot': item['lot'], 'stage': stage,
               'source': item['source'], 'source_key': item['source_key'], 'version': item['version'],
               'published_at': item['published_at'], 'trips': trips,
               'coverage_hours': hours, 'service_hours': service_hours,
               'source_pointer': f'/observations/{index}'}
        for optional in ('material', 'replaces', 'locator'):
            if item.get(optional) is not None:
                row[optional] = item[optional]
        clean.append(row)
    return clean


def aggregate(rows):
    groups = {}
    for row in rows:
        groups.setdefault((row['event'], row['lot']), []).append(row)
    states = []
    intents = []
    for (event, lot), items in sorted(groups.items()):
        by_stage = {}
        for item in items:
            by_stage.setdefault(item['stage'], []).append(item)
        withdrawal = bool(by_stage.get('withdrawal'))
        approvals = by_stage.get('approval', [])
        schedules = by_stage.get('schedule', [])
        actuals = by_stage.get('actual', [])
        predictions = by_stage.get('prediction', [])
        gaps = by_stage.get('feed_gap', [])
        # Same source/key/version with differing content is a conflict, not a winner.
        identities = {}
        conflict = False
        for item in items:
            identity = (item['source'], item['source_key'], item['version'], item['stage'])
            signature = (item['trips'], item['coverage_hours'], item['service_hours'], item.get('material'))
            if identity in identities and identities[identity] != signature:
                conflict = True
            identities[identity] = signature
        scheduled_trips = sum(x['trips'] for x in schedules if x['trips'] is not None)
        actual_trips = sum(x['trips'] for x in actuals if x['trips'] is not None)
        coverage_hours = sum(x['coverage_hours'] for x in actuals if x['coverage_hours'] is not None)
        service_hours = max((x['service_hours'] for x in schedules if x['service_hours'] is not None), default=None)
        missing_hours = None if service_hours is None else max(0.0, service_hours - coverage_hours)
        missing_ratio = None if not service_hours else round(missing_hours / service_hours, 6)
        has_actual = bool(actuals) and any(x['trips'] is not None for x in actuals)
        stream_gap = bool(gaps) and not withdrawal
        if withdrawal:
            status = 'withdrawn'
        elif conflict:
            status = 'conflicting_versions'
        elif not approvals and not schedules and not actuals and not predictions:
            status = 'evidence_only'
        elif has_actual:
            status = 'partial_or_unknown' if stream_gap else 'actual_observed'
        elif stream_gap:
            status = 'stream_gap_unresolved'
        else:
            status = 'missing_actual_evidence'
        state = {'event': event, 'lot': lot, 'status': status,
                 'has_approval': bool(approvals), 'has_schedule': bool(schedules),
                 'has_actual': has_actual, 'prediction_count': len(predictions),
                 'scheduled_trips': scheduled_trips if schedules else None,
                 'actual_trips': actual_trips if has_actual else None,
                 'delta_trips': (actual_trips - scheduled_trips) if has_actual and schedules else None,
                 'coverage_hours': coverage_hours if actuals else None,
                 'service_hours': service_hours, 'missing_hours': missing_hours,
                 'missing_ratio': missing_ratio,
                 'stream_gap_unresolved': stream_gap, 'suspended': False,
                 'withdrawn': withdrawal, 'conflict': conflict}
        states.append(state)
        material = 'actual_performance'
        if withdrawal:
            intents.append({'event': event, 'lot': lot, 'material': material, 'state': 'closed', 'reason': 'withdrawn'})
        elif has_actual:
            intents.append({'event': event, 'lot': lot, 'material': material, 'state': 'matched', 'reason': 'actual_observed'})
        else:
            intents.append({'event': event, 'lot': lot, 'material': material, 'state': 'waiting',
                            'reason': 'missing_actual_evidence' if not stream_gap else 'stream_gap'})
    return states, intents


def handle(operation, payload):
    if operation != 'processor.process':
        return {'operation': operation}
    result = payload['result']
    document = json.loads(b64decode(result['body_b64'], validate=True))
    rows = observations(document)
    states, intents = aggregate(rows)
    url = result['final_url']
    out = [{'source_url': url, 'record_type': 'event_observation', 'data': row} for row in rows]
    out += [{'source_url': url, 'record_type': 'event_status', 'data': state} for state in states]
    out += [{'source_url': url, 'record_type': 'event_intent', 'data': intent} for intent in intents]
    return {'records': out}
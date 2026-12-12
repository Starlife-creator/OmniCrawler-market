"""Unsigned local eForms ContractNotice observations -> OmniCrawler revision preview."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from uuid import UUID

from defusedxml.ElementTree import fromstring

_UBL = "urn:oasis:names:specification:ubl:schema:xsd:"
_EF = "http://data.europa.eu/p27/eforms-ubl-"
NS = {
    "cn": _UBL + "ContractNotice-2",
    "cac": _UBL + "CommonAggregateComponents-2",
    "cbc": _UBL + "CommonBasicComponents-2",
    "ext": _UBL + "CommonExtensionComponents-2",
    "efext": _EF + "extensions/1",
    "efac": _EF + "extension-aggregate-components/1",
    "efbc": _EF + "extension-basic-components/1",
}
_ROOT = "/cn:ContractNotice"
_EXT = "ext:UBLExtensions/ext:UBLExtension"
_CHANGES = "ext:ExtensionContent/efext:EformsExtension/efac:Changes"
_LOT = "cac:ProcurementProjectLot"
_MAX_XML = 8 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024
_ZONE = r"(Z|[+-](?:0[0-9]|1[0-3]):[0-5][0-9]|[+-]14:00)?"
_EVENTS = {
    "deadline": ("cac:TenderSubmissionDeadlinePeriod", "cbc:EndDate", "cbc:EndTime"),
    "opening": ("cac:OpenTenderEvent", "cbc:OccurrenceDate", "cbc:OccurrenceTime"),
}


def _single(node, path, required=False):
    matches = node.findall(path, NS) if node is not None else []
    if len(matches) > 1 or (not matches and required):
        raise ValueError(f"Expected exactly one {path}, got {len(matches)}")
    return matches[0] if matches else None


def _field(node, path, prefix, *, required=False, scheme=None):
    item = _single(node, path, required)
    if item is None:
        return None
    if scheme and item.get("schemeName") != scheme:
        raise ValueError(f"Unexpected scheme for {prefix}/{path}")
    text = item.text or ""
    if len(item) or not text or text != text.strip() or len(text) > 256:
        raise ValueError(f"Invalid literal at {prefix}/{path}")
    return {"raw": text, "xpath": f"{prefix}/{path}"}


def _event(process, prefix, spec):
    event, date, time = spec
    node = _single(process, event)
    path = f"{prefix}/cac:TenderingProcess/{event}"
    day = _field(node, date, path)
    clock = _field(node, time, path)
    result = {"date": day, "time": clock, "value": None}
    if not day or not clock:
        return result
    # eForms can put offsets on both literals. Preserve them and never infer a zone.
    d = re.fullmatch(r"(\d{4}-\d{2}-\d{2})" + _ZONE, day["raw"])
    t = re.fullmatch(r"\d{2}:\d{2}:\d{2}(?:\.\d+)?" + _ZONE, clock["raw"])
    if not d or not t:
        raise ValueError(f"Invalid date/time at {path}")
    if not t[1] or "-00:00" in (d[2], t[1]):
        return result
    if d[2] and d[2].replace("Z", "+00:00") != t[1].replace("Z", "+00:00"):
        raise ValueError(f"Inconsistent date/time offsets at {path}")
    value = f"{d[1]}T{clock['raw']}"
    datetime.fromisoformat(value)  # Validate even though the original spelling is kept.
    result["value"] = value
    return result


def _instant(value):
    # datetime compares aware instants; retain any precision beyond microseconds too.
    fraction = re.search(r"\.([0-9]+)", value)
    return datetime.fromisoformat(value), (fraction[1][6:].rstrip("0") if fraction else "")


def observe(source: str, xml: bytes) -> dict:
    """Extract a narrow, namespace-qualified subset, not full XSD or signature validation."""
    if not source or source != source.strip() or len(source) > 2048:
        raise ValueError("Provide a short, non-empty source reference")
    if len(xml) > _MAX_XML:
        raise ValueError("XML exceeds 8 MiB")
    root = fromstring(xml, forbid_dtd=True)
    if root.tag != f"{{{NS['cn']}}}ContractNotice":
        raise ValueError("Expected UBL ContractNotice")
    notice = _field(root, "cbc:ID", _ROOT, required=True, scheme="notice-id")
    version = _field(root, "cbc:VersionID", _ROOT, required=True)
    procedure = _field(root, "cbc:ContractFolderID", _ROOT, required=True)
    revision = f"{notice['raw']}-{version['raw']}"
    for value in (procedure["raw"], notice["raw"]):
        identifier = UUID(value)
        if identifier.version != 4 or str(identifier) != value.lower():
            raise ValueError("Expected a canonical v4 UUID")
    if not re.fullmatch(r"(?!00)[0-9]{2}", version["raw"]):
        raise ValueError("Expected a two-digit positive notice version")
    parent = None
    sections = []
    _single(root, "ext:UBLExtensions")
    for i, ext in enumerate(root.findall(_EXT, NS), 1):
        changes = _single(ext, _CHANGES)
        if changes is None:
            continue
        if parent is not None:
            raise ValueError("Ambiguous eForms Changes")
        prefix = f"{_ROOT}/{_EXT}[{i}]/{_CHANGES}"
        parent = _field(changes, "efbc:ChangedNoticeIdentifier", prefix,
                        required=True, scheme="notice-id-ref")
        for j, change in enumerate(changes.findall("efac:Change", NS), 1):
            for k, section in enumerate(change.findall("efac:ChangedSection", NS), 1):
                where = f"{prefix}/efac:Change[{j}]/efac:ChangedSection[{k}]"
                sections.append(_field(section, "efbc:ChangedSectionIdentifier", where, required=True))
    lots = {}
    for i, lot in enumerate(root.findall(_LOT, NS), 1):
        prefix = f"{_ROOT}/{_LOT}[{i}]"
        identity = _field(lot, "cbc:ID", prefix, required=True, scheme="Lot")
        if not re.fullmatch(r"LOT-[0-9]{4}", identity["raw"]):
            raise ValueError("Expected a lot identifier")
        if identity["raw"] in lots:
            raise ValueError("Duplicate lot")
        process = _single(lot, "cac:TenderingProcess")
        lots[identity["raw"]] = {
            "id": identity,
            **{name: _event(process, prefix, spec) for name, spec in _EVENTS.items()},
        }
    if not 1 <= len(lots) <= 2000:
        raise ValueError("Expected one to 2000 lots")
    return {
        "evidence": {"source": source, "sha256": hashlib.sha256(xml).hexdigest()},
        "procedure": procedure, "notice": notice, "version": version, "revision": revision,
        "predecessor": parent, "changed_sections": sections, "lots": lots,
    }


def adapt(sources: Iterable[tuple[str, bytes]]) -> dict:
    """Consume one explicit baseline then its direct successors in order. Never sort by date."""
    observations = []
    total = 0
    for source, xml in sources:
        total += len(xml)
        if len(observations) >= 512 or total > _MAX_TOTAL:
            raise ValueError("Expected at most 512 snapshots and 128 MiB total")
        observations.append(observe(source, xml))
    if not observations:
        raise ValueError("Expected a baseline")
    procedure = observations[0]["procedure"]["raw"]
    revisions, skipped = [], []
    seen = set()
    previous = None
    for obs in observations:
        revision = obs["revision"]
        parent = obs["predecessor"]["raw"] if obs["predecessor"] else None
        if (obs["procedure"]["raw"] != procedure or revision in seen
                or parent != (previous["revision"] if previous else None)):
            raise ValueError("Expected one procedure, unique revisions and explicit direct predecessors")
        seen.add(revision)
        declared = {s["raw"] for s in obs["changed_sections"]}
        writes = []
        for lot, fields in obs["lots"].items():
            key = [procedure, lot]
            old = previous["lots"].get(lot) if previous else None
            values, locators = {}, {}
            for name in _EVENTS:
                event = fields[name]
                reason = None
                if event["value"] is None:
                    if not event["date"] and not event["time"] and not (old and old[name]["value"]):
                        continue
                    reason = "missing_date_time_or_zone"
                elif previous:
                    if not old or not old[name]["value"]:
                        reason = "no_comparable_prior_value"
                    elif _instant(old[name]["value"]) == _instant(event["value"]):
                        continue
                    elif lot not in declared:
                        reason = "lot_not_declared_changed"
                if reason:
                    skipped.append({"revision": revision, "key": key, "field": name, "reason": reason})
                else:
                    values[name] = event["value"]
                    locators[name] = f"{event['date']['xpath']} | {event['time']['xpath']}"
            if values:
                writes.append({"key": key, "values": values, "locators": locators})
        if previous:
            for lot in sorted(previous["lots"].keys() - obs["lots"].keys()):
                skipped.append({"revision": revision, "key": [procedure, lot], "reason": "missing_lot"})
            for section in sorted(declared - obs["lots"].keys()):
                skipped.append({"revision": revision, "section": section, "reason": "unmatched_section"})
        revisions.append({"revision": revision, "parent": parent, "evidence": obs["evidence"], "writes": writes})
        previous = obs
    bundle = {"schema_version": 1, "base_revision": observations[0]["revision"], "revisions": revisions}
    return {"bundle": bundle, "observations": observations, "skipped": skipped}


def _read(paths):
    for path in paths:
        with path.open("rb") as stream:
            yield path.name, stream.read(_MAX_XML + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", nargs="+", type=Path)
    parser.add_argument("--bundle-only", action="store_true", help="Print only the host preview JSON")
    args = parser.parse_args()
    result = adapt(_read(args.xml))
    if args.bundle_only and result["skipped"]:
        print(json.dumps({"skipped": result["skipped"]}), file=sys.stderr)
    payload = json.dumps(result["bundle"] if args.bundle_only else result, sort_keys=True)
    if args.bundle_only and len(payload) + 2 > 2 * 1024 * 1024:
        parser.error("Preview JSON exceeds host limit of 2 MiB")
    print(payload)


if __name__ == "__main__":
    main()

"""Run-local managed reports. No source URL, local filesystem path or unfiltered record fallback."""
from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json


class _Stream:
    def __init__(self, call, name, mime):
        self.call, self.name, self.mime = call, name, mime
        self.handle = None
        self.digest = hashlib.sha256()
        self.size = 0
        self.error = None
        self.buffer = bytearray()
        try:
            self.handle = call("artifact.stream.open", {"name": name, "media_type": mime})["handle"]
            if not self.handle:
                raise ValueError("no handle")
        except Exception:
            self.fail("open_failed")

    def fail(self, code):
        if self.handle:
            try:
                self.call("artifact.stream.abort", {"handle": self.handle})
            except Exception:
                pass
        self.handle, self.error = None, self.error or code
        self.buffer.clear()

    def append(self, text):
        if self.error:
            return
        raw = text.encode("utf-8")
        self.buffer.extend(raw)
        while len(self.buffer) >= 65536 and not self.error:
            self._flush(65536)

    def _flush(self, length):
        block = bytes(self.buffer[:length])
        del self.buffer[:length]
        try:
            written = self.call("artifact.stream.write", {
                "handle": self.handle, "content_b64": base64.b64encode(block).decode("ascii")})
            if written["written"] != len(block):
                raise ValueError("short write")
            self.digest.update(block)
            self.size += len(block)
        except Exception:
            self.fail("write_failed")

    def finish(self):
        if self.buffer:
            self._flush(len(self.buffer))
        if self.error:
            return {"status": "failed", "error": self.error}
        try:
            receipt = self.call("artifact.stream.commit", {"handle": self.handle})
            self.handle = None
            expected = self.digest.hexdigest()
            if (receipt["size"] != self.size or receipt["sha256"] != expected or
                    receipt["name"] != self.name or receipt["artifact_id"] != "sha256:" + expected or
                    receipt["media_type"] != self.mime):
                raise ValueError("invalid receipt")
            return {"status": "delivered", "name": self.name, "artifact_id": receipt["artifact_id"],
                    "sha256": expected, "size": self.size}
        except Exception:
            self.fail("commit_unconfirmed")
            return {"status": "failed", "error": self.error}


def _csv_row(cells):
    output = io.StringIO(newline="")
    safe = []
    for cell in cells:
        value = str(cell)
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\r", "\n", "\t")):
            value = "'" + value
        safe.append(value)
    csv.writer(output).writerow(safe)
    return output.getvalue()


def _html_row(cells):
    return "<tr>" + "".join("<td>" + html.escape(str(c)) + "</td>" for c in cells) + "</tr>\n"


def _record_pages(call, artifact_ids):
    query = {"limit": 64}
    while True:
        page = call("records.page", query)
        if not isinstance(page.get("records"), list) or "next_cursor" not in page:
            raise ValueError("invalid records page")
        own = []
        for record in page["records"]:
            data = record["data"]
            if (isinstance(data, dict) and data.get("report_source") == "academic-paper-downloader"
                    and isinstance(data.get("artifact_id"), str) and data["artifact_id"] in artifact_ids):
                # Do not export raw request payloads or project-wide DOI state.
                own.append({key: data.get(key, "") for key in ("doi", "title", "artifact_id", "verified")})
        # Rules address ORIGINAL field paths ("title", not "rows.0.title");
        # never wrap rows in a batch envelope or export unredacted fallback data.
        for item in own:
            row = call("privacy.redact", {"data": item})["data"]
            if not isinstance(row, dict):
                raise ValueError("invalid privacy projection")
            yield row
        cursor = page["next_cursor"]
        if cursor is None:
            return
        if not isinstance(cursor, str) or not cursor or cursor == query.get("cursor"):
            raise ValueError("invalid records cursor")
        query = {"limit": 64, "cursor": cursor}


def deliver(call, run_id, artifact_ids, failures):
    """Emit two independent broker receipts and a machine-readable status; never infer success."""
    stem = "apd-report-" + hashlib.sha256(run_id.encode()).hexdigest()[:20]
    csv_stream = _Stream(call, stem + ".csv", "text/csv")
    html_stream = _Stream(call, stem + ".html", "text/html")
    verified = unverified = 0
    csv_stream.append("\ufeff" + _csv_row(("DOI", "Title", "Artifact", "Status")))
    html_stream.append("<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><title>Academic downloads</title>"
                       "<h1>Academic downloads</h1><table><thead><tr><th>DOI</th><th>Title</th><th>Artifact</th>"
                       "<th>Status</th></tr></thead><tbody>\n")
    complete = False
    try:
        for row in _record_pages(call, artifact_ids):
            ok = row.get("verified") is True
            verified += int(ok)
            unverified += int(not ok)
            cells = (row.get("doi", ""), row.get("title", ""), row.get("artifact_id", ""),
                     "SUCCESS" if ok else "UNVERIFIED")
            csv_stream.append(_csv_row(cells))
            html_stream.append(_html_row(cells))
        for kind, count in sorted(failures.items()):
            cells = ("", "", "", f"FAILED {kind}: {count}")
            csv_stream.append(_csv_row(cells))
            html_stream.append(_html_row(cells))
        html_stream.append("</tbody></table></html>\n")
        complete = True
    except Exception:
        csv_stream.fail("records_or_privacy_unavailable")
        html_stream.fail("records_or_privacy_unavailable")
    files = {"csv": csv_stream.finish(), "html": html_stream.finish()}
    n = sum(f["status"] == "delivered" for f in files.values())
    receipt = {"status": ("failed", "partial", "delivered")[n], "report_generated": n == 2,
               "scope": "current_run_delivered_records", "report_files": files, "counts_complete": complete,
               "success_count": verified if complete else None, "unverified_count": unverified if complete else None,
               "processor_error_counts": dict(failures)}
    # Hook return values are not yet displayed by all hosts; retain a small readable receipt.
    receipt_stream = _Stream(call, stem + "-receipt.json", "application/json")
    receipt_stream.append(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    receipt["receipt_file"] = receipt_stream.finish()
    try:
        receipt["receipt_in_state"] = call("state.set", {
            "key": "apd_report_" + stem.removeprefix("apd-report-"), "value": receipt.copy()})["saved"] is True
    except Exception:
        receipt["receipt_in_state"] = False
    return receipt

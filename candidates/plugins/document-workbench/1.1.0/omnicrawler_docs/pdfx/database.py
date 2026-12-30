from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .utils import utcnow

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    primary_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    page_count INTEGER,
    is_encrypted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ingested',
    document_type TEXT,
    text_page_count INTEGER NOT NULL DEFAULT 0,
    ocr_page_count INTEGER NOT NULL DEFAULT 0,
    candidate_page_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    parser_version TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    source_path TEXT NOT NULL UNIQUE,
    source_url TEXT,
    source_meta_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pages (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    page_no INTEGER NOT NULL,
    width REAL,
    height REAL,
    native_text TEXT,
    ocr_text TEXT,
    final_text TEXT,
    parse_method TEXT,
    printable_chars INTEGER NOT NULL DEFAULT 0,
    garbled_ratio REAL NOT NULL DEFAULT 0,
    needs_ocr INTEGER NOT NULL DEFAULT 0,
    ocr_status TEXT NOT NULL DEFAULT 'not_needed',
    ocr_confidence REAL,
    ocr_structure_json TEXT,
    candidate_score REAL NOT NULL DEFAULT 0,
    is_candidate INTEGER NOT NULL DEFAULT 0,
    evidence_json TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (doc_id, page_no)
);

CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    record_index INTEGER NOT NULL,
    extraction_method TEXT NOT NULL,
    confidence REAL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    validation_status TEXT NOT NULL DEFAULT 'pending',
    validation_messages TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(doc_id, record_index)
);

CREATE TABLE IF NOT EXISTS record_page_groups (
    record_id TEXT PRIMARY KEY REFERENCES records(record_id) ON DELETE CASCADE,
    group_index INTEGER NOT NULL CHECK(group_index > 0),
    first_page INTEGER NOT NULL CHECK(first_page > 0),
    last_page INTEGER NOT NULL CHECK(last_page >= first_page)
);

CREATE TABLE IF NOT EXISTS field_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT NOT NULL REFERENCES records(record_id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    raw_value TEXT,
    normalized_value TEXT,
    unit TEXT,
    page_no INTEGER,
    evidence TEXT,
    extraction_method TEXT,
    confidence REAL,
    validation_status TEXT NOT NULL DEFAULT 'pending',
    UNIQUE(record_id, field_name)
);

CREATE TABLE IF NOT EXISTS field_regions (
    record_id TEXT NOT NULL REFERENCES records(record_id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    region_json TEXT NOT NULL,
    PRIMARY KEY(record_id, field_name)
);

CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT,
    stage TEXT NOT NULL,
    error_type TEXT NOT NULL,
    message TEXT NOT NULL,
    retryable INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    command TEXT NOT NULL,
    config_path TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS extraction_dependencies (
    doc_id TEXT PRIMARY KEY REFERENCES documents(doc_id) ON DELETE CASCADE,
    digest TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processing_dependencies (
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    stage TEXT NOT NULL CHECK(stage IN ('parse','ocr')),
    digest TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(doc_id, stage)
);

CREATE TABLE IF NOT EXISTS dependency_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id TEXT,
    stage TEXT NOT NULL,
    action TEXT NOT NULL,
    old_digest TEXT,
    new_digest TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_identity (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    project_id TEXT NOT NULL
);
INSERT OR IGNORE INTO project_identity VALUES(1,lower(hex(randomblob(16))));

-- Historical observations survive source rebindings, removal and re-ingest.
CREATE TABLE IF NOT EXISTS source_observations (
    id INTEGER PRIMARY KEY,
    source_path TEXT NOT NULL,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    source_url TEXT,
    source_meta_json TEXT,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_observations_doc ON source_observations(doc_id);
CREATE INDEX IF NOT EXISTS idx_document_source_doc ON document_sources(doc_id);

CREATE TABLE IF NOT EXISTS record_revisions (
    record_id TEXT PRIMARY KEY REFERENCES records(record_id) ON DELETE CASCADE,
    revision TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS assign_record_revision AFTER INSERT ON records
BEGIN
    INSERT INTO record_revisions VALUES(NEW.record_id,lower(hex(randomblob(16))));
END;
INSERT OR IGNORE INTO record_revisions
    SELECT record_id,lower(hex(randomblob(16))) FROM records
    WHERE record_id NOT IN (SELECT record_id FROM record_revisions);
CREATE TABLE IF NOT EXISTS review_receipts (
    record_id TEXT NOT NULL,
    base_revision TEXT NOT NULL,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id),
    rules_digest TEXT NOT NULL,
    decision_hash TEXT NOT NULL,
    decision TEXT NOT NULL,
    before_json TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    PRIMARY KEY(record_id, base_revision)
);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_pages_ocr ON pages(needs_ocr, ocr_status);
CREATE INDEX IF NOT EXISTS idx_pages_candidate ON pages(doc_id, is_candidate);
CREATE INDEX IF NOT EXISTS idx_records_doc ON records(doc_id);
CREATE INDEX IF NOT EXISTS idx_field_values_name ON field_values(field_name);
"""


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=60, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA busy_timeout=60000")
        self.connection.executescript(SCHEMA)
        # D42：foreign_keys 独立设置（混在 executescript DDL 中的 PRAGMA 不生效），并断言读回
        self.connection.execute("PRAGMA foreign_keys=ON")
        assert self.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1, "foreign_keys 未启用"
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        page_columns = {row["name"] for row in self.connection.execute("PRAGMA table_info(pages)")}
        if "ocr_structure_json" not in page_columns:
            self.connection.execute("ALTER TABLE pages ADD COLUMN ocr_structure_json TEXT")
            self.connection.commit()
        columns = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(document_sources)")
        }
        if "source_meta_json" not in columns:
            self.connection.execute(
                "ALTER TABLE document_sources ADD COLUMN source_meta_json TEXT"
            )
            self.connection.commit()
        # D16：解析失败次数，超阈值置 parse_dead 排除（防永久损坏 PDF 无限重试/errors 膨胀）
        doc_columns = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(documents)")
        }
        if "attempt_count" not in doc_columns:
            self.connection.execute(
                "ALTER TABLE documents ADD COLUMN attempt_count INTEGER NOT NULL DEFAULT 0"
            )
            self.connection.commit()

        # Additive migration. Legacy rows remain readable until an explicit
        # ingest establishes the exact selection and snapshots existing bytes.
        with self.transaction() as conn:
            if "active" not in doc_columns:
                conn.execute("ALTER TABLE documents ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
                conn.execute("ALTER TABLE documents ADD COLUMN snapshot_path TEXT")
                conn.execute("ALTER TABLE documents ADD COLUMN metadata_json TEXT")
            if "active" not in columns:
                conn.execute("ALTER TABLE document_sources ADD COLUMN active INTEGER NOT NULL DEFAULT 1")
                conn.execute(
                    "INSERT INTO source_observations(source_path,doc_id,source_url,source_meta_json,observed_at) "
                    "SELECT source_path,doc_id,source_url,source_meta_json,created_at FROM document_sources"
                )
            # Each observed occurrence survives a rebind. A path is not a source
            # identity: two authorised links can refer to the same downloaded file.
            if not any(row["name"] == "active" for row in conn.execute("PRAGMA table_info(source_observations)")):
                conn.execute("ALTER TABLE source_observations ADD COLUMN active INTEGER NOT NULL DEFAULT 0")
                # Older databases only knew the last link per path. Do not treat
                # historic observations as additional sources of the current run.
                conn.execute("""
                    UPDATE source_observations SET active=1 WHERE id IN (
                        SELECT MAX(o.id) FROM source_observations o
                        JOIN document_sources s ON s.source_path=o.source_path AND s.doc_id=o.doc_id
                        WHERE s.active=1 AND s.source_url IS o.source_url GROUP BY s.source_path
                    )
                """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_active_sources
                ON source_observations(doc_id,source_path,source_url) WHERE active=1
            """)
            if not any(row["name"] == "input_revision" for row in conn.execute("PRAGMA table_info(review_receipts)")):
                conn.execute("ALTER TABLE review_receipts ADD COLUMN input_revision TEXT")
            if "layout_json" not in page_columns:
                conn.execute("ALTER TABLE pages ADD COLUMN layout_json TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_active_status ON documents(active,status)")
        # Temporary views follow the latest committed selection on every connection.
        self.connection.executescript("""
            CREATE TEMP VIEW active_documents AS SELECT * FROM documents WHERE active=1;
            CREATE TEMP VIEW active_sources AS SELECT * FROM source_observations WHERE active=1;
            CREATE TEMP VIEW source_bindings AS
                SELECT s.doc_id,s.source_path,s.source_url,s.source_path=d.primary_path AS is_primary,COUNT(*) AS copies
                FROM active_sources s JOIN active_documents d ON d.doc_id=s.doc_id
                GROUP BY s.doc_id,s.source_path,s.source_url;
            CREATE TEMP VIEW active_pages AS SELECT * FROM pages WHERE doc_id IN (SELECT doc_id FROM active_documents);
            CREATE TEMP VIEW active_records AS SELECT * FROM records WHERE doc_id IN (SELECT doc_id FROM active_documents);
            CREATE TEMP VIEW active_errors AS
                SELECT * FROM errors WHERE doc_id IS NULL OR doc_id IN (SELECT doc_id FROM active_documents);
            CREATE TEMP VIEW resettable AS
                SELECT doc_id FROM active_documents d WHERE NOT EXISTS(
                    SELECT 1 FROM records r WHERE r.doc_id=d.doc_id
                    AND r.review_status IN ('human_accepted','human_rejected')
                );
        """)

    @property
    def project_id(self) -> str:
        return self.connection.execute("SELECT project_id FROM project_identity WHERE singleton=1").fetchone()[0]

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *_args) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        # D41：写事务显式 BEGIN IMMEDIATE——多线程并发写不再随机 SQLITE_BUSY
        # （deferred 事务在写升级时竞争，busy_timeout 无效）
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield self.connection
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, params).fetchall())

    def iter_rows(
        self,
        sql: str,
        params: tuple[Any, ...] = (),
        *,
        fetch_size: int = 256,
    ) -> Iterator[sqlite3.Row]:
        """Stream a stable query snapshot in bounded batches.

        ``fetchall`` is still useful for genuinely small result sets.  Pipeline
        stages use this method for potentially unbounded document/page queues so
        their memory use depends on ``fetch_size`` rather than corpus size.
        """
        if fetch_size < 1:
            raise ValueError("fetch_size 必须大于等于1")
        cursor = self.connection.execute(sql, params)
        while batch := cursor.fetchmany(fetch_size):
            yield from batch

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        return self.connection.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        cursor = self.connection.execute(sql, params)
        self.connection.commit()
        return cursor

    def add_error(self, doc_id: str | None, stage: str, exc: Exception, retryable: bool = True) -> None:
        self.execute(
            "INSERT INTO errors(doc_id, stage, error_type, message, retryable, created_at) VALUES(?,?,?,?,?,?)",
            (doc_id, stage, type(exc).__name__, str(exc)[:4000], int(retryable), utcnow()),
        )

    def record_dependency(self, conn: sqlite3.Connection, doc_id: str, stage: str,
                          digest: str, action: str, old_digest: str | None = None) -> None:
        now = utcnow()
        conn.execute(
            "INSERT INTO processing_dependencies(doc_id,stage,digest,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(doc_id,stage) DO UPDATE SET digest=excluded.digest,updated_at=excluded.updated_at",
            (doc_id, stage, digest, now),
        )
        conn.execute(
            "INSERT INTO dependency_events(doc_id,stage,action,old_digest,new_digest,created_at) VALUES(?,?,?,?,?,?)",
            (doc_id, stage, action, old_digest, digest, now),
        )

    def protect_reviewed_page(self, conn: sqlite3.Connection, doc_id: str, page_no: int) -> bool:
        """Keep human-derived values even when a concurrent review races OCR."""
        reviewed = conn.execute(
            "SELECT 1 FROM records WHERE doc_id=? AND review_status IN ('human_accepted','human_rejected')",
            (doc_id,),
        ).fetchone()
        if not reviewed:
            return False
        conn.execute(
            "INSERT INTO dependency_events(doc_id,stage,action,created_at) VALUES(?,'ocr','protected_review',?)",
            (doc_id, utcnow()),
        )
        return True

    def reset_stage(self, stage: str) -> None:
        now = utcnow()
        with self.transaction() as conn:
            if stage == "parse":
                conn.execute("DELETE FROM records WHERE doc_id IN (SELECT doc_id FROM resettable)")
                conn.execute("DELETE FROM pages WHERE doc_id IN (SELECT doc_id FROM resettable)")
                conn.execute(
                    """UPDATE documents SET status='ingested', error=NULL,
                           document_type=NULL, text_page_count=0, ocr_page_count=0,
                           candidate_page_count=0, parser_version=NULL, updated_at=?
                       WHERE doc_id IN (SELECT doc_id FROM resettable) AND status NOT IN ('invalid','needs_password')""",
                    (now,),
                )
            elif stage == "ocr":
                conn.execute("DELETE FROM records WHERE doc_id IN (SELECT doc_id FROM resettable)")
                conn.execute(
                    """UPDATE pages SET ocr_text=NULL, final_text=native_text,
                           parse_method='native',
                           ocr_status=CASE WHEN needs_ocr=1 THEN 'pending' ELSE 'not_needed' END,
                           ocr_confidence=NULL, ocr_structure_json=NULL, candidate_score=0, is_candidate=0,
                           evidence_json=NULL, updated_at=? WHERE doc_id IN (SELECT doc_id FROM resettable)""",
                    (now,),
                )
                conn.execute(
                    """UPDATE documents SET
                           status=CASE
                               WHEN EXISTS(
                                   SELECT 1 FROM pages p
                                   WHERE p.doc_id=documents.doc_id AND p.needs_ocr=1
                               ) THEN 'parsed_native'
                               ELSE 'parsed'
                           END,
                           document_type=NULL, ocr_page_count=0,
                           candidate_page_count=0, updated_at=?
                       WHERE doc_id IN (SELECT doc_id FROM resettable) AND EXISTS(
                           SELECT 1 FROM pages p WHERE p.doc_id=documents.doc_id
                       )""",
                    (now,),
                )
            elif stage == "extract":
                conn.execute("DELETE FROM records WHERE doc_id IN (SELECT doc_id FROM resettable)")
                conn.execute(
                    """UPDATE pages SET candidate_score=0, is_candidate=0,
                           evidence_json=NULL, updated_at=? WHERE doc_id IN (SELECT doc_id FROM resettable)""",
                    (now,),
                )
                conn.execute(
                    """UPDATE documents SET
                           status=CASE
                               WHEN EXISTS(
                                   SELECT 1 FROM pages p
                                   WHERE p.doc_id=documents.doc_id
                                     AND p.needs_ocr=1 AND p.ocr_status!='done'
                               ) THEN CASE
                                   WHEN EXISTS(
                                       SELECT 1 FROM pages p
                                       WHERE p.doc_id=documents.doc_id
                                         AND p.ocr_status='done'
                                   ) THEN 'parsed_partial'
                                   ELSE 'parsed_native'
                               END
                               ELSE 'parsed'
                           END,
                           document_type=NULL, candidate_page_count=0, updated_at=?
                       WHERE doc_id IN (SELECT doc_id FROM resettable) AND EXISTS(
                           SELECT 1 FROM pages p WHERE p.doc_id=documents.doc_id
                       )""",
                    (now,),
                )
            else:
                raise ValueError("stage 必须是 parse、ocr 或 extract")

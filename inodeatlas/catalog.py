import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .capture import parse_capture
from .encoding import MAX_BODY, decode, encode, fingerprint
from .faults import Missing, Invalid
from .packs import is_pack, parse_pack


class Catalog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS captures ('
                         'id TEXT PRIMARY KEY, ended TEXT NOT NULL, summary BLOB NOT NULL, body BLOB NOT NULL)')
            conn.execute('CREATE INDEX IF NOT EXISTS capture_history ON captures(ended DESC, id)')

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            yield conn
        finally:
            conn.close()

    def import_capture(self, document):
        return self.publish(parse_capture(document))[0]

    def import_document(self, document):
        if is_pack(document):
            receipts = self.publish(*parse_pack(document))
            return {'id': receipts[-1]['id'], 'captures': receipts,
                    'created': any(receipt['created'] for receipt in receipts)}
        return self.import_capture(document)

    def publish(self, *captures):
        receipts = []
        with self.connection() as conn, conn:
            for capture in captures:
                data = capture.wire()
                if len(data) > MAX_BODY:
                    raise Invalid('规范化后的证据超过 32 MiB 上限')
                identity = fingerprint(data)
                cursor = conn.execute('INSERT OR IGNORE INTO captures VALUES (?, ?, ?, ?)',
                                      (identity, capture.ended, encode(capture.summary()), data))
                receipts.append({'id': identity, 'created': bool(cursor.rowcount)})
        return receipts

    def raw(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r'[0-9a-f]{64}', identity):
            raise Invalid('采集编号格式无效')
        with self.connection() as conn:
            row = conn.execute('SELECT body FROM captures WHERE id=?', (identity,)).fetchone()
        if row is None:
            raise Missing('找不到该采集')
        return row[0]

    def read(self, identity):
        return parse_capture(decode(self.raw(identity)))

    def history(self, limit=100, include=None):
        with self.connection() as conn:
            rows = list(conn.execute('SELECT id, summary FROM captures ORDER BY ended DESC, id LIMIT ?', (limit,)))
            if include and all(key != include for key, _ in rows):
                row = conn.execute('SELECT id, summary FROM captures WHERE id=?', (include,)).fetchone()
                if row:
                    rows.append(row)
            return [{'id': identity, **decode(data)} for identity, data in rows]

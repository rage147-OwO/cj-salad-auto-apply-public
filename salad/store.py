import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .schedule import DEFAULT_SETTINGS, now_kst, validate_settings


class Busy(Exception):
    pass


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                  id INTEGER PRIMARY KEY, mode TEXT NOT NULL, started TEXT NOT NULL,
                  finished TEXT, status TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
                  schedule_key TEXT UNIQUE, result TEXT NOT NULL DEFAULT '{}');
                CREATE UNIQUE INDEX IF NOT EXISTS single_active ON runs(status) WHERE status='running';
                CREATE TABLE IF NOT EXISTS bookings (
                  day TEXT PRIMARY KEY, status TEXT NOT NULL, order_id TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, body TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES(1, ?)", (json.dumps(DEFAULT_SETTINGS),))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _credential_cipher(self, create=False):
        from cryptography.fernet import Fernet

        key_path = self.path.with_name("credentials.key")
        if create and not key_path.exists():
            try:
                fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as key_file:
                    key_file.write(Fernet.generate_key())
        try:
            return Fernet(key_path.read_bytes())
        except (OSError, ValueError) as exc:
            raise ValueError("저장된 로그인 키를 읽을 수 없어요. 계정을 다시 저장해 주세요.") from exc

    def save_credentials(self, credentials):
        encrypted = self._credential_cipher(create=True).encrypt(
            json.dumps(credentials, ensure_ascii=False).encode("utf-8"))
        self.set_meta("credentials", encrypted.decode("ascii"))

    def credentials(self):
        from cryptography.fernet import InvalidToken

        encrypted = self.meta("credentials")
        if not encrypted:
            return None
        try:
            return json.loads(self._credential_cipher().decrypt(encrypted.encode("ascii")))
        except InvalidToken as exc:
            raise ValueError("저장된 계정을 읽을 수 없어요. 계정을 다시 저장해 주세요.") from exc

    def clear_credentials(self):
        with self.db() as db:
            db.execute("DELETE FROM meta WHERE key=?", ("credentials",))

    def settings(self):
        with self.db() as db:
            return json.loads(db.execute("SELECT body FROM settings WHERE id=1").fetchone()[0])

    def save_settings(self, settings):
        settings = validate_settings(settings)
        with self.db() as db:
            db.execute("UPDATE settings SET body=? WHERE id=1", (json.dumps(settings),))
        return settings

    def start_run(self, mode, schedule_key=None):
        try:
            with self.db() as db:
                cursor = db.execute("INSERT INTO runs(mode,started,status,schedule_key) VALUES(?,?,'running',?)",
                                    (mode, now_kst().isoformat(), schedule_key))
                return cursor.lastrowid
        except sqlite3.IntegrityError as exc:
            raise Busy("이미 실행 중이거나 이번 주 정기 실행을 처리했어요.") from exc

    def finish_run(self, run_id, status, message, result=None):
        with self.db() as db:
            db.execute("UPDATE runs SET finished=?,status=?,message=?,result=? WHERE id=?",
                       (now_kst().isoformat(), status, message,
                        json.dumps(result or {}, ensure_ascii=False), run_id))

    def recover_runs(self):
        with self.db() as db:
            db.execute("UPDATE runs SET status='interrupted',finished=?,message=? WHERE status='running'",
                       (now_kst().isoformat(), "서비스가 중단됐어요. 주문내역을 점검해 주세요."))

    def runs(self):
        with self.db() as db:
            rows = db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 30").fetchall()
        return [{**dict(row), "result": json.loads(row["result"])} for row in rows]

    def scheduled_run(self, key):
        with self.db() as db:
            row = db.execute("SELECT status, result FROM runs WHERE schedule_key=?", (key,)).fetchone()
        return {**dict(row), "result": json.loads(row["result"])} if row else None

    def weekly_runs(self, monday):
        with self.db() as db:
            rows = db.execute("SELECT * FROM runs WHERE mode='run' AND "
                              "(schedule_key=? OR schedule_key LIKE ?) ORDER BY id DESC",
                              (monday, monday + ":retry:%")).fetchall()
        return [{**dict(row), "result": json.loads(row["result"])} for row in rows]

    def latest_booking_result(self):
        with self.db() as db:
            rows = db.execute("SELECT result FROM runs WHERE mode IN ('check','login','run','status','cancel') "
                              "AND result != '{}' ORDER BY id DESC LIMIT 100").fetchall()
        latest = {}
        first = {}
        for row in rows:
            result = json.loads(row[0])
            if not first:
                first = result
            for day in result.get("days", []):
                latest.setdefault(day["date"], day)
        return {**first, "days": list(latest.values())} if first else {}

    def booking(self, day):
        with self.db() as db:
            row = db.execute("SELECT * FROM bookings WHERE day=?", (day,)).fetchone()
        return dict(row) if row else None

    def set_booking(self, day, status, order_id):
        with self.db() as db:
            db.execute("INSERT INTO bookings VALUES(?,?,?,?) ON CONFLICT(day) DO UPDATE SET "
                       "status=excluded.status,order_id=excluded.order_id,updated=excluded.updated",
                       (day, status, order_id, now_kst().isoformat()))

    def meta(self, key, default=None):
        with self.db() as db:
            row = db.execute("SELECT body FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_meta(self, key, value):
        with self.db() as db:
            db.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body",
                       (key, json.dumps(value, ensure_ascii=False)))

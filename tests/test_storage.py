import json
import os
import sqlite3
import tempfile
import threading
import unittest

from backend import agent6_storage as storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_path = storage.DB_PATH
        storage.DB_PATH = os.path.join(self.tmp.name, "test.db")
        storage.close_connection()
        storage.init_db()

    def tearDown(self):
        storage.close_connection()
        storage.DB_PATH = self.old_path
        self.tmp.cleanup()

    def test_legacy_migration_preserves_existing_rows(self):
        storage.close_connection()
        legacy = os.path.join(self.tmp.name, "legacy.db")
        conn = sqlite3.connect(legacy)
        conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO settings VALUES('temperature', '0.33')")
        conn.execute("CREATE TABLE characters(id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("INSERT INTO characters VALUES('keep-me', 'Existing Character')")
        conn.commit()
        conn.close()
        storage.DB_PATH = legacy
        storage.init_db()
        conn = storage.get_conn()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT name FROM characters WHERE id='keep-me'").fetchone()[0], "Existing Character")
            self.assertEqual(storage.get_settings()["temperature"], 0.33)
        finally:
            conn.close()

    def test_malformed_setting_falls_back_without_deleting_value(self):
        storage.connection().execute("INSERT INTO settings VALUES('temperature', '{bad json')")
        storage.connection().commit()
        self.assertEqual(storage.get_settings()["temperature"], storage.DEFAULT_SETTINGS["temperature"])
        raw = storage.connection().execute("SELECT value FROM settings WHERE key='temperature'").fetchone()[0]
        self.assertEqual(raw, "{bad json")

    def test_nested_transaction_rolls_back_inner_and_outer(self):
        conn = storage.connection()
        with self.assertRaises(RuntimeError):
            with storage.transaction(conn, immediate=True):
                conn.execute("INSERT INTO settings VALUES('outer', '1')")
                with self.assertRaises(ValueError):
                    with storage.transaction(conn):
                        conn.execute("INSERT INTO settings VALUES('inner', '2')")
                        raise ValueError("rollback savepoint")
                raise RuntimeError("rollback outer")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM settings WHERE key IN ('outer','inner')").fetchone()[0], 0)

    def test_parallel_threads_use_independent_connections(self):
        errors = []
        barrier = threading.Barrier(8)
        def worker(index):
            try:
                conn = storage.connection()
                barrier.wait(timeout=5)
                with storage.transaction(conn, immediate=True):
                    conn.execute("INSERT INTO settings VALUES(?, ?)", (f"thread-{index}", json.dumps(index)))
                storage.close_connection()
            except Exception as exc:
                errors.append(repr(exc))
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(timeout=10)
        self.assertFalse(errors, errors)
        self.assertEqual(storage.connection().execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'thread-%'").fetchone()[0], 8)

    def test_integrity_backup_and_recovery(self):
        storage.save_settings({"recovery_marker": "preserved"})
        backup = os.path.join(self.tmp.name, "backup.db")
        restored = os.path.join(self.tmp.name, "restored.db")
        storage.backup_database(backup)
        self.assertEqual(storage.integrity_check(), ["ok"])
        storage.recover_database(backup, restored)
        check = sqlite3.connect(restored)
        try:
            self.assertEqual(check.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(json.loads(check.execute("SELECT value FROM settings WHERE key='recovery_marker'").fetchone()[0]), "preserved")
        finally:
            check.close()


if __name__ == "__main__":
    unittest.main()

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from backend import agent6_storage as storage
from backend.agent1_cloud_inference import export_cloud_bundle, import_cloud_bundle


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
        fixture = Path(__file__).parent / "fixtures" / "legacy_schema_v0.sql"
        conn.executescript(fixture.read_text(encoding="utf-8"))
        conn.execute("INSERT INTO settings VALUES('temperature', '0.33')")
        conn.execute("INSERT INTO characters(id, name) VALUES('keep-me', 'Existing Character')")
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

    def test_legacy_fixture_migrates_without_changing_any_existing_rows(self):
        storage.close_connection()
        legacy = os.path.join(self.tmp.name, "fixture-legacy.db")
        conn = sqlite3.connect(legacy)
        fixture = os.path.join(os.path.dirname(__file__), "fixtures", "legacy_schema_v0.sql")
        with open(fixture, encoding="utf-8") as handle:
            conn.executescript(handle.read())
        conn.execute("INSERT INTO settings VALUES(?,?)", ("temperature", "0.33"))
        conn.execute("INSERT INTO settings VALUES(?,?)", ("custom_old_setting", '{"nested":[1,2]}'))
        conn.execute("INSERT INTO characters(id,name,tags,created_at) VALUES(?,?,?,?)",
                     ("old-char", "Legacy character", '["legacy","keep"]', 10.0))
        conn.execute("INSERT INTO chats(id,title,character_ids,created_at) VALUES(?,?,?,?)",
                     ("old-chat", "Legacy chat", '["old-char"]', 11.0))
        conn.execute("INSERT INTO messages(id,chat_id,role,content,created_at) VALUES(?,?,?,?,?)",
                     ("old-message", "old-chat", "user", "Preserve this transcript", 12.0))
        conn.execute("INSERT INTO memories(id,character_id,chat_id,text,embedding,created_at) VALUES(?,?,?,?,?,?)",
                     ("old-memory", "old-char", "old-chat", "Keep memory", "[0.1,0.2]", 13.0))
        conn.commit()
        conn.close()
        storage.DB_PATH = legacy
        storage.init_db()
        conn = storage.get_conn()
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='custom_old_setting'").fetchone()[0], '{"nested":[1,2]}')
            self.assertEqual(conn.execute("SELECT content FROM messages WHERE id='old-message'").fetchone()[0], "Preserve this transcript")
            self.assertEqual(conn.execute("SELECT text FROM memories WHERE id='old-memory'").fetchone()[0], "Keep memory")
            self.assertEqual(conn.execute("SELECT tags FROM characters WHERE id='old-char'").fetchone()[0], '["legacy","keep"]')
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM chats WHERE id='old-chat'").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            conn.close()

    def test_migration_refuses_newer_schema_without_mutating_it(self):
        conn = sqlite3.connect(storage.DB_PATH)
        conn.execute("PRAGMA user_version=999")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(RuntimeError, "newer than supported"):
            storage.init_db()
        conn = sqlite3.connect(storage.DB_PATH)
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 999)
        finally:
            conn.close()

    def test_migration_is_idempotent_and_indexes_exist(self):
        storage.init_db()
        storage.init_db()
        conn = storage.connection()
        indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertTrue({"idx_messages_chat_created", "idx_memories_character_created",
                         "idx_kg_edges_character_created", "idx_lorebooks_character_enabled"}.issubset(indexes))
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)

    def test_cloud_bundle_full_round_trip_preserves_all_tables(self):
        with storage.transaction(immediate=True) as conn:
            conn.execute("INSERT INTO personas(id,name,bio,is_default,created_at) VALUES('p1','Persona','Bio',1,1)")
            conn.execute("INSERT INTO characters(id,name,tags,created_at) VALUES('c1','Character','[]',2)")
            conn.execute("INSERT INTO lorebooks(id,title,keywords,content) VALUES('l1','Lore','key','body')")
            conn.execute("INSERT INTO chats(id,title,character_ids,created_at) VALUES('ch1','Chat','[\"c1\"]',3)")
            conn.execute("INSERT INTO messages(id,chat_id,role,content,created_at) VALUES('m1','ch1','user','hello',4)")
            conn.execute("INSERT INTO memories(id,character_id,chat_id,text,embedding,created_at) VALUES('mem1','c1','ch1','fact','[0.1]',5)")
            conn.execute("INSERT INTO kg_edges(id,character_id,subject,relation,object,created_at) VALUES('e1','c1','a','likes','b',6)")
            conn.execute("INSERT INTO impressions(character_id,summary,updated_at) VALUES('c1','summary',7)")
            conn.execute("INSERT INTO mini_apps(id,name,html_code) VALUES('mini1','Mini','<b>x</b>')")
        storage.save_settings({"custom_setting": {"preserve": True}, "cloud_api_key": "secret-test-value"})
        bundle = export_cloud_bundle()
        with storage.transaction(immediate=True) as conn:
            for table in ("personas","characters","lorebooks","chats","messages","memories","kg_edges","impressions","mini_apps"):
                conn.execute(f'DELETE FROM "{table}"')
        result = import_cloud_bundle(bundle)
        self.assertTrue(result["imported"])
        self.assertEqual(set(result["tables"]), {"characters","personas","chats","messages","lorebooks","mini_apps","memories","kg_edges","impressions"})
        restored = export_cloud_bundle()
        for table in ("characters","personas","chats","messages","lorebooks","mini_apps","memories","kg_edges","impressions"):
            self.assertEqual(restored[table], bundle[table], table)
        self.assertEqual(restored["settings"]["custom_setting"], {"preserve": True})
        self.assertNotIn("cloud_api_key", bundle["settings"])
        self.assertEqual(storage.get_settings()["cloud_api_key"], "secret-test-value")

    def test_cloud_restore_partial_bundle_leaves_omitted_tables_untouched(self):
        with storage.transaction(immediate=True) as conn:
            conn.execute("INSERT INTO characters(id,name) VALUES('keep-char','Keep')")
            conn.execute("INSERT INTO memories(id,character_id,text,embedding) VALUES('keep-mem','keep-char','Keep memory','[]')")
        result = import_cloud_bundle({"settings": {"temperature": 0.4}, "characters": []})
        self.assertTrue(result["imported"])
        self.assertIsNone(storage.connection().execute("SELECT 1 FROM characters WHERE id='keep-char'").fetchone())
        self.assertIsNotNone(storage.connection().execute("SELECT 1 FROM memories WHERE id='keep-mem'").fetchone())

    def test_cloud_restore_rejects_invalid_payload_before_any_changes(self):
        storage.save_settings({"restore_marker": "keep"})
        with storage.transaction(immediate=True) as conn:
            conn.execute("INSERT INTO characters(id,name) VALUES('keep-char','Keep')")
        invalid = [
            {"settings": {"restore_marker": "replace"}, "characters": "not-a-list"},
            {"settings": {"restore_marker": "replace"}, "characters": [{"id": "x", "not_a_column": "bad"}]},
            {"settings": {"restore_marker": "replace"}, "surprise_table": []},
            {"settings": {"restore_marker": "replace"}, "memories": [{"id": "bad", "text": "missing embedding"}]},
        ]
        for bundle in invalid:
            with self.subTest(bundle=bundle), self.assertRaises((ValueError, sqlite3.IntegrityError)):
                import_cloud_bundle(bundle)
            self.assertEqual(storage.get_settings()["restore_marker"], "keep")
            self.assertIsNotNone(storage.connection().execute("SELECT 1 FROM characters WHERE id='keep-char'").fetchone())

    def test_migration_validation_failure_rolls_back_schema_and_version(self):
        storage.close_connection()
        broken = os.path.join(self.tmp.name, "broken-legacy.db")
        conn = sqlite3.connect(broken)
        conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE characters (id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        conn.commit()
        conn.close()
        storage.DB_PATH = broken
        with self.assertRaisesRegex(RuntimeError, "missing required columns"):
            storage.init_db()
        check = sqlite3.connect(broken)
        try:
            self.assertEqual(check.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(
                {r[0] for r in check.execute("SELECT name FROM sqlite_master WHERE type='table'")},
                {"settings", "characters"},
            )
        finally:
            check.close()

    def test_cloud_bundle_versioning_and_local_api_key_protection(self):
        storage.save_settings({"cloud_api_key": "local-device-secret", "temperature": 0.61})
        exported = export_cloud_bundle()
        self.assertEqual(exported["format_version"], 1)
        self.assertNotIn("cloud_api_key", exported["settings"])
        import_cloud_bundle({
            "format_version": 1,
            "settings": {"temperature": 0.2, "cloud_api_key": "attacker-supplied-secret"},
        })
        settings = storage.get_settings()
        self.assertEqual(settings["cloud_api_key"], "local-device-secret")
        self.assertEqual(settings["temperature"], 0.2)

    def test_cloud_bundle_rejects_future_version_without_changes(self):
        storage.save_settings({"restore_marker": "keep"})
        with self.assertRaisesRegex(ValueError, "Unsupported cloud bundle format"):
            import_cloud_bundle({"format_version": 999, "settings": {"restore_marker": "replace"}})
        self.assertEqual(storage.get_settings()["restore_marker"], "keep")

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


    def test_document_schema_and_fts5_insert_update_delete_and_cascade(self):
        conn = storage.connection()
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        doc_id = conn.execute(
            """INSERT INTO documents(source_path, display_name, file_type, created_at, updated_at)
               VALUES(?,?,?,?,?)""",
            ("/library/manual.pdf", "Manual", "pdf", 1.0, 1.0),
        ).lastrowid
        chunk_id = conn.execute(
            """INSERT INTO document_chunks(document_id, chunk_index, page_number, content, char_count, created_at)
               VALUES(?,?,?,?,?,?)""",
            (doc_id, 0, 4, "Hydraulic pressure relief valve", 32, 1.0),
        ).lastrowid
        conn.commit()
        found = conn.execute(
            """SELECT c.id, c.page_number, c.content
               FROM document_chunks_fts f
               JOIN document_chunks c ON c.id=f.rowid
               WHERE document_chunks_fts MATCH ?""",
            ("hydraulic pressure",),
        ).fetchone()
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], chunk_id)
        self.assertEqual(found["page_number"], 4)

        conn.execute("UPDATE document_chunks SET content=? WHERE id=?",
                     ("Cooling system inspection procedure", chunk_id))
        conn.commit()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM document_chunks_fts WHERE document_chunks_fts MATCH 'hydraulic'"
        ).fetchone()[0], 0)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM document_chunks_fts WHERE document_chunks_fts MATCH 'cooling'"
        ).fetchone()[0], 1)

        conn.execute("DELETE FROM documents WHERE id=?", (doc_id,))
        conn.commit()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM document_chunks WHERE document_id=?", (doc_id,)
        ).fetchone()[0], 0)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM document_chunks_fts WHERE document_chunks_fts MATCH 'cooling'"
        ).fetchone()[0], 0)

    def test_document_migration_is_idempotent_and_preserves_existing_rows(self):
        conn = storage.connection()
        conn.execute("INSERT INTO settings(key,value) VALUES('b1_marker','preserve-me')")
        conn.commit()
        storage.init_db()
        storage.init_db()
        conn = storage.connection()
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assertEqual(conn.execute(
            "SELECT value FROM settings WHERE key='b1_marker'"
        ).fetchone()[0], "preserve-me")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 0)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_agent_permission_migration_creates_tables_and_defaults(self):
        conn = storage.connection()
        self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 4)
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        self.assertTrue({"agent_permissions", "agent_approvals", "agent_tool_audit"}.issubset(tables))
        grants = {(r["principal"], r["capability"]) for r in conn.execute(
            "SELECT principal,capability FROM agent_permissions"
        )}
        self.assertIn(("user", "knowledge.search"), grants)
        self.assertIn(("user", "memory.read"), grants)
        self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_nested_transaction_with_independent_connection(self):
        conn = storage.connection()
        # A read transaction on one connection must not make a second
        # connection's transaction look nested (WAL permits the second writer).
        with storage.transaction(conn):
            conn.execute("SELECT COUNT(*) FROM settings").fetchone()
            other = storage.get_conn()
            try:
                with self.assertRaises(ValueError):
                    with storage.transaction(other, immediate=True):
                        other.execute(
                            "INSERT INTO settings(key,value) VALUES('inner_independent','2')"
                        )
                        raise ValueError("rollback independent connection")
            finally:
                other.close()
        self.assertIsNone(conn.execute(
            "SELECT 1 FROM settings WHERE key='inner_independent'"
        ).fetchone())


if __name__ == "__main__":
    unittest.main()

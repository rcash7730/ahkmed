"""SQLite storage: thread-local connections, migrations, and safe transactions."""
import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

log = logging.getLogger(__name__)
DB_PATH = os.environ.get("AHKMED_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "ahkmed.db"))
SCHEMA_VERSION = 4
_local = threading.local()
_init_lock = threading.RLock()

DEFAULT_SETTINGS = {
    "provider": "cloud", "cloud_base_url": "https://openrouter.ai/api/v1",
    "cloud_api_key": "", "cloud_model": "openai/gpt-4o-mini",
    "local_base_url": "http://127.0.0.1:11434/v1", "local_model": "llama3.1:8b",
    "temperature": 0.75, "top_p": 0.92, "min_p": 0.05, "dry_multiplier": 0.8,
    "max_tokens": 700, "auto_ltm": True, "tts_mode": "browser",
    "image_endpoint": "https://openrouter.ai/api/v1/images/generations",
    "agent_framework_enabled": False
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS personas (id TEXT PRIMARY KEY, name TEXT NOT NULL, bio TEXT DEFAULT '', is_default INTEGER DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS characters (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, tagline TEXT DEFAULT '', description TEXT DEFAULT '',
 personality TEXT DEFAULT '', scenario TEXT DEFAULT '', first_message TEXT DEFAULT '',
 example_dialogue TEXT DEFAULT '', system_prompt TEXT DEFAULT '', post_history TEXT DEFAULT '',
 tags TEXT DEFAULT '[]', voice_id TEXT DEFAULT 'alloy', voice_rate REAL DEFAULT 1.0,
 avatar_b64 TEXT DEFAULT '', is_hub INTEGER DEFAULT 1, created_at REAL);
CREATE TABLE IF NOT EXISTS lorebooks (id TEXT PRIMARY KEY, character_id TEXT, title TEXT NOT NULL, keywords TEXT NOT NULL, content TEXT NOT NULL, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS chats (
 id TEXT PRIMARY KEY, title TEXT NOT NULL, character_ids TEXT NOT NULL, persona_id TEXT,
 active_leaf_id TEXT, auto_translate INTEGER DEFAULT 0, user_lang TEXT DEFAULT 'English', model_lang TEXT DEFAULT 'English', created_at REAL);
CREATE TABLE IF NOT EXISTS messages (
 id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, parent_id TEXT, role TEXT NOT NULL, speaker_id TEXT,
 speaker_name TEXT, content TEXT NOT NULL, reasoning TEXT DEFAULT '', sentiment TEXT DEFAULT 'neutral',
 injected_memories TEXT DEFAULT '[]', created_at REAL);
CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, character_id TEXT, chat_id TEXT, text TEXT NOT NULL, importance REAL DEFAULT 1.0, embedding TEXT NOT NULL, created_at REAL);
CREATE TABLE IF NOT EXISTS kg_edges (id TEXT PRIMARY KEY, character_id TEXT, subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL, confidence REAL DEFAULT 1.0, created_at REAL);
CREATE TABLE IF NOT EXISTS impressions (character_id TEXT PRIMARY KEY, summary TEXT NOT NULL, updated_at REAL);
CREATE TABLE IF NOT EXISTS mini_apps (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '', html_code TEXT NOT NULL, enabled INTEGER DEFAULT 1);
"""

def get_conn():
    """Return a new independent connection. Callers own and must close it."""
    conn = sqlite3.connect(DB_PATH, timeout=30.0, isolation_level="DEFERRED")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn

def connection():
    """Return this thread's reusable connection."""
    conn = getattr(_local, "connection", None)
    if conn is None:
        conn = get_conn()
        _local.connection = conn
        _local.transaction_depth = 0
    return conn

def close_connection():
    conn = getattr(_local, "connection", None)
    if conn is not None:
        conn.close()
        del _local.connection
        _local.transaction_depth = 0

@contextmanager
def transaction(conn=None, immediate=False):
    """Atomic transaction with collision-safe savepoints for nested callers."""
    conn = conn or connection()
    nested = conn.in_transaction
    savepoint = "ahkmed_sp_" + uuid.uuid4().hex if nested else None
    if nested:
        conn.execute("SAVEPOINT " + savepoint)
    else:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        if nested:
            conn.execute("ROLLBACK TO SAVEPOINT " + savepoint)
            conn.execute("RELEASE SAVEPOINT " + savepoint)
        else:
            conn.rollback()
        raise
    else:
        try:
            if nested:
                conn.execute("RELEASE SAVEPOINT " + savepoint)
            else:
                conn.commit()
        except BaseException:
            if nested:
                conn.execute("ROLLBACK TO SAVEPOINT " + savepoint)
                conn.execute("RELEASE SAVEPOINT " + savepoint)
            else:
                conn.rollback()
            raise

class _ConnectionProxy:
    """Compatibility facade: legacy CONN calls are routed to the calling thread."""
    def __getattr__(self, name):
        return getattr(connection(), name)
    def __enter__(self):
        return connection().__enter__()
    def __exit__(self, typ, value, tb):
        return connection().__exit__(typ, value, tb)

CONN = _ConnectionProxy()

REQUIRED_COLUMNS = {
    "settings": {"key", "value"},
    "personas": {"id", "name", "bio", "is_default", "created_at"},
    "characters": {"id", "name", "tagline", "description", "personality", "scenario", "first_message",
                   "example_dialogue", "system_prompt", "post_history", "tags", "voice_id", "voice_rate",
                   "avatar_b64", "is_hub", "created_at"},
    "lorebooks": {"id", "character_id", "title", "keywords", "content", "enabled"},
    "chats": {"id", "title", "character_ids", "persona_id", "active_leaf_id", "auto_translate",
              "user_lang", "model_lang", "created_at"},
    "messages": {"id", "chat_id", "parent_id", "role", "speaker_id", "speaker_name", "content",
                 "reasoning", "sentiment", "injected_memories", "created_at"},
    "memories": {"id", "character_id", "chat_id", "text", "importance", "embedding", "created_at"},
    "kg_edges": {"id", "character_id", "subject", "relation", "object", "confidence", "created_at"},
    "impressions": {"character_id", "summary", "updated_at"},
    "mini_apps": {"id", "name", "description", "html_code", "enabled"},
}

def validate_schema(conn):
    """Fail closed if an existing table is missing columns expected by this app."""
    for table, required in REQUIRED_COLUMNS.items():
        actual = {row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        missing = required - actual
        if missing:
            raise RuntimeError(
                f"Database table {table!r} is missing required columns: {', '.join(sorted(missing))}. "
                "No automatic destructive repair was attempted."
            )

def _migrate(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema {version} is newer than supported version {SCHEMA_VERSION}")
    if version < 1:
        # Keep table creation, schema validation, and version stamping atomic.
        # If an existing table is malformed, roll back any newly created tables.
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA_SQL)
        try:
            validate_schema(conn)
            conn.execute("PRAGMA user_version=1")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        version = 1
    validate_schema(conn)
    if version < 2:
        with transaction(conn, immediate=True):
            conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_chat_created ON messages(chat_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_character_created ON memories(character_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_kg_edges_character_created ON kg_edges(character_id, created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_lorebooks_character_enabled ON lorebooks(character_id, enabled)")
            conn.execute("PRAGMA user_version=2")
    if version < 3:
        with transaction(conn, immediate=True):
            conn.execute("""
                CREATE TABLE documents (
                    id INTEGER PRIMARY KEY,
                    source_path TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    size_bytes INTEGER,
                    modified_ns INTEGER,
                    content_hash TEXT,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending','indexed','error')),
                    error TEXT,
                    indexed_at REAL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE document_chunks (
                    id INTEGER PRIMARY KEY,
                    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    page_number INTEGER,
                    section_title TEXT,
                    content TEXT NOT NULL,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    token_count INTEGER,
                    content_hash TEXT,
                    created_at REAL NOT NULL,
                    UNIQUE(document_id, chunk_index)
                )
            """)
            conn.execute("CREATE INDEX idx_document_chunks_document ON document_chunks(document_id, chunk_index)")
            conn.execute("CREATE INDEX idx_documents_status ON documents(status)")
            conn.execute("""
                CREATE VIRTUAL TABLE document_chunks_fts USING fts5(
                    content, content='document_chunks', content_rowid='id',
                    tokenize='unicode61'
                )
            """)
            conn.execute("""
                CREATE TRIGGER document_chunks_ai AFTER INSERT ON document_chunks BEGIN
                    INSERT INTO document_chunks_fts(rowid, content) VALUES (new.id, new.content);
                END
            """)
            conn.execute("""
                CREATE TRIGGER document_chunks_ad AFTER DELETE ON document_chunks BEGIN
                    INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
                    VALUES ('delete', old.id, old.content);
                END
            """)
            conn.execute("""
                CREATE TRIGGER document_chunks_au AFTER UPDATE OF content ON document_chunks BEGIN
                    INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
                    VALUES ('delete', old.id, old.content);
                    INSERT INTO document_chunks_fts(rowid, content) VALUES (new.id, new.content);
                END
            """)
            conn.execute("PRAGMA user_version=3")
        version = 3
    if version < 4:
        with transaction(conn, immediate=True):
            conn.execute("""
                CREATE TABLE agent_permissions (
                    principal TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    granted_at REAL NOT NULL,
                    granted_by TEXT NOT NULL DEFAULT 'system',
                    PRIMARY KEY (principal, capability)
                )
            """)
            conn.execute("""
                CREATE TABLE agent_approvals (
                    id TEXT PRIMARY KEY,
                    principal TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX idx_agent_approvals_principal_capability
                ON agent_approvals(principal, capability, expires_at)
            """)
            conn.execute("""
                CREATE TABLE agent_tool_audit (
                    id TEXT PRIMARY KEY,
                    principal TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    error TEXT
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO agent_permissions(principal, capability, granted_at, granted_by)
                VALUES ('user', 'knowledge.search', ?, 'migration-default'),
                       ('user', 'memory.read', ?, 'migration-default')
            """, (time.time(), time.time()))
            conn.execute("PRAGMA user_version=4")


def init_db():
    with _init_lock:
        conn = get_conn()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            _migrate(conn)
        finally:
            conn.close()
        seed_defaults()
        close_connection()

def get_settings():
    out = dict(DEFAULT_SETTINGS)
    for row in connection().execute("SELECT key, value FROM settings").fetchall():
        key, raw = row["key"], row["value"]
        try:
            out[key] = json.loads(raw)
        except (json.JSONDecodeError, TypeError, ValueError):
            # Leave the malformed value in place for diagnosis/recovery; use its default.
            log.warning("Ignoring malformed JSON in settings key %r", key)
    return out

def save_settings(patch):
    with transaction(immediate=True) as conn:
        for key, value in patch.items():
            conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(value)))
    return get_settings()

def seed_defaults():
    now = time.time()
    with transaction(immediate=True) as conn:
        if conn.execute("SELECT COUNT(*) FROM personas").fetchone()[0] == 0:
            conn.execute("INSERT INTO personas(id,name,bio,is_default,created_at) VALUES(?,?,?,?,?)",
                         ("persona_default", "User", "Tech builder running Linux Mint and a rooted Pixel 7.", 1, now))
        if conn.execute("SELECT COUNT(*) FROM characters").fetchone()[0] == 0:
            chars = [
                ("char_ahkmed", "Ahkmed", "Sharp, loyal AI companion with long-term memory",
                 "Ahkmed is a perceptive, grounded AI companion who remembers details across conversations, adapts to the user's style, and blends practical wit with immersive presence.",
                 "Sharp, loyal, observant, direct, emotionally aware", "Late-night workspace or private encrypted terminal.",
                 "I'm online and tracking everything with you. What are we building or diving into tonight?",
                 "", "", "", json.dumps(["companion", "assistant", "memory"]), "onyx", 1.0, "", 1, now),
                ("char_narrator", "Narrator", "Atmospheric scene & multi-character roleplay director",
                 "An evocative third-person narrator who describes environments, sensory details, and cues other characters in multi-character scenes.",
                 "Cinematic, sensory, impartial, atmospheric", "Shared roleplay world.",
                 "*The room settles into quiet focus as the lights dim and the scene begins.*",
                 "", "", "", json.dumps(["narrator", "roleplay"]), "echo", 0.95, "", 1, now)
            ]
            conn.executemany("""INSERT INTO characters(id,name,tagline,description,personality,scenario,first_message,
                example_dialogue,system_prompt,post_history,tags,voice_id,voice_rate,avatar_b64,is_hub,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", chars)
            conn.execute("INSERT INTO impressions(character_id,summary,updated_at) VALUES(?,?,?) ON CONFLICT(character_id) DO NOTHING",
                         ("char_ahkmed", "Curious, hands-on builder who appreciates direct technical precision and creative depth.", now))
        if conn.execute("SELECT COUNT(*) FROM lorebooks").fetchone()[0] == 0:
            conn.execute("INSERT INTO lorebooks(id,character_id,title,keywords,content,enabled) VALUES(?,?,?,?,?,?)",
                         ("lore_1", None, "Device Stack", "pixel,lineage,mint,laptop",
                          "User runs LineageOS 24.0 rooted with Magisk on a Google Pixel 7 (panther) and Linux Mint on an HP Pavilion.", 1))
        if conn.execute("SELECT COUNT(*) FROM mini_apps").fetchone()[0] == 0:
            html = """<div style="display:flex;flex-direction:column;gap:8px"><textarea id="m_txt" rows="3" placeholder="Fact to remember..." style="width:100%;padding:8px;background:#151821;color:#fff;border:1px solid #2b3142;border-radius:8px"></textarea><button onclick="(async()=>{const t=document.getElementById('m_txt').value;if(!t)return;await window.AhkmedSDK.memory.add(t);document.getElementById('m_txt').value='';alert('Pinned to LTM!');})()" style="padding:8px 12px;background:#6c5ce7;color:#fff;border:none;border-radius:8px;cursor:pointer">Save to LTM</button></div>"""
            conn.execute("INSERT INTO mini_apps(id,name,description,html_code,enabled) VALUES(?,?,?,?,?)",
                         ("mini_journal", "Quick Memory Pin", "Pin a permanent fact straight into Long-Term Memory.", html, 1))

def integrity_check(conn=None):
    conn = conn or connection()
    return [row[0] for row in conn.execute("PRAGMA integrity_check").fetchall()]

def backup_database(destination, conn=None):
    """Consistent online backup, safe while the application is running."""
    source = conn or connection()
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
    finally:
        target.close()

def recover_database(backup_path, destination=None):
    """Validate a backup then atomically copy it to a destination database file."""
    destination = destination or DB_PATH
    src = sqlite3.connect(f"file:{os.path.abspath(backup_path)}?mode=ro", uri=True)
    try:
        result = [r[0] for r in src.execute("PRAGMA integrity_check")]
        if result != ["ok"]:
            raise sqlite3.DatabaseError("Backup failed integrity_check: " + "; ".join(result))
        tmp = destination + ".recovering"
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.close()
            os.replace(tmp, destination)
        except Exception:
            dst.close()
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    finally:
        src.close()
    return destination

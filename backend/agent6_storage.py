import os, sqlite3, json, time

DB_PATH = os.environ.get("AHKMED_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "ahkmed.db"))

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn

CONN = get_conn()

def init_db():
    CONN.executescript("""
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS personas (id TEXT PRIMARY KEY, name TEXT NOT NULL, bio TEXT DEFAULT '', is_default INTEGER DEFAULT 0, created_at REAL);
    CREATE TABLE IF NOT EXISTS characters (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, tagline TEXT DEFAULT '', description TEXT DEFAULT '',
        personality TEXT DEFAULT '', scenario TEXT DEFAULT '', first_message TEXT DEFAULT '',
        example_dialogue TEXT DEFAULT '', system_prompt TEXT DEFAULT '', post_history TEXT DEFAULT '',
        tags TEXT DEFAULT '[]', voice_id TEXT DEFAULT 'alloy', voice_rate REAL DEFAULT 1.0,
        avatar_b64 TEXT DEFAULT '', is_hub INTEGER DEFAULT 1, created_at REAL
    );
    CREATE TABLE IF NOT EXISTS lorebooks (id TEXT PRIMARY KEY, character_id TEXT, title TEXT NOT NULL, keywords TEXT NOT NULL, content TEXT NOT NULL, enabled INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS chats (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, character_ids TEXT NOT NULL, persona_id TEXT,
        active_leaf_id TEXT, auto_translate INTEGER DEFAULT 0, user_lang TEXT DEFAULT 'English', model_lang TEXT DEFAULT 'English', created_at REAL
    );
    CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, parent_id TEXT, role TEXT NOT NULL, speaker_id TEXT,
        speaker_name TEXT, content TEXT NOT NULL, reasoning TEXT DEFAULT '', sentiment TEXT DEFAULT 'neutral',
        injected_memories TEXT DEFAULT '[]', created_at REAL
    );
    CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, character_id TEXT, chat_id TEXT, text TEXT NOT NULL, importance REAL DEFAULT 1.0, embedding TEXT NOT NULL, created_at REAL);
    CREATE TABLE IF NOT EXISTS kg_edges (id TEXT PRIMARY KEY, character_id TEXT, subject TEXT NOT NULL, relation TEXT NOT NULL, object TEXT NOT NULL, confidence REAL DEFAULT 1.0, created_at REAL);
    CREATE TABLE IF NOT EXISTS impressions (character_id TEXT PRIMARY KEY, summary TEXT NOT NULL, updated_at REAL);
    CREATE TABLE IF NOT EXISTS mini_apps (id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '', html_code TEXT NOT NULL, enabled INTEGER DEFAULT 1);
    """)
    CONN.commit()
    seed_defaults()

def get_settings():
    rows = CONN.execute("SELECT key, value FROM settings").fetchall()
    out = {r["key"]: json.loads(r["value"]) for r in rows}
    defaults = {
        "provider": "cloud", "cloud_base_url": "https://openrouter.ai/api/v1",
        "cloud_api_key": "", "cloud_model": "openai/gpt-4o-mini",
        "local_base_url": "http://127.0.0.1:11434/v1", "local_model": "llama3.1:8b",
        "temperature": 0.75, "top_p": 0.92, "min_p": 0.05, "dry_multiplier": 0.8,
        "max_tokens": 700, "auto_ltm": True, "tts_mode": "browser",
        "image_endpoint": "https://openrouter.ai/api/v1/images/generations"
    }
    defaults.update(out)
    return defaults

def save_settings(patch):
    for k, v in patch.items():
        CONN.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, json.dumps(v)))
    CONN.commit()
    return get_settings()

def seed_defaults():
    now = time.time()
    if CONN.execute("SELECT COUNT(*) FROM personas").fetchone()[0] == 0:
        CONN.execute("INSERT INTO personas(id, name, bio, is_default, created_at) VALUES(?,?,?,?,?)",
                     ("persona_default", "User", "Tech builder running Linux Mint and a rooted Pixel 7.", 1, now))
    if CONN.execute("SELECT COUNT(*) FROM characters").fetchone()[0] == 0:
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
        CONN.executemany(
            """INSERT INTO characters(id,name,tagline,description,personality,scenario,first_message,
               example_dialogue,system_prompt,post_history,tags,voice_id,voice_rate,avatar_b64,is_hub,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", chars)
        CONN.execute("INSERT INTO impressions(character_id, summary, updated_at) VALUES(?,?,?)",
                     ("char_ahkmed", "Curious, hands-on builder who appreciates direct technical precision and creative depth.", now))
    if CONN.execute("SELECT COUNT(*) FROM lorebooks").fetchone()[0] == 0:
        CONN.execute("INSERT INTO lorebooks(id, character_id, title, keywords, content, enabled) VALUES(?,?,?,?,?,?)",
                     ("lore_1", None, "Device Stack", "pixel,lineage,mint,laptop", "User runs LineageOS 24.0 rooted with Magisk on a Google Pixel 7 (panther) and Linux Mint on an HP Pavilion.", 1))
    if CONN.execute("SELECT COUNT(*) FROM mini_apps").fetchone()[0] == 0:
        CONN.execute("INSERT INTO mini_apps(id, name, description, html_code, enabled) VALUES(?,?,?,?,?)",
            ("mini_journal", "Quick Memory Pin", "Pin a permanent fact straight into Long-Term Memory.",
             """<div style="display:flex;flex-direction:column;gap:8px"><textarea id="m_txt" rows="3" placeholder="Fact to remember..." style="width:100%;padding:8px;background:#151821;color:#fff;border:1px solid #2b3142;border-radius:8px"></textarea><button onclick="(async()=>{const t=document.getElementById('m_txt').value;if(!t)return;await window.AhkmedSDK.memory.add(t);document.getElementById('m_txt').value='';alert('Pinned to LTM!');})()" style="padding:8px 12px;background:#6c5ce7;color:#fff;border:none;border-radius:8px;cursor:pointer">Save to LTM</button></div>""", 1))
    CONN.commit()

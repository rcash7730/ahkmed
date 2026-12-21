-- Exact unversioned schema from main at 2950a2fb85e9fa6e97cf98d4a0298c7d3d668e03.
-- Deliberately has no PRAGMA user_version, indexes, or foreign-key additions.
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

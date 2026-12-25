import json, os, threading, time, uuid, base64, sqlite3
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from backend.agent6_storage import CONN, init_db, get_settings, save_settings, close_connection
from backend.agent1_cloud_inference import call_llm, export_cloud_bundle, import_cloud_bundle, generate_cloud_image, split_reasoning
from backend.agent2_ltm import add_memory, recall_memories, ingest_conversation
from backend.agent3_personality import parse_tavern_png, import_character_card, assemble_prompt
from backend.agent4_voice_translate import detect_sentiment, translate_text, synthesize_cloud_tts
from backend.agent_framework import AgentRequest, PermissionDenied, build_default_framework

WEB_DIR = os.path.join(os.path.dirname(__file__), "web")
MIME = {".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".json": "application/json", ".png": "image/png"}

def get_chat_branch(chat_id: str, leaf_id: str = None):
    rows = [dict(r) for r in CONN.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY created_at ASC", (chat_id,)).fetchall()]
    by_id = {r["id"]: r for r in rows}
    children = {}
    for r in rows:
        children.setdefault(r["parent_id"], []).append(r)
    if not leaf_id or leaf_id not in by_id:
        leaf_id = rows[-1]["id"] if rows else None
    chain, cur = [], leaf_id
    while cur and cur in by_id:
        node = dict(by_id[cur])
        sibs = children.get(node["parent_id"], [])
        node["siblings"] = [s["id"] for s in sibs]
        node["sibling_index"] = node["siblings"].index(node["id"]) if node["id"] in node["siblings"] else 0
        node["injected_memories"] = json.loads(node.get("injected_memories") or "[]")
        chain.append(node)
        cur = node["parent_id"]
    chain.reverse()
    return chain

def ingest_background(chat_id: str, character_id: str, transcript: str):
    """Run memory ingestion on its own connection and always release it."""
    try:
        return ingest_conversation(chat_id, character_id, transcript)
    finally:
        close_connection()

def find_deepest_leaf(chat_id: str, node_id: str):
    rows = [dict(r) for r in CONN.execute("SELECT id, parent_id FROM messages WHERE chat_id=? ORDER BY created_at ASC", (chat_id,)).fetchall()]
    children = {}
    for r in rows:
        children.setdefault(r["parent_id"], []).append(r["id"])
    cur = node_id
    while children.get(cur):
        cur = children[cur][-1]
    return cur

class Handler(BaseHTTPRequestHandler):
    def handle(self):
        try:
            super().handle()
        finally:
            close_connection()

    def log_message(self, fmt, *args): pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length", "0"))
        return json.loads((self.rfile.read(ln) if ln > 0 else b"{}").decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/bootstrap":
            s = get_settings()
            masked = dict(s)
            if masked.get("cloud_api_key"):
                k = masked["cloud_api_key"]
                masked["cloud_api_key_masked"] = k[:6] + "..." + k[-4:] if len(k) > 10 else "***"
            masked.pop("cloud_api_key", None)
            chars = [dict(r) for r in CONN.execute("SELECT * FROM characters ORDER BY created_at ASC").fetchall()]
            for c in chars: c["tags"] = json.loads(c["tags"] or "[]")
            chats = [dict(r) for r in CONN.execute("SELECT * FROM chats ORDER BY created_at DESC").fetchall()]
            for ch in chats: ch["character_ids"] = json.loads(ch["character_ids"])
            return self._json(200, {
                "settings": masked, "characters": chars,
                "personas": [dict(r) for r in CONN.execute("SELECT * FROM personas ORDER BY created_at ASC").fetchall()],
                "chats": chats,
                "lorebooks": [dict(r) for r in CONN.execute("SELECT * FROM lorebooks").fetchall()],
                "mini_apps": [dict(r) for r in CONN.execute("SELECT * FROM mini_apps WHERE enabled=1").fetchall()]
            })
        if path.startswith("/api/chats/") and path.endswith("/messages"):
            cid = path.split("/")[3]
            chat = CONN.execute("SELECT * FROM chats WHERE id=?", (cid,)).fetchone()
            if not chat: return self._json(404, {"error": "Chat not found"})
            leaf = parse_qs(parsed.query).get("leaf", [chat["active_leaf_id"]])[0]
            return self._json(200, {"messages": get_chat_branch(cid, leaf)})
        if path == "/api/memory":
            qs = parse_qs(parsed.query)
            cid, q = qs.get("character_id", [None])[0], qs.get("q", [""])[0]
            mems = [dict(r) for r in CONN.execute("SELECT id, character_id, text, importance, created_at FROM memories WHERE (? IS NULL OR character_id IS NULL OR character_id=?) ORDER BY created_at DESC LIMIT 100", (cid, cid)).fetchall()]
            edges = [dict(r) for r in CONN.execute("SELECT * FROM kg_edges WHERE (? IS NULL OR character_id IS NULL OR character_id=?) ORDER BY created_at DESC LIMIT 100", (cid, cid)).fetchall()]
            imp = CONN.execute("SELECT * FROM impressions WHERE character_id=?", (cid,)).fetchone() if cid else None
            return self._json(200, {"memories": mems, "kg_edges": edges, "impression": dict(imp) if imp else {"character_id": cid, "summary": ""}, "recall": recall_memories(q, cid) if q else None})
        if path == "/api/cloud/sync/export":
            return self._json(200, export_cloud_bundle())
        rel = "index.html" if path == "/" else path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not full.startswith(WEB_DIR) or not os.path.isfile(full):
            full = os.path.join(WEB_DIR, "index.html")
        with open(full, "rb") as asset_file:
            data = asset_file.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/settings":
            b = self._read_json()
            if b.get("cloud_api_key") == "": b.pop("cloud_api_key", None)
            save_settings(b)
            return self._json(200, {"ok": True})
        if path == "/api/personas":
            b = self._read_json()
            pid = b.get("id") or ("persona_" + uuid.uuid4().hex[:8])
            CONN.execute("INSERT OR REPLACE INTO personas(id, name, bio, is_default, created_at) VALUES(?,?,?,?,?)",
                         (pid, b["name"], b.get("bio", ""), 1 if b.get("is_default") else 0, time.time()))
            CONN.commit()
            return self._json(200, {"id": pid})
        if path == "/api/characters":
            b = self._read_json()
            cid = b.get("id") or ("char_" + uuid.uuid4().hex[:8])
            CONN.execute("""INSERT OR REPLACE INTO characters(id,name,tagline,description,personality,scenario,first_message,
               example_dialogue,system_prompt,post_history,tags,voice_id,voice_rate,avatar_b64,is_hub,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (cid, b["name"], b.get("tagline",""), b.get("description",""), b.get("personality",""),
                 b.get("scenario",""), b.get("first_message",""), b.get("example_dialogue",""),
                 b.get("system_prompt",""), b.get("post_history",""), json.dumps(b.get("tags",[])),
                 b.get("voice_id","alloy"), float(b.get("voice_rate",1.0)), b.get("avatar_b64",""), 1, time.time()))
            CONN.commit()
            return self._json(200, {"id": cid})
        if path == "/api/characters/import-tavern":
            b = self._read_json()
            raw_bytes = base64.b64decode(b["base64"].split(",")[-1])
            if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
                cid = import_character_card(parse_tavern_png(raw_bytes), "data:image/png;base64," + base64.b64encode(raw_bytes).decode())
            else:
                cid = import_character_card(json.loads(raw_bytes.decode("utf-8")), "")
            return self._json(200, {"id": cid})
        if path == "/api/lorebooks":
            b = self._read_json()
            lid = b.get("id") or ("lore_" + uuid.uuid4().hex[:8])
            CONN.execute("INSERT OR REPLACE INTO lorebooks(id,character_id,title,keywords,content,enabled) VALUES(?,?,?,?,?,1)",
                         (lid, b.get("character_id") or None, b["title"], b["keywords"], b["content"]))
            CONN.commit()
            return self._json(200, {"id": lid})
        if path == "/api/chats":
            b = self._read_json()
            chat_id, char_ids = "chat_" + uuid.uuid4().hex[:10], b.get("character_ids") or ["char_ahkmed"]
            CONN.execute("INSERT INTO chats(id,title,character_ids,persona_id,active_leaf_id,auto_translate,user_lang,model_lang,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (chat_id, b.get("title", "New Chat"), json.dumps(char_ids), b.get("persona_id", "persona_default"),
                          None, 1 if b.get("auto_translate") else 0, b.get("user_lang","English"), b.get("model_lang","English"), time.time()))
            fc = CONN.execute("SELECT * FROM characters WHERE id=?", (char_ids[0],)).fetchone()
            leaf_id = None
            if fc and fc["first_message"]:
                leaf_id = "msg_" + uuid.uuid4().hex[:10]
                CONN.execute("INSERT INTO messages(id,chat_id,parent_id,role,speaker_id,speaker_name,content,created_at) VALUES(?,?,?,?,?,?,?,?)",
                             (leaf_id, chat_id, None, "assistant", fc["id"], fc["name"], fc["first_message"], time.time()))
                CONN.execute("UPDATE chats SET active_leaf_id=? WHERE id=?", (leaf_id, chat_id))
            CONN.commit()
            return self._json(200, {"id": chat_id, "active_leaf_id": leaf_id})
        if path == "/api/chats/switch-branch":
            b = self._read_json()
            leaf = find_deepest_leaf(b["chat_id"], b["node_id"])
            CONN.execute("UPDATE chats SET active_leaf_id=? WHERE id=?", (leaf, b["chat_id"]))
            CONN.commit()
            return self._json(200, {"active_leaf_id": leaf, "messages": get_chat_branch(b["chat_id"], leaf)})
        if path == "/api/chats/edit-message":
            b = self._read_json()
            old = CONN.execute("SELECT * FROM messages WHERE id=?", (b["message_id"],)).fetchone()
            if not old: return self._json(404, {"error": "Not found"})
            nid = "msg_" + uuid.uuid4().hex[:10]
            CONN.execute("INSERT INTO messages(id,chat_id,parent_id,role,speaker_id,speaker_name,content,reasoning,sentiment,injected_memories,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (nid, old["chat_id"], old["parent_id"], old["role"], old["speaker_id"], old["speaker_name"], b["content"], old["reasoning"], old["sentiment"], old["injected_memories"], time.time()))
            CONN.execute("UPDATE chats SET active_leaf_id=? WHERE id=?", (nid, old["chat_id"]))
            CONN.commit()
            return self._json(200, {"id": nid, "messages": get_chat_branch(old["chat_id"], nid)})
        if path == "/api/agents/tools":
            settings = get_settings()
            if not settings.get("agent_framework_enabled", False):
                return self._json(403, {"error": "Agent framework is disabled."})
            try:
                _, registry, _ = build_default_framework(
                    library_root=settings.get("document_library_root"),
                    enable_python=False,
                )
                return self._json(200, {"tools": registry.describe()})
            except Exception:
                return self._json(500, {"error": "Unable to load agent tools. Check the server log."})
        if path == "/api/agents/tool":
            settings = get_settings()
            if not settings.get("agent_framework_enabled", False):
                return self._json(403, {"error": "Agent framework is disabled."})
            b = self._read_json()
            name = b.get("name")
            arguments = b.get("arguments", {})
            if name not in ("knowledge.search", "memory.recall"):
                return self._json(400, {"error": "Unknown or unavailable read-only tool."})
            try:
                _, registry, _ = build_default_framework(
                    library_root=settings.get("document_library_root"),
                    enable_python=False,
                )
                output = registry.execute(name, principal="user", arguments=arguments)
                if isinstance(output, (str, list, dict, int, float, bool)) or output is None:
                    safe_output = output
                else:
                    safe_output = str(output)
                return self._json(200, {"tool": name, "output": safe_output})
            except PermissionDenied as exc:
                return self._json(403, {"error": str(exc)})
            except (ValueError, KeyError) as exc:
                return self._json(400, {"error": str(exc)})
            except Exception:
                return self._json(500, {"error": "Tool execution failed. Check the server log."})
        if path == "/api/agents/run":
            settings = get_settings()
            if not settings.get("agent_framework_enabled", False):
                return self._json(403, {"error": "Agent framework is disabled. Enable it in local settings first."})
            b = self._read_json()
            request_text = b.get("text")
            if not isinstance(request_text, str) or not request_text.strip():
                return self._json(400, {"error": "A non-empty text field is required."})
            if len(request_text) > 12000:
                return self._json(413, {"error": "Agent request exceeds 12,000 characters."})
            try:
                orchestrator, _, _ = build_default_framework(
                    library_root=settings.get("document_library_root"),
                    enable_python=False,
                )
                result = orchestrator.handle(AgentRequest(
                    text=request_text,
                    principal="user",
                    conversation_id=b.get("conversation_id"),
                    preferred_agent=b.get("agent"),
                ))
                output = result.output
                if isinstance(output, (str, list, dict, int, float, bool)) or output is None:
                    safe_output = output
                else:
                    safe_output = str(output)
                return self._json(200, {
                    "agent": result.agent,
                    "route_reason": result.route_reason,
                    "output": safe_output,
                })
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            except Exception:
                return self._json(500, {"error": "Agent execution failed. Check the server log."})
        if path == "/api/chat/stream":
            b = self._read_json()
            chat_id = b["chat_id"]
            chat = dict(CONN.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone())
            settings = get_settings()
            dan_mode = bool(settings.get("dan_mode", False))
            char_ids = json.loads(chat["character_ids"])
            all_chars = [dict(CONN.execute("SELECT * FROM characters WHERE id=?", (cid,)).fetchone()) for cid in char_ids]
            speaker_char = next((c for c in all_chars if c["id"] == (b.get("speaker_id") or char_ids[0])), all_chars[0])
            prow = CONN.execute("SELECT * FROM personas WHERE id=?", (chat["persona_id"],)).fetchone()
            persona = dict(prow) if prow else None
            parent_id = b.get("parent_id", chat["active_leaf_id"])
            if b.get("user_text"):
                ut = b["user_text"].strip()
                if chat.get("auto_translate"): ut = translate_text(ut, chat["user_lang"], chat["model_lang"])
                uid = "msg_" + uuid.uuid4().hex[:10]
                CONN.execute("INSERT INTO messages(id,chat_id,parent_id,role,speaker_id,speaker_name,content,created_at) VALUES(?,?,?,?,?,?,?,?)",
                             (uid, chat_id, parent_id, "user", persona["id"] if persona else "user", persona["name"] if persona else "User", ut, time.time()))
                CONN.commit()
                parent_id = uid
            history = get_chat_branch(chat_id, parent_id)
            assembled = assemble_prompt(chat, speaker_char, persona, history, all_chars, dan_mode=dan_mode)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            def send_ev(p):
                self.wfile.write(("data: " + json.dumps(p) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            send_ev({"type": "meta", "injected_memories": assembled["injected_memories"], "speaker_name": speaker_char["name"]})
            full_raw, full_reason = [], []
            try:
                for rt, ct in call_llm(assembled["messages"], stream=True, dan_mode=dan_mode):
                    if rt: full_reason.append(rt); send_ev({"type": "reasoning", "delta": rt})
                    if ct: full_raw.append(ct); send_ev({"type": "token", "delta": ct})
            except Exception as exc:
                send_ev({"type": "error", "error": str(exc)})
                return
            tr, clean_text = split_reasoning("".join(full_raw))
            final_reason = "".join(full_reason) or tr
            if chat.get("auto_translate"): clean_text = translate_text(clean_text, chat["model_lang"], chat["user_lang"])
            sentiment = detect_sentiment(clean_text)
            aid = "msg_" + uuid.uuid4().hex[:10]
            CONN.execute("INSERT INTO messages(id,chat_id,parent_id,role,speaker_id,speaker_name,content,reasoning,sentiment,injected_memories,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                         (aid, chat_id, parent_id, "assistant", speaker_char["id"], speaker_char["name"], clean_text, final_reason, sentiment, json.dumps(assembled["injected_memories"]), time.time()))
            CONN.execute("UPDATE chats SET active_leaf_id=? WHERE id=?", (aid, chat_id))
            CONN.commit()
            if get_settings().get("auto_ltm", True) and len(history) >= 2:
                snip = "\n".join(f"{m.get('speaker_name', m['role'])}: {m['content']}" for m in history[-4:]) + f"\n{speaker_char['name']}: {clean_text}"
                threading.Thread(target=ingest_background, args=(chat_id, speaker_char["id"], snip), daemon=True).start()
            send_ev({"type": "done", "message_id": aid, "sentiment": sentiment, "content": clean_text, "reasoning": final_reason})
            return
        if path == "/api/memory/add":
            b = self._read_json()
            return self._json(200, {"id": add_memory(b["text"], b.get("character_id"), b.get("chat_id"))})
        if path == "/api/memory/ingest":
            b = self._read_json()
            hist = get_chat_branch(b["chat_id"])
            return self._json(200, ingest_conversation(b["chat_id"], b["character_id"], "\n".join(f"{m.get('speaker_name', m['role'])}: {m['content']}" for m in hist[-16:])))
        if path == "/api/memory/impression":
            b = self._read_json()
            CONN.execute("INSERT INTO impressions(character_id, summary, updated_at) VALUES(?,?,?) ON CONFLICT(character_id) DO UPDATE SET summary=excluded.summary, updated_at=excluded.updated_at",
                         (b["character_id"], b["summary"], time.time()))
            CONN.commit()
            return self._json(200, {"ok": True})
        if path == "/api/tts":
            b = self._read_json()
            audio = synthesize_cloud_tts(b["text"], b.get("voice", "alloy"))
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            self.wfile.write(audio)
            return
        if path == "/api/cloud/image":
            return self._json(200, generate_cloud_image(self._read_json()["prompt"]))
        if path == "/api/cloud/sync/import":
            try:
                result = import_cloud_bundle(self._read_json())
                return self._json(200, {"imported": result})
            except (ValueError, sqlite3.IntegrityError) as exc:
                return self._json(400, {"error": str(exc)})
            except Exception:
                return self._json(500, {"error": "Cloud restore failed; no partial changes were committed."})
        return self._json(404, {"error": "Not found"})

    def do_DELETE(self):
        path = urlparse(self.path).path
        if path.startswith("/api/memory/"):
            mid = path.split("/")[-1]
            CONN.execute("DELETE FROM memories WHERE id=?", (mid,))
            CONN.execute("DELETE FROM kg_edges WHERE id=?", (mid,))
            CONN.commit()
            return self._json(200, {"ok": True})
        if path.startswith("/api/characters/"):
            cid = path.split("/")[-1]
            CONN.execute("DELETE FROM characters WHERE id=?", (cid,))
            CONN.commit()
            return self._json(200, {"ok": True})
        if path.startswith("/api/lorebooks/"):
            lid = path.split("/")[-1]
            CONN.execute("DELETE FROM lorebooks WHERE id=?", (lid,))
            CONN.commit()
            return self._json(200, {"ok": True})
        if path.startswith("/api/personas/"):
            pid = path.split("/")[-1]
            CONN.execute("DELETE FROM personas WHERE id=?", (pid,))
            CONN.commit()
            return self._json(200, {"ok": True})
        return self._json(404, {"error": "Not found"})

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "7860"))
    print(f"Ahkmed AI running at http://127.0.0.1:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

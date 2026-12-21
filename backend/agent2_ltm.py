import json, math, re, time, uuid, zlib
from typing import List, Dict, Any, Optional
from .agent6_storage import CONN, get_settings, transaction
from .agent1_cloud_inference import call_llm

def embed_text(text: str, dim: int = 64) -> List[float]:
    vec = [0.0] * dim
    for tok in re.findall(r"[a-z0-9_']+", (text or "").lower()):
        h = zlib.crc32(tok.encode("utf-8"))
        vec[h % dim] += 1.0 if ((h >> 8) & 1) == 0 else -1.0
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                h2 = zlib.crc32(tok[i:i+3].encode("utf-8"))
                vec[h2 % dim] += 0.35 if ((h2 >> 8) & 1) == 0 else -0.35
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [round(x / norm, 5) for x in vec]

def cosine(a: List[float], b: List[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) if (a and b and len(a) == len(b)) else 0.0

def add_memory(text: str, character_id: Optional[str] = None, chat_id: Optional[str] = None, importance: float = 1.0) -> str:
    mid = "mem_" + uuid.uuid4().hex[:10]
    with transaction(immediate=True) as conn:
        conn.execute("INSERT INTO memories(id, character_id, chat_id, text, importance, embedding, created_at) VALUES(?,?,?,?,?,?,?)",
                     (mid, character_id, chat_id, text.strip(), importance, json.dumps(embed_text(text)), time.time()))
    return mid

def add_kg_edge(subject: str, relation: str, obj: str, character_id: Optional[str] = None, confidence: float = 1.0) -> str:
    eid = "kg_" + uuid.uuid4().hex[:10]
    with transaction(immediate=True) as conn:
        conn.execute("INSERT INTO kg_edges(id, character_id, subject, relation, object, confidence, created_at) VALUES(?,?,?,?,?,?,?)",
                     (eid, character_id, subject.strip(), relation.strip(), obj.strip(), confidence, time.time()))
    return eid

def match_lorebooks(text_window: str, character_id: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = CONN.execute("SELECT * FROM lorebooks WHERE enabled=1 AND (character_id IS NULL OR character_id=?)", (character_id,)).fetchall()
    low = (text_window or "").lower()
    return [{"id": r["id"], "title": r["title"], "text": r["content"], "source": "lorebook", "score": 1.0}
            for r in rows if any(k.strip().lower() in low for k in r["keywords"].split(",") if k.strip())]

def recall_memories(query: str, character_id: Optional[str] = None, limit: int = 5) -> Dict[str, Any]:
    qvec = embed_text(query)
    q_words = set(re.findall(r"[a-z0-9_']+", (query or "").lower()))
    scored = []
    for m in CONN.execute("SELECT * FROM memories WHERE character_id IS NULL OR character_id=?", (character_id,)).fetchall():
        try:\n            stored_embedding = json.loads(m["embedding"])\n            if not isinstance(stored_embedding, list) or not all(isinstance(v, (int, float)) for v in stored_embedding):\n                continue\n        except (json.JSONDecodeError, TypeError, ValueError):\n            continue\n        sim = cosine(qvec, stored_embedding)
        if sim > 0.12:
            scored.append({"id": m["id"], "text": m["text"], "score": round(sim * m["importance"], 3), "source": "rag"})
    for e in CONN.execute("SELECT * FROM kg_edges WHERE character_id IS NULL OR character_id=?", (character_id,)).fetchall():
        tt = f"{e['subject']} {e['relation']} {e['object']}"
        score = max(cosine(qvec, embed_text(tt)), len(q_words & set(re.findall(r"[a-z0-9_']+", tt.lower()))) * 0.25)
        if score > 0.18:
            scored.append({"id": e["id"], "text": f"{e['subject']} -> {e['relation']} -> {e['object']}", "score": round(score, 3), "source": "graph"})
    scored.sort(key=lambda x: x["score"], reverse=True)
    imp = CONN.execute("SELECT summary FROM impressions WHERE character_id=?", (character_id,)).fetchone() if character_id else None
    return {"facts": scored[:limit], "impression": imp["summary"] if imp else ""}

def ingest_conversation(chat_id: str, character_id: str, transcript: str) -> Dict[str, Any]:
    settings = get_settings()
    has_llm = (settings.get("provider") == "local") or bool(settings.get("cloud_api_key"))
    added_facts, added_edges, new_imp = [], [], ""
    if has_llm:
        prompt = [
            {"role": "system", "content": 'Extract durable memories. Reply ONLY valid JSON: {"facts":["..."],"triples":[["subject","relation","object"]],"impression":"2-sentence impression of user"}'},
            {"role": "user", "content": transcript[-4000:]}
        ]
        try:
            _, raw = call_llm(prompt, stream=False)
            m = re.search(r"\{.*\}", raw, flags=re.DOTALL)
            if m:
                parsed = json.loads(m.group(0))
                for f in parsed.get("facts", [])[:5]:
                    if isinstance(f, str) and f.strip():
                        added_facts.append(add_memory(f, character_id, chat_id))
                for tr in parsed.get("triples", [])[:5]:
                    if isinstance(tr, list) and len(tr) == 3:
                        added_edges.append(add_kg_edge(str(tr[0]), str(tr[1]), str(tr[2]), character_id))
                imp = (parsed.get("impression") or "").strip()
                if imp:
                    with transaction(immediate=True) as conn:\n                        conn.execute("INSERT INTO impressions(character_id, summary, updated_at) VALUES(?,?,?) ON CONFLICT(character_id) DO UPDATE SET summary=excluded.summary, updated_at=excluded.updated_at",\n                                     (character_id, imp, time.time()))
                    new_imp = imp
                return {"facts_added": len(added_facts), "edges_added": len(added_edges), "impression": new_imp}
        except Exception:
            pass
    for line in transcript.splitlines():
        m = re.search(r"\b(?:i have|i use|i own|my name is|i live in|i prefer)\s+([^\n.!?]{3,80})", line, flags=re.I)
        if m:
            added_facts.append(add_memory(line.strip()[:160], character_id, chat_id))
            added_edges.append(add_kg_edge("User", "stated", m.group(1).strip(), character_id))
    return {"facts_added": len(added_facts), "edges_added": len(added_edges), "impression": new_imp}

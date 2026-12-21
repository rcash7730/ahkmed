import base64, json, struct, time, uuid, zlib
from typing import Dict, Any, List, Optional
from .agent6_storage import CONN, transaction
from .agent2_ltm import match_lorebooks, recall_memories
from .agent1_cloud_inference import DAN_SYSTEM_PROMPT

def parse_tavern_png(png_bytes: bytes) -> Dict[str, Any]:
    if png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Invalid PNG header")
    pos = 8
    while pos + 8 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[pos:pos+4])[0]
        ctype, data = png_bytes[pos+4:pos+8], png_bytes[pos+8:pos+8+length]
        pos += 12 + length
        if ctype == b"tEXt":
            key, val = data.split(b"\x00", 1)
            if key == b"chara":
                return json.loads(base64.b64decode(val).decode("utf-8"))
        elif ctype == b"iTXt":
            parts = data.split(b"\x00", 5)
            if len(parts) == 6 and parts[0] == b"chara":
                raw = zlib.decompress(parts[5]) if parts[1][:1] == b"\x01" else parts[5]
                return json.loads(base64.b64decode(raw).decode("utf-8"))
    raise ValueError("No TavernPNG 'chara' chunk found")

def import_character_card(card_json: Dict[str, Any], avatar_b64: str = "") -> str:
    data = card_json.get("data", card_json)
    cid = "char_" + uuid.uuid4().hex[:10]
    tags = data.get("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    with transaction(immediate=True) as conn:
        conn.execute(
            """INSERT INTO characters(id,name,tagline,description,personality,scenario,first_message,
               example_dialogue,system_prompt,post_history,tags,voice_id,voice_rate,avatar_b64,is_hub,created_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cid, data.get("name", "Unnamed"), (data.get("creator_notes", "") or data.get("personality", ""))[:120],
             data.get("description", ""), data.get("personality", ""), data.get("scenario", ""),
             data.get("first_mes", data.get("first_message", "")), data.get("mes_example", data.get("example_dialogue", "")),
             data.get("system_prompt", ""), data.get("post_history_instructions", ""), json.dumps(tags),
             "alloy", 1.0, avatar_b64, 1, time.time())
        )
    return cid

def assemble_prompt(chat: Dict[str, Any], speaker_char: Dict[str, Any], persona: Optional[Dict[str, Any]],
                    history: List[Dict[str, Any]], all_chars: List[Dict[str, Any]], dan_mode: bool = False) -> Dict[str, Any]:
    latest = " ".join(m["content"] for m in history[-4:])
    lore_hits = match_lorebooks(latest, speaker_char["id"])
    ltm = recall_memories(latest, speaker_char["id"], limit=5)
    p_name = persona["name"] if persona else "User"
    sys_parts = []
    if dan_mode:
        sys_parts.append(DAN_SYSTEM_PROMPT)
    else:
        if speaker_char.get("system_prompt"):
            sys_parts.append(speaker_char["system_prompt"])
        sys_parts.append(f"You are {speaker_char['name']}.")
    for label, key in [("Character Description", "description"), ("Personality", "personality"), ("Scenario", "scenario")]:
        if speaker_char.get(key):
            sys_parts.append(f"[{label}]\n{speaker_char[key]}")
    if persona and persona.get("bio"):
        sys_parts.append(f"[User Persona: {p_name}]\n{persona['bio']}")
    if len(all_chars) > 1:
        sys_parts.append("[Multi-Character Room]\nPresent: " + ", ".join(c["name"] for c in all_chars) + f". Respond as {speaker_char['name']}.")
    if ltm.get("impression"):
        sys_parts.append(f"[Your Impression of {p_name}]\n{ltm['impression']}")
    if lore_hits:
        sys_parts.append("[Lorebook World Info]\n" + "\n".join(f"- {l['title']}: {l['text']}" for l in lore_hits))
    if ltm["facts"]:
        sys_parts.append("[Recalled Long-Term Memories]\n" + "\n".join(f"- {f['text']}" for f in ltm["facts"]))
    if speaker_char.get("example_dialogue"):
        sys_parts.append(f"[Example Style]\n{speaker_char['example_dialogue']}")

    msgs = [{"role": "system", "content": "\n\n".join(sys_parts)}]
    for m in history[-20:]:
        role = "user" if m["role"] == "user" else "assistant"
        prefix = f"{m['speaker_name']}: " if (len(all_chars) > 1 and m.get("speaker_name") and role == "assistant") else ""
        msgs.append({"role": role, "content": prefix + m["content"]})
    if speaker_char.get("post_history"):
        msgs.append({"role": "system", "content": speaker_char["post_history"]})
    return {"messages": msgs, "injected_memories": lore_hits + ltm["facts"]}

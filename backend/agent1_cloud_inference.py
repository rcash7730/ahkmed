import json, re, time, urllib.request
from typing import Dict, Any, List, Tuple
from .agent6_storage import CONN, get_settings

def split_reasoning(text: str) -> Tuple[str, str]:
    if not text:
        return "", ""
    reasons = re.findall(r"<think>(.*?)</think>", text, flags=re.DOTALL)
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return "\n\n".join(r.strip() for r in reasons if r.strip()), clean

def _endpoint_and_headers(settings: Dict[str, Any]):
    is_cloud = settings.get("provider", "cloud") == "cloud"
    base = (settings["cloud_base_url"] if is_cloud else settings["local_base_url"]).rstrip("/")
    model = settings["cloud_model"] if is_cloud else settings["local_model"]
    headers = {"Content-Type": "application/json"}
    if is_cloud and settings.get("cloud_api_key"):
        headers["Authorization"] = "Bearer " + settings["cloud_api_key"].strip()
        headers["HTTP-Referer"] = "https://github.com/rcash7730/ahkmed"
        headers["X-Title"] = "Ahkmed AI"
    return base + "/chat/completions", model, headers, is_cloud

def call_llm(messages: List[Dict[str, str]], stream: bool = False):
    settings = get_settings()
    url, model, headers, is_cloud = _endpoint_and_headers(settings)
    if is_cloud and not settings.get("cloud_api_key"):
        raise RuntimeError("No Cloud API key configured. Open Cloud Settings to add a key or switch to Local.")
    payload = {
        "model": model, "messages": messages,
        "temperature": float(settings.get("temperature", 0.75)),
        "top_p": float(settings.get("top_p", 0.92)),
        "max_tokens": int(settings.get("max_tokens", 700)),
        "stream": stream,
    }
    if not is_cloud:
        payload["min_p"] = float(settings.get("min_p", 0.05))
        payload["dry_multiplier"] = float(settings.get("dry_multiplier", 0.8))
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    if not stream:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        msg = data["choices"][0]["message"]
        rf = msg.get("reasoning") or msg.get("reasoning_content") or ""
        rt, clean = split_reasoning(msg.get("content") or "")
        return (rf or rt), clean

    def gen():
        with urllib.request.urlopen(req, timeout=120) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if body == "[DONE]":
                    break
                try:
                    delta = json.loads(body)["choices"][0].get("delta", {})
                    r = delta.get("reasoning") or delta.get("reasoning_content") or ""
                    c = delta.get("content") or ""
                    if r or c:
                        yield r, c
                except Exception:
                    continue
    return gen()

def export_cloud_bundle() -> Dict[str, Any]:
    tables = ["personas", "characters", "lorebooks", "chats", "messages", "memories", "kg_edges", "impressions", "mini_apps"]
    return {"version": 1, "exported_at": time.time(), "data": {t: [dict(r) for r in CONN.execute(f"SELECT * FROM {t}").fetchall()] for t in tables}}

def import_cloud_bundle(bundle: Dict[str, Any]) -> Dict[str, int]:
    counts = {}
    valid = ("personas", "characters", "lorebooks", "chats", "messages", "memories", "kg_edges", "impressions", "mini_apps")
    for table, rows in bundle.get("data", {}).items():
        if table not in valid:
            continue
        if not rows:
            counts[table] = 0
            continue
        cols = list(rows[0].keys())
        ph, cl = ",".join(["?"] * len(cols)), ",".join(cols)
        for row in rows:
            CONN.execute(f"INSERT OR REPLACE INTO {table} ({cl}) VALUES ({ph})", [row.get(c) for c in cols])
        counts[table] = len(rows)
    CONN.commit()
    return counts

def generate_cloud_image(prompt: str) -> Dict[str, Any]:
    settings = get_settings()
    key = settings.get("cloud_api_key", "").strip()
    if not key:
        raise RuntimeError("Cloud API key required for Cloud Image Generation.")
    req = urllib.request.Request(
        settings.get("image_endpoint", "https://openrouter.ai/api/v1/images/generations"),
        data=json.dumps({"prompt": prompt, "n": 1, "size": "1024x1024"}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode("utf-8"))

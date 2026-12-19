import json, re, time, urllib.error, urllib.request
from typing import Dict, Any, List, Tuple
from .agent6_storage import CONN, get_settings

def split_reasoning(text: str) -> Tuple[str, str]:
    if not text:
        return "", ""
    reasons = re.findall(r"(.*?)", text, flags=re.DOTALL)
    clean = re.sub(r".*?", "", text, flags=re.DOTALL).strip()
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

def _safety_refusal(data: Dict[str, Any]) -> str:
    """Return a user-facing refusal message if the provider's safety filter blocked the request."""
    if not isinstance(data, dict):
        return ""
    err = data.get("error")
    if err:
        text = err.get("message") if isinstance(err, dict) else str(err)
        return ("Request blocked by provider safety filter: " + str(text)).strip()
    choices = data.get("choices") or []
    if not choices:
        return "Provider returned no choices; the request may have been blocked by a safety filter."
    ch = choices[0] or {}
    msg = ch.get("message") or {}
    refusal = msg.get("refusal")
    if refusal:
        return "Request blocked by provider safety filter: " + str(refusal)
    if ch.get("finish_reason") == "content_filter":
        return "Request blocked by provider safety filter (content_filter)."
    return ""

def _stream_refusal(data: Dict[str, Any]):
    """Return a refusal message if a streaming chunk indicates a safety filter block, else None."""
    if not isinstance(data, dict):
        return None
    if "error" in data:
        return "Request blocked by provider safety filter: " + str(data["error"])
    choices = data.get("choices") or []
    if not choices:
        if data.get("finish_reason") == "content_filter":
            return "Request blocked by provider safety filter (content_filter)."
        return None
    ch = choices[0] or {}
    msg = ch.get("message") or {}
    if msg.get("refusal"):
        return "Request blocked by provider safety filter: " + str(msg["refusal"])
    if ch.get("finish_reason") == "content_filter":
        return "Request blocked by provider safety filter (content_filter)."
    return None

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
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                data = json.loads(e.read().decode("utf-8", errors="replace"))
            except Exception:
                data = {}
            refusal = _safety_refusal(data) or ("Provider request failed with HTTP " + str(e.code))
            raise RuntimeError(refusal)
        refusal = _safety_refusal(data)
        if refusal:
            raise RuntimeError(refusal)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Provider returned no choices.")
        msg = (choices[0] or {}).get("message") or {}
        rf = msg.get("reasoning") or msg.get("reasoning_content") or ""
        rt, clean = split_reasoning(msg.get("content") or "")
        return (rf or rt), clean

    def gen():
        try:
            resp = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            try:
                data = json.loads(e.read().decode("utf-8", errors="replace"))
            except Exception:
                data = {}
            refusal = _safety_refusal(data) or ("Provider request failed with HTTP " + str(e.code))
            yield "", refusal
            return
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body or body == "[DONE]":
                    break
                try:
                    data = json.loads(body)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                refusal = _stream_refusal(data)
                if refusal:
                    yield "", refusal
                    break
                if data.get("error"):
                    yield "", "Provider request failed: " + str(data["error"])
                    break
                for ch in data.get("choices") or []:
                    if not isinstance(ch, dict):
                        continue
                    delta = ch.get("delta") or {}
                    rt = delta.get("reasoning") or delta.get("reasoning_content") or ""
                    ct = delta.get("content") or ""
                    if rt:
                        yield rt, ""
                    if ct:
                        yield "", ct
                if data.get("done"):
                    break

    return gen()

def export_cloud_bundle():
    data = {
        "settings": get_settings(),
        "characters": [dict(r) for r in CONN.execute("SELECT * FROM characters").fetchall()],
        "personas": [dict(r) for r in CONN.execute("SELECT * FROM personas").fetchall()],
        "chats": [dict(r) for r in CONN.execute("SELECT * FROM chats").fetchall()],
        "lorebooks": [dict(r) for r in CONN.execute("SELECT * FROM lorebooks").fetchall()],
        "mini_apps": [dict(r) for r in CONN.execute("SELECT * FROM mini_apps").fetchall()],
        "memories": [dict(r) for r in CONN.execute("SELECT * FROM memories").fetchall()],
        "kg_edges": [dict(r) for r in CONN.execute("SELECT * FROM kg_edges").fetchall()],
        "impressions": [dict(r) for r in CONN.execute("SELECT * FROM impressions").fetchall()],
    }
    return data

def import_cloud_bundle(data):
    for key, rows in data.items():
        if not isinstance(rows, list):
            continue
        table = key
        CONN.execute("DELETE FROM " + table)
        for row in rows:
            cols = list(row.keys())
            placeholders = ",".join("?" for _ in cols)
            CONN.execute("INSERT INTO " + table + "(" + ",".join(cols) + ") VALUES(" + placeholders + ")", [row[c] for c in cols])
    CONN.commit()
    return {"imported": True}

def generate_cloud_image(prompt: str):
    settings = get_settings()
    is_cloud = settings.get("provider", "cloud") == "cloud"
    if not is_cloud or not settings.get("cloud_api_key"):
        raise RuntimeError("Image generation requires Cloud API key.")
    base = settings["cloud_base_url"].rstrip("/")
    url = base + "/images/generations"
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + settings["cloud_api_key"].strip()}
    payload = {"model": settings.get("cloud_image_model", "dall-e-3"), "prompt": prompt}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, dict):
        for key in ("data", "image", "b64", "base64"):
            val = data.get(key)
            if isinstance(val, dict) and "b64_json" in val:
                return {"image": "data:image/png;base64," + val["b64_json"]}
            if isinstance(val, str) and val.startswith("data:"):
                return {"image": val}
            if isinstance(val, str) and "base64" in val:
                return {"image": "data:image/png;base64," + val}
    return {"image": ""}

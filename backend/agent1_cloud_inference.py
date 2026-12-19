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
        blocked, saw_output = False, False
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body:
                    continue
                if
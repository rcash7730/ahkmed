import json, re, urllib.request
from .agent6_storage import get_settings
from .agent1_cloud_inference import call_llm

def sanitize_for_tts(text: str) -> str:
    clean = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    clean = re.sub(r"\*[^*]+\*", "", clean)
    return re.sub(r"\s+", " ", clean).strip()

def detect_sentiment(text: str) -> str:
    t = (text or "").lower()
    if any(w in t for w in ("haha", "smile", "grin", "laugh", "fun")): return "amused"
    if any(w in t for w in ("sorry", "miss", "ache", "pain", "tears")): return "warm"
    if any(w in t for w in ("warn", "danger", "careful", "sharp", "fire")): return "intense"
    if "?" in t: return "curious"
    return "neutral"

def translate_text(text: str, source_lang: str, target_lang: str) -> str:
    if not text or source_lang.lower() == target_lang.lower():
        return text
    s = get_settings()
    if s.get("provider") == "cloud" and not s.get("cloud_api_key"):
        return text
    try:
        _, out = call_llm([
            {"role": "system", "content": f"Translate from {source_lang} to {target_lang}. Output ONLY the translation."},
            {"role": "user", "content": text}
        ], stream=False)
        return out or text
    except Exception:
        return text

def synthesize_cloud_tts(text: str, voice: str = "alloy") -> bytes:
    s = get_settings()
    key = s.get("cloud_api_key", "").strip()
    if not key:
        raise RuntimeError("Cloud API key required for Cloud TTS.")
    req = urllib.request.Request(
        s["cloud_base_url"].rstrip("/") + "/audio/speech",
        data=json.dumps({"model": "tts-1", "voice": voice, "input": sanitize_for_tts(text)}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()

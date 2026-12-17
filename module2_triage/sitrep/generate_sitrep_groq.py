"""
generate_sitrep_groq.py
-----------------------
Turns the ranked victim list into a short situation report (SITREP) for
field rescue teams, using the FREE Groq API (no credit card needed).
Get a key at https://console.groq.com/keys

Setup:  pip install groq
"""

import os
import time

# Groq retires model names now and then. If you get a "model not found /
# decommissioned" error, the code below picks another available chat model
# automatically. You can also force one: export GROQ_MODEL="model-name"
MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")

SYSTEM_PROMPT = (
    "You are a rescue coordination assistant. Given structured data about "
    "detected disaster victims (from a multimodal detection system combining "
    "camera and audio signals), write a short, clear situation report for "
    "field rescue teams. Be concise, prioritize actionable information, and "
    "flag any low-confidence detections that should be verified before "
    "committing resources. Do not invent details not present in the data."
)


def _format_victims(ranked_victims, rank_key):
    lines = []
    for v in sorted(ranked_victims, key=lambda x: x[rank_key]):
        lines.append(
            f"- {v['victim_id']}: rank={v[rank_key]}, "
            f"final_confidence={v['final_confidence']}, "
            f"urgency={v.get('urgency', 'unknown')}"
        )
    return "\n".join(lines)


PREFERRED = ("llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b",
             "llama-3.1-8b-instant", "qwen/qwen3-32b")
NOT_CHAT = ("whisper", "guard", "tts", "playai", "orpheus", "canopy", "speech",
            "embed", "distil", "safeguard", "transcribe", "vision-preview")
CHAT_HINTS = ("llama", "gpt-oss", "qwen", "gemma", "mixtral", "kimi", "deepseek")


def _candidate_models(client):
    """Ordered list of text chat models to try: the default, then preferred, then any chat model."""
    try:
        ids = [m.id for m in client.models.list().data]
    except Exception:
        ids = []
    chat = [i for i in ids
            if not any(w in i.lower() for w in NOT_CHAT)
            and any(h in i.lower() for h in CHAT_HINTS)]
    order = [MODEL] + [p for p in PREFERRED if p in ids] + chat
    seen, out = set(), []
    for m in order:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _model_unusable(text):
    """True when the error means 'this model cannot be used', so try the next one."""
    return "model" in text and any(w in text for w in (
        "not found", "decommissioned", "does not exist", "deprecated",
        "terms", "model_terms_required", "not supported", "permission", "access"))


def generate_sitrep(ranked_victims, rank_key="predicted_rank", api_key=None):
    """Returns the SITREP text. api_key falls back to GROQ_API_KEY."""
    key = api_key or os.environ.get("GROQ_API_KEY")
    if not key:
        raise EnvironmentError("GROQ_API_KEY is not set.")

    from groq import Groq

    client = Groq(api_key=key)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"Detected victims (ranked by rescue priority):\n\n"
            f"{_format_victims(ranked_victims, rank_key)}\n\n"
            f"Write a SITREP for the field team."
        )},
    ]

    last_error = None
    for model in _candidate_models(client)[:6]:
        for attempt in range(3):
            try:
                resp = client.chat.completions.create(
                    model=model, messages=messages, max_tokens=500
                )
                return resp.choices[0].message.content
            except Exception as e:
                last_error = e
                text = str(e).lower()
                busy = any(w in text for w in ("503", "429", "rate limit", "overloaded", "unavailable"))
                if busy and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                if _model_unusable(text) or busy:
                    break          # next model
                raise
    raise last_error
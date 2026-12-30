"""AI writing assistant for spelling correction, tone refinement, and human-like email drafting."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from mailblast.config.settings import AppSettings
from mailblast.core.security import get_ai_api_key


@dataclass(frozen=True)
class AiProviderPreset:
    key: str
    label: str
    base_url: str
    default_model: str
    requires_key: bool


AI_PROVIDER_PRESETS: dict[str, AiProviderPreset] = {
    "openai": AiProviderPreset(
        key="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        requires_key=True,
    ),
    "gemini": AiProviderPreset(
        key="gemini",
        label="Google Gemini (OpenAI-compatible)",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.5-flash-lite",
        requires_key=True,
    ),
    "ollama": AiProviderPreset(
        key="ollama",
        label="Local Ollama",
        base_url="http://localhost:11434/v1",
        default_model="llama3.2",
        requires_key=False,
    ),
    "custom": AiProviderPreset(
        key="custom",
        label="Custom OpenAI-Compatible",
        base_url="",
        default_model="",
        requires_key=False,
    ),
}

AI_TONE_OPTIONS: list[tuple[str, str]] = [
    ("professional", "Professional (Human & Natural)"),
    ("polite", "Polite & Warm"),
    ("concise", "Concise & Clear"),
    ("direct", "Direct & Executive"),
]

_REPLY_MARKER_RE = re.compile(
    r"(?:\r?\n){1,2}(?:On .+wrote:|---+\s*Original Message\s*---+|-+\s*Forwarded message\s*-+|> )",
    re.IGNORECASE,
)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


class AiAssistantError(RuntimeError):
    """Raised when AI composition fails or is misconfigured."""


@dataclass
class AiComposeResult:
    subject: str
    body: str
    notes: str = ""


def split_quoted_reply(body_text: str) -> tuple[str, str]:
    """Split user's newly written text from any trailing quoted reply/forward block."""
    if not body_text:
        return "", ""
    match = _REPLY_MARKER_RE.search(body_text)
    if not match:
        return body_text, ""
    idx = match.start()
    return body_text[:idx].rstrip(), body_text[idx:]


def resolve_provider_endpoint(
    provider: str,
    base_url: str = "",
    model: str = "",
) -> tuple[str, str, bool]:
    """Return (base_url, model, requires_key) for the given provider and overrides."""
    preset = AI_PROVIDER_PRESETS.get((provider or "openai").lower(), AI_PROVIDER_PRESETS["openai"])
    resolved_url = (base_url or "").strip() or preset.base_url
    resolved_model = (model or "").strip() or preset.default_model
    return resolved_url.rstrip("/"), resolved_model, preset.requires_key


def _build_system_prompt(tone: str) -> str:
    tone_descriptions = {
        "professional": "clear, natural, human-written professional business tone",
        "polite": "warm, polite, courteous yet natural human tone",
        "concise": "brief, crisp, respectful, and easy to scan",
        "direct": "confident, direct, executive-ready without fluff",
    }
    tone_desc = tone_descriptions.get((tone or "professional").lower(), tone_descriptions["professional"])
    return (
        "You are an expert human email editor. Your job is to take the user's rough email draft "
        "(which may have misspellings, grammar mistakes, or shorthand) and refine it into an email "
        f"that sounds genuinely human-written in a {tone_desc}.\n\n"
        "Rules:\n"
        "1. Fix all spelling, grammar, and punctuation errors.\n"
        "2. Align the message with the email Subject and preserve the user's exact meaning, facts, dates, names, and intent.\n"
        "3. Sound like a real person writing thoughtfully—NEVER use robotic AI clichés such as "
        "'I hope this email finds you well', 'I trust this message reaches you', 'delve', 'tapestry', "
        "'please do not hesitate to reach out', or overly stiff corporate filler.\n"
        "4. If the draft body is empty but a subject is provided, write a concise, natural draft matching that subject.\n"
        "5. If a subject is provided, keep it (or only lightly polish obvious typos); if the subject is empty, suggest a clear, natural subject.\n"
        "6. Respond ONLY with a valid JSON object of the form:\n"
        '{"subject": "...", "body": "...", "notes": "brief 1-line summary of improvements"}'
    )


def _extract_json_payload(raw_text: str, fallback_subject: str) -> AiComposeResult:
    cleaned = (raw_text or "").strip()
    fence_match = _JSON_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]

    try:
        data = json.loads(cleaned)
        if isinstance(data, dict) and "body" in data:
            return AiComposeResult(
                subject=str(data.get("subject") or fallback_subject).strip(),
                body=str(data.get("body") or "").strip(),
                notes=str(data.get("notes") or "").strip(),
            )
    except (json.JSONDecodeError, TypeError):
        pass

    return AiComposeResult(subject=fallback_subject, body=(raw_text or "").strip(), notes="")


_NON_CHAT_MODEL_RE = re.compile(
    r"(?:embedding|imagen|veo|lyria|tts|audio|aqa|robotics|computer-use|deep-research|learnlm)",
    re.IGNORECASE,
)


def _discover_fallback_model(
    client: httpx.Client,
    base_url: str,
    headers: dict[str, str],
    failed_model: str,
) -> str | None:
    """Query /models on an OpenAI-compatible endpoint and pick the best active chat model."""
    try:
        resp = client.get(f"{base_url}/models", headers=headers, timeout=10.0)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None

    raw_items = data.get("data") or data.get("models") or []
    candidates: list[str] = []
    failed_low = failed_model.strip().lower().removeprefix("models/")
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("id") or item.get("name") or "").strip()
        if not raw_id:
            continue
        clean_id = raw_id.removeprefix("models/")
        low = clean_id.lower()
        if low == failed_low or _NON_CHAT_MODEL_RE.search(low):
            continue
        if "gemini" in low or "gpt" in low or "llama" in low:
            candidates.append(clean_id)

    if not candidates:
        return None

    def _score(model_id: str) -> tuple[int, int, str]:
        low = model_id.lower()
        is_flash = 1 if "flash" in low else 0
        is_lite = 1 if "lite" in low else 0
        is_preview = 1 if "preview" in low or "exp" in low else 0
        # Prefer stable flash > flash-lite > preview flash > other chat models
        return (is_flash, 1 - is_lite, 1 - is_preview, model_id)

    candidates.sort(key=_score, reverse=True)
    return candidates[0]


def refine_email(
    *,
    subject: str,
    draft_body: str,
    tone: str = "professional",
    sender_name: str = "",
    recipient_hint: str = "",
    settings: AppSettings | None = None,
    api_key: str | None = None,
) -> AiComposeResult:
    """Correct spellings, refine tone, and polish an email draft using the configured AI provider."""
    cfg = settings or AppSettings.load()
    if not cfg.ai_enabled:
        raise AiAssistantError("AI Compose is disabled in Settings.")

    clean_subject = (subject or "").strip()
    clean_body = (draft_body or "").strip()
    if not clean_subject and not clean_body:
        raise AiAssistantError("Type a subject or a few words in the email body first.")

    base_url, model, requires_key = resolve_provider_endpoint(
        cfg.ai_provider, cfg.ai_base_url, cfg.ai_model
    )
    if not base_url:
        raise AiAssistantError("AI Base URL is not configured in Settings.")
    if not model:
        raise AiAssistantError("AI Model is not configured in Settings.")

    resolved_key = api_key if api_key is not None else (get_ai_api_key(cfg.ai_provider) or "")
    if requires_key and not resolved_key.strip():
        raise AiAssistantError(
            f"No API key configured for '{cfg.ai_provider}'. Add it in Settings -> AI & Writing Assistant."
        )

    user_prompt_parts = [f"Tone: {tone or cfg.ai_default_tone}"]
    if sender_name.strip():
        user_prompt_parts.append(f"Sender Name: {sender_name.strip()}")
    if recipient_hint.strip():
        user_prompt_parts.append(f"Recipient: {recipient_hint.strip()}")
    user_prompt_parts.append(f"Subject: {clean_subject or '(none)'}")
    user_prompt_parts.append(f"Draft Body:\n{clean_body or '(empty — draft from subject)'}")

    headers = {"Content-Type": "application/json"}
    if resolved_key.strip():
        headers["Authorization"] = f"Bearer {resolved_key.strip()}"

    payload = {
        "model": model,
        "temperature": 0.4,
        "messages": [
            {"role": "system", "content": _build_system_prompt(tone or cfg.ai_default_tone)},
            {"role": "user", "content": "\n\n".join(user_prompt_parts)},
        ],
    }

    url = f"{base_url}/chat/completions"
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 404:
                fallback_model = _discover_fallback_model(client, base_url, headers, model)
                if fallback_model:
                    payload["model"] = fallback_model
                    resp = client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException as exc:
        raise AiAssistantError("AI request timed out. Please try again.") from exc
    except httpx.HTTPError as exc:
        raise AiAssistantError(f"Network error contacting AI provider: {exc}") from exc

    if resp.status_code == 401:
        raise AiAssistantError("AI API key was rejected (401 Unauthorized). Check Settings.")
    if resp.status_code >= 400:
        detail = resp.text[:240].strip()
        raise AiAssistantError(f"AI provider returned HTTP {resp.status_code}: {detail}")

    try:
        body_json = resp.json()
        content = body_json["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise AiAssistantError("Unexpected response format from AI provider.") from exc

    result = _extract_json_payload(str(content), clean_subject)
    if not result.body:
        raise AiAssistantError("AI returned an empty email body.")
    return result


def verify_ai_connection(
    provider: str,
    base_url: str,
    model: str,
    api_key: str,
) -> tuple[bool, str]:
    """Verify connectivity and credentials against the configured AI endpoint."""
    resolved_url, resolved_model, requires_key = resolve_provider_endpoint(provider, base_url, model)
    if not resolved_url:
        return False, "Enter a Base URL first."
    if not resolved_model:
        return False, "Enter a Model name first."
    if requires_key and not (api_key or "").strip():
        return False, "Enter an API key first."

    headers = {"Content-Type": "application/json"}
    if (api_key or "").strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    payload = {
        "model": resolved_model,
        "max_tokens": 12,
        "messages": [{"role": "user", "content": "Reply with OK."}],
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(f"{resolved_url}/chat/completions", headers=headers, json=payload)
            if resp.status_code == 404:
                fallback_model = _discover_fallback_model(client, resolved_url, headers, resolved_model)
                if fallback_model:
                    payload["model"] = fallback_model
                    retry_resp = client.post(
                        f"{resolved_url}/chat/completions", headers=headers, json=payload
                    )
                    if retry_resp.status_code == 200:
                        return (
                            True,
                            f"Connected to {fallback_model} ('{resolved_model}' is retired; update Model to '{fallback_model}').",
                        )
                    resp = retry_resp
        if resp.status_code == 200:
            return True, f"Connected to {resolved_model} successfully."
        return False, f"HTTP {resp.status_code}: {resp.text[:160].strip()}"
    except httpx.HTTPError as exc:
        return False, f"Connection failed: {exc}"

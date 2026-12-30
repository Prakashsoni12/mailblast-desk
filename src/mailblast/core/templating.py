"""HTML template placeholder extraction, sandboxed rendering, and plain-text fallback."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup
from jinja2.sandbox import SandboxedEnvironment

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")
_ENV = SandboxedEnvironment()


def extract_placeholders(*texts: str) -> list[str]:
    """Return a sorted, deduplicated list of {{Placeholder}} keys found in the given strings."""
    found: list[str] = []
    seen: set[str] = set()
    for text in texts:
        for match in _PLACEHOLDER_RE.finditer(text or ""):
            key = match.group(1)
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


def render_template_string(template_str: str, context: dict[str, Any]) -> str:
    """Render a {{Placeholder}} string safely using Jinja2 SandboxedEnvironment."""
    if not template_str:
        return ""
    safe_ctx = {k: ("" if v is None else str(v)) for k, v in context.items()}
    tpl = _ENV.from_string(template_str)
    return tpl.render(**safe_ctx)


def html_to_plain_text(html: str) -> str:
    """Convert HTML email body to readable plain text for multipart/alternative."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)

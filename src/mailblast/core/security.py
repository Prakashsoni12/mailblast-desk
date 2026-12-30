"""Credential storage via Windows Credential Manager (keyring) and HTML sanitization."""

from __future__ import annotations

import re

import keyring
from bs4 import BeautifulSoup, NavigableString
from keyring.errors import PasswordDeleteError

KEYRING_SERVICE = "MailBlastDesk"

_DANGEROUS_TAGS = {
    "script", "iframe", "frame", "frameset", "object", "embed",
    "applet", "form", "base", "link",
}
_DANGEROUS_CSS_RE = re.compile(
    r"(expression\s*\(|javascript\s*:|vbscript\s*:|@import|behavior\s*:)",
    re.IGNORECASE,
)
_DANGEROUS_URL_RE = re.compile(
    r"^\s*(javascript|vbscript|data\s*:\s*text/html)\s*:",
    re.IGNORECASE,
)
_ORPHAN_CSS_RE = re.compile(
    r"^\s*(?:@(?:media|font-face|supports|keyframes)[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}|[^{}<>]+?\{[^{}<>]*:[^{}<>]*\})+\s*$",
    re.IGNORECASE | re.DOTALL,
)


def _account_key(account_id: int) -> str:
    return f"account:{account_id}"


def save_account_secret(account_id: int, secret: str) -> None:
    """Store an account password or app password in Windows Credential Manager."""
    keyring.set_password(KEYRING_SERVICE, _account_key(account_id), secret)


def get_account_secret(account_id: int) -> str | None:
    """Retrieve an account password or app password from Windows Credential Manager."""
    return keyring.get_password(KEYRING_SERVICE, _account_key(account_id))


def delete_account_secret(account_id: int) -> None:
    """Delete an account password from Windows Credential Manager if it exists."""
    try:
        keyring.delete_password(KEYRING_SERVICE, _account_key(account_id))
    except PasswordDeleteError:
        pass


def _ai_api_key_name(provider: str) -> str:
    clean = (provider or "openai").strip().lower()
    return f"ai_api_key:{clean}"


def save_ai_api_key(provider: str, api_key: str) -> None:
    """Store an AI provider API key in Windows Credential Manager."""
    keyring.set_password(KEYRING_SERVICE, _ai_api_key_name(provider), api_key)


def get_ai_api_key(provider: str) -> str | None:
    """Retrieve an AI provider API key from Windows Credential Manager."""
    return keyring.get_password(KEYRING_SERVICE, _ai_api_key_name(provider))


def delete_ai_api_key(provider: str) -> None:
    """Delete an AI provider API key from Windows Credential Manager if it exists."""
    try:
        keyring.delete_password(KEYRING_SERVICE, _ai_api_key_name(provider))
    except PasswordDeleteError:
        pass


def sanitize_email_html(html: str) -> str:
    """Strip unsafe scripts/event handlers from incoming HTML email while preserving safe HTML & CSS."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")

    for tag in soup.find_all(list(_DANGEROUS_TAGS)):
        tag.decompose()

    for meta in soup.find_all("meta"):
        http_equiv = str(meta.get("http-equiv", "")).lower()
        if http_equiv == "refresh":
            meta.decompose()

    for style_tag in soup.find_all("style"):
        css_text = style_tag.string or style_tag.get_text() or ""
        cleaned_css = _DANGEROUS_CSS_RE.sub("/* blocked */", css_text)
        style_tag.string = cleaned_css

    # Recover orphaned CSS text nodes left behind by earlier bleach sanitization
    for text_node in list(soup.find_all(string=True)):
        if not isinstance(text_node, NavigableString):
            continue
        parent_name = text_node.parent.name.lower() if text_node.parent and text_node.parent.name else ""
        if parent_name in ("style", "script", "pre", "code", "textarea"):
            continue
        raw_txt = str(text_node)
        if "{" in raw_txt and "}" in raw_txt and ":" in raw_txt and _ORPHAN_CSS_RE.match(raw_txt):
            new_style = soup.new_tag("style")
            new_style.string = _DANGEROUS_CSS_RE.sub("/* blocked */", raw_txt.strip())
            text_node.replace_with(new_style)

    for tag in soup.find_all(True):
        attrs = dict(tag.attrs)
        for attr_name, attr_val in attrs.items():
            low_attr = attr_name.lower()
            if low_attr.startswith("on"):
                del tag.attrs[attr_name]
                continue
            if low_attr == "style" and isinstance(attr_val, str):
                tag.attrs[attr_name] = _DANGEROUS_CSS_RE.sub("", attr_val)
            elif low_attr in ("href", "src", "action", "xlink:href") and isinstance(attr_val, str):
                if _DANGEROUS_URL_RE.match(attr_val):
                    del tag.attrs[attr_name]

    return str(soup)

"""Offline spellcheck service with user dictionary and email-aware token filtering."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from spellchecker import SpellChecker

from mailblast.config.settings import get_app_data_dir

_URL_OR_EMAIL_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"\b[A-Za-z][A-Za-z']*[A-Za-z]\b|\b[A-Za-z]\b")
_QUOTED_BLOCK_MARKER_RE = re.compile(
    r"^(?:On .+wrote:|---+\s*Original Message\s*---+|-+\s*Forwarded message\s*-+)$",
    re.IGNORECASE,
)


def _match_casing(original: str, candidate: str) -> str:
    if not original or not candidate:
        return candidate
    if original.isupper() and len(original) > 1:
        return candidate.upper()
    if original[0].isupper():
        return candidate[0].upper() + candidate[1:]
    return candidate


class SpellCheckService:
    """Thread-safe wrapper around pyspellchecker with persistent user dictionary."""

    def __init__(self, dictionary_path: Path | None = None) -> None:
        self._lock = threading.Lock()
        self._spell = SpellChecker(language="en")
        self._session_ignored: set[str] = set()
        self._dict_path = dictionary_path or (get_app_data_dir() / "user_dictionary.txt")
        self._load_user_dictionary()

    def _load_user_dictionary(self) -> None:
        if not self._dict_path.is_file():
            return
        try:
            words = [
                line.strip().lower()
                for line in self._dict_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if words:
                self._spell.word_frequency.load_words(words)
        except OSError:
            pass

    def is_ignored_token(self, word: str) -> bool:
        if not word or len(word) <= 1:
            return True
        if any(ch.isdigit() for ch in word):
            return True
        if word.isupper() and len(word) >= 2:
            return True
        low = word.lower()
        if low in self._session_ignored:
            return True
        return False

    def is_misspelled(self, word: str) -> bool:
        if self.is_ignored_token(word):
            return False
        low = word.lower()
        with self._lock:
            if low in self._session_ignored:
                return False
            if low in self._spell:
                return False
            # Handle simple possessive "'s"
            if low.endswith("'s") and len(low) > 2 and low[:-2] in self._spell:
                return False
            return True

    def find_misspellings(self, line: str) -> list[tuple[int, int, str]]:
        """Return [(start, end, word), ...] for misspelled words in a single line."""
        if not line or line.lstrip().startswith(">"):
            return []

        excluded_ranges = [m.span() for m in _URL_OR_EMAIL_RE.finditer(line)]
        results: list[tuple[int, int, str]] = []
        for match in _WORD_RE.finditer(line):
            start, end = match.span()
            if any(ex_s <= start and end <= ex_e for ex_s, ex_e in excluded_ranges):
                continue
            word = match.group(0)
            if self.is_misspelled(word):
                results.append((start, end, word))
        return results

    def suggestions(self, word: str, limit: int = 5) -> list[str]:
        if not word:
            return []
        low = word.lower()
        with self._lock:
            best = self._spell.correction(low)
            candidates = self._spell.candidates(low) or set()
            ranked: list[str] = []
            if best and best != low:
                ranked.append(best)
            # Sort remaining candidates by word frequency descending
            others = sorted(
                (c for c in candidates if c != low and c != best),
                key=lambda c: self._spell.word_frequency[c],
                reverse=True,
            )
            ranked.extend(others)
        return [_match_casing(word, item) for item in ranked[:limit]]

    def ignore_word(self, word: str) -> None:
        clean = (word or "").strip().lower()
        if not clean:
            return
        with self._lock:
            self._session_ignored.add(clean)

    def add_to_dictionary(self, word: str) -> None:
        clean = (word or "").strip().lower()
        if not clean:
            return
        with self._lock:
            self._spell.word_frequency.load_words([clean])
            self._session_ignored.add(clean)
            try:
                self._dict_path.parent.mkdir(parents=True, exist_ok=True)
                existing: set[str] = set()
                if self._dict_path.is_file():
                    existing = {
                        ln.strip().lower()
                        for ln in self._dict_path.read_text(encoding="utf-8").splitlines()
                        if ln.strip()
                    }
                if clean not in existing:
                    with self._dict_path.open("a", encoding="utf-8") as fh:
                        fh.write(f"{clean}\n")
            except OSError:
                pass

    @staticmethod
    def is_quoted_reply_marker(line: str) -> bool:
        return bool(_QUOTED_BLOCK_MARKER_RE.match((line or "").strip()))


_DEFAULT_SERVICE: SpellCheckService | None = None
_DEFAULT_LOCK = threading.Lock()


def get_spellcheck_service() -> SpellCheckService:
    """Return a shared SpellCheckService instance."""
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        if _DEFAULT_SERVICE is None:
            _DEFAULT_SERVICE = SpellCheckService()
        return _DEFAULT_SERVICE


def is_spellcheck_loaded() -> bool:
    """Return True if the shared SpellCheckService dictionary is currently in memory."""
    with _DEFAULT_LOCK:
        return _DEFAULT_SERVICE is not None


def release_spellcheck_service() -> bool:
    """Drop the shared SpellCheckService instance so its dictionary memory can be reclaimed."""
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        if _DEFAULT_SERVICE is None:
            return False
        _DEFAULT_SERVICE = None
        return True

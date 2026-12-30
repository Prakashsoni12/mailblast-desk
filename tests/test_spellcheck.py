"""Tests for offline spellcheck service."""

from __future__ import annotations

from pathlib import Path

from mailblast.core.spellcheck import SpellCheckService


def test_find_misspellings_and_suggestions(tmp_path: Path) -> None:
    svc = SpellCheckService(dictionary_path=tmp_path / "user_dict.txt")
    hits = svc.find_misspellings("Helo world, please recieve the documnt.")
    words = [w for _s, _e, w in hits]
    assert "Helo" in words
    assert "recieve" in words
    assert "documnt" in words
    assert "world" not in words

    sugs = svc.suggestions("recieve")
    assert "receive" in sugs

    cap_sugs = svc.suggestions("Helo")
    assert cap_sugs and cap_sugs[0][0].isupper()


def test_skips_urls_emails_acronyms_and_quoted_lines(tmp_path: Path) -> None:
    svc = SpellCheckService(dictionary_path=tmp_path / "user_dict.txt")
    line = "Contact foo.bar@example.com or https://example.com/xyzzy about SMTP v2."
    assert svc.find_misspellings(line) == []
    assert svc.find_misspellings("> recieve this quoted typo") == []


def test_add_to_dictionary_persists_and_ignore_word(tmp_path: Path) -> None:
    dict_path = tmp_path / "user_dict.txt"
    svc = SpellCheckService(dictionary_path=dict_path)
    assert svc.is_misspelled("Mailblast")

    svc.add_to_dictionary("Mailblast")
    assert not svc.is_misspelled("Mailblast")
    assert "mailblast" in dict_path.read_text(encoding="utf-8")

    # Reload from disk in a fresh instance
    svc2 = SpellCheckService(dictionary_path=dict_path)
    assert not svc2.is_misspelled("Mailblast")

    assert svc2.is_misspelled("zxqword")
    svc2.ignore_word("zxqword")
    assert not svc2.is_misspelled("zxqword")

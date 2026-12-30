"""Tests for template placeholder extraction, rendering, and TemplateRepository."""

from __future__ import annotations

from pathlib import Path

from mailblast.core.templating import (
    extract_placeholders,
    html_to_plain_text,
    render_template_string,
)
from mailblast.db.connection import Database
from mailblast.db.repositories.template_repo import Template, TemplateRepository


def test_placeholder_extraction_and_rendering() -> None:
    keys = extract_placeholders(
        "Hello {{Name}}", "<p>Welcome {{ Company }} in {{City}}, {{Name}}!</p>"
    )
    assert keys == ["Name", "Company", "City"]

    rendered = render_template_string(
        "Hi {{Name}} at {{Company}}", {"Name": "Sara", "Company": "Contoso"}
    )
    assert rendered == "Hi Sara at Contoso"

    plain = html_to_plain_text("<p>Hello <b>Sara</b></p><script>alert(1)</script><p>Line 2</p>")
    assert "Hello" in plain
    assert "Line 2" in plain
    assert "alert" not in plain


def test_template_repository_crud(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "tpl.db")
    repo = TemplateRepository(db)

    saved = repo.save(
        Template(
            id=None,
            name="Intro",
            subject_tpl="Hi {{Name}}",
            html_body="<p>From {{Company}}</p>",
        )
    )
    assert saved.id is not None
    assert saved.placeholders == ["Name", "Company"]
    assert len(repo.list_all()) == 1

    repo.delete(saved.id)
    assert repo.list_all() == []

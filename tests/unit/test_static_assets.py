"""L'interface ne dépend d'aucun serveur externe, et chaque texte traduit l'est en trois langues."""

import json
import re
from pathlib import Path

UI = Path(__file__).parents[2] / "src" / "boussole" / "ui"
STATIC = UI / "static"


def test_pages_only_load_files_served_by_the_application() -> None:
    for page in (UI / "templates").glob("*.html"):
        for link in re.findall(r'(?:src|href)="([^"{]+\.(?:js|css|png|svg))', page.read_text()):
            assert link.startswith("/static/"), (page.name, link)
            assert (STATIC / link.removeprefix("/static/")).is_file(), (page.name, link)
    css = (STATIC / "z12pm.css").read_text()
    links = re.findall(r"url\(([^)]+)\)", css)
    assert links and all((STATIC / link).is_file() for link in links)


def test_every_translated_text_has_three_languages_once() -> None:
    script = (STATIC / "langues.js").read_text()
    table = re.search(r"const WORDS = (\[.*?\n\]);", script, re.DOTALL)
    assert table
    rows = json.loads(table[1])
    assert all(len(row) == 3 and all(row) for row in rows)
    assert len({row[0] for row in rows}) == len(rows)


def test_what_people_write_is_never_translated() -> None:
    page = (UI / "templates" / "projects.html").read_text()
    assert 'translate="no"' in page
    assert '[translate="no"]' in (STATIC / "langues.js").read_text()

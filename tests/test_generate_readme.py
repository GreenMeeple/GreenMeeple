"""Offline unit tests for generateReadme.py."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

import generateReadme as gen

FIXTURES_DIR = Path(__file__).parent / "fixtures"

SAMPLE_README = """# Header outside markers

Manual intro paragraph that must never be touched.

<!-- PROJECTS:START -->
Old projects content
<!-- PROJECTS:END -->

Middle manual prose.

<!-- BLOG:START -->
Old blog content
<!-- BLOG:END -->

Footer outside markers.
"""


def _mock_response(
    *,
    content: bytes = b"",
    json_data: object = None,
    status_code: int = 200,
    url: str = "https://example.com",
    content_type: str = "text/html; charset=utf-8",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.content = content
    resp.url = url
    resp.headers = {"content-type": content_type}
    if json_data is not None:
        resp.json.return_value = json_data
    if status_code >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(f"HTTP {status_code}")
    else:
        resp.raise_for_status.return_value = None
    return resp


def test_parse_notionnext_archive_filters_sorts_and_prefixes_locale() -> None:
    html_bytes = (FIXTURES_DIR / "blog_notionnext.html").read_bytes()
    posts = gen.parse_blog_response(
        html_bytes,
        base_url="https://greenmeeple.vercel.app/en/archive",
        content_type="text/html; charset=utf-8",
        limit=5,
    )

    assert len(posts) == 5
    assert [p.date for p in posts] == [
        "2026-04-22",
        "2026-04-21",
        "2026-01-25",
        "2026-01-18",
        "2026-01-10",
    ]
    assert posts[0].url == "https://greenmeeple.vercel.app/en/article/CoB-1"
    assert posts[2].url == "https://greenmeeple.vercel.app/en/article/algodat-ch11-2"
    # Invisible drafts and non-Post pages are excluded
    assert all("Draft" not in p.title and "About Page" not in p.title for p in posts)


def test_parse_rss_feed_normalizes_double_slashes_and_sorts_dates() -> None:
    xml_bytes = (FIXTURES_DIR / "blog_rss.xml").read_bytes()
    posts = gen.parse_blog_response(
        xml_bytes,
        base_url="https://greenmeeple.vercel.app/rss/feed.xml",
        content_type="application/xml",
        limit=5,
    )

    assert len(posts) == 3
    assert posts[0].date == "2026-04-22"
    assert posts[0].url == "https://greenmeeple.vercel.app/article/CoB-1"
    assert posts[2].date == "2025-12-22"
    assert posts[2].title == "[數據結構與算法] 10.2 Depth First Search - AlgoDat"


def test_parse_hexo_timeline_resolves_relative_urls_and_skips_incomplete() -> None:
    html_bytes = (FIXTURES_DIR / "blog_hexo.html").read_bytes()
    posts = gen.parse_blog_response(
        html_bytes,
        base_url="https://greenmeeple.github.io/archives/",
        content_type="text/html",
        limit=5,
    )

    assert len(posts) == 3
    assert posts[0] == gen.BlogPost(
        title="python-telegram-bot [notes] & tips",
        url="https://greenmeeple.github.io/python/tgbot/",
        date="2025-05-09",
    )
    assert posts[1] == gen.BlogPost(
        title="UdS Fahrplan Bot",
        url="https://greenmeeple.github.io/projects/udsfahrplan-bot/",
        date=None,
    )
    assert posts[2].date == "2025-04-01"


def test_render_projects_section_enriches_stars_escapes_markdown_and_uses_fallbacks() -> None:
    payload = json.loads((FIXTURES_DIR / "github_repos.json").read_text(encoding="utf-8"))
    repos = gen.parse_github_repos(payload)

    rendered = gen.render_projects_section(repos)

    # Stars shown only when > 0
    assert "[**hexo-zhruby**](https://github.com/GreenMeeple/hexo-zhruby) · ★ 3" in rendered
    assert "[**MensaarLecker**](https://github.com/GreenMeeple/MensaarLecker) · ★ 2" in rendered
    assert "[**uds-fahrplan**](https://github.com/GreenMeeple/uds-fahrplan) |" in rendered
    assert "★ 0" not in rendered

    # Special characters in repo descriptions and names are escaped cleanly
    assert "Automated scraper \\| static website for Saarbrücken Mensa." in rendered
    assert "&lt;ruby&gt;" in rendered
    assert "[**Azul\\_Test**](https://github.com/GreenMeeple/Azul_Test)" in rendered

    # Null GitHub description falls back cleanly to curated description
    assert (
        "Arctic Seal Sanctuary — scratch Nico's belly to rescue real seals into "
        "the community Sealtabase and bonk imposters."
    ) in rendered

    # Curated live links (demos, Telegram bots, npm) are present
    assert "[Live Demo](https://greenmeeple.github.io/MensaarLecker/)" in rendered
    assert "[@Mensaar\\_Bot](https://t.me/Mensaar_Bot)" in rendered
    assert "[@udsfahrbot](https://t.me/udsfahrbot)" in rendered
    assert "[npm](https://www.npmjs.com/package/hexo-zhruby)" in rendered


def test_render_blog_section_escapes_special_markdown_characters() -> None:
    posts = [
        gen.BlogPost(
            title="[Notes] 11.2 Dijkstra's & Bellman_Ford *Algorithm* | <AlgoDat> `O(V+E)`",
            url="https://greenmeeple.vercel.app/en/article/algodat-ch11-2",
            date="2026-01-25",
        ),
        gen.BlogPost(
            title="Post Without Date",
            url="https://greenmeeple.vercel.app/en/article/no-date",
            date=None,
        ),
    ]

    rendered = gen.render_blog_section(posts)
    assert (
        "- `2026-01-25` — [\\[Notes\\] 11.2 Dijkstra's & Bellman\\_Ford "
        "\\*Algorithm\\* | &lt;AlgoDat&gt; \\`O(V+E)\\`]"
        "(https://greenmeeple.vercel.app/en/article/algodat-ch11-2)"
    ) in rendered
    assert "- [Post Without Date](https://greenmeeple.vercel.app/en/article/no-date)" in rendered


def test_marker_replacement_preserves_manual_content_and_is_idempotent() -> None:
    payload = json.loads((FIXTURES_DIR / "github_repos.json").read_text(encoding="utf-8"))
    repos = gen.parse_github_repos(payload)
    posts = gen.parse_blog_response(
        (FIXTURES_DIR / "blog_notionnext.html").read_bytes(),
        base_url="https://greenmeeple.vercel.app/en/archive",
    )

    projects_md = gen.render_projects_section(repos)
    blog_md = gen.render_blog_section(posts)

    first_pass = gen.update_readme_content(
        SAMPLE_README,
        projects_markdown=projects_md,
        blog_markdown=blog_md,
    )
    second_pass = gen.update_readme_content(
        first_pass,
        projects_markdown=projects_md,
        blog_markdown=blog_md,
    )

    assert first_pass == second_pass
    assert "# Header outside markers" in first_pass
    assert "Manual intro paragraph that must never be touched." in first_pass
    assert "Middle manual prose." in first_pass
    assert "Footer outside markers." in first_pass
    assert "Old projects content" not in first_pass
    assert "Old blog content" not in first_pass


def test_fetch_blog_posts_falls_back_to_rss_when_primary_fails() -> None:
    xml_bytes = (FIXTURES_DIR / "blog_rss.xml").read_bytes()
    session = MagicMock()
    session.get.side_effect = [
        requests.ConnectionError("primary down"),
        _mock_response(
            content=xml_bytes,
            url="https://greenmeeple.vercel.app/rss/feed.xml",
            content_type="application/xml",
        ),
    ]

    posts = gen.fetch_blog_posts(
        session,
        primary_url="https://greenmeeple.vercel.app/en/archive",
        fallback_url="https://greenmeeple.vercel.app/rss/feed.xml",
        limit=5,
    )

    assert len(posts) == 3
    assert posts[0].url == "https://greenmeeple.vercel.app/article/CoB-1"


def test_main_preserves_existing_sections_on_network_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(SAMPLE_README, encoding="utf-8")

    failing_session = MagicMock()
    failing_session.get.side_effect = requests.Timeout("timed out")
    monkeypatch.setattr(gen, "build_session", lambda github_token=None: failing_session)

    # Default mode: warns and keeps README intact
    exit_code = gen.main(["--readme", str(readme)])
    assert exit_code == 0
    assert readme.read_text(encoding="utf-8") == SAMPLE_README
    stderr = capsys.readouterr().err
    assert "preserving existing section" in stderr

    # Strict mode: exits non-zero without corrupting README
    strict_code = gen.main(["--readme", str(readme), "--strict"])
    assert strict_code == 1
    assert readme.read_text(encoding="utf-8") == SAMPLE_README


def test_main_cli_check_dry_run_and_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(SAMPLE_README, encoding="utf-8")

    repos_json = json.loads((FIXTURES_DIR / "github_repos.json").read_text(encoding="utf-8"))
    blog_bytes = (FIXTURES_DIR / "blog_notionnext.html").read_bytes()

    session = MagicMock()

    def fake_get(url: str, **kwargs: object) -> MagicMock:
        if "api.github.com" in url:
            return _mock_response(json_data=repos_json, url=url, content_type="application/json")
        return _mock_response(content=blog_bytes, url=url, content_type="text/html; charset=utf-8")

    session.get.side_effect = fake_get
    monkeypatch.setattr(gen, "build_session", lambda github_token=None: session)

    # --offline --check validates markers without network calls
    assert gen.main(["--readme", str(readme), "--offline", "--check"]) == 0

    # --check detects outdated README without modifying disk
    assert gen.main(["--readme", str(readme), "--check"]) == 1
    assert readme.read_text(encoding="utf-8") == SAMPLE_README

    # --dry-run prints updated content without modifying disk
    assert gen.main(["--readme", str(readme), "--dry-run"]) == 0
    stdout = capsys.readouterr().out
    assert "MensaarLecker" in stdout
    assert "The Castles of Burgundy" in stdout
    assert readme.read_text(encoding="utf-8") == SAMPLE_README

    # Normal run writes README, then --check passes (idempotent)
    assert gen.main(["--readme", str(readme)]) == 0
    assert gen.main(["--readme", str(readme), "--check"]) == 0


def test_main_errors_cleanly_when_markers_missing(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# No markers here\n", encoding="utf-8")
    assert gen.main(["--readme", str(readme), "--offline"]) == 1
    assert readme.read_text(encoding="utf-8") == "# No markers here\n"

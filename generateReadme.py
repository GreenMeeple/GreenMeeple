#!/usr/bin/env python3
"""Generate and update dynamic sections of the GreenMeeple GitHub profile README.

Updates content strictly between HTML marker comments:
  - <!-- PROJECTS:START --> ... <!-- PROJECTS:END -->
  - <!-- BLOG:START --> ... <!-- BLOG:END -->

Manual prose, layout, and badges outside the markers are preserved untouched.
If a remote source is temporarily unreachable, the existing section is kept intact
(unless --strict is specified).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import requests
from lxml import etree
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

DEFAULT_README_PATH = Path("README.md")
DEFAULT_GITHUB_USER = "GreenMeeple"
DEFAULT_BLOG_URL = "https://greenmeeple.vercel.app/en/archive"
DEFAULT_BLOG_FALLBACK_URL = "https://greenmeeple.vercel.app/rss/feed.xml"
DEFAULT_BLOG_ARCHIVE_LINK = "https://greenmeeple.vercel.app/en/archive"
DEFAULT_MAX_POSTS = 5
DEFAULT_TIMEOUT = 15.0

PROJECTS_START = "<!-- PROJECTS:START -->"
PROJECTS_END = "<!-- PROJECTS:END -->"
BLOG_START = "<!-- BLOG:START -->"
BLOG_END = "<!-- BLOG:END -->"

USER_AGENT = "GreenMeeple-Profile-README-Generator/2.0 (+https://github.com/GreenMeeple/GreenMeeple)"

NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
ISO_DATE_RE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")


@dataclass(frozen=True)
class ProjectSpec:
    """Curated repository specification for the Featured Projects showcase."""

    repo: str
    fallback_description: str
    links: tuple[tuple[str, str], ...] = ()
    stack_override: str | None = None
    display_name: str | None = None


@dataclass(frozen=True)
class RepoMetadata:
    """Normalized subset of GitHub repository metadata."""

    name: str
    html_url: str
    description: str | None
    language: str | None
    stargazers_count: int
    homepage: str | None = None


@dataclass(frozen=True)
class BlogPost:
    """Normalized blog post entry."""

    title: str
    url: str
    date: str | None = None


FEATURED_PROJECTS: tuple[ProjectSpec, ...] = (
    ProjectSpec(
        repo="LLM-App-Automation",
        fallback_description=(
            "Python automation toolkit (uiautomator2) to interact with and collect "
            "responses from LLM-powered mobile apps."
        ),
    ),
    ProjectSpec(
        repo="LLM-App-AppCrawler",
        fallback_description=(
            "Python crawler collecting AI & LLM app metadata from the Apple App Store "
            "and Google Play Store into MongoDB."
        ),
    ),
    ProjectSpec(
        repo="MensaarLecker",
        fallback_description=(
            "Multi-campus Saarland Mensa web app, French Fries analytics tracker, "
            "and Telegram bot (@Mensaar_Bot) powered by the mensaar.de JSON API "
            "and GitHub Actions."
        ),
        stack_override="Python · HTML · JS",
        links=(
            ("Live Demo", "https://greenmeeple.github.io/MensaarLecker/"),
            ("@Mensaar_Bot", "https://t.me/Mensaar_Bot"),
        ),
    ),
    ProjectSpec(
        repo="uds-fahrplan",
        fallback_description=(
            "Bilingual (EN/DE) Saarland University Telegram transit bot offering "
            "live SaarVV & Luxembourg departures, trip planning, GPS nearest stops, "
            "and inline search."
        ),
        links=(("@udsfahrbot", "https://t.me/udsfahrbot"),),
    ),
    ProjectSpec(
        repo="hafas-bitmask-calculator",
        fallback_description=(
            "44-operator HAFAS product bitmask workbench with multi-base inputs, "
            "interactive bit ruler, API code snippets, and cross-profile comparator."
        ),
        stack_override="React · Vite · JS",
        links=(("Live Demo", "https://greenmeeple.github.io/hafas-bitmask-calculator/"),),
    ),
    ProjectSpec(
        repo="hexo-zhruby",
        fallback_description=(
            "Hexo tag plugin for HTML <ruby> annotations supporting Jyutping "
            "(Cantonese), Zhuyin, and Pinyin across Traditional and Simplified Chinese."
        ),
        links=(("npm", "https://www.npmjs.com/package/hexo-zhruby"),),
    ),
    ProjectSpec(
        repo="Azul_Test",
        fallback_description=(
            "Digital adaptation of the board game Azul featuring C++ core logic, "
            "Python AI interface, and Lua/LÖVE2D web playable build."
        ),
        stack_override="C++ · Python · Lua",
        links=(("Live Demo", "https://greenmeeple.github.io/Azul_Test/"),),
    ),
    ProjectSpec(
        repo="SealLoverBtn",
        fallback_description=(
            "Arctic Seal Sanctuary — scratch Nico's belly to rescue real seals into "
            "the community Sealtabase and bonk imposters."
        ),
        stack_override="Flask · PostgreSQL · JS",
        links=(("Live Demo", "https://greenmeeple.github.io/SealLoverBtn/"),),
    ),
)


def build_session(github_token: str | None = None) -> requests.Session:
    """Create a requests Session configured with retries and sensible headers."""
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.6,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": USER_AGENT})
    if github_token:
        session.headers["Authorization"] = f"Bearer {github_token}"
    return session


def normalize_url(url: str) -> str:
    """Collapse accidental duplicate slashes in URL paths while preserving scheme."""
    parts = urlsplit(url.strip())
    clean_path = re.sub(r"/{2,}", "/", parts.path)
    return urlunsplit((parts.scheme, parts.netloc, clean_path, parts.query, parts.fragment))


def normalize_date(raw: str | None) -> str | None:
    """Normalize ISO-like or RFC-2822 dates into YYYY-MM-DD."""
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None

    iso_match = ISO_DATE_RE.search(text)
    if iso_match:
        year, month, day = (int(group) for group in iso_match.groups())
        return f"{year:04d}-{month:02d}-{day:02d}"

    try:
        parsed = parsedate_to_datetime(text)
        return parsed.strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        return None


def escape_markdown(text: str, *, escape_pipe: bool = False) -> str:
    """Escape characters that could break Markdown links, formatting, or tables."""
    collapsed = " ".join(text.split())
    escaped = collapsed.replace("\\", "\\\\")
    for ch in ("[", "]", "*", "_", "`"):
        escaped = escaped.replace(ch, f"\\{ch}")
    escaped = escaped.replace("<", "&lt;").replace(">", "&gt;")
    if escape_pipe:
        escaped = escaped.replace("|", "\\|")
    return escaped


def parse_github_repos(payload: Sequence[dict[str, object]]) -> dict[str, RepoMetadata]:
    """Parse GitHub REST API repository objects keyed by lowercase repo name."""
    repos: dict[str, RepoMetadata] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        html_url = item.get("html_url")
        if not isinstance(name, str) or not isinstance(html_url, str):
            continue
        raw_desc = item.get("description")
        raw_lang = item.get("language")
        raw_stars = item.get("stargazers_count", 0)
        raw_homepage = item.get("homepage")
        stars = raw_stars if isinstance(raw_stars, int) else 0
        repos[name.lower()] = RepoMetadata(
            name=name,
            html_url=html_url,
            description=(
                raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
            ),
            language=(
                raw_lang.strip() if isinstance(raw_lang, str) and raw_lang.strip() else None
            ),
            stargazers_count=max(0, stars),
            homepage=(
                raw_homepage.strip()
                if isinstance(raw_homepage, str) and raw_homepage.strip()
                else None
            ),
        )
    return repos


def fetch_github_repos(
    session: requests.Session,
    username: str,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, RepoMetadata]:
    """Fetch public repositories for a GitHub user."""
    url = f"https://api.github.com/users/{username}/repos"
    resp = session.get(
        url,
        params={"per_page": 100, "sort": "updated"},
        headers={"Accept": "application/vnd.github+json"},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError("Unexpected GitHub API payload: expected a list of repositories.")
    return parse_github_repos(data)


def _locale_prefix_from_url(base_url: str) -> str:
    """Extract a leading 2-letter locale prefix (e.g. '/en') from a URL if present."""
    parts = urlsplit(base_url)
    segments = [seg for seg in parts.path.split("/") if seg]
    if segments and re.fullmatch(r"[a-z]{2}(?:-[A-Za-z]{2})?", segments[0]):
        return f"/{segments[0]}"
    return ""


def parse_notionnext_archive(
    html_text: str,
    base_url: str,
    limit: int = DEFAULT_MAX_POSTS,
) -> list[BlogPost]:
    """Parse latest posts from a NotionNext archive page via __NEXT_DATA__."""
    match = NEXT_DATA_RE.search(html_text)
    if not match:
        return []
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return []

    page_props = payload.get("props", {}).get("pageProps", {})
    raw_posts: list[dict[str, object]] = []
    archive_posts = page_props.get("archivePosts")
    if isinstance(archive_posts, dict):
        for group in archive_posts.values():
            if isinstance(group, list):
                raw_posts.extend(p for p in group if isinstance(p, dict))
    elif isinstance(page_props.get("posts"), list):
        raw_posts.extend(p for p in page_props["posts"] if isinstance(p, dict))

    if not raw_posts:
        return []

    parts = urlsplit(base_url)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    locale_prefix = _locale_prefix_from_url(base_url)

    parsed: list[BlogPost] = []
    seen_urls: set[str] = set()
    for item in raw_posts:
        status = item.get("status")
        post_type = item.get("type")
        if isinstance(status, str) and status.lower() != "published":
            continue
        if isinstance(post_type, str) and post_type.lower() != "post":
            continue

        title = item.get("title")
        slug = item.get("slug") or item.get("href")
        if (
            not isinstance(title, str)
            or not title.strip()
            or not isinstance(slug, str)
            or not slug.strip()
        ):
            continue

        date_obj = item.get("date")
        raw_date: str | None = None
        if isinstance(date_obj, dict) and isinstance(date_obj.get("start_date"), str):
            raw_date = date_obj["start_date"]
        elif isinstance(item.get("publishDay"), str):
            raw_date = item["publishDay"]

        clean_slug = slug.strip()
        if clean_slug.startswith(("http://", "https://")):
            post_url = normalize_url(clean_slug)
        else:
            rel_path = clean_slug.lstrip("/")
            if locale_prefix and not rel_path.startswith(locale_prefix.lstrip("/") + "/"):
                rel_path = f"{locale_prefix.lstrip('/')}/{rel_path}"
            post_url = normalize_url(f"{origin}/{rel_path}" if origin else f"/{rel_path}")

        if post_url in seen_urls:
            continue
        seen_urls.add(post_url)
        parsed.append(BlogPost(title=title.strip(), url=post_url, date=normalize_date(raw_date)))

    parsed.sort(key=lambda post: post.date or "", reverse=True)
    return parsed[:limit]


def parse_rss_feed(xml_bytes: bytes, limit: int = DEFAULT_MAX_POSTS) -> list[BlogPost]:
    """Parse latest posts from an RSS 2.0 or Atom XML feed."""
    parser = etree.XMLParser(recover=True, resolve_entities=False)
    root = etree.fromstring(xml_bytes, parser=parser)
    if root is None:
        return []

    posts: list[BlogPost] = []
    seen_urls: set[str] = set()

    rss_items = root.xpath("//item")
    if rss_items:
        for item in rss_items:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = normalize_date(item.findtext("pubDate"))
            if not title or not link:
                continue
            clean_url = normalize_url(link)
            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)
            posts.append(BlogPost(title=title, url=clean_url, date=pub_date))
    else:
        for entry in root.xpath("//*[local-name()='entry']"):
            titles = entry.xpath("./*[local-name()='title']/text()")
            links = entry.xpath("./*[local-name()='link']/@href") or entry.xpath(
                "./*[local-name()='link']/text()"
            )
            dates = entry.xpath("./*[local-name()='published']/text()") or entry.xpath(
                "./*[local-name()='updated']/text()"
            )
            title = titles[0].strip() if titles else ""
            link = links[0].strip() if links else ""
            pub_date = normalize_date(dates[0]) if dates else None
            if not title or not link:
                continue
            clean_url = normalize_url(link)
            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)
            posts.append(BlogPost(title=title, url=clean_url, date=pub_date))

    posts.sort(key=lambda post: post.date or "", reverse=True)
    return posts[:limit]


def parse_hexo_timeline(
    html_text: str,
    base_url: str,
    limit: int = DEFAULT_MAX_POSTS,
) -> list[BlogPost]:
    """Parse latest posts from a legacy Hexo timeline archive page."""
    tree = etree.HTML(html_text)
    if tree is None:
        return []

    articles = tree.xpath(".//div[@class='timeline']/article")
    posts: list[BlogPost] = []
    seen_urls: set[str] = set()
    for article in articles:
        if len(posts) >= limit:
            break
        anchors = article.xpath(".//p[@class='title']/a")
        if not anchors:
            continue
        anchor = anchors[0]
        title = "".join(anchor.itertext()).strip()
        href = (anchor.get("href") or "").strip()
        if not title or not href:
            continue
        full_url = normalize_url(urljoin(base_url, href))
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        time_attrs = article.xpath(".//time/@datetime")
        time_texts = article.xpath(".//time/text()")
        raw_date = time_attrs[0] if time_attrs else (time_texts[0] if time_texts else None)
        posts.append(BlogPost(title=title, url=full_url, date=normalize_date(raw_date)))

    return posts


def parse_blog_response(
    content: bytes,
    base_url: str,
    *,
    content_type: str = "",
    limit: int = DEFAULT_MAX_POSTS,
) -> list[BlogPost]:
    """Parse blog posts from NotionNext HTML, RSS/Atom XML, or Hexo HTML."""
    stripped = content.lstrip()
    is_xml = (
        "xml" in content_type.lower()
        or stripped.startswith((b"<?xml", b"<rss", b"<feed"))
    )
    if is_xml:
        rss_posts = parse_rss_feed(content, limit=limit)
        if rss_posts:
            return rss_posts

    text = content.decode("utf-8", errors="replace")
    notion_posts = parse_notionnext_archive(text, base_url=base_url, limit=limit)
    if notion_posts:
        return notion_posts

    return parse_hexo_timeline(text, base_url=base_url, limit=limit)


def fetch_blog_posts(
    session: requests.Session,
    primary_url: str,
    fallback_url: str | None = DEFAULT_BLOG_FALLBACK_URL,
    *,
    limit: int = DEFAULT_MAX_POSTS,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[BlogPost]:
    """Fetch latest blog posts, trying primary_url first and fallback_url if needed."""
    urls = [primary_url]
    if fallback_url and fallback_url != primary_url:
        urls.append(fallback_url)

    errors: list[str] = []
    for url in urls:
        try:
            resp = session.get(url, timeout=timeout)
            resp.raise_for_status()
            posts = parse_blog_response(
                resp.content,
                base_url=resp.url or url,
                content_type=resp.headers.get("content-type", ""),
                limit=limit,
            )
            if posts:
                return posts
            errors.append(f"{url}: parsed 0 posts")
        except requests.RequestException as exc:
            errors.append(f"{url}: {exc}")

    raise RuntimeError("Failed to fetch blog posts (" + "; ".join(errors) + ")")


def escape_code_cell(text: str) -> str:
    """Sanitize text rendered inside an inline code span within a Markdown table cell."""
    collapsed = " ".join(text.split())
    return collapsed.replace("`", "'").replace("|", "\\|")


def render_projects_section(
    repos: dict[str, RepoMetadata],
    username: str = DEFAULT_GITHUB_USER,
    specs: Iterable[ProjectSpec] = FEATURED_PROJECTS,
) -> str:
    """Render the Featured Projects Markdown table."""
    lines = [
        "| Project | Description | Stack | Links |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for spec in specs:
        meta = repos.get(spec.repo.lower())
        repo_url = meta.html_url if meta else f"https://github.com/{username}/{spec.repo}"
        name = spec.display_name or (meta.name if meta else spec.repo)
        label = escape_markdown(name, escape_pipe=True)
        project_cell = f"[**{label}**]({repo_url})"
        if meta and meta.stargazers_count > 0:
            project_cell += f" · ★ {meta.stargazers_count}"

        description = (meta.description if meta and meta.description else spec.fallback_description)
        desc_cell = escape_markdown(description, escape_pipe=True)

        stack = spec.stack_override or (meta.language if meta and meta.language else "—")
        stack_cell = f"`{escape_code_cell(stack)}`" if stack != "—" else "—"

        links_list = list(spec.links)
        if not links_list and meta and meta.homepage:
            links_list.append(("Website", meta.homepage))
        links_cell = (
            " · ".join(
                f"[{escape_markdown(link_label, escape_pipe=True)}]({link_url})"
                for link_label, link_url in links_list
            )
            if links_list
            else f"[Repo]({repo_url})"
        )

        lines.append(f"| {project_cell} | {desc_cell} | {stack_cell} | {links_cell} |")

    lines.append("")
    lines.append(
        f"Explore all public repositories on [GitHub →](https://github.com/{username}?tab=repositories)"
    )
    return "\n".join(lines)


def render_blog_section(
    posts: Sequence[BlogPost],
    archive_url: str = DEFAULT_BLOG_ARCHIVE_LINK,
) -> str:
    """Render the Latest from the Blog Markdown list."""
    lines: list[str] = []
    for post in posts:
        safe_title = escape_markdown(post.title)
        if post.date:
            lines.append(f"- `{post.date}` — [{safe_title}]({post.url})")
        else:
            lines.append(f"- [{safe_title}]({post.url})")
    lines.append("")
    lines.append(f"Browse all posts in the [Blog Archive →]({archive_url})")
    return "\n".join(lines)


def replace_marker_section(content: str, start_marker: str, end_marker: str, body: str) -> str:
    """Replace the text between start_marker and end_marker while preserving markers."""
    pattern = re.compile(
        rf"({re.escape(start_marker)}\r?\n)(.*?)(\r?\n{re.escape(end_marker)})",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Markers not found in README: {start_marker} ... {end_marker}")
    return pattern.sub(lambda m: f"{m.group(1)}{body.strip()}{m.group(3)}", content, count=1)


def update_readme_content(
    readme_text: str,
    *,
    projects_markdown: str | None = None,
    blog_markdown: str | None = None,
) -> str:
    """Return updated README text after applying available dynamic sections."""
    updated = readme_text
    if projects_markdown is not None:
        updated = replace_marker_section(updated, PROJECTS_START, PROJECTS_END, projects_markdown)
    if blog_markdown is not None:
        updated = replace_marker_section(updated, BLOG_START, BLOG_END, blog_markdown)
    return updated


def validate_markers(readme_text: str) -> None:
    """Ensure all required marker pairs exist in README text."""
    for start, end in ((PROJECTS_START, PROJECTS_END), (BLOG_START, BLOG_END)):
        pattern = re.compile(rf"{re.escape(start)}\r?\n.*?\r?\n{re.escape(end)}", re.DOTALL)
        if not pattern.search(readme_text):
            raise ValueError(f"Missing required marker block: {start} ... {end}")


def build_arg_parser() -> argparse.ArgumentParser:
    """Construct CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Update dynamic sections of the GreenMeeple GitHub profile README."
    )
    parser.add_argument(
        "--readme",
        type=Path,
        default=DEFAULT_README_PATH,
        help="Path to README.md (default: README.md)",
    )
    parser.add_argument(
        "--github-user",
        default=DEFAULT_GITHUB_USER,
        help=f"GitHub username to query (default: {DEFAULT_GITHUB_USER})",
    )
    parser.add_argument(
        "--blog-url",
        default=DEFAULT_BLOG_URL,
        help=f"Primary blog archive or feed URL (default: {DEFAULT_BLOG_URL})",
    )
    parser.add_argument(
        "--blog-fallback-url",
        default=DEFAULT_BLOG_FALLBACK_URL,
        help=f"Fallback blog feed URL (default: {DEFAULT_BLOG_FALLBACK_URL})",
    )
    parser.add_argument(
        "--max-posts",
        type=int,
        default=DEFAULT_MAX_POSTS,
        help=f"Maximum number of blog posts to render (default: {DEFAULT_MAX_POSTS})",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP request timeout in seconds (default: {DEFAULT_TIMEOUT})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the generated README to stdout without writing to disk.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit with code 1 if README.md would change; do not write to disk.",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip remote HTTP calls and keep existing marker sections intact.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any remote fetch fails instead of preserving the existing section.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = build_arg_parser().parse_args(argv)
    readme_path: Path = args.readme
    if not readme_path.exists():
        print(f"Error: README file not found: {readme_path}", file=sys.stderr)
        return 1

    original_text = readme_path.read_text(encoding="utf-8")
    try:
        validate_markers(original_text)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    projects_md: str | None = None
    blog_md: str | None = None
    had_error = False

    if not args.offline:
        session = build_session(github_token=os.environ.get("GITHUB_TOKEN"))
        try:
            repos = fetch_github_repos(session, args.github_user, timeout=args.timeout)
            projects_md = render_projects_section(repos, username=args.github_user)
        except Exception as exc:
            had_error = True
            print(
                f"Warning: failed to refresh GitHub projects ({exc}); preserving existing section.",
                file=sys.stderr,
            )

        try:
            posts = fetch_blog_posts(
                session,
                args.blog_url,
                fallback_url=args.blog_fallback_url,
                limit=args.max_posts,
                timeout=args.timeout,
            )
            blog_md = render_blog_section(posts)
        except Exception as exc:
            had_error = True
            print(
                f"Warning: failed to refresh blog posts ({exc}); preserving existing section.",
                file=sys.stderr,
            )

    if args.strict and had_error:
        print("Error: aborting without modifying README.md due to --strict.", file=sys.stderr)
        return 1

    updated_text = update_readme_content(
        original_text,
        projects_markdown=projects_md,
        blog_markdown=blog_md,
    )

    if args.dry_run:
        sys.stdout.write(updated_text)
        return 0

    if args.check:
        if updated_text != original_text:
            print(f"{readme_path} is out of date.", file=sys.stderr)
            return 1
        return 0

    if updated_text != original_text:
        readme_path.write_text(updated_text, encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# Maintaining the GreenMeeple Profile Repository

Because `README.md` renders directly on the [`GreenMeeple`](https://github.com/GreenMeeple) GitHub profile, repository documentation lives here.

## How Auto-Updates Work

`README.md` is edited in place using HTML comment markers so manual prose, layout, and badges outside the markers are always preserved:

- `<!-- PROJECTS:START -->` … `<!-- PROJECTS:END -->` — curated flagship projects enriched with live descriptions, primary languages, and star counts from the GitHub REST API.
- `<!-- BLOG:START -->` … `<!-- BLOG:END -->` — the 5 latest English articles from `https://greenmeeple.vercel.app/en/archive` (with automatic fallback to `https://greenmeeple.vercel.app/rss/feed.xml`).

If a remote service is temporarily unreachable, `generateReadme.py` logs a warning and keeps the existing section intact rather than overwriting or wiping `README.md`. Pass `--strict` to fail with a non-zero exit code instead.

## Running Locally

```bash
pip install -r requirements.txt

# Refresh README.md using live GitHub + blog data
python3 generateReadme.py

# Preview changes without modifying README.md
python3 generateReadme.py --dry-run

# Verify whether README.md is already up to date (exit 0 = clean, exit 1 = diff)
python3 generateReadme.py --check

# Validate markers offline without making HTTP requests
python3 generateReadme.py --offline --check
```

Set `GITHUB_TOKEN` in your environment to avoid unauthenticated GitHub API rate limits (60 req/hr vs. 5,000 req/hr).

## Customizing Featured Projects

Edit `FEATURED_PROJECTS` in [`generateReadme.py`](../generateReadme.py). Each `ProjectSpec` entry specifies:

- `repo`: exact GitHub repository name under `GreenMeeple`
- `fallback_description`: concise description used if the repository has no GitHub description or the API is unavailable
- `stack_override`: optional display stack (useful when GitHub's single-language detection reports `HTML` or `Lua` for a multi-language project)
- `links`: tuple of `(label, url)` live links (web demos, Telegram bots, npm packages)

Then run `python3 generateReadme.py` and `pytest` to verify.

## GitHub Actions Workflows

| Workflow | Schedule / Trigger | Purpose |
| --- | --- | --- |
| [`.github/workflows/build.yml`](../.github/workflows/build.yml) | Every 6 hours, push to `main` (generator/workflow changes), manual dispatch | Runs `generateReadme.py` with `GITHUB_TOKEN` and commits only when `README.md` actually changes |
| [`.github/workflows/main.yml`](../.github/workflows/main.yml) | Every 12 hours (`0 */12 * * *`), manual dispatch | Regenerates light and dark contribution snake SVGs and publishes them to the `output` branch |
| [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) | Push (`main`, `revamp`), pull requests | Runs `ruff check .`, validates workflow YAML syntax, runs `pytest`, and checks README markers offline |

## Running Tests & Linters

```bash
pip install -r requirements.txt pytest ruff pyyaml
ruff check .
pytest -v
```

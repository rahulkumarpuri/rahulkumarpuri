#!/usr/bin/env python3
"""Generate sitemap.xml by recursively scanning the repository for HTML pages."""

from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape
import os
import subprocess

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "sitemap.xml"

IGNORED_DIRS = {
    ".git", ".github", ".vscode", "node_modules", "vendor",
    "assets", "images", "img", "css", "js", "fonts",
}

IGNORED_FILES = {
    "404.html",
}


def get_base_url():
    """SITE_URL env se lo, warna GitHub Pages URL repo se banao."""
    site_url = os.environ.get("SITE_URL")
    if site_url:
        return site_url.rstrip("/") + "/"

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        if name.lower() == f"{owner.lower()}.github.io":
            return f"https://{owner}.github.io/"
        return f"https://{owner}.github.io/{name}/"

    raise SystemExit("SITE_URL set karo (e.g. https://example.com)")


def get_lastmod(file_path):
    """Last git commit ki date (YYYY-MM-DD). Na mile to None."""
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", str(file_path)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        return result.stdout.strip() or None
    except Exception:
        return None


base_url = get_base_url()
entries = []

for file_path in ROOT.rglob("*"):
    if not file_path.is_file() or file_path.suffix.lower() not in {".html", ".htm"}:
        continue

    relative = file_path.relative_to(ROOT)
    parts = relative.parts

    if any(part in IGNORED_DIRS for part in parts[:-1]):
        continue

    relative_posix = relative.as_posix()
    if relative_posix in IGNORED_FILES:
        continue

    # index.html -> uske folder ka URL
    if file_path.name.lower() == "index.html":
        url_path = relative.parent.as_posix()
        url_path = "" if url_path == "." else url_path + "/"
    else:
        url_path = relative_posix

    encoded = "/".join(quote(part) for part in url_path.split("/") if part)
    if url_path.endswith("/") and encoded:
        encoded += "/"

    entries.append((base_url + encoded, get_lastmod(relative_posix)))

entries.sort(key=lambda item: item[0].casefold())

lines = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
]
for loc, lastmod in entries:
    lines.append("  <url>")
    lines.append(f"    <loc>{escape(loc)}</loc>")
    if lastmod:
        lines.append(f"    <lastmod>{lastmod}</lastmod>")
    lines.append("  </url>")
lines.append("</urlset>")

OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"Generated {OUTPUT.name} with {len(entries)} URL(s).")

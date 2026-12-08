#!/usr/bin/env python3
"""Generate pages.json by recursively scanning the repository for HTML pages."""

from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
import json
import re

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "pages.json"

# Add folder names here if you want to exclude them from the directory.
IGNORED_DIRS = {
    ".git", ".github", ".vscode", "node_modules", "vendor",
    "assets", "images", "img", "css", "js", "fonts",
}

# Add exact relative paths here to exclude individual HTML files.
IGNORED_FILES = {
    "404.html",
}

class PageMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_title = False
        self.title_parts = []
        self.description = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "title":
            self.in_title = True
        elif tag.lower() == "meta":
            name = (attrs.get("name") or attrs.get("property") or "").lower()
            if name in {"description", "og:description"} and attrs.get("content"):
                self.description = attrs["content"].strip()

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data.strip())

def clean_text(value):
    return re.sub(r"\s+", " ", value or "").strip()

pages = []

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

    try:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        parser = PageMetadata()
        parser.feed(source)
        title = clean_text(" ".join(parser.title_parts))
        if not title:
            title = file_path.stem.replace("-", " ").replace("_", " ").title()

        # Index files resolve to their containing directory.
        if file_path.name.lower() == "index.html":
            url_path = relative.parent.as_posix()
            url_path = "" if url_path == "." else url_path + "/"
        else:
            url_path = relative_posix

        encoded_url = "/".join(quote(part) for part in url_path.split("/") if part)
        if url_path.endswith("/"):
            encoded_url += "/"
        if not encoded_url:
            encoded_url = "./"

        pages.append({
            "title": title,
            "url": encoded_url,
            "file": relative_posix,
            "description": clean_text(parser.description or ""),
        })
    except Exception as exc:
        print(f"Skipping {relative_posix}: {exc}")

pages.sort(key=lambda item: (item["title"].casefold(), item["file"].casefold()))

payload = {
    "generated": __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc
    ).isoformat(),
    "count": len(pages),
    "pages": pages,
}

OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"Generated {OUTPUT.name} with {len(pages)} HTML page(s).")
      

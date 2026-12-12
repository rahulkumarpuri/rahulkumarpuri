#!/usr/bin/env python3
"""Daily Wayback Machine archiver driven by a site's sitemap.xml.

Standard library only. Uses the official Internet Archive Save Page Now 2 API:
  POST https://web.archive.org/save            (submit, form field `url`)
  GET  https://web.archive.org/save/status/ID  (job status)
Auth header: "Authorization: LOW <access>:<secret>" (keys from
https://archive.org/account/s3.php). All settings come from environment variables.
"""
import argparse
import email.utils
import gzip
import json
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

SPN_URL = "https://web.archive.org/save"
SPN_STATUS_URL = "https://web.archive.org/save/status/"
USER_AGENT = "personal-site-wayback-archiver/1.0 (GitHub Actions)"
MAX_BODY_BYTES = 50 * 1024 * 1024
MAX_URL_LENGTH = 2000


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg):
    print(msg, flush=True)


# ----------------------------------------------------------------- config
def _int(env, name, default):
    raw = env.get(name, "").strip()
    return int(raw) if raw else default


def _float(env, name, default):
    raw = env.get(name, "").strip()
    return float(raw) if raw else default


@dataclass
class Config:
    site_url: str
    sitemap_url: str = ""
    allowed_hosts: set = field(default_factory=set)
    exclude_patterns: list = field(default_factory=list)
    request_delay: float = 45.0
    max_retries: int = 3
    batch_size: int = 100
    request_timeout: int = 30
    max_consecutive_failures: int = 5
    poll_interval: float = 15.0
    poll_max: int = 12
    backoff_base: float = 60.0
    backoff_max: float = 900.0
    retry_cooldown_hours: float = 6.0
    permanent_retry_days: int = 7
    max_runtime_minutes: float = 300.0
    max_sitemaps: int = 50
    max_sitemap_depth: int = 3
    if_not_archived_within: str = "20h"
    data_dir: str = "archive-data"
    dry_run: bool = False
    checkpoint_every: int = 10
    checkpoint_cmd: str = ""
    access_key: str = ""
    secret_key: str = ""

    def __post_init__(self):
        if not self.site_url.endswith("/"):
            self.site_url += "/"
        parts = urllib.parse.urlsplit(self.site_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("SITE_URL must look like https://example.com/")
        self.base_path = parts.path or "/"
        self.allowed_hosts = {h.lower() for h in self.allowed_hosts} | {parts.hostname.lower()}
        if not self.sitemap_url:
            self.sitemap_url = urllib.parse.urljoin(self.site_url, "sitemap.xml")
        self._compiled = []
        for pat in self.exclude_patterns:
            try:
                self._compiled.append((pat, re.compile(pat)))
            except re.error as exc:
                raise ValueError(f"Invalid EXCLUDE_PATTERNS regex {pat!r}: {exc}")

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        site = env.get("SITE_URL", "").strip()
        if not site or "YOUR-DOMAIN" in site.upper():
            raise ValueError("Set the SITE_URL repository variable (e.g. https://example.com/).")
        return cls(
            site_url=site,
            sitemap_url=env.get("SITEMAP_URL", "").strip(),
            allowed_hosts={h.strip() for h in env.get("ALLOWED_HOSTS", "").split(",") if h.strip()},
            exclude_patterns=[l.strip() for l in env.get("EXCLUDE_PATTERNS", "").splitlines() if l.strip()],
            request_delay=_float(env, "REQUEST_DELAY", 45.0),
            max_retries=max(1, _int(env, "MAX_RETRIES", 3)),
            batch_size=max(1, _int(env, "BATCH_SIZE", 100)),
            request_timeout=_int(env, "REQUEST_TIMEOUT", 30),
            max_consecutive_failures=max(1, _int(env, "MAX_CONSECUTIVE_FAILURES", 5)),
            poll_interval=_float(env, "POLL_INTERVAL", 15.0),
            poll_max=_int(env, "POLL_MAX", 12),
            max_runtime_minutes=_float(env, "MAX_RUNTIME_MINUTES", 300.0),
            if_not_archived_within=env.get("IF_NOT_ARCHIVED_WITHIN", "20h").strip(),
            data_dir=env.get("DATA_DIR", "archive-data").strip() or "archive-data",
            dry_run=env.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes"),
            checkpoint_every=_int(env, "CHECKPOINT_EVERY", 10),
            checkpoint_cmd=env.get("CHECKPOINT_CMD", "").strip(),
            access_key=env.get("IA_ACCESS_KEY", "").strip(),
            secret_key=env.get("IA_SECRET_KEY", "").strip(),
        )


# ------------------------------------------------------------------ errors
class Abort(Exception):
    """Stops the whole run (circuit breaker)."""

    def __init__(self, reason, retry_until=None, rate_limit=False):
        super().__init__(reason)
        self.reason = reason
        self.retry_until = retry_until
        self.rate_limit = rate_limit


class NetworkError(Exception):
    pass


class SitemapError(Exception):
    pass


# -------------------------------------------------------------------- http
@dataclass
class Response:
    status: int
    headers: dict
    body: bytes


class Http:
    def request(self, method, url, data=None, headers=None, timeout=30):
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(MAX_BODY_BYTES + 1)
                status, hdrs = r.status, r.headers
        except urllib.error.HTTPError as e:
            body, status, hdrs = e.read(MAX_BODY_BYTES + 1), e.code, e.headers
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise NetworkError(str(e))
        if len(body) > MAX_BODY_BYTES:
            raise NetworkError("response too large")
        return Response(status, {k.lower(): v for k, v in hdrs.items()}, body)


def parse_retry_after(value, now):
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0, int((dt - now).total_seconds()))
    except Exception:
        return None


# ----------------------------------------------------------- sitemap logic
def _local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def parse_sitemap_xml(data):
    """Return ('urlset'|'sitemapindex', [loc, ...]). Raises SitemapError."""
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.GzipFile(fileobj=__import__("io").BytesIO(data)).read(MAX_BODY_BYTES + 1)
        except Exception as exc:
            raise SitemapError(f"cannot decompress sitemap: {exc}")
    if b"<!ENTITY" in data.upper() or b"<!DOCTYPE" in data[:2048].upper():
        raise SitemapError("sitemap contains DOCTYPE/ENTITY declarations; refusing to parse")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise SitemapError(f"malformed XML: {exc}")
    kind = _local(root.tag)
    if kind not in ("urlset", "sitemapindex"):
        raise SitemapError(f"unexpected root element <{kind}>")
    child = "url" if kind == "urlset" else "sitemap"
    locs = []
    for el in root:
        if _local(el.tag) != child:
            continue
        for sub in el:
            if _local(sub.tag) == "loc" and (sub.text or "").strip():
                locs.append(sub.text.strip())
                break
    return kind, locs


def normalize_url(raw, cfg):
    """Return (clean_url, None) or (None, reason)."""
    raw = (raw or "").strip()
    if not raw:
        return None, "empty URL"
    if len(raw) > MAX_URL_LENGTH:
        return None, "URL too long"
    if re.search(r"[\s\x00-\x1f\x7f]", raw):
        return None, "malformed URL (whitespace/control characters)"
    try:
        p = urllib.parse.urlsplit(raw)
        port = p.port
    except ValueError:
        return None, "malformed URL"
    if p.scheme.lower() not in ("http", "https"):
        return None, f"unsupported scheme {p.scheme!r}"
    host = (p.hostname or "").lower()
    if not host:
        return None, "missing host"
    if p.username or p.password:
        return None, "URL contains credentials"
    if host not in cfg.allowed_hosts:
        return None, f"outside configured domain ({host})"
    if port not in (None, 80, 443):
        return None, f"non-standard port {port}"
    path = urllib.parse.quote(urllib.parse.unquote(p.path or "/"), safe="/:@!$&'()*+,;=-._~")
    if not path.startswith(cfg.base_path):
        return None, f"outside site base path {cfg.base_path}"
    url = urllib.parse.urlunsplit((p.scheme.lower(), host, path, p.query, ""))
    for pat, rx in cfg._compiled:
        if rx.search(url):
            return None, f"excluded by pattern {pat}"
    return url, None


def fetch_with_retries(cfg, http, url, sleep, report):
    last = "unknown error"
    for attempt in range(1, cfg.max_retries + 1):
        try:
            resp = http.request("GET", url, headers={"User-Agent": USER_AGENT}, timeout=cfg.request_timeout)
            if resp.status == 200:
                return resp.body
            last = f"HTTP {resp.status}"
            if resp.status not in (429, 500, 502, 503, 504):
                raise SitemapError(f"{url}: {last}")
        except NetworkError as exc:
            last = f"network error: {exc}"
        if attempt < cfg.max_retries:
            sleep(min(15 * 2 ** (attempt - 1), 120))
    raise SitemapError(f"{url}: {last} after {cfg.max_retries} attempts")


def collect_sitemap_urls(cfg, http, sleep, report):
    """Walk sitemap (and sitemap-index) files. Returns list of raw <loc> values."""
    queue = [(cfg.sitemap_url, 0)]
    seen, locs = set(), []
    complete = True
    while queue:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        if len(seen) > cfg.max_sitemaps:
            report["sitemap_errors"].append(f"sitemap limit {cfg.max_sitemaps} reached; remaining skipped")
            complete = False
            break
        try:
            kind, found = parse_sitemap_xml(fetch_with_retries(cfg, http, url, sleep, report))
        except SitemapError as exc:
            if url == cfg.sitemap_url:
                raise
            report["sitemap_errors"].append(str(exc))
            complete = False
            continue
        report["sitemaps_fetched"] += 1
        if kind == "urlset":
            locs.extend(found)
            continue
        if depth + 1 > cfg.max_sitemap_depth:
            report["sitemap_errors"].append(f"{url}: index nesting deeper than {cfg.max_sitemap_depth}")
            complete = False
            continue
        for child in found:
            clean, reason = normalize_url(child, cfg)
            if clean is None:
                report["sitemap_errors"].append(f"child sitemap rejected {child}: {reason}")
                complete = False
            else:
                queue.append((clean, depth + 1))
    return locs, complete


# ------------------------------------------------------------------- state
def new_record(now):
    return {
        "first_seen": iso(now), "in_sitemap": True, "last_attempt": None,
        "last_success": None, "last_success_date": None,
        "last_status": "never_attempted", "last_snapshot_url": None,
        "last_snapshot_timestamp": None, "last_job_id": None,
        "attempts": 0, "last_error": None, "last_http_status": None,
    }


class State:
    def __init__(self, path):
        self.path = Path(path)
        self.data = {"version": 1, "rate_limited_until": None, "last_run": None, "urls": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data.setdefault("urls", {})
            except json.JSONDecodeError as exc:
                raise Abort(f"history file {self.path} is corrupt ({exc}); refusing to overwrite it")

    @property
    def urls(self):
        return self.data["urls"]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)


def parse_iso(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- classify
PERM_HINTS = ("redirect", "invalid", "blocked", "no-access", "forbidden", "robot",
              "not-allowed", "bad-request", "http-version", "not-supported")
RATE_HINTS = ("too-many", "session-limit", "daily", "rate-limit", "quota", "429")


def classify_ext(ext, message=""):
    text = f"{ext} {message}".lower()
    if any(h in text for h in ("time-limit", "timeout", "unavailable", "bad-gateway", "gateway", "proxy", "celery", "internal")):
        return "temporary"
    if any(h in text for h in PERM_HINTS):
        return "permanent"
    if "not-found" in text or "404" in text:
        return "not_found"
    if any(h in text for h in RATE_HINTS):
        return "rate"
    return "temporary"


# ---------------------------------------------------------------- archiver
class Archiver:
    def __init__(self, cfg, http, state, sleep=time.sleep, clock=utcnow, rng=random.random):
        self.cfg, self.http, self.state = cfg, http, state
        self.sleep, self.clock, self.rng = sleep, clock, rng
        self.consecutive_problems = 0
        self.started = clock()
        self.report = {
            "started": iso(self.started), "finished": None, "dry_run": cfg.dry_run,
            "sitemap_url": cfg.sitemap_url, "sitemap_status": "not fetched",
            "sitemap_errors": [], "sitemaps_fetched": 0,
            "discovered_total": 0, "valid_total": 0, "excluded": [],
            "already_done_today": 0, "cooling_down": 0, "due_total": 0,
            "attempted": [], "submissions_sent": 0, "confirmed": [], "failed": [],
            "rejected": [], "unconfirmed": [], "rate_limit_events": 0,
            "unprocessed": [], "removed_from_sitemap": 0,
            "stopped_reason": None, "exit_code": 0,
        }

    # -- helpers
    def _headers(self, form=False):
        h = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        if self.cfg.access_key and self.cfg.secret_key:
            h["Authorization"] = f"LOW {self.cfg.access_key}:{self.cfg.secret_key}"
        if form:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        return h

    def _redact(self, text):
        for secret in (self.cfg.access_key, self.cfg.secret_key):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _backoff(self, attempt, retry_after=None):
        wait = min(self.cfg.backoff_base * 2 ** (attempt - 1), self.cfg.backoff_max)
        if retry_after is not None:
            if retry_after > self.cfg.backoff_max:
                raise Abort(f"server asked to wait {retry_after}s (> max {int(self.cfg.backoff_max)}s); stopping",
                            retry_until=iso(self.clock() + timedelta(seconds=retry_after)))
            wait = max(wait, retry_after)
        return wait * (0.9 + 0.2 * self.rng())

    def _rate_abort(self, why, resp=None):
        self.report["rate_limit_events"] += 1
        ra = parse_retry_after(resp.headers.get("retry-after"), self.clock()) if resp else None
        until = iso(self.clock() + timedelta(seconds=ra)) if ra is not None else None
        extra = f" Retry-After={ra}s." if ra is not None else ""
        raise Abort(f"rate limit / stop signal from Internet Archive: {why}.{extra}", retry_until=until, rate_limit=True)

    # -- due logic
    def is_due(self, rec):
        now = self.clock()
        today = now.strftime("%Y-%m-%d")
        status = rec.get("last_status")
        if status == "confirmed" and rec.get("last_success_date") == today:
            return False, "already_done_today"
        last = rec.get("last_attempt")
        age_h = (now - parse_iso(last)).total_seconds() / 3600 if last else None
        if status in ("rejected_permanent", "not_found") and age_h is not None \
                and age_h < self.cfg.permanent_retry_days * 24:
            return False, "cooling_down"
        if status in ("failed_temporary", "submitted_unconfirmed") and age_h is not None \
                and age_h < self.cfg.retry_cooldown_hours:
            return False, "cooling_down"
        return True, ""

    # -- IA calls
    def _check_job(self, job_id):
        try:
            resp = self.http.request("GET", SPN_STATUS_URL + urllib.parse.quote(job_id),
                                     headers=self._headers(), timeout=self.cfg.request_timeout)
        except NetworkError:
            return None
        if resp.status in (401, 403):
            raise Abort(f"authentication/permission failure (HTTP {resp.status}) on status check")
        if resp.status == 429:
            self._rate_abort("HTTP 429 on status check", resp)
        if resp.status != 200:
            return None
        try:
            j = json.loads(resp.body.decode("utf-8", "replace"))
            return j if isinstance(j, dict) else None
        except ValueError:
            return None

    def _evaluate_job(self, url, j):
        status = j.get("status")
        if status == "pending":
            return {"kind": "pending"}
        if status == "error":
            msg = f"{j.get('status_ext', '')} {j.get('message', '')}".strip()
            kind = classify_ext(j.get("status_ext", ""), j.get("message", ""))
            if kind == "rate":
                self._rate_abort(msg or "error status")
            return {"kind": kind, "message": msg or "error"}
        if status == "success":
            ts = str(j.get("timestamp", ""))
            if not re.fullmatch(r"\d{14}", ts):
                return {"kind": "unconfirmed", "message": "success reported without a valid timestamp"}
            try:
                hs = int(j.get("http_status")) if j.get("http_status") not in (None, "") else None
            except (TypeError, ValueError):
                hs = None
            if hs is not None and hs >= 400:
                kind = "not_found" if hs == 404 else ("permanent" if hs < 500 else "temporary")
                return {"kind": kind, "message": f"page returned HTTP {hs} when captured", "http_status": hs}
            orig = j.get("original_url") or url
            return {"kind": "confirmed", "timestamp": ts, "http_status": hs,
                    "snapshot_url": f"https://web.archive.org/web/{ts}/{orig}"}
        return {"kind": "unconfirmed", "message": f"unrecognised job status {status!r}"}

    def _poll(self, url, job_id):
        for _ in range(self.cfg.poll_max):
            self.sleep(self.cfg.poll_interval)
            j = self._check_job(job_id)
            if j is None:
                continue
            out = self._evaluate_job(url, j)
            if out["kind"] != "pending":
                out["job_id"] = job_id
                return out
        return {"kind": "unconfirmed", "job_id": job_id, "message": "job still pending after polling"}

    def _submit_once(self, url):
        fields = {"url": url, "capture_outlinks": "0", "capture_screenshot": "0"}
        if self.cfg.if_not_archived_within:
            fields["if_not_archived_within"] = self.cfg.if_not_archived_within
        self.report["submissions_sent"] += 1
        try:
            resp = self.http.request("POST", SPN_URL, data=urllib.parse.urlencode(fields).encode(),
                                     headers=self._headers(form=True), timeout=self.cfg.reque

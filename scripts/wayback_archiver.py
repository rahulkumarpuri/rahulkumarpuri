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
                                     headers=self._headers(form=True), timeout=self.cfg.request_timeout)
        except NetworkError as exc:
            return {"kind": "temporary", "message": self._redact(f"network error: {exc}")}
        sc = resp.status
        if sc == 200:
            try:
                j = json.loads(resp.body.decode("utf-8", "replace"))
            except ValueError:
                j = None
            if not isinstance(j, dict):
                raise Abort("unexpected non-JSON HTTP 200 from Save Page Now; stopping to be safe")
            job_id = j.get("job_id")
            if job_id:
                return self._poll(url, str(job_id))
            if j.get("status") in ("success", "error"):
                return self._evaluate_job(url, j)
            raise Abort("HTTP 200 without job_id or final status; unexpected response, stopping")
        if sc in (401, 403):
            raise Abort(f"authentication/permission failure (HTTP {sc}); check IA_ACCESS_KEY / IA_SECRET_KEY")
        if sc == 429:
            self._rate_abort("HTTP 429", resp)
        if sc == 400:
            return {"kind": "permanent", "count": True, "message": "HTTP 400 invalid request: "
                    + self._redact(resp.body[:200].decode("utf-8", "replace"))}
        if sc == 404:
            return {"kind": "not_found", "message": "HTTP 404 from Save Page Now"}
        if 500 <= sc <= 599:
            return {"kind": "temporary", "message": f"HTTP {sc}",
                    "retry_after": parse_retry_after(resp.headers.get("retry-after"), self.clock())}
        raise Abort(f"unexpected HTTP {sc} from Save Page Now; stopping")

    # -- record updates
    def _apply(self, url, out):
        rec = self.state.urls[url]
        kind = out["kind"]
        now = self.clock()
        rec["last_job_id"] = out.get("job_id", rec.get("last_job_id"))
        rec["last_http_status"] = out.get("http_status")
        if kind == "confirmed":
            rec.update(last_status="confirmed", last_success=iso(now),
                       last_success_date=now.strftime("%Y-%m-%d"),
                       last_snapshot_url=out["snapshot_url"],
                       last_snapshot_timestamp=out["timestamp"], last_error=None)
            self.report["confirmed"].append({"url": url, "snapshot": out["snapshot_url"]})
            self.consecutive_problems = 0
            return
        rec["last_error"] = self._redact(out.get("message", ""))
        entry = {"url": url, "error": rec["last_error"]}
        if kind == "unconfirmed" or kind == "pending":
            rec["last_status"] = "submitted_unconfirmed"
            self.report["unconfirmed"].append(entry)
        elif kind == "permanent":
            rec["last_status"] = "rejected_permanent"
            self.report["rejected"].append(entry)
            if out.get("count"):
                self.consecutive_problems += 1
        elif kind == "not_found":
            rec["last_status"] = "not_found"
            self.report["rejected"].append(entry)
        else:
            rec["last_status"] = "failed_temporary"
            self.report["failed"].append(entry)
            self.consecutive_problems += 1
        if self.consecutive_problems >= self.cfg.max_consecutive_failures:
            raise Abort(f"circuit breaker: {self.consecutive_problems} consecutive failures")

    def process_url(self, url):
        rec = self.state.urls[url]
        out = None
        for attempt in range(1, self.cfg.max_retries + 1):
            rec["attempts"] += 1
            rec["last_attempt"] = iso(self.clock())
            out = self._submit_once(url)
            if out["kind"] != "temporary" or attempt == self.cfg.max_retries:
                break
            self.sleep(self._backoff(attempt, out.get("retry_after")))
        self._apply(url, out)

    def recheck_unconfirmed(self):
        pending = [(u, r) for u, r in self.state.urls.items()
                   if r.get("last_status") == "submitted_unconfirmed" and r.get("last_job_id") and r.get("in_sitemap")]
        for url, rec in pending[:25]:
            j = self._check_job(rec["last_job_id"])
            self.sleep(self.cfg.poll_interval)
            if j is None:
                continue
            out = self._evaluate_job(url, j)
            if out["kind"] in ("pending", "unconfirmed"):
                continue
            out["job_id"] = rec["last_job_id"]
            self._apply(url, out)
            self.state.save()

    def checkpoint(self):
        if self.cfg.checkpoint_cmd and not self.cfg.dry_run:
            try:
                subprocess.run(self.cfg.checkpoint_cmd, shell=True, timeout=180, check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                log("::warning::checkpoint push failed (progress is still saved locally)")

    # -- main flow
    def run(self):
        r = self.report
        try:
            self._run()
        except Abort as exc:
            r["stopped_reason"] = exc.reason
            r["exit_code"] = 1
            if exc.retry_until and not self.cfg.dry_run:
                self.state.data["rate_limited_until"] = exc.retry_until
            log(f"::error::{self._redact(exc.reason)}")
        finally:
            r["finished"] = iso(self.clock())
            if not self.cfg.dry_run:
                self.state.data["last_run"] = r["finished"]
                self.state.save()
            write_reports(self.cfg, r)
        return r

    def _run(self):
        cfg, r, state = self.cfg, self.report, self.state
        if not cfg.dry_run:
            if not (cfg.access_key and cfg.secret_key):
                raise Abort("IA_ACCESS_KEY / IA_SECRET_KEY secrets are not set")
            until = state.data.get("rate_limited_until")
            if until and parse_iso(until) > self.clock():
                raise Abort(f"still within server-requested cool-down until {until}")
            state.data["rate_limited_until"] = None
        # 1. sitemap
        try:
            raw_locs, complete = collect_sitemap_urls(cfg, self.http, self.sleep, r)
        except SitemapError as exc:
            r["sitemap_status"] = f"FAILED: {exc}"
            raise Abort(f"could not retrieve sitemap: {exc}")
        r["sitemap_status"] = "OK" if complete else "PARTIAL (see sitemap errors)"
        r["discovered_total"] = len(raw_locs)
        # 2. validate
        valid, seen = [], set()
        for raw in raw_locs:
            url, reason = normalize_url(raw, cfg)
            if url is None:
                r["excluded"].append({"url": raw, "reason": reason})
            elif url in seen:
                r["excluded"].append({"url": url, "reason": "duplicate"})
            else:
                seen.add(url)
                valid.append(url)
        r["valid_total"] = len(valid)
        if not valid:
            raise Abort("sitemap contained no valid URLs; refusing to continue")
        now = self.clock()
        for url in valid:
            rec = state.urls.setdefault(url, new_record(now))
            rec["in_sitemap"] = True
        if complete:
            for url, rec in state.urls.items():
                if url not in seen and rec.get("in_sitemap", True):
                    rec["in_sitemap"] = False
                    r["removed_from_sitemap"] += 1
        if not cfg.dry_run:
            state.save()
            self.recheck_unconfirmed()
        # 3. select
        due = []
        for url in valid:
            ok, why = self.is_due(state.urls[url])
            if ok:
                due.append(url)
            elif why == "already_done_today":
                r["already_done_today"] += 1
            else:
                r["cooling_down"] += 1
        due.sort(key=lambda u: (state.urls[u]["last_attempt"] is not None, state.urls[u]["last_attempt"] or "", u))
        r["due_total"] = len(due)
        batch, rest = due[:cfg.batch_size], due[cfg.batch_size:]
        r["unprocessed"] = list(due)
        if cfg.dry_run:
            r["stopped_reason"] = "dry run: no archive requests were sent"
            r["would_submit"] = batch
            return
        # 4. submit
        deadline = self.started + timedelta(minutes=cfg.max_runtime_minutes)
        for i, url in enumerate(batch):
            if self.clock() >= deadline:
                r["stopped_reason"] = "time budget reached; remaining URLs continue on the next run"
                break
            r["attempted"].append(url)
            self.process_url(url)
            r["unprocessed"].remove(url)
            state.save()
            if cfg.checkpoint_every and (i + 1) % cfg.checkpoint_every == 0:
                self.checkpoint()
            if i < len(batch) - 1:
                self.sleep(cfg.request_delay * (0.9 + 0.2 * self.rng()))
        if rest and not r["stopped_reason"]:
            r["stopped_reason"] = f"batch size reached; {len(rest)} URL(s) deferred to the next run"


# ----------------------------------------------------------------- reports
def render_markdown(r, limit=None):
    def lst(items, fmt):
        items = list(items)
        shown = items if limit is None else items[:limit]
        out = [fmt(i) for i in shown]
        if len(shown) < len(items):
            out.append(f"- … and {len(items) - len(shown)} more (see report.json)")
        return out or ["- none"]
    L = [f"# Wayback archive report ({'DRY RUN' if r['dry_run'] else 'live'})", "",
         f"- Started: {r['started']}   Finished: {r['finished']}",
         f"- Sitemap: {r['sitemap_url']} → {r['sitemap_status']} ({r['sitemaps_fetched']} file(s))",
         f"- URLs discovered: {r['discovered_total']}   valid: {r['valid_total']}   excluded: {len(r['excluded'])}",
         f"- Already confirmed today: {r['already_done_today']}   cooling down: {r['cooling_down']}   due: {r['due_total']}",
         f"- New submissions attempted: {len(r['attempted'])} ({r['submissions_sent']} request(s) sent)",
         f"- Confirmed captures: {len(r['confirmed'])}   unconfirmed: {len(r['unconfirmed'])}   "
         f"failed (temporary): {len(r['failed'])}   rejected: {len(r['rejected'])}",
         f"- Rate-limit events: {r['rate_limit_events']}   unprocessed URLs: {len(r['unprocessed'])}",
         f"- Stopped reason: {r['stopped_reason'] or 'completed normally'}", ""]
    for title, key, fmt in (
        ("Excluded URLs", "excluded", lambda i: f"- {i['url']} — {i['reason']}"),
        ("Confirmed", "confirmed", lambda i: f"- {i['url']} → {i['snapshot']}"),
        ("Unconfirmed (job accepted, not verified)", "unconfirmed", lambda i: f"- {i['url']} — {i['error']}"),
        ("Failed (temporary)", "failed", lambda i: f"- {i['url']} — {i['error']}"),
        ("Rejected / unavailable", "rejected", lambda i: f"- {i['url']} — {i['error']}"),
    ):
        L += [f"## {title}"] + lst(r[key], fmt) + [""]
    L += ["## Unprocessed"] + lst(r["unprocessed"], lambda u: f"- {u}") + [""]
    return "\n".join(L)


def write_reports(cfg, r):
    d = Path(cfg.data_dir)
    d.mkdir(parents=True, exist_ok=True)
    prefix = "latest-dry-run" if cfg.dry_run else "latest"
    (d / f"{prefix}-report.json").write_text(json.dumps(r, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (d / f"{prefix}-report.md").write_text(render_markdown(r), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(render_markdown(r, limit=100) + "\n")
    log(render_markdown(r, limit=25))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="parse sitemap and report; send nothing")
    args = ap.parse_args(argv)
    try:
        cfg = Config.from_env()
    except ValueError as exc:
        log(f"::error::{exc}")
        return 1
    if args.dry_run:
        cfg.dry_run = True

    def on_term(signum, frame):
        raise Abort("interrupted by signal (cancelled or timed out); progress saved")
    signal.signal(signal.SIGTERM, on_term)
    try:
        state = State(Path(cfg.data_dir) / "archive-history.json")
    except Abort as exc:
        log(f"::error::{exc.reason}")
        return 1
    report = Archiver(cfg, Http(), state).run()
    if report["unprocessed"] and not report["exit_code"]:
        log(f"::warning::{len(report['unprocessed'])} URL(s) not processed this run: {report['stopped_reason']}")
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())

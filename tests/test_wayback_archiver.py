import gzip, json, sys, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import wayback_archiver as w

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'
def urlset(*locs):
    return ("<?xml version='1.0'?><urlset %s>" % NS + "".join(f"<url><loc>{l}</loc></url>" for l in locs) + "</urlset>").encode()
def index(*locs):
    return ("<sitemapindex %s>" % NS + "".join(f"<sitemap><loc>{l}</loc></sitemap>" for l in locs) + "</sitemapindex>").encode()
def R(status=200, body=b"", **h):
    if isinstance(body, (dict, list)): body = json.dumps(body).encode()
    return w.Response(status, {k.lower().replace("_", "-"): v for k, v in h.items()}, body)

class Fake:
    def __init__(self, routes): self.routes, self.calls = routes, []
    def request(self, method, url, data=None, headers=None, timeout=30):
        self.calls.append((method, url, data, headers))
        r = self.routes(method, url, data, len(self.calls))
        if isinstance(r, Exception): raise r
        return r
    def posts(self): return [c for c in self.calls if c[0] == "POST"]

SITE = "https://example.com/"
PAGES = ["https://example.com/", "https://example.com/a.html", "https://example.com/b/c.html"]

def ok_routes(sitemap=None, fail_on=None):
    sitemap = sitemap or urlset(*PAGES)
    def routes(method, url, data, n):
        if url.endswith("sitemap.xml"): return R(200, sitemap)
        if method == "POST":
            res = fail_on(data, n) if fail_on else None
            if res: return res
            return R(200, {"url": "x", "job_id": "spn2-%d" % n})
        return R(200, {"status": "success", "timestamp": "20260101000000", "original_url": "https://example.com/a.html", "http_status": 200})
    return routes

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.sleeps = []
    def cfg(self, **kw):
        base = dict(site_url=SITE, data_dir=self.tmp.name, access_key="AKEY123", secret_key="SKEY456",
                    request_delay=1, poll_interval=1, poll_max=2, backoff_base=1, max_retries=2)
        base.update(kw); return w.Config(**base)
    def run_arch(self, http, **kw):
        cfg = self.cfg(**kw)
        st = w.State(Path(self.tmp.name) / "archive-history.json")
        a = w.Archiver(cfg, http, st, sleep=self.sleeps.append)
        return a.run(), st

class ParsingTests(Base):
    def test_urlset_and_index(self):
        self.assertEqual(w.parse_sitemap_xml(urlset("https://example.com/x")), ("urlset", ["https://example.com/x"]))
        self.assertEqual(w.parse_sitemap_xml(index("https://example.com/s.xml"))[0], "sitemapindex")
    def test_gzip(self):
        self.assertEqual(w.parse_sitemap_xml(gzip.compress(urlset("https://example.com/x")))[1], ["https://example.com/x"])
    def test_malformed_and_entity(self):
        with self.assertRaises(w.SitemapError): w.parse_sitemap_xml(b"<urlset><url>")
        with self.assertRaises(w.SitemapError): w.parse_sitemap_xml(b'<!DOCTYPE x [<!ENTITY a "b">]><urlset/>')
        with self.assertRaises(w.SitemapError): w.parse_sitemap_xml(b"<html/>")
    def test_domain_and_exclusions(self):
        c = self.cfg(exclude_patterns=[r"/private/"])
        self.assertEqual(w.normalize_url("https://EXAMPLE.com/a b", c)[0], None)
        self.assertIn("outside", w.normalize_url("https://evil.com/x", c)[1])
        self.assertIn("scheme", w.normalize_url("ftp://example.com/x", c)[1])
        self.assertIn("excluded", w.normalize_url("https://example.com/private/x", c)[1])
        self.assertEqual(w.normalize_url("https://Example.com/caf%C3%A9#frag", c)[0], "https://example.com/caf%C3%A9")
        self.assertEqual(w.normalize_url("https://example.com/p?x=1", c)[0], "https://example.com/p?x=1")
    def test_base_path(self):
        c = w.Config(site_url="https://u.github.io/repo/", data_dir=self.tmp.name)
        self.assertIsNone(w.normalize_url("https://u.github.io/other/x", c)[0])
        self.assertTrue(w.normalize_url("https://u.github.io/repo/x.html", c)[0])

class FlowTests(Base):
    def test_sitemap_index_dedupe_exclusion_report(self):
        def routes(m, url, d, n):
            if url == "https://example.com/sitemap.xml": return R(200, index("https://example.com/s1.xml", "https://other.com/s2.xml"))
            if url.endswith("s1.xml"): return R(200, urlset(*PAGES, PAGES[1], "https://evil.com/z", "nonsense"))
            return ok_routes()(m, url, d, n)
        http = Fake(routes)
        r, st = self.run_arch(http, dry_run=True)
        self.assertEqual(r["discovered_total"], 6); self.assertEqual(r["valid_total"], 3)
        reasons = {e["reason"] for e in r["excluded"]}
        self.assertIn("duplicate", reasons)
        self.assertEqual(len(http.posts()), 0)
        self.assertTrue((Path(self.tmp.name) / "latest-dry-run-report.md").exists())
        self.assertFalse((Path(self.tmp.name) / "archive-history.json").exists())
        self.assertIn("PARTIAL", r["sitemap_status"])
        self.assertIn("evil.com", (Path(self.tmp.name) / "latest-dry-run-report.md").read_text())
    def test_success_and_tracking(self):
        r, st = self.run_arch(Fake(ok_routes()))
        self.assertEqual(len(r["confirmed"]), 3); self.assertEqual(r["exit_code"], 0)
        rec = st.urls[PAGES[1]]
        self.assertEqual(rec["last_status"], "confirmed")
        self.assertTrue(rec["last_snapshot_url"].startswith("https://web.archive.org/web/20260101000000/"))
        r2, _ = self.run_arch(Fake(ok_routes()))
        self.assertEqual(r2["already_done_today"], 3); self.assertEqual(len(r2["attempted"]), 0)
    def test_429_stops_immediately_and_records_retry_after(self):
        http = Fake(ok_routes(fail_on=lambda d, n: R(429, b"", Retry_After="120") if n >= 3 else None))
        r, st = self.run_arch(http)
        self.assertEqual(r["exit_code"], 1); self.assertEqual(r["rate_limit_events"], 1)
        self.assertEqual(http.calls[-1][0], 'POST')  # last request was the 429; nothing after it
        self.assertTrue(st.data["rate_limited_until"])
        before = len(http.calls)
        r3, _ = self.run_arch(Fake(ok_routes()))
        self.assertEqual(r3["exit_code"], 1); self.assertIn("cool-down", r3["stopped_reason"])
    def test_interrupted_run_resumes_without_resubmitting(self):
        n_post = {"n": 0}
        def f(d, n):
            n_post["n"] += 1
            return R(429, b"") if n_post["n"] == 2 else None
        http1 = Fake(ok_routes(fail_on=f))
        r1, st1 = self.run_arch(http1)
        self.assertEqual(len(r1["confirmed"]), 1)
        first = r1["confirmed"][0]["url"]
        http2 = Fake(ok_routes())
        st_path = Path(self.tmp.name) / "archive-history.json"
        st = w.State(st_path); st.data["rate_limited_until"] = None; st.save()
        r2, _ = self.run_arch(http2)
        import urllib.parse as up
        sent = [up.parse_qs(c[2].decode())["url"][0] for c in http2.posts()]
        self.assertNotIn(first, sent)
        self.assertEqual(len(r2["confirmed"]), 2)
    def test_auth_failure_aborts(self):
        http = Fake(ok_routes(fail_on=lambda d, n: R(401)))
        r, _ = self.run_arch(http)
        self.assertEqual(r["exit_code"], 1); self.assertEqual(len(http.posts()), 1)
        self.assertIn("authentication", r["stopped_reason"])
    def test_server_errors_retry_then_breaker(self):
        http = Fake(ok_routes(fail_on=lambda d, n: R(503)))
        r, st = self.run_arch(http, max_consecutive_failures=2, max_retries=2)
        self.assertEqual(r["exit_code"], 1); self.assertIn("circuit breaker", r["stopped_reason"])
        self.assertEqual(len(http.posts()), 4)  # 2 URLs x 2 attempts
        self.assertEqual(st.urls[PAGES[0]]["last_status"], "failed_temporary")
    def test_unconfirmed_when_poll_pending(self):
        def routes(m, url, d, n):
            if url.endswith("sitemap.xml"): return R(200, urlset(PAGES[0]))
            if m == "POST": return R(200, {"job_id": "j1"})
            return R(200, {"status": "pending"})
        r, st = self.run_arch(Fake(routes))
        self.assertEqual(len(r["confirmed"]), 0); self.assertEqual(len(r["unconfirmed"]), 1)
        self.assertEqual(st.urls[PAGES[0]]["last_status"], "submitted_unconfirmed")
    def test_captured_404_not_confirmed(self):
        def routes(m, url, d, n):
            if url.endswith("sitemap.xml"): return R(200, urlset(PAGES[0]))
            if m == "POST": return R(200, {"job_id": "j1"})
            return R(200, {"status": "success", "timestamp": "20260101000000", "http_status": 404})
        r, st = self.run_arch(Fake(routes))
        self.assertEqual(len(r["confirmed"]), 0); self.assertEqual(st.urls[PAGES[0]]["last_status"], "not_found")
    def test_200_without_job_id_aborts(self):
        def routes(m, url, d, n):
            if url.endswith("sitemap.xml"): return R(200, urlset(PAGES[0]))
            return R(200, {"foo": "bar"})
        r, _ = self.run_arch(Fake(routes)); self.assertEqual(r["exit_code"], 1)
    def test_ext_rate_error_aborts(self):
        def routes(m, url, d, n):
            if url.endswith("sitemap.xml"): return R(200, urlset(*PAGES))
            if m == "POST": return R(200, {"job_id": "j"})
            return R(200, {"status": "error", "status_ext": "error:user-session-limit", "message": "x"})
        r, _ = self.run_arch(Fake(routes)); self.assertEqual(r["exit_code"], 1); self.assertEqual(r["rate_limit_events"], 1)
    def test_batch_size_defers_and_reports_unprocessed(self):
        r, _ = self.run_arch(Fake(ok_routes()), batch_size=1)
        self.assertEqual(len(r["attempted"]), 1); self.assertEqual(len(r["unprocessed"]), 2)
        self.assertIn("deferred", r["stopped_reason"])
    def test_sitemap_failure_aborts(self):
        r, _ = self.run_arch(Fake(lambda m, u, d, n: R(404)))
        self.assertEqual(r["exit_code"], 1); self.assertIn("FAILED", r["sitemap_status"])
    def test_secrets_never_in_reports(self):
        r, _ = self.run_arch(Fake(ok_routes(fail_on=lambda d, n: R(400, b"bad AKEY123 SKEY456"))), max_consecutive_failures=99)
        text = "".join(p.read_text() for p in Path(self.tmp.name).iterdir())
        self.assertNotIn("AKEY123", text); self.assertNotIn("SKEY456", text)
    def test_auth_header_sent(self):
        http = Fake(ok_routes()); self.run_arch(http, batch_size=1)
        self.assertEqual(http.posts()[0][3]["Authorization"], "LOW AKEY123:SKEY456")
    def test_missing_credentials(self):
        r, _ = self.run_arch(Fake(ok_routes()), access_key="", secret_key="")
        self.assertEqual(r["exit_code"], 1)

if __name__ == "__main__":
    unittest.main()

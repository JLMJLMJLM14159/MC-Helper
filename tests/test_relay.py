import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from helpers import FakeWorker, relay

import portablemc.http as pmc_http
from portablemc.download import DownloadEntry, DownloadList, DownloadResultError, DownloadResultProgress


class SubmitTests(unittest.TestCase):

    def test_submit_roundtrip(self):
        with FakeWorker({"https://x.test/a": (200, b"hello")}) as w:
            status, headers, body = relay.RELAY.submit("POST", "https://x.test/a", {"A": "1"}, b"payload", timeout=5)
        self.assertEqual((status, body), (200, b"hello"))
        job = w.seen[0]
        self.assertEqual(job["method"], "POST")
        self.assertEqual(job["headers"], {"A": "1"})
        self.assertEqual(base64.b64decode(job["body_b64"]), b"payload")

    def test_submit_times_out_without_worker(self):
        with self.assertRaises(relay.RelayError) as cm:
            relay.Relay().submit("GET", "https://x.test/none", {}, None, timeout=0.5)
        self.assertIn("extension", str(cm.exception).lower())

    def test_worker_failure_raises(self):
        with FakeWorker({"https://x.test/f": "host not allowed: x.test"}):
            with self.assertRaises(relay.RelayError) as cm:
                relay.RELAY.submit("GET", "https://x.test/f", {}, None, timeout=5)
        self.assertIn("host not allowed", str(cm.exception))

    def test_connected_after_poll(self):
        r = relay.Relay()
        self.assertFalse(r.connected())
        r.next_job(0)
        self.assertTrue(r.connected())


class PatchedHttpRequestTests(unittest.TestCase):

    def test_version_list_reused_for_a_few_minutes(self):
        url = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
        relay._SHORT_CACHE.clear()
        with FakeWorker({url: (200, b'{"versions": []}')}) as w:
            pmc_http.http_request("GET", url)
            pmc_http.http_request("GET", url)
        self.assertEqual(len(w.seen), 1, "second Play reuses the list")
        relay._SHORT_CACHE[url] = (0, relay._SHORT_CACHE[url][1])  # pretend it's old
        with FakeWorker({url: (200, b'{"versions": []}')}) as w:
            pmc_http.http_request("GET", url)
        self.assertEqual(len(w.seen), 1)
        relay._SHORT_CACHE.clear()

    def test_json_response(self):
        with FakeWorker({"https://x.test/j": (200, b'{"a": 1}')}):
            res = pmc_http.http_request("GET", "https://x.test/j", accept="application/json")
        self.assertEqual(res.status, 200)
        self.assertEqual(res.json(), {"a": 1})

    def test_non_2xx_raises_http_error(self):
        with FakeWorker({"https://x.test/401": (401, b'{"e": 1}')}):
            with self.assertRaises(pmc_http.HttpError) as cm:
                pmc_http.http_request("GET", "https://x.test/401")
        self.assertEqual(cm.exception.res.status, 401)
        self.assertEqual(cm.exception.res.json(), {"e": 1})

    def test_content_type_and_accept_become_headers(self):
        with FakeWorker({"https://x.test/p": (200, b"{}")}) as w:
            pmc_http.http_request("POST", "https://x.test/p", data=b"{}", content_type="application/json", accept="application/json")
        self.assertEqual(w.seen[0]["headers"]["Content-Type"], "application/json")
        self.assertEqual(w.seen[0]["headers"]["Accept"], "application/json")

    def test_relay_error_becomes_status_0(self):
        with FakeWorker({"https://x.test/f": "boom"}):
            with self.assertRaises(pmc_http.HttpError) as cm:
                pmc_http.http_request("GET", "https://x.test/f")
        self.assertEqual(cm.exception.res.status, 0)


class PatchedDownloadTests(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def run_dl(self, entries, routes):
        dl = DownloadList()
        for e in entries:
            dl.add(e)
        with FakeWorker(routes):
            return list(dl.download(4))

    def test_download_writes_and_verifies(self):
        data = b"jar bytes"
        dst = self.tmp / "sub" / "a.jar"
        results = self.run_dl(
            [DownloadEntry("https://x.test/a.jar", dst, size=len(data), sha1=hashlib.sha1(data).hexdigest())],
            {"https://x.test/a.jar": (200, data)})
        self.assertEqual(dst.read_bytes(), data)
        self.assertIsInstance(results[-1][1], DownloadResultProgress)
        self.assertTrue(results[-1][1].done)
        self.assertEqual(results[-1][0], 1)

    def test_sha1_mismatch_leaves_no_file(self):
        dst = self.tmp / "b.jar"
        results = self.run_dl(
            [DownloadEntry("https://x.test/b.jar", dst, sha1="0" * 40)],
            {"https://x.test/b.jar": (200, b"other")})
        err = results[-1][1]
        self.assertIsInstance(err, DownloadResultError)
        self.assertEqual(err.code, DownloadResultError.INVALID_SHA1)
        self.assertFalse(dst.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_size_mismatch(self):
        dst = self.tmp / "c.jar"
        results = self.run_dl([DownloadEntry("https://x.test/c.jar", dst, size=99)],
                              {"https://x.test/c.jar": (200, b"short")})
        self.assertEqual(results[-1][1].code, DownloadResultError.INVALID_SIZE)

    def test_404_is_not_found(self):
        dst = self.tmp / "d.jar"
        results = self.run_dl([DownloadEntry("https://x.test/missing", dst)], {})
        self.assertEqual(results[-1][1].code, DownloadResultError.NOT_FOUND)

    def test_relay_failure_is_connection(self):
        dst = self.tmp / "e.jar"
        results = self.run_dl([DownloadEntry("https://x.test/e", dst)], {"https://x.test/e": "net down"})
        self.assertEqual(results[-1][1].code, DownloadResultError.CONNECTION)

    def test_many_files_all_counted(self):
        routes, entries = {}, []
        for i in range(20):
            url = f"https://x.test/f{i}"
            routes[url] = (200, str(i).encode())
            entries.append(DownloadEntry(url, self.tmp / f"f{i}"))
        results = self.run_dl(entries, routes)
        self.assertEqual(results[-1][0], 20)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), sorted(f"f{i}" for i in range(20)))


if __name__ == "__main__":
    unittest.main()


class FinalReviewRelayTests(unittest.TestCase):

    def test_submit_fails_fast_when_never_connected(self):
        import time
        t = time.time()
        with self.assertRaises(relay.RelayError) as cm:
            relay.Relay().submit("GET", "https://x.test/a", {}, None, timeout=60)
        self.assertLess(time.time() - t, 1.0)
        self.assertIn("extension not connected", str(cm.exception))

    def test_submit_aborts_when_extension_goes_silent(self):
        import time
        r = relay.Relay(connected_window=0.5)
        r.heartbeat()
        t = time.time()
        with self.assertRaises(relay.RelayError):
            r.submit("GET", "https://x.test/a", {}, None, timeout=60)
        self.assertLess(time.time() - t, 3.0)

    def test_heartbeat_keeps_connected(self):
        r = relay.Relay(connected_window=0.5)
        r.heartbeat()
        self.assertTrue(r.connected())

    def test_timeout_counts_from_pickup_not_queue(self):
        import threading, time
        r = relay.Relay()
        r.heartbeat()
        out = {}

        def late_worker():
            time.sleep(1.0)          # job sits in the queue longer than its timeout
            job = r.next_job(1)
            r.complete(job["id"], 200, {}, b"ok")

        threading.Thread(target=late_worker).start()
        out["r"] = r.submit("GET", "https://x.test/a", {}, None, timeout=0.5)
        self.assertEqual(out["r"][2], b"ok")

    def test_timeout_after_pickup_raises(self):
        r = relay.Relay()
        import threading
        threading.Thread(target=lambda: r.next_job(1)).start()  # picks up, never answers
        with self.assertRaises(relay.RelayError):
            r.submit("GET", "https://x.test/a", {}, None, timeout=0.5)

    def test_download_timeout_scales_with_size(self):
        self.assertEqual(relay.download_timeout(None), relay.DOWNLOAD_TIMEOUT)
        self.assertGreater(relay.download_timeout(200 * 1024 * 1024), relay.DOWNLOAD_TIMEOUT)


class MeterTests(unittest.TestCase):

    def test_meter_counts_finished_and_inflight_bytes(self):
        m = relay.Meter()
        m.begin(100)
        m.update("j1", 30)
        s = m.snapshot()
        self.assertEqual((s["done"], s["total"]), (30, 100))
        m.finish("j1", 50)
        m.expect(20)
        s = m.snapshot()
        self.assertEqual((s["done"], s["total"]), (50, 120))
        self.assertGreaterEqual(s["speed"], 0)
        m.begin(0)
        self.assertEqual(m.snapshot()["done"], 0)

    def test_submit_with_meter_gets_progress_and_completion(self):
        r = relay.Relay()
        r.heartbeat()
        m = relay.Meter()
        m.begin(10)
        import threading
        out = {}

        def worker():
            job = r.next_job(2)
            r.progress(job["id"], 4)
            out["mid"] = m.snapshot()["done"]
            r.complete(job["id"], 200, {}, b"0123456789")

        threading.Thread(target=worker).start()
        r.submit("GET", "https://x.test/f", {}, None, timeout=5, meter=m)
        self.assertEqual(out["mid"], 4)
        self.assertEqual(m.snapshot()["done"], 10)
        r.progress("unknown-job", 5)  # ignored

    def test_download_uses_game_meter(self):
        relay.GAME_METER.begin(9)
        tmp = Path(tempfile.mkdtemp())
        dl = DownloadList()
        dl.add(DownloadEntry("https://x.test/m.jar", tmp / "m.jar", size=9))
        with FakeWorker({"https://x.test/m.jar": (200, b"123456789")}):
            list(dl.download(2))
        self.assertEqual(relay.GAME_METER.snapshot()["done"], 9)


class BatchTests(unittest.TestCase):
    def test_next_jobs_returns_up_to_max(self):
        import threading
        r = relay.Relay()
        r.heartbeat()
        for i in range(5):
            threading.Thread(target=lambda i=i: r.submit("GET", f"https://x.test/{i}", {}, None, timeout=5), daemon=True).start()
        import time
        time.sleep(0.3)
        jobs = r.next_jobs(1, 3)
        self.assertEqual(len(jobs), 3)
        jobs += r.next_jobs(1, 10)
        self.assertEqual(sorted(j["url"] for j in jobs), [f"https://x.test/{i}" for i in range(5)])
        for j in jobs:
            r.complete(j["id"], 200, {}, b"")
        self.assertEqual(r.next_jobs(0.2, 4), [])

    def test_parallel_setting_drives_download_threads(self):
        import config
        self.assertEqual(relay.parallel(), relay.DEFAULT_PARALLEL)
        self.assertEqual(relay.DEFAULT_PARALLEL, 16)
        relay.set_parallel(20)
        self.assertEqual(relay.parallel(), 20)
        for bad in (0, 33, "x"):
            with self.assertRaises(ValueError):
                relay.set_parallel(bad)
        relay.set_parallel(relay.DEFAULT_PARALLEL)


class CancelTests(unittest.TestCase):
    def test_cancel_fails_waiting_jobs_and_new_ones_until_reset(self):
        import threading, time
        r = relay.Relay()
        r.heartbeat()
        out = {}

        def run(name, url):
            with relay.lane(name):
                out[name] = self._try(r, url)
        game = threading.Thread(target=run, args=("game", "https://x.test/game"))
        content = threading.Thread(target=run, args=("content", "https://x.test/mod"))
        game.start(); content.start()
        time.sleep(0.3)
        t0 = time.time()
        r.cancel("game")  # Play's Stop: only the game's downloads
        game.join(3)
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(str(out["game"]), "Stopped")
        self.assertTrue(content.is_alive(), "the download queue carries on")
        self.assertTrue(r.cancelled("game"))
        self.assertFalse(r.cancelled("content"))
        with relay.lane("game"), self.assertRaises(relay.RelayError):
            r.submit("GET", "https://x.test/b", {}, None, timeout=5)
        job = r.next_job(0)
        self.assertEqual(job["url"], "https://x.test/mod", "the cancelled job is skipped")
        r.complete(job["id"], 200, {}, b"ok")
        content.join(3)
        self.assertEqual(out["content"][0], 200)
        r.reset_cancel("game")
        self.assertFalse(r.cancelled("game"))
        r.cancel_all()
        self.assertTrue(r.cancelled("content") and r.cancelled("game"))
        self.assertFalse(r.cancelled(), "the page's own requests (searching…) are never stopped")
        r.reset_cancel()

    def _try(self, r, url="https://x.test/a"):
        try:
            return r.submit("GET", url, {}, None, timeout=30)
        except relay.RelayError as e:
            return e

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import FakeWorker, relay  # noqa: F401
import config
import github_update

SHA = "abc1234def5678abc1234def5678abc1234def56"
API = f"https://api.github.com/repos/{github_update.REPO}"


def repo_zip():
    buf = io.BytesIO()
    top = f"JLMJLMJLM14159-Minecraft-launcher-with-firefox-extension-{SHA[:7]}/"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(top + "app/server.py", "NEW")
        z.writestr(top + "start.bat", "BAT")
        z.writestr(top + "tests/test_x.py", "not copied")
        z.writestr(top + "build_zip.sh", "not copied")
    return buf.getvalue()


class GithubUpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "app").mkdir()
        (self.root / "app" / "server.py").write_text("OLD")
        (self.root / "app" / "owner.pub").write_text("LOCK")
        self.cfg = self.root / "config.json"
        self.p = [mock.patch.object(config, "CONFIG_FILE", self.cfg),
                  mock.patch.object(github_update, "VERSION_FILE", self.root / "app" / "VERSION")]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in self.p:
            p.stop()

    def commit(self):
        return json.dumps({"sha": SHA, "commit": {"message": "feat: something new\n\nmore", "committer": {"date": "2026-12-02T10:00:00Z"}}}).encode()

    def test_private_repo_needs_a_token(self):
        with FakeWorker({f"{API}/commits/main": (404, b'{"message": "Not Found"}')}) as w:
            r = github_update.check()
        self.assertTrue(r["private"])
        self.assertIn("private", r["error"])
        self.assertNotIn("Authorization", w.seen[0]["headers"])
        config.save_config({"github_token": "github_pat_TEST"}, self.cfg)
        with FakeWorker({f"{API}/commits/main": (200, self.commit())}) as w:
            r = github_update.check()
        self.assertEqual(w.seen[0]["headers"]["Authorization"], "Bearer github_pat_TEST")
        self.assertEqual((r["latest"]["short"], r["latest"]["message"], r["up_to_date"]), (SHA[:7], "feat: something new", False))

    def test_update_copies_helper_files_and_remembers_the_version(self):
        routes = {f"{API}/commits/main": (200, self.commit()), f"{API}/zipball/{SHA}": (200, repo_zip())}
        with FakeWorker(routes):
            with mock.patch("updater.is_owners_pc", lambda: True):
                r = github_update.download_and_apply(self.root)
        self.assertEqual((r["version"], r["updated"]), (SHA[:7], 2))
        self.assertEqual((self.root / "app" / "server.py").read_text(), "NEW")
        self.assertEqual((self.root / "app" / "owner.pub").read_text(), "LOCK", "your lock stays")
        self.assertFalse((self.root / "tests").exists(), "only MC Helper's own files")
        self.assertEqual((self.root / "app" / "VERSION").read_text().strip(), SHA)
        with FakeWorker({f"{API}/commits/main": (200, self.commit())}):
            self.assertTrue(github_update.check()["up_to_date"])

    def test_bad_token_says_so(self):
        config.save_config({"github_token": "nope"}, self.cfg)
        with FakeWorker({f"{API}/commits/main": (401, b"{}")}):
            self.assertIn("didn't accept the token", github_update.check()["error"])


if __name__ == "__main__":
    unittest.main()

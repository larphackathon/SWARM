"""Starts SWARM the way an owner does: from a fresh, downloaded copy, with a double-click."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "starts Windows programs")
class StartTests(unittest.TestCase):
    def copy(self, name):
        base = Path(tempfile.mkdtemp(prefix="swarmstart"))
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        home = base / name
        for part in ("scripts", "config", "profiles"):
            shutil.copytree(ROOT / part, home / part, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "Start SWARM.cmd", home)
        for file in [f for f in home.rglob("*") if f.is_file()]:
            Path(f"{file}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")  # as Windows marks a download
        return home

    def start(self, home):
        run = subprocess.Popen(["cmd", "/d", "/c", str(home / "Start SWARM.cmd"), "-NoBrowser"], cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        self.addCleanup(run.stdout.close)
        self.addCleanup(run.wait, 30)
        self.addCleanup(subprocess.run, ["taskkill", "/PID", str(run.pid), "/T", "/F"], capture_output=True)
        timer = threading.Timer(90, run.kill)
        timer.start()
        self.addCleanup(timer.cancel)
        said = ""
        for line in run.stdout:
            said += line
            at = re.search(r"running at (http://127\.0\.0\.1:\d+/)", line)
            if at:
                return at[1], said
        return None, said

    def test_a_downloaded_copy_starts_beside_another_one(self):
        first, said = self.start(self.copy("My SWARM (1)"))
        self.assertTrue(first, said)
        with urllib.request.urlopen(first, timeout=20) as page:
            self.assertIn(b"SWARM", page.read())
        second, said = self.start(self.copy("SWARM"))
        self.assertTrue(second, said)
        self.assertNotEqual(first, second)

    def test_the_same_folder_opens_once(self):
        home = self.copy("SWARM")
        self.assertTrue(self.start(home)[0])
        again, said = self.start(home)
        self.assertIsNone(again)
        self.assertIn("already open", said)
        self.assertNotIn("did not start", said)

    def test_inside_a_zip_it_says_what_to_do(self):
        home = self.copy("SWARM")
        shutil.rmtree(home / "scripts")
        self.assertIn("Extract All", self.start(home)[1])


class OneStartTests(unittest.TestCase):
    def test_there_is_one_thing_to_double_click(self):
        """Windows blocks a downloaded .ps1 that is opened directly, so none may lie beside the start file."""
        startable = [f.name for f in ROOT.iterdir() if f.suffix.lower() in (".cmd", ".bat", ".ps1", ".vbs", ".exe", ".lnk", ".py")]
        self.assertEqual(startable, ["Start SWARM.cmd"])


if __name__ == "__main__":
    unittest.main()

"""SWARM replaces itself only with the published file, keeps the owner's data, and goes back when something fails."""
import hashlib
import io
import json
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import auto_swarm_update as update  # noqa: E402

UI = b"started = True\n"


def pack(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def good(version="9.0.0", **more):
    return {"SWARM/Start SWARM.cmd": b"new", "SWARM/README.md": b"new", "SWARM/scripts/auto_swarm_ui.py": UI, "SWARM/scripts/ide_assets/added.js": b"new",
            "SWARM/config/version.json": json.dumps({"version": version, "date": "2027-01-01"}).encode(), **more}


def feed(data, version="9.0.0", **more):
    return json.dumps({"releases": [{"version": "1.0.0", "date": "", "title": "", "changes": [], "zip": "", "sha256": "", "size": 1},
                                    {"version": version, "date": "2027-01-01", "title": "New", "changes": ["Better"], "zip": f"{update.SITE}/download/SWARM-{version}.zip",
                                     "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), **more}]}).encode()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="swarmupdate"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for name, text in {"Start SWARM.cmd": "old", "README.md": "old", "scripts/auto_swarm_ui.py": "old", "config/version.json": '{"version": "2.0.0", "date": "2026-12-29"}',
                           "config/swarm-providers.json": "mine", ".auto-swarm/accounts.json": "mine"}.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text)
        work = self.root / ".agent-runtime" / "update"
        self.restarted = []
        for p in (mock.patch.multiple(update, ROOT=self.root, FILE=self.root / ".auto-swarm/update.json", WORK=work, BEFORE=work / "before", NEW=work / "new", UNFINISHED=work / "unfinished", _NOW={"state": "idle", "error": None}),
                  mock.patch.dict("os.environ", {"SWARM_RESTART": "1"}), mock.patch.object(update.time, "sleep", lambda s, real=time.sleep: real(0.01))):
            p.start()
            self.addCleanup(p.stop)

    def run_update(self, data, listed=None, busy=None):
        listed = listed or feed(data)
        with mock.patch.object(update, "_get", lambda url, limit: listed if url.endswith(".json") else data):
            update.check()
            update.install("9.0.0", lambda: busy, lambda: self.restarted.append(1))
            end = time.monotonic() + 60
            while update._NOW["state"] not in ("idle", "restarting") and time.monotonic() < end or update._NOW["state"] == "restarting" and not self.restarted and time.monotonic() < end:
                time.sleep(0.01)
        return update._NOW["error"]

    def read(self, name):
        return (self.root / name).read_text()

    def unchanged(self):
        self.assertEqual([self.read("Start SWARM.cmd"), self.read("README.md"), self.read("scripts/auto_swarm_ui.py"), update.here()["version"]], ["old", "old", "old", "2.0.0"])
        self.assertFalse(self.restarted)
        self.assertFalse(update.UNFINISHED.exists())

    def test_a_good_version_replaces_the_program_and_nothing_of_the_owner(self):
        self.assertIsNone(self.run_update(pack(good())))
        self.assertEqual([self.read("README.md"), self.read("scripts/ide_assets/added.js"), update.here()["version"]], ["new", "new", "9.0.0"])
        self.assertEqual([self.read("config/swarm-providers.json"), self.read(".auto-swarm/accounts.json")], ["mine", "mine"])
        self.assertEqual((update.BEFORE / "README.md").read_text(), "old")
        self.assertEqual(self.restarted, [1])
        self.assertFalse(update.UNFINISHED.exists())

    def test_a_changed_download_is_refused(self):
        data = pack(good())
        self.assertIn("not the published file", self.run_update(data + b"x", feed(data)))
        self.unchanged()

    def test_a_zip_may_not_reach_anything_else(self):
        for name in ("SWARM/../evil.py", "SWARM/.auto-swarm/accounts.json", "SWARM/config/swarm-providers.json", "SWARM/evil.exe", "Other/README.md", "/SWARM/README.md", "SWARM/scripts/..\\..\\evil.py",
                     "SWARM/scripts/a:b.py", "SWARM/scripts/CON.", "SWARM/readme.md", "SWARM/.git/config"):
            with self.subTest(name):
                self.assertIn("does not belong", self.run_update(pack(good(**{name: b"x"}))))
                self.unchanged()

    def test_a_link_in_a_zip_is_refused(self):
        out = io.BytesIO(pack(good()))
        with zipfile.ZipFile(out, "a") as z:
            row = zipfile.ZipInfo("SWARM/scripts/link.py")
            row.external_attr = 0o120777 << 16
            z.writestr(row, "/etc/passwd")
        self.assertIn("does not belong", self.run_update(out.getvalue()))
        self.unchanged()

    def test_a_program_that_does_not_load_or_is_another_version_is_refused(self):
        self.assertIn("does not start", self.run_update(pack(good(**{"SWARM/scripts/auto_swarm_ui.py": b"raise SystemExit(1)"}))))
        self.unchanged()
        self.assertIn("not the version", self.run_update(pack(good("8.0.0"))))
        self.unchanged()

    def test_an_error_half_way_puts_every_file_back(self):
        real, calls = update._put, []

        def fails(source, target):
            calls.append(target)
            if len(calls) == 3:
                raise PermissionError("in use")
            real(source, target)

        with mock.patch.object(update, "_put", fails):
            self.assertIn("nothing changed", self.run_update(pack(good())))
        self.unchanged()

    def test_the_list_is_believed_only_when_it_is_right(self):
        data = pack(good())
        for bad in ({"zip": "https://evil.example/download/SWARM-9.0.0.zip"}, {"zip": "http://swarm-workforce.vercel.app/download/SWARM-9.0.0.zip"}, {"sha256": "x"}, {"size": 10**12}, {"version": "9.0.0/../x"}, {"size": True}):
            with self.subTest(bad), mock.patch.object(update, "_get", lambda *a: feed(data, **bad)):
                self.assertIn("could not be read", update.check()["error"])
                self.assertIsNone(update.payload()["newer"])

    def test_an_older_or_equal_version_is_not_offered(self):
        for version in ("2.0.0", "1.9.9"):
            with mock.patch.object(update, "_get", lambda *a: feed(b"x", version)):
                self.assertIsNone(update.check()["newer"])
            with self.assertRaises(ValueError):
                update.install(version, lambda: None, lambda: None)

    def test_it_waits_for_work_and_leaves_a_git_copy_alone(self):
        with self.assertRaisesRegex(RuntimeError, "mission"):
            self.run_update(pack(good()), busy="A mission is running.")
        (self.root / ".git").mkdir()
        self.assertFalse(update.payload()["can_install"])
        with self.assertRaisesRegex(RuntimeError, "Git"):
            self.run_update(pack(good()))
        self.unchanged()

    def test_the_daily_look_can_be_turned_off(self):
        done = {"done": False}
        with mock.patch.object(update, "_get", return_value=feed(b"x")) as get, mock.patch.object(update.setup, "load", lambda: done):
            update.check_if_due()
            get.assert_not_called()  # a new copy says it first
            done["done"] = True
            update.set_auto(False)
            update.check_if_due()
            get.assert_not_called()
            update.set_auto(True)
            update.check_if_due()
            update.check_if_due()
            get.assert_called_once()

    def test_a_redirect_is_not_followed(self):
        with self.assertRaises(ValueError):
            update._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/")

    def test_everything_a_release_packs_may_be_placed(self):
        """Otherwise the next version could not install itself."""
        import re
        parts = re.search(r"PARTS = \((.*?)\)", (ROOT / "tools" / "release.py").read_text(encoding="utf-8"))[1]
        self.assertEqual({p for p in re.findall(r'"([^"]+)"', parts)}, {*update.FOLDERS, *update.FILES})


if __name__ == "__main__":
    unittest.main()

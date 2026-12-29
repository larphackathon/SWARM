"""Real Git in throwaway folders. The remote is a second folder on this PC; nothing leaves it."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import auto_swarm_git as git  # noqa: E402
from tests import test_mission  # noqa: E402


class GitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.ws = Path(tmp.name) / "p"
        self.ws.mkdir()
        self.far = Path(tmp.name) / "far.git"

    def raw(self, *args, at=None):
        return subprocess.run(["git", *args], cwd=at or self.ws, check=True, capture_output=True, text=True).stdout.strip()

    def put(self, **files):
        for name, body in files.items():
            (self.ws / name.replace("__", ".")).write_text(body, newline="\n")

    def repo(self):
        git.init(self.ws)
        self.raw("config", "user.name", "T")
        self.raw("config", "user.email", "t@" + "example.com")
        self.raw("config", "core.autocrlf", "false")
        self.put(a__txt="one\n", b__txt="two\n")
        git.stage(self.ws, ["a.txt", "b.txt"])
        return git.commit(self.ws, "First")

    def ask(self, fn, *a, **kw):
        """The first try must be refused without any effect; the second carries the owner's text."""
        before = self.raw("for-each-ref"), {p.name: p.read_bytes() for p in self.ws.iterdir() if p.is_file()}
        with self.assertRaises(git.NeedsConfirm) as ctx:
            fn(*a, **kw)
        self.assertEqual(before, (self.raw("for-each-ref"), {p.name: p.read_bytes() for p in self.ws.iterdir() if p.is_file()}))
        return fn(*a, **kw, confirm=ctx.exception.text)

    def test_a_folder_without_git_does_not_see_the_one_above(self):
        self.raw("init", at=self.ws.parent)
        self.assertEqual(git.overview(self.ws), {"is_repo": False})
        with self.assertRaises(git.GitError):
            git.checkpoint(self.ws)

    def test_overview_names_every_kind_of_change(self):
        o = self.repo()
        self.assertEqual((o["branch"], len(o["log"]), o["staged"], o["ahead"]), ("main", 1, [], None))
        self.put(a__txt="1\n", c__txt="new\n")
        (self.ws / "sp ace.txt").write_text("x")
        self.raw("mv", "b.txt", "d.txt")
        o = git.overview(self.ws)
        self.assertEqual((o["staged"], [f["path"] for f in o["unstaged"]], [f["path"] for f in o["untracked"]]),
                         ([{"path": "d.txt", "from": "b.txt", "change": "R"}], ["a.txt"], ["c.txt", "sp ace.txt"]))
        self.assertIn("+1", git.diff(self.ws, "a.txt")["diff"])
        self.assertIn("+new", git.diff(self.ws, "c.txt")["diff"])
        self.assertIn("+one", git.diff(self.ws, commit=o["head"])["diff"])

    def test_checkpoint_touches_nothing_and_can_be_restored(self):
        self.repo()
        self.put(a__txt="work\n", new__txt="n\n")
        git.stage(self.ws, ["a.txt"])
        (self.ws / ".env").write_text("TOKEN=x")
        status = self.raw("status", "--porcelain")
        kept = git.checkpoint(self.ws, "Mine", "run-1")
        self.assertEqual((self.raw("status", "--porcelain"), kept["left_out"]), (status, [".env"]))
        self.assertEqual((git.checkpoints(self.ws)[0]["title"], git.checkpoints(self.ws)[0]["mission_id"]), ("Mine", "run-1"))
        self.put(a__txt="broken\n", later__txt="l\n")
        (self.ws / "new.txt").unlink()
        out = self.ask(git.restore, self.ws, kept["id"])
        self.assertEqual(((self.ws / "a.txt").read_text(), (self.ws / "new.txt").read_text(), out["removed"], (self.ws / ".env").exists()), ("work\n", "n\n", ["later.txt"], True))
        git.restore(self.ws, out["kept_as"], "restore")  # and back again: nothing was lost
        self.assertEqual(((self.ws / "a.txt").read_text(), (self.ws / "later.txt").read_text()), ("broken\n", "l\n"))

    def test_discard_keeps_a_copy(self):
        self.repo()
        self.put(a__txt="mine\n", new__txt="n\n")
        out = self.ask(git.discard, self.ws, ["a.txt", "new.txt"])
        self.assertEqual(((self.ws / "a.txt").read_text(), (self.ws / "new.txt").exists()), ("one\n", False))
        self.assertEqual(self.raw("show", f"{out['kept_as']}:a.txt"), "mine")

    def test_secrets_stay_out(self):
        self.repo()
        (self.ws / ".env").write_text("A=1")
        for fn in (git.stage, git.discard):
            with self.assertRaises(PermissionError):
                fn(self.ws, [".env"])
        with self.assertRaises(PermissionError):
            git.diff(self.ws, ".env")
        self.put(conf__py='KEY = "sk-or-v1-' + "a1" * 32 + '"\n')
        git.stage(self.ws, ["conf.py"])
        self.ask(git.commit, self.ws, "Add settings")

    def test_paths_and_names_cannot_become_options(self):
        self.repo()
        for bad in (["--all"], ["../x"], [":/"], [".git/config"], ["C:/x"], [], None):
            with self.assertRaises(ValueError):
                git.stage(self.ws, bad)
        for bad in ("-D", "a..b", "", "x y"):
            with self.assertRaises(ValueError):
                git.create_branch(self.ws, bad)
        with self.assertRaises(ValueError):
            git.restore(self.ws, "--help", "restore")

    def test_project_hooks_do_not_run(self):
        self.repo()
        hook = self.ws / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\ntouch ran\n", newline="\n")
        self.put(a__txt="x\n")
        git.stage(self.ws, ["a.txt"])
        self.assertEqual(git.commit(self.ws, "Second")["hooks_skipped"], ["pre-commit"])
        self.assertFalse((self.ws / "ran").exists())

    def test_merge_is_checked_first_and_asks(self):
        self.repo()
        git.create_branch(self.ws, "feature")
        self.put(a__txt="feature\n")
        git.stage(self.ws, ["a.txt"])
        git.commit(self.ws, "Feature")
        git.switch_branch(self.ws, "main")
        self.assertEqual(git.merge_check(self.ws, "feature")["conflicts"], [])
        self.ask(git.merge, self.ws, "feature")
        self.assertEqual((self.ws / "a.txt").read_text(), "feature\n")
        for branch, text in (("feature", "f2\n"), ("main", "m2\n")):
            git.switch_branch(self.ws, branch)
            self.put(a__txt=text)
            git.stage(self.ws, ["a.txt"])
            git.commit(self.ws, branch)
        with self.assertRaisesRegex(git.GitError, "a.txt"):
            git.merge(self.ws, "feature", "merge feature")
        self.assertEqual((git.overview(self.ws)["in_progress"], (self.ws / "a.txt").read_text()), (None, "m2\n"))
        self.ask(git.delete_branch, self.ws, "feature")

    def test_switching_never_drops_changes(self):
        self.repo()
        git.create_branch(self.ws, "x")
        self.put(a__txt="x\n")
        git.stage(self.ws, ["a.txt"])
        git.commit(self.ws, "x")
        self.put(a__txt="unsaved\n")
        with self.assertRaises(git.GitError):
            git.switch_branch(self.ws, "main")
        self.assertEqual((self.ws / "a.txt").read_text(), "unsaved\n")

    def test_push_always_asks_and_force_respects_others(self):
        self.repo()
        self.raw("init", "--bare", str(self.far))
        self.raw("remote", "add", "origin", str(self.far))
        self.ask(git.push, self.ws)
        self.assertEqual(git.overview(self.ws)["ahead"], 0)
        git.create_branch(self.ws, "work")
        self.put(a__txt="w\n")
        git.stage(self.ws, ["a.txt"])
        git.commit(self.ws, "Better words")
        self.assertFalse(git.pull_request(self.ws)["pushed"])
        self.ask(git.push, self.ws)
        draft = git.pull_request(self.ws)
        self.assertEqual((draft["title"], draft["files"], draft["pushed"], draft["url"]), ("Better words", ["a.txt"], True, None))
        other = self.ws.parent / "other"
        self.raw("clone", "-b", "work", str(self.far), str(other), at=self.ws.parent)
        self.raw("-c", "user.name=o", "-c", "user.email=o@" + "example.com", "commit", "--allow-empty", "-m", "theirs", at=other)
        self.raw("push", at=other)
        with self.assertRaises(git.GitError):
            git.push(self.ws, force=True, confirm="force push work")
        self.assertEqual(self.raw("log", "-1", "--format=%s", "work", at=self.far), "theirs")

    def test_addresses_lose_their_credentials(self):
        self.assertEqual(git._clean_url("https://me:tok@" + "github.com/a/b.git"), "https://github.com/a/b.git")
        self.assertEqual((git.github("git@" + "github.com:a/b.git"), git.github("https://x@" + "github.com/a/b"), git.github("https://example.com/a/b")), ("a/b", "a/b", None))


class MissionCheckpointTests(test_mission.MissionTests):
    def test_a_mission_saves_before_and_after(self):
        git.init(self.ws)
        r = self.build(self.script()).run()
        self.assertEqual((r["status"], [c["title"] for c in r["git_checkpoints"]]), ("succeeded", ["Before the mission", "After the mission"]))
        self.assertEqual(git.checkpoints(self.ws)[0]["mission_id"], r["id"])
        self.assertIsNone(git.overview(self.ws)["head"])  # the owner's branch was not touched


for _name in [n for n in dir(test_mission.MissionTests) if n.startswith("test_")]:
    setattr(MissionCheckpointTests, _name, None)

if __name__ == "__main__":
    unittest.main()

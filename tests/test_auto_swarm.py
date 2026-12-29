"""Focused tests for scripts/auto_swarm.py and scripts/auto_swarm_ui.py."""
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from tests.apart import apart  # noqa: E402
import auto_swarm  # noqa: E402
import auto_swarm_ui  # noqa: E402


class TestAutoSwarm(unittest.TestCase):
    def setUp(self):  # not the owner's accounts, whose free requests may be used up today
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        apart(self, Path(tmp.name))
        acc, real, own = auto_swarm.accounts, auto_swarm.accounts.ACCOUNTS_FILE, Path(tmp.name) / "accounts.json"
        load, save = acc.load_accounts_raw, acc.save_accounts_raw
        self.enterContext(mock.patch.object(acc, "load_accounts_raw", lambda f=real: load(own if f == real else f)))
        self.enterContext(mock.patch.object(acc, "save_accounts_raw", lambda data, f=real: save(data, own if f == real else f)))

    def test_free_openrouter_filter(self):
        self.assertTrue(auto_swarm.is_free_openrouter_model({
            "id": "google/gemma-4-31b-it:free",
            "pricing": {"prompt": "0", "completion": "0", "request": "0"},
        }))
        self.assertFalse(auto_swarm.is_free_openrouter_model({
            "id": "acme/coder:free",
            "pricing": {"prompt": "0.0001", "completion": "0", "request": "0"},
        }))
        self.assertFalse(auto_swarm.is_free_openrouter_model({
            "id": "google/lyria-4",
            "pricing": {"prompt": "0", "completion": "0"},
        }))
        self.assertFalse(auto_swarm.is_free_openrouter_model({
            "id": "~z-ai/glm-latest:free",
            "pricing": {"prompt": "0", "completion": "0"},
        }))
        self.assertFalse(auto_swarm.is_free_openrouter_model({
            "id": "openrouter/free",
            "pricing": {"prompt": "0", "completion": "0"},
        }))

    def test_safe_rel_path_blocks_escapes_and_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            target = auto_swarm.safe_rel_path("src/organizer.py", ws)
            self.assertEqual(target, (ws / "src" / "organizer.py").resolve())
            for bad in ("../escape.py", "/abs.py", "a\\b.py", ".env", ".git/config", "scripts/swarm.py"):
                with self.assertRaises((ValueError, PermissionError), msg=f"Should block {bad}"):
                    auto_swarm.safe_rel_path(bad, ws)

    def test_redact_masks_secrets(self):
        sample = "err sk-" + "abcdefghijklmnopqrstuvwxyz1234 and AIzaSyA1234567890123456789012345 and Bearer abcdefghijklmnop"
        cleaned = auto_swarm.redact(sample)
        self.assertNotIn("sk-abc", cleaned)
        self.assertNotIn("AIzaSy", cleaned)
        self.assertNotIn("abcdefghijklmnop", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_fallback_on_429_and_test_failure_to_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "proj"
            state_file = tmp_path / "state.json"
            runs_dir = tmp_path / "runs"
            state = auto_swarm.default_state()
            state["models"] = {
                "openrouter:m1:free": {"provider": "openrouter", "model": "m1:free", "key": "openrouter:m1:free", "free_verified": True, "context_length": 32000},
                "openrouter:m2:free": {"provider": "openrouter", "model": "m2:free", "key": "openrouter:m2:free", "free_verified": True, "context_length": 32000},
                "openrouter:m3:free": {"provider": "openrouter", "model": "m3:free", "key": "openrouter:m3:free", "free_verified": True, "context_length": 32000},
            }
            seen = []

            def fake_caller(meta, messages, timeout=60):
                seen.append(meta["model"])
                if meta["model"] == "m1:free":
                    raise auto_swarm.ProviderError("rate_limited", "429 hit", cooldown_seconds=120)
                if meta["model"] == "m2:free":
                    payload = {
                        "plan": "Create buggy calc",
                        "steps": ["write calc", "write tests"],
                        "files": [
                            {"path": "calc.py", "content": "def add(a, b):\n    return a - b\n"},
                            {"path": "test_calc.py", "content": "import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"},
                        ],
                        "tests": ["python", "-m", "unittest", "discover", "-v"],
                        "summary": "Initial buggy version",
                    }
                    return {"text": json.dumps(payload), "model": "m2:free", "latency_ms": 150.0, "usage": {"cost": 0}}
                assert any("PREVIOUS ATTEMPT FAILED" in m["content"] for m in messages)
                payload = {
                    "plan": "Fix add()",
                    "files": [{"path": "calc.py", "content": "def add(a, b):\n    return a + b\n"}],
                    "tests": ["python", "-m", "unittest", "discover", "-v"],
                    "summary": "Fixed subtraction bug",
                }
                return {"text": "```json\n" + json.dumps(payload) + "\n```", "model": "m3:free", "latency_ms": 200.0, "usage": {"cost": 0}}

            old_key = os.environ.get("OPENROUTER_API_KEY")
            os.environ["OPENROUTER_API_KEY"] = "test-placeholder"
            try:
                result = auto_swarm.run_task(
                    "Build add(a, b) with tests",
                    ws,
                    state=state,
                    max_attempts=4,
                    enable_review=False,
                    caller=fake_caller,
                    runs_dir=runs_dir,
                    state_file=state_file,
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENROUTER_API_KEY", None)
                else:
                    os.environ["OPENROUTER_API_KEY"] = old_key

            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(seen, ["m1:free", "m2:free", "m3:free"])
            self.assertEqual(len(result["switches"]), 2)
            self.assertEqual(result["last_repair_model"], "openrouter:m3:free")
            self.assertTrue(auto_swarm.is_cooled_down(state, "openrouter:m1:free"))
            self.assertEqual(state["stats"]["openrouter:m3:free"]["task_passed"], 1)
            self.assertEqual(state["stats"]["openrouter:m2:free"]["task_passed"], 0)
            self.assertIn("calc.py", result["files_created"])
            self.assertIn("calc.py", result["files_modified"])
            self.assertTrue(any(e["type"] == "task_completed" for e in result["events"]))

    def test_independent_review_triggers_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "proj"
            state = auto_swarm.default_state()
            state["models"] = {
                "openrouter:dev1:free": {"provider": "openrouter", "model": "dev1:free", "key": "openrouter:dev1:free", "free_verified": True, "context_length": 32000},
                "openrouter:rev1:free": {"provider": "openrouter", "model": "rev1:free", "key": "openrouter:rev1:free", "free_verified": True, "context_length": 32000},
            }

            def fake_caller(meta, messages, timeout=60):
                if "code reviewer" in messages[0]["content"]:
                    return {"text": json.dumps({"verdict": "needs_fix", "critical_issues": ["Missing negative input guard"], "suggestions": [], "summary": "Needs guard"}), "model": meta["model"], "latency_ms": 100.0, "usage": {"cost": 0}}
                if meta["model"] == "dev1:free":
                    return {"text": json.dumps({
                        "plan": "initial",
                        "files": [
                            {"path": "m.py", "content": "def sq(x):\n    return x * x\n"},
                            {"path": "test_m.py", "content": "import unittest\nfrom m import sq\nclass T(unittest.TestCase):\n    def test_sq(self):\n        self.assertEqual(sq(3), 9)\n"},
                        ],
                        "tests": ["python", "-m", "unittest", "discover", "-v"],
                        "summary": "initial",
                    }), "model": meta["model"], "latency_ms": 100.0, "usage": {"cost": 0}}
                return {"text": json.dumps({
                    "plan": "guarded",
                    "files": [{"path": "m.py", "content": "def sq(x):\n    if x < 0: raise ValueError('neg')\n    return x * x\n"}],
                    "tests": ["python", "-m", "unittest", "discover", "-v"],
                    "summary": "added guard",
                }), "model": meta["model"], "latency_ms": 120.0, "usage": {"cost": 0}}

            old_key = os.environ.get("OPENROUTER_API_KEY")
            os.environ["OPENROUTER_API_KEY"] = "test-placeholder"
            try:
                res = auto_swarm.run_task(
                    "Build sq(x)", ws, state=state, max_attempts=4, enable_review=True,
                    caller=fake_caller, runs_dir=tmp_path / "runs", state_file=tmp_path / "state.json",
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENROUTER_API_KEY", None)
                else:
                    os.environ["OPENROUTER_API_KEY"] = old_key

            self.assertEqual(res["status"], "succeeded")
            self.assertEqual(res["review"]["verdict"], "needs_fix")
            self.assertEqual(res["review"]["reviewer_model"], "openrouter:rev1:free")
            self.assertIn("if x < 0", (ws / "m.py").read_text(encoding="utf-8"))

    def test_cancel_event_stops_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            state = auto_swarm.default_state()
            state["models"] = {"openrouter:m1:free": {"provider": "openrouter", "model": "m1:free", "key": "openrouter:m1:free", "free_verified": True}}
            cancel = threading.Event()
            cancel.set()
            res = auto_swarm.run_task(
                "Cancelled task", tmp_path / "ws", state=state, cancel_event=cancel,
                runs_dir=tmp_path / "runs", state_file=tmp_path / "state.json",
            )
            self.assertEqual(res["status"], "cancelled")
            self.assertEqual(res["attempts"], [])

    def test_ranking_prefers_proven_model(self):
        state = auto_swarm.default_state()
        state["models"] = {
            "openrouter:unproven:free": {"provider": "openrouter", "model": "unproven:free", "key": "openrouter:unproven:free", "free_verified": True, "context_length": 128000},
            "openrouter:proven:free": {"provider": "openrouter", "model": "proven:free", "key": "openrouter:proven:free", "free_verified": True, "context_length": 32000},
        }
        auto_swarm.record_outcome(state, "openrouter:proven:free", latency_ms=400.0, call_ok=True, task_passed=True, role="python-dev")
        auto_swarm.record_outcome(state, "openrouter:proven:free", latency_ms=350.0, call_ok=True, task_passed=True, role="python-dev")
        ranked = auto_swarm.rank_models(state, require_keys=False, role="python-dev")
        self.assertEqual(ranked[0]["key"], "openrouter:proven:free")
        self.assertIn("proven for python-dev", ranked[0]["selection_reason"])

    def test_ui_state_payload_hides_secrets(self):
        payload = auto_swarm_ui.build_state_payload()
        raw = json.dumps(payload)
        for env_name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY"):
            val = os.environ.get(env_name)
            if val:
                self.assertNotIn(val, raw)
        self.assertIn("providers", payload)
        self.assertIn("models", payload)

    def test_apply_patches_unique_and_rejects_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            target = ws / "app.py"
            target.write_text("HEADER = 1\ndef greet():\n    return 'hi'\n\ndef dup():\n    return 1\n\ndef dup2():\n    return 1\n", encoding="utf-8")
            modified = auto_swarm.apply_patches(ws, [{"path": "app.py", "target": "return 'hi'", "replacement": "return 'hello'"}])
            self.assertEqual(modified, ["app.py"])
            updated = target.read_text(encoding="utf-8")
            self.assertIn("HEADER = 1", updated)
            self.assertIn("return 'hello'", updated)
            # Ambiguous match must be rejected
            with self.assertRaises(ValueError):
                auto_swarm.apply_patches(ws, [{"path": "app.py", "target": "return 1", "replacement": "return 2"}])
            # Missing target must be rejected
            with self.assertRaises(ValueError):
                auto_swarm.apply_patches(ws, [{"path": "app.py", "target": "nonexistent_token", "replacement": "x"}])

    def test_review_messages_include_full_large_file(self):
        big = ("def f():\n    return 1\n" * 400) + "# END_MARKER\n"
        self.assertGreater(len(big), 8000)
        msgs = auto_swarm.build_review_messages("goal", {"big.py": big}, "OK")
        self.assertIn("# END_MARKER", msgs[1]["content"])

    def test_controlled_failure_recovery_matrix(self):
        """Covers 429 -> timeout -> truncated JSON -> failing test -> failed repair -> patched pass."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "proj"
            state = auto_swarm.default_state()
            keys = ["m1:free", "m2:free", "m3:free", "m4:free", "m5:free", "m6:free"]
            state["models"] = {
                f"openrouter:{k}": {"provider": "openrouter", "model": k, "key": f"openrouter:{k}", "free_verified": True, "context_length": 32000}
                for k in keys
            }
            seen = []

            def fake_caller(meta, messages, timeout=60):
                m = meta["model"]
                seen.append(m)
                if m == "m1:free":
                    raise auto_swarm.ProviderError("rate_limited", "HTTP 429", cooldown_seconds=120)
                if m == "m2:free":
                    raise auto_swarm.ProviderError("timeout", "Connection interrupted", cooldown_seconds=120)
                if m == "m3:free":
                    return {"text": '{"plan": "truncated...', "model": m, "latency_ms": 50.0, "usage": {"cost": 0}}
                if m == "m4:free":
                    return {"text": json.dumps({
                        "plan": "Initial buggy app",
                        "files": [
                            {"path": "mathutil.py", "content": "def double(n):\n    return n + 1\n"},
                            {"path": "test_mathutil.py", "content": "import unittest\nfrom mathutil import double\nclass T(unittest.TestCase):\n    def test_d(self):\n        self.assertEqual(double(5), 10)\n"},
                        ],
                        "tests": ["python", "-m", "unittest", "discover", "-v"],
                        "summary": "buggy",
                    }), "model": m, "latency_ms": 100.0, "usage": {"cost": 0}}
                if m == "m5:free":
                    # Failed repair attempt (still wrong)
                    return {"text": json.dumps({
                        "plan": "Still buggy repair",
                        "patches": [{"path": "mathutil.py", "target": "return n + 1", "replacement": "return n + 2"}],
                        "tests": ["python", "-m", "unittest", "discover", "-v"],
                        "summary": "bad repair",
                    }), "model": m, "latency_ms": 110.0, "usage": {"cost": 0}}
                # m6 fixes it via targeted patch!
                return {"text": json.dumps({
                    "plan": "Fix double() via patch",
                    "patches": [{"path": "mathutil.py", "target": "return n + 2", "replacement": "return n * 2"}],
                    "tests": ["python", "-m", "unittest", "discover", "-v"],
                    "summary": "fixed via targeted patch",
                }), "model": m, "latency_ms": 95.0, "usage": {"cost": 0}}

            old_key = os.environ.get("OPENROUTER_API_KEY")
            os.environ["OPENROUTER_API_KEY"] = "test-placeholder"
            try:
                res = auto_swarm.run_task(
                    "Implement double(n)", ws, state=state, max_attempts=7, enable_review=False,
                    caller=fake_caller, runs_dir=tmp_path / "runs", state_file=tmp_path / "state.json",
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENROUTER_API_KEY", None)
                else:
                    os.environ["OPENROUTER_API_KEY"] = old_key

            self.assertEqual(res["status"], "succeeded")
            self.assertEqual(seen, keys)
            self.assertEqual(len(res["attempts"]), 6)
            self.assertEqual(len(res["switches"]), 5)
            self.assertEqual(res["last_repair_model"], "openrouter:m6:free")
            self.assertTrue((ws / "test_mathutil.py").exists())
            self.assertIn("return n * 2", (ws / "mathutil.py").read_text(encoding="utf-8"))

    def test_diff_and_failure_classification(self):
        diffs = auto_swarm.unified_diff_map(
            {"app.py": "a = 1\nb = 2\n"},
            {"app.py": "a = 1\nb = 3\n"},
            ["app.py"],
        )
        self.assertIn("app.py", diffs)
        self.assertIn("-b = 2", diffs["app.py"])
        self.assertIn("+b = 3", diffs["app.py"])
        self.assertEqual(auto_swarm.classify_failure({"exit_code": 1, "stderr": "AssertionError: 1 != 2"}), "assertion")
        self.assertEqual(auto_swarm.classify_failure({"exit_code": 1, "stderr": "ModuleNotFoundError: foo"}), "import")
        self.assertEqual(auto_swarm.classify_failure({"exit_code": -1, "stderr": "timed out"}), "timeout")

    def test_mainlead_review_plan(self):
        res_empty = auto_swarm.mainlead_review_plan("goal", {"files": [], "patches": []}, {"language": "python"}, {})
        self.assertFalse(res_empty["approved"])
        res_multi = auto_swarm.mainlead_review_plan(
            "add feature with tests",
            {"files": [{"path": "static/app.js", "content": ""}], "patches": [{"path": "app.py", "target": "a", "replacement": "b"}]},
            {"language": "python"},
            {"app.py": "a", "test_app.py": ""},
        )
        self.assertTrue(res_multi["approved"])
        self.assertEqual(res_multi["mode"], "multi-specialist")

    def test_interrupted_detection_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "proj"
            ws.mkdir()
            (ws / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
            (ws / "test_calc.py").write_text("import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(add(2, 3), 5)\n", encoding="utf-8")
            runs_dir = tmp_path / "runs"
            locks_dir = tmp_path / "locks"
            runs_dir.mkdir()
            locks_dir.mkdir()
            run_id = "20261227-000000-deadbeef"
            fake_record = {
                "id": run_id, "goal": "Fix add", "workspace": str(ws), "status": "running",
                "stage": "awaiting_repair", "started_at": auto_swarm.iso_now(), "finished_at": None,
                "resumable": True, "checkpoint": {"stage": "awaiting_repair", "attempts_done": 1},
                "hierarchy": {"mainlead": "deterministic-supervisory", "orchestrator": "deterministic-router", "specialists_used": []},
                "attempts": [{"attempt": 1, "model_key": "openrouter:m1:free", "test_exit_code": 1}],
                "switches": [], "files_created": [], "files_modified": [], "files_written": ["calc.py"],
                "diffs": {}, "final_test": {"argv": ["python", "-m", "unittest"], "exit_code": 1, "stdout": "", "stderr": "AssertionError"},
                "review": None, "reported_cost": 0.0, "cost_complete": True, "events": [],
            }
            (runs_dir / f"{run_id}.json").write_text(json.dumps(fake_record), encoding="utf-8")
            interrupted = auto_swarm.detect_interrupted_runs(runs_dir=runs_dir, locks_dir=locks_dir)
            self.assertEqual(len(interrupted), 1)
            self.assertEqual(interrupted[0]["id"], run_id)

            state = auto_swarm.default_state()
            state["models"] = {"openrouter:m2:free": {"provider": "openrouter", "model": "m2:free", "key": "openrouter:m2:free", "free_verified": True}}
            def fake_caller(meta, messages, timeout=60):
                return {"text": json.dumps({
                    "plan": "Patch add()",
                    "patches": [{"path": "calc.py", "target": "return a - b", "replacement": "return a + b"}],
                    "tests": ["python", "-m", "unittest", "discover", "-v"],
                    "summary": "Fixed add()",
                }), "model": meta["model"], "latency_ms": 50.0, "usage": {"cost": 0}}

            old_key = os.environ.get("OPENROUTER_API_KEY")
            os.environ["OPENROUTER_API_KEY"] = "test-placeholder"
            try:
                res = auto_swarm.resume_task(
                    run_id, state=state, extra_attempts=2, enable_review=False,
                    caller=fake_caller, runs_dir=runs_dir, state_file=tmp_path / "state.json", locks_dir=locks_dir,
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENROUTER_API_KEY", None)
                else:
                    os.environ["OPENROUTER_API_KEY"] = old_key

            self.assertEqual(res["status"], "succeeded")
            self.assertEqual(len(res["attempts"]), 2)
            self.assertIn("calc.py", res["diffs"])
            # Refuses re-executing succeeded run
            with self.assertRaises(ValueError):
                auto_swarm.resume_task(run_id, state=state, runs_dir=runs_dir, locks_dir=locks_dir)

    def test_repair_limit_still_runs_final_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws = tmp_path / "proj"
            state = auto_swarm.default_state()
            state["models"] = {
                "openrouter:dev1:free": {"provider": "openrouter", "model": "dev1:free", "key": "openrouter:dev1:free", "free_verified": True},
                "openrouter:rev1:free": {"provider": "openrouter", "model": "rev1:free", "key": "openrouter:rev1:free", "free_verified": True},
            }
            def fake_caller(meta, messages, timeout=60):
                if "code reviewer" in messages[0]["content"]:
                    return {"text": json.dumps({
                        "verdict": "needs_fix",
                        "critical_issues": ["Bug remains after attempt budget"],
                        "suggestions": [],
                        "summary": "Post-budget review completed",
                    }), "model": meta["model"], "latency_ms": 80.0, "usage": {"cost": 0}}
                return {"text": json.dumps({
                    "plan": "failing impl",
                    "files": [
                        {"path": "f.py", "content": "def x(): return 0\n"},
                        {"path": "test_f.py", "content": "import unittest\nfrom f import x\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(x(), 1)\n"},
                    ],
                    "tests": ["python", "-m", "unittest", "discover", "-v"],
                    "summary": "failed",
                }), "model": meta["model"], "latency_ms": 60.0, "usage": {"cost": 0}}

            old_key = os.environ.get("OPENROUTER_API_KEY")
            os.environ["OPENROUTER_API_KEY"] = "test-placeholder"
            try:
                res = auto_swarm.run_task(
                    "Make x() return 1", ws, state=state, max_attempts=1, enable_review=True,
                    caller=fake_caller, runs_dir=tmp_path / "runs", state_file=tmp_path / "state.json", locks_dir=tmp_path / "locks",
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENROUTER_API_KEY", None)
                else:
                    os.environ["OPENROUTER_API_KEY"] = old_key

            self.assertEqual(res["status"], "failed")
            self.assertIsNotNone(res["review"])
            self.assertEqual(res["review"]["reviewer_model"], "openrouter:rev1:free")
            self.assertEqual(res["review"]["verdict"], "needs_fix")


class DisabledProviderTests(unittest.TestCase):
    def test_model_size_from_name(self):
        want = {"qwen3.5-9b": 0, "llama-3.2-1b-unsloth": 0, "lfm3-1.7b": 0, "nemotron-3-nano-30b-reasoning": 1, "nemotron-3.5-lightning-30b-a3b": 1, "gemini-3.5-flash-lite": 1,
                "qwen3.8-27b": 2, "minimax-m3.1-flash": 2, "gpt-oss-120b": 2, "nemotron-3-ultra-550b-a55b": 2, "glm-5.3-flash": 2, "gemini-3.5-flash": 2, "gemini-robotics-er-2": 0}
        self.assertEqual({k: auto_swarm.size_class(k) for k in want}, want)

    def test_switched_off_provider_is_never_called(self):
        off = {**auto_swarm.providers.DEFAULT_ROUTING, "disabled_providers": ["gemini"]}
        with mock.patch.object(auto_swarm.providers, "load_routing", lambda *a: off), mock.patch.object(auto_swarm, "call_gemini") as call:
            with self.assertRaisesRegex(auto_swarm.ProviderError, "switched gemini off"):
                auto_swarm._dispatch({"provider": "gemini", "model": "m", "key": "gemini:m", "free_verified": True}, [], 5)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()

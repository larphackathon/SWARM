import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from swarm_core import continuity, store


class TaskVersionTests(unittest.TestCase):
    def setUp(self):
        sandbox = ROOT / ".agent-test-sandbox"
        sandbox.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=sandbox)
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(store, "RUNTIME", Path(self.tmp.name) / "runtime")
        p.start()
        self.addCleanup(p.stop)
        self.record = store.create({"version": 1, "kind": "terminal", "goal": "Fixture",
                                    "actions": [{"type": "list", "path": "."}]})

    def test_stale_copy_cannot_overwrite_newer_record(self):
        stale = copy.deepcopy(self.record)
        self.record["note"] = "new"
        store.save(self.record)
        stale["note"] = "old"
        with self.assertRaises(store.TaskVersionConflict):
            store.save(stale)
        saved = store.load(self.record["id"])
        self.assertEqual((saved["record_version"], saved["note"]), (2, "new"))

    def test_competing_processes_cannot_both_save(self):
        code = ("import json,sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
                "from swarm_core import store; store.RUNTIME=Path(sys.argv[2]); "
                "record=json.load(sys.stdin); record['note']=sys.argv[3]; "
                "\ntry: store.save(record); print('saved')"
                "\nexcept store.TaskVersionConflict: print('conflict')")
        payload = json.dumps(self.record)
        def worker(label):
            return subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"),
                                   str(store.RUNTIME), label], input=payload, text=True,
                                  capture_output=True, check=True, timeout=30).stdout.strip()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, ("first", "second")))
        self.assertCountEqual(results, ["saved", "conflict"])
        self.assertEqual(store.load(self.record["id"])["record_version"], 2)

    def test_legacy_record_upgrades_once(self):
        legacy = copy.deepcopy(self.record)
        legacy.pop("record_version")
        store.atomic_json(store.task_path(legacy["id"]), legacy)
        stale = copy.deepcopy(legacy)
        store.save(legacy)
        self.assertEqual(legacy["record_version"], 1)
        with self.assertRaises(store.TaskVersionConflict):
            store.save(stale)

    def test_old_checkpoint_cannot_replace_newer_version(self):
        stale = copy.deepcopy(self.record)
        self.record["status"] = "failed"
        store.save(self.record)
        revision, body = continuity.latest(self.record["id"])
        self.assertEqual(body["record_version"], 2)
        self.assertEqual(continuity.checkpoint(stale), revision)
        with self.assertRaises(ValueError):
            continuity.checkpoint(stale, {"next_action": "old note"})

"""One rule everywhere: a specialist needs current evidence for the exact role, provider and model."""
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from swarm_core import bridge, contracts, providers, quota, specialists, store, workflow

NEEDED = ["coding", "debugging", "role-python"]


def evidence(name="route-a", model="model-a", role="python"):
    answers = [answer for _, answer in specialists.CORE_CASES[role]]
    return {"provider": name, "model": model, "benchmark_sha256": specialists.fingerprint(role),
            "case_count": len(answers), "at": datetime.now(timezone.utc).isoformat(), "elapsed_ms": 12,
            "score": specialists.score_answers(role, answers), "observed_models": [model]}


def route(**overrides):
    return {"runtime": "local-qwen", "model": "model-a", "enabled": True, "verified": True,
            "roles": ["specialist"], "capabilities": list(NEEDED),
            "qualification_evidence": {"role-python": "proof"},
            "specialist_evaluations": {"python": evidence()}, **overrides}


def with_evidence(**changes):
    return route(specialist_evaluations={"python": {**evidence(), **changes}})


def plan(capabilities=NEEDED, provider="route-a"):
    return {"version": 1, "kind": "cloud", "goal": "Bounded task " + uuid.uuid4().hex, "provider": provider,
            "capabilities": list(capabilities), "prompt": "Return an answer."}


STALE = (datetime.now(timezone.utc) - specialists.QUALIFICATION_MAX_AGE - timedelta(minutes=1)).isoformat()
UNQUALIFIED = {
    "generic coding only": lambda: route(capabilities=["coding", "debugging"], qualification_evidence={},
                                         specialist_evaluations={}),
    "role tag without proof": lambda: route(qualification_evidence={}),
    "missing evaluation": lambda: route(specialist_evaluations={}),
    "empty evaluation": lambda: route(specialist_evaluations={"python": {}}),
    "evidence for another role": lambda: route(
        specialist_evaluations={"database": evidence(role="database")}),
    "another role's evidence under this role": lambda: route(
        specialist_evaluations={"python": evidence(role="database")}),
    "another provider's evidence": lambda: with_evidence(provider="route-b"),
    "another model's evidence": lambda: with_evidence(model="model-b"),
    "stale evidence": lambda: with_evidence(at=STALE),
    "undated evidence": lambda: with_evidence(at=None),
    "outdated benchmark": lambda: with_evidence(benchmark_sha256="old"),
    "failed score": lambda: with_evidence(score=specialists.score_answers("python", ["wrong"])),
    "no observed model": lambda: with_evidence(observed_models=[]),
    "disabled provider": lambda: route(enabled=False),
    "unverified provider": lambda: route(verified=False),
    "not a specialist": lambda: route(roles=["lead"]),
}


class RoutingIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(store, "RUNTIME", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def approve(self, record):
        with patch.object(workflow.sys.stdin, "isatty", return_value=True), \
             patch.object(workflow.sys.stdout, "isatty", return_value=True), patch("builtins.print"), \
             patch("builtins.input", return_value="APPROVE " + record["sha256"]):
            return workflow.approve(record["id"])

    def refusals(self, candidate, capabilities=NEEDED):
        """Ask every stage about one route; return the stages that let it through."""
        routes = {"route-a": candidate}
        passed = []

        def stage(name, call, errors):
            try:
                call()
            except errors:
                return
            passed.append(name)

        with patch.object(providers, "registry", return_value=routes), \
             patch.object(workflow, "registry", return_value=routes), \
             patch.object(bridge, "complete", return_value={"text": "ok", "models": ["model-a"]}) as complete:
            stage("assignment", lambda: contracts.assignment(plan(capabilities), routes), ValueError)
            stage("submit", lambda: workflow.submit(plan(capabilities)), ValueError)
            stage("automatic choice", lambda: workflow.submit(plan(capabilities, "auto")), ValueError)
            stage("ranking", lambda: providers.rank(routes, "specialist", capabilities), ValueError)
            if specialists.candidates("python", routes):
                passed.append("candidates")
            stage("consultation", lambda: providers.consult(candidate, "prompt", capabilities,
                                                            provider_name="route-a"), PermissionError)
            record = store.create(plan(capabilities))
            record.update(status="approved", approved_sha256=record["sha256"],
                          approved_until=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
            store.save(record)
            stage("dispatch", lambda: workflow.execute(record["id"]), (ValueError, PermissionError))
            called = complete.call_count
        return passed, called

    def test_every_stage_accepts_current_matching_evidence(self):
        passed, called = self.refusals(route())
        self.assertEqual(passed, ["assignment", "submit", "automatic choice", "ranking", "candidates",
                                  "consultation", "dispatch"])
        self.assertEqual(called, 2)

    def test_every_stage_refuses_every_kind_of_bad_evidence(self):
        for reason, make in UNQUALIFIED.items():
            with self.subTest(reason):
                self.assertEqual(self.refusals(make()), ([], 0))

    def test_a_qualified_route_is_not_used_for_a_request_without_a_role(self):
        passed, called = self.refusals(route(), ["coding"])
        self.assertEqual(passed, ["candidates"])  # candidates() is always asked about a named role
        self.assertEqual(called, 0)

    def test_every_requested_role_needs_its_own_evidence(self):
        both = [*NEEDED, "role-database"]
        self.assertEqual(self.refusals(route(capabilities=both), both), (["candidates"], 0))

    def test_newer_failed_probe_withdraws_the_qualification(self):
        failed = {"passed": False, "at": (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat()}
        with patch("swarm_core.qualification.latest_probe", return_value=failed):
            self.assertEqual(self.refusals(route()), ([], 0))

    def test_unavailable_provider_is_not_chosen_or_dispatched(self):
        """A used-up allowance blocks selection and dispatch; naming the route only stores a proposal."""
        quota.observe("route-a", {"window": "weekly", "remaining_percent": 1})
        routes = {"route-a": route()}
        self.assertEqual(specialists.candidates("python", routes), [])
        with self.assertRaises(ValueError):
            providers.rank(routes, "specialist", NEEDED)
        with patch.object(providers, "registry", return_value=routes), \
             patch.object(workflow, "registry", return_value=routes), \
             patch.object(bridge, "complete") as complete:
            with self.assertRaises(ValueError):
                workflow.submit(plan(provider="auto"))
            record = self.approve(workflow.submit(plan()))
            with self.assertRaisesRegex(PermissionError, "quota"):
                workflow.execute(record["id"])
        complete.assert_not_called()

    def test_qualification_lost_after_approval_stops_dispatch(self):
        good, bad = {"route-a": route()}, {"route-a": with_evidence(at=STALE)}
        with patch.object(workflow, "registry", return_value=good):
            record = self.approve(workflow.submit(plan()))
        with patch.object(workflow, "registry", return_value=bad), patch.object(bridge, "complete") as complete:
            with self.assertRaises(ValueError):
                workflow.execute(record["id"])
        # Lost in the instant between the last validation and the request itself.
        with patch.object(workflow, "registry", return_value=good), \
             patch.object(providers, "registry", return_value=bad), patch.object(bridge, "complete") as last:
            self.assertEqual(workflow.execute(record["id"])["status"], "failed")
        complete.assert_not_called()
        last.assert_not_called()

    def test_consultation_needs_a_named_known_provider(self):
        with patch.object(providers, "registry", return_value={"route-a": route()}), \
             patch.object(bridge, "complete") as complete:
            for name in (None, "", "unknown"):
                with self.assertRaises(PermissionError):
                    providers.consult(route(), "prompt", NEEDED, provider_name=name)
        complete.assert_not_called()

    def test_lead_selection_is_unchanged(self):
        lead = {"route-a": {"enabled": True, "verified": True, "roles": ["lead"], "capabilities": ["review"]}}
        self.assertEqual(providers.rank(lead, "lead", ["review"]), ["route-a"])

    def test_owner_approval_still_covers_only_the_exact_assignment(self):
        task = self.approve(workflow.submit({"version": 1, "kind": "terminal", "goal": "Before",
                                             "actions": [{"type": "list", "path": "."}]}))
        saved = store.load(task["id"])
        saved["assignment"]["goal"] = "After"
        store.atomic_json(store.task_path(task["id"]), saved)
        with self.assertRaisesRegex(PermissionError, "changed after submission"):
            workflow.execute(task["id"])

    def test_protected_files_still_cannot_be_written_by_an_assignment(self):
        for path in ("scripts/swarm.py", "scripts/swarm_core/providers.py", "scripts/start-qwen.ps1"):
            with self.assertRaises(PermissionError):
                workflow.submit({"version": 1, "kind": "terminal", "goal": "Edit", "actions": [
                    {"type": "write", "path": path, "content": "x", "expected_sha256": None}]})


if __name__ == "__main__":
    unittest.main()

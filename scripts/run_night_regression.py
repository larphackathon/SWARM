"""Run the selected local functional regression checks from the revision 24 shift."""
from pathlib import Path
import sys
import unittest
import os
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
MODULES = ["test_python_benchmark", "test_local_qualification", "test_local_completion",
           "test_task_versions", "test_crash_recovery", "test_dashboard_restart",
           "test_engineering", "test_provider_health", "test_specialists", "test_candidate_formats", "test_morning_holdout",
           "test_opus_holdout"]
SELECTED = {
    "test_continuity.ContinuityTests": ["test_resume_keeps_failed_action_outstanding",
        "test_checkpoint_and_duplicate", "test_notes_do_not_replace_evidence", "test_handoff_budget_and_external_edit",
        "test_checkpoint_idempotent", "test_quota_thresholds", "test_quota_reset_and_scheduling",
        "test_unverified_estimates_do_not_block", "test_forecast_requires_comparable_data", "test_dashboard_never_infers"],
    "test_integrations.IntegrationTests": ["test_crash_rolls_back_uncommitted_checkpoint", "test_project_handoff_and_resume",
        "test_supervised_rollback_and_dependencies", "test_synthetic_quota_handoff_to_qualified_fallback",
        "test_bridge_accepts_only_structured_output"],
    "test_cloud_pilot.CloudPilotTests": ["test_failure_requires_new_assignment", "test_prepare_and_report_fixture_response",
        "test_identity_and_response_must_match"],
    "test_openrouter_pilot.OpenRouterPilotTests": ["test_reset_provenance_and_unknown"],
    "test_registry_discovery.RegistryDiscoveryTests": ["test_disabled_openrouter_candidate_is_discovered_without_qualification"],
    "test_audit.AuditTests": ["test_initialization_concurrent_submissions_are_unique",
        "test_existing_database_is_upgraded_without_losing_rows", "test_resume_uses_latest_hash_for_each_path",
        "test_stale_low_quota_stays_blocked_until_reset_or_replacement", "test_model_identity_is_never_inferred_from_requested_alias",
        "test_project_handoff_enforces_utf8_budget"],
    "test_runtime_audit.RuntimeAuditTests": ["test_cross_process_database_initialization"],
    "test_qualification_pipeline.QualificationPipelineTests": ["test_route_explanation_matches_selection",
        "test_complete_existing_evidence_and_persistence", "test_missing_identity_or_partial_benchmark_never_qualifies",
        "test_newer_failure_blocks_assessment", "test_unknown_provider_and_role_are_rejected",
        "test_openrouter_and_qwen_do_not_gain_qualification"],
    "test_swarm.SwarmTests": ["test_directory_listing", "test_boolean_version_rejected",
        "test_followup_requires_evidence_and_links_records", "test_routing_requires_capabilities",
        "test_failure_stops_following_actions", "test_recover_never_replays", "test_approved_execution_and_review",
        "test_cancel_never_executes", "test_qwen_brief_is_untrusted", "test_candidate_capability_is_not_verified",
        "test_auto_cloud_route_is_frozen_before_approval", "test_existing_file_requires_matching_hash"],
}

# These fixture tests replace a dummy environment value. Run them in a fresh
# process with no inherited provider credentials.
ISOLATED = ["test_openrouter_pilot.OpenRouterPilotTests.test_rate_limit_preserves_hint_without_retry",
            "test_openrouter_pilot.OpenRouterPilotTests.test_unavailable_and_transport_errors_do_not_retry",
            "test_openrouter_pilot.OpenRouterPilotTests.test_daily_quota_uses_official_request_counts"]

if __name__ == "__main__":
    names = MODULES + [f"{prefix}.{name}" for prefix, entries in SELECTED.items() for name in entries]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
    print(f"Ran {result.testsRun}; failures {len(result.failures)}; errors {len(result.errors)}; skipped {len(result.skipped)}")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "PATH", "TEMP", "TMP") if k in os.environ}
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT / "scripts"), str(ROOT / "tests")))
    isolated = subprocess.run([sys.executable, "-m", "unittest", "-v", *ISOLATED], cwd=ROOT, env=env)
    sys.exit(not result.wasSuccessful() or isolated.returncode != 0)

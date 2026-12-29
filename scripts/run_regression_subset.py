"""Run the explicitly selected local data, routing and continuity checks."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

CHECKS = [
    "test_specialists",
    "test_continuity",
    "test_provider_health",
    "test_engineering",
    "test_cloud_pilot",
    "test_candidate_formats",
    "test_openrouter_pilot",
    "test_registry_discovery",
    "test_qualification_pipeline",
    *("test_audit.AuditTests." + name for name in (
        "test_existing_database_is_upgraded_without_losing_rows",
        "test_initialization_concurrent_submissions_are_unique",
        "test_resume_uses_latest_hash_for_each_path",
        "test_project_handoff_enforces_utf8_budget",
        "test_model_identity_is_never_inferred_from_requested_alias",
        "test_stale_low_quota_stays_blocked_until_reset_or_replacement",
        "test_explicit_lead_cannot_bypass_quota_or_capabilities",
        "test_free_only_requires_observed_zero_cost_evidence",
    )),
    *("test_swarm.SwarmTests." + name for name in (
        "test_boolean_version_rejected",
        "test_directory_listing",
        "test_routing_requires_capabilities",
        "test_candidate_capability_is_not_verified",
        "test_followup_requires_evidence_and_links_records",
        "test_lead_output_is_validated_without_execution",
        "test_malformed_lead_response_fails_closed",
        "test_auto_cloud_route_is_frozen_before_approval",
    )),
    *("test_integrations.IntegrationTests." + name for name in (
        "test_bridge_accepts_only_structured_output",
        "test_free_only_rejects_paid_and_missing_routes",
        "test_openrouter_sends_zero_price_limits",
        "test_crash_rolls_back_uncommitted_checkpoint",
        "test_project_handoff_and_resume",
        "test_synthetic_quota_handoff_to_qualified_fallback",
    )),
    "test_runtime_audit.RuntimeAuditTests.test_cross_process_database_initialization",
]

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(CHECKS)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"Run {result.testsRun}, failures {len(result.failures)}, errors {len(result.errors)}, skipped {len(result.skipped)}")
    sys.exit(not result.wasSuccessful())

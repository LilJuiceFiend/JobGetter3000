"""Pass 8.0 audit contract only; these tests do not implement a submission gate."""
import json
from pathlib import Path

from applypilot.jobgetter_policy import weighted_score


def policy():
    return json.loads(
        (Path(__file__).resolve().parents[1] / "docs/pass-8.0-autonomy-policy.json").read_text()
    )


def test_approved_policy_and_nonactivation():
    spec = policy()
    assert spec["status"] == "audit_only"
    assert spec["unattended_submission_enabled"] is False
    assert spec["real_submission_authorized_by_this_plan"] is False
    approved = spec["approved"]
    assert approved["minimum_raw_fit_basis_points"] == 950
    assert approved["maximum_daily_applications"] == 50
    assert approved["minimum_remote_annual_salary"] == 110000
    assert approved["minimum_remote_contract_hourly"] == 60
    assert approved["minimum_remote_1099_hourly"] == 60
    assert approved["allow_undisclosed_compensation"] is False
    assert approved["prioritize_postings_under_24_hours"] is True
    assert approved["remote_geography"] == "all_US_locations"
    assert approved["max_reasonably_compensated_business_trips_per_year"] == 2


def test_geo_corrections_and_unapproved_thresholds():
    spec = policy()
    assert spec["approved"]["map_corrections"] == {
        "New England": "generally_eligible", "Long Island": "red",
        "dense NYC metro": "red", "Philadelphia": "red", "DC metro": "red",
        "Chicago": "yellow", "Detroit": "red",
    }
    rules = spec["approved"]["color_rules"]
    assert rules["white"] == "relocation_and_regular_onsite_permitted"
    assert rules["yellow"].endswith("no_driving")
    assert rules["red"] == rules["black"] == "no_relocation_or_regular_onsite"
    pending = spec["pending_approval"]
    assert pending["white_onsite_hourly_proposal"] == 65
    assert pending["yellow_onsite_hourly_proposal"] == 72
    assert all(value is None for key, value in pending.items() if key.endswith("_effective"))
    assert spec["source_map"]["corrections_take_precedence"] is True


def test_existing_weighted_score_loses_exact_provenance_when_rounded():
    # This documents the existing score API, not a production autonomy decision.
    rounded, precise = weighted_score(10, 9, 9, 10, 9)
    assert (rounded, precise) == (10, 9.5)
    rounded, precise = weighted_score(9, 10, 10, 10, 8)
    assert (rounded, precise) == (9, 9.45)
    assert weighted_score(10, 10, 10, 10, 10) == (10, 10.0)

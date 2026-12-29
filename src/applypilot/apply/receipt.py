"""Redacted observations of a native form submission.

This is evidence of the adapter's observation, not an independent ATS receipt
or a promise of exactly-once delivery. Never store page text, payloads, answers,
redirect URLs, cookies, screenshots or applicant identifiers here.
"""
import re
from datetime import UTC, datetime

from applypilot.materials_claims import canonical

VERSION = 1
KEYS = {"version", "route_key", "observed_at", "post_count", "post_status",
        "receipt_mode", "expected_location", "marker_sha256", "outcome"}
OUTCOMES = {"confirmed_heading", "unconfirmed", "interrupted"}


def observation(route, *, count, status, redirect, expected_location, marker, outcome):
    return {"version": VERSION, "route_key": route.key,
            "observed_at": datetime.now(UTC).isoformat(), "post_count": count,
            "post_status": status, "receipt_mode": "redirect_get" if redirect else "direct",
            "expected_location": expected_location, "marker_sha256": marker,
            "outcome": outcome}


def validated(value, route_key, target):
    """Validate shape, identity and positive-evidence invariants before persistence."""
    if not isinstance(value, dict) or set(value) != KEYS or type(value["version"]) is not int or value["version"] != VERSION:
        raise ValueError("Invalid receipt observation")
    if not route_key or value["route_key"] != route_key:
        raise ValueError("Receipt route differs from reservation")
    count, status, marker = value["post_count"], value["post_status"], value["marker_sha256"]
    if type(count) is not int or count not in (0, 1) or (status is not None and
            (type(status) is not int or not 100 <= status <= 599 or count != 1)):
        raise ValueError("Invalid receipt request evidence")
    if (value["receipt_mode"] not in ("direct", "redirect_get")
            or type(value["expected_location"]) is not bool
            or value["outcome"] not in OUTCOMES
            or (marker is not None and (not isinstance(marker, str) or not re.fullmatch(r"[a-f0-9]{64}", marker)))):
        raise ValueError("Invalid receipt confirmation evidence")
    try:
        if datetime.fromisoformat(value["observed_at"]).tzinfo is None:
            raise ValueError
    except (ValueError, TypeError):
        raise ValueError("Invalid receipt timestamp") from None
    positive = (count == 1 and status is not None and value["expected_location"]
                and marker is not None and ((value["receipt_mode"] == "direct" and 200 <= status < 300)
                                            or (value["receipt_mode"] == "redirect_get" and status in (302,303))))
    if value["outcome"] == "confirmed_heading" and not positive:
        raise ValueError("Incomplete positive receipt evidence")
    if (target == "submitted") != (value["outcome"] == "confirmed_heading"):
        raise ValueError("Receipt observation conflicts with ledger outcome")
    return canonical(value).decode()

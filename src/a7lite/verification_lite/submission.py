"""4.6.4 Submission Policy: explicit state machine for VERIFIED, PARTIAL, RETRY, and UNVERIFIED."""

VERIFIED = "VERIFIED"
PARTIAL = "PARTIAL"
RETRY = "RETRY"
UNVERIFIED = "UNVERIFIED"


def evaluate_submission(summary, has_patch, remaining_checks=0, coverage_gap=None):
    """Map current snapshot evidence and budget to one of the 4 submission states."""
    if not has_patch:
        return {
            "state": RETRY,
            "can_submit": False,
            "auto_submit": False,
            "action": "edit_source",
            "message": "No patch yet. Edit source before submitting.",
        }

    if summary["regressions"] > 0:
        return {
            "state": RETRY,
            "can_submit": False,
            "auto_submit": False,
            "action": "fix_patch",
            "message": "Patch introduced a regression on a previously passing check. Fix the regression before submitting.",
        }

    if summary["valid_failures"] > 0:
        return {
            "state": RETRY,
            "can_submit": False,
            "auto_submit": False,
            "action": "fix_patch",
            "message": "Valid check(s) still fail after the edit. Inspect failure diagnosis and repair the patch.",
        }

    if summary["issue_fixed"] >= 1 and summary["control_passed"] >= 1 and not coverage_gap:
        return {
            "state": VERIFIED,
            "can_submit": True,
            "auto_submit": True,
            "action": "submit",
            "message": "Verified: valid issue fix, control pass, zero regressions, and zero valid failures.",
        }

    if summary["issue_fixed"] >= 1:
        if remaining_checks <= 0:
            return {
                "state": UNVERIFIED,
                "can_submit": True,
                "auto_submit": False,
                "action": "finish",
                "message": "Issue check fixed but control/coverage verification could not finish before check limit.",
            }
        missing = coverage_gap or "Run one passing control check (without editing the fix) to rule out regressions."
        return {
            "state": PARTIAL,
            "can_submit": False,
            "auto_submit": False,
            "action": "add_control",
            "message": missing,
        }

    if remaining_checks <= 0:
        return {
            "state": UNVERIFIED,
            "can_submit": True,
            "auto_submit": False,
            "action": "finish",
            "message": "Budget exhausted before obtaining a verified issue fix.",
        }

    if summary["invalid_tests"] > 0:
        return {
            "state": RETRY,
            "can_submit": False,
            "auto_submit": False,
            "action": "fix_test",
            "message": "Previous check failed due to invalid test setup/invocation; write a valid issue probe or existing pytest target.",
        }

    return {
        "state": RETRY,
        "can_submit": False,
        "auto_submit": False,
        "action": "add_issue",
        "message": "Run an issue check demonstrating FAIL before edit and PASS after edit.",
    }

"""4.6.2 Differential Verification: pair classification and failure feedback compression."""
from a7lite.patch.diagnosis import CheckLog, parse as parse_log
from a7lite.verification_lite.qualification import qualify_execution

FIXED = "FIXED"
CONTROL_PASS = "CONTROL_PASS"
REGRESSION = "REGRESSION"
PATCH_FAILURE = "PATCH_FAILURE"
INVALID_TEST = "INVALID_TEST"
ENV_ERROR = "ENV_ERROR"
UNCERTAIN = "UNCERTAIN"


def error_signature(result, classification=""):
    """Build a compact deterministic fingerprint for deduplicating identical failures."""
    if not result:
        return f"{classification}:empty"
    parsed = parse_log(CheckLog(result.get("output") or "", result.get("returncode")))
    exc = ",".join(parsed.types[:2]) or str(result.get("returncode") or result.get("status", "unknown"))
    loc = ""
    if parsed.locations:
        top = parsed.locations[0]
        loc = f"{top.path}:{top.line}"
    msg = (parsed.failed[:1] or parsed.assertions[:1] or [""])[0].strip()[:120]
    return f"{classification}|{exc}|{loc}|{msg}"


def classify_pair(kind, body, role, before_result, after_result, preflight_error=None, *,
                  matched_before=False, matched_after=False):
    """Differentially classify pre-edit vs post-edit execution into 4.6 Lite verdict categories."""
    if preflight_error:
        return {
            "classification": INVALID_TEST,
            "valid": False,
            "signature": f"{INVALID_TEST}|preflight|{preflight_error}",
            "summary": f"Invalid check: {preflight_error}",
            "retry_action": "fix_test",
        }

    b_ok, b_cat, b_reason = qualify_execution(kind, body, before_result, role, before_result=None)
    a_ok, a_cat, a_reason = qualify_execution(kind, body, after_result, role, before_result=before_result)
    if matched_before and b_cat == INVALID_TEST:
        b_cat, b_reason = "VALID", None
    if matched_after and a_cat == INVALID_TEST:
        a_cat, a_reason = "VALID", None
    b_status = (before_result or {}).get("status", "unknown")
    a_status = (after_result or {}).get("status", "unknown")

    if a_cat == ENV_ERROR or (b_cat == ENV_ERROR and a_status != "pass"):
        reason = a_reason or b_reason or "Container execution failed"
        return {
            "classification": ENV_ERROR,
            "valid": False,
            "signature": error_signature(after_result or before_result, ENV_ERROR),
            "summary": f"Environment error: {reason}",
            "retry_action": "none",
        }

    if a_cat == INVALID_TEST or (b_cat == INVALID_TEST and not (b_status == "fail" and a_status == "pass")):
        reason = a_reason or b_reason or "Invalid test or harness error"
        return {
            "classification": INVALID_TEST,
            "valid": False,
            "signature": error_signature(after_result or before_result, INVALID_TEST),
            "summary": f"Invalid test (excluded from patch verdict): {reason}",
            "retry_action": "fix_test",
        }

    if b_status == "pass" and a_status == "fail":
        return {
            "classification": REGRESSION,
            "valid": True,
            "signature": error_signature(after_result, REGRESSION),
            "summary": "Regression: check passed before edit and failed after edit",
            "retry_action": "fix_patch",
        }
    if b_status == "fail" and a_status == "pass":
        cls = FIXED if role == "issue" else CONTROL_PASS
        return {
            "classification": cls,
            "valid": True,
            "signature": f"{cls}:pass",
            "summary": "Issue reproduced on base and fixed after edit" if cls == FIXED else "Control check passed",
            "retry_action": "none",
        }
    if b_status == "pass" and a_status == "pass":
        if role == "issue":
            return {
                "classification": INVALID_TEST,
                "valid": False,
                "signature": f"{INVALID_TEST}|issue_passed_on_base",
                "summary": "Invalid issue check: passed both before and after edit",
                "retry_action": "fix_test",
            }
        return {
            "classification": CONTROL_PASS,
            "valid": True,
            "signature": f"{CONTROL_PASS}:pass",
            "summary": "Control check passed before and after edit",
            "retry_action": "none",
        }
    if a_status == "fail":
        return {
            "classification": PATCH_FAILURE,
            "valid": True,
            "signature": error_signature(after_result, PATCH_FAILURE),
            "summary": "Patch failure: valid check still fails after edit",
            "retry_action": "fix_patch",
        }
    return {
        "classification": UNCERTAIN,
        "valid": True,
        "signature": f"{UNCERTAIN}|{b_status}|{a_status}",
        "summary": f"Uncertain outcome (base={b_status}, candidate={a_status})",
        "retry_action": "add_control",
    }


class FeedbackCompressor:
    """Compress repeated identical error outputs while leaving underlying evidence intact."""

    def __init__(self):
        self.counts = {}

    def annotate(self, verdict_info):
        cls = verdict_info["classification"]
        if cls not in {PATCH_FAILURE, REGRESSION, INVALID_TEST}:
            return None
        sig = verdict_info["signature"]
        count = self.counts.get(sig, 0) + 1
        self.counts[sig] = count
        if count > 1:
            return f"[repeated x{count}] {verdict_info['summary']} — change approach instead of repeating the same failing check."
        return None

"""Lightweight local verification and submission control (4.6 Lite)."""
from a7lite.verification_lite.differential import (
    CONTROL_PASS,
    ENV_ERROR,
    FIXED,
    FeedbackCompressor,
    INVALID_TEST,
    PATCH_FAILURE,
    REGRESSION,
    UNCERTAIN,
    classify_pair,
    error_signature,
)
from a7lite.verification_lite.evidence import EvidenceStore
from a7lite.verification_lite.qualification import (
    check_pytest_targets_exist,
    detect_probe_stages,
    parse_pytest_targets,
    preflight_check,
    qualify_execution,
)
from a7lite.verification_lite.submission import (
    PARTIAL,
    RETRY,
    UNVERIFIED,
    VERIFIED,
    evaluate_submission,
)

__all__ = [
    "CONTROL_PASS",
    "ENV_ERROR",
    "EvidenceStore",
    "FIXED",
    "FeedbackCompressor",
    "INVALID_TEST",
    "PARTIAL",
    "PATCH_FAILURE",
    "REGRESSION",
    "RETRY",
    "UNCERTAIN",
    "UNVERIFIED",
    "VERIFIED",
    "check_pytest_targets_exist",
    "classify_pair",
    "detect_probe_stages",
    "error_signature",
    "evaluate_submission",
    "parse_pytest_targets",
    "preflight_check",
    "qualify_execution",
]

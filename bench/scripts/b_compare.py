"""Post-hoc paired comparison. Only run after freezing predictions and independent official grades."""

import argparse
import math
import re
import tempfile
from pathlib import Path
from statistics import mean, median

import pyarrow.parquet as pq
from b42_scoring import csv_table, targets
from b42_sources import extract, read, sha, write
from b_seal import validate_review


def turns(folder: Path, arm: str):
    if arm == "SWE-agent":
        trajectory = read(next(folder.glob("*.traj")))
        for i, item in enumerate(trajectory["trajectory"], 1):
            yield i, item.get("action") or "", item.get("observation") or ""
        return
    messages = read(folder / "trajectory.json")["messages"]
    step = 0
    commands = []
    for msg in messages:
        if msg["role"] == "assistant":
            step += 1
            commands = [a.get("command", "") for a in msg.get("extra", {}).get("actions", [])]
        elif msg["role"] in {"tool", "user"} and commands and not msg.get("extra", {}).get("source"):
            yield step, commands.pop(0), msg.get("content") or ""


def first_evidence(events, files, functions) -> dict:
    """Report observable proxies only. Never count a prompt as the agent opening a file."""
    matchers = {f: re.compile(r"(?<![\w.-])" + re.escape(f) + r"(?![\w.-])") for f in files}
    names = [
        (path, re.compile(r"\bdef\s+" + re.escape(symbol.split(".")[-1]) + r"\s*\(")) for path, symbol, _ in functions
    ]
    file_turn, body_turn = None, None
    for step, command, observed in events:
        mentioned = {f for f, matcher in matchers.items() if matcher.search(command + "\n" + observed)}
        if file_turn is None and mentioned:
            file_turn = step
        if any(f in mentioned and pattern.search(observed) for f, pattern in names):
            body_turn = step
            break
    return {"file_turn": file_turn, "function_turn": body_turn, "function_eligible": bool(functions)}


def frozen(home: Path, groups: list[str], key: str, arm: str, scores: Path) -> tuple[Path, dict, dict]:
    grade = read(scores / key / arm / "grade.json")
    found = []
    for group in groups:
        folder = home / "runs" / "paid" / group / key / arm
        if (folder / "result.json").is_file():
            result = read(folder / "result.json")
            if not result["usage"].get("requests", {}).get("charged"):
                continue
            if result["group"] != group or result["instance_id"] != key or result["arm"] != arm:
                raise ValueError(f"Run metadata mismatch {folder}")
            if not (
                grade["patch_sha256"] == result["patch_sha256"] == sha(folder / "prediction.patch")
                and grade["base"] == result["revision"]
                and grade["image"] == result["pin"]["digest"]
                and grade.get("httpbin") == result["pin"].get("httpbin")
                and grade["instance_id"] == key
            ):
                raise ValueError(f"Grade binding mismatch {folder}")
            if grade["status"] not in {"resolved", "unresolved", "invalid", "empty"}:
                raise ValueError(f"Unevaluable run {folder}")
            found.append((folder, result, grade))
    if len(found) != 1:
        raise ValueError(f"Expected one metered result for {key} {arm}, found {len(found)}")
    return found[0]


def measure(result: dict, grade: dict) -> dict:
    b42, b46 = result.get("b42") or {}, result.get("b46") or {}
    c = result.get("c") or {}
    a = result.get("a") or {}
    options = c.get("feedback", {})
    control = c.get("checks", {}).get("a_control", {})
    if control and a.get("control", {}).get("check") != control["id"]:
        raise ValueError("The A test was not run with the selected control")
    if c and (c["submitted_sha256"] != result["patch_sha256"] or c["aligned"] != bool(result["patch_bytes"])):
        raise ValueError("The active C snapshot is not bound to the scored patch")
    validate_review(result)
    sources = [result["usage"], b46.get("probe_usage") or {}]
    counts = {
        k: sum(s.get(k, 0) for s in sources)
        for k in ("input_tokens", "cached_tokens", "output_tokens", "charged_usd", "held_usd")
    }
    calls = sum(s.get("requests", {}).get("charged", 0) for s in sources)
    return {
        "id": result["instance_id"],
        "arm": result["arm"],
        "run": result["group"],
        "outcome": grade["status"],
        "resolved": int(grade["status"] == "resolved"),
        "exit": result["exit"],
        "calls": calls,
        "steps": result.get("steps", result["calls"]),
        "seconds": result["elapsed"],
        **counts,
        "uncached_usd": (counts["input_tokens"] * 0.75 + counts["output_tokens"] * 4.5) / 1e6,
        "hint_tokens": b42.get("initial_tokens", 0),
        "updates": len(b42.get("updates", [])),
        "stalls": len(result.get("progress", [])),
        "checks": len(b46.get("reviews", [])),
        "visible_pass": int(b46.get("verification_status") == "pass"),
        "aligned": int(bool(c.get("aligned"))),
        "snapshots": c.get("snapshots", 0),
        "improved": int(bool(c.get("improved"))),
        "preserved": int(bool(c.get("preserved"))),
        "regressed": int(bool(c.get("regressed"))),
        "untested": int(bool(c.get("untested"))),
        "no_checks": int(bool(c) and not c.get("checks")),
        "preview_enabled": int(bool(options.get("preview"))),
        "separate_checks": int(bool(options.get("separate_checks"))),
        "review_shown": int(bool(b46.get("reviewed"))),
        "retried": int(bool(b46.get("retry"))),
        "restored": int(bool(b46.get("restored"))),
        "a_analyzed": int(bool(a)),
        "a_cue": int(bool(a.get("cue_shown"))),
        "a_selected": int(bool(a.get("control"))),
        "a_original_passed": int(bool(a.get("original_passed"))),
        "a_paired": int(control.get("original") == "PASSED" and control.get("current") in ("PASSED", "FAILED")),
        "a_corrected": int(bool(a.get("reviews") and a["reviews"][-1]["corrected"])),
        "patch_sha256": result["patch_sha256"],
        "base": result["revision"],
        "image": result["pin"]["digest"],
        "b": result["versions"]["b"],
        "c": result["versions"].get("c"),
        "a": result["versions"].get("a"),
        "swe": result.get("swe", {}).get("swe_commit"),
    }


def summarize(rows: list[dict], arms: list[str]) -> dict:
    summary = {}
    for arm in arms:
        selected = [r for r in rows if r["arm"] == arm]
        n = len(selected)
        spend = sum(r["charged_usd"] for r in selected)
        won = sum(r["resolved"] for r in selected)
        fields = {
            "n": n,
            "resolved": won,
            "rate": won / n,
            "usd": round(spend, 9),
            "usd_per_task": round(spend / n, 7),
            "usd_per_solution": round(spend / won, 6) if won else None,
            "empty": sum(r["outcome"] == "empty" for r in selected),
            "invalid": sum(r["outcome"] == "invalid" for r in selected),
            "visible_pass": sum(r["visible_pass"] for r in selected),
            "visible_false_positive": sum(r["visible_pass"] and not r["resolved"] for r in selected),
            "held_usd": round(sum(r["held_usd"] for r in selected), 9),
            "uncached_usd": round(sum(r["uncached_usd"] for r in selected), 9),
            "c_evidence": {
                k: sum(r[k] for r in selected)
                for k in ("aligned", "improved", "preserved", "regressed", "untested", "no_checks")
            },
            "improved_unsolved": sum(r["improved"] and not r["resolved"] for r in selected),
            "joint": {
                k: sum(r[k] for r in selected)
                for k in (
                    "preview_enabled",
                    "separate_checks",
                    "review_shown",
                    "retried",
                    "restored",
                    "a_analyzed",
                    "a_cue",
                    "a_selected",
                    "a_original_passed",
                    "a_paired",
                    "a_corrected",
                )
            },
        }
        fields.update(
            {
                "mean_" + k: round(mean(r[k] for r in selected), 7 if "usd" in k else 2)
                for k in (
                    "calls",
                    "steps",
                    "input_tokens",
                    "cached_tokens",
                    "output_tokens",
                    "uncached_usd",
                    "hint_tokens",
                    "updates",
                    "stalls",
                    "snapshots",
                    "seconds",
                )
            }
        )
        for k in ("file_turn", "function_turn"):
            times = [r[k] for r in selected if r.get(k) is not None]
            fields[k] = {
                "eligible": n if k == "file_turn" else sum(r.get("function_eligible", False) for r in selected),
                "observed": len(times),
                "median_if_observed": median(times) if times else None,
            }
        against = {}
        for reference in arms:
            if reference == arm:
                continue
            other = {r["id"]: r for r in rows if r["arm"] == reference}
            wins = sum(r["resolved"] > other[r["id"]]["resolved"] for r in selected)
            losses = sum(r["resolved"] < other[r["id"]]["resolved"] for r in selected)
            changed = wins + losses
            tail = sum(math.comb(changed, i) for i in range(min(wins, losses) + 1)) / (2**changed)
            against[reference] = {
                "wins": wins,
                "losses": losses,
                "ties": n - changed,
                "exact_two_sided_p": min(1, 2 * tail),
                "relative_cost": round(spend / sum(r["charged_usd"] for r in other.values()), 4),
            }
        summary[arm] = fields | {"against": against}
    return summary


def calibrated(report: dict, keys: list[str], key: str, grade: dict) -> None:
    waves = [report["primary"], report["extension"]]
    if keys not in [*waves, waves[0] + waves[1]]:
        raise ValueError("Expected a complete preselected wave")
    control = report["controls"][key]
    if not control["eligible"] or any(
        grade.get(k) != control.get(k) for k in ("instance_id", "base", "image", "script_sha256", "httpbin")
    ):
        raise ValueError(f"Uncalibrated grade on {key}")


def score_root(folders: list[Path], key: str, arm: str) -> Path:
    matches = [folder for folder in folders if (folder / key / arm / "grade.json").is_file()]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one grade for {key} {arm}, found {len(matches)}")
    return matches[0]


def split_extension(report: dict, previous: dict) -> dict:
    """Preserve all old cases and controls, then expose only the newly calibrated suffix as a separate wave."""
    prior = previous["primary"] + previous["extension"]
    keys = report["primary"] + report["extension"]
    if (
        not prior
        or len(keys) <= len(prior)
        or keys[: len(prior)] != prior
        or len(set(keys)) != len(keys)
        or any(report["controls"].get(k) != v for k, v in previous["controls"].items())
        or set(prior) != {k for k, v in previous["controls"].items() if v["eligible"]}
        or set(keys) != {k for k, v in report["controls"].items() if v["eligible"]}
        or set(keys[len(prior) :]).intersection(previous["controls"])
    ):
        raise ValueError("Extension changed a previous control or did not append a complete new cohort")
    return report | {"primary": prior, "extension": keys[len(prior) :]}


def compare(
    home: Path,
    groups: list[str],
    scores: Path,
    out: Path,
    arms: list[str],
    keys: list[str],
    data: Path | None,
    labels: Path | None,
    controls: Path | None = None,
    extra_scores: list[Path] | None = None,
    prior_controls: Path | None = None,
):
    if not arms or len(set(arms)) != len(arms) or not keys or len(set(keys)) != len(keys):
        raise ValueError("Expected unique arms and instances")
    folders = [scores, *(extra_scores or [])]
    cohort = {(key, arm): frozen(home, groups, key, arm, score_root(folders, key, arm)) for key in keys for arm in arms}
    eligibility = read(controls) if controls else None
    if prior_controls:
        if eligibility is None:
            raise ValueError("Prior controls require the complete new controls")
        eligibility = split_extension(eligibility, read(prior_controls))
    out.mkdir(exist_ok=True, parents=True)
    refs = tasks = {}
    if labels:
        refs = {
            r["instance_id"]: r
            for r in pq.read_table(
                labels, filters=[("instance_id", "in", keys)], columns=["instance_id", "patch", "base_commit"]
            ).to_pylist()
        }
        tasks = {t["instance_id"]: t for t in read(data / "tasks.json")}
    rows = []
    for key in keys:
        bindings = set()
        if labels:
            task, ref = tasks[key], refs[key]
            if task["base_commit"] != ref["base_commit"]:
                raise ValueError("Wrong reference revision")
            source = data / "archives" / (task["base_commit"] + ".tar.gz")
            if sha(source) != task["sha256"]:
                raise ValueError("Wrong source archive")
            with tempfile.TemporaryDirectory(dir=out) as tmp:
                extract(source, task["base_commit"], Path(tmp))
                files, functions, _ = targets(Path(tmp), ref["patch"])
        for arm in arms:
            folder, result, grade = cohort[key, arm]
            if eligibility is not None:
                calibrated(eligibility, keys, key, grade)
            bindings.add(
                tuple(
                    result[k]
                    for k in (
                        "issue_sha256",
                        "model",
                        "seed",
                        "temperature",
                        "revision",
                        "step_limit",
                        "wall_seconds",
                        "arm_usd",
                        "split",
                    )
                )
                + (result["pin"]["digest"], result["pin"].get("httpbin"), grade["script_sha256"])
            )
            row = measure(result, grade)
            if labels:
                if result["revision"] != ref["base_commit"]:
                    raise ValueError("Wrong run revision")
                row.update(first_evidence(turns(folder, arm), files, functions))
            rows.append(row)
        if len(bindings) != 1:
            raise ValueError(f"Unmatched settings for {key}")
    report = summarize(rows, arms)
    csv_table(out / "paired.csv", rows)
    write(out / "summary.json", report)
    for name, r in report.items():
        print(
            name,
            r["resolved"],
            "/",
            r["n"],
            r["usd"],
            r["mean_calls"],
            "calls",
            r["empty"],
            "empty",
            r["against"].get("mini", {}),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("home", "scores", "out"):
        parser.add_argument(name, type=Path)
    for name in ("groups", "arms", "keys"):
        parser.add_argument("--" + name, nargs="+", required=True)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--controls", type=Path, help="Frozen b_calibration report for complete evaluation waves")
    parser.add_argument(
        "--extra-scores", type=Path, nargs="+", help="Additional disjoint directories of verified grades"
    )
    parser.add_argument("--prior-controls", type=Path, help="Bind an extended cohort to all of its previous controls")
    args = parser.parse_args()
    if bool(args.labels) != bool(args.data):
        parser.error("Pair --labels with --data for post-hoc evidence timing")
    compare(**vars(args))

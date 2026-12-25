"""Paired mini-SWE-agent comparison. Read only local logs; no model or Docker."""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.deepseek import fee

PLAIN = "mini-swe-agent"
ENHANCED = "mini-swe-agent+hybrid-v2"
HEADER = "\n\nOptional navigation hints (verify against the source):\n"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


def folder(name):
    if not re.fullmatch(r"\d{8}-\d{6}-\d{6}-mini", name):
        raise ValueError("Expected the mini run folder name")
    path = (ROOT/"runs"/name).resolve()
    if path.parent != (ROOT/"runs").resolve():
        raise ValueError("Unexpected run path")
    return path


def compatible(base, new):
    if base.get("isolation") != new.get("isolation"):
        raise ValueError("Different Git isolation policies. Run a fresh plain mini baseline first.")
    if base["variant"] != PLAIN or new["variant"] != ENHANCED:
        raise ValueError("Expected plain mini vs mini + Hybrid V2")
    if not base["ids"] or len(set(base["ids"])) != len(base["ids"]) or base["ids"] != new["ids"]:
        raise ValueError("Task IDs or order differ. Use the same tasks as the baseline.")
    if base["step_limit"] != new["step_limit"]:
        raise ValueError("Step limit differs from baseline")
    for k in ("model", "api_profile", "api_base", "pricing", "seconds", "max_output",
              "per_issue_cny", "batch_cny", "peak", "off_peak"):
        if base["config"].get(k) != new["config"].get(k):
            raise ValueError("Baseline config mismatch: " + k)


def check_task(base, task, specs, version):
    dest = base/task["instance_id"]
    if read(dest/"task.json") != task:
        raise ValueError("Issue, image or source tree differs from baseline: " + dest.name)
    info = read(dest/"trajectory.json")["info"]
    old = info["config"]["agent"]
    if info["mini_version"] != version or any(old[k] != specs[k] for k in ("system_template", "instance_template")):
        raise ValueError("mini version or template differs from the baseline")


def collect(run, cfg):
    summary = read(run/"summary.json")["results"]
    predictions = records(run/"predictions.jsonl")
    if any([r["instance_id"] for r in seq] != cfg["ids"] for seq in (summary, predictions)):
        raise ValueError("Incomplete or mismatched run: " + run.name)
    grades = {}
    for path in (run/"logs").rglob("report.json"):
        for name, g in read(path).items():
            if name in grades:
                raise ValueError("Duplicate harness grade: " + name)
            grades[name] = g
    data = {}
    for s,p in zip(summary, predictions, strict=True):
        name = s["instance_id"]
        dest = run/name
        patch = p["model_patch"].encode()
        if hashlib.sha256(patch).hexdigest() != s["sha256"] or patch != (dest/"final.diff").read_bytes():
            raise ValueError("Patch mismatch: " + name)
        grade = grades.get(name, {})
        if not patch.strip():
            solved = False
        elif grade.get("infra_failure") or not isinstance(grade.get("resolved"), bool):
            raise ValueError("Missing grade or infrastructure failure: " + name + ". Check the grade logs.")
        else:
            solved = grade["resolved"]
        log = records(dest/"events.jsonl")
        events = [e for e in log if e["event"] == "usage"]
        failed = [e for e in log if e["event"] == "api_attempt_failed"]
        if not events or len(events) + len(failed) != s["calls"]:
            raise ValueError("Incomplete usage log: " + name)
        if failed and {e.get("call") for e in events + failed} != set(range(1, s["calls"] + 1)):
            raise ValueError("Invalid request sequence: " + name)
        price = cfg["config"]
        normalized = sum(fee(e["usage"], price["peak"]) for e in events)
        actual = sum(fee(e["usage"], price[e["period"]]) for e in events)
        if not math.isclose(actual,s["estimated_cny"],abs_tol=1e-6):
            raise ValueError("Estimated cost does not match usage: " + name)
        data[name] = dict(solved=int(solved), calls=s["calls"], seconds=s.get("seconds", 0),
                          tool_calls=s.get("tool_calls", 0), uncertain_fee=sum(
            e.get("reserved_cny", 0) for e in failed), tokens=sum(
            e["usage"]["prompt_tokens"]+e["usage"]["completion_tokens"] for e in events),
            models=sorted({e["model"] for e in events}), normalized=normalized, estimated=actual)
    return data


def compare(base, run):
    old, new = [read(p/"settings.json") for p in (base,run)]
    compatible(old,new)
    if new.get("baseline") and new["baseline"] != base.name:
        raise ValueError("This run was paired with a different baseline")
    left,right = collect(base,old),collect(run,new)
    for name in old["ids"]:
        a,b = base/name,run/name
        if read(a/"task.json") != read(b/"task.json") or left[name]["models"] != right[name]["models"]:
            raise ValueError("Checkout or provider model mismatch: " + name)
        original, enhanced = (read(p/"trajectory.json") for p in (a,b))
        for field in ("step_limit","cost_limit","wall_time_limit_seconds","max_consecutive_format_errors"):
            if original["info"]["config"]["agent"][field] != enhanced["info"]["config"]["agent"][field]:
                raise ValueError("Agent budget mismatch: "+field)
        if original["info"]["mini_version"] != enhanced["info"]["mini_version"]:
            raise ValueError("mini versions differ")
        hint = read(b/"navigation.json")["text"]
        for i in (0,1):
            expected = original["messages"][i]["content"]
            if i == 1 and hint:
                expected = expected.replace("</pr_description>", "</pr_description>"+HEADER+hint, 1)
            if expected != enhanced["messages"][i]["content"]:
                raise ValueError("Unexpected initial prompt change: " + name)
    def totals(rows):
        return {k:sum(r[k] for r in rows.values()) for k in ("solved","calls","tokens","normalized","estimated")}
    x,y = totals(left),totals(right)
    delta = y["normalized"]-x["normalized"]
    goal = y["solved"] > x["solved"] and delta <= 1e-9
    lines = ["# mini 与 mini + Hybrid V2", "",
             "本批达到目标。" if goal else "本批未达到目标。",
             f"按统一费率比较，解题数变化 {y['solved']-x['solved']:+d}，总费用变化 ¥{delta:+.6f}。", "",
             "|版本|官方通过|模型请求|总 Token|分时估算（元）|统一费率（元）|",
             "|---|---:|---:|---:|---:|---:|"]
    for label,v in (("mini",x),("mini + Hybrid V2",y)):
        lines.append(f"|{label}|{v['solved']}/{len(left)}|{v['calls']}|{v['tokens']}|{v['estimated']:.6f}|{v['normalized']:.6f}|")
    lines.extend(["","|题目|mini|加 V2|请求数变化|统一费率变化（元）|","|---|---|---|---:|---:|"])
    for name in left:
        a,b = left[name],right[name]
        lines.append(f"|{name}|{['未解','通过'][a['solved']]}|{['未解','通过'][b['solved']]}|"
                     f"{b['calls']-a['calls']:+d}|{b['normalized']-a['normalized']:+.6f}|")
    lines += ["",f"基线 \x60{base.name}\x60，增强版 \x60{run.name}\x60。",
              "目标为同题通过数增加且统一费率总额不增加。两组均按实验配置的高峰单价和各自实际缓存命中重算，"
              "分时估算另列。两列均为模型用量估算，不含本地计算，实际账单以平台为准。空补丁计未解。"]
    text = "\n".join(lines)+"\n"
    (run/"mini-comparison.md").write_text(text,encoding="utf8")
    return text


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--baseline")
    args=parser.parse_args()
    run=folder(args.run)
    baseline=args.baseline or read(run/"settings.json").get("baseline")
    if not baseline:
        parser.error("Supply --baseline with a graded mini run")
    print(compare(folder(baseline),run))

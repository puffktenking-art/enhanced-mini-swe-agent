"""Compare two matched graded runs. Zero API/Docker."""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from mini_pair import collect, read


def run_dir(name):
    path = (ROOT / "runs" / name).resolve()
    if path.parent != (ROOT / "runs").resolve() or not path.is_dir():
        raise ValueError("Invalid run folder: " + name)
    return path


def arm_name(settings):
    enabled = set(settings.get("enabled", ()))
    if settings.get("profile") == "mini":
        return settings.get("variant", "Mini")
    if "control_select" in enabled:
        return "P22Control"
    if "balance" in enabled:
        return "P22Balance"
    if "lean" in enabled:
        return "P22Lean"
    if "adaptive_verify" in enabled:
        return "Algo+L1 Adaptive"
    if "l1" in enabled:
        return "Algo+L1"
    if "algo" in enabled:
        return "Algo"
    if "a_lite" in enabled:
        return "P2.2-A"
    return settings.get("variant", "A7-Lite")


def compare(baseline_run, candidate_run):
    base = run_dir(baseline_run)
    run = run_dir(candidate_run)
    old, new = read(base / "settings.json"), read(run / "settings.json")
    if old.get("dataset_split", "dev") != new.get("dataset_split", "dev"):
        raise ValueError("Dataset splits differ")
    if old.get("isolation") != new.get("isolation"):
        raise ValueError("Different Git isolation policies")
    if not old["ids"] or old["ids"] != new["ids"]:
        raise ValueError("Task IDs or order differ between runs")
    for setting in ("model", "api_profile", "api_base", "peak", "off_peak", "seconds", "max_output",
                    "per_issue_cny", "batch_cny"):
        if old["config"].get(setting) != new["config"].get(setting):
            raise ValueError(f"Baseline and candidate differ in {setting}")
    def request_limit(settings):
        return settings.get("step_limit", settings["config"].get("max_steps"))

    if request_limit(old) != request_limit(new):
        raise ValueError("Baseline and candidate differ in model request limit")
    left_name, right_name = arm_name(old), arm_name(new)

    left, right = collect(base, old), collect(run, new)
    for tid in old["ids"]:
        if read(base / tid / "task.json") != read(run / tid / "task.json"):
            raise ValueError("Task checkout differs: " + tid)

    def totals(rows):
        keys = ("solved", "calls", "tokens", "normalized", "estimated", "seconds", "tool_calls")
        return {key: sum(row[key] for row in rows.values()) for key in keys}

    x, y = totals(left), totals(right)
    n = len(old["ids"])
    delta_solved = y["solved"] - x["solved"]
    delta_cost = y["normalized"] - x["normalized"]
    wins = sum(right[tid]["solved"] > left[tid]["solved"] for tid in old["ids"])
    losses = sum(left[tid]["solved"] > right[tid]["solved"] for tid in old["ids"])
    lines = [
        f"# {left_name} vs {right_name} ({n} {new.get('dataset_split', 'dev').capitalize()} tasks · {new['config']['model']})",
        "",
        f"解决数变化 `{delta_solved:+d}`（{x['solved']}/{n} -> {y['solved']}/{n}），"
        f"请求变化 `{y['calls'] - x['calls']:+d}`，统一高峰估算费用变化 `¥{delta_cost:+.6f}`。",
        f"候选组独解 {wins} 题，基线组独解 {losses} 题。",
        "",
        "|组别|官方通过|模型请求|工具调用|耗时（秒）|总 Token|分时估算（元）|统一费率（元）|每解一题（元）|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, path, row in ((left_name, base, x), (right_name, run, y)):
        solved, normalized = row["solved"], row["normalized"]
        per_solved = f"{normalized / solved:.6f}" if solved else "—"
        lines.append(f"|{label} ({path.name})|{solved}/{n}|{row['calls']}|{row['tool_calls']}|"
                     f"{row['seconds']:.1f}|{row['tokens']:,}|{row['estimated']:.6f}|{normalized:.6f}|{per_solved}|")
    lines.extend(["", f"|题目|{left_name}|{right_name}|请求变化|统一费率变化（元）|", "|---|---|---|---:|---:|"])
    for tid in old["ids"]:
        a, b = left[tid], right[tid]
        lines.append(
            f"|{tid}|{'通过' if a['solved'] else '未解'}|{'通过' if b['solved'] else '未解'}|"
            f"{b['calls'] - a['calls']:+d}|{b['normalized'] - a['normalized']:+.6f}|"
        )
    lines += [
        "",
        "两轮均为离线独立 SWE-bench 判分；`统一费率` 按配置的 peak 单价估算，实际账单以代理/平台结算为准。",
    ]
    for label, rows in ((left_name, left), (right_name, right)):
        unknown = sum(r["uncertain_fee"] for r in rows.values())
        if unknown:
            lines.append(f"{label} 另有扣费未知的失败请求，预算预留 ¥{unknown:.6f}。")
    text = "\n".join(lines) + "\n"
    (run / "dev-comparison.md").write_text(text, encoding="utf-8")
    if "adaptive_verify" in new.get("enabled", ()):
        (run / f"comparison-vs-{base.name}.md").write_text(text, encoding="utf-8")
    print(text)
    return text


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run", help="graded agent run folder name under runs/")
    p.add_argument("--baseline", required=True, help="graded baseline run folder name under runs/")
    args = p.parse_args()
    compare(args.baseline, args.run)


if __name__ == "__main__":
    main()

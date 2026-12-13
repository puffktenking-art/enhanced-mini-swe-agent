"""Read only local, completed reports and stored evidence. No model, container or script execution."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from a7lite.evidence import select_frontier
from a7lite.issue.quality import packages
from a7lite.navigation.context import Navigation
from a7lite.retrieval import Index
from a7lite.verification import Checks, verdict
from a7lite.workspace import digest, load_task

DATA = ROOT.parent / "benchmark-dev"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


class Frozen:
    """Historical patches only. Never apply a patch or run code from a trace."""
    def __init__(self, path, events):
        self.active = "base"
        self.history = {"base": ""}
        for e in events:
            if e["event"] == "snapshot":
                key = e["version"]
                if key != "base" and not (key.startswith("v") and key[1:].isdigit()):
                    raise ValueError("Invalid snapshot name")
                patch = (path / (key + ".diff")).read_bytes().decode()
                if digest(patch) != e["sha"]:
                    raise ValueError("Changed snapshot: " + key)
                self.history[key] = patch
                self.active = key

    def restore(self, version):
        self.active = version

    def diff(self):
        return self.history[self.active]


def replay(path, events, allowed):
    ws = Frozen(path, events)
    records = {(e["sha"], e["kind"], e["body"]): e for e in events if e["event"] == "check"}
    missing = set()
    def lookup(task, patch, kind, body, seconds):
        key = (digest(patch), kind, body)
        if key not in records:
            missing.add(key)
            return {"status": "unknown"}
        return {k: records[key].get(k) for k in ("status", "output", "returncode")}

    checks = Checks({}, 10000, time.monotonic()+120, lambda *a, **k: None, runner=lookup,
                    validate_probes=True, qualify_evidence=True, require_coverage=True,
                    allowed_packages=allowed)
    # Reconstruct check roles from tools, never from the grader. Replay only observed SHA/input pairs.
    seen = set()
    for e in events:
        if e.get("tool") != "check" or e["event"] != "tool":
            continue
        arg = json.loads(e["args"])
        key = arg.get("kind"), arg.get("body")
        if key in seen or (digest(""), *key) not in records:
            continue
        seen.add(key)
        try:
            checks.run("", **arg)
        except ValueError:
            continue
    for patch in ws.history.values():
        for kind, body in checks.specs:
            if (digest(patch), kind, body) in records:
                checks.observe(patch, kind, body)
    assert not missing
    version, _ = select_frontier(ws, checks, verdict, use_frontier=True)
    return version, checks.status(ws.diff()), bool(checks.gap(ws.diff()))


def ranking():
    targets = read(DATA / "function-targets.json")
    report = ["## 本地定位复核", "", "名次按路径和符号核对，标注指定行时同时核对行号。"
              "新增方法题允许类内命中，模块级题允许标注的模块或函数。只在评分阶段读取参考目标。",
              "", "|Dev 题目|V0 名次|V1 名次|V1 首个相关文件名次|V1 前三项|",
              "|---|---:|---:|---:|---|"]
    counts = Counter()
    allowed = {}
    for name, info in sorted(targets.items()):
        task, files = load_task(DATA, name)
        allowed[name] = packages(files)
        query = task["problem_statement"]
        def match(h):
            return any(t["path"] == h["path"] and
                       (h["symbol"] == t["symbol"] or h["symbol"].startswith(t["symbol"] + ".")) and
                       ("line" not in t or h["start"] <= t["line"] <= h["end"]) for t in info["targets"])

        def rank(rows):
            return next((i for i, h in enumerate(rows, 1) if match(h)), None)

        before = rank(Index(files).find(query, k=10000))
        rows = Navigation(files).find(query, k=10000)
        after = rank(rows)
        first = next((i for i, h in enumerate(rows, 1) if h["path"] in
                      {t["path"] for t in info["targets"]}), None)
        for key, value in [("V0", before), ("V1", after)]:
            for k in (1, 3, 8):
                counts[key, k] += int(value is not None and value <= k)
        names = ", ".join(h["symbol"] for h in rows[:3])
        report.append(f"|{name}|{before or '—'}|{after or '—'}|{first or '—'}|{names.replace('<module>', 'module')}|")
    for arm in ("V0", "V1"):
        report.extend(["", arm + "   " + "，".join(f"Top {k} 命中 {counts[arm, k]}/{len(targets)}" for k in (1,3,8))])
    return report, allowed


def main():
    ranks, allowed = ranking()
    rows = ["# A7-Lite 既有实验核查", "", "费用为各轮的人民币估算。检查上限按容器执行次数统计，mini 使用独立执行器。"
            "各轮有重复题目，合计次数不代表独立样本数。", "",
            "|运行目录|分组|检查上限|官方解出|模型请求|Token|费用|每解一题|",
            "|---|---|---:|---:|---:|---:|---:|---:|"]
    detail = ["## 已有快照与检查结果回放", "",
              "只在原有快照上使用真实记录的同输入检查。缺失结果视为未知。原官方判分仅适用于原提交，"
              "回放不模拟修改建议之后的模型行为，不推断替代补丁能否通过。mini 无配对快照。",
              "", "|时间|任务|旧自检|旧官方|原选择|按当前 Full 规则|回放自检|覆盖警告|",
              "|---|---|---|---|---|---|---|---|"]
    for folder in sorted((ROOT/"runs").iterdir()):
        if not all((folder/file).is_file() for file in ("settings.json","summary.json","predictions.jsonl","report.md")):
            continue
        cfg = read(folder/"settings.json")
        results = read(folder/"summary.json")["results"]
        predictions = {r["instance_id"]: r["model_patch"] for r in lines(folder/"predictions.jsonl")}
        grades = {}
        for f in (folder/"logs").rglob("report.json"):
            grades.update(read(f))
        if any(p and name not in grades for name, p in predictions.items()):
            continue
        arm = cfg.get("variant", "v0")
        solved = 0
        for r in results:
            name = r["instance_id"]
            path = folder/name
            patch = (path/"final.diff").read_bytes()
            if patch != predictions[name].encode() or hashlib.sha256(patch).hexdigest() != r["sha256"]:
                raise ValueError("Mismatch for " + str(path))
            ok = grades.get(name, {}).get("resolved", False)
            solved += int(ok)
            if cfg["profile"] != "full" or name not in allowed:
                continue
            version, status, gap = replay(path, lines(path/"events.jsonl"), allowed[name])
            detail.append(f"|{folder.name[9:15]}|{name}|{r['verification']}|{'通过' if ok else '未解'}|"
                          f"{r['selected']}|{version}|{status}|{'有' if gap else '—'}|")
        cap = cfg["config"]["max_checks"] if cfg["profile"] != "mini" else "—"
        total = sum(r["estimated_cny"] for r in results)
        unit = f"{total/solved:.5f}" if solved else "—"
        rows.append(f"|[{folder.name}](../runs/{folder.name}/report.md)|{arm}|{cap}|{solved}/{len(cfg['ids'])}|"
                    f"{sum(r['calls'] for r in results)}|{sum(r['tokens'] for r in results):,}|{total:.5f}|{unit}|")
    dest = ROOT/"reports"/"offline-audit.md"
    dest.parent.mkdir(exist_ok=True)
    dest.write_text("\n".join(rows + [""] + ranks + [""] + detail) + "\n", encoding="utf-8")
    print(dest)


if __name__ == "__main__":
    main()

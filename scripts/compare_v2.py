"""Offline, paired comparison. Score saved predictions only after all rankings finish."""
import argparse
import hashlib
import json
import re
import time
from concurrent.futures import ProcessPoolExecutor
from statistics import mean

from compare_navigation import HOME, ROOT, OLD, archive, encoder, expected, load_task, original, read
from a7lite.navigation.context import Navigation
from a7lite.navigation.hybrid import fuse, render, key
from a7lite.navigation.hybrid_v2 import rerank

SECOND = HOME / "bench/runs/b42-v3-test30"
ARMS = ("V1", "Lite", "Hybrid", "Hybrid V2")
FIELDS = ("instance_id", "base_commit", "problem_statement", "repo")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(split):
    dev = split == "dev"
    tasks = [json.loads(s) for s in (HOME/"bench/data"/("swe-bench-lite-dev.jsonl" if dev else
             "swe-bench-lite-test.jsonl")).read_text(encoding="utf-8-sig").splitlines()]
    first = read(OLD/"test30.json")
    second = read(SECOND/"test30.json")
    for field in ("instance_id", "base_commit"):
        assert not {r[field] for r in first} & {r[field] for r in second}
    subset = {"first30": first, "second30": second}
    if not dev:
        chosen = {r["instance_id"]: r for r in subset[split]}
        tasks = [r for r in tasks if r["instance_id"] in chosen]
        assert all(all(t[k] == chosen[t["instance_id"]][k] for k in FIELDS) for t in tasks)
    assert len(tasks) == len({t["instance_id"] for t in tasks}) == (23 if dev else 30)
    return tasks


def sources(task):
    if task["part"] == "dev10":
        local, files = load_task(HOME/"benchmark-dev", task["instance_id"])
        assert all(local[k] == task[k] for k in FIELDS)
        return files
    return archive(task["base_commit"])


def predict(task):
    # No labels, trajectory, tests or previous outcomes enter the retrieval interface.
    assert set(task) == set(FIELDS) | {"part"}
    index = Navigation(sources(task))
    issue = task["problem_statement"]
    start = time.perf_counter()
    lite = index.find(issue, k=32)
    _, brief = index.format_initial(issue, True, lite[:3])
    hybrid = fuse(index, issue, lite, k=32)
    before = time.perf_counter()
    hits, supplemental, prompt = rerank(index, issue, lite, hybrid)
    return dict(issue=task["instance_id"], repo=task["repo"], revision=task["base_commit"],
                rerank_seconds=round(time.perf_counter()-before, 4),
                shared_seconds=round(before-start, 4),
                Lite=dict(hits=lite[:8], text=brief), Hybrid=dict(hits=hybrid[:8], text=render(hybrid)),
                **{"Hybrid V2": dict(hits=hits, supplemental=supplemental, text=prompt)})


def score(row, task, patch, enc):
    rev, name = task["base_commit"], task["instance_id"]
    if task["part"] == "second30":
        old = read(SECOND/"test30/details"/(name+".json"))
        assert old["base_commit"] == rev and old["instance_id"] == name
        assert digest(HOME/"cache/b42-repos"/(rev+".tar.gz")) == old["archive_sha256"]
        v1 = old["methods"]["V1"]
        hits = [dict(path=h["path"], symbol=h["symbol"], start=h["start_line"]) for h in v1["hits"]]
        tokens = v1["tokens"]
    else:
        hits, tokens = original(task["part"], name, rev, enc)
    row["V1"] = dict(hits=hits, tokens=tokens)
    gold = expected(sources(task), patch)
    row["targets"] = gold
    paths = {g[0] for g in gold}
    for arm in ARMS:
        d = row[arm]
        d["rank"] = next((i for i,h in enumerate(d["hits"],1) if key(h) in gold), None)
        d["file_rank"] = next((i for i,h in enumerate(d["hits"],1) if h["path"] in paths), None)
        if arm == "V1":
            continue
        d["tokens"] = len(enc.encode_ordinary(d["text"]))
        d["visible"] = any(re.search(re.escape(p)+":"+str(i)+r"(?:-\d+)? "+re.escape(s)+r"(?=\s|$)",
                                     d["text"]) for p,s,i in gold)
        if arm == "Hybrid V2":
            shown = d["hits"][:3] + d["supplemental"]
            assert len({key(h) for h in shown}) == len(shown) <= 5
            assert d["visible"] == any(key(h) in gold for h in shown)
    return row


def report(rows, split, signature):
    valid = [r for r in rows if r["targets"]]
    n = len(valid)
    lines = [f"# 4.2 Hybrid V2 · {split}", "",
             f"共 {len(rows)} 道题，涉及 {len(set(r['repo'] for r in rows))} 个仓库。{n} 道可按已有函数评分。"
             "路径、限定名和起始行匹配任一参考改动函数即算命中。其余题只计入长度和耗时。"
             "首轮可见统计导航正文中的明确地址，含补充项。V1 历史完整源码不按短地址计分。"
             "Token 以离线 o200k_base 估算。没有调用模型或判定补丁。", "",
             "|版本|函数 Top 1|Top 3|Top 8|首轮可见|文件 Top 3|MRR@3|平均 Token|",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for arm in ARMS:
        ranks = [r[arm]["rank"] or 99 for r in valid]
        counts = [f"{sum(i<=k for i in ranks)}/{n}" for k in (1,3,8)]
        visible = "—" if arm == "V1" else f"{sum(r[arm]['visible'] for r in valid)}/{n}"
        files = sum((r[arm]["file_rank"] or 99)<=3 for r in valid)
        mrr = mean(1/i if i <= 3 else 0 for i in ranks)
        length = mean(r[arm]["tokens"] for r in rows)
        lines.append(f"|{arm}|{'|'.join(counts)}|{visible}|{files}/{n}|{mrr:.3f}|{length:.1f}|")
    lines.extend(["", "## 逐题排名", "", "— 表示前八未命中，N/A 表示无可映射函数。", "",
                  "|题目|V1|Lite|Hybrid|V2|V2 首轮可见|V2 Token|", "|---|---:|---:|---:|---:|---|---:|"])
    for r in rows:
        v = r["Hybrid V2"]
        ranks = [str(r[a]["rank"] or ("—" if r["targets"] else "N/A")) for a in ARMS]
        label = ("前三" if (v["rank"] or 99)<=3 else "补充" if v["visible"] else "未出现") if r["targets"] else "N/A"
        lines.append(f"|{r['issue']}|{'|'.join(ranks)}|{label}|{v['tokens']}|")
    lines.extend(["",f"检索代码指纹 \`{signature}\`。V2 在共用候选之后平均增加 "
                  f"{mean(r['rerank_seconds'] for r in rows):.3f} 秒。", "", "## V2 首轮导航正文", ""])
    for r in rows:
        lines.extend(["### "+r["issue"], "", "~~~text", r["Hybrid V2"]["text"], "~~~", ""])
    return "\n".join(lines)


def fingerprint():
    src = ROOT/"src/a7lite"
    files = [*sorted((src/"navigation").glob("*.py")),src/"retrieval.py",src/"workspace.py"]
    return hashlib.sha256("".join(digest(p) for p in files).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=["dev", "first30", "second30"], default="dev")
    ap.add_argument("--workers", type=int, choices=[1,2,3], default=2)
    args = ap.parse_args()
    split = args.split
    enc = encoder()
    sig = fingerprint()
    tasks = manifest(split)
    dev13 = {r["instance_id"] for r in read(OLD/"dev13.json")}
    safe = []
    for t in tasks:
        part = ("dev13" if t["instance_id"] in dev13 else "dev10") if split == "dev" else (
            "test30" if split == "first30" else "second30")
        safe.append(dict(part=part, **{k:t[k] for k in FIELDS}))
    print(split, sig, len(tasks), "tasks", flush=True)
    output = ROOT / "reports" / ("navigation-v2-" + split + ".md")
    output.parent.mkdir(exist_ok=True)
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for i, row in enumerate(pool.map(predict, safe),1):
            rows.append(row)
            print(i, row["issue"], "ranked", flush=True)
    assert fingerprint() == sig
    for row,t,ref in zip(rows,safe,tasks,strict=True):
        assert row["issue"] == t["instance_id"] == ref["instance_id"]
        score(row, t, ref["patch"], enc)
    body = report(rows, split, sig)
    output.with_suffix(".json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    output.write_text(body, encoding="utf8")
    print(body.split("##")[0], output, flush=True)


if __name__ == "__main__":
    main()

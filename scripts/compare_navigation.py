"""Offline pre-API evaluation using previously cached Git trees and old B trajectories only."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
from statistics import mean
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[1]
HOME = ROOT.parent
sys.path[:0] = [str(ROOT/"src"), str(HOME/"bench/scripts")]
from a7lite.navigation.context import Navigation
from a7lite.navigation.hybrid import locate, render
from a7lite.workspace import load_task
from b42_scoring import changes

OLD = HOME/"bench/runs/b42-dev13-test30"
ORIGINAL = HOME/"bench/runs/b42-v1-ten-250-20261211"
ARMS = ("Original", "Lite", "Hybrid")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def encoder():
    import tiktoken
    cache = HOME/"cache/tiktoken"
    bpe = cache/"fb374d419588a4632f3f557e76b4b70aebbca790"
    if hashlib.sha256(bpe.read_bytes()).hexdigest() != "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
        raise ValueError("Missing or changed local tokenizer")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(cache)
    return tiktoken.get_encoding("o200k_base")


def archive(rev):
    result = {}
    with tarfile.open(HOME/"cache/b42-repos"/(rev+".tar.gz"), "r:gz") as data:
        if data.pax_headers.get("comment") != rev:
            raise ValueError("Unexpected source revision")
        for item in data:
            if not item.isfile() or not item.name.endswith(".py") or item.size > 1500000:
                continue
            prefix, _, path = item.name.partition("/")
            if not prefix.endswith("-"+rev) or ".." in path.split("/"):
                raise ValueError("Archive path mismatch")
            try:
                result[path] = data.extractfile(item).read().decode("utf8")
            except UnicodeError:
                continue
    return result


def expected(files, patch):
    targets = set()
    for path, positions in changes(patch).items():
        if path not in files:
            continue
        for node in ast.parse(files[path]).body:
            cls = isinstance(node, ast.ClassDef)
            for fn in node.body if cls else [node]:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                start = min([fn.lineno] + [d.lineno for d in fn.decorator_list])
                if any(start <= line <= fn.end_lineno for line in positions):
                    targets.add((path, (node.name+"." if cls else "") + fn.name, fn.lineno))
    return sorted(targets)


def original(split, name, rev, enc):
    if split == "dev10":
        old = read(ORIGINAL/name/"b42/trajectory.json")["info"]["b42"]
        assert old["context"]["revision"] == rev and old["context_policy"] == "full_module_output"
        hits = old["context"]["hits"]
        tokens = len(enc.encode_ordinary(old["injected_text"]))
    else:
        record = read(OLD/split/"details"/(name+".json"))
        assert record["base_commit"] == rev
        data = record["methods"]["V1"]
        hits, tokens = data["hits"], data["tokens"]
    return [dict(path=h["path"], symbol=h["symbol"], start=h["start_line"]) for h in hits], tokens


def evaluate(split, task, enc):
    name, rev = task["instance_id"], task["base_commit"]
    if split == "dev10":
        local, files = load_task(HOME/"benchmark-dev", name)
        assert local["base_commit"] == rev
        issue = local["problem_statement"]
    else:
        files, issue = archive(rev), task["problem_statement"]
    idx = Navigation(files)
    t = time.monotonic()
    first, text = idx.initial(issue, trace=True)
    lite_time = time.monotonic() - t
    lite = idx.find(issue, k=8)
    assert first == lite[:3]
    t = time.monotonic()
    hybrid = locate(idx, issue)
    short = render(hybrid)
    hybrid_time = time.monotonic() - t
    # Read previous outputs and labels after generating both fresh rankings.
    old, size = original(split, name, rev, enc)
    gold = expected(files, task["patch"])
    result = dict(issue=name, split=split, targets=gold, text=short, lite_text=text,
                  seconds={"Lite": round(lite_time, 3), "Hybrid": round(hybrid_time, 3)})
    for arm, hits, count in zip(ARMS, (old, lite, hybrid),
                                (size, len(enc.encode_ordinary(text)), len(enc.encode_ordinary(short)))):
        rank = next((j for j, h in enumerate(hits, 1)
                     if (h["path"], h["symbol"], h["start"]) in gold), None)
        result[arm] = dict(rank=rank, tokens=count, hits=hits)
    return result


def report(rows, file):
    md = ["# B 4.2 · 模型调用前的定位对比", "",
          "Original 为原 4.2 V1 的前八项完整上下文，Lite 为当前 B 的前三项和附加线索，Hybrid 在本地融合排序，只显示前三项。"
          "Hit@K 要求至少一个已有函数的路径、限定名和起始行均匹配。标签由原修复改动映射到修复前源码，仅在评分时使用。"
          "无可映射函数的题仅计入长度与耗时。Top 8 衡量内部候选，不能视为前三项展示命中。"
          "长度用本地 o200k_base 估计，只计检索正文，不代表 DeepSeek 实付费用。耗时不含构建公共索引。", "",
          "|数据|版本|Top 1|Top 3|Top 8|MRR@3|平均 Token|平均检索秒数|",
          "|---|---|---:|---:|---:|---:|---:|---:|"]
    for group in (["dev10", "dev13", "Dev"] if file.stem.endswith("dev") else ["test30"]):
        data = [r for r in rows if group == "Dev" or r["split"] == group]
        for arm in ARMS:
            ranks = [r[arm]["rank"] or 99 for r in data if r["targets"]]
            hit = [f"{sum(i<=k for i in ranks)}/{len(ranks)}" for k in (1,3,8)]
            mrr = mean(1/i if i <= 3 else 0 for i in ranks)
            tokens = mean(r[arm]["tokens"] for r in data)
            elapsed = "—" if arm == "Original" else str(round(mean(r['seconds'][arm] for r in data),2))
            md.append(f"|{group}|{arm}|{'|'.join(hit)}|{mrr:.3f}|{tokens:.1f}|{elapsed}|")
    md.extend(["", "## 相对 Lite 的变化", ""])
    for row in rows:
        before, after = row["Lite"]["rank"], row["Hybrid"]["rank"]
        if before != after:
            md.append(f"- {row['issue']}　{before or '前八外'} → {after or '前八外'}")
    md.extend(["", "## 每题首个目标函数的排名", "", "— 表示前八项未命中，N/A 表示没有可映射函数。",
               "", "|题目|Original|Lite|Hybrid|Hybrid Token|","|---|---:|---:|---:|---:|"])
    for row in rows:
        values = [str(row[a]["rank"] or ("—" if row["targets"] else "N/A")) for a in ARMS]
        md.append(f"|{row['issue']}|{'|'.join(values)}|{row['Hybrid']['tokens']}|")
    md.extend(["", "## 首次提供给模型的位置", "",
               "以下为 Hybrid 首轮导航正文。frame 表示报错栈，API 表示题目提及的方法名，constructor 表示构造函数，"
               "options 表示不同输入对应的分支判断，name 和 name~ 表示名称匹配及近似匹配，lex 和 lite 表示检索排序。"
               "这些位置供模型核查。离线结果不衡量最终修复率。", ""])
    for row in rows:
        md.extend(["### "+row["issue"], "", "~~~text", row["text"], "~~~", ""])
    file.write_text("\n".join(md), encoding="utf8")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--split", choices=["dev","test30"], default="dev")
    args = ap.parse_args()
    dev = args.split == "dev"
    data = HOME/"bench/data"/("swe-bench-lite-dev.jsonl" if dev else "swe-bench-lite-test.jsonl")
    cached = {r["instance_id"] for r in read(OLD/("dev13.json" if dev else "test30.json"))}
    enc = encoder()
    result = []
    for line in data.read_text(encoding="utf-8-sig").splitlines():
        task = json.loads(line)
        if not dev and task["instance_id"] not in cached:
            continue
        split = "dev13" if dev and task["instance_id"] in cached else "dev10" if dev else "test30"
        row = evaluate(split, task, enc)
        result.append(row)
        print(len(result), row["issue"], [row[a]["rank"] for a in ARMS], flush=True)
    assert len(result) == (23 if dev else 30)
    file = ROOT/"reports"/("navigation-"+args.split+".md")
    file.parent.mkdir(exist_ok=True)
    file.with_suffix(".json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf8")
    report(result, file)
    print(file)


if __name__ == "__main__":
    main()

"""Replay recorded tool arguments only. No provider, credentials, live test execution or labels."""

import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from a7lite.agent import Agent
from a7lite.workspace import digest, load_task

RUN = ROOT / "runs" / "20261214-092306-944077-full"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def replay(folder, cfg):
    task, files = load_task(ROOT.parent / "benchmark-dev", folder.name)
    assert task == read(folder / "task.json")
    rows = [json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf8").splitlines()]
    saved = {(r["sha"], r["kind"], r["body"]): r for r in rows if r["event"] == "check"}
    emitted = []

    def event(category, **data):
        emitted.append((category, data))

    def offline(task, patch, kind, body, seconds):
        row = saved.get((digest(patch), kind, body))
        if row is None:
            raise AssertionError("No matching recorded execution for this check")
        return {k: row.get(k) for k in ("status", "returncode", "output")}

    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as tmp:
        agent = Agent(
            task,
            files,
            cfg,
            "full",
            SimpleNamespace(calls=0),
            Path(tmp),
            event,
            runner=offline,
            variant="v2-diff",
            enable="manual,behavior,reconcile,refocus",
        )
        assert next(info["hits"] for cat, info in emitted if cat == "retrieval") == next(
            r["hits"] for r in rows if r["event"] == "retrieval"
        )
        for r in rows:
            # Keep the original action sequence even when old gates refused a submission.
            if r["event"] != "tool" or r["tool"] not in {"read", "edit", "restore", "check"}:
                continue
            try:
                agent.dispatch(r["tool"], json.loads(r["args"]))
            except (ValueError, KeyError, TypeError) as exc:
                if not r["output"].startswith("Tool error:"):
                    raise AssertionError(f"Unexpected replay error {exc}") from exc
            assert agent.ws.active == r["version"]
            assert not agent.done
        agent.select()
        assert not any(info.get("auto_submit") for cat, info in emitted if cat == "review")
        assert agent.model.calls == 0
        picked = next(info for cat, info in emitted if cat == "selection")
        print(
            folder.name,
            "selected",
            picked["selected"],
            "local",
            agent.status(),
            "cached checks",
            agent.checks.runs,
            "conflicts",
            sum(c == "evidence_conflict" for c, _ in emitted),
            "uncertain",
            picked["evidence"]["uncertain"],
        )
        for cat, info in emitted:
            if cat == "followup":
                print("  new clues", info["suggestions"])


if __name__ == "__main__":
    settings = read(RUN / "settings.json")
    (ROOT / "tmp").mkdir(exist_ok=True)
    for instance in settings["ids"]:
        replay(RUN / instance, settings["config"])
    print("Five traces replayed. Initial hits unchanged. No API calls or Docker checks. No new official scores.")

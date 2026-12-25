"""Offline contract checks for the single change to mini's first user message."""
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_mini_dev as runner
import mini_pair as pair
from minisweagent.exceptions import LimitsExceeded, Submitted


def test_real_mini_prompt_diff_only(tmp_path):
    specs = runner.get_config_from_spec(str(runner.builtin_config_dir / "benchmarks/swebench.yaml"))
    issue = "value_for() returns the wrong quantity"
    nav = runner.prepare_navigation({"m.py":"def value_for(): return 987654321\n"},issue)
    requests = []
    def fake(request):
        requests.append(json.loads(request.content))
        message = {"role":"assistant", "content":"finish", "tool_calls":[
            {"id":"s","type":"function","function":{"name":"bash","arguments":json.dumps(
                {"command":"echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"})}}]}
        return httpx.Response(200,json={"usage":{"prompt_tokens":50,"completion_tokens":30},
                                        "choices":[{"finish_reason":"tool_calls","message":message}]})
    class Env:
        def get_template_vars(self):
            return {"cwd":"/testbed"}
        def serialize(self):
            return {"info":{"config":{"environment":{}}}}
        def execute(self, action):
            raise Submitted({"role":"exit","content":"ok","extra":{"exit_status":"Submitted","submission":"ok"}})
    for i, hints in enumerate((None,nav)):
        cfg = runner.tomllib.loads((runner.ROOT/"configs/dev.toml").read_text(encoding="utf8"))
        model = runner.DeepSeekMiniModel("mock",cfg,1.0,"{{output.output}}","{{error}}",
                                         transport=httpx.MockTransport(fake))
        params = dict(specs["agent"],output_path=tmp_path/f"sample{i}.json", step_limit=40)
        kwargs = runner.configure_prompt(params,hints)
        try:
            result = runner.DefaultAgent(model,Env(),**params).run(issue,**kwargs)
            assert result["submission"] == "ok" and model.calls == 1
        finally:
            model.close()
    plain,enhanced=requests
    assert "987654321" not in str(enhanced)
    assert "value_for" in nav["text"]
    first=enhanced["messages"][1]
    assert first["content"].count(nav["text"])==1
    first["content"]=first["content"].replace(pair.HEADER+nav["text"],"")
    assert plain==enhanced


def test_matched_mini_counts_failed_http_attempt_toward_shared_limit():
    cfg = runner.tomllib.loads((runner.ROOT / "configs/dev.toml").read_text(encoding="utf8"))
    cfg.update(api_profile="sophnet", api_base="https://example.invalid", wire_api="chat",
               matched_transport=True, max_steps=1)
    attempts = []

    def unavailable(request):
        attempts.append(request)
        return httpx.Response(502)

    events = []
    model = runner.DeepSeekMiniModel("mock", cfg, 1.0, "", "",
                                    event=lambda category, **fields: events.append((category, fields)),
                                    transport=httpx.MockTransport(unavailable))
    try:
        with pytest.raises(RuntimeError, match="SophNet HTTP 502"):
            model.query([{"role": "user", "content": "offline"}])
        with pytest.raises(LimitsExceeded):
            model.query([{"role": "user", "content": "offline"}])
    finally:
        model.close()
    assert len(attempts) == model.calls == 1
    assert events[0][0] == "api_attempt_failed" and not events[0][1]["retry"]


def test_pair_compares_same_rates_and_refuses_ungraded(tmp_path):
    config = dict(model="mock",seconds=600,max_output=100,per_issue_cny=1,batch_cny=5,
                  peak=[2,.04,8],off_peak=[1,.02,4])
    base,run=tmp_path/"plain",tmp_path/"enhanced"
    for i, path in enumerate((base,run)):
        dest=path/"example"
        dest.mkdir(parents=True)
        (path/"logs").mkdir()
        runner.dump(path/"settings.json",dict(ids=["example"],step_limit=40,config=config,
                                              variant=pair.ENHANCED if i else pair.PLAIN))
        runner.dump(dest/"task.json",{"base_commit":"same"})
        text="issue</pr_description>"
        if i:
            text+=pair.HEADER+"hints"
            runner.dump(dest/"navigation.json",dict(text="hints"))
        runner.dump(dest/"trajectory.json",dict(info=dict(mini_version="2",config=dict(agent=dict(
            step_limit=40,cost_limit=1,wall_time_limit_seconds=600,max_consecutive_format_errors=3))),
            messages=[dict(content="sys"),dict(content=text)]))
        (dest/"final.diff").write_bytes(b"patch")
        (path/"predictions.jsonl").write_text(json.dumps(dict(instance_id="example",model_patch="patch")))
        usage=dict(prompt_tokens=100,completion_tokens=25)
        period="peak" if i else "off_peak"
        (dest/"events.jsonl").write_text(json.dumps(dict(event="usage",usage=usage,period=period,model="mock")))
        runner.dump(path/"summary.json",dict(results=[dict(instance_id="example",calls=1,
                    estimated_cny=pair.fee(usage,config[period]),sha256=runner.digest("patch"))]))
        runner.dump(path/"logs/report.json",{"example":dict(resolved=bool(i))})
    report=pair.compare(base,run)
    assert "本批达到目标" in report and "¥+0.000000" in report
    runner.dump(run/"logs/report.json",{"example":dict(infra_failure=True,resolved=False)})
    with pytest.raises(ValueError,match="infrastructure"):
        pair.compare(base,run)
    mismatch=pair.read(run/"settings.json")
    mismatch["step_limit"]=250
    with pytest.raises(ValueError,match="Step limit"):
        pair.compatible(pair.read(base/"settings.json"),mismatch)

from a7lite.agent import Agent
from a7lite.features import resolve
from a7lite.retrieval import Index
from a7lite.verification_lite.control_selection import choose_control, public_catalog
from a7lite.workspace import Workspace

BASE = "manual,behavior,p21,a_lite,lean,balance"
FILES = {
    "pkg/field.py": (
        "class DateField:\n"
        "    FORMAT_KEY = 'dateformat'\n\n"
        "    def bind(self, schema):\n"
        "        self.format = getattr(schema.options, self.FORMAT_KEY)\n"
    ),
    "tests/test_field.py": (
        "from pkg.field import DateField\n\n"
        "def test_parent_binding():\n"
        "    field = DateField()\n"
        "    assert field is not None\n"
    ),
    "tests/test_schema.py": (
        "from pkg.field import DateField\n\n"
        "def test_dateformat_setting():\n"
        "    class Options:\n"
        "        dateformat = '%y'\n"
        "    class Schema:\n"
        "        options = Options()\n"
        "    field = DateField()\n"
        "    field.bind(Schema())\n"
        "    assert field.format == '%y'\n"
    ),
}
NODE = "tests/test_schema.py::test_dateformat_setting"


def make_edit(workspace):
    workspace.edit("pkg/field.py", "schema.options", "getattr(schema, 'options', None)")


def test_selects_config_contract_and_skips_control_known_to_fail_on_base():
    workspace = Workspace(FILES)
    make_edit(workspace)
    tests = public_catalog(Index(FILES))
    hint = choose_control(workspace.files, workspace.diff(), "Nested DateField", tests, original_files=FILES)
    assert hint["target"] == "pkg/field.py::DateField.bind"
    assert hint["test"] == NODE
    assert "non-default dateformat" in hint["case"]
    retry = choose_control(workspace.files, workspace.diff(), "Nested DateField", tests, {NODE: "fail"})
    assert retry.get("test") != NODE


def test_pure_option_removal_keeps_old_contract():
    workspace = Workspace(FILES)
    workspace.edit("pkg/field.py", "        self.format = getattr(schema.options, self.FORMAT_KEY)", "        pass")
    hint = choose_control(workspace.files, workspace.diff(), "Nested DateField", public_catalog(Index(FILES)),
                          original_files=FILES)
    assert hint["test"] == NODE
    assert "non-default dateformat" in hint["case"]


def test_stage_returns_hint_without_running_model_or_container(tmp_path):
    old_features = resolve("v2-diff", "full", BASE)
    assert resolve("v2-diff", "full", BASE+",control_select") == old_features | {"control_select"}

    def should_not_run(*_):
        raise AssertionError("Suggestions must not execute a check")

    cfg = {"seconds": 600, "max_steps": 22, "max_checks": 8, "repair_requests": 3, "repair_checks": 3}
    events = []
    model = type("Model", (), {"calls": 0})()
    agent = Agent({"repo": "example", "problem_statement": "Nested DateField"}, FILES, cfg, "full", model,
                  tmp_path, lambda e, **details: events.append(e), runner=should_not_run,
                  variant="v2-diff", enable=BASE+",control_select")
    edit = {"path": "pkg/field.py", "old": "schema.options", "new": "getattr(schema, 'options', None)"}
    reply = agent.dispatch("edit", edit)
    assert reply["control_hint"]["test"] == NODE
    assert "control_suggestion" in events and agent.checks.runs == 0
    assert (agent.request_limit, agent.checks.limit) == (22, 8)

    old = Agent({"repo": "example", "problem_statement": "Nested DateField"}, FILES, cfg, "full", model,
                tmp_path, lambda *_args, **_kw: None, runner=should_not_run, variant="v2-diff", enable=BASE)
    assert "control_hint" not in old.dispatch("edit", edit)


def test_recommendation_is_replaced_if_original_cannot_pass(tmp_path):
    invocations = []

    def failed_control(_task, patch, kind, body, _seconds):
        invocations.append((patch, kind, body))
        return {"status": "fail", "returncode": 1, "output": "1 failed"}

    model = type("Model", (), {"calls": 0})()
    agent = Agent({"repo": "example", "problem_statement": "Nested DateField"}, FILES,
                  {"seconds": 600, "max_steps": 22, "max_checks": 8}, "full", model, tmp_path,
                  lambda *a, **kw: None, runner=failed_control, variant="v2-diff", enable=BASE+",control_select")
    edit = {"path": "pkg/field.py", "old": "schema.options", "new": "getattr(schema, 'options', None)"}
    assert agent.dispatch("edit", edit)["control_hint"]["test"] == NODE
    result = agent.dispatch("check", {"kind": "pytest", "body": NODE, "role": "control"})
    assert result["qualified"] is False
    assert result["control_hint"].get("test") != NODE
    assert invocations == [("", "pytest", NODE)]

"""Connect the existing B4.6 session to mini + V1 repository retrieval."""

import hashlib
import json
import re
import shlex
import shutil
from dataclasses import asdict
from pathlib import Path

from minisweagent.enhanced.repair.controller import Action, Budget, Event
from minisweagent.enhanced.repair.failure_routing import failure_excerpt, route_failure
from minisweagent.enhanced.repair.repair_session import RepairSession
from minisweagent.enhanced.repair.validation import (
    compare_base,
    input_hash,
    meaningful_test,
    same_failure,
    suspected_environment,
    test_passed,
    verification_files,
)
from minisweagent.enhanced.repository.c_context import build_c_context, render_c_context
from minisweagent.enhanced.repository.shared_context import render_full_context
from minisweagent.enhanced.retrieval_agent import RetrievalAgent
from minisweagent.exceptions import InterruptAgentFlow


def is_test_command(command: str) -> bool:
    if command.startswith("# B46_TEST\n"):
        return True
    for part in re.split(r"&&|\|\||;|\n", command):
        try:
            words = shlex.split(part, comments=True) if part.count("'") % 2 == part.count('"') % 2 == 0 else []
        except ValueError:
            # Unbalanced quotes/escapes in the model's command: treat as "not a recognisable test".
            words = []
        if not words:
            continue
        executable = words[0].replace("\\", "/").split("/")[-1]
        if executable in {"pytest", "py.test"}:
            return True
        if re.fullmatch(r"python(?:3(?:\.\d+)?)?(?:\.exe)?", executable):
            if words[1:3] in [["-m", "pytest"], ["-m", "unittest"]]:
                return True
            if len(words) > 1 and re.fullmatch(r"(?:test|repro|check)[\w-]*\.py", Path(words[1]).name):
                return True
    return False


class RepairAgent(RetrievalAgent):
    """B4.6 chooses policy; mini continues to edit code and execute visible tests."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.retrieval_variant != "issue_graph":
            raise ValueError("The B4.6 integration is pinned to V1 issue_graph")
        self.sessions = []
        self.records = []
        self.passed_snapshots = {}
        self.verified_diff = None
        self.shadow = self.repository_root.parent / "b46-search-repo"
        self.pending_notices = []
        self.submission_rejections = 0
        self.source_state_hash = ""
        self.changed_python = {}
        self.baseline_checks = []
        self.baseline_cache = {}
        self.passed_test_inputs = {}
        self.submission_checks = []

    def _notice(self, text: str):
        self.pending_notices.append(text)

    def _budget(self):
        return Budget(max(0, (self.config.step_limit or 1000000) - self.n_calls),
                      max(0, (self.config.step_limit or 1000000) - len(self.records) - len(self.baseline_checks)),
                      self.config.step_limit or 1000000,
                      cost_usd_left=max(0, self.config.cost_limit - self.cost) if self.config.cost_limit else float("inf"))

    def _new_session(self):
        self.session = RepairSession.create(self.shadow, self.base_commit, self.extra_template_vars["task"], self._budget())
        self.session.controller.max_repeated_failures = 3
        self.session.controller.stop_on_consecutive_failures = False
        self.sessions.append(self.session)
        self.session.start()
        self.session.search(variant="issue_graph")

    def query(self):
        if not self.sessions:
            shutil.copytree(self.repository_root, self.shadow, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            self._new_session()
            self._notice("Use your normal bash tools. After editing, run visible tests (pytest, python -m unittest, "
                         "or python test_*.py). For a custom verification command, start its bash command with "
                         "'# B46_TEST' on a separate line. Read policy feedback after tests. "
                         "Create a behavior test with assertions for the issue's expected results and edge cases, "
                         "not just successful imports/construction. When fixing an exception, also assert the expected "
                         "resulting value, default, or side effect. Run relevant existing regression tests when available. "
                         "Put reproduction setup inside the test function. Leave temporary test scripts untracked. "
                         "Do not move HEAD. To include staged and unstaged changes, generate patch.txt with "
                         f"'git diff --binary {self.base_commit} > patch.txt'. "
                         "Use standalone repository-relative test commands. "
                         "B4.6 compares meaningful passing tests and suspected environment failures with an isolated "
                         "base checkout using the same verification files. A base failure is not proof of a fix. "
                         "Submit after behavior verification succeeds and any remaining failures are accounted for. "
                         "A visible test passing does not establish official benchmark success.")
        self._sync_budget()
        for text in self.pending_notices:
            self.add_messages(self.model.format_message(role="user", content="B4.6: " + text,
                                                        extra={"source": "b46_policy"}))
        self.pending_notices = []
        return super().query()

    def _sync_budget(self):
        budget = self._budget()
        previous = self.session.controller.budget
        self.session.controller.budget = Budget(budget.model_calls_left, budget.test_runs_left,
                                                previous.repair_attempts_left, previous.tokens_left, budget.cost_usd_left)

    def _stop(self, reason: str, status: str = "B46Stopped"):
        raise InterruptAgentFlow({"role": "exit", "content": reason,
                                  "extra": {"exit_status": status, "submission": ""}})

    def _execute(self, command: str):
        result = self.env.execute({"command": command})
        if "No such container" in result["output"] or "Cannot connect to the Docker daemon" in result["output"]:
            self.session.environment_error()
            self._stop("B4.6: execution container unavailable", "B46EnvironmentError")
        return result

    def _diff(self, paths: str = ""):
        result = self._execute(f"git diff --binary {self.base_commit}{paths}")
        if result["returncode"]:
            self.session.environment_error()
            self._stop("B4.6 cannot read the current patch", "B46EnvironmentError")
        return result["output"]

    def _tested_source(self, diff: str) -> str:
        # A new helper enters git diff on git add. Its content is already bound by the test input hash.
        helpers = [path for path in verification_files(self.shadow, "", self.changed_python)
                   if not (self.repository_root / path).exists() and f"\n+++ b/{path}\n" in diff]
        if helpers:
            diff = self._diff(" -- . " + shlex.join([":(exclude,literal)" + path for path in helpers]))
        return hashlib.sha256(diff.encode()).hexdigest() if diff.strip() else ""

    def _refresh(self):
        script = '''import json, subprocess, sys
from pathlib import Path
tracked = subprocess.check_output(['git','diff','--name-only','--no-renames','-z',sys.argv[1],'--'])
untracked = subprocess.check_output(['git','ls-files','--others','--exclude-standard','-z'])
names = (tracked + untracked).decode().split('\\0')
result = {}
for name in names:
    p = Path(name)
    if name.endswith('.py') and not p.is_symlink() and not {'.git','.venv','venv','__pycache__'}.intersection(p.parts):
        result[name] = p.read_text(encoding='utf-8') if p.is_file() else None
print(json.dumps(result))'''
        result = self._execute(f"python - {self.base_commit} <<'B46_SYNC'\n" + script + "\nB46_SYNC")
        if result["returncode"]:
            self.session.environment_error()
            self._stop("B4.6 repository refresh failed", "B46EnvironmentError")
        changed = json.loads(result["output"])
        # Recreate from the clean checkout so reverted/deleted edits cannot linger in the index.
        for name in self._shadow_changes | set(changed):
            target = (self.shadow / name).resolve()
            if not target.is_relative_to(self.shadow.resolve()) or ".git" in Path(name).parts:
                self._stop("Unsafe repository path in B4.6 refresh", "B46EnvironmentError")
            original = self.repository_root / name
            if name in changed:
                content = changed[name]
            else:
                content = original.read_text(encoding="utf-8") if original.is_file() else None
            if content is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
        self._shadow_changes = set(changed)
        self.changed_python = changed
        self.source_state_hash = hashlib.sha256(json.dumps(changed, sort_keys=True).encode()).hexdigest()
        self.session.refresh(self.base_commit, set(changed) | {"__refresh__"})

    def _validate(self, command: str, output: dict) -> dict:
        files = verification_files(self.shadow, command, self.changed_python)
        passed = test_passed(output)
        meaningful = passed and meaningful_test(command, output["output"], files)
        validation = {"test_input_hash": input_hash(files), "meaningful": meaningful, "qualified": False,
                      "reason": "A passing smoke command alone does not verify expected behavior." if passed else
                      "Visible test failed; follow the failure evidence and rerun an issue-specific test."}
        if not meaningful and not suspected_environment(output["output"]):
            return validation
        key = (command, validation["test_input_hash"])
        comparison = self.baseline_cache.get(key)
        if comparison is None:
            if len(self.baseline_checks) >= 8 or self.session.controller.budget.test_runs_left <= 1:
                validation.update(reason="Base comparison budget exhausted; use existing evidence or another focused test.")
                return validation
            comparison = compare_base(self.env, self.base_commit, command, files)
            self.baseline_checks.append(comparison)
            if comparison["status"] == "compared":
                self.baseline_cache[key] = comparison
            self.session.controller.record_usage(test_runs=1)
        comparison = dict(comparison)
        validation["baseline"] = comparison
        if comparison["status"] != "compared":
            validation["reason"] = "Base comparison inconclusive. Use a standalone focused test; do not assume an environment fault."
            return validation
        original = comparison["result"]
        if passed:
            if re.search(r"ERROR collecting |errors? during collection", original["output"], re.IGNORECASE):
                validation.update(collection_error=True, reason=(
                    f"Base pytest failed during collection for '{command}'. Move reproduction setup inside a "
                    "test function, assert the expected value or side effect and rerun the focused test. "
                    "Do not stage the helper or change the source just to fix collection."))
                return validation
            route = route_failure(command, original["output"], known_paths=set(), execution_root="<BASE>")
            assertion_failure = bool(re.search(r"^FAILED\s+\S+.*(?:assert|AssertionError)", original["output"], re.MULTILINE))
            setup_failure = suspected_environment(original["output"]) or bool(re.search(
                r"(?:FileNotFoundError|PermissionError|ImportError|No such file or directory)", original["output"]))
            valid_failure = not test_passed(original) and not setup_failure and (
                route.kind in {"new_location", "known_location", "behavior_failure"} or assertion_failure)
            validation.update(qualified=valid_failure,
                              reason="Behavior test passes on the patch and fails on the base; inspect that the failure matches the issue."
                              if valid_failure else "This is regression/smoke evidence, not a demonstrated fix. Add an issue-specific assertion test.")
        elif same_failure(original, output):
            comparison["status"] = "matches_base"
            validation["reason"] = "The same suspected environmental failure occurs on base and patch. Still require a separate passing issue test."
        else:
            validation["reason"] = "Base and patch failures differ; the current failure is not waived. Diagnose or use a focused test."
        return validation

    def _current_test_records(self, diff: str) -> list[dict]:
        latest = {}
        source = self._tested_source(diff)
        for record in self.records:
            if not source or record["tested_source"] != source or record["source_state_hash"] != self.source_state_hash:
                continue
            command = record["command"]
            state = input_hash(verification_files(self.shadow, command, self.changed_python))
            if record["validation"]["test_input_hash"] == state:
                latest[command] = record
        return list(latest.values())

    def _submission_problem(self, diff: str, records: list[dict]) -> tuple[str, bool]:
        if not diff.strip():
            return "The current patch is empty. Make a source correction, then test it.", False
        blockers = [r["command"] for r in records if not r["passed"]
                    and r.get("routing", {}).get("kind") not in {"test_setup", "test_syntax"}
                    and r["validation"].get("baseline", {}).get("status") != "matches_base"]
        if blockers:
            return "Unresolved current-patch test failures: " + "; ".join(blockers) + ". Compare suspicious failures with the base or diagnose them.", False
        if any(r["validation"]["qualified"] for r in records):
            return "", False
        for record in reversed(records):
            if record["validation"].get("collection_error"):
                return record["validation"]["reason"], False
        if not records and self.records:
            return (f"The patch or verification files changed since testing. Rerun '{self.records[-1]['command']}' "
                    "on the current files before submitting. Do not change Git state after testing."), False
        incomplete = next((r["command"] for r in records if r["validation"]["meaningful"]
                           and r["validation"].get("baseline", {}).get("status") == "unavailable"), None)
        if incomplete:
            return (f"'{incomplete}' passed on this patch, but the original checkout comparison was inconclusive. "
                    "Keep the source change while checking a different issue-specific assertion. "
                    "Repeating the same submission with unchanged evidence will retain it as unverified for evaluation."), True
        return ("Run a test with an assertion of the issue's expected behavior on this patch. "
                "It should pass here and fail on the original checkout. Re-running git diff provides no new test evidence."), False

    def _after_test(self, command: str, output: dict, diff: str):
        self._sync_budget()
        digest = hashlib.sha256(diff.encode()).hexdigest()
        if self.session.controller.action == Action.FINALIZE:
            self._new_session()
        if self.session.controller.action == Action.PATCH:
            # Baseline tests have no candidate patch; do not deduplicate them as failed repairs.
            decision = self.session.patch_ready(diff, model_calls=0, deduplicate_candidate=False) if diff else self.session.controller.decide(
                Event.PATCH_READY)
            if decision.action == Action.STOP:
                self._stop(decision.reason)
        passed = test_passed(output)
        validation = self._validate(command, output)
        self.records.append({"command": command, "returncode": output["returncode"], "patch_hash": digest,
                             "tested_source": self._tested_source(diff),
                             "visible_output": output["output"][-6000:], "passed": passed,
                             "source_state_hash": self.source_state_hash, "validation": validation})
        route = None if passed else route_failure(command, output["output"],
            known_paths={h.path for s in self.sessions for context in s.searches for h in context.hits},
            execution_root=self.env.config.cwd)
        if route:
            self.records[-1]["routing"] = asdict(route) | {"request_retrieval": route.request_retrieval}
        preexisting = validation.get("baseline", {}).get("status") == "matches_base"
        same_test = self.passed_test_inputs.get(command) == validation["test_input_hash"]
        if route and not preexisting and same_test and route.kind in {"known_location", "new_location", "behavior_failure"} and command in self.passed_snapshots and self.passed_snapshots[command] != diff:
            snapshot = self.passed_snapshots[command]
            self.session.regression(hashlib.sha256(snapshot.encode()).hexdigest())
            script = ("import subprocess\n"
                      f"current = subprocess.check_output(['git','diff','--binary',{self.base_commit!r}])\n"
                      "if current: subprocess.run(['git','apply','--reverse'], input=current, check=True)\n"
                      f"previous = {snapshot.encode()!r}\n"
                      "if previous: subprocess.run(['git','apply'], input=previous, check=True)\n")
            restored = self._execute("python - <<'B46_ROLLBACK'\n" + script + "B46_ROLLBACK")
            self.records[-1]["rollback_result"] = restored
            if restored["returncode"]:
                self.session.environment_error()
                self._stop("B4.6 rollback failed", "B46EnvironmentError")
            self.session.rollback_done()
            self.verified_diff = None
            self._notice("A previously passing visible test now fails after a changed patch. Restored the tracked "
                         "source snapshot from its last pass. Rerun the same test; untracked helper files are retained.")
            return
        scope = hashlib.sha256(f"{digest}:{self.source_state_hash}:{output['returncode']}".encode()).hexdigest()
        previous_counts = dict(self.session.controller.failure_counts)
        decision = self.session.test_result(passed, command, output["output"], failure_scope=scope, count_failure=not preexisting)
        self.records[-1]["test_decision"] = asdict(decision)
        self.records[-1]["same_state_failure_count"] = next(
            (count for key, count in self.session.controller.failure_counts.items()
             if previous_counts.get(key, 0) != count), 0)
        if passed:
            self.verified_diff = digest if validation["qualified"] else None
            if validation["meaningful"]:
                self.passed_snapshots[command] = diff
                self.passed_test_inputs[command] = validation["test_input_hash"]
            self._notice("Visible command passed. " + validation["reason"] +
                         " Official tests may still fail; inspect behavior and edge cases before submitting.")
            return
        self.verified_diff = None
        if decision.action == Action.STOP:
            self._stop(decision.reason)
        self._notice(validation["reason"])
        if route.action == "environment":
            self.session.environment_error()
            self._stop("B4.6: " + route.reason, "B46EnvironmentError")
        self.session.diagnosis(new_location=route.request_retrieval, evidence=route.error, model_calls=0)
        self._refresh()
        if not route.request_retrieval:
            self.records[-1]["decision"] = asdict(self.session.controller.history[-1][1])
            excerpt = failure_excerpt(route, self.shadow)
            self.records[-1]["routing_excerpt"] = excerpt
            self._notice(f"Visible test failed. Route={route.kind}; next={route.action}. {route.reason}\n"
                         "The error location is evidence, not a verified root cause. Use normal bash tools to inspect, "
                         "revise code or the verification command as appropriate, then rerun tests. "
                         "No automatic repository search was requested.\n" + route.error + "\n" + excerpt)
            if self.records[-1]["same_state_failure_count"] >= 2:
                self._notice("The same source/test state failed again. Change the hypothesis, code or diagnostic "
                             "test before retrying; the existing three-identical-state failure limit still applies.")
            return
        search = self.session.search(variant="issue_graph")
        self.records[-1]["feedback"] = asdict(self.session.feedback)
        self.records[-1]["retrieval"] = asdict(search.context)
        self.records[-1]["decision"] = asdict(search.decision)
        text, packing = render_full_context(search.context, deduplicate=self.deduplicate_context, indent=None)
        if self.c_context:
            payload = build_c_context(search.context, self.shadow, visible_failure=output["output"],
                                      execution_root=self.env.config.cwd)
            self.records[-1]["c_context"] = payload
            text = render_c_context(payload)
        if self.deduplicate_context:
            self.records[-1]["context_packing"] = packing
        self._notice("Visible test failed. B4.6 requested another V1 search using the issue plus visible failure "
                     "evidence on current edited source. Diagnose and revise; do not submit yet.\n" +
                     text)
        if self.records[-1]["same_state_failure_count"] >= 2:
            self._notice("An unchanged source/test state has repeated the same failure. Make a substantive correction "
                         "or change the diagnostic test before retrying; three repetitions of that same state stop the run.")
        if search.decision.action == Action.STOP:
            self._stop(search.decision.reason)

    def execute_actions(self, message):
        self._shadow_changes = getattr(self, "_shadow_changes", set())
        for action in message.get("extra", {}).get("actions", []):
            command = action.get("command", "")
            result = None
            if re.search(r'\becho\s+["\']?COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT', command):
                self._refresh()
                diff = self._diff()
                digest = hashlib.sha256(diff.encode()).hexdigest()
                records = self._current_test_records(diff)
                problem, provisional_eligible = self._submission_problem(diff, records)
                submission = re.fullmatch(r"\s*echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT\s*&&\s*cat\s+([^\s;&|]+)\s*", command)
                matching_patch_file = False
                if (not problem or provisional_eligible) and submission:
                    patch = self._execute("cat -- " + shlex.quote(submission[1]))
                    matching_patch_file = patch["returncode"] == 0 and patch["output"].replace("\r\n", "\n").strip() == diff.replace("\r\n", "\n").strip()
                    if not matching_patch_file:
                        problem = ("The submitted patch file differs from the tested current diff. Recreate it with "
                                   f"'git diff --binary {self.base_commit} > patch.txt' and inspect patch.txt.")
                elif not problem:
                    problem = "Use the standard submission command: echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && cat patch.txt"
                evidence = input_hash({r["command"]: [r["validation"]["test_input_hash"], r["passed"],
                                       r["validation"].get("baseline", {}).get("status")] for r in records})
                prior = self.submission_checks[-2:]
                preserve = provisional_eligible and matching_patch_file and len(prior) == 2 and all(
                    c["patch_hash"] == digest and c["evidence_hash"] == evidence and c["decision"] == "retry_verification"
                    for c in prior) and bool(problem)
                decision = "verified"
                if problem:
                    decision = "retry_verification" if provisional_eligible and matching_patch_file else "rejected"
                if preserve:
                    decision = "provisional"
                self.submission_checks.append({
                    "call": self.n_calls, "accepted": decision in {"verified", "provisional"}, "reason": problem,
                    "patch_hash": digest, "evidence_hash": evidence, "decision": decision,
                    "current_tests": len(records), "qualified_tests": sum(r["validation"]["qualified"] for r in records),
                })
                if preserve:
                    raise InterruptAgentFlow({"role": "exit", "content": "Preserved current patch for external evaluation; base comparison was inconclusive.",
                                              "extra": {"exit_status": "SubmittedUnverified", "submission": diff}})
                if problem:
                    self.submission_rejections += 1
                    if self.config.output_path:
                        self.config.output_path.with_name("unverified-candidate.diff").write_text(diff, encoding="utf-8")
                    result = {"returncode": 1, "output": "B4.6 submission pending: " + problem +
                              " Continue diagnosing/testing; rejection count does not stop this run. "
                              "The normal model/cost budget still applies.", "exception_info": ""}
            is_test = is_test_command(command)
            rejected = result is not None
            if is_test and not rejected:
                self._sync_budget()
                if self.session.controller.budget.test_runs_left == 0:
                    self._stop("B4.6 test budget exhausted")
                self._refresh()
            if result is None:
                result = self._execute(command)
            # Preserve the tool observation before injecting B4.6 policy feedback.
            self.add_messages(*self.model.format_observation_messages(
                {**message, "extra": {**message["extra"], "actions": [action]}}, [result], self.get_template_vars()))
            if is_test and not rejected:
                self._after_test(command, result, self._diff())
        return []

    def serialize(self, *extra_dicts):
        sessions = [{"history": [{"event": event.value, "decision": asdict(decision)}
                                  for event, decision in s.controller.history]} for s in self.sessions]
        return super().serialize({"info": {"b46": {"enabled": True, "variant": "issue_graph",
                                                     "policy_version": "differential_validation_v6",
                                                     "max_same_state_failures": 3, "sessions": sessions,
                                                     "tests": self.records,
                                                     "baseline_checks": self.baseline_checks,
                                                     "submission_checks": self.submission_checks,
                                                     "submission_rejections": self.submission_rejections}}}, *extra_dicts)

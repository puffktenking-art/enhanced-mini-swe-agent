from minisweagent.enhanced.issue.models import IssueContext, ReproductionPlan


def plan_reproduction(issue: IssueContext, repo_hint: str = "") -> ReproductionPlan:
    """Create an unexecuted plan; issue commands and snippets remain untrusted evidence."""
    commands = [
        block.code for block in issue.code_blocks if block.language.lower() in {"sh", "bash", "shell", "console"}
    ]
    scripts = [block.model_copy(deep=True) for block in issue.code_blocks if block.code not in commands]
    return ReproductionPlan(
        repo_hint=repo_hint,
        steps=[
            "Prepare an isolated task environment at the original revision; inspect dependencies before running issue code.",
            *(
                issue.reproduction_steps
                or ["Review the preserved issue snippets and identify the smallest failing input."]
            ),
            "Run the minimal reproduction only in the isolated environment and retain stdout, stderr, exit code and revision before modifying source.",
            "Compare observations with the expected behavior; unknown expectations require clarification before claiming success.",
        ],
        scripts=scripts,
        commands=commands,
        assertions=[f"Expected behavior from issue: {issue.expected}"] if issue.expected != "unknown" else [],
        evidence=[item.model_copy(deep=True) for item in issue.evidence],
        unknowns=list(issue.unknowns)
        + ["Runtime dependencies and environment compatibility are unverified."]
        + (
            []
            if issue.code_blocks or issue.reproduction_steps
            else ["No executable reproduction was supplied in the issue."]
        ),
    )

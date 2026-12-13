"""Parse issue text without loading a repository or executing supplied code."""

import re
from collections import Counter

from minisweagent.enhanced.issue.models import CodeBlock, IssueContext, IssueEvidence

_PATH = re.compile(
    r"(?<![\w./])/?(?:[\w.-]+/)*[\w.-]+\.(?:py|pyi|js|jsx|ts|tsx|java|go|rs|c|cpp|h|rb|yaml|yml|toml|ini|cfg|json)(?![\w.])"
)
_SYMBOL = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\(")
_INLINE = re.compile(r"`([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)`")
_ACTUAL = re.compile(
    r"^(?:actual(?: behavior| behaviour| result| output)?|observed(?: behavior| behaviour| result)?|current (?:behavior|output)|实际(?:行为|结果)?|现象)(?=$|\s|[:：;])\s*[:：;]?\s*(.*)$",
    re.I,
)
_EXPECTED = re.compile(
    r"^(?:expected(?: behavior| behaviour| result| output)?|expeceted output|describe the solution you(?:['’]d| would) like"
    r"|期望(?:行为|结果)?|预期(?:行为|结果)?)(?=$|\s|[:：;])\s*[:：;]?\s*(.*)$",
    re.I,
)
_COMMAND_HEADING = re.compile(r"^(?:command(?: used| line)?|invocation)\s*[:：]?$", re.I)
_VERSION_HEADING = re.compile(r"^(?:(?:[\w.+-]+|and)\s+)*versions?\s*[:：]?$", re.I)
_TOOL_OUTPUT_HEADING = re.compile(r"^(?:([\w.+-]+)\s+)?output\s*[:：]?$", re.I)
_CONSTRAINT = re.compile(
    r"\b(?:must|mustn't|must not|do not|don't|preserve|without changing)\b|不能|不得|不应|不要|保持", re.I
)
_STOP = set(
    "the a an to of in on and or is are was were it this that when with for from as be by at should actual expected behavior result input output return returns error not none true false import print def assert".split()
)
_ERROR = re.compile(r"^\s*(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception)\s*:\s*.+$")
_PLACEHOLDER = re.compile(
    r"^(?:_?No response_?|N/A|A clear and concise description of (?:what you expected to happen|what the bug is)\.)$",
    re.I,
)
_UNCERTAIN = re.compile(r"\b(?:not (?:really )?sure|unsure|uncertain|maybe|perhaps)\b|不确定|不清楚", re.I)
_HYPOTHESIS = re.compile(r"\b(?:it seems|i suspect|i think|my guess)\b|可能是|我猜", re.I)
_REQUEST = re.compile(
    r"\b(?:should|ought to|needs? to|i(?:['’]d| would) expect|please (?:add|allow|support|return))\b|应当|应该|预期",
    re.I,
)
_TITLE_REQUEST = re.compile(r"^(?:make|allow|support|enable|ensure|add support for)\s+\S", re.I)
_PROPOSAL = re.compile(
    r"\b(?:i (?:suggest|propose)|makes sense to|would (?:be better to|prefer)|might be nice to)\b|建议", re.I
)
_STATEMENTS = re.compile(r"(?<=[.!?。])\s+|;\s+|,\s+but\s+(?=(?:i |i'm |we |不确定))", re.I)
_OUTPUT_LEAD = re.compile(
    r"\b(?:i(?:['’]d| would) expect|should (?:return|output|print|produce|flag|look like)|"
    r"expected (?:output|result))\b[^\n]*[:：]$",
    re.I,
)
_OUTPUT_ALTERNATIVE = re.compile(r"(?:or|and) (?:this|alternatively)\s*[:：]", re.I)
_INPUT_CONTRAST = re.compile(
    r"^(?P<subject>.+?) (?:gives|raises|throws) an? (?:error|exception) when (?P<input>.+?) "
    r"(?:is|are) (?:passed(?: in)?|provided|used),? (?:but|while) .+? (?:is ok|are ok|works?|is accepted|are accepted)\b",
    re.I,
)
_OPTION_CONTRAST = re.compile(
    r"\berror\s+(?:(?:occurs|happens|(?:gets|is) (?:raised|produced)) only|only (?:occurs|happens)) when "
    r"""(?P<condition>(?:the )?[\w.-]+ is (?:given as|set to|equal to) """
    r"""(?P<quote>[`'"])(?P<value>[\w.-]+)(?P=quote))"""
    r"""\s*,?\s*(?:(?:but|while) )?(?:it )?works? (?:fine )?with """
    r"""(?P<alt_quote>[`'"])(?P<alternative>[\w.-]+)(?P=alt_quote)""",
    re.I,
)
_VERSION = re.compile(r"\b\d+\.\d+(?:\.\d+)?(?:[a-z]+\d+)?\b", re.I)
_REGRESSION = re.compile(
    r"(?:^|,\s*)(?P<subject>[^,.;:]+?) (?:has|have) started (?:throwing an? (?:error|exception)|failing) "
    r"when (?P<usage>[^.!?:]+)",
    re.I,
)
_REPRODUCTION = re.compile(r"^(?:steps? to reproduce|to reproduce|reproduction steps|复现步骤)\s*[.:：]?$", re.I)
_SYMPTOM = re.compile(
    r"\b(?:raises?|fails?|crashes?|instead|returns? None|gives an error|not converted back|warnings are thrown)\b|报错|引发|返回 None",
    re.I,
)
_OUTCOME = re.compile(r"^(?:outcome|result|observed (?:exception|error))\s*[:：]\s*(.+)$", re.I)
_NAN_RESULT = re.compile(r"\b(?:returns?|(?:we|i) (?:get|got))\s+(?:`nan`|nan)(?![\w(]|\.\w)", re.I)
_DUPLICATE_LOGS = re.compile(
    r"\b(?:(?:duplicate[ds]?|repeated) logs?(?: (?:records?|entries|messages?|lines?))?|multiple logs? records?)\b",
    re.I,
)
_NON_OBSERVATION = re.compile(
    r"^(?:if\b|(?:desired|intended|ideal|expected) (?:output|result|behaviou?r|outcome)\b)"
    r"|\b(?:could|would|might|may|never|no longer|supposed to|expected to)\b"
    r"|\b(?:do(?:es)? not|did not|doesn't|don't|didn't) (?:return|get|show|have|emit|print)\b",
    re.I,
)


def unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _expected_from_contrast(text: str) -> tuple[str, str] | None:
    if match := _INPUT_CONTRAST.match(text):
        return f"{match['subject']} should accept {match['input']} as input.", match["input"]
    if (match := _OPTION_CONTRAST.search(text)) and match["value"] != match["alternative"]:
        return f"The reported operation should complete without the reported error when {match['condition']}.", match[
            "value"
        ]
    if len(set(_VERSION.findall(text))) >= 2 and re.search(r"\b(?:works|worked)\s+(?:in|on)\b", text, re.I):
        if match := _REGRESSION.search(text):
            return f"Preserve support for {match['subject']} {match['usage']}.", match["subject"]
    return None


def _duplicate_log_example(number: int, lines: list[str], blocks: list[CodeBlock]) -> CodeBlock | None:
    for block in blocks:
        opening = block.start_line - 1
        if opening <= number or block.language.casefold() not in {"", "text", "log", "console"}:
            continue
        between = [line.strip() for line in lines[number : opening - 1] if line.strip()]
        if between and (len(between) != 1 or not re.fullmatch(r"example\s*[:：]?", between[0].replace("**", ""), re.I)):
            continue
        entries = [entry.strip() for entry in block.code.splitlines() if entry.strip()]
        if len(entries) > len(set(entries)):
            return block
    return None


def _reported_actual(
    prose: list[tuple[int, str]], lines: list[str], blocks: list[CodeBlock], title_line: int
) -> tuple[str, list[IssueEvidence]] | None:
    symptoms: list[tuple[int, str, int, CodeBlock | None]] = []
    for number, text in prose:
        if match := _OUTCOME.fullmatch(text):
            diagnostic = match[1].strip("`")
            if _ERROR.fullmatch(diagnostic):
                symptoms.append((3, diagnostic, number, None))
                continue
        for statement in _STATEMENTS.split(text):
            if statement.endswith(("?", "？")) or any(
                pattern.search(statement)
                for pattern in (_REQUEST, _PROPOSAL, _UNCERTAIN, _HYPOTHESIS, _NON_OBSERVATION)
            ):
                continue
            if _NAN_RESULT.search(statement):
                symptoms.append((1, statement, number, None))
            elif _DUPLICATE_LOGS.search(statement) and (example := _duplicate_log_example(number, lines, blocks)):
                symptoms.append((2, statement, number, example))
    if not symptoms:
        return None
    _, actual, number, example = max(symptoms, key=lambda entry: (entry[0], entry[2] != title_line, len(entry[1])))
    evidence = [IssueEvidence(kind="actual", text=lines[number - 1], start_line=number, end_line=number)]
    if example:
        evidence.append(
            IssueEvidence(kind="actual", text=example.code, start_line=example.start_line, end_line=example.end_line)
        )
    return actual, evidence


def parse(raw_issue: str) -> IssueContext:
    issue = IssueContext(raw_issue=raw_issue)
    lines = raw_issue.splitlines()
    title_line = next((number for number, line in enumerate(lines, 1) if line.strip()), 0)
    expected: list[str] = []
    contrasts: list[tuple[str, str, IssueEvidence]] = []
    observed_prose: list[tuple[int, str]] = []
    example_kind = ""
    example_fenced = False

    def record_expected(text: str, line: str, number: int, *, explicit: bool = False) -> None:
        nonlocal example_kind
        for statement in _STATEMENTS.split(text):
            if not statement or (not explicit and not (_REQUEST.search(statement) or _PROPOSAL.search(statement))):
                continue
            if _UNCERTAIN.search(statement) or statement.endswith(("?", "？")):
                kind = "expected_uncertain"
                issue.unknowns.append("Expected behavior is uncertain: " + statement)
            elif _PROPOSAL.search(statement):
                kind = "expected_proposal"
                issue.unknowns.append("Reporter proposal (requires confirmation): " + statement)
            elif not _HYPOTHESIS.search(statement):
                kind = "expected"
                expected.append(statement)
            else:
                continue
            issue.evidence.append(IssueEvidence(kind=kind, text=line, start_line=number, end_line=number))
            if _OUTPUT_LEAD.search(statement):
                example_kind = kind

    section = ""
    section_has_content = False
    fence = ""
    language = ""
    start = 0
    code: list[str] = []
    comment = False
    in_reproduction = False
    explicit_actual = False
    for number, line in enumerate(lines, 1):
        marker = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if marker and not fence:
            fence, language, start = marker[1], marker[2].strip(), number
            example_fenced = True
            continue
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                issue.code_blocks.append(
                    CodeBlock(
                        language=language,
                        code="\n".join(code),
                        start_line=start + 1,
                        end_line=max(start + 1, number - 1),
                    )
                )
                issue.evidence.append(
                    IssueEvidence(
                        kind="code", text="\n".join(code), start_line=start + 1, end_line=max(start + 1, number - 1)
                    )
                )
                kind = example_kind or section
                if kind and code:
                    output = "\n".join(code)
                    if section == kind:
                        section_has_content = True
                    if kind == "expected":
                        expected.append(output)
                    elif kind == "actual":
                        issue.actual = output if issue.actual == "unknown" else issue.actual + "\n" + output
                    elif kind in {"expected_proposal", "expected_uncertain"}:
                        issue.unknowns.append(f"Example for an unconfirmed behavior: {output}")
                    issue.evidence.append(
                        IssueEvidence(
                            kind=kind,
                            text=output,
                            start_line=start + 1,
                            end_line=max(start + 1, number - 1),
                        )
                    )
                fence, code = "", []
            else:
                code.append(line)
            continue
        if comment or "<!--" in line:
            comment = "-->" not in line
            continue
        text = re.sub(r"^\s*(?:#{1,6}\s*|[-*+]\s+)", "", line).strip()
        text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
        if not text:
            if (section == "actual" and issue.actual != "unknown") or (
                section in {"expected", "command", "version"} and section_has_content
            ):
                section = ""
            continue
        if _PLACEHOLDER.fullmatch(text):
            continue
        if example_kind and _OUTPUT_ALTERNATIVE.fullmatch(text):
            example_fenced = False
            if example_kind == "expected":
                expected.append(text)
            issue.evidence.append(IssueEvidence(kind=example_kind, text=line, start_line=number, end_line=number))
            continue
        follows_expected_example_lead = example_kind and not example_fenced
        example_kind, example_fenced = "", False
        heading = re.match(r"^\s*#", line) or re.fullmatch(r"\s*\*\*[^*]+\*\*\s*[:：]?\s*", line)
        repro_heading = bool(_REPRODUCTION.fullmatch(text))
        if heading or repro_heading:
            in_reproduction = repro_heading
        if heading and (_COMMAND_HEADING.fullmatch(text) or _VERSION_HEADING.fullmatch(text)):
            section = "command" if _COMMAND_HEADING.fullmatch(text) else "version"
            section_has_content = False
        elif heading and (output_heading := _TOOL_OUTPUT_HEADING.fullmatch(text)) and (
            output_heading[1] is None
            or any(
                item.kind == "command"
                and re.match(r"^\s*[$>]?\s*" + re.escape(output_heading[1]) + r"\s+", item.text, re.I)
                for item in issue.evidence
            )
        ):
            section = "actual"
            explicit_actual = True
            issue.actual = "unknown"
        elif match := _ACTUAL.match(text):
            section = "actual" if not match[1] else ""
            explicit_actual = True
            issue.actual = match[1] or "unknown"
            if match[1]:
                issue.evidence.append(IssueEvidence(kind="actual", text=line, start_line=number, end_line=number))
        elif match := _EXPECTED.match(text):
            section = "expected" if not match[1] else ""
            section_has_content = False
            record_expected(match[1], line, number, explicit=True)
        elif number == title_line and _TITLE_REQUEST.match(text):
            record_expected(text, line, number, explicit=True)
        else:
            if (
                heading
                or repro_heading
                or re.fullmatch(
                    r"(?:steps to reproduce|to reproduce|versions?|your environment|environment|screenshots|configuration)\s*[:：]?",
                    text,
                    re.I,
                )
            ):
                section = ""
            elif text and section == "expected":
                section_has_content = True
                record_expected(text, line, number, explicit=True)
            elif section in {"actual", "command", "version"}:
                section_has_content = True
                if section == "actual":
                    issue.actual = text if issue.actual == "unknown" else issue.actual + "\n" + text
                issue.evidence.append(IssueEvidence(kind=section, text=line, start_line=number, end_line=number))
            else:
                if not in_reproduction:
                    if not follows_expected_example_lead and not re.match(r"^(?: {4}|\t|\s*\d+[.)]\s)", line):
                        observed_prose.append((number, text))
                    record_expected(text, line, number)
                    if not (_UNCERTAIN.search(text) or _HYPOTHESIS.search(text)) and (
                        contrast := _expected_from_contrast(text)
                    ):
                        contrasts.append(
                            (
                                *contrast,
                                IssueEvidence(kind="expected_inferred", text=line, start_line=number, end_line=number),
                            )
                        )
                for sentence in re.split(r"(?<=[.!?。])\s+", text):
                    if issue.actual == "unknown" and _SYMPTOM.search(sentence):
                        issue.actual = sentence
                        issue.evidence.append(
                            IssueEvidence(kind="actual", text=line, start_line=number, end_line=number)
                        )
        if _CONSTRAINT.search(text) and not (_HYPOTHESIS.search(text) or _UNCERTAIN.search(text)):
            issue.constraints.append(text)
            issue.evidence.append(IssueEvidence(kind="constraint", text=line, start_line=number, end_line=number))
        numbered = re.match(r"^\s*\d+[.)]\s+(.*)", line)
        if numbered or (in_reproduction and not repro_heading and text):
            issue.reproduction_steps.append(numbered[1] if numbered else text)
            issue.evidence.append(
                IssueEvidence(kind="reproduction_step", text=line, start_line=number, end_line=number)
            )
    if fence:
        issue.code_blocks.append(
            CodeBlock(
                language=language, code="\n".join(code), start_line=start + 1, end_line=max(start + 1, len(lines))
            )
        )
        issue.evidence.append(
            IssueEvidence(kind="code", text="\n".join(code), start_line=start + 1, end_line=max(start + 1, len(lines)))
        )
        issue.unknowns.append("Unclosed code fence; snippet may be incomplete.")
    issue.evidence += [
        IssueEvidence(kind="traceback", text=line, start_line=number, end_line=number)
        for number, line in enumerate(lines, 1)
        if re.search(r'Traceback|File "[^"]+", line \d+|\b\w+(?:Error|Exception):', line)
    ]
    non_actual_lines = {
        number
        for item in issue.evidence
        if item.kind in {"expected", "expected_proposal", "expected_uncertain", "command", "version"}
        for number in range(item.start_line, item.end_line + 1)
    }
    errors = [
        (number, line) for number, line in enumerate(lines, 1) if number not in non_actual_lines and _ERROR.match(line)
    ]
    if errors and (not explicit_actual or issue.actual == "unknown"):
        number, line = errors[-1]
        issue.actual = line.strip()
        issue.evidence.append(IssueEvidence(kind="actual", text=line, start_line=number, end_line=number))
    if issue.actual == "unknown" and (
        reported := _reported_actual(observed_prose, lines, issue.code_blocks, title_line)
    ):
        issue.actual, actual_evidence = reported
        issue.evidence.extend(actual_evidence)
    issue.paths = unique(_PATH.findall(raw_issue))
    issue.symbols = unique(
        [name for name in _SYMBOL.findall(raw_issue) if name != "Traceback"] + _INLINE.findall(raw_issue)
    )
    tokens = [
        token
        for token in re.findall(r"[A-Za-z_][A-Za-z_0-9]{2,}|[\u4e00-\u9fff]{2,}", raw_issue)
        if token.lower() not in _STOP
    ]
    issue.keywords = unique(issue.symbols + issue.paths + [word for word, _ in Counter(tokens).most_common(24)])
    issue.constraints = unique(issue.constraints)
    if not expected and contrasts:
        uncertain = [
            item.text.replace("`", "").casefold() for item in issue.evidence if item.kind == "expected_uncertain"
        ]
        for contrast, scope, evidence in contrasts:
            if not any(scope.replace("`", "").casefold() in statement for statement in uncertain):
                expected.append(contrast)
                issue.evidence.append(evidence)
    issue.expected = "\n".join(unique(expected)) or "unknown"
    issue.unknowns = unique(issue.unknowns)
    issue.unknowns += [
        f"{field} behavior is unknown." for field in ("actual", "expected") if getattr(issue, field) == "unknown"
    ]
    if not issue.paths:
        issue.unknowns.append("Affected repository path is unknown.")
    return issue

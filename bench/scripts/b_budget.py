"""One transaction ledger for all paid benchmark arms. Prices in billionths of a US dollar."""

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import requests

MODEL = "gpt-5.4-mini-2026-03-17"
USD = 1_000_000_000
DEFAULT_LIMIT = 13_500_000_000
MAX_FINAL_LIMIT = 14_500_000_000
MAX_EXTENSION_LIMIT = 19_000_000_000
MAX_COMPLETION_LIMIT = 19_500_000_000
EXTENSION_ARMS = ("mini", "SWE-agent", "ABC-Guide-Preview")
MAX_RUN = 600_000_000
MAX_OUTPUT = 1536
URL = "https://api.openai.com/v1/chat/completions"
LOOKUP_DELAYS = (0, 1, 2, 4, 8, 15, 25, 35)


class LimitReached(Exception):
    pass


class ProviderError(Exception):
    pass


def price(prompt: int, cached: int, output: int) -> int:
    if not (0 <= cached <= prompt and output >= 0):
        raise ValueError("Invalid usage counters")
    return 750 * (prompt - cached) + 75 * cached + 4500 * output


def key_from(path: Path) -> str:
    keys = set(re.findall(r"(?<![A-Za-z0-9_-])sk-proj-[a-zA-Z0-9_-]{30,}", path.read_text(encoding="utf-8-sig")))
    if len(keys) != 1:
        raise ValueError("Expected exactly one OpenAI project key in the private configuration")
    return keys.pop()


class Ledger:
    """Reserve before sending. Interrupted or ambiguous requests keep their entire reservation."""

    def __init__(self, root: Path, *, limit: int = DEFAULT_LIMIT):
        if not 0 < limit <= DEFAULT_LIMIT:
            raise ValueError("Invalid total spend cap")
        root.mkdir(exist_ok=True, parents=True)
        self.path = root / "usage.sqlite"
        self.limit = limit
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls(
                id INTEGER PRIMARY KEY, arm TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP,
                request_hash TEXT, state TEXT NOT NULL, amount INTEGER NOT NULL, reserved INTEGER NOT NULL,
                prompt INTEGER DEFAULT 0, cached INTEGER DEFAULT 0, output INTEGER DEFAULT 0, request_id TEXT)""")
            db.execute("CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, cap INTEGER, model TEXT)")
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?,?)", (limit, MODEL))
            if db.execute("SELECT cap,model FROM settings WHERE id=1").fetchone() != (limit, MODEL):
                raise ValueError("Model or cap changed for this ledger")
            db.execute("""CREATE TABLE IF NOT EXISTS final_budget(
                arm TEXT PRIMARY KEY, cap INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("""CREATE TABLE IF NOT EXISTS extension_budget(
                arm TEXT PRIMARY KEY, cap INTEGER NOT NULL, phase TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("""CREATE TABLE IF NOT EXISTS completion_budget(
                arm TEXT PRIMARY KEY, cap INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP)""")

    def connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def authorize_final(self, keys: list[str], *, ceiling: int) -> None:
        """Explicitly allocate a single higher project ceiling to the two frozen joint Test arms only."""
        if self.limit != DEFAULT_LIMIT or not self.limit < ceiling <= MAX_FINAL_LIMIT:
            raise ValueError("Invalid final ceiling")
        if len(keys) != 20 or len(set(keys)) != 20 or any(not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", k) for k in keys):
            raise ValueError("Expected the 20 distinct final instances")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM final_budget LIMIT 1").fetchone():
                raise ValueError("Final allocation already recorded")
            db.executemany(
                "INSERT INTO final_budget(arm,cap) VALUES(?,?)",
                [
                    (f"{group}/{key}/{variant}", ceiling)
                    for group in ("h01", "h01i")
                    for key in keys
                    for variant in ("ABC-Guide", "ABC-Guide-Preview")
                ],
            )

    def authorize_extension(self, keys: list[str], *, ceiling: int, legacy_bc: bool = False) -> None:
        """Authorize one additional roster on the same ledger, including prior costs and open reservations."""
        if self.limit != DEFAULT_LIMIT or not MAX_FINAL_LIMIT < ceiling <= MAX_EXTENSION_LIMIT:
            raise ValueError("Invalid extension ceiling")
        phase, size, variants = ("legacy", 20, ("BC-Guard",)) if legacy_bc else ("supplement", 30, EXTENSION_ARMS)
        if (
            len(keys) != size
            or len(set(keys)) != size
            or any(not re.fullmatch(r"[\w.-]+__[\w.-]+-\d+", k) for k in keys)
        ):
            raise ValueError(f"Expected {size} distinct instances")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM extension_budget WHERE phase=? LIMIT 1", (phase,)).fetchone():
                raise ValueError("Extension allocation already recorded")
            if db.execute("SELECT 1 FROM extension_budget WHERE cap<>? LIMIT 1", (ceiling,)).fetchone():
                raise ValueError("Inconsistent extension ceiling")
            previous = {row[0].split("/")[1] for row in db.execute("SELECT arm FROM final_budget")}
            if legacy_bc and previous != set(keys):
                raise ValueError("Use the same 20 original keys for the BC comparison")
            if not legacy_bc and previous.intersection(keys):
                raise ValueError("Extension overlaps the previous Test cohort")
            db.executemany(
                "INSERT INTO extension_budget(arm,cap,phase) VALUES(?,?,?)",
                [
                    (f"{group}/{key}/{variant}", ceiling, phase)
                    for group in ("h01", "h01i")
                    for key in keys
                    for variant in variants
                ],
            )

    def authorize_completion(self, arms: list[str], *, ceiling: int) -> None:
        """Limit any final allowance to explicitly named, unstarted entries of the existing supplement."""
        if self.limit != DEFAULT_LIMIT or not MAX_EXTENSION_LIMIT < ceiling <= MAX_COMPLETION_LIMIT:
            raise ValueError("Invalid completion ceiling")
        if not arms or len(set(arms)) != len(arms):
            raise ValueError("Expected distinct remaining predictions")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM completion_budget LIMIT 1").fetchone():
                raise ValueError("Completion allocation already recorded")
            approved = {
                arm
                for (arm,) in db.execute(
                    "SELECT arm FROM extension_budget WHERE phase='supplement' AND cap=?", (MAX_EXTENSION_LIMIT,)
                )
            }
            started = {
                arm.partition("/")[2]
                for (arm,) in db.execute("SELECT DISTINCT arm FROM calls WHERE arm LIKE 'h01/%' OR arm LIKE 'h01i/%'")
            }
            if any(
                arm not in approved or not arm.startswith("h01/") or arm.partition("/")[2] in started for arm in arms
            ):
                raise ValueError("Expected unstarted supplement predictions only")
            db.executemany("INSERT INTO completion_budget(arm,cap) VALUES(?,?)", [(arm, ceiling) for arm in arms])

    def reserve(self, arm: str, amount: int, request_hash: str, run_limit: int, *, call_limit: int = 0) -> int:
        if not (arm and amount > 0 and 0 < run_limit <= MAX_RUN):
            raise ValueError("Invalid reservation")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            total, used = db.execute(
                "SELECT COALESCE(sum(amount),0),COALESCE(sum(CASE WHEN arm=? THEN amount END),0) FROM calls",
                (arm,),
            ).fetchone()
            bound = self.limit
            if total + amount > bound and bound == DEFAULT_LIMIT:
                allocation = db.execute("SELECT cap FROM final_budget WHERE arm=?", (arm,)).fetchone()
                if allocation and bound < allocation[0] <= MAX_FINAL_LIMIT:
                    bound = allocation[0]
                if not allocation:
                    extension = db.execute("SELECT cap FROM extension_budget WHERE arm=?", (arm,)).fetchone()
                    if extension and MAX_FINAL_LIMIT < extension[0] <= MAX_EXTENSION_LIMIT:
                        bound = extension[0]
                        if bound == MAX_EXTENSION_LIMIT and total + amount > bound:
                            extra = db.execute("SELECT cap FROM completion_budget WHERE arm=?", (arm,)).fetchone()
                            if extra and bound < extra[0] <= MAX_COMPLETION_LIMIT:
                                bound = extra[0]
            if total + amount > bound or used + amount > run_limit:
                raise LimitReached("Cost reservation would exceed the arm or shared budget")
            if call_limit:
                calls = db.execute("SELECT count(*) FROM calls WHERE arm=? AND state!='rejected'", (arm,)).fetchone()[0]
                if calls >= call_limit:
                    raise LimitReached("No remaining calls in this arm")
            return db.execute(
                "INSERT INTO calls(arm,state,amount,reserved,request_hash) VALUES(?,'reserved',?,?,?)",
                (arm, amount, amount, request_hash),
            ).lastrowid

    def finish(self, ticket: int, usage: dict | None, request_id: str = "") -> int:
        state = "charged" if usage is not None else "rejected"
        prompt = usage["prompt_tokens"] if usage else 0
        cached = ((usage or {}).get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        output = usage["completion_tokens"] if usage else 0
        if usage is not None and not prompt:
            raise ProviderError("Missing usage. Cost reservation retained.")
        cost = price(prompt, cached, output)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            updated = db.execute(
                """UPDATE calls SET state=?,amount=?,prompt=?,cached=?,output=?,request_id=?
                   WHERE id=? AND state='reserved'""",
                (state, cost, prompt, cached, output, request_id, ticket),
            ).rowcount
            if updated != 1:
                raise ValueError("Invalid or settled ticket")
            bound = db.execute("SELECT reserved FROM calls WHERE id=?", (ticket,)).fetchone()[0]
        if cost > bound:
            raise LimitReached("Unexpected token accounting, stop and reconcile spending")
        return cost

    def summary(self, arm: str | None = None) -> dict:
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT state, count(*),sum(amount),sum(prompt),sum(cached),sum(output)
                   FROM calls WHERE (? IS NULL OR arm=?) GROUP BY state""",
                (arm, arm),
            ).fetchall()
        by_state = {state: count for state, count, *_ in rows}
        return {
            "requests": by_state,
            "charged_usd": sum(r[2] for r in rows if r[0] == "charged") / USD,
            "held_usd": sum(r[2] for r in rows if r[0] == "reserved") / USD,
            "input_tokens": sum(r[3] for r in rows),
            "cached_tokens": sum(r[4] for r in rows),
            "output_tokens": sum(r[5] for r in rows),
        }


def body_for(messages: list[dict], tools: list[dict], *, seed: int = 7) -> dict:
    clean = []
    for raw in messages:
        msg = {
            k: v
            for k, v in raw.items()
            if k in {"role", "content", "tool_calls", "tool_call_id", "name"} and v is not None
        }
        parts = msg.get("content")
        if (
            isinstance(parts, list)
            and parts
            and all(
                isinstance(p, dict)
                and set(p) <= {"type", "text", "cache_control"}
                and p.get("type") == "text"
                and isinstance(p.get("text"), str)
                for p in parts
            )
        ):
            msg["content"] = "".join(p["text"] for p in parts)
        if not isinstance(msg.get("content", ""), str):
            raise ValueError("Only text inputs are budgeted")
        if msg.get("tool_calls"):
            msg["tool_calls"] = [
                {
                    "id": t["id"],
                    "type": "function",
                    "function": {"name": t["function"]["name"], "arguments": t["function"]["arguments"]},
                }
                for t in msg["tool_calls"]
            ]
        clean.append(msg)
    if any(t.get("type") != "function" for t in tools):
        raise ValueError("No external paid tools allowed")
    return {
        "model": MODEL,
        "messages": clean,
        "temperature": 0,
        "reasoning_effort": "none",
        "seed": seed,
        "max_completion_tokens": MAX_OUTPUT,
        "store": False,
        "n": 1,
        **({"tools": tools, "tool_choice": "required", "parallel_tool_calls": False} if tools else {}),
    }


def error_detail(response) -> str:
    """Only expose the provider's short enum and parameter. Never echo error messages or headers."""
    try:
        error = response.json()["error"]
    except (ValueError, TypeError, KeyError):
        return ""
    if not isinstance(error, dict):
        return ""
    return "".join(
        f" {field}={value}"
        for field in ("code", "param")
        if isinstance(value := error.get(field), str) and re.fullmatch(r"[a-zA-Z0-9_.]{1,48}", value)
    )


class PaidClient:
    """Pin the provider endpoint. The secret never enters model configuration, agents or containers."""

    def __init__(self, ledger: Ledger, key_file: Path, arm: str, run_limit: int = MAX_RUN, *, call_limit: int = 0):
        self.ledger, self.arm, self.run_limit = ledger, arm, run_limit
        self.call_limit = call_limit
        self._key = key_from(key_file)
        self._session = requests.Session()
        self._ready = False
        self.last_cost = 0.0

    def ensure_ready(self) -> None:
        """Only retry the nonbillable model lookup. Do not replay ambiguous POSTs."""
        if self._ready:
            return
        for delay in LOOKUP_DELAYS:
            if delay:
                time.sleep(delay)
            try:
                response = self._session.get(
                    "https://api.openai.com/v1/models/" + MODEL,
                    headers={"Authorization": "Bearer " + self._key},
                    allow_redirects=False,
                    timeout=(10, 15),
                )
                if response.status_code == 200 and response.json().get("id") == MODEL:
                    self._ready = True
                    return
                if response.status_code < 500:
                    raise ProviderError(f"Model lookup HTTP {response.status_code}" + error_detail(response))
            except (requests.RequestException, ValueError):
                pass
        raise ProviderError("Provider lookup failed. No completion sent.")

    def complete(self, messages: list[dict], tools: list[dict], *, seed: int = 7) -> dict:
        payload = body_for(messages, tools, seed=seed)
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.ensure_ready()
        # One token per UTF-8 byte plus framing is conservative for text-only completions.
        upper_input = len(data) + 4096 + 128 * len(messages)
        reserve = price(upper_input, 0, MAX_OUTPUT)
        ticket = self.ledger.reserve(
            self.arm, reserve, hashlib.sha256(data).hexdigest(), self.run_limit, call_limit=self.call_limit
        )
        try:
            response = self._session.post(
                URL,
                data=data,
                headers={"Authorization": "Bearer " + self._key, "Content-Type": "application/json"},
                allow_redirects=False,
                timeout=(15, 100),
            )
        except (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError) as exc:
            # No response is authoritative on billing. Keep the reservation on any transport error.
            raise ProviderError(f"Transport {type(exc).__name__}. Reservation retained.") from None
        except requests.RequestException:
            raise ProviderError("Request did not complete. Reservation retained.") from None
        request_id = response.headers.get("x-request-id", "")
        if response.status_code != 200:
            if response.status_code in (400, 401, 403, 404, 413, 422, 429):
                self.ledger.finish(ticket, None, request_id)
            raise ProviderError(f"Provider returned HTTP {response.status_code}" + error_detail(response))
        result = response.json()
        if result.get("model") != MODEL or not result.get("usage"):
            raise ProviderError("Model or usage mismatch. Reservation retained.")
        self.last_cost = self.ledger.finish(ticket, result["usage"], request_id) / USD
        return result

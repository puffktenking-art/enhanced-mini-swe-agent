"""Provider configuration, key loading, model discovery, and wire adapters."""
import os
import tomllib
from pathlib import Path
import httpx

PROFILES = ("deepseek", "openai", "opencode", "sophnet", "direct")
OPENCODE_PLACEHOLDER = "PUT_YOUR_OPENCODE_GO_KEY_HERE"
SOPHNET_PLACEHOLDER = "PUT_YOUR_SOPHNET_KEY_HERE"
_NON_CHAT_TOKENS = ("embedding", "rerank", "tts", "whisper", "asr", "image", "ocr", "diffusion", "bge")
_DEEPSEEK_PRIORITY = (
    "deepseek-v4.1-flash-1214",
    "deepseek-v4.1-flash",
    "deepseek-v4.1",
    "deepseek-v4-flash",
    "deepseek-v4",
    "deepseek-v3.2",
    "deepseek-v3.1",
    "deepseek-v3",
    "deepseek-chat",
    "deepseek",
)


def _load_chat_profile(root, folder_name, profile_name, settings):
    folder = root.parent / "config" / folder_name
    cfg = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8-sig"))
    rates = cfg.get("rates")
    settings.update(
        model=cfg["model"],
        model_family=cfg.get("model_family", ""),
        api_profile=profile_name,
        api_base=cfg["base_url"].rstrip("/"),
        wire_api=cfg.get("wire_api", "chat"),
        review_model=cfg.get("review_model", ""),
        pricing="configured" if rates else "reference",
    )
    if rates:
        settings.update(peak=rates, off_peak=rates)


def configure(root, settings, profile):
    if profile == "direct":
        return
    if profile == "opencode":
        _load_chat_profile(root, "opencode-go", "opencode", settings)
        return
    if profile == "sophnet":
        _load_chat_profile(root, "sophnet", "sophnet", settings)
        return
    folder = root.parent / "config" / "codex-api"
    base = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8-sig"))
    provider = base["model_providers"][base["model_provider"]]
    if provider["wire_api"] != "responses":
        raise ValueError("The shared experiment provider must use the Responses API")
    model = tomllib.loads((folder / f"{profile}.config.toml").read_text(encoding="utf-8-sig"))["model"]
    rates = settings.get("proxy_rates", {}).get(profile)
    settings.update(model=model, api_profile=profile, api_base=provider["base_url"],
                    wire_api=provider["wire_api"], pricing="configured" if rates else "reference")
    if rates:
        settings.update(peak=rates, off_peak=rates)


def _read_env_or_file(env_name, path, placeholder, label):
    key = os.getenv(env_name, "").strip()
    if not key:
        try:
            key = path.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeError):
            key = ""
    if not key or key == placeholder or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError(f"Fill in your {label} API key in {path} (or set {env_name})")
    return key


def read_opencode_key(root):
    return _read_env_or_file("OPENCODE_API_KEY", root.parent / "config" / "opencode-go" / "opencode.key",
                             OPENCODE_PLACEHOLDER, "OpenCode Go")


def read_sophnet_key(root):
    return _read_env_or_file("SOPHNET_API_KEY", root.parent / "config" / "sophnet" / "sophnet.key",
                             SOPHNET_PLACEHOLDER, "SophNet")


def read_proxy_key(root):
    path = root.parent / "config" / "codex-api" / "secrets" / "sub2api.key"
    try:
        key = path.read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeError):
        key = ""
    if not key or any(not 33 <= ord(c) <= 126 for c in key):
        raise ValueError(f"Fill in one Sub2API key in {path}")
    return key


def read_api_key(root, cfg):
    profile = cfg.get("api_profile")
    if profile == "opencode":
        return read_opencode_key(root)
    if profile == "sophnet":
        return read_sophnet_key(root)
    if cfg.get("api_base"):
        return read_proxy_key(root)
    from .deepseek import read_key
    return read_key(root)


def list_models(cfg, key, transport=None):
    base_url = (cfg.get("api_base") or "https://api.deepseek.com").rstrip("/")
    headers = {"Authorization": "Bearer " + key}
    with httpx.Client(trust_env=False, transport=transport, timeout=20) as client:
        resp = client.get(base_url + "/models", headers=headers)
    if resp.status_code != 200:
        raise ValueError(f"Model listing HTTP {resp.status_code} from {base_url}/models: {resp.text[:300]}")
    data = resp.json().get("data") or []
    return sorted({m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]})


def _model_rank(model_id):
    low = model_id.lower()
    if any(tok in low for tok in _NON_CHAT_TOKENS) or "vl" in low.split("-"):
        return (99, 0, low)
    for idx, pat in enumerate(_DEEPSEEK_PRIORITY):
        if pat in low:
            is_reasoner = 1 if ("r1" in low or "reasoner" in low) else 0
            return (0, idx * 2 + is_reasoner, low)
    return (1, 0, low)


def resolve_auto_model(cfg, key, transport=None):
    current = (cfg.get("model") or "").strip()
    if current and current.lower() != "auto":
        return current, []
    models = list_models(cfg, key, transport=transport)
    if not models:
        raise ValueError("No authorized models returned by provider /models endpoint. Set an explicit model ID.")
    family = (cfg.get("model_family") or "").strip().lower()
    pool = [m for m in models if not family or family in m.lower()]
    if not pool:
        raise ValueError(
            f"No authorized '{family}' model found in /models ({', '.join(models[:10])}). Set -Model explicitly."
        )
    chosen = min(pool, key=_model_rank)
    if _model_rank(chosen)[0] >= 99:
        raise ValueError(f"No chat-capable model found among: {', '.join(pool)}")
    cfg["model"] = chosen
    return chosen, models


class ResponsesWire:
    """Convert tool calls at the boundary and retain returned reasoning for the next request."""

    def __init__(self):
        self.turns = {}

    def encode(self, chat):
        items = []
        for msg in chat["messages"]:
            role, content = msg["role"], msg.get("content") or ""
            calls = msg.get("tool_calls") or []
            if role == "tool":
                items.append(dict(type="function_call_output", call_id=msg["tool_call_id"], output=content))
            elif role == "assistant" and calls and calls[0]["id"] in self.turns:
                items.extend(self.turns[calls[0]["id"]])
            else:
                if content or not calls:
                    items.append(dict(role=role, content=content))
                items.extend(dict(type="function_call", call_id=c["id"], **c["function"]) for c in calls)
        return dict(model=chat["model"], input=items, store=False,
                    tools=[dict(type="function", strict=False, **t["function"]) for t in chat["tools"]],
                    tool_choice=chat["tool_choice"], max_output_tokens=chat["max_tokens"],
                    include=["reasoning.encrypted_content"])

    def decode(self, response):
        output = response["output"]
        calls = [
            dict(id=item["call_id"], type="function",
                 function=dict(name=item["name"], arguments=item["arguments"]))
            for item in output if item["type"] == "function_call"
        ]
        incomplete = response.get("status") == "incomplete"
        if calls and not incomplete:
            self.turns[calls[0]["id"]] = [item for item in output if item["type"] in
                                        {"message", "function_call", "reasoning"}]
        text = "".join(piece.get("text") or piece.get("refusal") or ""
                       for item in output if item["type"] == "message"
                       for piece in item.get("content", []))
        usage = response["usage"]
        details = usage.get("input_tokens_details") or {}
        return dict(
            model=response["model"],
            usage=dict(prompt_tokens=usage["input_tokens"], completion_tokens=usage["output_tokens"],
                       prompt_cache_hit_tokens=details.get("cached_tokens", 0)),
            choices=[dict(message=dict(role="assistant", content=text, tool_calls=[] if incomplete else calls),
                          finish_reason="length" if incomplete else "tool_calls" if calls else "stop")],
        )

"""LLM endpoint builders. API keys come from environment variables
(DASHSCOPE_API_KEY / DEEPSEEK_API_KEY); as a convenience for local runs a
gitignored `secrets/<name>_key.txt` file is read when the variable is unset.

Note: some corporate proxies interfere with these endpoints; if calls hang,
try stripping HTTP_PROXY/HTTPS_PROXY from the process environment.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_deepseek_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key.strip()
    f = REPO_ROOT / "secrets" / "deepseek_key.txt"
    if f.exists():
        return f.read_text().strip()
    raise SystemExit("Set DEEPSEEK_API_KEY or put the key in secrets/deepseek_key.txt")


def build_deepseek_model(temperature: float = 0.6):
    """ChatOpenAI pointed at DeepSeek's official OpenAI-compatible endpoint
    (model id "deepseek-chat", which the endpoint resolves to its current
    chat model). Supports tool-calling, which the deepagents
    orchestrator/subagent models require. The default entry point uses
    build_dashscope_model instead."""
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model="deepseek-chat",
        base_url="https://api.deepseek.com",
        api_key=load_deepseek_key(),
        temperature=temperature,
        # DeepSeek returns 503 "Service is too busy" under load, which has
        # aborted long runs. The openai client auto-retries 5xx/429
        # with backoff; the default 2 attempts wasn't enough to ride it out.
        max_retries=8,
    )


# ---------------------------------------------------------------------------
# Aliyun DashScope (Model Studio) -- one OpenAI-compatible endpoint hosting
# all three backbones with chat + tool-calling.
# ---------------------------------------------------------------------------
DASHSCOPE_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"

# Backbone name -> DashScope model id (the served variant of each family)
BACKBONES = {
    "deepseek-v3.2": "deepseek-v3.2",
    "qwen3.5": "qwen3.5-flash",
    "kimi-k2.5": "kimi-k2.5",
}


def load_aliyun_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY")
    if key:
        return key.strip()
    f = REPO_ROOT / "secrets" / "aliyun_key.txt"
    if f.exists():
        text = f.read_text().strip()
        return text.split("=", 1)[-1].strip().rstrip(";") if "=" in text else text
    raise SystemExit("Set DASHSCOPE_API_KEY or put the key in secrets/aliyun_key.txt")


def build_dashscope_model(backbone: str, temperature: float = 0.6):
    """ChatOpenAI on the DashScope compatible-mode endpoint for one of the
    paper's 3 backbones ('deepseek-v3.2' | 'qwen3.5' | 'kimi-k2.5', or a raw
    DashScope model id). kimi defaults to thinking mode on DashScope -- we
    disable it so tool-calling latency and
    token budgets stay sane."""
    from langchain_openai import ChatOpenAI

    model_id = BACKBONES.get(backbone, backbone)
    extra_body = {}
    if model_id.startswith("kimi"):
        extra_body["thinking"] = {"type": "disabled"}
    return ChatOpenAI(
        model=model_id,
        base_url=DASHSCOPE_BASE_URL,
        api_key=load_aliyun_key(),
        temperature=temperature,
        max_retries=8,
        extra_body=extra_body or None,
    )

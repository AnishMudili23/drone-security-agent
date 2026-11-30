"""LLM factory: local Ollama chat model, or None when unavailable.

Everything that uses the LLM has a deterministic fallback, so the system keeps
alerting and answering basic questions even if the model server is down -
important for a security product.
"""
from __future__ import annotations

import json
import urllib.request

from .config import settings


def ollama_models(url: str | None = None, timeout: float = 2.0) -> list[str]:
    try:
        with urllib.request.urlopen(f"{(url or settings.ollama_url).rstrip('/')}/api/tags", timeout=timeout) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return []


def get_llm(model: str | None = None, temperature: float = 0.1):
    """Return a LangChain ChatOllama, or None if Ollama/model/langchain-ollama is missing."""
    if not settings.use_llm:
        return None
    model = model or settings.llm_model
    available = ollama_models()
    if not any(m == model or m.startswith(model + ":") for m in available):
        return None  # Ollama not running or model not pulled
    try:
        from langchain_ollama import ChatOllama
    except ImportError:
        return None
    return ChatOllama(model=model, base_url=settings.ollama_url, temperature=temperature, num_ctx=8192)

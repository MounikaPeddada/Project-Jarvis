"""Jarvis local Ollama brain with optional latency recording.

Preserves Jarvis's environment-configured model, 3072-token context window,
30-minute keep-alive, timeout/error handling, chat history, and warm-up.
Latency records are written by tools.metrics when that module is available.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Optional

import requests
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
MODEL = os.getenv("OLLAMA_MODEL", "qwen3:4b")
CONNECT_TIMEOUT = float(os.getenv("OLLAMA_CONNECT_TIMEOUT", "3"))
READ_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "120"))
KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "3072"))


class BrainOfflineError(RuntimeError):
    """Raised when the local Ollama server or configured model is unavailable."""


def check_server() -> None:
    """Verify that Ollama responds and the configured model is installed."""
    try:
        response = requests.get(f"{OLLAMA_URL}/api/tags", timeout=CONNECT_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        raise BrainOfflineError(
            f"Ollama is not responding at {OLLAMA_URL}. Start Ollama and try again."
        ) from exc
    except ValueError as exc:
        raise BrainOfflineError("Ollama returned an invalid response from /api/tags.") from exc

    installed = {item.get("name", "") for item in data.get("models", [])}
    if MODEL not in installed and f"{MODEL}:latest" not in installed:
        raise BrainOfflineError(f"Model '{MODEL}' is not installed. Run: ollama pull {MODEL}")


def call_llm(
    prompt: str,
    system: Optional[str] = None,
    history: Optional[list] = None,
    temperature: float = 0.2,
    max_tokens: int = 300,
) -> str:
    """Send a prompt to Ollama and return reply text.

    history, when supplied, must contain dictionaries with role (user/assistant)
    and content (string), ordered oldest first. The current prompt is appended.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Prompt must be a non-empty string")
    if not isinstance(max_tokens, int) or max_tokens <= 0:
        raise ValueError("max_tokens must be a positive integer")

    messages = []
    if system:
        messages.append({"role": "system", "content": system})

    if history:
        for turn in history:
            if not isinstance(turn, dict):
                raise ValueError("Each history turn must be a dictionary")
            role, content = turn.get("role"), turn.get("content")
            if role not in ("user", "assistant") or not isinstance(content, str):
                raise ValueError("History turns must have role 'user'/'assistant' and string content")
            messages.append({"role": role, "content": content})

    messages.append({"role": "user", "content": prompt})
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "keep_alive": KEEP_ALIVE,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
            "num_ctx": NUM_CTX,
        },
    }

    start = time.perf_counter()
    try:
        response = requests.post(
            f"{OLLAMA_URL}/api/chat",
            json=payload,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
        response.raise_for_status()
    except requests.exceptions.ConnectionError as exc:
        raise BrainOfflineError(
            f"Ollama is not responding at {OLLAMA_URL}. Start Ollama and try again."
        ) from exc
    except requests.exceptions.Timeout as exc:
        raise BrainOfflineError(f"Ollama did not respond within {READ_TIMEOUT:.0f}s.") from exc
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        body = exc.response.text[:300] if exc.response is not None else str(exc)
        if status == 404:
            raise BrainOfflineError(f"Model '{MODEL}' not found. Run: ollama pull {MODEL}") from exc
        raise RuntimeError(f"Ollama HTTP error {status}: {body}") from exc
    except requests.exceptions.RequestException as exc:
        raise BrainOfflineError(f"Ollama request failed: {exc}") from exc

    elapsed_s = time.perf_counter() - start
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("Ollama returned invalid JSON.") from exc

    try:
        reply = data["message"]["content"].strip()
    except (KeyError, TypeError, AttributeError) as exc:
        raise RuntimeError("Ollama response did not contain message content.") from exc

    logger.info("Local LLM replied in %.2fs", elapsed_s)
    _record_timing(data, elapsed_s)
    return reply


def _record_timing(data: dict, elapsed_s: float) -> None:
    """Record Ollama timing metadata, if the metrics module is available; never break inference."""
    try:
        from tools import metrics

        ns_to_ms = lambda value: round((value or 0) / 1_000_000, 1)
        metrics.record(
            "llm",
            elapsed_s * 1000,
            load_ms=ns_to_ms(data.get("load_duration")),
            prompt_tokens=data.get("prompt_eval_count"),
            prompt_ms=ns_to_ms(data.get("prompt_eval_duration")),
            gen_tokens=data.get("eval_count"),
            gen_ms=ns_to_ms(data.get("eval_duration")),
        )
    except Exception:
        # Metrics are intentionally best-effort; they must never interrupt Jarvis.
        logger.debug("LLM timing could not be recorded", exc_info=True)


def warm_up() -> None:
    """Load the model into memory with a tiny generation, without propagating failures."""
    try:
        logger.info("Warming up local model...")
        start = time.perf_counter()
        call_llm("hi", max_tokens=1)
        logger.info("Model warm-up completed in %.2fs", time.perf_counter() - start)
    except Exception as exc:
        logger.warning("Model warm-up failed: %s", exc)

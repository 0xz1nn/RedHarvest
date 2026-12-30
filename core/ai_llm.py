"""Provider-agnostic LLM client: OpenAI-compatible chat completions.

Any endpoint that speaks POST <base_url>/chat/completions works (TokenRouter,
DeepSeek, OpenRouter, Together, local vLLM/Ollama, ...). Handles reasoning
models (content + reasoning_content), 429/5xx retries with backoff, and robust
JSON-object extraction from model output.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

import httpx

from . import ai_health


class LLMError(RuntimeError):
    """Raised when the LLM call fails (after retries for retryable errors)."""

    def __init__(self, message: str, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def chat_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def models_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ""
    for suffix in ("/chat/completions", "/completions"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    if base.endswith("/models"):
        return base
    return base + "/models"


_QUOTA_HINTS = (
    "quota", "insufficient", "balance", "credit", "billing", "payment required",
    "out of tokens", "usage limit", "limit exceeded", "token limit", "exceeded your",
)


def _looks_like_quota(detail: str) -> bool:
    low = (detail or "").lower()
    return any(h in low for h in _QUOTA_HINTS)


def _error_detail(resp: Any) -> str:
    try:
        data = resp.json()
    except Exception:
        return (getattr(resp, "text", "") or "")[:200]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or ""
            if msg:
                return str(msg)[:240]
        if isinstance(err, str) and err:
            return err[:240]
        if data.get("message"):
            return str(data["message"])[:240]
    return str(data)[:200]


def _retry_after(resp: Any) -> float | None:
    try:
        raw = (getattr(resp, "headers", {}) or {}).get("retry-after")
    except Exception:
        raw = None
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                parts.append(p["text"])
            elif isinstance(p, str):
                parts.append(p)
        return "".join(parts)
    return ""


def extract_json_object(text: str) -> dict | None:
    """Extract the first valid JSON object from model output (tolerates fences/prose)."""
    if not text or not isinstance(text, str):
        return None
    t = text.strip()
    if t.startswith("```"):
        lines = t.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        t = "\n".join(lines).strip()
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = t.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(t)):
            ch = t[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            obj = json.loads(t[start:i + 1])
                            if isinstance(obj, dict):
                                return obj
                        except Exception:
                            pass
                        break
        start = t.find("{", start + 1)
    return None


class LLMClient:
    """Minimal OpenAI-compatible client with retry/backoff."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "",
        timeout: float = 90,
        max_tokens: int = 2000,
        temperature: float = 0,
        max_retries: int = 4,
        retry_base_seconds: float = 2.5,
        retry_max_seconds: float = 25.0,
        sleep: Callable[[float], None] | None = None,
        transport: httpx.BaseTransport | None = None,
        track: bool = True,
    ):
        self.base_url = (base_url or "").strip()
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.timeout = float(timeout)
        self.max_tokens = int(max_tokens)
        self.temperature = float(temperature)
        self.max_retries = max(0, int(max_retries))
        self.retry_base_seconds = max(0.0, float(retry_base_seconds))
        self.retry_max_seconds = max(0.0, float(retry_max_seconds))
        self.sleep = sleep or time.sleep
        self.transport = transport
        self.track = bool(track)

    @classmethod
    def from_settings(cls, cfg: dict, **kwargs: Any) -> "LLMClient":
        return cls(
            base_url=cfg.get("base_url", ""),
            api_key=cfg.get("api_key", ""),
            model=cfg.get("model", ""),
            timeout=cfg.get("timeout", 90),
            max_tokens=cfg.get("max_tokens", 2000),
            temperature=cfg.get("temperature", 0),
            max_retries=cfg.get("max_retries", 4),
            retry_base_seconds=cfg.get("retry_base_seconds", 2.5),
            **kwargs,
        )

    def chat(
        self,
        messages: list[dict],
        *,
        response_format: str | None = "json_object",
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> dict:
        """POST chat/completions with retries. Returns {content, reasoning, usage, model}.

        Records success/failure into ``data/ai_health.json`` (when tracking is
        enabled) so the UI can surface expired keys and exhausted quotas.
        """
        t0 = time.monotonic()
        try:
            result = self._chat(
                messages,
                response_format=response_format,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except LLMError as exc:
            if self.track:
                try:
                    ai_health.record_failure("llm", exc)
                except Exception:
                    pass
            raise
        if self.track:
            try:
                ai_health.record_success(
                    "llm",
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    detail=str(result.get("model") or self.model),
                )
            except Exception:
                pass
        return result

    def _chat(
        self,
        messages: list[dict],
        *,
        response_format: str | None = "json_object",
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> dict:
        if not self.base_url:
            raise LLMError("LLM base_url is not configured")
        if not self.model:
            raise LLMError("LLM model is not configured")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "temperature": self.temperature if temperature is None else float(temperature),
            "max_tokens": int(max_tokens if max_tokens is not None else self.max_tokens),
        }
        if response_format:
            payload["response_format"] = {"type": response_format}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        url = chat_url(self.base_url)

        last_err: LLMError | None = None
        for attempt in range(self.max_retries + 1):
            wait_s = 0.0
            try:
                with httpx.Client(timeout=httpx.Timeout(self.timeout, connect=15.0), transport=self.transport) as client:
                    resp = client.post(url, headers=headers, json=payload)
            except httpx.TimeoutException:
                last_err = LLMError(f"LLM request timed out after {self.timeout:g}s", retryable=True)
            except httpx.HTTPError as exc:
                last_err = LLMError(f"LLM request failed: {type(exc).__name__}: {exc}", retryable=True)
            else:
                if resp.status_code == 200:
                    return self._parse_response(resp)
                detail = _error_detail(resp)
                # 429 with a quota/balance message is not a transient rate-limit:
                # retrying only burns time, so surface it immediately.
                quota_stall = resp.status_code == 429 and _looks_like_quota(detail)
                retryable = (resp.status_code in (408, 409, 425, 429) or 500 <= resp.status_code < 600) and not quota_stall
                if not retryable:
                    raise LLMError(f"LLM HTTP {resp.status_code}: {detail}", status=resp.status_code, retryable=False)
                last_err = LLMError(f"LLM HTTP {resp.status_code}: {detail}", status=resp.status_code, retryable=True)
                ra = _retry_after(resp)
                backoff = min(self.retry_max_seconds, self.retry_base_seconds * (2 ** attempt))
                wait_s = min(self.retry_max_seconds, ra) if ra is not None else backoff
            if attempt < self.max_retries:
                if wait_s <= 0 and last_err is not None and last_err.status is None:
                    wait_s = min(self.retry_max_seconds, self.retry_base_seconds * (2 ** attempt))
                if wait_s > 0:
                    self.sleep(wait_s)
        raise last_err or LLMError("LLM request failed")

    def _parse_response(self, resp: Any) -> dict:
        try:
            data = resp.json()
        except Exception:
            raise LLMError(f"LLM returned invalid JSON envelope: {(getattr(resp, 'text', '') or '')[:160]}")
        if not isinstance(data, dict):
            raise LLMError("LLM response was not a JSON object")
        if data.get("error"):
            raise LLMError(f"LLM error: {_error_detail(resp)}")
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise LLMError("LLM response has no choices")
        msg = choices[0].get("message") or {}
        if not isinstance(msg, dict):
            msg = {}
        content = _content_text(msg.get("content")).strip()
        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
        if not isinstance(reasoning, str):
            reasoning = str(reasoning)
        return {
            "content": content,
            "reasoning": reasoning.strip(),
            "usage": data.get("usage") or {},
            "model": data.get("model") or self.model,
        }

    def chat_json(self, messages: list[dict], **kwargs: Any) -> dict:
        """Chat and return the parsed JSON object from the reply."""
        res = self.chat(messages, response_format=kwargs.pop("response_format", "json_object"), **kwargs)
        obj = extract_json_object(res.get("content", ""))
        if obj is None and not res.get("content"):
            obj = extract_json_object(res.get("reasoning", ""))
        if obj is None:
            snippet = (res.get("content") or res.get("reasoning") or "")[:160]
            raise LLMError(f"LLM did not return a valid JSON object: {snippet!r}")
        return obj


def _needs_key_error(cfg: dict) -> str:
    if cfg.get("api_key") or cfg.get("allow_keyless"):
        return ""
    low = str(cfg.get("base_url") or "").lower()
    if any(h in low for h in ("://localhost", "://127.0.0.1", "://[::1]")):
        return ""
    return "missing API key"


def list_models(cfg: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """Ask an OpenAI-compatible endpoint which models it serves (no secret echoed)."""
    if not cfg.get("base_url"):
        raise LLMError("missing base_url")
    url = models_url(cfg["base_url"])
    headers = {"Accept": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    timeout = float(cfg.get("timeout") or 30)
    try:
        with httpx.Client(
            timeout=httpx.Timeout(min(timeout, 30.0), connect=10.0), transport=transport
        ) as client:
            resp = client.get(url, headers=headers)
    except httpx.TimeoutException:
        raise LLMError(f"LLM request timed out after {timeout:g}s")
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed: {type(exc).__name__}: {exc}")
    if resp.status_code != 200:
        raise LLMError(f"LLM HTTP {resp.status_code}: {_error_detail(resp)}", status=resp.status_code)
    try:
        data = resp.json()
    except Exception:
        raise LLMError("LLM returned invalid JSON for /models")
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) and isinstance(data, dict):
        rows = data.get("models")
    ids: list[str] = []
    for row in rows or []:
        if isinstance(row, dict):
            mid = row.get("id") or row.get("name") or row.get("model")
        else:
            mid = row
        if isinstance(mid, str) and mid.strip() and mid.strip() not in ids:
            ids.append(mid.strip())
    ids.sort()
    return {"ok": True, "models": ids, "count": len(ids), "current": str(cfg.get("model") or "")}


def test_llm(cfg: dict) -> dict:
    """Send a tiny prompt to verify credentials/endpoint/model. Raises on failure."""
    err = _needs_key_error(cfg)
    if err:
        raise LLMError(err)
    if not cfg.get("base_url"):
        raise LLMError("missing base_url")
    if not cfg.get("model"):
        raise LLMError("missing model")
    client = LLMClient.from_settings(cfg)
    t0 = time.monotonic()
    res = client.chat(
        [{"role": "user", "content": "Reply with the single word: pong"}],
        response_format=None,
        max_tokens=512,
        temperature=0,
    )
    latency_ms = int((time.monotonic() - t0) * 1000)
    reply = (res.get("content") or "").strip()
    return {
        "ok": True,
        "latency_ms": latency_ms,
        "model": res.get("model") or cfg.get("model", ""),
        "reply": reply[:80],
    }

import asyncio
import json
import os
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import litellm

DEFAULT_BASE_URL = "https://opencode.ai/inference/go/openai/v1"
DEFAULT_BUDGET_USD = 10.0
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.5
_MISSING = object()


class BudgetExceededError(RuntimeError):
    pass


def _parse_budget(raw: str | None) -> float:
    if raw is None or raw == "":
        return DEFAULT_BUDGET_USD
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(
            f"AGENT_BENCH_BUDGET_USD must be a number, got {raw!r}"
        ) from exc
    if not value > 0:
        raise ValueError(
            f"AGENT_BENCH_BUDGET_USD must be greater than 0, got {raw!r}"
        )
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str | None = field(
        default_factory=lambda: os.getenv("OPENCODE_API_KEY") or None
    )
    base_url: str = field(
        default_factory=lambda: os.getenv("OPENCODE_GO_BASE_URL")
        or DEFAULT_BASE_URL
    )
    budget_usd: float = field(
        default_factory=lambda: _parse_budget(
            os.getenv("AGENT_BENCH_BUDGET_USD")
        )
    )

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None
    ) -> "Settings":
        env = os.environ if environ is None else environ
        return cls(
            api_key=env.get("OPENCODE_API_KEY") or None,
            base_url=env.get("OPENCODE_GO_BASE_URL")
            or DEFAULT_BASE_URL,
            budget_usd=_parse_budget(env.get("AGENT_BENCH_BUDGET_USD")),
        )


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelResponse:
    model: str
    text: str
    tool_calls: tuple[ToolCall, ...]
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    billed_usd: float
    allowance_usd: float
    latency_ms: float
    finish_reason: str | None


class BudgetTracker:
    """In-flight parallel calls can overshoot slightly."""

    def __init__(self, cap_usd: float) -> None:
        if not cap_usd > 0:
            raise ValueError("cap_usd must be greater than 0")
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        self.billed_usd = 0.0
        self.allowance_usd = 0.0
        self._lock = threading.Lock()

    @property
    def remaining_usd(self) -> float:
        return self.cap_usd - self.spent_usd

    def ensure_available(self) -> None:
        with self._lock:
            if self.spent_usd >= self.cap_usd:
                raise BudgetExceededError(
                    f"budget cap {self.cap_usd} already reached"
                )

    def record(
        self,
        *,
        cost_usd: float,
        billed_usd: float = 0.0,
        allowance_usd: float = 0.0,
    ) -> None:
        with self._lock:
            self.spent_usd += cost_usd
            self.billed_usd += billed_usd
            self.allowance_usd += allowance_usd


def _get(obj: Any, key: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        return obj.get(key)
    value = getattr(obj, key, _MISSING)
    if value is not _MISSING:
        return value
    extra = getattr(obj, "model_extra", None)
    if isinstance(extra, Mapping):
        return extra.get(key)
    return None


def _as_float(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _as_int(value: Any) -> int:
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _str_or_empty(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    return str(value)


def _argument_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return json.dumps(value)
    return str(value)


def _parse_usage(response: Any) -> tuple[int, int, float, Any, float]:
    usage = _get(response, "usage")
    if usage is None:
        return 0, 0, 0.0, None, 0.0
    opencode = _get(usage, "opencode")
    list_cost = _get(opencode, "list_cost")
    if list_cost is None:
        list_cost = _get(usage, "list_cost")
    allowance = _get(opencode, "allowance")
    if allowance is None:
        allowance = _get(usage, "allowance")
    return (
        _as_int(_get(usage, "prompt_tokens")),
        _as_int(_get(usage, "completion_tokens")),
        _as_float(_get(usage, "cost")),
        list_cost,
        _as_float(allowance),
    )


def _first_choice(response: Any) -> Any:
    choices = _get(response, "choices")
    if choices:
        return choices[0]
    return None


def _message(choice: Any) -> Any:
    message = _get(choice, "message")
    if message is not None:
        return message
    return choice


def _text(message: Any) -> str:
    content = _get(message, "content")
    if isinstance(content, str):
        return content
    return ""


def _tool_call(raw: Any) -> ToolCall:
    function = _get(raw, "function")
    name = _get(function, "name")
    if name is None:
        name = _get(raw, "name")
    arguments = _get(function, "arguments")
    if arguments is None:
        arguments = _get(raw, "arguments")
    return ToolCall(
        id=_str_or_empty(_get(raw, "id")),
        name=_str_or_empty(name),
        arguments=_argument_str(arguments),
    )


def _tool_calls(message: Any) -> tuple[ToolCall, ...]:
    raw = _get(message, "tool_calls")
    if not raw:
        return ()
    return tuple(_tool_call(item) for item in raw)


def _to_response(
    raw: Any, model: str, latency_ms: float
) -> ModelResponse:
    choice = _first_choice(raw)
    message = _message(choice)
    prompt, completion, billed, list_cost, allowance = _parse_usage(
        raw
    )
    # Go bills 0 within limits, so fall back to allowance for the cap basis.
    cost = (
        _as_float(list_cost)
        if list_cost is not None
        else max(billed, allowance)
    )
    return ModelResponse(
        model=_optional_str(_get(raw, "model")) or model,
        text=_text(message),
        tool_calls=_tool_calls(message),
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost_usd=cost,
        billed_usd=billed,
        allowance_usd=allowance,
        latency_ms=latency_ms,
        finish_reason=_optional_str(_get(choice, "finish_reason")),
    )


def _build_kwargs(
    model: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    settings: Settings,
    tools: Sequence[Mapping[str, Any]] | None,
    session_id: str | None,
    max_tokens: int | None,
    temperature: float | None,
    seed: int | None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": f"openai/{model}",
        "messages": messages,
        "api_base": settings.base_url,
        "api_key": settings.api_key,
        "timeout": 120,
        "extra_headers": {
            "x-opencode-session": session_id or "agent-bench",
            "User-Agent": "agent-bench/0.1",
        },
    }
    if tools is not None:
        kwargs["tools"] = tools
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if temperature is not None:
        kwargs["temperature"] = temperature
    if seed is not None:
        kwargs["seed"] = seed
    return kwargs


async def call_model(
    model: str,
    messages: Sequence[Mapping[str, Any]],
    *,
    tracker: BudgetTracker,
    settings: Settings | None = None,
    tools: Sequence[Mapping[str, Any]] | None = None,
    session_id: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
    seed: int | None = None,
) -> ModelResponse:
    """Provider support for seed and temperature varies; both pass through."""
    effective = settings if settings is not None else Settings.from_env()
    tracker.ensure_available()
    kwargs = _build_kwargs(
        model,
        messages,
        settings=effective,
        tools=tools,
        session_id=session_id,
        max_tokens=max_tokens,
        temperature=temperature,
        seed=seed,
    )
    started = time.monotonic()
    raw: Any = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            raw = await litellm.acompletion(**kwargs)
            break
        except BudgetExceededError:
            raise
        except Exception:
            if attempt >= MAX_ATTEMPTS:
                raise
            if RETRY_BACKOFF_SECONDS:
                await asyncio.sleep(RETRY_BACKOFF_SECONDS * attempt)
    latency_ms = (time.monotonic() - started) * 1000
    response = _to_response(raw, model, latency_ms)
    tracker.record(
        cost_usd=response.cost_usd,
        billed_usd=response.billed_usd,
        allowance_usd=response.allowance_usd,
    )
    return response

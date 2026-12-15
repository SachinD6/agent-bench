import asyncio
from types import SimpleNamespace

import litellm
import pytest

from harness import models
from harness.models import (
    BudgetExceededError,
    BudgetTracker,
    Settings,
    call_model,
)


def _response(text="hello"):
    return SimpleNamespace(
        model="deepseek-v4.1-flash",
        choices=[
            SimpleNamespace(
                finish_reason="tool_calls",
                message=SimpleNamespace(
                    content=text,
                    tool_calls=[
                        SimpleNamespace(
                            id="call_1",
                            function=SimpleNamespace(
                                name="lookup",
                                arguments='{"city":"paris"}',
                            ),
                        )
                    ],
                ),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=11,
            completion_tokens=7,
            cost=0.0,
            opencode={"list_cost": 0.25, "allowance": 0.25},
        ),
    )


def _no_tools_response(text="ok"):
    return SimpleNamespace(
        model="deepseek-v4.1-flash",
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content=text, tool_calls=[]),
            )
        ],
        usage=SimpleNamespace(
            prompt_tokens=3,
            completion_tokens=2,
            cost=0.0,
            opencode={"allowance": 0.1},
        ),
    )


def test_call_returns_text_tool_call_tokens_and_records_spend(monkeypatch):
    monkeypatch.setattr(models, "RETRY_BACKOFF_SECONDS", 0)
    seen = {}

    async def fake(**kwargs):
        seen.update(kwargs)
        return _response()

    monkeypatch.setattr(litellm, "acompletion", fake)
    tracker = BudgetTracker(cap_usd=1.0)
    settings = Settings(
        api_key="test-key",
        base_url="https://opencode.ai/inference/go/openai/v1",
        budget_usd=1.0,
    )

    result = asyncio.run(
        call_model(
            "deepseek-v4.1-flash",
            [{"role": "user", "content": "hi"}],
            tracker=tracker,
            settings=settings,
        )
    )

    assert result.text == "hello"
    assert result.model == "deepseek-v4.1-flash"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].id == "call_1"
    assert result.tool_calls[0].name == "lookup"
    assert result.tool_calls[0].arguments == '{"city":"paris"}'
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert result.cost_usd == 0.25
    assert result.billed_usd == 0.0
    assert result.allowance_usd == 0.25
    assert result.finish_reason == "tool_calls"
    assert result.latency_ms >= 0
    assert tracker.spent_usd == 0.25
    assert tracker.billed_usd == 0.0
    assert tracker.allowance_usd == 0.25
    assert tracker.remaining_usd == 0.75
    assert seen["model"] == "openai/deepseek-v4.1-flash"
    assert seen["api_base"] == settings.base_url
    assert seen["api_key"] == "test-key"
    assert seen["extra_headers"]["x-opencode-session"] == "agent-bench"
    assert seen["extra_headers"]["User-Agent"] == "agent-bench/0.1"
    assert seen["timeout"] == 120


def test_seed_is_sent_only_when_set_and_temperature_passes_through(
    monkeypatch,
):
    monkeypatch.setattr(models, "RETRY_BACKOFF_SECONDS", 0)
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return _no_tools_response()

    monkeypatch.setattr(litellm, "acompletion", fake)
    tracker = BudgetTracker(cap_usd=1.0)
    settings = Settings(api_key="test-key")

    asyncio.run(
        call_model(
            "deepseek-v4.1-flash",
            [{"role": "user", "content": "hi"}],
            tracker=tracker,
            settings=settings,
            temperature=0.2,
        )
    )
    asyncio.run(
        call_model(
            "deepseek-v4.1-flash",
            [{"role": "user", "content": "hi"}],
            tracker=tracker,
            settings=settings,
            temperature=0.7,
            seed=7,
        )
    )

    assert calls[0]["temperature"] == 0.2
    assert "seed" not in calls[0]
    assert calls[1]["temperature"] == 0.7
    assert calls[1]["seed"] == 7


def test_cap_reached_raises_without_calling_model(monkeypatch):
    monkeypatch.setattr(models, "RETRY_BACKOFF_SECONDS", 0)
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return _response()

    monkeypatch.setattr(litellm, "acompletion", fake)
    tracker = BudgetTracker(cap_usd=1.0)
    tracker.record(cost_usd=1.0)

    with pytest.raises(BudgetExceededError):
        asyncio.run(
            call_model(
                "deepseek-v4.1-flash",
                [{"role": "user", "content": "hi"}],
                tracker=tracker,
                settings=Settings(api_key="test-key"),
            )
        )
    assert calls == []


def test_retries_transient_failures_then_succeeds(monkeypatch):
    monkeypatch.setattr(models, "RETRY_BACKOFF_SECONDS", 0)
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise RuntimeError("boom")
        return _no_tools_response()

    monkeypatch.setattr(litellm, "acompletion", fake)
    tracker = BudgetTracker(cap_usd=1.0)

    result = asyncio.run(
        call_model(
            "deepseek-v4.1-flash",
            [{"role": "user", "content": "hi"}],
            tracker=tracker,
            settings=Settings(api_key="test-key"),
        )
    )

    assert result.text == "ok"
    assert len(calls) == 3
    assert result.cost_usd == 0.1
    assert result.billed_usd == 0.0
    assert tracker.spent_usd == 0.1
    assert tracker.allowance_usd == 0.1


def test_settings_from_env_parses_budget_and_rejects_bad_value():
    settings = Settings.from_env(
        {
            "OPENCODE_API_KEY": "key",
            "AGENT_BENCH_BUDGET_USD": "2.5",
        }
    )
    assert settings.api_key == "key"
    assert settings.budget_usd == 2.5
    assert settings.base_url == models.DEFAULT_BASE_URL

    for bad in ("nope", "0", "-1"):
        with pytest.raises(ValueError, match="AGENT_BENCH_BUDGET_USD"):
            Settings.from_env({"AGENT_BENCH_BUDGET_USD": bad})

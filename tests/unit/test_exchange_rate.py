import time
from decimal import Decimal

import pytest

from agent.exchange_rate import get_zar_per_sol


@pytest.mark.anyio
async def test_returns_valid_zar_per_sol_rate(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "solana": {
                    "zar": 2500.0,
                    "last_updated_at": int(time.time()),
                }
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            captured["timeout"] = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, **kwargs):
            captured["url"] = url
            captured["headers"] = kwargs.get("headers", {})
            captured["params"] = kwargs.get("params", {})
            return FakeResponse()

    monkeypatch.setattr(
        "agent.exchange_rate.COINGECKO_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.exchange_rate.httpx.AsyncClient",
        FakeAsyncClient,
    )

    quote = await get_zar_per_sol()

    assert quote.rate == Decimal("2500.0")
    assert quote.timestamp > 0
    assert captured["headers"]["x-cg-demo-api-key"] == "fake-test-key"
    assert "fake-test-key" not in captured["url"]

@pytest.mark.anyio
async def test_missing_api_key_is_rejected(monkeypatch):
    monkeypatch.setattr(
        "agent.exchange_rate.COINGECKO_API_KEY",
        None,
    )

    with pytest.raises(ValueError, match="API key"):
        await get_zar_per_sol()

@pytest.mark.anyio
async def test_api_timeout_is_rejected(monkeypatch):
    import httpx

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, *args, **kwargs):
            raise httpx.TimeoutException("Request timed out")

    monkeypatch.setattr(
        "agent.exchange_rate.COINGECKO_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.exchange_rate.httpx.AsyncClient",
        FakeAsyncClient,
    )

    with pytest.raises((ValueError, httpx.TimeoutException)):
        await get_zar_per_sol()


@pytest.mark.anyio
async def test_malformed_api_response_is_rejected(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"solana": {"zar": "not-a-number"}}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        "agent.exchange_rate.COINGECKO_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.exchange_rate.httpx.AsyncClient",
        FakeAsyncClient,
    )

    with pytest.raises(ValueError, match="Unable to retrieve"):
        await get_zar_per_sol()


@pytest.mark.anyio
async def test_stale_quote_is_rejected(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "solana": {
                    "zar": 2500.0,
                    "last_updated_at": int(time.time()) - 301,
                }
            }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        "agent.exchange_rate.COINGECKO_API_KEY",
        "fake-test-key",
    )
    monkeypatch.setattr(
        "agent.exchange_rate.httpx.AsyncClient",
        FakeAsyncClient,
    )

    with pytest.raises(ValueError, match="older than five minutes"):
        await get_zar_per_sol()


@pytest.mark.parametrize(
    ("zar_cents", "rate", "expected_lamports"),
    [
        (50_000, "2500.00", 200_000_000),
        (100_000, "2500.00", 400_000_000),
        (25_000, "2500.00", 100_000_000),
    ],
)
def test_zar_cents_to_lamports(zar_cents, rate, expected_lamports):
    from agent.exchange_rate import (
        ExchangeRateQuote,
        zar_cents_to_lamports,
    )

    quote = ExchangeRateQuote(
        rate=Decimal(rate),
        timestamp=int(time.time()),
    )

    assert zar_cents_to_lamports(zar_cents, quote) == expected_lamports


def test_conversion_rejects_expired_quote():
    from agent.exchange_rate import (
        ExchangeRateQuote,
        zar_cents_to_lamports,
    )

    quote = ExchangeRateQuote(
        rate=Decimal("2500"),
        timestamp=int(time.time()) - 301,
    )

    with pytest.raises(ValueError, match="older than five minutes"):
        zar_cents_to_lamports(50_000, quote)

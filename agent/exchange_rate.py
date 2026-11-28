from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import time

import httpx

from agent.config import COINGECKO_API_KEY


COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
)

QUOTE_MAX_AGE_SECONDS = 300
REQUEST_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class ExchangeRateQuote:
    rate: Decimal
    timestamp: int

    @property
    def expires_at(self) -> int:
        return self.timestamp + QUOTE_MAX_AGE_SECONDS

    @property
    def is_fresh(self) -> bool:
        return time.time() - self.timestamp <= QUOTE_MAX_AGE_SECONDS


async def get_zar_per_sol() -> ExchangeRateQuote:
    if not COINGECKO_API_KEY:
        raise ValueError(
            "CoinGecko API key is missing. "
            "A live exchange rate is required."
        )

    headers = {
        "x-cg-demo-api-key": COINGECKO_API_KEY,
    }

    params = {
        "ids": "solana",
        "vs_currencies": "zar",
        "include_last_updated_at": "true",
    }

    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS
        ) as client:
            response = await client.get(
                COINGECKO_URL,
                headers=headers,
                params=params,
            )
            response.raise_for_status()

        data = response.json()

        rate = Decimal(str(data["solana"]["zar"]))
        timestamp = int(data["solana"]["last_updated_at"])

    except (
        httpx.HTTPError,
        KeyError,
        TypeError,
        ValueError,
        InvalidOperation,
    ) as exc:
        raise ValueError(
            "Unable to retrieve a valid ZAR/SOL exchange rate."
        ) from exc

    if rate <= 0:
        raise ValueError("Exchange rate must be greater than zero.")

    if timestamp <= 0:
        raise ValueError("Exchange rate timestamp is invalid.")

    quote = ExchangeRateQuote(
        rate=rate,
        timestamp=timestamp,
    )

    if not quote.is_fresh:
        raise ValueError(
            "Exchange rate is older than five minutes. "
            "Please request a new quote."
        )

    return quote

def zar_cents_to_lamports(
    zar_cents: int,
    quote: ExchangeRateQuote,
) -> int:
    """Convert a rand contribution into lamports using a fresh exchange quote."""
    from decimal import ROUND_HALF_UP

    if isinstance(zar_cents, bool) or not isinstance(zar_cents, int) or zar_cents <= 0:
        raise ValueError("Rand contribution must be a positive integer number of cents.")

    if not quote.is_fresh:
        raise ValueError(
            "Exchange rate is older than five minutes. "
            "Please request a new quote."
        )

    if not quote.rate.is_finite() or quote.rate <= 0:
        raise ValueError("Exchange rate must be greater than zero.")

    zar_amount = Decimal(zar_cents) / Decimal("100")
    sol_amount = zar_amount / quote.rate

    lamports = (
        sol_amount * Decimal("1000000000")
    ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

    if lamports <= 0:
        raise ValueError("Converted contribution must be at least one lamport.")

    return int(lamports)


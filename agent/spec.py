import hashlib
import json
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class GroupSpec(BaseModel):
    group_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    group_name: str | None = None
    contribution_lamports: int | None = None
    contribution_zar_cents: int | None = None
    zar_per_sol: str | None = None
    exchange_rate_timestamp: int | None = None
    max_members: int | None = None
    currency: Literal["SOL"] = "SOL"
    payout_order: Literal["fixed"] = "fixed"

    @model_validator(mode="after")
    def validate_group(self):
        if self.contribution_lamports is not None:
            if self.contribution_lamports <= 0:
                raise ValueError("Contribution must be greater than zero")

        if self.contribution_zar_cents is not None:
            if self.contribution_zar_cents <= 0:
                raise ValueError("Rand contribution must be greater than zero")

        if self.zar_per_sol is not None:
            from decimal import Decimal, InvalidOperation

            try:
                rate = Decimal(self.zar_per_sol)
            except (InvalidOperation, TypeError):
                raise ValueError("Exchange rate must be a valid decimal")

            if not rate.is_finite() or rate <= 0:
                raise ValueError("Exchange rate must be greater than zero")

        if self.exchange_rate_timestamp is not None:
            if self.exchange_rate_timestamp <= 0:
                raise ValueError("Exchange rate timestamp must be positive")

        if self.max_members is not None:
            if not 2 <= self.max_members <= 20:
                raise ValueError("Group size must be between 2 and 20")

        return self

    @property
    def is_complete(self) -> bool:
        return (
            self.contribution_lamports is not None
            and self.max_members is not None
        )

    def rules_hash(self) -> str:
        """SHA-256 fingerprint of the agreed rules (what gets recorded on-chain)."""
        rules = {
            "group_id": self.group_id,
            "contribution_lamports": self.contribution_lamports,
            "contribution_zar_cents": self.contribution_zar_cents,
            "zar_per_sol": self.zar_per_sol,
            "exchange_rate_timestamp": self.exchange_rate_timestamp,
            "max_members": self.max_members,
            "currency": self.currency,
            "payout_order": self.payout_order,
        }
        canonical = json.dumps(rules, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def summary(self) -> str:
        """Plain-language description generated only from the spec fields."""
        if not self.is_complete:
            return "This group is not fully described yet."
        sol = f"{self.contribution_lamports / 1_000_000_000:g} SOL"
        pool = f"{self.contribution_lamports * self.max_members / 1_000_000_000:g} SOL"
        name = self.group_name or "This stokvel"
        return (
            f"{name} has {self.max_members} members. Each member pays {sol} "
            f"every round. When everyone has paid, one member receives the whole "
            f"pool of {pool}, in a fixed order, until every member has been paid "
            f"once. The organiser cannot withdraw the money, and the rules cannot "
            f"be changed after the group is created."
        )

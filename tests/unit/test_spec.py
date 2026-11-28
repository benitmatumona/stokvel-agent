import pytest
from pydantic import ValidationError

from agent.spec import GroupSpec


def test_valid_group_spec():
    spec = GroupSpec(
        contribution_lamports=500_000_000,
        max_members=10,
    )
    assert spec.is_complete is True
    assert spec.currency == "SOL"


def test_missing_details_make_spec_incomplete():
    spec = GroupSpec()
    assert spec.is_complete is False


def test_zero_contribution_is_rejected():
    with pytest.raises(ValidationError):
        GroupSpec(contribution_lamports=0)


def test_negative_contribution_is_rejected():
    with pytest.raises(ValidationError):
        GroupSpec(contribution_lamports=-100)


@pytest.mark.parametrize("size", [1, 21, 100])
def test_invalid_group_sizes_are_rejected(size):
    with pytest.raises(ValidationError):
        GroupSpec(max_members=size)


def test_valid_minimum_group_size():
    assert GroupSpec(max_members=2).max_members == 2


def test_valid_maximum_group_size():
    assert GroupSpec(max_members=20).max_members == 20


def test_unknown_currency_is_rejected():
    with pytest.raises(ValidationError):
        GroupSpec(currency="USDC")

def test_valid_rand_contribution():
    spec = GroupSpec(contribution_zar_cents=50_000)

    assert spec.contribution_zar_cents == 50_000
    assert spec.is_complete is False


@pytest.mark.parametrize("amount", [0, -100])
def test_invalid_rand_contribution_is_rejected(amount):
    with pytest.raises(ValidationError):
        GroupSpec(contribution_zar_cents=amount)



def test_rules_hash_changes_when_exchange_rate_changes():
    first = GroupSpec(
        contribution_lamports=200_000_000,
        contribution_zar_cents=50_000,
        zar_per_sol="2500.00",
        exchange_rate_timestamp=1795880000,
        max_members=5,
    )
    second = first.model_copy(update={"zar_per_sol": "2600.00"})

    assert first.rules_hash() != second.rules_hash()


def test_rules_hash_changes_when_rand_contribution_changes():
    first = GroupSpec(
        contribution_lamports=200_000_000,
        contribution_zar_cents=50_000,
        zar_per_sol="2500.00",
        exchange_rate_timestamp=1795880000,
        max_members=5,
    )
    second = first.model_copy(
        update={"contribution_zar_cents": 60_000}
    )

    assert first.rules_hash() != second.rules_hash()

"""Static fictional banking records used by the demo application."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Account:
    account_type: str
    account_number: str
    balance: Decimal

    @property
    def masked_number(self) -> str:
        return f"****{self.account_number[-4:]}"

    @property
    def formatted_balance(self) -> str:
        return f"${self.balance:,.2f}"


@dataclass(frozen=True)
class Member:
    member_id: str
    name: str
    checking: Account
    savings: Account


MEMBERS: dict[str, Member] = {
    "10001": Member(
        member_id="10001",
        name="Alex Morgan",
        checking=Account("Checking Account", "41021001", Decimal("2418.37")),
        savings=Account("Savings Account", "83011001", Decimal("5231.42")),
    ),
    "10002": Member(
        member_id="10002",
        name="Jordan Lee",
        checking=Account("Checking Account", "41021002", Decimal("7105.20")),
        savings=Account("Savings Account", "83011002", Decimal("8421.10")),
    ),
    "10003": Member(
        member_id="10003",
        name="Taylor Smith",
        checking=Account("Checking Account", "41021003", Decimal("1004.11")),
        savings=Account("Savings Account", "83011003", Decimal("12505.63")),
    ),
}


def find_member(member_id: str) -> Member | None:
    """Return a fictional member by exact identifier."""

    return MEMBERS.get(member_id.strip())


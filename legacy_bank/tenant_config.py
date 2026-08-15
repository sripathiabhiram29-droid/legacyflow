"""Presentation differences for LegacyCore tenant variants."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TenantConfig:
    slug: str
    institution_name: str
    services_label: str
    search_label: str
    identifier_label: str
    search_button_label: str
    accounts_label: str
    checking_label: str
    savings_label: str
    balance_label: str
    person_label: str
    theme_class: str


TENANTS: dict[str, TenantConfig] = {
    "riverbank": TenantConfig(
        slug="riverbank",
        institution_name="RiverBank Credit Union",
        services_label="Member Services",
        search_label="Member Search",
        identifier_label="Member ID",
        search_button_label="Search Member",
        accounts_label="Accounts",
        checking_label="Checking Account",
        savings_label="Savings Account",
        balance_label="Current Balance",
        person_label="Member",
        theme_class="riverbank-theme",
    ),
    "metro": TenantConfig(
        slug="metro",
        institution_name="Metro Community Credit Union",
        services_label="Customer Services",
        search_label="Member Lookup",
        identifier_label="Customer Number",
        search_button_label="Find Customer",
        accounts_label="Deposit Accounts",
        checking_label="Demand Checking",
        savings_label="Share Savings",
        balance_label="Available Balance",
        person_label="Customer",
        theme_class="metro-theme",
    ),
}


def get_tenant(slug: str) -> TenantConfig | None:
    return TENANTS.get(slug.lower())


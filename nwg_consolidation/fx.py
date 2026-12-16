from __future__ import annotations

from decimal import Decimal

from nwg_consolidation.models import InputBundle


def get_direct_rate(
    bundle: InputBundle,
    base_currency: str,
    quote_currency: str,
    rate_type: str,
) -> Decimal | None:
    for rate in bundle.fx_rates:
        if (
            rate.base_currency == base_currency
            and rate.quote_currency == quote_currency
            and rate.rate_type == rate_type
        ):
            return rate.rate
    return None


def get_gbp_cross_rate(
    bundle: InputBundle,
    local_currency: str,
    rate_type: str,
) -> Decimal | None:
    """Return units of local currency per GBP for rates where GBP is presentation."""
    if local_currency == "GBP":
        return Decimal("1")
    if local_currency == "USD":
        return get_direct_rate(bundle, "GBP", "USD", rate_type)

    direct = get_direct_rate(bundle, "GBP", local_currency, rate_type)
    if direct is not None:
        return direct

    gbp_usd = get_direct_rate(bundle, "GBP", "USD", rate_type)
    usd_local = get_direct_rate(bundle, "USD", local_currency, rate_type)
    if gbp_usd is not None and usd_local is not None:
        return gbp_usd * usd_local
    return None


def translate_local_to_gbp(
    bundle: InputBundle,
    local_currency: str,
    local_amount: Decimal,
    rate_type: str,
) -> tuple[Decimal, Decimal] | None:
    rate = get_gbp_cross_rate(bundle, local_currency, rate_type)
    if rate is None:
        return None
    return local_amount / rate, rate

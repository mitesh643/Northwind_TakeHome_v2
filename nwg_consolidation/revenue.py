"""Deterministic external-revenue classification from the supplied group chart.

The supported source format classifies accounts as Revenue but has no separate
external flag. In this prototype, 4200 is the known internal income account.
Explicit internal/related-party labels require additional elimination evidence
rather than being silently included in external revenue.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

from nwg_consolidation.models import GroupAccount


def has_internal_revenue_label(*labels: str) -> bool:
    # Inspect accounting labels only, never journal instructions or AI output.
    for label in labels:
        normalized = re.sub(r"[^a-z0-9]+", " ", label.casefold()).strip()
        if re.search(
            r"\b(?:inter\s*(?:company|group|co)|intra\s*(?:company|group)|"
            r"internal|related\s*part(?:y|ies)|group\s*companies)\b",
            normalized,
        ):
            return True
    return False


def external_revenue_codes(accounts: Mapping[str, GroupAccount]) -> tuple[str, ...]:
    return tuple(sorted(
        code for code, account in accounts.items()
        if account.account_type == "Revenue"
        and account.statement == "PL"
        and code != "4200"
        and not has_internal_revenue_label(account.account_name)
    ))

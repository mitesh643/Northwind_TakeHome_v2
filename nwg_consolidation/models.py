from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum


class Disposition(str, Enum):
    POST = "post"
    REJECT = "reject"
    HOLD = "hold"


@dataclass(frozen=True)
class SourceRef:
    file: str
    row: int | None = None
    record_id: str | None = None


@dataclass(frozen=True)
class Entity:
    entity_id: str
    legal_name: str
    functional_currency: str
    ownership_pct: Decimal | None
    acquisition_date: date | None
    financial_year_end: str
    tb_file: str
    source: SourceRef | None = None


@dataclass(frozen=True)
class GroupAccount:
    account_code: str
    account_name: str
    account_type: str
    statement: str
    normal_balance: str


@dataclass(frozen=True)
class AccountMapping:
    entity_id: str
    local_code: str
    local_name: str
    group_code: str
    source_group_code: str
    source: SourceRef


@dataclass(frozen=True)
class LedgerRecord:
    entity_id: str
    account_code: str
    account_name: str
    group_code: str | None
    currency: str
    balance: Decimal
    source: SourceRef
    original_values: tuple[tuple[str, str], ...]
    journal_id: str | None = None
    journal_line: int | None = None


@dataclass(frozen=True)
class MonthlyAmount:
    ledger_code: str
    month: str
    balance: Decimal
    source: SourceRef


@dataclass(frozen=True)
class SubledgerControl:
    entity_id: str
    ledger: str
    currency: str
    control_total: Decimal
    as_of: date
    source: SourceRef


@dataclass(frozen=True)
class JournalLine:
    account: str
    debit: Decimal
    credit: Decimal
    memo: str | None
    line_number: int


@dataclass(frozen=True)
class Journal:
    journal_id: str
    entity_id: str
    journal_date: date
    description: str
    prepared_by: str
    lines: tuple[JournalLine, ...]
    source: SourceRef


@dataclass(frozen=True)
class Issue:
    issue_id: str
    classification: str
    message: str
    source: SourceRef
    amount: Decimal | None = None
    currency: str | None = None
    blocking: bool = False
    supporting_sources: tuple[SourceRef, ...] = ()


@dataclass(frozen=True)
class JournalDecision:
    journal_id: str
    disposition: Disposition
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class ValidationCheck:
    name: str
    passed: bool
    details: str
    blocking: bool = False


@dataclass(frozen=True)
class InputBundle:
    entities: dict[str, Entity]
    group_accounts: dict[str, GroupAccount]
    mappings: dict[str, dict[str, AccountMapping]]
    ledger: tuple[LedgerRecord, ...]
    monthly_amounts: tuple[MonthlyAmount, ...]
    subledger_controls: tuple[SubledgerControl, ...]
    journals: tuple[Journal, ...]
    fx_rates: tuple[FxRate, ...] = ()
    intercompany: tuple[IntercompanyRecord, ...] = ()
    prior_year_group: tuple[PriorYearGroupAmount, ...] = ()
    acquisition_evidence: dict[str, Decimal | date | tuple[SourceRef, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Phase1Result:
    bundle: InputBundle
    raw_ledger: tuple[LedgerRecord, ...]
    adjusted_ledger: tuple[LedgerRecord, ...]
    journal_decisions: tuple[JournalDecision, ...]
    issues: tuple[Issue, ...]
    checks: tuple[ValidationCheck, ...]


@dataclass(frozen=True)
class FxRate:
    base_currency: str
    quote_currency: str
    rate_type: str
    rate: Decimal
    as_of: str
    convention: str
    source: SourceRef


@dataclass(frozen=True)
class IntercompanyRecord:
    reporting_entity: str
    counterparty: str
    doc_ref: str
    doc_date: date
    doc_currency: str
    doc_amount: Decimal
    booked_currency: str
    booked_amount: Decimal
    description: str
    source: SourceRef


@dataclass(frozen=True)
class PriorYearGroupAmount:
    group_account: str
    account_name: str
    amount_gbp: Decimal
    as_of: date
    note: str
    source: SourceRef


@dataclass(frozen=True)
class ConsolidatedRecord:
    entity_id: str
    local_account_code: str
    local_account_name: str
    group_account: str
    account_name: str
    statement: str
    local_currency: str
    local_amount: Decimal
    gbp_amount: Decimal
    rate: Decimal | None
    rate_type: str
    source: SourceRef
    adjustment: str | None = None
    supporting_sources: tuple[SourceRef, ...] = ()


@dataclass(frozen=True)
class AcquisitionResult:
    consideration_inr: Decimal
    consideration_usd: Decimal
    consideration_gbp_spot: Decimal
    net_assets_completion_inr: Decimal
    net_assets_completion_gbp: Decimal
    parent_share_completion_inr: Decimal
    nci_completion_inr: Decimal
    nci_completion_gbp: Decimal
    goodwill_inr: Decimal
    goodwill_gbp_at_acquisition: Decimal
    goodwill_gbp_closing: Decimal
    post_acquisition_profit_inr: Decimal
    post_acquisition_profit_gbp: Decimal
    nci_profit_inr: Decimal
    nci_profit_gbp: Decimal
    closing_net_assets_inr: Decimal
    closing_net_assets_gbp: Decimal
    net_assets_translation_gbp: Decimal
    parent_net_assets_translation_gbp: Decimal
    nci_translation_gbp: Decimal
    goodwill_translation_gbp: Decimal
    parent_translation_gbp: Decimal
    nci_closing_inr: Decimal
    nci_gbp_closing: Decimal


@dataclass(frozen=True)
class IntercompanyReconciliation:
    us_invoice_total_usd: Decimal
    uk_invoice_total_usd: Decimal
    matched_usd: Decimal
    matched_uk_booked_gbp: Decimal
    unmatched_us_total_usd: Decimal
    us_receivable_gbp: Decimal
    uk_recorded_payable_gbp: Decimal
    remeasurement_gbp: Decimal
    transit_gbp: Decimal
    adjusted_payable_gbp: Decimal
    original_balance_difference_gbp: Decimal
    residual_after_supported_adjustments_gbp: Decimal
    matched_pnl_residual_gbp: Decimal
    full_pnl_residual_gbp: Decimal
    matched_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Phase2Result:
    consolidated_records: tuple[ConsolidatedRecord, ...]
    acquisition: AcquisitionResult
    intercompany: IntercompanyReconciliation
    issues: tuple[Issue, ...]
    checks: tuple[ValidationCheck, ...]
    external_revenue_codes: tuple[str, ...] = ("4100",)


@dataclass(frozen=True)
class AgentRecommendation:
    subject: str
    disposition: str
    rationale: str
    evidence_refs: tuple[str, ...]

from __future__ import annotations

from datetime import date as _date
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator
from agent.schemas import (
    AuditLogEntry,
    CategoryType,
    DocumentKind,
    Item,
    PaymentMethodType,
    TaxGroupType,
    Transaction,
    TransactionStatus,
    TransactionType,
)
from backend.app.core.config import vn_month_iso


class DocumentRecord(BaseModel):
    id: str
    household_id: str = ""
    kind: DocumentKind
    mime_type: str
    sha256: str
    storage_path: str
    uploaded_at: str
    preset_hint: str | None = None


class JobEventRecord(BaseModel):
    job_id: str
    seq: int
    step: str
    status: Literal["running", "ok", "warn", "error"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class JobRecord(BaseModel):
    id: str
    household_id: str = ""
    document_id: str
    status: Literal["queued", "running", "done", "error"] = "queued"
    events: list[JobEventRecord] = Field(default_factory=list)
    transaction_id: str | None = None
    error: str | None = None


def _validate_calendar_date(val: str | None) -> str | None:
    if val is None:
        return None
    try:
        _date.fromisoformat(val)
    except ValueError as exc:
        raise ValueError("Ngày không tồn tại trong lịch (định dạng chuẩn YYYY-MM-DD).") from exc
    return val


class TransactionCreateRequest(BaseModel):
    date: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
    type: TransactionType
    category: CategoryType | None = None
    tax_group: TaxGroupType | None = None
    payment_method: PaymentMethodType = "cash"
    amount_vnd: int = Field(gt=0, le=100_000_000_000)
    counterparty: str | None = Field(default=None, max_length=240)
    tax_code: str | None = Field(default=None, max_length=25)
    items: list[Item] = Field(default_factory=list, max_length=100)

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str) -> str:
        return _validate_calendar_date(v) or v


class TransactionPatchRequest(BaseModel):
    date: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
    type: TransactionType | None = None
    category: CategoryType | None = None
    tax_group: TaxGroupType | None = None
    payment_method: PaymentMethodType | None = None
    amount_vnd: int | None = Field(default=None, gt=0, le=100_000_000_000)
    counterparty: str | None = Field(default=None, max_length=240)
    tax_code: str | None = Field(default=None, max_length=25)
    items: list[Item] | None = Field(default=None, max_length=100)
    status: TransactionStatus | None = None

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str | None) -> str | None:
        return _validate_calendar_date(v)


class ConfirmRequest(BaseModel):
    merge_into_duplicate: bool = False


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class TransactionListResponse(BaseModel):
    items: list[Transaction]
    total: int


class TaxBreakdownItem(BaseModel):
    tax_group: TaxGroupType
    label: str
    revenue_vnd: int
    rate_pct: float
    tax_vnd: int


class TopItemSummary(BaseModel):
    name: str
    total_vnd: int


class PriceIncreaseAlert(BaseModel):
    item: str
    counterparty: str
    old_vnd: int
    new_vnd: int
    pct: float


class LoanReadinessSummary(BaseModel):
    verified_ratio_pct: float
    with_evidence_count: int
    total_recorded_count: int
    cross_verified_count: int


class TaxThresholdSummary(BaseModel):
    annualized_revenue_vnd: int
    recorded_revenue_vnd: int
    exempt_threshold_vnd: int = 500_000_000
    einvoice_threshold_vnd: int = 1_000_000_000
    income_tax_method_threshold_vnd: int = 3_000_000_000
    regime_code: Literal["under_500m", "500m_to_1b", "1b_to_3b", "over_3b"]
    recommended_books: list[str]
    status_label: str
    filing_deadline_note: str
    disclaimer: str


class PeriodLockState(BaseModel):
    month: str
    locked: bool
    locked_at: str | None = None
    locked_by: str | None = None


class ReportResponse(BaseModel):
    period: dict[str, str]
    totals: dict[str, int]
    tax_breakdown: list[TaxBreakdownItem]
    top_items: list[TopItemSummary]
    price_increases: list[PriceIncreaseAlert]
    loan_readiness: LoanReadinessSummary
    pending_review: int
    summary_text: str | None = None
    tax_threshold: TaxThresholdSummary | None = None
    period_lock: PeriodLockState | None = None
    eval_benchmark: dict[str, Any] | None = None


class HouseholdProfileUpdateRequest(BaseModel):
    name: str = Field(max_length=120)
    owner: str = Field(max_length=120)
    tax_code: str = Field(default="", max_length=30)
    address: str = Field(default="", max_length=240)
    phone: str = Field(default="", max_length=30)
    business_sector: str = Field(default="Thương mại & Dịch vụ tổng hợp", max_length=120)
    revenue_tier: Literal["under_500m", "500m_to_3b", "over_3b"] = "500m_to_3b"
    tax_method: Literal["percentage_revenue", "net_income"] = "percentage_revenue"


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class PeriodLockRequest(BaseModel):
    month: str = Field(default_factory=vn_month_iso, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    reason: str = Field(default="", max_length=300)


class HouseholdBackupRestoreRequest(BaseModel):
    household: dict[str, Any] | None = None
    transactions: list[dict[str, Any]] = Field(default_factory=list, max_length=2500)
    locked_periods: dict[str, Any] = Field(default_factory=dict)

    @field_validator("locked_periods")
    @classmethod
    def _cap_locked_periods(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(v) > 240:
            raise ValueError("Danh sách kỳ khóa sổ vượt quá giới hạn tối đa (240 kỳ).")
        return v


class AgentChatToolCall(BaseModel):
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_summary: str


class AgentChatRequest(BaseModel):
    message: str = Field(max_length=1000)
    month: str | None = Field(default_factory=vn_month_iso, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    history: list[dict[str, str]] | None = Field(default=None, max_length=20)


class AgentChatResponse(BaseModel):
    reply: str
    tool_calls: list[AgentChatToolCall] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    data_updated: bool = False


class ApiKeyUpdateRequest(BaseModel):
    gemini_api_key: str = Field(max_length=512)
    gemini_model: str = Field(default="gemini-3.5-flash-lite", max_length=80)

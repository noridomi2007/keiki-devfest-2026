from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace
import pytest

from agent.api import process_document
from agent.client import (
    DEFAULT_GEMINI_MODEL,
    build_candidate_models,
    generate_content_with_failover,
    ordered_gemini_api_keys,
    reset_gemini_key_pool,
    resolve_gemini_api_keys,
    resolve_gemini_model,
)
from agent.decide import decide_and_question
from agent.normalize import normalize_date, normalize_extraction, normalize_text, parse_vnd_amount
from agent.schemas import (
    AgentContext,
    AgentSettings,
    ConfidenceScores,
    DocumentRef,
    ExtractionResult,
    Item,
    Transaction,
)
from agent.tools import (
    check_duplicate,
    classify_category_and_tax,
    compare_price_history,
    lookup_tax_code_warning,
    validate_totals,
)
from agent.voice import _parse_vietnamese_transcript, extract_from_voice
from backend.app.repositories.memory import MemoryRepo


# =============================================================================
# 1. Multi-Key Failover Pool & Model Normalization (03d5084a Hardening)
# =============================================================================
def test_multi_key_pool_resolution_and_model_aliases(monkeypatch):
    reset_gemini_key_pool()
    for i in range(1, 11):
        monkeypatch.delenv(f"GEMINI_API_KEY_{i}", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)

    monkeypatch.setenv("GEMINI_API_KEY", "key_a,key_b")
    for idx in range(1, 11):
        monkeypatch.setenv(f"GEMINI_API_KEY_{idx}", f"key_{idx}")
    keys = resolve_gemini_api_keys()
    assert len(keys) == 10
    assert keys[0] == "key_a"

    assert resolve_gemini_model(None) == DEFAULT_GEMINI_MODEL
    assert resolve_gemini_model("gemini-2.5-flash") == DEFAULT_GEMINI_MODEL
    assert resolve_gemini_model("gemini-3.5-flash") == "gemini-3.6-flash"
    assert resolve_gemini_model("gemini-3.8-flash") == "gemini-3.8-flash"
    assert build_candidate_models() == [
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "gemini-3.8-flash",
        "gemini-3.1-flash-lite",
    ]


@pytest.mark.asyncio
async def test_failover_rotates_on_429_remembers_healthy_key_and_fails_fast_on_400(monkeypatch):
    import agent.client as client_mod

    reset_gemini_key_pool()
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY_1", "k1_quota")
    monkeypatch.setenv("GEMINI_API_KEY_2", "k2_bad_perm")
    monkeypatch.setenv("GEMINI_API_KEY_3", "k3_good")
    for i in range(4, 11):
        monkeypatch.delenv(f"GEMINI_API_KEY_{i}", raising=False)

    calls: list[tuple[str, str]] = []

    class _FakeModels:
        def __init__(self, key: str) -> None:
            self.key = key

        def generate_content(self, *, model, contents, config=None):
            calls.append((self.key, model))
            if self.key == "k1_quota":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            if self.key == "k2_bad_perm":
                raise RuntimeError("403 PERMISSION_DENIED")
            return SimpleNamespace(text="ok")

    monkeypatch.setattr(client_mod, "create_gemini_client", lambda api_key: SimpleNamespace(models=_FakeModels(api_key)))

    resp, model_used, slot = await generate_content_with_failover(contents=["hi"], operation="chat")
    assert resp.text == "ok"
    assert model_used == DEFAULT_GEMINI_MODEL
    assert slot == 3
    assert calls == [
        ("k1_quota", DEFAULT_GEMINI_MODEL),
        ("k2_bad_perm", DEFAULT_GEMINI_MODEL),
        ("k3_good", DEFAULT_GEMINI_MODEL),
    ]
    # Healthy key k3_good must now lead ordered_gemini_api_keys
    assert ordered_gemini_api_keys()[0] == "k3_good"

    # Non-retryable 400 INVALID_ARGUMENT must stop immediately without poisoning k3_good
    bad_calls: list[tuple[str, str]] = []

    class _BadPayloadModels:
        def __init__(self, key: str) -> None:
            self.key = key

        def generate_content(self, *, model, contents, config=None):
            bad_calls.append((self.key, model))
            raise RuntimeError("400 INVALID_ARGUMENT: corrupt audio bytes")

    monkeypatch.setattr(client_mod, "create_gemini_client", lambda api_key: SimpleNamespace(models=_BadPayloadModels(api_key)))
    with pytest.raises(RuntimeError) as exc_info:
        await generate_content_with_failover(contents=["bad"], operation="voice")
    assert len(bad_calls) == 1
    assert "âm thanh" in str(exc_info.value).lower()
    assert ordered_gemini_api_keys()[0] == "k3_good"


@pytest.mark.asyncio
async def test_failover_strips_unsupported_temperature_parameter(monkeypatch):
    import agent.client as client_mod

    reset_gemini_key_pool()
    monkeypatch.setenv("GEMINI_API_KEY", "k_temp")
    for i in range(1, 11):
        monkeypatch.delenv(f"GEMINI_API_KEY_{i}", raising=False)

    seen_temps: list[float | None] = []

    class _TempModels:
        def generate_content(self, *, model, contents, config=None):
            t = getattr(config, "temperature", None)
            seen_temps.append(t)
            if t is not None:
                raise RuntimeError("400 temperature is not supported on this model")
            return SimpleNamespace(text="ok_no_temp")

    monkeypatch.setattr(client_mod, "create_gemini_client", lambda api_key: SimpleNamespace(models=_TempModels()))
    resp, _, _ = await generate_content_with_failover(
        contents=["hi"],
        config=SimpleNamespace(temperature=0.0),
        operation="chat",
    )
    assert resp.text == "ok_no_temp"
    assert seen_temps == [0.0, None]


# =============================================================================
# 2. Vietnamese Currency, Embedded Date, Tax Code & Slang Parsing
# =============================================================================
@pytest.mark.parametrize(
    ("raw_input", "expected"),
    [
        (50_000, 50_000),
        (125_000.6, 125_001),
        (0, None),
        (-5_000, None),
        (None, None),
        ("", None),
        ("1.250.000", 1_250_000),
        ("650,000 vnđ", 650_000),
        ("45.000 đồng", 45_000),
        ("1,5 triệu", 1_500_000),
        ("2.5 tr", 2_500_000),
        ("3 triệu rưỡi", 3_500_000),
        ("3 triệu 2", 3_200_000),
        ("750k", 750_000),
        ("180 nghìn", 180_000),
        ("450 ngàn", 450_000),
        ("bảy trăm rưỡi ngàn", 750_000),
        ("tám trăm ngàn", 800_000),
        ("hai củ rưỡi", 2_500_000),
        ("ba chai", 3_000_000),
        ("năm xị", 500_000),
        ("Sáng nay thu khách 1.500.000 đ tiền mặt", 1_500_000),
        ("Mua đá viên 45000 đồng", 45_000),
        ("MST 0401234567", None),
        ("Không nói số tiền", None),
    ],
)
def test_parse_vnd_amount_cases(raw_input, expected):
    assert parse_vnd_amount(raw_input) == expected


@pytest.mark.parametrize(
    ("raw_date", "expected"),
    [
        ("2026-12-09", "2026-12-09"),
        ("09/12/2026", "2026-12-09"),
        ("9-12-26", "2026-12-09"),
        ("Phiếu thu ngày 05/12/2026 tiền mặt", "2026-12-05"),
        ("sáng ni bán hàng", "2026-12-09"),
        ("bữa qua nhập cà phê", "2026-12-08"),
        ("29/02/2026", None),
        ("31/04/2026", None),
        ("", None),
    ],
)
def test_normalize_date_cases(raw_date, expected):
    assert normalize_date(raw_date, reference_date=date(2026, 12, 9)) == expected


# =============================================================================
# 3. Circular 152 Category & Utility vs Tax Expense Rules
# =============================================================================
@pytest.mark.parametrize(
    ("tx_type", "counterparty", "item_name", "expected_cat", "expected_tax"),
    [
        ("expense", "Kho bạc Nhà nước Đà Nẵng", "Thuế môn bài", "thue_phi", "khong_tinh_thue"),
        ("expense", "Đại lý Nước ngọt Sài Gòn", "Nước ngọt thùng 24 lon", "nhap_hang", "khong_tinh_thue"),
        ("expense", "Cơ sở Nước mắm Nam Ô", "Nước mắm nhĩ", "nhap_hang", "khong_tinh_thue"),
        ("expense", "EVN Đà Nẵng", "Tiền điện tháng 12", "chi_phi_van_hanh", "khong_tinh_thue"),
        ("expense", "Dawaco", "Hóa đơn tiền nước tháng 12", "chi_phi_van_hanh", "khong_tinh_thue"),
        ("revenue", "Xuất bán sỉ cà phê hạt đóng gói", "Cà phê hạt 1kg", "ban_hang", "phan_phoi_hang_hoa"),
        ("revenue", "Bán lẻ 5 ly cà phê muối", "Cà phê muối", "an_uong", "san_xuat_van_tai_an_uong"),
        ("revenue", "Hợp đồng bảo trì & sửa chữa máy lạnh", "Dịch vụ bảo trì", "dich_vu", "dich_vu_xay_dung"),
        ("revenue", "Cho thuê mặt bằng tầng 1", "Tiền thuê mặt bằng", "dich_vu", "cho_thue_tai_san"),
    ],
)
def test_category_and_tax_classification_matrix(tx_type, counterparty, item_name, expected_cat, expected_tax):
    ext = ExtractionResult(
        date="2026-12-09",
        type=tx_type,  # type: ignore[arg-type]
        counterparty=counterparty,
        items=[Item(name=item_name, unit="Đơn vị", quantity=1, unit_price_vnd=100_000, line_total_vnd=100_000)],
    )
    cat, tax_grp = classify_category_and_tax(ext)
    assert (cat, tax_grp) == (expected_cat, expected_tax)


# =============================================================================
# 4. Duplicate Separation (Revenue != Expense), Voice ĐVT & Prompt Contracts
# =============================================================================
@pytest.mark.asyncio
async def test_cross_duplicate_never_matches_revenue_with_expense():
    repo = MemoryRepo(persist=False)
    rev_tx = Transaction(
        id="tx_rev_500",
        household_id="hh_dup",
        date="2026-12-09",
        type="revenue",
        category="an_uong",
        tax_group="san_xuat_van_tai_an_uong",
        payment_method="cash",
        amount_vnd=500_000,
        counterparty="Khách ăn sáng",
        status="recorded",
        created_at="2026-12-09T07:00:00Z",
        updated_at="2026-12-09T07:00:00Z",
    )
    repo.save_transaction(rev_tx)

    exp_ext = ExtractionResult(
        date="2026-12-09",
        type="expense",
        amount_vnd=500_000,
        counterparty="Chuyển khoản nhập hàng",
        payment_method="transfer",
    )
    warnings, dup_id = await check_duplicate(exp_ext, repo, household_id="hh_dup", doc_kind="transfer")
    assert warnings == []
    assert dup_id is None


def test_voice_dynamic_quantity_unit_leasing_and_slang():
    v_noodle = _parse_vietnamese_transcript("Sáng nay bán 10 tô mì Quảng thu 350k", "2026-12-09")
    assert v_noodle.amount_vnd == 350_000
    assert v_noodle.items[0].quantity == 10
    assert v_noodle.items[0].unit == "tô"
    assert v_noodle.items[0].unit_price_vnd == 35_000

    v_coffee = _parse_vietnamese_transcript("Nhập 5kg cà phê hạt Minh Phát 180k/kg", "2026-12-09")
    assert v_coffee.type == "expense"
    assert v_coffee.tax_group == "khong_tinh_thue"
    assert v_coffee.amount_vnd == 900_000
    assert v_coffee.items[0].quantity == 5
    assert v_coffee.items[0].unit == "kg"
    assert v_coffee.items[0].unit_price_vnd == 180_000

    v_lease = _parse_vietnamese_transcript(
        "Thu tiền cho thuê mặt bằng tầng 1 tháng này 8,5 triệu chuyển khoản",
        "2026-12-09",
    )
    assert v_lease.type == "revenue"
    assert v_lease.tax_group == "cho_thue_tai_san"
    assert v_lease.amount_vnd == 8_500_000
    assert v_lease.payment_method == "transfer"

    v_slang = _parse_vietnamese_transcript("Bán đơn hàng lẻ thu 2 chai tiền mặt", "2026-12-09")
    assert v_slang.amount_vnd == 2_000_000
    assert v_slang.items[0].quantity == 1
    assert v_slang.items[0].unit == "Đơn vị"


@pytest.mark.asyncio
async def test_extract_from_voice_uses_failover_and_prompt_has_5_groups(monkeypatch):
    import agent.client as client_mod

    reset_gemini_key_pool()
    monkeypatch.setenv("GEMINI_API_KEY", "k_voice")
    attempted: list[str] = []

    class _FakeVoiceModels:
        def generate_content(self, *, model, contents, config=None):
            attempted.append(model)
            if len(attempted) == 1:
                raise RuntimeError("404 NOT_FOUND")
            return SimpleNamespace(
                parsed=ExtractionResult(
                    date="2026-12-09",
                    type="revenue",
                    category="an_uong",
                    tax_group="san_xuat_van_tai_an_uong",
                    payment_method="cash",
                    amount_vnd=350_000,
                    counterparty="Khách ăn sáng",
                    items=[Item(name="Mì Quảng", unit="tô", quantity=10, unit_price_vnd=35_000, line_total_vnd=350_000)],
                    transcript="Bán 10 tô mì Quảng thu 350 nghìn",
                    confidence=ConfidenceScores(date=0.95, amount_vnd=0.95, counterparty=0.9, type=0.98),
                ),
                text="",
            )

    monkeypatch.setattr(client_mod, "create_gemini_client", lambda api_key: SimpleNamespace(models=_FakeVoiceModels()))
    audio_doc = DocumentRef(
        document_id="doc_voice_failover",
        kind="audio",
        mime_type="audio/webm",
        data=b"\x1a\x45\xdf\xa3" + b"\x00" * 256,
        sha256="sha_voice_fb",
        filename="voice.webm",
    )
    res = await extract_from_voice(audio_doc, AgentSettings(reference_date="2026-12-09"))
    assert res.amount_vnd == 350_000
    assert res.items[0].unit == "tô"
    assert attempted == ["gemini-3.5-flash-lite", "gemini-3.6-flash"]

    prompts_dir = Path(__file__).resolve().parent.parent / "prompts"
    for fname in ("extract_receipt.vi.md", "extract_voice.vi.md"):
        txt = (prompts_dir / fname).read_text(encoding="utf-8")
        assert "cho_thue_tai_san" in txt
        assert "`unit`" in txt


@pytest.mark.asyncio
async def test_process_document_and_audit_guardrails():
    repo = MemoryRepo(persist=False)
    tiny = DocumentRef(
        document_id="doc_tiny",
        kind="image",
        mime_type="image/jpeg",
        data=b"\xff\xd8\xff",
        sha256="tiny",
        filename="tiny.jpg",
    )
    evs = [ev async for ev in process_document(tiny, AgentContext(household_id="hh_tiny", repo=repo))]
    assert evs[-1].step == "quality_check"
    assert evs[-1].status == "error"

    ext_bad_total = ExtractionResult(
        date="2026-12-09",
        type="expense",
        amount_vnd=500_000,
        items=[Item(name="Đường cát", unit="kg", quantity=5, unit_price_vnd=26_000, line_total_vnd=130_000)],
    )
    tot_w = validate_totals(ext_bad_total)
    assert len(tot_w) == 1 and tot_w[0].code == "TOTAL_MISMATCH"
    clean_ext = normalize_extraction(ext_bad_total, date(2026, 12, 9))
    assert clean_ext.items[0].unit == "kg"

    # Valid 10-digit MST outside small local seed must not false-alarm; malformed or suspended MST must warn
    assert await lookup_tax_code_warning(ExtractionResult(tax_code="0409999999"), repo) == []
    tax_bad = await lookup_tax_code_warning(ExtractionResult(tax_code="040999"), repo)
    assert tax_bad and tax_bad[0].code == "TAX_CODE_NOT_FOUND"
    tax_susp = await lookup_tax_code_warning(ExtractionResult(tax_code="0401999000"), repo)
    assert tax_susp and tax_susp[0].code == "TAX_CODE_NOT_FOUND"
    decision, _, _ = decide_and_question(ext_bad_total, tot_w)
    assert decision == "needs_review"


def test_normalize_vietnamese_shorthand_decimal_and_compound_words():
    assert parse_vnd_amount("1.500k") == 1_500_000
    assert parse_vnd_amount("150000.00") == 150_000
    assert parse_vnd_amount("1.250.000,00") == 1_250_000
    assert parse_vnd_amount("một triệu năm trăm ngàn") == 1_500_000
    assert parse_vnd_amount("bảy trăm năm mươi nghìn") == 750_000
    assert parse_vnd_amount("năm mươi nghìn") == 50_000
    assert parse_vnd_amount("Bán 35k 10 tô") == 35_000
    assert parse_vnd_amount("Mua 2 chai tương ớt 25k") == 25_000
    assert parse_vnd_amount(True) is None
    assert normalize_date("Khoảng chừng 05/11/2026", date(2026, 12, 9)) == "2026-11-05"

    missing_date_ext = normalize_extraction(
        ExtractionResult(date=None, type="expense", amount_vnd=120_000, counterparty="NCC"),
        date(2026, 12, 9),
    )
    assert missing_date_ext.date is None
    assert missing_date_ext.confidence.date == 0.0
    dec, warns, _q = decide_and_question(missing_date_ext, [])
    assert dec == "needs_review"
    assert any(w.code == "MISSING_FIELD" for w in warns)


def test_voice_fallback_direction_decimals_and_explicit_total():
    ref = "2026-12-09"

    e1 = _parse_vietnamese_transcript("Nhập 10 gói bánh tráng 500k", ref)
    assert e1.type == "expense"
    assert e1.amount_vnd == 500_000

    e2 = _parse_vietnamese_transcript("Mua bàn ghế 3 triệu", ref)
    assert e2.type == "expense"
    assert e2.amount_vnd == 3_000_000

    e3 = _parse_vietnamese_transcript("Nhập 1.5kg cà phê 180k/kg", ref)
    assert e3.type == "expense"
    assert e3.amount_vnd == 270_000

    e4 = _parse_vietnamese_transcript("Nhập 5kg cà phê 180k/kg tổng 900k", ref)
    assert e4.type == "expense"
    assert e4.amount_vnd == 900_000

    e5 = _parse_vietnamese_transcript("Chuyển khoản VietQR tiền điện 1.250.000", ref)
    assert e5.payment_method == "transfer"
    assert e5.amount_vnd == 1_250_000


def test_category_tt152_classification_and_rent_vs_tax():
    cat_fnb, grp_fnb = classify_category_and_tax(
        ExtractionResult(type="revenue", counterparty="Bán 20 tô mì Quảng", amount_vnd=700_000)
    )
    assert cat_fnb == "an_uong"
    assert grp_fnb == "san_xuat_van_tai_an_uong"

    cat_rent_rev, grp_rent_rev = classify_category_and_tax(
        ExtractionResult(type="revenue", counterparty="Thu tiền cho thuê phòng trọ", amount_vnd=5_000_000)
    )
    assert cat_rent_rev == "dich_vu"
    assert grp_rent_rev == "cho_thue_tai_san"

    cat_rent_exp, grp_rent_exp = classify_category_and_tax(
        ExtractionResult(type="expense", category="nhap_hang", counterparty="Tiền thuê mặt bằng tháng 12")
    )
    assert cat_rent_exp == "chi_phi_van_hanh"
    assert grp_rent_exp == "khong_tinh_thue"

    cat_tax_exp, _ = classify_category_and_tax(
        ExtractionResult(type="expense", category="nhap_hang", counterparty="Nộp thuế môn bài")
    )
    assert cat_tax_exp == "thue_phi"

    cat_evn, _ = classify_category_and_tax(
        ExtractionResult(type="expense", category="nhap_hang", counterparty="Tiền điện EVN tháng 11")
    )
    assert cat_evn == "chi_phi_van_hanh"


@pytest.mark.asyncio
async def test_item_unit_coercion_vat_validation_report_fallback_and_failover_cap():
    from agent.client import MAX_FAILOVER_ATTEMPTS
    from agent.report import summarize_report

    assert MAX_FAILOVER_ATTEMPTS >= 10
    it = Item(name="Bia lon", unit="null", quantity=1, unit_price_vnd=15_000, line_total_vnd=15_000)
    assert it.unit == "Đơn vị"

    # Exact 10% VAT difference -> info (not blocking)
    vat_w = validate_totals(
        ExtractionResult(
            amount_vnd=1_100_000,
            items=[Item(name="Cà phê", unit="kg", quantity=5, unit_price_vnd=200_000, line_total_vnd=1_000_000)],
        )
    )
    assert len(vat_w) == 1 and vat_w[0].severity == "info"

    # Per-line qty * unit_price != line_total -> high severity warning
    line_w = validate_totals(
        ExtractionResult(
            amount_vnd=500_000,
            items=[Item(name="Cà phê", unit="kg", quantity=5, unit_price_vnd=180_000, line_total_vnd=500_000)],
        )
    )
    assert any(w.code == "TOTAL_MISMATCH" and w.severity == "high" for w in line_w)

    empty_summary = await summarize_report(
        {
            "period": {"from": "2026-12-01", "to": "2026-12-31"},
            "totals": {"revenue_vnd": 0, "expense_vnd": 0, "profit_vnd": 0, "estimated_tax_vnd": 0},
            "loan_readiness": {"verified_ratio_pct": 0.0, "total_recorded_count": 0},
            "pending_review": 0,
        }
    )
    assert "chưa có bút toán" in empty_summary.lower()

    loss_summary = await summarize_report(
        {
            "period": {"from": "2026-12-01", "to": "2026-12-31"},
            "totals": {
                "revenue_vnd": 2_000_000,
                "expense_vnd": 3_500_000,
                "profit_vnd": -1_500_000,
                "estimated_tax_vnd": 30_000,
            },
            "loan_readiness": {"verified_ratio_pct": 40.0, "total_recorded_count": 5},
            "pending_review": 1,
        }
    )
    assert "lỗ tạm tính" in loss_summary.lower()

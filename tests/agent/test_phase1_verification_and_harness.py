"""Phase 1 regression tests: evidence/quantity/unit verification, 1e-8 precision & harness."""

import io

import pytest
from langchain_openai import ChatOpenAI
from openpyxl import Workbook

from folio.agent import build_agent
from folio.config import Settings
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch
from folio.tools.models import Derivation, NumericInput, SourceRange


def _cite(quote, document_id="task_input", address="request"):
    return Citation(document_id=document_id, address=address, quote=quote)


def _ops(tmp_path, request, *, allow_memory=False):
    store = Store(tmp_path)
    ws = store.create_workspace("Verify")["id"]
    task = store.create_task(ws, request, None, allow_memory=allow_memory)["id"]
    return store, ws, DocumentTools(store, ws, task)


def test_string_quantity_and_date_cannot_bypass_citation_verification(tmp_path):
    _, _, ops = _ops(tmp_path, "批准经费：12,000 元，立项日期：2026年5月1日")
    with pytest.raises(ValueError, match="数值与引用原文不匹配"):
        ops.extract([Patch(address="批准经费", value="999999 元", sources=[_cite("12,000")])])

    ok = ops.extract([Patch(address="批准经费", value="12000 元", sources=[_cite("12,000")])])
    assert ok["report"]["fields"][0]["value"] == "12000 元"

    with pytest.raises(ValueError, match="日期与引用原文不匹配"):
        ops.extract([
            Patch(
                address="立项日期",
                value="2099-12-31",
                data_type="date",
                sources=[_cite("2026年5月1日")],
            )
        ])

    ok_date = ops.extract([
        Patch(
            address="立项日期",
            value="2026-05-01",
            data_type="date",
            sources=[_cite("2026年5月1日")],
        )
    ])
    assert ok_date["report"]["fields"][0]["value"] == "2026-05-01"


def test_non_currency_uppercase_words_do_not_invert_or_drop_numbers(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Upper")["id"]
    for text, quote, expected in [
        ("MAX (100)", "MAX (100)", 100),
        ("MAX 100 PCS", "100", 100),
        ("GPA 3.85", "3.85", 3.85),
    ]:
        task = store.create_task(ws, text, None)["id"]
        ops = DocumentTools(store, ws, task)
        result = ops.extract([Patch(address="Metric", value=expected, sources=[_cite(quote)])])
        assert result["report"]["fields"][0]["value"] == expected


def test_compound_currency_rate_units_preserved(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Rate")["id"]
    for text, quote, unit, wrong_unit in [
        ("单价 100 USD/kg", "100 USD/kg", "USD/kg", "USD"),
        ("单价 $100/kg", "$100/kg", "$/kg", "$"),
        ("补助 500 RMB/人", "500 RMB/人", "RMB/人", "RMB"),
    ]:
        task = store.create_task(ws, f"{text}，数量 2 kg，人数 2 人", None)["id"]
        ops = DocumentTools(store, ws, task)
        val = 500 if "500" in text else 100
        good = Derivation(
            operation="sum",
            output_unit=unit,
            inputs=[
                NumericInput(value=val, unit=unit, sources=[_cite(quote)]),
                NumericInput(value=val, unit=unit, sources=[_cite(quote)]),
            ],
        )
        res = ops.extract([
            Patch(address="Rate", value=val * 2, sources=[_cite(quote)], derivation=good)
        ])
        assert res["report"]["fields"][0]["value"] == val * 2

        bad = Derivation(
            operation="sum",
            output_unit=wrong_unit,
            inputs=[
                NumericInput(value=val, unit=wrong_unit, sources=[_cite(quote)]),
                NumericInput(value=val, unit=wrong_unit, sources=[_cite(quote)]),
            ],
        )
        with pytest.raises(ValueError, match="单位"):
            ops.extract([
                Patch(address="Bad", value=val * 2, sources=[_cite(quote)], derivation=bad)
            ])


def test_accounting_negatives_and_unary_minus_preserve_sign(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Neg")["id"]
    for text, expected in [
        ("(100)", -100),
        ("(1,234.50)", -1234.5),
        ("(100元)", -100),
        ("-(100)", -100),
    ]:
        task = store.create_task(ws, text, None)["id"]
        ops = DocumentTools(store, ws, task)
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            ops.extract([Patch(address="Wrong", value=-expected, sources=[_cite(text)])])
        ok = ops.extract([Patch(address="Right", value=expected, sources=[_cite(text)])])
        assert ok["report"]["fields"][0]["value"] == expected


def test_superscripts_and_fractions_do_not_corrupt_numbers_or_units(tmp_path):
    _, _, ops = _ops(tmp_path, "脚注100¹，幂次10²，分数1½，面积 50 m² 和 25 m²")
    for bad_val, bad_quote in [(1001, "100¹"), (102, "10²"), (11, "1½")]:
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            ops.extract([Patch(address="Bad", value=bad_val, sources=[_cite(bad_quote)])])

    derivation = Derivation(
        operation="sum",
        output_unit="m^2",
        inputs=[
            NumericInput(value=50, unit="m^2", sources=[_cite("50 m²")]),
            NumericInput(value=25, unit="m^2", sources=[_cite("25 m²")]),
        ],
    )
    ok = ops.extract([
        Patch(address="Area", value=75, sources=[_cite("50 m²")], derivation=derivation)
    ])
    assert ok["report"]["fields"][0]["value"] == 75


def test_quotient_derivation_accepts_1e8_precision_and_rejects_coarse_rounding(tmp_path):
    _, _, ops = _ops(tmp_path, "总额 100 元，份数 3 份")
    derivation = Derivation(
        operation="quotient",
        output_unit="元/份",
        inputs=[
            NumericInput(value=100, unit="元", sources=[_cite("100 元")]),
            NumericInput(value=3, unit="份", sources=[_cite("3 份")]),
        ],
    )
    ok = ops.extract([
        Patch(address="Avg", value=33.33333333, sources=[_cite("100 元")], derivation=derivation)
    ])
    assert ok["report"]["fields"][0]["value"] == 33.33333333

    with pytest.raises(ValueError, match="推导结果不匹配"):
        ops.extract([
            Patch(address="Coarse", value=33.33, sources=[_cite("100 元")], derivation=derivation)
        ])


def test_currency_header_unit_sources_and_chinese_prose_after_unit(tmp_path):
    _, _, ops = _ops(
        tmp_path,
        "金额($) 100，总计（¥） 200，批准经费12000元用于项目研发，配套3000元用于测试",
    )
    d_usd = Derivation(
        operation="sum",
        output_unit="$",
        inputs=[
            NumericInput(
                value=100, unit="$", sources=[_cite("100")], unit_sources=[_cite("金额($)")]
            ),
            NumericInput(
                value=100, unit="$", sources=[_cite("100")], unit_sources=[_cite("金额($)")]
            ),
        ],
    )
    assert ops.extract([Patch(address="USD", value=200, sources=[_cite("100")], derivation=d_usd)])

    d_cny = Derivation(
        operation="sum",
        output_unit="元",
        inputs=[
            NumericInput(value=12000, unit="元", sources=[_cite("12000元")]),
            NumericInput(value=3000, unit="元", sources=[_cite("3000元")]),
        ],
    )
    res = ops.extract([
        Patch(address="Fund", value=15000, sources=[_cite("12000元")], derivation=d_cny)
    ])
    assert res["report"]["fields"][0]["value"] == 15000


def test_compact_xlsx_source_range_and_quoted_sheet_name(tmp_path):
    store, ws, ops = _ops(tmp_path, "Fill compact")
    wb = Workbook()
    ws_sheet = wb.active
    ws_sheet.title = "Q1 Sales"
    ws_sheet.append(["ID", "Amount", "Code"])
    # >2000 cells triggers compact row indexing.
    for idx in range(1, 700):
        ws_sheet.append([idx, 12000 if idx == 1 else idx * 10, "01"])
    ws_sheet["B2"].number_format = "#,##0"
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    source_id = store.add_document(ws, "big.xlsx", "source", buf.getvalue())["id"]

    # Quoted sheet name with space + comma-formatted numeric copy under default display mode.
    res = ops.extract([
        Patch(
            address="Q1Amount",
            value=12000,
            sources=[Citation(document_id=source_id, address="'Q1 Sales'!B2", quote="12,000")],
        )
    ])
    assert res["report"]["fields"][0]["value"] == 12000

    # RowBatch on compact sheet does not fail when sibling column C has "01" (substring of "101").
    form = Workbook()
    form.active.append(["ID", "Amount"])
    fbuf = io.BytesIO()
    form.save(fbuf)
    form.close()
    tpl_id = store.add_document(ws, "tpl.xlsx", "template", fbuf.getvalue())["id"]
    filled = ops.fill(
        tpl_id,
        batches=[
            RowBatch(
                sheet="Sheet",
                start_row=2,
                headers=["ID", "Amount"],
                source=SourceRange(
                    document_id=source_id,
                    sheet="Q1 Sales",
                    start_row=102,
                    end_row=102,
                    columns=["A", "B"],
                ),
            )
        ],
    )
    assert filled["report"]["written_count"] == 2


@pytest.mark.parametrize(
    "model_name",
    ["openrouter:nvidia/nemotron-3-ultra-550b-a55b", "gpt-5.3-codex"],
)
def test_build_agent_never_re_enables_general_purpose_or_write_todos(tmp_path, model_name):
    store, ws, ops = _ops(tmp_path, "Inspect")
    model = ChatOpenAI(model=model_name, api_key="dummy", base_url="http://127.0.0.1:9999/v1")
    graph = build_agent(Settings(data_dir=tmp_path), ops, checkpointer=None, model=model)
    tool_node = graph.nodes["tools"].bound
    tool_names = set(tool_node.tools_by_name)
    assert "write_todos" not in tool_names
    assert not (tool_names & {"ls", "read_file", "write_file", "edit_file", "glob", "grep"})
    if "task" in tool_node.tools_by_name:
        desc = tool_node.tools_by_name["task"].description
        assert "general-purpose" not in desc



def test_iso_date_in_row_quote_does_not_create_numeric_ambiguity(tmp_path):
    _, _, ops = _ops(tmp_path, "2026-03-10 云计算测试服务器租用 480.00")
    res = ops.extract([
        Patch(
            address="金额",
            value=480,
            sources=[_cite("2026-03-10 云计算测试服务器租用 480.00")],
        )
    ])
    assert res["report"]["fields"][0]["value"] == 480


def test_chinese_comma_does_not_hide_or_merge_adjacent_numbers(tmp_path):
    _, _, ops = _ops(tmp_path, "同比增长 5.24%，1,779.05 万常住人口；去年50，今年100")
    ok = ops.extract([
        Patch(address="人口", value=1779.05, sources=[_cite("1,779.05 万常住人口")]),
        Patch(address="今年", value=100, sources=[_cite("今年100")]),
    ])
    assert [f["value"] for f in ok["report"]["fields"]] == [1779.05, 100]
    with pytest.raises(ValueError, match="数值与引用原文不匹配"):
        ops.extract([Patch(address="误拼", value=50100, sources=[_cite("去年50，今年100")])])


def test_search_sources_prioritizes_multi_term_conjunction_and_caches_source_structure(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Perf")["id"]
    lines = ["序号 | 城市 | 时间"]
    for i in range(60):
        lines.append(f"{i} | 德州市 | 2025-11-24 08:00")
    for i in range(60):
        lines.append(f"{60 + i} | 济南市 | 2025-11-25 09:00")
    lines.append("999 | 德州市 | 2025-11-25 09:00")
    store.add_document(ws, "air.txt", "source", "\n".join(lines).encode("utf-8"))
    hits = store.search_sources(ws, ["德州市", "2025-11-25 09:00"], limit=10)
    assert any("999 | 德州市 | 2025-11-25 09:00" in h["text"] for h in hits)

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Metrics"
    sheet.append(["City", "Value"])
    sheet.append(["Dezhou", 29])
    raw = io.BytesIO()
    wb.save(raw)
    wb.close()
    doc = store.add_document(ws, "metrics.xlsx", "source", raw.getvalue())
    task = store.create_task(ws, "Read", None)["id"]
    read_res = DocumentTools(store, ws, task).read(doc["id"], include_structure=True)
    assert read_res["structure"]["sheets"][0]["sheet"] == "Metrics"
    assert read_res["structure"]["sheets"][0]["used_rows"] == 2
    store.update_document_classification(ws, doc["id"], "监测表", ["表格结构"], "摘要")
    assert store.document(ws, doc["id"])["doc_type"] == "监测表"

import io
import json
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch, SummaryRow
from folio.tools.models import Derivation, NumericInput, TableRow


def citation(quote):
    return Citation(document_id="task_input", address="request", quote=quote)


def operations(tmp_path, request):
    store = Store(tmp_path)
    workspace = store.create_workspace("Values")["id"]
    task = store.create_task(workspace, request, None)["id"]
    return store, workspace, DocumentTools(store, workspace, task)


def test_complete_numeric_tokens_accept_sentence_end_and_unit_suffix(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Tokens")["id"]
    for text, value in [
        ("Total count: 125.", 125), ("Weight: 12kg", 12), ("Weight: 12kg.", 12),
        ("Amount: 1,250.5.", 1250.5), ("Duration: .5h", 0.5), ("Change: −7.", -7),
        ("Scale: 1.25e3kg", 1250),
    ]:
        task = store.create_task(workspace, text, None)["id"]
        result = DocumentTools(store, workspace, task).extract(
            [Patch(address="Value", value=value, sources=[citation(text)])]
        )
        assert result["report"]["fields"][0]["value"] == value


def test_numeric_token_fragments_remain_rejected(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Fragments")["id"]
    for text, quote, value in [
        ("Value: 125.", "25", 25), ("Value: −125kg", "125", 125),
        ("Value: 12.5kg", "5", 5), ("Value: 1e3.", "3", 3),
    ]:
        task = store.create_task(workspace, text, None)["id"]
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            DocumentTools(store, workspace, task).extract(
                [Patch(address="Value", value=value, sources=[citation(quote)])]
            )


def test_unit_contract_is_enforced_before_publishing(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Units")["id"]
    for operation, units, output, value, accepted in [
        ("sum", ("cm", "m"), "m", 101, False),
        ("sum", ("cm", "m"), "m", 2, False),
        ("difference", ("cm", "m"), "m", 99, False),
        ("sum", ("cm", "cm"), "cm", 101, True),
        ("sum", ("cm", "cm"), "m", 101, False),
        ("product", ("m", "m"), "m", 100, False),
        ("product", ("m", "m"), "m^2", 100, True),
        ("quotient", ("m", "s"), "m/s", 100, True),
        ("quotient", ("m", "s"), "m", 100, False),
        ("quotient", ("m", "m"), "1", 100, True),
        ("product", ("m", "1"), "m", 100, True),
    ]:
        request = "Inputs: " + "; ".join(
            f"{val}" + (f" {unit}" if unit != "1" else "")
            for val, unit in zip((100, 1), units, strict=True)
        )
        task = store.create_task(workspace, request, None)["id"]
        ops = DocumentTools(store, workspace, task)
        patch = Patch(
            address="Calculated", value=value, sources=[citation(request)],
            derivation=Derivation(operation=operation, output_unit=output, inputs=[
                NumericInput(value=100, unit=units[0], sources=[citation("100")]),
                NumericInput(value=1, unit=units[1], sources=[citation("; 1")]),
            ]),
        )
        if accepted:
            result = ops.extract([patch])
            assert result["report"]["fields"][0]["derivation"]["output_unit"] == output
        else:
            with pytest.raises(ValueError, match="单位"):
                ops.extract([patch])
            assert store.artifacts(workspace, ops.task) == []


def test_unit_declaration_cannot_contradict_original_text(tmp_path):
    store, workspace, ops = operations(tmp_path, "Left: 100 cm; right: 1 m")
    for declared, output in (("m", "m"), ("1", "1")):
        derivation = Derivation(operation="sum", output_unit=output, inputs=[
            NumericInput(value=100, unit=declared, sources=[citation("100 cm")]),
            NumericInput(value=1, unit=declared, sources=[citation("1 m")]),
        ])
        with pytest.raises(ValueError, match="单位"):
            ops.extract([Patch(address="Length", value=101, sources=[citation("100 cm")],
                               derivation=derivation)])


def test_unit_header_can_be_cited_explicitly_and_still_checks_workspace(tmp_path):
    store, workspace, ops = operations(tmp_path, "Unit: m\nLeft: 10\nRight: 5")
    header = citation("Unit: m")
    derivation = Derivation(operation="sum", output_unit="m", inputs=[
        NumericInput(value=10, unit="m", sources=[citation("Left: 10")], unit_sources=[header]),
        NumericInput(value=5, unit="m", sources=[citation("Right: 5")], unit_sources=[header]),
    ])
    result = ops.extract([Patch(address="Length", value=15, sources=[citation("Left: 10")],
                               derivation=derivation)])
    assert result["report"]["fields"][0]["derivation"]["inputs"][0]["unit_sources"][0][
        "source_task_id"
    ] == ops.task
    other = store.create_workspace("Other")["id"]
    foreign = store.add_document(other, "units.txt", "source", b"m")["id"]
    derivation.inputs[0].unit_sources = [Citation(
        document_id=foreign, address="line:0/offset:0", quote="m"
    )]
    from folio.errors import NotFoundError
    with pytest.raises(NotFoundError):
        ops.extract([Patch(address="Length", value=15, sources=[citation("Left: 10")],
                           derivation=derivation)])


@pytest.mark.parametrize("header,quote", [
    ("cm", "m"), ("kg/m^2", "m"), ("kg / m^2", "m"),
])
def test_unit_header_quote_cannot_crop_unit_symbols(tmp_path, header, quote):
    _, _, ops = operations(tmp_path, f"Unit: {header}\nLeft: 10\nRight: 5")
    derivation = Derivation(operation="sum", output_unit="m", inputs=[
        NumericInput(value=value, unit="m", sources=[citation(str(value))],
                     unit_sources=[citation(quote)])
        for value in (10, 5)
    ])
    with pytest.raises(ValueError, match="完整单位引用"):
        ops.extract([Patch(address="Length", value=15, sources=[citation("Left: 10")],
                           derivation=derivation)])


@pytest.mark.parametrize("suffix", [".xlsx", ".docx"])
@pytest.mark.parametrize("mode", ["summary", "batch"])
def test_table_numbers_bind_to_their_column_evidence(tmp_path, suffix, mode):
    request = "第一期 100 元；第二期 200 元。"
    store, workspace, ops = operations(tmp_path, request)
    template_id = None
    if mode == "batch":
        content = io.BytesIO()
        if suffix == ".xlsx":
            book = Workbook()
            book.active.append(["第一期", "第二期"])
            book.save(content)
            book.close()
        else:
            doc = Document()
            table = doc.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "第一期"
            table.cell(0, 1).text = "第二期"
            doc.save(content)
        template_id = store.add_document(workspace, "form" + suffix, "template",
                                          content.getvalue())["id"]

    def generate(values, sources):
        row = dict(values=values, sources=[citation(request)], cell_sources=sources)
        if mode == "summary":
            return ops.create_table("Periods", ["第一期", "第二期"],
                                    [SummaryRow(**row)], format=suffix[1:])
        batch = {"sheet": "Sheet", "start_row": 2} if suffix == ".xlsx" else {
            "table": 0, "start_row": 1,
        }
        return ops.fill(template_id, batches=[RowBatch(
            **batch, headers=["第一期", "第二期"], rows=[TableRow(**row)],
        )])

    with pytest.raises(ValueError, match="数值引用存在歧义"):
        generate([200, 100], {})
    mapping = {0: [citation("第一期 100 元")], 1: [citation("第二期 200 元")]}
    with pytest.raises(ValueError, match="数值与引用原文不匹配"):
        generate([200, 100], mapping)
    result = generate([100, 200], mapping)
    artifact = store.artifact(workspace, result["artifact_id"])
    patches = json.loads(artifact["report"])["patches"]
    assert [patch["sources"][0]["quote"] for patch in patches] == ["第一期 100 元", "第二期 200 元"]
    if suffix == ".xlsx":
        book = load_workbook(artifact["path"], data_only=True)
        try:
            row = 3 if mode == "summary" else 2
            assert [book.active.cell(row, column).value for column in (1, 2)] == [100, 200]
        finally:
            book.close()
    else:
        assert [cell.text for cell in Document(artifact["path"]).tables[0].rows[1].cells] == [
            "100", "200",
        ]
    if template_id:
        original = Path(store.document(workspace, template_id)["path"])
        assert original.read_bytes() == content.getvalue()


def test_multi_citation_row_sources_narrows_unique_number_and_preserves_ambiguity(tmp_path):
    from folio.documents.validation import DocumentValidationError

    request = "姓名：高焱；学号：2306010123；成绩：94；第一期 100；第二期 200。"
    store, workspace, ops = operations(tmp_path, request)
    row = SummaryRow(
        values=["高焱", "2306010123", 94],
        sources=[citation("姓名：高焱"), citation("学号：2306010123"), citation("成绩：94")],
    )
    created = ops.create_table("成绩", ["姓名", "学号", "成绩"], [row], format="xlsx")
    patches = json.loads(store.artifact(workspace, created["artifact_id"])["report"])["patches"]
    assert [s["quote"] for s in patches[2]["sources"]] == ["成绩：94"]

    book = Workbook()
    book.active.append(["姓名", "学号", "成绩"])
    buf = io.BytesIO()
    book.save(buf)
    book.close()
    tpl_id = store.add_document(workspace, "tpl.xlsx", "template", buf.getvalue())["id"]
    filled = ops.fill(
        tpl_id,
        batches=[
            RowBatch(
                sheet="Sheet",
                start_row=2,
                headers=["姓名", "学号", "成绩"],
                rows=[
                    TableRow(
                        values=["高焱", "2306010123", 94],
                        sources=[
                            citation("姓名：高焱"),
                            citation("学号：2306010123"),
                            citation("成绩：94"),
                        ],
                    )
                ],
            )
        ],
    )
    fill_patches = json.loads(store.artifact(workspace, filled["artifact_id"])["report"])["patches"]
    assert [s["quote"] for s in fill_patches[2]["sources"]] == ["成绩：94"]

    with pytest.raises(DocumentValidationError, match="数值引用存在歧义") as exc_info:
        ops.create_table(
            "歧义",
            ["第一期"],
            [SummaryRow(values=[100], sources=[citation("第一期 100；第二期 200")])],
            format="xlsx",
        )
    assert exc_info.value.details["path"] == ["rows", 0, "values", 0]

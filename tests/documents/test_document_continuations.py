import json
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Protection

from folio.documents.docx_edit import edit_docx
from folio.documents.docx_write import write_docx
from folio.documents.markdown_read import markdown_structure, read_markdown
from folio.documents.tables import generate_summary_table
from folio.documents.xlsx_write import write_xlsx
from folio.services.artifacts import edit_artifact, read_artifact
from folio.store import Store


def test_insert_then_format_uses_input_paragraph_objects(tmp_path):
    source, target = tmp_path / "input.docx", tmp_path / "output.docx"
    document = Document()
    document.add_paragraph("first")
    document.add_paragraph("second")
    document.save(source)
    edit_docx(
        source, target, [], paragraph=1, bold=True, insert_after_paragraph=0, insert_text="inserted"
    )
    result = Document(target)
    assert [p.text for p in result.paragraphs] == ["first", "inserted", "second"]
    assert not result.paragraphs[1].runs[0].bold
    assert result.paragraphs[2].runs[0].bold


def test_markdown_escaped_pipes_and_header_width(tmp_path):
    source = tmp_path / "input.md"
    source.write_text(
        "| condition | count |\n| --- | --- |\n| A\\|B | 7 |\n| `C\\|D` | 8 | extra |\n| only |\n",
        encoding="utf-8",
    )
    blocks = {}
    read_markdown(source, lambda address, text: blocks.update({address: text}))
    assert blocks["table:0/row:1/cell:0"] == "A|B"
    assert blocks["table:0/row:1/cell:1"] == "7"
    assert blocks["table:0/row:2/cell:0"] == "`C|D`"
    assert blocks["table:0/row:3/cell:1"] == ""
    assert not any(address.endswith("cell:2") for address in blocks)
    assert markdown_structure(source)["tables"] == [
        {"table": 0, "headers": ["condition", "count"], "rows": 3}
    ]


@pytest.mark.parametrize("dimension", ["column", "row"])
def test_excel_effective_protection_inherits_dimension_styles(tmp_path, dimension):
    source, target = tmp_path / "source.xlsx", tmp_path / "target.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["header", "other"])
    sheet.protection.sheet = True
    if dimension == "column":
        sheet.column_dimensions["A"].protection = Protection(locked=False)
    else:
        sheet.row_dimensions[2].protection = Protection(locked=False)
    sheet["B2"].protection = Protection(locked=True)
    sheet["B2"].number_format = "@"
    book.save(source)
    book.close()
    write_xlsx(source, target, [{"address": "Sheet!A2", "value": "allowed"}], (), original=source)
    with pytest.raises(ValueError, match="受保护"):
        write_xlsx(
            source, target, [{"address": "Sheet!B2", "value": "blocked"}], (), original=source
        )
    result = load_workbook(target)
    assert result.active["A2"].value == "allowed"
    assert not result.active["A2"].protection.locked
    result.close()


def test_excel_write_preserves_formulas_and_marks_full_recalc(tmp_path):
    source, target = tmp_path / "source.xlsx", tmp_path / "target.xlsx"
    book = Workbook()
    sheet = book.active
    for row, value in enumerate((4, 5, 6), 1):
        sheet.cell(row, 1, value)
    sheet["A4"] = "=SUM(A1:A3)"
    sheet["B1"] = "{{value}}"
    sheet["B2"] = "=B1*2"
    book.save(source)
    book.close()
    write_xlsx(source, target, [{"address": "Sheet!B1", "value": 7}], (), original=source)
    result = load_workbook(target)
    assert result.active["A4"].value == "=SUM(A1:A3)"
    assert result.active["B2"].value == "=B1*2"
    assert result.active["B1"].value == 7
    assert result.calculation.fullCalcOnLoad and result.calculation.forceFullCalc
    result.close()


def _published(tmp_path, suffix, patches, missing, missing_targets=None):
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Review")["id"]
    if suffix == "xlsx":
        document = Workbook()
        document.active.title = "Team Info"
        document.active["A1"] = "Name: {{name}}; Role: {{role}}"
        document.active["B2"] = "{{department}}"
        writer = write_xlsx
    else:
        document = Document()
        document.add_paragraph("unchanged")
        document.add_paragraph("Department: {{department}}")
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Name: {{name}}; Role: {{role}}"
        writer = write_docx
    buffer = BytesIO()
    document.save(buffer)
    template = store.add_document(workspace, f"Template.{suffix}", "template", buffer.getvalue())
    task = store.create_task(workspace, "Review", template["id"])["id"]
    source = Path(store.document(workspace, template["id"], with_blocks=False)["path"])
    target = tmp_path / f"filled.{suffix}"
    written, _ = writer(source, target, patches, (), original=source)
    report = {
        "kind": "template_fill",
        "template_id": template["id"],
        "patches": written,
        "missing": missing,
        "missing_targets": missing_targets or {},
        "missing_targets_version": 2,
    }
    store.save_artifact(workspace, task, "artifact", target, report, f"Filled.{suffix}")
    store.finish_task(workspace, task, "completed")
    return store, workspace


@pytest.mark.parametrize(
    "suffix,address,missing,target_addr",
    [
        ("xlsx", "Team Info!A1", "Department", "Team Info!B2"),
        ("docx", "table:0/row:0/cell:0", "Department", "paragraph:1"),
    ],
)
def test_addressed_missing_items_require_file_content(
    tmp_path, suffix, address, missing, target_addr
):
    store, workspace = _published(
        tmp_path,
        suffix,
        [{"address": address, "value": "Alice", "placeholder": "{{name}}", "sources": []}],
        [missing],
        {missing: [{"address": target_addr}]},
    )
    preview = read_artifact(store, workspace, "artifact", 0, 100)
    assert missing in preview["missing_addresses"]
    with pytest.raises(ValueError, match="仍缺少内容"):
        edit_artifact(store, workspace, "artifact", [], [missing])
    assert len(store.artifacts(workspace, store.artifact(workspace, "artifact")["task"])) == 1


@pytest.mark.parametrize(
    "suffix,address",
    [
        ("xlsx", "Team Info!A1"),
        ("docx", "table:0/row:0/cell:0"),
    ],
)
def test_manual_revision_identifies_one_of_multiple_slots(tmp_path, suffix, address):
    patches = [
        {
            "address": address,
            "value": value,
            "placeholder": placeholder,
            "sources": [{"document_id": "task_input", "address": "request", "quote": value}],
        }
        for placeholder, value in [("{{name}}", "Alice"), ("{{role}}", "Clerk")]
    ]
    store, workspace = _published(tmp_path, suffix, patches, [])
    preview = read_artifact(store, workspace, "artifact", 0, 100)
    cell = next(
        cell
        for grid in preview["grids"]
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] == address
    )
    assert {slot["placeholder"] for slot in cell["edit_slots"]} == {"{{name}}", "{{role}}"}
    with pytest.raises(ValueError, match="placeholder"):
        edit_artifact(store, workspace, "artifact", [{"address": address, "value": "Bob"}], [])
    revised = edit_artifact(
        store,
        workspace,
        "artifact",
        [{"address": address, "placeholder": "{{name}}", "value": "Bob"}],
        [],
    )
    report = revised["report"]
    assert report["patches"][0]["value"] == "Bob"
    assert report["patches"][0]["source"] == "人工修订"
    assert report["patches"][1] == patches[1]
    followup = edit_artifact(
        store,
        workspace,
        revised["id"],
        [
            {"address": address, "placeholder": "{{name}}", "value": "Eve"},
            {"address": address, "placeholder": "{{role}}", "value": "Manager"},
        ],
        [],
    )
    saved = store.artifact(workspace, followup["id"])
    assert [p["value"] for p in json.loads(saved["report"])["patches"]] == ["Eve", "Manager"]
    content = read_artifact(store, workspace, followup["id"], 0, 100)
    assert any(block["text"] == "Name: Eve; Role: Manager" for block in content["blocks"])


def test_failed_excel_readback_releases_file_before_cleanup(tmp_path):
    target = tmp_path / "long-number.xlsx"
    with pytest.raises(ValueError, match="长编号请使用文本"):
        generate_summary_table(target, "Numbers", ["identifier"], [[12345678901234567]])
    target.unlink()
    assert not target.exists()


def test_word_missing_paragraph_can_be_filled_then_confirmed(tmp_path):
    missing = "Department"
    store, workspace = _published(
        tmp_path,
        "docx",
        [{"address": "table:0/row:0/cell:0", "value": "Alice", "placeholder": "{{name}}"}],
        [missing],
        {missing: [{"address": "paragraph:1"}]},
    )
    preview = read_artifact(store, workspace, "artifact", 0, 100)
    cell = next(
        cell
        for grid in preview["grids"]
        for row in grid["rows"]
        for cell in row["cells"]
        if cell["address"] == "paragraph:1"
    )
    assert cell["editable"]
    revised = edit_artifact(
        store,
        workspace,
        "artifact",
        [{"address": "paragraph:1", "value": "Research"}],
        [missing],
    )
    assert not revised["report"]["missing"]
    document = Document(store.artifact(workspace, revised["id"])["path"])
    assert document.paragraphs[1].text == "Department: Research"


def test_edit_docx_styles_applies_multiple_scopes_in_single_pass(tmp_path):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    source, target = tmp_path / "report.docx", tmp_path / "edited.docx"
    doc = Document()
    doc.add_paragraph("主标题")
    doc.add_paragraph("这是旧版文档助手原型正文。")
    doc.save(source)

    operations, count = edit_docx(
        source,
        target,
        [("文档助手原型", "Folio 工作台")],
        styles=[
            {
                "scope": "title",
                "bold": True,
                "alignment": "center",
                "font_name": "黑体",
                "font_size": 16,
            },
            {
                "scope": "body",
                "font_name": "宋体",
                "font_size": 12,
                "line_spacing": 1.5,
                "first_line_indent_chars": 2,
            },
        ],
    )
    assert count == 1
    assert len(operations) == 3
    edited = Document(target)
    assert edited.paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
    assert edited.paragraphs[0].runs[0].bold is True
    assert edited.paragraphs[0].runs[0].font.size.pt == 16
    assert edited.paragraphs[1].text == "这是旧版Folio 工作台正文。"
    assert edited.paragraphs[1].runs[0].font.size.pt == 12
    assert edited.paragraphs[1].paragraph_format.line_spacing == 1.5

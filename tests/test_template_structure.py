import io

from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula

from folio.documents import form_structure
from folio.store import Store
from folio.tools import DocumentTools


def _save_book(book):
    buffer = io.BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()


def test_excel_structure_reports_existing_row_below_nonfirst_header(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    book = Workbook()
    sheet = book.active
    sheet["A4"], sheet["B4"] = "Code", "Count"
    sheet["B5"] = "=SUM(1,2)"
    sheet["A6"], sheet["B6"] = "{{code}}", "__"
    sheet["A7"].number_format = sheet["B7"].number_format = "@"
    template = store.add_document(workspace, "entries.xlsx", "template", _save_book(book))
    instruction = "Use {{pending}} as the code"
    task = store.create_task(workspace, instruction, template["id"])["id"]
    tools = {tool.name: tool for tool in DocumentTools(store, workspace, task).as_tools()}
    page = tools["read_document"].invoke({"document_id": template["id"], "include_structure": True})
    (structure,) = page["structure"]["sheets"]
    assert structure["header_row"] == 4
    assert structure["next_row"] == 6
    assert structure["append_start"] is None
    fill = tools["fill_template"].invoke(
        {
            "template_id": template["id"],
            "batches": [
                {
                    "sheet": structure["sheet"],
                    "header_row": structure["header_row"],
                    "start_row": structure["next_row"],
                    "headers": ["Code", "Count"],
                    "rows": [
                        {
                            "values": ["{{pending}}", None],
                            "sources": [
                                {
                                    "document_id": "task_input",
                                    "address": "request",
                                    "quote": instruction,
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )
    artifact = tools["read_document"].invoke(
        {
            "document_id": fill["artifact_id"],
            "kind": "artifact",
            "include_structure": True,
            "offset": 5,
        }
    )
    assert artifact["report"]["patches"] == []
    assert artifact["structure"]["sheets"][0]["next_row"] == 7


def test_excel_structure_skips_protected_array_and_merge_ranges(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.append(["Code", "Count"])
    sheet["A2"] = ArrayFormula("A2:A3", "=ROW(A2:A3)")
    sheet.merge_cells("B4:B5")
    for row in range(3, 7):
        sheet[f"A{row}"].number_format = sheet[f"B{row}"].number_format = "@"
    path = tmp_path / "protected.xlsx"
    path.write_bytes(_save_book(book))
    (structure,) = form_structure(path)["sheets"]
    assert structure["next_row"] == 6
    assert structure["append_start"] is None

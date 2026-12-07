import json
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Protection

from folio.errors import NotFoundError
from folio.services.artifacts import edit_artifact
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch, SummaryRow


@pytest.fixture
def workspace(tmp_path):
    store = Store(tmp_path)
    workspace = store.create_workspace("Work")["id"]
    task = store.create_task(workspace, "Source value 12.5", None)["id"]
    return store, workspace, DocumentTools(store, workspace, task)


def upload(store, workspace, file, name):
    buf = BytesIO()
    file.save(buf)
    return store.add_document(workspace, name, "source", buf.getvalue())["id"]


def patch(address, value, **kwargs):
    citation = Citation(document_id="task_input", address="request", quote="Source value 12.5")
    return Patch(address=address, value=value, sources=[citation], **kwargs)


def result_path(store, workspace, receipt):
    return Path(store.artifact(workspace, receipt["artifact_id"])["path"])


def test_intermediate_cleanup_preserves_manual_and_cross_task_bases(workspace):
    store, ws, original = workspace
    task = store.create_task(ws, "Edit document", None)["id"]
    edits = DocumentTools(store, ws, task)
    other = DocumentTools(store, ws, store.create_task(ws, "Use a draft", None)["id"])

    def publish(ops, **report):
        artifact, path = ops.output_path(".docx")
        Document().save(path)
        return ops.publish(path, artifact, report, "Edited.docx")["artifact_id"]

    base = publish(original)
    first = publish(edits, base_artifact_id=base)
    manual = publish(edits, parent_artifact_id=first)
    shared = publish(edits, base_artifact_id=manual)
    unused = publish(edits, base_artifact_id=shared)
    final = publish(edits, base_artifact_id=unused)
    external = publish(other, base_artifact_id=shared)
    obsolete = Path(store.artifact(ws, unused)["path"])
    store.finish_task(ws, task, "completed")
    assert not obsolete.exists()
    with pytest.raises(NotFoundError):
        store.artifact(ws, unused)
    for artifact, key, expected in (
        (first, "base_artifact_id", base),
        (manual, "parent_artifact_id", first),
        (shared, "base_artifact_id", manual),
        (final, "base_artifact_id", shared),
        (external, "base_artifact_id", shared),
    ):
        entry = store.artifact(ws, artifact)
        assert Path(entry["path"]).is_file()
        assert json.loads(entry["report"])[key] == expected
    assert [entry["id"] for entry in store.artifacts(ws, task)] == [final]


def test_edit_scope_full_word_regions_and_next_task(workspace):
    store, ws, ops = workspace
    word = Document()
    word.add_paragraph("old")
    word.add_paragraph("old")
    word.sections[0].header.paragraphs[0].text = "old"
    word.sections[0].footer.paragraphs[0].text = "old"
    cell = word.add_table(rows=1, cols=2).cell(0, 0)
    cell = cell.merge(word.tables[0].cell(0, 1))
    cell.text = "old"
    cell.add_table(rows=1, cols=1).cell(0, 0).text = "old"
    source = upload(store, ws, word, "a.docx")
    limited = ops.edit(source, "old", "new", paragraph=1)
    doc = Document(result_path(store, ws, limited))
    assert [p.text for p in doc.paragraphs] == ["old", "new"]
    assert limited["report"]["replacements"] == 1
    assert doc.sections[0].header.paragraphs[0].text == "old"

    task = store.create_task(ws, "Style the previous result", None)["id"]
    next_ops = DocumentTools(store, ws, task)
    editor = next(tool for tool in next_ops.as_tools() if tool.name == "edit_document")
    result = editor.invoke(
        {
            "document_id": source,
            "base_artifact_id": limited["artifact_id"],
            "old": "old",
            "new": "kept",
            "replace_addresses": ["footer:0/paragraph:0"],
            "paragraph": 1,
            "bold": True,
        }
    )
    doc = Document(result_path(store, ws, result))
    assert doc.paragraphs[1].text == "new" and doc.paragraphs[1].runs[0].bold
    assert doc.sections[0].header.paragraphs[0].text == "old"
    assert doc.sections[0].footer.paragraphs[0].text == "kept"
    assert (
        ops.read(result["artifact_id"], kind="artifact")["report"]["base_artifact_id"]
        == limited["artifact_id"]
    )

    global_edit = ops.edit(source, "old", "new", paragraph=1, italic=True)
    assert global_edit["report"]["replacements"] == 6
    doc = Document(result_path(store, ws, global_edit))
    assert (
        doc.sections[0].header.paragraphs[0].text
        == doc.sections[0].footer.paragraphs[0].text
        == "new"
    )
    assert doc.tables[0].cell(0, 0).tables[0].cell(0, 0).text == "new"
    assert doc.paragraphs[1].runs[0].italic and not doc.paragraphs[0].runs[0].italic
    other = store.create_workspace("Other")["id"]
    other_doc = upload(store, other, word, "a.docx")
    other_task = store.create_task(other, "Edit", None)["id"]
    with pytest.raises(NotFoundError):
        DocumentTools(store, other, other_task).edit(
            other_doc, "old", "x", base_artifact_id=result["artifact_id"]
        )


def test_final_edit_preserves_fill_evidence_and_completed_operations(workspace):
    store, ws, ops = workspace
    word = Document()
    word.add_paragraph("{{code}}")
    source = upload(store, ws, word, "source.docx")
    filled = ops.fill(source, [patch("paragraph:0", "blue")])
    renamed = ops.edit(source, "blue", "green", base_artifact_id=filled["artifact_id"])
    styled = ops.edit(source, paragraph=0, bold=True, base_artifact_id=renamed["artifact_id"])
    store.finish_task(ws, ops.task, "completed")
    final = ops.read(styled["artifact_id"], kind="artifact")["report"]
    assert final["base_artifact_id"] == filled["artifact_id"]
    assert final["operations"][:1] == renamed["report"]["operations"]
    assert final["replacements"] == 1
    assert (
        ops.read(filled["artifact_id"], kind="artifact")["report"]["patches"]
        == filled["report"]["patches"]
    )
    with pytest.raises(NotFoundError):
        store.artifact(ws, renamed["artifact_id"])


@pytest.mark.parametrize("suffix", ["docx", "xlsx"])
def test_multiple_slots_and_continuation_preserve_provenance(workspace, suffix):
    store, ws, ops = workspace
    text = "A {{first}} B {{second}} C {{third}}"
    if suffix == "docx":
        file = Document()
        table = file.add_table(rows=1, cols=2)
        table.cell(0, 0).text = text
        table.cell(0, 1).text = "{{other}}"
        address, other = "table:0/row:0/cell:0", "table:0/row:0/cell:1"
    else:
        file = Workbook()
        file.active.append([text, "{{other}}"])
        address, other = "Sheet!A1", "Sheet!B1"
    source = upload(store, ws, file, f"form.{suffix}")
    first = patch(address, "{{literal}}", placeholder="{{first}}")
    second = patch(address, 12.5, placeholder="{{second}}", data_type="number")
    with pytest.raises(ValueError, match="重复"):
        ops.fill(source, [first, first])
    start = ops.fill(source, [first, second])
    with pytest.raises(ValueError, match="禁止覆盖"):
        ops.fill(
            source,
            [patch(address, "x", placeholder="{{literal}}")],
            base_artifact_id=start["artifact_id"],
        )
    end = ops.fill(
        source,
        [patch(address, "done", placeholder="{{third}}")],
        base_artifact_id=start["artifact_id"],
    )
    output = result_path(store, ws, end)
    if suffix == "docx":
        value = Document(output).tables[0].cell(0, 0).text
    else:
        book = load_workbook(output)
        value = book.active["A1"].value
        book.close()
    assert value == "A {{literal}} B 12.5 C done"
    edited = edit_artifact(
        store, ws, end["artifact_id"], [{"address": other, "value": "manual"}], []
    )
    assert edited["report"]["patches"][:-1] == end["report"]["patches"]


def test_protected_excel_patch_and_batch(workspace):
    store, ws, ops = workspace
    book = Workbook()
    sheet = book.active
    sheet.append(["Open", "Locked"])
    sheet.protection.sheet = True
    sheet["A2"].protection = Protection(locked=False)
    source = upload(store, ws, book, "protected.xlsx")
    unlocked = patch("Sheet!A2", "ok")
    with pytest.raises(ValueError, match="受保护"):
        ops.fill(source, [unlocked, patch("Sheet!B2", "x")])
    batch = RowBatch(
        sheet="Sheet",
        headers=["Open", "Locked"],
        start_row=2,
        rows=[{"values": ["ok", "x"], "sources": unlocked.sources}],
    )
    with pytest.raises(ValueError, match="受保护"):
        ops.fill(source, batches=[batch])
    result = ops.fill(source, [unlocked])
    reopened = load_workbook(result_path(store, ws, result))
    assert reopened.active.protection.sheet
    assert reopened.active["A2"].value == "ok" and reopened.active["B2"].value is None
    reopened.close()


def test_mismatched_types_reject_entire_word_or_extraction(workspace):
    store, ws, ops = workspace
    word = Document()
    word.add_paragraph("Count: {{value}}")
    word.add_table(rows=1, cols=1).cell(0, 0).text = "Count"
    source = upload(store, ws, word, "numbers.docx")
    wrong = patch("paragraph:0", "pending", data_type="number")
    with pytest.raises(ValueError, match="须填写数值"):
        ops.fill(source, [wrong])
    batch = RowBatch(
        table=0,
        start_row=1,
        headers=["Count"],
        column_types={"Count": "number"},
        rows=[{"values": ["pending"], "sources": wrong.sources}],
    )
    with pytest.raises(ValueError, match="须填写数值"):
        ops.fill(source, batches=[batch])
    with pytest.raises(ValueError, match="须填写数值"):
        ops.extract([patch("first", 12.5), wrong])
    assert not store.artifacts(ws, ops.task)
    assert not store.extractions(ws)
    ok = ops.create_table(
        "Values", ["State", "Account"], [SummaryRow(values=[True, "0012"], sources=wrong.sources)]
    )
    book = load_workbook(result_path(store, ws, ok))
    assert book.active["A3"].data_type == "b" and book.active["A3"].value is True
    assert book.active["B3"].data_type == "s" and book.active["B3"].value == "0012"
    book.close()

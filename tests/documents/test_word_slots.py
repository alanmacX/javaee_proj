import json
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Pt, RGBColor
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from folio.api import create_app
from folio.config import Settings
from folio.documents.docx_write import write_docx
from folio.tools import Citation, DocumentTools, Patch


def _document(placement):
    document = Document()
    document.add_paragraph("登记表 · 保留标题")
    if placement == "paragraph":
        target = document.add_paragraph()
        paragraphs, address = [target], "paragraph:1"
    else:
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 1).text = "无需修改"
        target = table.cell(0, 0)
        paragraphs = [target.paragraphs[0]]
        if placement == "cell_leading_blank":
            paragraphs = [target.add_paragraph()]
        if placement == "cell_lines":
            paragraphs.append(target.add_paragraph())
        address = "table:0/row:0/cell:0"
    paragraph = paragraphs[0]
    paragraph.add_run("姓名：").bold = True
    name = paragraph.add_run("________")
    name.italic = True
    name.font.color.rgb = RGBColor(128, 32, 64)
    paragraph = paragraphs[-1]
    paragraph.add_run("　学号：").bold = True
    identifier = paragraph.add_run("________")
    identifier.underline = True
    identifier.font.size = Pt(13)
    paragraph.add_run("　保留文字")
    return document, address


def _target(document, placement):
    return document.paragraphs[1] if placement == "paragraph" else document.tables[0].cell(0, 0)


def _styles(target):
    paragraphs = [target] if hasattr(target, "runs") else target.paragraphs
    return [
        [run._r.rPr.xml if run._r.rPr is not None else None for run in p.runs] for p in paragraphs
    ]


def _patch(address, value, index=None, marker="________"):
    return Patch(
        address=address,
        value=value,
        placeholder=marker,
        slot_index=index,
        data_type="identifier" if value.startswith("0") else "text",
        sources=[
            Citation(document_id="task_input", address="request", quote=value),
        ],
    )


@pytest.mark.parametrize("placement", ["paragraph", "cell", "cell_lines", "cell_leading_blank"])
def test_original_slot_indexes_survive_fill_continuation_and_manual_revision(tmp_path, placement):
    app = create_app(Settings(data_dir=tmp_path / "data", api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Registration")["id"]
        document, address = _document(placement)
        styles = _styles(_target(document, placement))
        stream = BytesIO()
        document.save(stream)
        original = stream.getvalue()
        template = store.add_document(workspace, "登记.docx", "template", original)
        task = store.create_task(workspace, "姓名 Alice，学号 00124", template["id"])["id"]
        ops = DocumentTools(store, workspace, task)
        structure = ops.read(template["id"], include_structure=True)["structure"]
        slots = [slot for slot in structure["word_slots"] if slot["address"] == address]
        assert [slot["slot_index"] for slot in slots] == [0, 1]
        assert [slot["placeholder"] for slot in slots] == ["________", "________"]
        with pytest.raises(ValueError, match="不唯一"):
            ops.fill(template["id"], [_patch(address, "Alice")])
        first = ops.fill(
            template["id"],
            [_patch(address, "Alice", 0)],
            missing_items=[
                {
                    "description": "Student ID",
                    "targets": [{"address": address, "slot_index": 1}],
                }
            ],
        )
        store.finish_task(workspace, task, "completed")
        first_report = first["report"]
        base = f"/api/workspaces/{workspace}/artifacts"
        premature = client.post(
            f"{base}/{first['artifact_id']}/edit",
            json={
                "resolved_missing": ["Student ID"],
            },
        )
        assert premature.status_code == 422
        structure = ops.read(first["artifact_id"], kind="artifact", include_structure=True)[
            "structure"
        ]
        slots = [slot for slot in structure["word_slots"] if slot["address"] == address]
        assert [(slot["slot_index"], slot["filled"]) for slot in slots] == [(0, True), (1, False)]
        next_task = store.create_task(workspace, "学号 00124，姓名 Alice", template["id"])["id"]
        continuation = DocumentTools(store, workspace, next_task)
        with pytest.raises(ValueError, match="不唯一"):
            continuation.fill(
                template["id"], [_patch(address, "00124")], base_artifact_id=first["artifact_id"]
            )
        with pytest.raises(ValueError, match="禁止覆盖"):
            continuation.fill(
                template["id"], [_patch(address, "Alice", 0)], base_artifact_id=first["artifact_id"]
            )
        second = continuation.fill(
            template["id"],
            [_patch(address, "00124", 1)],
            missing_items=[],
            base_artifact_id=first["artifact_id"],
        )
        store.finish_task(workspace, next_task, "completed")
        preview = client.get(f"{base}/{second['artifact_id']}").json()
        cell = next(
            cell
            for grid in preview["grids"]
            for row in grid["rows"]
            for cell in row["cells"]
            if cell["address"] == address
        )
        assert [(slot["slot_index"], slot["edit_value"]) for slot in cell["edit_slots"]] == [
            (0, "Alice"),
            (1, "00124"),
        ]
        assert second["report"]["patches"][0] == first_report["patches"][0]
        assert not second["report"]["missing"]
        rejected = client.post(
            f"{base}/{second['artifact_id']}/edit",
            json={
                "edits": [{"address": address, "placeholder": "________", "value": "00999"}],
            },
        )
        assert rejected.status_code == 422
        response = client.post(
            f"{base}/{second['artifact_id']}/edit",
            json={
                "edits": [{"address": address, "slot_index": 1, "value": "00999"}],
            },
        )
        assert response.status_code == 201, response.text
        revised = response.json()
        assert revised["report"]["patches"][0] == first_report["patches"][0]
        assert len(revised["report"]["patches"]) == 2
        assert revised["report"]["patches"][1]["source"] == "人工修订"
        for artifact_id, expected in [
            (first["artifact_id"], "________"),
            (second["artifact_id"], "00124"),
            (revised["id"], "00999"),
        ]:
            downloaded = Document(BytesIO(client.get(f"{base}/{artifact_id}/download").content))
            target = _target(downloaded, placement)
            assert "姓名：Alice" in target.text and f"学号：{expected}" in target.text
            assert target.text.endswith("　保留文字")
            assert _styles(target) == styles
            assert downloaded.paragraphs[0].text == "登记表 · 保留标题"
            if placement != "paragraph":
                assert downloaded.tables[0].cell(0, 1).text == "无需修改"
        assert (
            Path(store.document(workspace, template["id"], with_blocks=False)["path"]).read_bytes()
            == original
        )


@pytest.mark.parametrize("index", [-1, 2, True])
def test_invalid_slot_indexes_are_rejected_without_writing(tmp_path, index):
    source, output = tmp_path / "source.docx", tmp_path / "output.docx"
    document, address = _document("paragraph")
    document.save(source)
    with pytest.raises(ValueError, match="slot_index"):
        write_docx(
            source,
            output,
            [{"address": address, "value": "Alice", "slot_index": index}],
            (),
            original=source,
        )
    assert not output.exists()


def test_two_identical_slots_in_one_batch_are_distinct_and_duplicate_index_is_rejected(tmp_path):
    source, output = tmp_path / "source.docx", tmp_path / "output.docx"
    document, address = _document("cell")
    document.save(source)
    patches = [
        {"address": address, "slot_index": 1, "value": "00124"},
        {"address": address, "slot_index": 0, "value": "Alice"},
    ]
    write_docx(source, output, patches, (), original=source)
    assert _target(Document(output), "cell").text == "姓名：Alice　学号：00124　保留文字"
    with pytest.raises(ValueError, match="重复写入"):
        write_docx(source, output, [patches[0], patches[0]], (), original=source)


def test_slot_index_counts_all_original_placeholders_and_can_fill_later_slots_first(tmp_path):
    source, first, second = [tmp_path / f"{name}.docx" for name in ("source", "first", "second")]
    document = Document()
    document.add_paragraph("Code: {{code}}; Name: ________; ID: ________")
    document.save(source)
    patches = [
        {"address": "paragraph:0", "slot_index": 2, "placeholder": "________", "value": "0042"},
        {"address": "paragraph:0", "slot_index": 1, "placeholder": "________", "value": "Alice"},
    ]
    write_docx(source, first, patches, (), original=source)
    assert Document(first).paragraphs[0].text == "Code: {{code}}; Name: Alice; ID: 0042"
    write_docx(
        first,
        second,
        [{"address": "paragraph:0", "slot_index": 0, "value": "Z"}],
        (),
        original=source,
        prior_patches=patches,
    )
    assert Document(second).paragraphs[0].text == "Code: Z; Name: Alice; ID: 0042"


def test_excel_indexed_slots_remain_compatible_with_shared_revision_helpers(tmp_path):
    from folio.documents.xlsx_write import write_xlsx

    source, first, second = [tmp_path / f"{name}.xlsx" for name in ("source", "first", "second")]
    book = Workbook()
    book.active["A1"] = "Name: ________; ID: ________"
    book.save(source)
    first_patches = [{"address": "Sheet!A1", "slot_index": 0, "value": "Alice"}]
    write_xlsx(source, first, first_patches, (), original=source)
    write_xlsx(
        first,
        second,
        [{"address": "Sheet!A1", "slot_index": 1, "value": "00124"}],
        (),
        original=source,
        prior_patches=first_patches,
    )
    result = load_workbook(second)
    assert result.active["A1"].value == "Name: Alice; ID: 00124"
    result.close()


def test_old_unique_placeholder_reports_can_be_revised_with_new_slot_indexes(tmp_path):
    app = create_app(Settings(data_dir=tmp_path / "data", api_key=""))
    with TestClient(app) as client:
        store = app.state.store
        workspace = store.create_workspace("Legacy")["id"]
        doc = Document()
        doc.add_paragraph("Name: {{name}}; Office: {{office}}")
        stream = BytesIO()
        doc.save(stream)
        template = store.add_document(workspace, "Form.docx", "template", stream.getvalue())
        task = store.create_task(workspace, "Alice Research", template["id"])["id"]
        ops = DocumentTools(store, workspace, task)
        result = ops.fill(
            template["id"],
            [
                _patch("paragraph:0", "Alice", marker="{{name}}"),
                _patch("paragraph:0", "Research", marker="{{office}}"),
            ],
        )
        store.finish_task(workspace, task, "completed")
        report = result["report"]
        for patch in report["patches"]:
            patch.pop("slot_index", None)
        with store.connect() as connection:
            connection.execute(
                "UPDATE artifacts SET report=? WHERE workspace=? AND id=?",
                (json.dumps(report), workspace, result["artifact_id"]),
            )
        response = client.post(
            f"/api/workspaces/{workspace}/artifacts/{result['artifact_id']}/edit",
            json={
                "edits": [{"address": "paragraph:0", "slot_index": 1, "value": "Lab"}],
            },
        )
        assert response.status_code == 201, response.text
        patches = response.json()["report"]["patches"]
        assert len(patches) == 2
        assert patches[0] == report["patches"][0]
        assert patches[1]["slot_index"] == 1 and patches[1]["value"] == "Lab"



def test_docx_fill_template_protects_word_fields_and_table_headers(tmp_path):
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    from folio.documents.docx_write import write_docx

    template = tmp_path / "form.docx"
    output = tmp_path / "out.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.rows[0]._tr.get_or_add_trPr().append(parse_xml(f"<w:tblHeader {nsdecls('w')}/>"))
    table.cell(0, 0).text = ""
    table.cell(0, 1).text = "数值"
    table.cell(1, 0).text = "合计"
    table.cell(1, 1).paragraphs[0]._p.append(
        parse_xml(
            f'<w:fldSimple {nsdecls("w")} w:instr=" =SUM(ABOVE) ">'
            f"<w:r><w:t/></w:r></w:fldSimple>"
        )
    )
    doc.save(template)

    with pytest.raises(ValueError, match="表头"):
        write_docx(
            template,
            output,
            patches=[{"address": "table:0/row:0/cell:0", "value": "覆盖表头"}],
            batches=[],
            original=template,
        )
    with pytest.raises(ValueError, match="公式或域"):
        write_docx(
            template,
            output,
            patches=[{"address": "table:0/row:1/cell:1", "value": "999"}],
            batches=[],
            original=template,
        )

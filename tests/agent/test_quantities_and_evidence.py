import io
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from folio.api import create_app
from folio.config import Settings
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch, RowBatch
from folio.tools.models import Derivation, NumericInput, SourceRange


def cite(quote):
    return Citation(document_id="task_input", address="request", quote=quote)


def workspace(tmp_path, request):
    store = Store(tmp_path)
    ws = store.create_workspace("Evidence")["id"]
    task = store.create_task(ws, request, None)["id"]
    return store, ws, DocumentTools(store, ws, task)


def test_currency_sign_and_magnitude_are_one_piece_of_evidence(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Evidence")["id"]
    cases = [
        ("-$125.00", -125), ("$-125.00", -125), ("- $ 125.00", -125),
        ("-USD 125.00", -125), ("USD -125.00", -125), ("−€１２５.００", -125),
        ("($125.00)", -125), ("+$125.00", 125), ("USD 125.00", 125),
        ("USD (125.00)", -125), ("-US$125.00", -125), ("( USD 125.00 )", -125),
        ("-125.00 €", -125), ("(125.00 EUR)", -125), ("-US $125.00", -125),
    ]
    for amount, expected in cases:
        task = store.create_task(ws, f"Refund: {amount}", None)["id"]
        ops = DocumentTools(store, ws, task)
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            ops.extract([Patch(address="Refund", value=-expected, sources=[cite(amount)])])
        result = ops.extract([Patch(address="Refund", value=expected, sources=[cite(amount)])])
        store.finish_task(ws, ops.task, "completed")
        assert result["report"]["fields"][0]["value"] == expected
        assert result["report"]["fields"][0]["sources"][0]["quote"] == amount
        with pytest.raises(ValueError, match="数值与引用原文不匹配"):
            digits = "１２５" if "１２５" in amount else "125"
            ops.extract([Patch(address="Cropped", value=125, sources=[cite(digits)])])


def test_currency_cannot_be_overridden_by_another_fields_unit(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Override")["id"]
    for unit in ("USD", "1"):
        for first, second in (("USD 100", "EUR 1"), ("100 $", "1 €")):
            task = store.create_task(
                ws, f"Revenue: {first}; Cost: {second}; Unit header: USD", None
            )["id"]
            ops = DocumentTools(store, ws, task)
            derivation = Derivation(operation="sum", output_unit=unit, inputs=[
                NumericInput(value=100, unit=unit, sources=[cite(first)],
                             unit_sources=[cite("USD")]),
                NumericInput(value=1, unit=unit, sources=[cite(second)],
                             unit_sources=[cite("USD")]),
            ])
            with pytest.raises(ValueError, match="单位"):
                ops.extract([Patch(address="Total", value=101, sources=[cite(first)],
                                   derivation=derivation)])
            assert store.artifacts(ws, ops.task) == []
    assert store.extractions(ws) == []


def test_same_currency_arithmetic_retains_signed_inputs(tmp_path):
    store = Store(tmp_path)
    ws = store.create_workspace("Signed")["id"]
    for unit in ("USD", "$", "€"):
        first, second = f"{unit} 100", f"-{unit} 1"
        task = store.create_task(ws, f"First: {first}; Second: {second}", None)["id"]
        ops = DocumentTools(store, ws, task)
        derivation = Derivation(operation="sum", output_unit=unit, inputs=[
            NumericInput(value=100, unit=unit, sources=[cite(first)]),
            NumericInput(value=-1, unit=unit, sources=[cite(second)]),
        ])
        result = ops.extract([Patch(address="Total", value=99, sources=[cite(first)],
                                    derivation=derivation)])
        assert result["report"]["fields"][0]["value"] == 99


def test_batch_evidence_context_is_shared_only_within_a_call(tmp_path, monkeypatch):
    store, ws, ops = workspace(tmp_path, "Copy")
    data, form = Workbook(), Workbook()
    data.active.title = "Values"
    headers = ["A", "B", "C"]
    data.active.append(headers)
    form.active.append(headers)
    for row in range(1, 31):
        data.active.append([row * 100 + col for col in range(3)])

    def upload(book, name, role):
        output = io.BytesIO()
        book.save(output)
        book.close()
        return store.add_document(ws, name, role, output.getvalue())["id"]

    source = upload(data, "source.xlsx", "source")
    template = upload(form, "target.xlsx", "template")
    original = store.document
    reads = Counter()

    def count(workspace, document, **kwargs):
        if kwargs.get("with_blocks", True):
            reads[document] += 1
        return original(workspace, document, **kwargs)

    monkeypatch.setattr(store, "document", count)
    result = ops.fill(template, batches=[RowBatch(
        sheet="Sheet", start_row=2, headers=headers,
        source=SourceRange(document_id=source, sheet="Values", start_row=2, end_row=31,
                           columns=["A", "B", "C"]),
    )])
    assert reads[source] == 2  # One range read and one shared citation context for all 90 cells.
    path = Path(store.artifact(ws, result["artifact_id"])["path"])
    book = load_workbook(path, data_only=True)
    assert book.active["A2"].value == 100 and book.active["C31"].value == 3002
    book.close()
    store.finish_task(ws, ops.task, "completed")
    store.archive_document(ws, source)
    with pytest.raises(ValueError):
        ops.extract([Patch(address="Must reload", value=100, sources=[Citation(
            document_id=source, address="Values!A2", quote="100",
        )])])
    assert reads[source] == 3


def test_exact_filename_is_not_displaced_by_a_body_mention(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    with TestClient(app) as client:
        store = app.state.store
        ws = store.create_workspace("Search")["id"]
        foreign = store.create_workspace("Other")["id"]
        exact = store.add_document(ws, "unique-leaflet.txt", "source", b"Original leaflet")
        catalog = store.add_document(ws, "catalog.txt", "source", b"See unique-leaflet.txt")
        store.add_document(foreign, "unique-leaflet.txt", "source", b"Private")
        ops = DocumentTools(store, ws, store.create_task(ws, "Find", None)["id"])
        hits = ops.search(["unique-leaflet.txt"], 10)
        assert hits[0]["document_id"] == exact["id"]
        assert {hit["document_id"] for hit in hits} == {exact["id"], catalog["id"]}
        response = client.get(f"/api/workspaces/{ws}/search", params={"q": "unique-leaflet.txt"})
        assert response.status_code == 200
        assert "Private" not in response.text
        assert exact["id"] in response.text and catalog["id"] in response.text

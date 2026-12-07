from io import BytesIO
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from folio.documents.validation import DocumentValidationError
from folio.store import Store
from folio.tools import Citation, DocumentTools, Patch
from folio.tools.models import Derivation, MissingItem, MissingTarget, NumericInput, SummaryRow


def _session(tmp_path, suffix, *, conflict=None, unbound=False):
    if suffix == "xlsx":
        document = Workbook()
        document.active.append(["{{name}}", "{{dept}}", "{{office}}"])
        addresses = ["Sheet!A1", "Sheet!B1", "Sheet!C1"]
    elif suffix == "docx":
        document = Document()
        row = document.add_table(rows=1, cols=3).rows[0]
        for cell, text in zip(row.cells, ["{{name}}", "{{dept}}", "{{office}}"], strict=True):
            cell.text = text
        addresses = [f"table:0/row:0/cell:{column}" for column in range(3)]
    else:
        document = None
        addresses = [f"line:{row}/offset:0" for row in range(3)]
    if document is not None:
        stream = BytesIO()
        document.save(stream)
        contents = stream.getvalue()
    else:
        contents = b"Name: {{name}}\r\nDept: {{dept}}\r\nOffice: {{office}}\r\n"
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Resolution")["id"]
    conversation = store.create_conversation(workspace, "Forms")["id"]
    template = store.add_document(workspace, f"Form.{suffix}", "source", contents)
    task = store.create_task(workspace, "Name Alpha; Dept Science", None, conversation)["id"]
    item = MissingItem(
        description="Contact decision",
        targets=[]
        if unbound
        else [
            MissingTarget(address=addresses[1], placeholder="{{dept}}"),
        ],
        unresolved_conflict=conflict,
    )
    first = DocumentTools(store, workspace, task).fill(
        template["id"],
        [_patch(addresses[0], "Alpha")],
        missing_items=[item],
        notices=["Old context", "Still relevant"],
    )
    store.finish_task(workspace, task, "completed")
    return store, workspace, conversation, template["id"], first, addresses, contents


def _ops(
    store, workspace, conversation, template, *, selected=(), request="Dept Science; Office North"
):
    task = store.create_task(
        workspace, request, None, conversation, supplementary_document_ids=list(selected)
    )["id"]
    return DocumentTools(store, workspace, task)


def _patch(address, value, *, sources=None):
    return Patch(
        address=address,
        value=value,
        sources=sources
        or [
            Citation(document_id="task_input", address="request", quote=str(value)),
        ],
    )


def _source(store, workspace, value="Science"):
    document = store.add_document(workspace, "Supplement.txt", "source", f"Dept: {value}".encode())
    return document["id"], [
        Citation(document_id=document["id"], address="line:0/offset:0", quote=value)
    ]


def _values(path):
    if path.suffix == ".xlsx":
        workbook = load_workbook(path)
        values = [workbook.active.cell(1, col).value for col in range(1, 4)]
        workbook.close()
        return values
    if path.suffix == ".docx":
        return [cell.text for cell in Document(path).tables[0].rows[0].cells]
    return [line.partition(": ")[2] for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    ("suffix", "authority", "method"),
    [
        ("xlsx", "instruction", "current_instruction"),
        ("docx", "selected", "selected_supplement"),
        ("txt", "adopted", "verified_current_source"),
        ("md", "instruction", "current_instruction"),
    ],
)
def test_verified_current_write_resolves_old_item_even_when_missing_is_omitted(
    tmp_path, suffix, authority, method
):
    store, workspace, conversation, template, first, addresses, original = _session(
        tmp_path, suffix
    )
    source, citations = _source(store, workspace)
    ops = _ops(
        store,
        workspace,
        conversation,
        template,
        selected=[source] if authority == "selected" else [],
    )
    result = ops.fill(
        template,
        [
            _patch(
                addresses[1], "Science", sources=None if authority == "instruction" else citations
            ),
            _patch(addresses[2], "North"),
        ],
        base_artifact_id=first["artifact_id"],
    )
    report = result["report"]
    assert report["missing"] == [] and report["missing_targets"] == {}
    assert report["unresolved_count"] == report["remaining_placeholder_count"] == 0
    [resolved] = report["resolved_this_run"]
    assert resolved["description"] == "Contact decision" and resolved["method"] == method
    assert resolved["task_id"] == ops.task and resolved["sources"][0]["quote"] == "Science"
    assert report["resolved_history"] == report["resolved_this_run"]
    assert report["notices"] == first["report"]["notices"] and report["notices_history"] == []
    assert report["written_count"] == 2 and len(report["written_this_run"]) == 2
    assert all("value" not in entry for entry in report["written_this_run"])
    assert _values(Path(store.artifact(workspace, result["artifact_id"])["path"])) == [
        "Alpha",
        "Science",
        "North",
    ]
    assert (
        Path(store.document(workspace, template, with_blocks=False)["path"]).read_bytes()
        == original
    )


@pytest.mark.parametrize(
    ("suffix", "reason"),
    [
        ("xlsx", "outside_selection"),
        ("docx", "unsupported_value"),
        ("txt", "historical_instruction"),
        ("md", "unbound"),
        ("xlsx", "conflict"),
    ],
)
def test_untrusted_unbound_or_conflicting_items_cannot_be_hidden_by_empty_list(
    tmp_path, suffix, reason
):
    store, workspace, conversation, template, first, addresses, _ = _session(
        tmp_path,
        suffix,
        conflict=True if reason == "conflict" else None,
        unbound=reason == "unbound",
    )
    source, citations = _source(store, workspace)
    other, _ = _source(store, workspace, "Engineering")
    ops = _ops(
        store,
        workspace,
        conversation,
        template,
        selected=[other] if reason == "outside_selection" else [],
    )
    value = "Math" if reason == "unsupported_value" else "Science"
    if reason == "historical_instruction":
        citations = [
            Citation(
                document_id="task_input",
                address="request",
                quote="Science",
                source_task_id=store.artifact(workspace, first["artifact_id"])["task"],
            )
        ]
    elif reason in {"unbound", "conflict"}:
        citations = None
    result = ops.fill(
        template,
        [_patch(addresses[1], value, sources=citations)],
        missing=[],
        base_artifact_id=first["artifact_id"],
    )
    assert result["report"]["missing"] == ["Contact decision"]
    assert result["report"]["resolved_this_run"] == []
    assert result["report"]["missing_targets"] == first["report"]["missing_targets"]


@pytest.mark.parametrize("suffix", ["xlsx", "docx", "txt"])
def test_explicit_conflict_clear_still_requires_a_verified_write_and_final_file(tmp_path, suffix):
    store, workspace, conversation, template, first, addresses, _ = _session(
        tmp_path, suffix, conflict=True
    )
    ops = _ops(store, workspace, conversation, template)
    item = MissingItem(description="Contact decision", targets=[], unresolved_conflict=False)
    unchanged = ops.fill(
        template,
        [_patch(addresses[2], "North")],
        missing_items=[item],
        base_artifact_id=first["artifact_id"],
    )
    assert unchanged["report"]["missing"] == ["Contact decision"]
    corrected = ops.fill(
        template,
        [_patch(addresses[1], "Science")],
        missing_items=[item],
        base_artifact_id=unchanged["artifact_id"],
    )
    assert corrected["report"]["missing"] == [] and not corrected["report"]["missing_conflicts"]
    assert corrected["report"]["resolved_this_run"][0]["description"] == item.description


@pytest.mark.parametrize("same_task", [True, False])
def test_notices_and_resolution_history_are_distinct_from_current_report(tmp_path, same_task):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, "docx")
    ops = _ops(store, workspace, conversation, template)
    resolved = ops.fill(
        template,
        [_patch(addresses[1], "Science")],
        base_artifact_id=first["artifact_id"],
        notices=["Still relevant", "New context"],
    )
    assert resolved["report"]["notices"] == ["Still relevant", "New context"]
    assert [item["notice"] for item in resolved["report"]["notices_history"]] == ["Old context"]
    if not same_task:
        store.finish_task(workspace, ops.task, "completed")
        ops = _ops(store, workspace, conversation, template)
    final = ops.fill(
        template,
        [_patch(addresses[2], "North")],
        notices=[],
        base_artifact_id=resolved["artifact_id"],
    )
    assert final["report"]["notices"] == []
    assert [item["notice"] for item in final["report"]["notices_history"]] == [
        "Old context",
        "Still relevant",
        "New context",
    ]
    assert final["report"]["resolved_history"] == resolved["report"]["resolved_history"]
    assert bool(final["report"]["resolved_this_run"]) is same_task


@pytest.mark.parametrize("suffix", ["xlsx", "docx", "txt"])
def test_first_binding_returns_real_slot_diagnostics_and_does_not_publish_failure(tmp_path, suffix):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, suffix)
    ops = _ops(store, workspace, conversation, template)
    outputs = set((store.root / workspace / "outputs").iterdir())
    cases = [
        (
            {"missing": ["Phone"], "missing_targets": {"Different key": []}},
            "missing_key_mismatch",
            "missing_targets",
        ),
        (
            {
                "missing": ["Phone"],
                "missing_targets": {"Phone": [{"address": addresses[1], "placeholder": "Dept"}]},
            },
            "missing_placeholder_format",
            "placeholder",
        ),
        (
            {
                "missing_items": [
                    MissingItem(
                        description="Phone",
                        targets=[MissingTarget(address=addresses[1], placeholder="{{wrong}}")],
                    )
                ]
            },
            "missing_placeholder_not_unique",
            "placeholder",
        ),
        (
            {
                "missing_items": [
                    MissingItem(
                        description="Phone",
                        targets=[MissingTarget(address=addresses[1], slot_index=9)],
                    )
                ]
            },
            "missing_slot_out_of_range",
            "slot_index",
        ),
    ]
    for arguments, code, final_path in cases:
        with pytest.raises(DocumentValidationError) as error:
            ops.fill(
                template,
                [_patch(addresses[2], "North")],
                base_artifact_id=first["artifact_id"],
                **arguments,
            )
        details = error.value.details
        assert details["code"] == code and details["path"][-1] == final_path
        if code == "missing_key_mismatch":
            assert details["received_keys"] == ["Different key"] and details["allowed"] == ["Phone"]
        else:
            assert details["slots"] == [{"slot_index": 0, "placeholder": "{{dept}}"}]
            if "missing_items" in arguments:
                assert details["path"][:4] == ["missing_items", 0, "targets", 0]
        assert store.artifacts(workspace, ops.task) == []
        assert set((store.root / workspace / "outputs").iterdir()) == outputs


def test_generated_table_uses_the_same_single_list_binding_contract(tmp_path):
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Tables")["id"]
    task = store.create_task(workspace, "Name Alpha", None)["id"]
    ops = DocumentTools(store, workspace, task)
    row = SummaryRow(
        values=["Alpha", ""],
        sources=[Citation(document_id="task_input", address="request", quote="Alpha")],
    )
    result = ops.create_table(
        "Summary",
        ["Name", "Office"],
        [row],
        missing_items=[
            MissingItem(description="Office", targets=[MissingTarget(address="汇总表!B3")]),
        ],
    )
    assert result["report"]["missing_targets"] == {"Office": [{"address": "汇总表!B3"}]}
    with pytest.raises(DocumentValidationError) as error:
        ops.create_table(
            "Summary",
            ["Name", "Office"],
            [row],
            missing_items=[
                MissingItem(
                    description="Office",
                    targets=[MissingTarget(address="汇总表!B3", placeholder="{{office}}")],
                ),
            ],
        )
    assert error.value.details["slots"] == [{"slot_index": 0, "placeholder": ""}]


def test_validated_numeric_derivation_can_resolve_without_output_number_in_quote(tmp_path):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, "xlsx")
    ops = _ops(store, workspace, conversation, template, request="2; 3")
    sources = [
        Citation(document_id="task_input", address="request", quote=str(value)) for value in (2, 3)
    ]
    patch = Patch(
        address=addresses[1],
        value=5,
        data_type="number",
        sources=[sources[0]],
        derivation=Derivation(
            operation="sum",
            output_unit="1",
            inputs=[
                NumericInput(value=value, unit="1", sources=[source])
                for value, source in zip((2, 3), sources, strict=True)
            ],
        ),
    )
    result = ops.fill(template, [patch], base_artifact_id=first["artifact_id"])
    assert result["report"]["missing"] == []
    assert result["report"]["resolved_this_run"][0]["method"] == "current_instruction"


@pytest.mark.parametrize("suffix", ["xlsx", "docx", "txt"])
def test_first_binding_rejects_well_formed_but_nonexistent_addresses(tmp_path, suffix):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, suffix)
    ops = _ops(store, workspace, conversation, template)
    phantom = {
        "xlsx": "Sheet!Z999",
        "docx": "paragraph:999",
        "txt": "line:999/offset:0",
        "md": "line:999/offset:0",
    }[suffix]
    with pytest.raises(DocumentValidationError) as error:
        ops.fill(
            template,
            [_patch(addresses[2], "North")],
            base_artifact_id=first["artifact_id"],
            missing_items=[
                MissingItem(description="New item", targets=[MissingTarget(address=phantom)])
            ],
        )
    assert error.value.details["code"] == "missing_address_not_found"
    assert error.value.details["path"] == ["missing_items", 0, "targets", 0, "address"]
    assert error.value.details["received"] == phantom
    assert error.value.details["allowed"] and error.value.details["slots"] == []
    assert store.artifacts(workspace, ops.task) == []


def test_repeated_word_slots_require_real_original_index_in_missing_items(tmp_path):
    store = Store(tmp_path / "data")
    workspace = store.create_workspace("Slots")["id"]
    document = Document()
    document.add_paragraph("Name: ________; Office: ________")
    raw = BytesIO()
    document.save(raw)
    template = store.add_document(workspace, "Form.docx", "template", raw.getvalue())["id"]
    task = store.create_task(workspace, "Name Alpha", template)["id"]
    ops = DocumentTools(store, workspace, task)
    patch = Patch(
        address="paragraph:0",
        value="Alpha",
        slot_index=0,
        sources=[
            Citation(document_id="task_input", address="request", quote="Alpha"),
        ],
    )
    with pytest.raises(DocumentValidationError) as error:
        ops.fill(
            template,
            [patch],
            missing_items=[
                MissingItem(
                    description="Office",
                    targets=[
                        MissingTarget(address="paragraph:0", placeholder="________"),
                    ],
                )
            ],
        )
    assert error.value.details["slots"] == [
        {"slot_index": 0, "placeholder": "________"},
        {"slot_index": 1, "placeholder": "________"},
    ]
    result = ops.fill(
        template,
        [patch],
        missing_items=[
            MissingItem(
                description="Office",
                targets=[
                    MissingTarget(address="paragraph:0", placeholder="________", slot_index=1),
                ],
            )
        ],
    )
    assert result["report"]["missing_targets"]["Office"][0]["slot_index"] == 1


def test_single_list_contract_rejects_mixed_or_duplicate_descriptions(tmp_path):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, "txt")
    ops = _ops(store, workspace, conversation, template)
    with pytest.raises(DocumentValidationError) as error:
        ops.fill(
            template,
            [_patch(addresses[1], "Science")],
            missing=[],
            missing_items=[],
            base_artifact_id=first["artifact_id"],
        )
    assert error.value.details["code"] == "mixed_missing_contracts"
    with pytest.raises(DocumentValidationError) as error:
        ops.fill(
            template,
            [_patch(addresses[1], "Science")],
            base_artifact_id=first["artifact_id"],
            missing_items=[MissingItem(description="Same"), MissingItem(description="Same")],
        )
    assert error.value.details["code"] == "duplicate_missing_item"
    assert store.artifacts(workspace, ops.task) == []


def test_different_current_source_quotes_do_not_silently_resolve_a_text_conflict(tmp_path):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, "xlsx")
    _, science = _source(store, workspace, "Science")
    _, engineering = _source(store, workspace, "Engineering")
    ops = _ops(store, workspace, conversation, template)
    result = ops.fill(
        template,
        [_patch(addresses[1], "Science", sources=[*science, *engineering])],
        missing=[],
        base_artifact_id=first["artifact_id"],
    )
    assert result["report"]["missing"] == ["Contact decision"]
    assert not result["report"]["resolved_this_run"]



@pytest.mark.parametrize(
    ("suffix", "data_type", "source_value", "written_value", "quote", "expected_resolved"),
    [
        ("xlsx", "contact", "9123456", "9123456", "9123456", True),
        ("docx", "identifier", "9123456", "123456", "9123456", False),
        ("txt", "", "9123456", "912345", "9123456", False),
        ("md", "contact", "-12345", "-12345", "-12345", True),
        ("xlsx", "contact", "-12345", "12345", "-12345", False),
        ("docx", "identifier", "9123456", "123456", "123456", False),
    ],
)
def test_text_resolution_requires_whole_original_tokens(
    tmp_path,
    suffix,
    data_type,
    source_value,
    written_value,
    quote,
    expected_resolved,
):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, suffix)
    _, citations = _source(store, workspace, source_value)
    citations[0].quote = quote
    ops = _ops(store, workspace, conversation, template)
    result = ops.fill(
        template,
        [Patch(address=addresses[1], value=written_value, data_type=data_type, sources=citations)],
        missing=[],
        base_artifact_id=first["artifact_id"],
    )
    assert (
        _values(Path(store.artifact(workspace, result["artifact_id"])["path"]))[1] == written_value
    )
    report = result["report"]
    assert bool(report["resolved_this_run"]) is expected_resolved
    assert report["missing"] == ([] if expected_resolved else ["Contact decision"])
    assert all(
        "_verified_text" not in source and "evidence_contexts" not in source
        for entry in report["resolved_this_run"]
        for source in entry["sources"]
    )



def test_composite_multi_token_value_auto_resolves_when_every_token_matches(tmp_path):
    store, workspace, conversation, template, first, addresses, _ = _session(tmp_path, "docx")
    _, citations = _source(store, workspace, "紧急联系人是林建国，电话 13905182233")
    ops = _ops(store, workspace, conversation, template)
    ok = ops.fill(
        template,
        [Patch(address=addresses[1], value="林建国 13905182233", sources=citations)],
        base_artifact_id=first["artifact_id"],
    )
    assert ok["report"]["missing"] == []
    assert len(ok["report"]["resolved_this_run"]) == 1

from pathlib import Path

import pytest
from test_missing_resolution import _ops, _session, _source, _values

from folio.tools import Patch


@pytest.mark.parametrize(
    "suffix,data_type",
    [
        ("xlsx", "contact"),
        ("docx", "identifier"),
        ("txt", ""),
        ("md", "contact"),
    ],
)
@pytest.mark.parametrize(
    "source_value,written_value,quote,expected_resolved",
    [
        ("9123456", "9123456", "9123456", True),
        ("9123456", "123456", "9123456", False),
        ("9123456", "912345", "9123456", False),
        ("-12345", "-12345", "-12345", True),
        ("-12345", "12345", "-12345", False),
        ("9123456", "123456", "123456", False),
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

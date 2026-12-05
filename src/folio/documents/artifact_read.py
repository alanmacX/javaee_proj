from pathlib import Path

from folio.documents import parse


def artifact_blocks(path: Path, report: dict) -> list[dict]:
    if path.suffix != ".json":
        return parse(path)
    return [
        {
            "address": (
                f"{field['record_group']} · {field['address']}"
                if field.get("record_group")
                else field["address"]
            ),
            "text": str(field["value"]),
        }
        for field in report.get("fields", [])
    ]

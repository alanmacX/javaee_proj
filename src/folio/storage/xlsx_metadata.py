"""Upgrade old indexed spreadsheets while retaining their original files and addresses."""

import json
import logging
from pathlib import Path

from folio.documents import parse
from folio.storage.library import replace_source_index

logger = logging.getLogger(__name__)


def migrate_xlsx_display(store):
    with store.connect() as conn:
        candidates = conn.execute(
            "SELECT workspace,id,path,role FROM documents WHERE coalesce(display_version,0)<1 "
            "AND role!='archived' AND lower(path) LIKE '%.xlsx'"
        ).fetchall()
    for document in candidates:
        try:
            blocks = parse(Path(document["path"]))
        except Exception as exc:
            logger.warning("Excel display migration deferred error_type=%s", type(exc).__name__)
            continue
        with store.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            changed = conn.execute(
                "UPDATE documents SET blocks=?,display_version=1 WHERE workspace=? AND id=? "
                "AND coalesce(display_version,0)<1",
                (json.dumps(blocks, ensure_ascii=False), document["workspace"], document["id"]),
            ).rowcount
            if changed and document["role"] == "source":
                replace_source_index(conn, document["workspace"], document["id"], blocks)

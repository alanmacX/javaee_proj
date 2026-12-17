from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient

from folio.api import create_app
from folio.config import Settings
from folio.services import imports


def _workspace(client, name):
    return client.post("/api/workspaces", json={"name": name}).json()["id"]


def _wait_import(client, url):
    start = monotonic()
    while monotonic() - start < 5:
        job = client.get(url).json()
        if job["status"] != "processing":
            return job
        sleep(0.02)
    raise AssertionError("import did not finish")


def test_import_responds_before_parsing_and_is_scoped_and_replayable(tmp_path, monkeypatch):
    started, release = Event(), Event()
    parse = imports.upload_document

    def slow_import(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return parse(*args, **kwargs)

    monkeypatch.setattr(imports, "upload_document", slow_import)
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        base = f"/api/workspaces/{_workspace(client, 'A')}/documents"
        other = f"/api/workspaces/{_workspace(client, 'B')}/documents"
        params = {"name": "资料.txt", "operation_id": "upload-1"}
        try:
            response = client.post(base + "/imports", params=params, content=b"receipt 123")
            assert response.status_code == 202
            url = f"/imports/{response.json()['id']}"
            assert started.wait(5)
            assert client.get(base + url).json()["status"] == "processing"
            assert client.get(other + url).status_code == 404
            assert client.get(base).json() == []
        finally:
            release.set()
        document = _wait_import(client, base + url)["document"]
        assert client.get(f"{base}/{document['id']}/download").content == b"receipt 123"
        assert client.get(f"{base}/{document['id']}").json()["blocks"][0]["text"] == "receipt 123"
        retry = client.post(base + "/imports", params=params, content=b"receipt 123").json()
        assert _wait_import(client, f"{base}/imports/{retry['id']}")["document"] == document
        assert len(client.get(base).json()) == 1


def test_raw_import_checks_size_even_without_content_length_and_surfaces_parse_error(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path, max_upload_bytes=32))) as client:
        base = f"/api/workspaces/{_workspace(client, 'A')}/documents/imports"
        params = {"name": "test.pdf", "operation_id": "upload-1"}
        assert client.post(base, params=params, content=b"x" * 33).status_code == 413
        assert client.post(base, params=params, content=iter([b"x" * 32, b"y"])).status_code == 413
        assert client.post(base, params=params, content=b"").status_code == 422
        accepted = client.post(base, params=params, content=b"not a PDF")
        assert accepted.status_code == 202
        failed = _wait_import(client, f"{base}/{accepted.json()['id']}")
        assert failed["status"] == "failed"
        assert "PDF" in failed["error"]


def test_batch_upload_imports_multiple_files_in_one_request(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        base = f"/api/workspaces/{_workspace(client, 'Batch')}/documents"
        resp = client.post(
            base + "/batch",
            data={"role": "source", "operation_ids": ["op-1", "op-2", "op-3"]},
            files=[
                ("files", ("a.txt", b"hello alpha", "text/plain")),
                ("files", ("bad.exe", b"mz", "application/octet-stream")),
                ("files", ("b.md", b"# beta", "text/markdown")),
            ],
        )
        assert resp.status_code == 201, resp.text
        results = resp.json()["results"]
        assert len(results) == 3
        assert results[0]["ok"] is True and results[0]["document"]["name"] == "a.txt"
        assert results[1]["ok"] is False
        assert results[2]["ok"] is True and results[2]["document"]["name"] == "b.md"
        assert len(client.get(base).json()) == 2

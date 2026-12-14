"""A native browser download must not rely on the HTML download attribute."""
from urllib.parse import quote
import logging

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from open_mediakit.server import Settings, create_app


def test_native_download_grants_are_redacted_from_access_logs():
    from open_mediakit.server import DownloadLogFilter

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s",
                               ("local", "GET", "/api/v1/downloads/private-grant/result.mp4", "1.1", 200), None)
    assert DownloadLogFilter().filter(record)
    assert "private-grant" not in record.getMessage()
    assert "/[redacted]/result.mp4" in record.getMessage()


@pytest.mark.parametrize("filename", ["result.mp4", "剪辑结果.mp4", "音频结果.wav", "image.png"])
def test_named_download_keeps_extension_without_auth_headers(tmp_path, filename, monkeypatch):
    from open_mediakit import configuration

    monkeypatch.setattr(configuration, "_path", None)
    monkeypatch.setattr("open_mediakit.server.time.time", lambda: 1000)
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key="fixture-token"))) as client:
        store = client.app.state.service.store
        file_id, name, path = store.new_upload(filename)
        path.write_bytes(b"synthetic native download fixture")
        record = store.add_file(file_id, name, path)
        endpoint = f"/api/v1/files/{file_id}/download"
        assert client.post(endpoint).status_code == 401
        client.headers["Authorization"] = "Bearer fixture-token"
        response = client.post(endpoint)
        assert response.status_code == 200
        link = response.json()["download_url"]
        assert link.endswith(quote(filename, safe=""))
        client.headers.pop("Authorization")
        downloaded = client.get(link)
        assert downloaded.status_code == 200
        assert downloaded.content == path.read_bytes()
        disposition = downloaded.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert quote(filename, safe="") in disposition
        assert downloaded.headers["content-type"].startswith(record["media_type"])
        assert downloaded.headers["cache-control"] == "no-store"
        assert client.head(link).status_code == 200
        partial = client.get(link, headers={"Range": "bytes=0-3"})
        assert partial.status_code == 206
        assert partial.content == path.read_bytes()[:4]
        assert client.get(link.replace(quote(filename, safe=""), "different.mp4")).status_code == 404
        assert client.get("/api/v1/downloads/invalid/result.mp4").status_code == 404
        assert client.get(f"/api/v1/files/{file_id}").status_code == 401
        monkeypatch.setattr("open_mediakit.server.time.time", lambda: 5000)
        assert client.get(link).status_code == 404

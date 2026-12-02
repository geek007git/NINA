from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread

import pytest

from nina.downloads import _filename, download
from nina.errors import ToolError


@pytest.fixture
def server():
    class Files(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/File?Sig=MiX")
                self.end_headers()
                return
            if self.path == "/other-scheme":
                self.send_response(302)
                self.send_header("Location", "file:///elsewhere")
                self.end_headers()
                return
            if self.path not in ("/File?Sig=MiX", "/short"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Disposition", 'attachment; filename="../Song.bin"')
            self.send_header("Content-Length", "12" if self.path == "/short" else "4")
            self.end_headers()
            self.wfile.write(b"NINA")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Files) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join()


def test_redirect_case_and_concurrent_downloads_keep_existing_files(tmp_path, server):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    original = folder / "Song.bin"
    original.write_bytes(b"original")
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: download(server + "/redirect", folder), range(2)))
    assert original.read_bytes() == b"original"
    assert {Path(r.data["path"]).name for r in results} == {"Song (1).bin", "Song (2).bin"}
    for result in results:
        dest = Path(result.data["path"])
        assert dest.parent == folder and dest.read_bytes() == b"NINA"
        assert result.data["bytes"] == 4
        if os.name == "nt":
            assert b"ZoneId=3" in Path(str(dest) + ":Zone.Identifier").read_bytes()
    assert not list(folder.glob("*.part"))


def test_incomplete_failed_or_cancelled_download_leaves_no_files(tmp_path, server):
    for route in ("/short", "/unknown", "/other-scheme"):
        with pytest.raises(ToolError):
            download(server + route, tmp_path)
    canceled = Event()
    canceled.set()
    with pytest.raises(ToolError, match="canceled"):
        download(server + "/File?Sig=MiX", tmp_path, cancel=canceled)
    assert list(tmp_path.iterdir()) == []
    assert _filename("..\\NUL.txt") == "download.txt"
    assert _filename("a:stream") == "a_stream"
    long_name = _filename("🚀" * 150 + ".zip")
    assert long_name.endswith(".zip") and len(long_name.encode("utf-16-le")) <= 400

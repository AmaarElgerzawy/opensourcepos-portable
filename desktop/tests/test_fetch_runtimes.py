import hashlib
import http.server
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from fetch_runtimes import ChecksumError, download_verified

PAYLOAD = b"runtime-bytes"
GOOD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server() -> Iterator[http.server.HTTPServer]:
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def _url(httpd: http.server.HTTPServer) -> str:
    return f"http://127.0.0.1:{httpd.server_address[1]}/runtime.zip"


def test_download_verified_rejects_bad_checksum(tmp_path: Path, server: http.server.HTTPServer) -> None:
    with pytest.raises(ChecksumError):
        download_verified(_url(server), "0" * 64, tmp_path)
    assert not any(tmp_path.iterdir())


def test_download_verified_returns_file_with_good_checksum(tmp_path: Path, server: http.server.HTTPServer) -> None:
    path = download_verified(_url(server), GOOD_SHA, tmp_path)
    assert path.read_bytes() == PAYLOAD


def test_download_verified_uses_cache(tmp_path: Path, server: http.server.HTTPServer) -> None:
    url = _url(server)
    first = download_verified(url, GOOD_SHA, tmp_path)
    server.shutdown()
    server.server_close()
    assert download_verified(url, GOOD_SHA, tmp_path) == first

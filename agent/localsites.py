"""Serve the fictional fixture sites on localhost (tests, eval and demos).

Two servers stand in for two domains: a fake "Instagram" and the open web
(portfolios, an artist-run space, exhibitions). HTML may reference the other
domain through ``{{IG}}`` / ``{{WEB}}`` placeholders, substituted at serve time.
Every non-GET request is recorded so tests can prove nothing was written.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

SITES_DIR = Path(__file__).resolve().parent.parent / "tests" / "sites"


@dataclass
class LocalSites:
    """Base URLs of the running fixture servers and the write attempts they received."""

    web: str
    ig: str
    writes: list[str] = field(default_factory=list)

    @property
    def ig_netloc(self) -> str:
        """``host:port`` of the fake Instagram server (for ``instagram_hosts``)."""
        return self.ig.split("://", 1)[1]


class _Handler(SimpleHTTPRequestHandler):
    """Static file handler that fills ``{{WEB}}``/``{{IG}}`` and records every write attempt."""

    def __init__(self, *args: Any, substitutions: dict[str, str], writes: list[str], **kwargs: Any) -> None:
        self.substitutions = substitutions
        self.writes = writes
        super().__init__(*args, **kwargs)

    def send_head(self) -> BinaryIO | None:
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / "index.html"
        if path.suffix != ".html" or not path.is_file():
            return super().send_head()
        body = path.read_text(encoding="utf-8")
        for key, value in self.substitutions.items():
            body = body.replace(key, value)
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        return BytesIO(data)

    def _record_write(self) -> None:
        self.writes.append(f"{self.command} {self.path}")
        self.send_error(405, "fixture sites are read-only")

    do_POST = do_PUT = do_DELETE = do_PATCH = _record_write

    def log_message(self, format: str, *args: object) -> None:  # silence request logs
        pass


@contextmanager
def serve_sites(root: Path = SITES_DIR) -> Iterator[LocalSites]:
    """Start both fixture servers on free ports; stop them on exit."""
    substitutions: dict[str, str] = {}
    writes: list[str] = []
    servers = []
    for name in ("web", "instagram"):
        handler = partial(_Handler, directory=str(root / name), substitutions=substitutions, writes=writes)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
    web, ig = (f"http://127.0.0.1:{s.server_port}" for s in servers)
    substitutions.update({"{{WEB}}": web, "{{IG}}": ig})
    try:
        yield LocalSites(web=web, ig=ig, writes=writes)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    import time

    with serve_sites() as served:
        print(f"open web : {served.web}/\nfake IG  : {served.ig}/ada.rossi.photo/  (netloc {served.ig_netloc})")
        print("Ctrl-C to stop")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass

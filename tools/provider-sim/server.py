"""A stand-in for every provider the connector catalog reaches, served over TLS from one process.

Routes by the Host header; the certificate it serves names every provider host, so a client
that trusts the simulator's CA connects as it would to the real thing. Each request lands in
requests.jsonl in the control directory, with whether it carried the provider's valid key and
whether a fixture answered it: an unmatched request is a 404 that names itself.

With answers.json in the control directory the simulator is a stub: it takes any credential, and
answers what no fixture does from that file ({"GET /v1/me": {...}}), else with an empty object.

Run: python3 server.py CONTROL_DIR   (CONTROL_DIR holds cert.pem and key.pem; the port is 443)
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import sys
import threading
from typing import override
from urllib.parse import urlsplit

from sim import Json, Request, Response, ok
from sim_fixtures import SERVICES

_HOSTS = {host: service for service in SERVICES for host in service.hosts}
_LOG_LOCK = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    control_dir: Path
    # What a stub answers by "METHOD /path"; None when the simulator is not one.
    answers: dict[str, Json] | None = None

    def _serve(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        parts = urlsplit(self.path)
        host = (self.headers.get("host") or "").split(":")[0].lower()
        req = Request(
            method=self.command,
            host=host,
            path=parts.path,
            query=dict(pair.split("=", 1) for pair in parts.query.split("&") if "=" in pair),
            headers={k.lower(): v for k, v in self.headers.items()},
            body=self.rfile.read(length) if length else b"",
        )
        service = _HOSTS.get(host)
        route = next((r for r in service.routes if r.matches(req)), None) if service else None
        authed = service is not None and service.authenticated(req, service.key)
        stubbed = self.answers is not None
        call = f"{req.method} {req.path}"
        matched = route is not None
        if self.answers is not None and call in self.answers:
            response = ok(self.answers[call])
        elif service is not None and route is not None:
            allowed = authed or route.public or stubbed
            response = route.respond(req) if allowed else service.refusal
        elif stubbed:
            response = ok({})
        else:
            response = Response(404, {"error": f"provider-sim: no fixture for {call} on {host}"})
        record = {
            "service": service.name if service else None,
            "host": host,
            "method": req.method,
            "path": req.path,
            "query": req.query,
            "authed": authed,
            "matched": matched,
            "status": response.status,
            "credential": req.credential(),
            "headers": req.headers,
            "body": req.body.decode(errors="replace")[:500],
        }
        with _LOG_LOCK, (self.control_dir / "requests.jsonl").open("a") as log:
            log.write(json.dumps(record) + "\n")
        if response.raw is not None:
            payload = response.raw.encode()
        else:
            payload = b"" if response.body is None else json.dumps(response.body).encode()
        self.send_response(response.status)
        self.send_header("content-type", response.headers.get("content-type", "application/json"))
        self.send_header("content-length", str(len(payload)))
        for name, value in response.headers.items():
            if name != "content-type":
                self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _serve

    @override
    def log_message(self, format: str, *args: object) -> None:
        return


def main(control_dir: Path) -> None:
    _Handler.control_dir = control_dir
    if (answers := control_dir / "answers.json").exists():
        _Handler.answers = json.loads(answers.read_text())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(control_dir / "cert.pem", control_dir / "key.pem")
    server = ThreadingHTTPServer(("0.0.0.0", 443), _Handler)  # noqa: S104  # nosec B104
    server.socket = context.wrap_socket(server.socket, server_side=True)
    (control_dir / "ready").write_text("1")
    server.serve_forever()


if __name__ == "__main__":
    main(Path(sys.argv[1]))

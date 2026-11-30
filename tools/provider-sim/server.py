"""A stand-in for every provider the connector catalog reaches, served over TLS from one process.

Routes by the Host header; the certificate it serves names every provider host, so a client
that trusts the simulator's CA connects as it would to the real thing. Each request lands in
requests.jsonl in the control directory, with whether it carried the provider's valid key and
whether a fixture answered it: an unmatched request is a 404 that names itself.

Run: python3 server.py CONTROL_DIR   (CONTROL_DIR holds cert.pem and key.pem; the port is 443)
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import ssl
import sys
import threading
from urllib.parse import urlsplit

from fixtures import SERVICES
from sim import Request, Response

_HOSTS = {host: service for service in SERVICES for host in service.hosts}
_LOG_LOCK = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    control_dir: Path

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
        authed, matched = False, False
        if service is None:
            response = Response(404, {"error": f"provider-sim: no service for host {host}"})
        else:
            authed = service.authenticated(req, service.key)
            route = next((r for r in service.routes if r.matches(req)), None)
            if route is None:
                response = Response(
                    404, {"error": f"provider-sim: no fixture for {req.method} {host}{req.path}"}
                )
            elif not authed and not route.public:
                matched, response = True, service.refusal
            else:
                matched, response = True, route.respond(req)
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

    def log_message(self, *_: object) -> None:
        return


def main(control_dir: Path) -> None:
    _Handler.control_dir = control_dir
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(control_dir / "cert.pem", control_dir / "key.pem")
    server = ThreadingHTTPServer(("0.0.0.0", 443), _Handler)  # noqa: S104  # nosec B104
    server.socket = context.wrap_socket(server.socket, server_side=True)
    (control_dir / "ready").write_text("1")
    server.serve_forever()


if __name__ == "__main__":
    main(Path(sys.argv[1]))

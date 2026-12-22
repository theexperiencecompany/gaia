"""mitmproxy addon: answer every request from one recording, and never touch the network.

A request matches on method and full URL, else on the URL without its query,
since pages put timestamps and random ids there. Repeats of one URL are served
in the order they were recorded, the last one again once they run out.
"""

from collections import defaultdict
from typing import Protocol
from urllib.parse import unquote

from mitmproxy import ctx, http, io

_MISS_STATUS = 404


class OptionLoader(Protocol):
    """The part of mitmproxy's addon loader used here."""

    def add_option(self, *option: object) -> None:
        """Declare an option by its name, type, default and help text."""


def _spelling(url: str) -> str:
    """One spelling per URL: engines differ on which characters they percent-encode."""
    return unquote(url)


class Replay:
    """Serves the flows of the file named by the parity_flows option."""

    def __init__(self) -> None:
        self.exact: dict[tuple[str, str], list[http.Response]] = defaultdict(list)
        self.by_path: dict[tuple[str, str], list[http.Response]] = defaultdict(list)
        self.served: dict[tuple[str, str], int] = defaultdict(int)

    def load(self, loader: OptionLoader) -> None:
        """Declare the option that names the recording."""
        loader.add_option("parity_flows", str, "", "Recording to serve")

    def running(self) -> None:
        """Index the recording once the options are set."""
        if self.exact:
            return
        with open(ctx.options.parity_flows, "rb") as recording:
            for flow in io.FlowReader(recording).stream():
                if isinstance(flow, http.HTTPFlow) and flow.response is not None:
                    url = _spelling(flow.request.pretty_url)
                    self.exact[(flow.request.method, url)].append(flow.response)
                    self.by_path[(flow.request.method, url.split("?")[0])].append(flow.response)

    def request(self, flow: http.HTTPFlow) -> None:
        """Answer from the recording; a request it never saw is a 404."""
        url = _spelling(flow.request.pretty_url)
        exact = (flow.request.method, url)
        found = self.exact.get(exact) or self.by_path.get((flow.request.method, url.split("?")[0]))
        if not found:
            flow.response = http.Response.make(
                _MISS_STATUS, b"", {"access-control-allow-origin": "*"}
            )
            return
        turn = self.served[exact]
        self.served[exact] += 1
        flow.response = found[min(turn, len(found) - 1)].copy()
        # Chrome asked for this recording; an engine that accepts fewer encodings
        # would have been sent one it reads.
        encoding = flow.response.headers.get("content-encoding", "")
        if encoding and encoding not in flow.request.headers.get("accept-encoding", ""):
            flow.response.decode()
        # HTTP/2 answers were recorded without a length; over HTTP/1.1 that ends
        # the body by closing the connection, which strict TLS stacks refuse.
        flow.response.headers.pop("transfer-encoding", None)
        flow.response.headers["content-length"] = str(len(flow.response.raw_content or b""))


addons = [Replay()]

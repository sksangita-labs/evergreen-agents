"""Demo HTTP API: the same AgentResult the CLI gives, for one reading. Not a medical device.

    GET /triage/bp?systolic=186&diastolic=104
    GET /triage/hr?bpm=128
    GET /health

Run: PORT=8000 uv run python -m agents.health_sentinel.api
If API_TOKEN is set, /triage requires the header `Authorization: Bearer <API_TOKEN>`. With any
provider other than `fake`, the server refuses to start without API_TOKEN, so a public URL cannot
spend the key. Rules decide triage; the
model only words the explanation (AGENTS.md rule 1). Logs carry the method and path only, never
the values (rule 3).
"""

import hmac
import json
import logging
import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from agents.health_sentinel.agent import HealthSentinel
from core.contracts import VitalKind, VitalReading
from core.llm import get_client
from core.rules.engine import load_rules

log = logging.getLogger(__name__)

VITALS: dict[str, tuple[VitalKind, str, tuple[str, ...]]] = {
    "bp": (VitalKind.BLOOD_PRESSURE, "mmHg", ("systolic", "diastolic")),
    "hr": (VitalKind.HEART_RATE, "bpm", ("bpm",)),
}


def handle(
    method: str,
    target: str,
    headers: Mapping[str, str],
    sentinel: HealthSentinel,
    token: str | None,
) -> tuple[int, dict[str, Any]]:
    """One request to (status, JSON body). Pure, so it is tested without a socket."""
    url = urlsplit(target)
    if url.path == "/health":
        return 200, {"status": "ok"}
    parts = url.path.strip("/").split("/")
    if len(parts) != 2 or parts[0] != "triage" or parts[1] not in VITALS:
        return 404, {"error": "not found; use /triage/bp or /triage/hr"}
    if method != "GET":
        return 405, {"error": "use GET"}
    # Header names are case-insensitive in HTTP.
    auth = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
    # Compare bytes: compare_digest raises TypeError for non-ASCII str.
    if token and not hmac.compare_digest(auth.encode(), f"Bearer {token}".encode()):
        return 401, {"error": "missing or wrong bearer token"}

    kind, unit, names = VITALS[parts[1]]
    query = parse_qs(url.query, keep_blank_values=True)
    if set(query) != set(names) or any(len(v) != 1 for v in query.values()):
        return 400, {"error": f"expected exactly one of each: {', '.join(names)}"}
    try:
        values = {name: float(query[name][0]) for name in names}
    except ValueError:
        return 400, {"error": "values must be numbers"}
    try:
        reading = VitalReading(
            elder_id="demo",
            kind=kind,
            values=values,
            unit=unit,
            measured_at=datetime.now(UTC),
            source="api",
        )
    except ValidationError as error:
        problems = [e["msg"].removeprefix("Value error, ") for e in error.errors()]
        return 422, {"error": "invalid reading, no triage given", "problems": problems}
    result = sentinel.assess(reading, f"tr_{uuid.uuid4().hex[:8]}")
    return 200, result.model_dump(mode="json")


def make_handler(sentinel: HealthSentinel, token: str | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # seconds per socket read, so a slow client cannot hold a thread forever

        def _respond(self) -> None:
            headers = {key: value for key, value in self.headers.items()}
            status, body = handle(self.command, self.path, headers, sentinel, token)
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = _respond
        do_POST = _respond

        def log_message(self, format: str, *args: Any) -> None:
            # The default line includes the query string, which holds the readings (rule 3).
            log.info("%s %s", self.command, urlsplit(self.path).path)

    return Handler


def check_config(env: Mapping[str, str]) -> None:
    """Refuse to start an open server that would spend a model key for any caller."""
    token = env.get("API_TOKEN", "")
    if env.get("LLM_PROVIDER", "fake") != "fake" and not token:
        raise SystemExit("LLM_PROVIDER is not 'fake', so set API_TOKEN to protect the key")
    # http.server decodes headers as ISO-8859-1, so a non-ASCII token could never match.
    if not token.isascii():
        raise SystemExit("API_TOKEN must be ASCII")


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    check_config(os.environ)
    sentinel = HealthSentinel(load_rules(), get_client())
    token = os.environ.get("API_TOKEN") or None
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(sentinel, token))
    log.info("listening on port %d, token %s", port, "required" if token else "not required")
    server.serve_forever()


if __name__ == "__main__":
    main()

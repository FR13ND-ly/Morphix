"""Temporary HTTP service for testing the Rust/Python contract."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


MAX_REQUEST_BYTES = 256 * 1024
EXAMPLE_PATH = Path(__file__).resolve().parents[1] / "backend/examples/game-of-life.json"


def interpret(_description: str) -> dict:
    example = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
    return {
        "status": "ready",
        "summary": "Răspuns de test: Game of Life. Descrierea nu este încă interpretată.",
        "automaton": example["automaton"],
        "initialization": {
            "kind": "random",
            "cells": [{"type_id": 0, "weight": 7}, {"type_id": 1, "weight": 3}],
            "agents": [],
        },
    }


class InterpretationHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ok", "mode": "mock"})
        else:
            self.send_json(404, {"error": "Endpoint not found"})

    def do_POST(self):
        if self.path != "/interpret":
            self.send_json(404, {"error": "Endpoint not found"})
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip()
        if content_type.lower() != "application/json":
            self.send_json(415, {"error": "Content-Type must be application/json"})
            return
        if self.headers.get("Content-Length") is None:
            self.send_json(411, {"error": "Content-Length is required"})
            return
        try:
            length = int(self.headers["Content-Length"])
        except ValueError:
            self.send_json(400, {"error": "Invalid Content-Length"})
            return
        if length < 0:
            self.send_json(400, {"error": "Invalid Content-Length"})
            return
        if length > MAX_REQUEST_BYTES:
            self.send_json(413, {"error": "Request body is too large"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"error": "Invalid JSON body"})
            return
        if not isinstance(payload, dict) or set(payload) != {"description"}:
            self.send_json(422, {"error": "Expected only the description field"})
            return
        description = payload["description"]
        if not isinstance(description, str) or not description.strip():
            self.send_json(422, {"error": "Description must contain text"})
            return
        self.send_json(200, interpret(description))

    def send_json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description="Morphix mock interpretation service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), InterpretationHandler) as server:
        print(f"Mock interpreter listening on http://{args.host}:{server.server_port}", flush=True)
        print("Every valid description returns the same Game of Life example.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

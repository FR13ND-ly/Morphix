"""Local description compiler and optional dedicated NN inference service."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from interpreter import interpret
import networks
from predictor import predict


MAX_REQUEST_BYTES = 256 * 1024
MAX_ROLLOUT_BYTES = 4 * 1024 * 1024
LIMITS = {"/rollout": MAX_ROLLOUT_BYTES, "/train": networks.TRAIN_MAX_BYTES}


class InterpretationHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"status": "ok", "mode": "local-parser"})
        elif self.path == "/networks":
            self.answer(lambda: {"networks": networks.catalog()})
        elif self.path.startswith("/train/"):
            self.answer(lambda: networks.training_job(self.path.removeprefix("/train/")))
        else:
            self.send_json(404, {"error": "Endpoint not found"})

    def do_DELETE(self):
        if self.path.startswith("/networks/"):
            self.answer(lambda: networks.delete(self.path.removeprefix("/networks/")))
        elif self.path.startswith("/train/"):
            self.answer(lambda: networks.cancel_training(self.path.removeprefix("/train/")))
        else:
            self.send_json(404, {"error": "Endpoint not found"})

    def answer(self, work):
        try:
            result = work()
        except LookupError as error:
            self.send_json(404, {"error": str(error.args[0] if error.args else error)})
        except FileExistsError as error:
            self.send_json(409, {"error": str(error)})
        except ValueError as error:
            self.send_json(422, {"error": str(error)})
        except (ImportError, OSError, RuntimeError) as error:
            self.send_json(503, {"error": f"Modelul NN nu este disponibil: {error}"})
        else:
            self.send_json(200, result)

    def do_POST(self):
        if self.path not in ("/interpret", "/predict", "/rollout", "/train"):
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
        if length > LIMITS.get(self.path, MAX_REQUEST_BYTES):
            self.send_json(413, {"error": "Request body is too large"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"error": "Invalid JSON body"})
            return
        if self.path == "/rollout":
            self.answer(lambda: networks.rollout(payload))
            return
        if self.path == "/train":
            self.answer(lambda: networks.start_training(payload))
            return
        if self.path == "/predict":
            try:
                result = predict(payload)
            except ValueError as error:
                self.send_json(422, {"error": str(error)})
            except (ImportError, OSError, RuntimeError, KeyError) as error:
                self.send_json(503, {"error": f"Modelul NN nu este disponibil: {error}"})
            else:
                self.send_json(200, result)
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
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description="Morphix local interpretation and NN service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer((args.host, args.port), InterpretationHandler) as server:
        print(f"Morphix local service: http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from app import MAX_REQUEST_BYTES, InterpretationHandler


class InterpretationServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), InterpretationHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, body=b"", path="/interpret", content_type="application/json", headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            connection.request("POST", path, body, {"Content-Type": content_type, **(headers or {})})
            response = connection.getresponse()
            self.assertTrue(response.getheader("Content-Type").startswith("application/json"))
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_health_identifies_the_local_service(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read()), {"status": "ok", "mode": "local-parser"})
        finally:
            connection.close()

    def test_descriptions_compile_to_different_models(self):
        responses = []
        for description in ["Ecosistem cu agenți", "Game of Life"]:
            body = json.dumps({"description": description}, ensure_ascii=False).encode("utf-8")
            status, response = self.request(body)
            self.assertEqual(status, 200)
            self.assertEqual(response["status"], "ready")
            self.assertEqual(response["initialization"]["kind"], "random")
            responses.append(response)
        self.assertNotEqual(responses[0]["automaton"], responses[1]["automaton"])
        self.assertTrue(responses[0]["initialization"]["agents"])
        status, response = self.request(b'{"description":"unknown behavior"}')
        self.assertEqual(status, 200)
        self.assertEqual(response["status"], "needs_clarification")

    def test_prediction_validation_is_exposed(self):
        for path in ("/predict", "/rollout"):
            with self.subTest(path=path):
                status, result = self.request(b'{}', path=path)
                self.assertEqual(status, 422)
                self.assertIn("error", result)

    def call(self, method, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_lists_networks_and_guards_jobs_and_deletes(self):
        status, response = self.call("GET", "/networks")
        self.assertEqual(status, 200)
        self.assertEqual(response["networks"][0]["id"], "life-like")
        for method, path, expected in [("GET", "/train/missing", 404), ("DELETE", "/train/missing", 404),
                                       ("DELETE", "/networks/missing", 404),
                                       ("DELETE", "/networks/life-like", 422)]:
            with self.subTest(method=method, path=path):
                status, response = self.call(method, path)
                self.assertEqual(status, expected)
                self.assertIn("error", response)
        status, response = self.request(b'{"network": "missing", "grid": [[0]], "steps": 1}', path="/rollout")
        self.assertEqual(status, 404)
        status, response = self.request(b'{}', path="/train")
        self.assertEqual(status, 422)

    def test_rejects_empty_missing_non_text_and_extra_fields(self):
        for payload in [{}, [], {"description": " \n "}, {"description": 12},
                        {"description": None}, {"description": "text", "seed": 42}]:
            with self.subTest(payload=payload):
                status, response = self.request(json.dumps(payload).encode("utf-8"))
                self.assertEqual(status, 422)
                self.assertIn("error", response)
                self.assertNotIn("automaton", response)

    def test_rejects_malformed_json_wrong_content_type_and_unknown_paths(self):
        for body, path, content_type, expected in [
            (b"{", "/interpret", "application/json", 400),
            (b"\xff", "/interpret", "application/json", 400),
            (b"{}", "/interpret", "text/plain", 415),
            (b"{}", "/missing", "application/json", 404),
        ]:
            with self.subTest(expected=expected, body=body):
                status, response = self.request(body, path, content_type)
                self.assertEqual(status, expected)
                self.assertIn("error", response)

    def test_rejects_invalid_and_excessive_content_lengths(self):
        for length, expected in [("bad", 400), ("-1", 400), (str(MAX_REQUEST_BYTES + 1), 413)]:
            with self.subTest(length=length):
                status, response = self.request(headers={"Content-Length": length})
                self.assertEqual(status, expected)
                self.assertIn("error", response)


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path

from export_interactions import read_public_messages, render_html


def item(message_id, kind, text, phase=None):
    return {"type": "event_msg", "timestamp": "2026-12-03T10:00:00Z", "payload": {
        "type": "item_completed", "turn_id": "turn-1", "item": {
            "id": message_id, "type": kind, "phase": phase,
            "content": [{"type": "Text", "text": text}],
        },
    }}


class InteractionExportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "session.jsonl"
        self.metadata = {"type": "session_meta", "payload": {
            "id": "example-thread", "cwd": "example-project", "base_instructions": "PRIVATE_MARKER",
        }}

    def write(self, records, trailing=b""):
        self.path.write_bytes(("\n".join(json.dumps(record) for record in records) + "\n").encode("utf-8") + trailing)

    def test_only_public_messages_are_exported(self):
        self.write([
            self.metadata,
            {"type": "response_item", "payload": {"role": "developer", "text": "PRIVATE_MARKER"}},
            item("u1", "UserMessage", "hai"),
            item("r1", "Reasoning", "PRIVATE_MARKER"),
            item("a0", "AgentMessage", "PRIVATE_MARKER", "analysis"),
            item("t1", "McpToolCall", "PRIVATE_MARKER"),
            item("a1", "AgentMessage", "Codul public", "final_answer"),
        ])
        export = read_public_messages(self.path)
        self.assertEqual(export["message_count"], 2)
        self.assertEqual([message["text"] for message in export["messages"]], ["hai", "Codul public"])
        self.assertNotIn("PRIVATE_MARKER", json.dumps(export))
        self.assertNotIn("PRIVATE_MARKER", render_html(export))

    def test_repeated_prompts_are_kept_but_duplicate_message_ids_are_not(self):
        prompt = item("u1", "UserMessage", "continuă")
        long_text = "x" * 30000
        self.write([self.metadata, prompt, prompt, item("u2", "UserMessage", "continuă"),
                    item("a1", "AgentMessage", long_text, "final_answer")])
        export = read_public_messages(self.path)
        self.assertEqual(export["message_count"], 3)
        self.assertEqual(export["messages"][-1]["text"], long_text)
        self.assertEqual(export["maximum_text_length"], 30000)

    def test_html_escapes_code_and_keeps_complete_records_before_a_partial_tail(self):
        self.write([self.metadata, item("a1", "AgentMessage", '<script>alert("example")</script>', "final_answer")],
                   trailing=b'{"type":"event_msg"')
        export = read_public_messages(self.path)
        rendered = render_html(export)
        self.assertTrue(export["incomplete_final_record_ignored"])
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)

    def test_image_metadata_is_kept_when_the_attachment_is_missing(self):
        message = item("u1", "UserMessage", "vezi imaginea")
        message["payload"]["item"]["content"].append({"type": "local_image", "path": str(self.path.parent / "missing.png")})
        self.write([self.metadata, message])
        export = read_public_messages(self.path)
        self.assertFalse(export["messages"][0]["attachments"][0]["embedded"])
        self.assertIn("nu este disponibil", render_html(export))


if __name__ == "__main__":
    unittest.main()

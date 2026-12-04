"""Export public messages from one explicitly selected local Codex conversation."""

import argparse
import base64
import html
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


ROOT = Path(__file__).resolve().parent
PUBLIC_TYPES = {"UserMessage": "user", "AgentMessage": "assistant"}
PUBLIC_PHASES = {None, "commentary", "final", "final_answer"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp"}


def read_public_messages(path):
    # Read a snapshot: a currently incomplete final record is left for the next export.
    raw = path.read_bytes()
    lines = raw.splitlines()
    incomplete_record = bool(raw and not raw.endswith(b"\n"))
    if incomplete_record:
        try:
            json.loads(lines[-1])
            incomplete_record = False
        except json.JSONDecodeError:
            lines.pop()
    messages, seen_ids, metadata = [], set(), {}
    for line in lines:
        row = json.loads(line)
        payload = row.get("payload", {})
        if row.get("type") == "session_meta":
            metadata = {"thread_id": payload.get("id"), "project_directory": payload.get("cwd")}
        if row.get("type") != "event_msg" or payload.get("type") != "item_completed":
            continue
        item = payload.get("item", {})
        kind = item.get("type")
        if kind not in PUBLIC_TYPES or item.get("phase") not in PUBLIC_PHASES:
            continue
        message_id = item.get("id") or f"record-{row.get('ordinal', len(messages))}"
        if message_id in seen_ids:
            continue
        seen_ids.add(message_id)
        parts, attachments = [], []
        for block in item.get("content", []):
            if block.get("type") in ("Text", "text"):
                parts.append(block["text"])
            elif block.get("type") == "local_image":
                image_path = Path(block["path"])
                attachment = {"type": "image", "original_path": str(image_path), "embedded": False}
                if image_path.is_file() and image_path.suffix.lower() in IMAGE_TYPES:
                    encoded = base64.b64encode(image_path.read_bytes()).decode("ascii")
                    attachment["data_url"] = f"data:{IMAGE_TYPES[image_path.suffix.lower()]};base64,{encoded}"
                    attachment["embedded"] = True
                attachments.append(attachment)
        messages.append({"id": message_id, "turn_id": payload.get("turn_id"),
                         "timestamp": row.get("timestamp"), "author": PUBLIC_TYPES[kind],
                         "phase": item.get("phase"), "text": "\n".join(parts), "attachments": attachments})
    if not metadata.get("thread_id") or not messages:
        raise ValueError("No session identity or public messages found in this conversation log")
    counts = dict(Counter(message["author"] for message in messages))
    return {
        "schema_version": 1, **metadata,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "source_file": path.name,
        "scope": "All available public user/assistant message events in this conversation snapshot",
        "tool_outputs_included": False,
        "incomplete_final_record_ignored": incomplete_record,
        "message_count": len(messages), "counts": counts,
        "maximum_text_length": max(len(message["text"]) for message in messages),
        "messages": messages,
    }


def display_time(value):
    try:
        local_zone = ZoneInfo("Europe/Bucharest")
    except ZoneInfoNotFoundError:
        local_zone = timezone.utc
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(local_zone).isoformat(timespec="seconds")


def render_html(export):
    sections = []
    for index, message in enumerate(export["messages"], start=1):
        label = "Utilizator" if message["author"] == "user" else "Asistent"
        timestamp = display_time(message["timestamp"]) if message["timestamp"] else ""
        header = f"{index}. {label} · {timestamp}"
        if message["phase"]:
            header += f" · {message['phase']}"
        body = f"<pre>{html.escape(message['text'])}</pre>"
        for attachment in message["attachments"]:
            body += f"<p>Imagine atașată: {html.escape(attachment['original_path'])}</p>"
            if attachment["embedded"]:
                body += f'<img alt="Imagine atașată de utilizator" src="{html.escape(attachment["data_url"], quote=True)}">'
            else:
                body += "<p>Fișierul imaginii nu este disponibil în acest export.</p>"
        sections.append(f"<article><h2>{html.escape(header)}</h2>{body}</article>")
    exported_at = html.escape(display_time(export["exported_at"]))
    return f"""<!doctype html>
<html lang="ro"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Morphix — istoricul conversației</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:1050px;margin:32px auto;padding:0 20px;color:#202020;background:#fafafa}}
article{{background:white;border:1px solid #ddd;padding:18px;margin:18px 0}}h2{{font-size:14px;color:#555;margin:0 0 14px}}
pre{{font:14px/1.55 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere;margin:0}}
img{{display:block;max-width:100%;height:auto}}.note{{color:#555}}@media print{{body{{margin:0;max-width:none}}}}
</style></head><body>
<h1>Morphix — istoricul conversației</h1>
<p>{export['message_count']} mesaje · export {exported_at}</p>
<p class="note">Instantaneu al mesajelor vizibile din conversația {html.escape(export['thread_id'])}.
Textele și codul sunt păstrate integral, inclusiv sintaxa Markdown. Exportul acoperă înregistrările disponibile până la momentul salvării;
conversația poate continua ulterior. Sunt incluse mesajele și imaginile atașate disponibile. Rezultatele comenzilor și instrumentelor nu sunt incluse.</p>
{''.join(sections)}
</body></html>"""


def export_interactions(args):
    export = read_public_messages(args.session)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "conversation.json").write_text(json.dumps(export, indent=2, ensure_ascii=False), encoding="utf-8")
    (args.output / "conversation.html").write_text(render_html(export), encoding="utf-8")
    print(f"Exported {export['message_count']} public messages: {export['counts']}")
    print(f"Longest message: {export['maximum_text_length']} characters")
    print(f"Images embedded: {sum(image['embedded'] for message in export['messages'] for image in message['attachments'])}")
    print(f"Readable export: {args.output / 'conversation.html'}")
    return export


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True, help="The JSONL log of this specific conversation")
    parser.add_argument("--output", type=Path, default=ROOT / "interactions")
    try:
        export_interactions(parser.parse_args())
    except (ValueError, KeyError, OSError) as error:
        raise SystemExit(f"Conversation export failed: {error}") from error

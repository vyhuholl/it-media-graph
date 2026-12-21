"""A stand-in for the Bot API inside the cluster of e2e.sh: it records every call,
so that nothing the suite checks depends on Telegram, and `GET /calls` says what
the bot asked. No real token ever reaches it.

What it answers, and what the suite steers through `/control/…`:

* messages are numbered, as Telegram numbers them, and each call is kept with
  the number it was answered (`answered`);
* `getChat` knows every chat, and a chat whose id is below zero is a forum —
  as the one alert chat is, with its three topics;
* a topic the suite names through `/control/refuse` is refused as Telegram
  refuses a deleted one, until `/control/reset`;
* updates the suite queues through `/control/enqueue` are handed out by the next
  `getUpdates`, once each;
* `getWebhookInfo`, `deleteWebhook` and `setWebhook` — asked by the role, over
  JSON where the bot asks over a form — are answered against the webhook state
  held here, or refused with the words given to `/control/refuse-webhook`,
  until `/control/reset`.

Started as a script it listens on 8081. A test loads it as a module and serves
its handler on an address of its own.
"""

import http.server
import json
import threading
import time
from typing import TypedDict
from urllib.parse import parse_qs

PORT = 8081

lock = threading.Lock()
calls = []
updates = []
refused = set()
# The method of the webhook refused next, and the words it is refused in.
webhook_refusal = None


class WebhookState(TypedDict):
    url: str
    allowed_updates: list[str]


# What the stand-in holds as registered for the bot's webhook right now.
webhook_state: WebhookState = {"url": "", "allowed_updates": []}
numbers = {"message": 0, "update": 0}

GIFTS = {
    "unlimited_gifts": False,
    "limited_gifts": False,
    "unique_gifts": False,
    "premium_subscription": False,
    "gifts_from_channels": False,
}


def answer(handler, body, status=200):
    raw = (body if isinstance(body, str) else json.dumps(body)).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def control(handler, action, raw):
    global webhook_refusal
    with lock:
        if action == "enqueue":
            update = json.loads(raw)
            numbers["update"] += 1
            update["update_id"] = numbers["update"]
            updates.append(update)
        elif action == "refuse":
            refused.add(str(json.loads(raw)["thread"]))
        elif action == "refuse-webhook":
            asked = json.loads(raw)
            webhook_refusal = (
                asked.get("method", "setWebhook"),
                asked["description"],
            )
        elif action == "set-webhook":
            asked = json.loads(raw)
            webhook_state["url"] = str(asked.get("url", ""))
            webhook_state["allowed_updates"] = [
                str(item) for item in (asked.get("allowed_updates") or [])
            ]
        elif action == "reset":
            calls.clear()
            refused.clear()
            webhook_refusal = None
            webhook_state["url"] = ""
            webhook_state["allowed_updates"] = []
    return answer(handler, {"ok": True})


def fields_of(handler, raw):
    """What a call asked: a JSON body as it is, a form's values one each."""
    if handler.headers.get_content_type() == "application/json":
        return json.loads(raw)
    return {k: v[0] for k, v in parse_qs(raw.decode(errors="replace")).items()}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        with lock:
            answer(self, "\n".join(json.dumps(c) for c in calls) + "\n")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.startswith("/control/"):
            return control(self, self.path.rsplit("/", 1)[-1], raw)
        method = self.path.rsplit("/", 1)[-1]
        if method == "getUpdates":
            with lock:
                handed, updates[:] = list(updates), []
            if not handed:
                time.sleep(1)
            return answer(self, {"ok": True, "result": handed})
        fields = fields_of(self, raw)
        call = {"method": method, "fields": fields}
        with lock:
            calls.append(call)
            refusal = webhook_refusal
        if refusal is not None and method == refusal[0]:
            return answer(
                self,
                {"ok": False, "error_code": 400, "description": refusal[1]},
                status=400,
            )
        if method == "getMe":
            return answer(
                self,
                {
                    "ok": True,
                    "result": {
                        "id": 42,
                        "is_bot": True,
                        "first_name": "fake",
                        "username": "fake_bot",
                    },
                },
            )
        if method == "getChat":
            chat_id = int(fields.get("chat_id", "0"))
            return answer(
                self,
                {
                    "ok": True,
                    "result": {
                        "id": chat_id,
                        "type": "supergroup" if chat_id < 0 else "private",
                        "is_forum": chat_id < 0,
                        "accent_color_id": 0,
                        "max_reaction_count": 11,
                        "accepted_gift_types": GIFTS,
                    },
                },
            )
        if method == "sendMessage":
            if fields.get("message_thread_id") in refused:
                return answer(
                    self,
                    {
                        "ok": False,
                        "error_code": 400,
                        "description": "Bad Request: message thread not found",
                    },
                    status=400,
                )
            with lock:
                numbers["message"] += 1
                number = numbers["message"]
            # Kept with the call: who was sent a message holds its number, and
            # looks for it here.
            call["answered"] = number
            return answer(
                self,
                {
                    "ok": True,
                    "result": {
                        "message_id": number,
                        "date": int(time.time()),
                        "chat": {
                            "id": int(fields.get("chat_id", "1")),
                            "type": "private",
                        },
                    },
                },
            )
        if method in ("editMessageText", "editMessageReplyMarkup"):
            chat_id = int(fields.get("chat_id", "1"))
            message_id = int(fields.get("message_id", "0"))
            result = {
                "message_id": message_id,
                "date": int(time.time()),
                "chat": {
                    "id": chat_id,
                    "type": "supergroup" if chat_id < 0 else "private",
                },
            }
            if "text" in fields:
                result["text"] = str(fields["text"])
            return answer(self, {"ok": True, "result": result})
        if method == "answerCallbackQuery":
            return answer(self, {"ok": True, "result": True})
        if method == "getWebhookInfo":
            with lock:
                result: dict[str, object] = {
                    "url": webhook_state["url"],
                    "has_custom_certificate": False,
                    "pending_update_count": 0,
                }
                if webhook_state["allowed_updates"]:
                    result["allowed_updates"] = list(
                        webhook_state["allowed_updates"]
                    )
            return answer(self, {"ok": True, "result": result})
        if method == "setWebhook":
            with lock:
                webhook_state["url"] = str(fields.get("url", ""))
                webhook_state["allowed_updates"] = [
                    str(item) for item in (fields.get("allowed_updates") or [])
                ]
            return answer(
                self,
                {"ok": True, "result": True, "description": "Webhook was set"},
            )
        if method == "deleteWebhook":
            with lock:
                webhook_state["url"] = ""
                webhook_state["allowed_updates"] = []
            return answer(
                self,
                {
                    "ok": True,
                    "result": True,
                    "description": "Webhook was deleted",
                },
            )
        return answer(self, {"ok": True, "result": True})


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

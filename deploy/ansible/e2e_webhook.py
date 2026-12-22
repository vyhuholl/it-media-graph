"""Asks the bot's listener for what the suite checks of it, and prints each answer.

Run by e2e.sh in a pod of the suite's own, which the suite alone admits to the port.
Given an address alone, the bot polls: the health check has to answer, and there is
no webhook. Given a token after it, the bot is on its webhook: the health check, then
an update asking `/status`, posted with no token, with another, and with this one —
of which the first two have to be refused and reach no handler, and what the third
is answered is the stand-in's to see. Exits non-zero on any other answer.
"""

import json
import sys
import time
import urllib.error
import urllib.request

ADDRESS, *TOKENS = sys.argv[1:]
HEADER = "X-Telegram-Bot-Api-Secret-Token"
STATUS = {
    "update_id": int(time.time()),
    "message": {
        "message_id": 5,
        "date": int(time.time()),
        "chat": {"id": -100000003, "type": "supergroup", "is_forum": True},
        "message_thread_id": 7301,
        "is_topic_message": True,
        "from": {"id": 100000093, "is_bot": False, "first_name": "fake"},
        "text": "/status@fake_bot",
        "entities": [{"type": "bot_command", "offset": 0, "length": 16}],
    },
}


def ask(path, *, token=None):
    """The status the listener answered, and what came with it."""
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers[HEADER] = token
    request = urllib.request.Request(
        ADDRESS + path,
        data=None if path == "/healthz" else json.dumps(STATUS).encode(),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as refused:
        return refused.code, ""


expected = [("healthz", "/healthz", None, 200, "ok")]
if TOKENS:
    expected += [
        ("absent", "/webhook", None, 401, ""),
        ("another", "/webhook", "another-fake-webhook-secret", 401, ""),
        ("secret", "/webhook", TOKENS[0], 200, "{}"),
    ]
else:
    expected += [("none", "/webhook", None, 404, "")]

failed = False
for name, path, token, status, body in expected:
    answered, text = ask(path, token=token)
    print(f"{name} {answered} {text.strip()}")
    failed |= (answered, text.strip()) != (status, body)
sys.exit(1 if failed else 0)

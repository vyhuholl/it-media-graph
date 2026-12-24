"""A stand-in for the language model inside the cluster of e2e.sh: it answers
every chat completion with one fixed translation, whatever it is asked, and
`GET /calls` says what the bot asked, a JSON line a request. No real key ever
reaches it, and nothing here reaches a model.

Started as a script it listens on 8082.
"""

import http.server
import json
import threading

PORT = 8082

# What the bot's search is answered with: the query of the search block, on
# quantum computing, as its English translation.
TRANSLATION = "Quantum computing"

lock = threading.Lock()
calls = []


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/calls":
            self.send_error(404)
            return
        with lock:
            said = "".join(json.dumps(call) + "\n" for call in calls)
        raw = said.encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        with lock:
            calls.append(
                {
                    "path": self.path,
                    "body": json.loads(body) if body else None,
                }
            )
        raw = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": TRANSLATION,
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 2},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

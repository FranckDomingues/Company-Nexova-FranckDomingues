"""Loopback-only bridge for Ollama structured output without reasoning. No prompts or outputs are replaced."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings":
            path = self.path
        elif self.path == "/v1/chat/completions":
            path = "/api/chat"
            data = dict(model=data["model"], messages=data["messages"], stream=False,
                        format=data["response_format"]["json_schema"]["schema"], think=False,
                        options={"temperature": data["temperature"], "num_ctx": 8192})
        else:
            self.send_error(404)
            return
        req = Request("http://127.0.0.1:11434" + path, data=json.dumps(data).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=110) as r:
            response = r.read()
        if path == "/api/chat":
            completion = json.loads(response)
            response = json.dumps({"object": "chat.completion", "model": data["model"], "choices": [
                {"index": 0, "message": {"role": "assistant", "content": completion["message"]["content"]},
                 "finish_reason": completion["done_reason"]}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18041), Handler).serve_forever()

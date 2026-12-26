"""仅供隔离的 Docker 故障演练。拒绝未带测试密钥的请求，不记录请求体。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys

key = os.environ["ASR_REMOTE_API_KEY"]
deny = Path(sys.argv[2])


class Handler(BaseHTTPRequestHandler):
    def reply(self, payload):
        authorized = self.headers.get("Authorization") == "Bearer " + key and not deny.exists()
        data = json.dumps(payload if authorized else {"error": "s7-private-message"}).encode()
        self.send_response(200 if authorized else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/v1/models":
            self.send_error(404)
            return
        self.reply({"data": [{"id": "qwen3-asr"}]})

    def do_POST(self):
        if self.path != "/v1/audio/transcriptions":
            self.send_error(404)
            return
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply({"text": "The blue train leaves at noon."})


HTTPServer((sys.argv[1], 18765), Handler).serve_forever()

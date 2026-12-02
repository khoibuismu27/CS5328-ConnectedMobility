"""Read-only HTTP handoff for Teams 1, 2, 3 and 5; reference, not their deployed APIs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from pathlib import Path
from urllib.parse import urlsplit


class ReadAPI:
    def __init__(self, twin, obs, host='127.0.0.1', port=0):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = urlsplit(self.path).path
                if path == '/':
                    payload = Path(__file__).with_name('dashboard.html').read_bytes()
                    return self.respond(200, 'text/html; charset=utf-8', payload)
                if path == '/v1/twin':
                    data = twin.snapshot()
                elif path == '/v1/traffic':
                    data = twin.traffic()
                elif path == '/metrics':
                    data = {'api_version': 1, 'counters': obs.snapshot()}
                elif path == '/health':
                    counters = obs.snapshot()
                    healthy = counters.get('log_errors',0) == 0
                    return self.respond(200 if healthy else 503, 'application/json',
                        json.dumps({'status':'ok' if healthy else 'degraded','scope':'HTTP process and event log only'}).encode())
                else:
                    return self.respond(404, 'application/json', b'{"error":"not found"}')
                self.respond(200, 'application/json', json.dumps(data, allow_nan=False).encode())

            def respond(self, status, mime, data):
                self.send_response(status)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((host,port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval':.1}, daemon=True)
        self.url = f'http://{host}:{self.server.server_port}'

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

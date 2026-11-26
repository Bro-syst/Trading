"""Minimal bounded HTTP transport for the isolated WAHA receiver."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import json
import sys
import datetime
from pathlib import Path
import threading

from waha_worker import run_once
from waha_media import Downloader

from waha_canonical import MAX_BODY
from waha_webhook import Intake, _replace


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log untrusted request targets or payloads.

    def do_POST(self):
        if self.path != '/waha/webhook':
            self.send_response(404); self.end_headers(); return
        if self.headers.get('Transfer-Encoding'):
            self.send_response(400); self.end_headers(); return
        length = self.headers.get('Content-Length')
        if not length or not length.isascii() or not length.isdecimal():
            self.send_response(411); self.end_headers(); return
        if len(length) > 6:
            self.server.intake._count('oversize')
            self.send_response(413); self.end_headers(); return
        length = int(length)
        if length > MAX_BODY:
            self.server.intake._count('oversize')
            self.send_response(413); self.end_headers(); return
        self.connection.settimeout(10)
        try:
            raw = self.rfile.read(length)
        except (TimeoutError, OSError):
            self.send_response(408); self.end_headers(); return
        if len(raw) != length:
            self.send_response(400); self.end_headers(); return
        code = self.server.intake.receive(raw, self.headers.get('X-Webhook-Hmac'),
                                          self.headers.get('X-Webhook-Hmac-Algorithm'))
        self.send_response(code); self.end_headers()


def main():
    parser = argparse.ArgumentParser(description='Isolated WAHA webhook intake')
    parser.add_argument('--archive', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--allow-chat', action='append', required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8780)
    parser.add_argument('--timezone', default='Europe/Podgorica')
    parser.add_argument('--waha-origin', help='literal loopback origin; enables addressed media downloads')
    args = parser.parse_args()
    secret = os.environ.get('WAHA_WEBHOOK_SECRET')
    intake = Intake(args.archive, args.session, args.allow_chat, secret, args.timezone)
    downloader = Downloader(args.archive, args.waha_origin, os.environ.get('WAHA_API_KEY')) if args.waha_origin else None
    stop = threading.Event()
    def worker():
        while not stop.is_set():
            try:
                result = run_once(args.archive, args.timezone, downloader)
                report = {'state': 'error' if result.get('issues') or result.get('media_not_saved') else 'ok',
                          'counts': result, 'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            except Exception:
                report = {'state': 'error', 'reason': 'worker_failed',
                          'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            try:
                _replace(Path(args.archive) / '_состояние', 'worker.json', json.dumps(report).encode())
            except OSError:
                print('WAHA worker state unavailable', file=sys.stderr)
            stop.wait(5)
    thread = threading.Thread(target=worker, daemon=True)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.intake = intake
    thread.start()
    try:
        server.serve_forever()
    finally:
        stop.set()
        thread.join()
        server.server_close()
        intake.close()


if __name__ == '__main__':
    main()

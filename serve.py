#!/usr/bin/env python3
"""Runs My Feed on this computer: gets the news, then serves the page at http://localhost:8000."""
import os, subprocess, sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # the default of 5 drops some logos


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print('Getting the news...', flush=True)
    subprocess.run([sys.executable, os.path.join(HERE, 'system', 'engine', 'fetch.py')])
    with Server(('127.0.0.1', port), partial(Handler, directory=HERE)) as server:
        print(f'Open http://localhost:{port} (Ctrl-C to stop)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

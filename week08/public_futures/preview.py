"""Loopback preview of public assets only; independent of every trading process."""
import functools
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

class Handler(SimpleHTTPRequestHandler):
    def log_message(self,*args):pass
    def end_headers(self):
        self.send_header('Cache-Control','no-cache')
        super().end_headers()

if __name__=='__main__':
    directory=Path(__file__).resolve().parent/'dist'
    ThreadingHTTPServer(('127.0.0.1',8811),functools.partial(Handler,directory=str(directory))).serve_forever()

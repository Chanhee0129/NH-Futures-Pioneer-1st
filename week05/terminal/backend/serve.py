"""Run: python -m week05.terminal.backend.serve  (binds 127.0.0.1 only)."""
import uvicorn

from .app import create_app
from .config import BACKEND_HOST, BACKEND_PORT


def main():
    uvicorn.run(create_app(), host=BACKEND_HOST, port=BACKEND_PORT, log_level='warning', access_log=False)


if __name__ == '__main__':
    main()

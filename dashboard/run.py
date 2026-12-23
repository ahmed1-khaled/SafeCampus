"""Local launcher. Keys and the empty SQLite database stay on this computer."""

import argparse
import asyncio
import os
import secrets
import webbrowser

import uvicorn

from app.config import KEYS, load_settings
from app.main import create_app


class LocalServer(uvicorn.Server):
    async def startup(self, sockets=None):
        await super().startup(sockets=sockets)
        if self.started and ticket:
            # A one-use fragment avoids passing permanent access keys in URLs or logs.
            mode = "&demo=1" if args.demo else ""
            await asyncio.to_thread(webbrowser.open, f"{url}/#ticket={ticket}{mode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--demo", action="store_true", help="Open the isolated demo dashboard")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    os.umask(0o077)
    settings = load_settings(local=True)
    ticket = None if args.no_browser else secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{args.port}"
    print(f"SafeCampus AI | {url}  |  API: {url}/docs", flush=True)
    print(f"Manual login: use REVIEWER_KEY from {KEYS}", flush=True)
    print("Local only. Press Ctrl+C to stop.", flush=True)
    config = uvicorn.Config(
        create_app(settings, ticket=ticket),
        host="127.0.0.1",
        port=args.port,
        access_log=False,
        proxy_headers=False,
    )
    LocalServer(config).run()

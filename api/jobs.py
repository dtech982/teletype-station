"""Vercel Function. POST /api/jobs: send art for a code. GET /api/jobs?code=K7HX: its progress.

All logic is in ttystation/relay_server.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ttystation.relay_server import RelayHandler  # noqa: E402


class handler(RelayHandler):
    pass

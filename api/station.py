"""Vercel Function. POST /api/station: the station registers codes, collects jobs, reports progress (needs STATION_TOKEN).

All logic is in ttystation/relay_server.py.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ttystation.relay_server import RelayHandler  # noqa: E402


class handler(RelayHandler):
    pass

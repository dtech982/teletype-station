"""The hosted relay, the station's relay client, and the Wi-Fi fallback."""

import json
import threading
import time
import unittest
from unittest import mock

from ttystation.baudot import BaudotCodec
from ttystation.jobs import JobBoard, JobError, Limits
from ttystation.programs.photo import PhotoProgram
from ttystation.ratelimit import BAD_CODE, MemoryStore, RateLimiter
from ttystation.relay_client import RelayBoard, RelayError, lan_address
from ttystation.relay_server import Relay, UpstashStore, client_ip, dev_server, handle
from ttystation.terminal import Teletype

TOKEN = "test-token"
OWNER = "test-owner"  # the exchange owner's token: a separate secret


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


# ── Stations without a token: each with its own key ──────────────────────────

class OwnKeyTests(unittest.TestCase):
    """Any station may use the relay; none can touch another's codes."""

    def setUp(self):
        self.relay = Relay(MemoryStore())

    def call(self, body, headers=None, ip="9.9.9.9", owner=OWNER, open_joins=True):
        return handle(self.relay, TOKEN, "POST", "/api/station", headers or {},
                      json.dumps(body).encode(), ip, owner, open_joins)

    def join(self, ip="9.9.9.9", key=None, **kw):
        key = key or f"key-{ip}-{len(self.relay.store._data)}-xxxxxxxxxxxxxxxx"
        status, reply = self.call({"action": "join", "key": key}, ip=ip, **kw)
        return status, reply.get("station"), key

    def as_station(self, station, key):
        return {"x-relay-station": station, "authorization": f"Bearer {key}"}

    def test_a_station_signs_up_and_prints(self):
        status, station, key = self.join()
        self.assertEqual(status, 200)
        me = self.as_station(station, key)
        self.assertEqual(self.call({"action": "health"}, me)[0], 200)
        self.assertEqual(self.call({"action": "register", "code": "K7HX"}, me)[0], 200)
        self.relay.submit("1.1.1.1", "K7HX", "HELLO")  # a phone
        self.assertEqual(self.call({"action": "poll", "code": "K7HX"}, me)[1]["lines"], ["HELLO"])
        self.assertEqual(self.call({"action": "report", "code": "K7HX", "state": "done"}, me)[0], 200)
        self.assertNotIn(key, json.dumps(self.relay.store._data))  # only its fingerprint is kept

    def test_codes_belong_to_the_station_that_made_them(self):
        _, a, key_a = self.join("1.1.1.1")
        _, b, key_b = self.join("2.2.2.2")
        self.call({"action": "register", "code": "K7HX"}, self.as_station(a, key_a))
        self.relay.submit("3.3.3.3", "K7HX", "PRIVATE")
        for other in (self.as_station(b, key_b), {"authorization": f"Bearer {TOKEN}"}):
            self.assertEqual(self.call({"action": "poll", "code": "K7HX"}, other)[0], 404)
            self.assertEqual(self.call({"action": "report", "code": "K7HX", "state": "done"}, other)[0], 404)
        self.assertEqual(self.call({"action": "poll", "code": "K7HX"}, self.as_station(a, key_a))[1]["state"],
                         "ready")  # untouched
        # Nor may another station take a code that is in use.
        self.assertEqual(self.call({"action": "register", "code": "K7HX"}, self.as_station(b, key_b))[0], 409)

    def test_wrong_keys(self):
        _, a, _ = self.join()
        self.assertEqual(self.call({"action": "health"}, self.as_station(a, "wrong-key"))[0], 401)
        self.assertEqual(self.call({"action": "health"}, self.as_station("nobody", "k"))[0], 401)
        self.assertEqual(self.call({"action": "health"})[0], 401)
        for _ in range(20):
            self.call({"action": "health"}, self.as_station(a, "guess"), ip="6.6.6.6")
        self.assertEqual(self.call({"action": "health"}, self.as_station(a, "guess"), ip="6.6.6.6")[0], 429)

    def test_sign_up_rules(self):
        self.assertEqual(self.call({"action": "join", "key": "short"})[0], 400)
        self.assertEqual(self.join(open_joins=False)[0], 403)  # RELAY_OPEN=0
        for _ in range(5):
            self.assertEqual(self.join(ip="4.4.4.4")[0], 200)
        self.assertEqual(self.join(ip="4.4.4.4")[0], 429)  # 5 a day from one address

    def test_a_station_has_its_own_limits(self):
        _, a, key = self.join()
        me = self.as_station(a, key)
        codes = [self.call({"action": "register", "code": f"C{n:03d}"}, me)[0] for n in range(121)]
        self.assertEqual(codes[:120], [200] * 120)
        self.assertEqual(codes[120], 429)
        owner = {"authorization": f"Bearer {TOKEN}"}  # the owner's station is not held back
        self.assertEqual(self.call({"action": "register", "code": "OWN1"}, owner)[0], 200)

    def test_the_owner_turns_a_station_away(self):
        _, a, key = self.join()
        ban = {"action": "ban", "station": a}
        self.assertEqual(self.call(ban, {"authorization": f"Bearer {TOKEN}"})[0], 401)  # relay token: no
        self.assertEqual(self.call(ban, {"authorization": f"Bearer {OWNER}"}, owner=None)[0], 403)  # unset
        self.assertEqual(self.call(ban, {"authorization": f"Bearer {OWNER}"})[0], 200)
        status, reply = self.call({"action": "health"}, self.as_station(a, key))
        self.assertEqual(status, 403)
        self.assertIn("turned this station away", reply["error"])


# ── Storage and limits ───────────────────────────────────────────────────────

class StoreTests(unittest.TestCase):
    def test_expiry_nx_incr(self):
        clock = Clock()
        store = MemoryStore(clock)
        self.assertTrue(store.set("a", "1", ex=10))
        self.assertFalse(store.set("a", "2", ex=10, nx=True))
        self.assertEqual(store.get("a"), "1")
        clock.now += 11
        self.assertIsNone(store.get("a"))
        self.assertTrue(store.set("a", "3", ex=10, nx=True))
        self.assertEqual([store.incr("n", 10) for _ in range(3)], [1, 2, 3])
        store.delete("n")
        self.assertIsNone(store.get("n"))

    def test_rate_limiter_windows(self):
        clock = Clock()
        limiter = RateLimiter(MemoryStore(clock), clock)
        rule = (3, 60)
        self.assertEqual([limiter.hit("x", "1.2.3.4", rule) for _ in range(4)], [False, False, False, True])
        self.assertTrue(limiter.over("x", "1.2.3.4", rule))
        self.assertFalse(limiter.over("x", "5.6.7.8", rule))  # per visitor
        clock.now += 61
        self.assertFalse(limiter.over("x", "1.2.3.4", rule))  # new window

    def test_upstash_commands(self):
        store = UpstashStore("https://example.upstash.io/", "secret")
        calls = []

        def fake(path, payload):
            calls.append((path, payload))
            return [{"result": 4}, {"result": 1}] if path == "/pipeline" else {"result": "OK"}
        with mock.patch.object(store, "_post", side_effect=fake):
            self.assertTrue(store.set("k", "v", ex=30, nx=True))
            self.assertEqual(store.incr("n", 60), 4)
        self.assertEqual(calls[0], ("", ["SET", "k", "v", "EX", 30, "NX"]))
        self.assertEqual(calls[1], ("/pipeline", [["INCR", "n"], ["EXPIRE", "n", 60]]))

    def test_upstash_request_format(self):
        store = UpstashStore("https://example.upstash.io", "secret")
        response = mock.MagicMock()
        response.__enter__.return_value = response
        with mock.patch("urllib.request.urlopen", return_value=response) as urlopen, \
                mock.patch("json.load", return_value={"result": "x"}):
            self.assertEqual(store.get("k"), "x")
        request = urlopen.call_args[0][0]
        self.assertEqual(request.full_url, "https://example.upstash.io")
        self.assertEqual(request.headers["Authorization"], "Bearer secret")
        self.assertEqual(json.loads(request.data), ["GET", "k"])


# ── Relay logic ──────────────────────────────────────────────────────────────

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.relay = Relay(MemoryStore(self.clock), self.clock)

    def register(self, code="K7HX", ttl=600):
        return self.relay.station({"action": "register", "code": code, "ttl": ttl,
                                   "limits": {"max_cols": 72, "max_lines": 80}})

    def test_full_flow(self):
        self.register()
        self.assertEqual(self.relay.status("ip", "k7hx")["status"], "waiting")
        reply = self.relay.submit("ip", "k7hx", "HELLO\nWORLD  ")
        self.assertEqual(reply["status"], "accepted")
        poll = self.relay.station({"action": "poll", "code": "K7HX"})
        self.assertEqual(poll, {"state": "ready", "stop": False, "lines": ["HELLO", "WORLD"]})
        self.relay.station({"action": "report", "code": "K7HX", "state": "printing"})
        self.assertEqual(self.relay.status("ip", "K7HX")["status"], "printing")
        self.relay.station({"action": "report", "code": "K7HX", "state": "done"})
        self.assertEqual(self.relay.status("ip", "K7HX")["status"], "done")
        record = json.loads(self.relay.store.get("tty:code:K7HX"))
        self.assertEqual(record["lines"], [])  # art dropped once printed

    def test_register_refuses_taken_code(self):
        self.register()
        with self.assertRaises(JobError) as caught:
            self.register()
        self.assertEqual(caught.exception.status, 409)

    def test_code_used_once(self):
        self.register()
        self.relay.submit("ip", "K7HX", "A")
        with self.assertRaises(JobError) as caught:
            self.relay.submit("ip", "K7HX", "B")
        self.assertEqual(caught.exception.status, 409)

    def test_station_limits_apply(self):
        self.relay.station({"action": "register", "code": "K7HX", "limits": {"max_cols": 5}})
        with self.assertRaises(JobError) as caught:
            self.relay.submit("ip", "K7HX", "TOO WIDE")
        self.assertEqual(caught.exception.status, 400)
        self.relay.submit("ip", "K7HX", "OK")  # a rejected picture does not use the code

    def test_expiry(self):
        self.register(ttl=60)
        self.clock.now += 61
        self.assertEqual(self.relay.status("ip", "K7HX")["status"], "expired")
        with self.assertRaises(JobError) as caught:
            self.relay.submit("ip", "K7HX", "LATE")
        self.assertEqual(caught.exception.status, 404)

    def test_cancel_while_waiting(self):
        self.register()
        self.assertEqual(self.relay.stop("ip", "K7HX")["status"], "cancelled")
        self.assertEqual(self.relay.status("ip", "K7HX")["status"], "cancelled")
        self.assertTrue(self.relay.station({"action": "poll", "code": "K7HX"})["stop"])
        with self.assertRaises(JobError):
            self.relay.submit("ip", "K7HX", "A")

    def test_stop_while_printing(self):
        self.register()
        self.relay.submit("ip", "K7HX", "A")
        self.relay.station({"action": "report", "code": "K7HX", "state": "printing"})
        self.assertEqual(self.relay.stop("ip", "K7HX")["status"], "stopping")
        self.assertTrue(self.relay.station({"action": "poll", "code": "K7HX"})["stop"])

    def test_wrong_codes_lock_out_the_visitor(self):
        self.register()
        limit = BAD_CODE[0]
        for _ in range(limit):
            with self.assertRaises(JobError) as caught:
                self.relay.submit("6.6.6.6", "ZZZZ", "A")
            self.assertEqual(caught.exception.status, 404)
        with self.assertRaises(JobError) as caught:
            self.relay.submit("6.6.6.6", "K7HX", "A")  # even the right code now
        self.assertEqual(caught.exception.status, 429)
        self.relay.submit("1.1.1.1", "K7HX", "A")  # other visitors unaffected

    def test_bad_station_requests(self):
        with self.assertRaises(JobError):
            self.relay.station({"action": "poll", "code": "NOPE"})
        self.register()
        with self.assertRaises(JobError):
            self.relay.station({"action": "report", "code": "K7HX", "state": "bogus"})
        with self.assertRaises(JobError):
            self.relay.station({"action": "dance", "code": "K7HX"})


class HandleTests(unittest.TestCase):
    def setUp(self):
        self.relay = Relay(MemoryStore())

    def call(self, method, path, body=None, token=None, configured=True):
        headers = {"authorization": f"Bearer {token}"} if token else {}
        raw = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        return handle(self.relay if configured else None, TOKEN if configured else None,
                      method, path, headers, raw if method == "POST" else b"", "9.9.9.9")

    def test_routes(self):
        self.assertEqual(self.call("GET", "/api/info")[0], 200)
        self.assertEqual(self.call("POST", "/api/station", {"action": "health"}, TOKEN)[0], 200)
        self.call("POST", "/api/station", {"action": "register", "code": "K7HX"}, TOKEN)
        self.assertEqual(self.call("POST", "/api/jobs", {"code": "K7HX", "text": "HI"})[0], 200)
        self.assertEqual(self.call("GET", "/api/jobs?code=K7HX"), (200, {"status": "ready"}))
        self.assertEqual(self.call("POST", "/api/stop", {"code": "K7HX"})[1]["status"], "cancelled")

    def test_station_needs_token(self):
        self.assertEqual(self.call("POST", "/api/station", {"action": "health"})[0], 401)
        self.assertEqual(self.call("POST", "/api/station", {"action": "health"}, "wrong")[0], 401)

    def test_not_configured(self):
        self.assertEqual(self.call("GET", "/api/info", configured=False)[0], 503)

    def test_bad_requests(self):
        self.assertEqual(self.call("GET", "/api/nothing")[0], 404)
        self.assertEqual(self.call("GET", "/api/stop")[0], 405)
        self.assertEqual(self.call("POST", "/api/jobs", b"not json")[0], 400)
        self.assertEqual(self.call("POST", "/api/jobs", b"x" * (65 * 1024))[0], 413)

    def test_client_ip(self):
        self.assertEqual(client_ip({"x-vercel-forwarded-for": "1.2.3.4"}, "x"), "1.2.3.4")
        self.assertEqual(client_ip({"x-forwarded-for": "5.6.7.8, 10.0.0.1"}, "x"), "5.6.7.8")
        self.assertEqual(client_ip({}, "fallback"), "fallback")


# ── Station client against a real local relay ────────────────────────────────

class RelayServer:
    def __enter__(self):
        self.server = dev_server(0, TOKEN, owner_token=OWNER)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path, body):
        import urllib.request
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)


def dead_url():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"  # nothing listens here


def board_for(url, **kw):
    kw.setdefault("poll_seconds", 0.05)
    kw.setdefault("offline_after", 0.5)
    return RelayBoard(url, TOKEN, **kw)


class RelayClientTests(unittest.TestCase):
    def test_issue_wait_finish(self):
        with RelayServer() as server:
            board = board_for(server.url)
            self.assertTrue(board.healthy())
            code = board.issue(600)
            threading.Timer(0.1, server.post, args=("/api/jobs", {"code": code, "text": "HELLO"})).start()
            self.assertEqual(board.wait(code), ("job", ["HELLO"]))
            board.start_printing(code)
            board.finish(code, "done")
            status = server.server.RequestHandlerClass.relay.status("x", code)
            self.assertEqual(status["status"], "done")

    def test_wrong_token_is_unhealthy_and_says_so(self):
        with RelayServer() as server:
            board = RelayBoard(server.url, "wrong")
            self.assertFalse(board.healthy())
            self.assertIn("rejected the token", board.problem)
            board = RelayBoard(server.url, f" {TOKEN}\n")  # pasted with a space and line break
            self.assertTrue(board.healthy())
            self.assertEqual(board.problem, "")

    def test_a_station_without_a_token_signs_up_by_itself(self):
        with RelayServer() as server:
            saved = []
            board = RelayBoard(server.url, save_identity=lambda i, k: saved.append((i, k)))
            self.assertTrue(board.healthy(), board.problem)
            self.assertEqual(len(saved), 1)
            station, key = saved[0]
            code = board.issue(600)
            server.post("/api/jobs", {"code": code, "text": "HELLO"})
            self.assertEqual(board.wait(code), ("job", ["HELLO"]))
            board.finish(code, "done")
            # After a restart it is the same station: no new sign-up.
            again = RelayBoard(server.url, station_id=station, station_key=key,
                               save_identity=lambda i, k: saved.append((i, k)))
            self.assertTrue(again.healthy())
            self.assertEqual(len(saved), 1)
            # A relay that has forgotten it (storage emptied): it signs up again, once.
            server.server.RequestHandlerClass.relay.store.delete(f"tty:relay:station:{station}")
            self.assertTrue(again.healthy())
            self.assertEqual(len(saved), 2)
            self.assertNotEqual(saved[1][0], station)

    def test_doctor_checks_without_signing_up(self):
        with RelayServer() as server:
            board = RelayBoard(server.url, station_id="gone", station_key="x" * 30, may_sign_up=False)
            self.assertFalse(board.healthy())
            self.assertIn("401", board.problem)
            self.assertEqual(server.server.RequestHandlerClass.relay.store.get("relay-join"), None)
            fresh = RelayBoard(server.url, may_sign_up=False)
            self.assertFalse(fresh.healthy())
            self.assertIn("not signed up", fresh.problem)

    def test_the_sign_up_is_kept(self):
        import copy, tempfile, tomllib
        from pathlib import Path
        from ttystation.__main__ import _relay_identity, _relay_identity_saver
        from ttystation.config import DEFAULTS
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            config = copy.deepcopy(DEFAULTS)
            config["station"]["cache_dir"] = str(folder / "cache")
            path = folder / "config.toml"
            path.write_text('[relay]\nurl = "https://example.org"\n')
            config["runtime"] = {"config_path": path}
            _relay_identity_saver(config)("abc123", "k" * 30)
            self.assertEqual(tomllib.loads(path.read_text())["relay"]["station_id"], "abc123")
            self.assertEqual(_relay_identity(config), ("abc123", "k" * 30))
            # No settings file: kept in the cache folder, readable only by this user.
            bare = copy.deepcopy(DEFAULTS)
            bare["station"]["cache_dir"] = str(folder / "cache")
            bare["runtime"] = {"config_path": None}
            _relay_identity_saver(bare)("def456", "q" * 30)
            fresh = copy.deepcopy(DEFAULTS)
            fresh["station"]["cache_dir"] = str(folder / "cache")
            self.assertEqual(_relay_identity(fresh), ("def456", "q" * 30))
            self.assertEqual((folder / "cache" / "relay-station.json").stat().st_mode & 0o777, 0o600)

    def test_the_owner_bans_from_the_computer(self):
        import contextlib, io, tempfile
        from pathlib import Path
        from ttystation.__main__ import main
        with RelayServer() as server, tempfile.TemporaryDirectory() as folder:
            board = RelayBoard(server.url)
            self.assertTrue(board.healthy())
            path = Path(folder) / "config.toml"
            path.write_text(f'[relay]\nurl = "{server.url}"\n')
            run = lambda: main(["relay", "ban", board.station_id, "--config", str(path)])
            with contextlib.redirect_stdout(io.StringIO()) as said:
                with mock.patch("getpass.getpass", return_value=TOKEN):  # the relay token: no
                    self.assertEqual(run(), 1)
                with mock.patch("getpass.getpass", return_value=OWNER):
                    self.assertEqual(run(), 0)
            self.assertIn("is turned away", said.getvalue())
            board.may_sign_up = False
            self.assertFalse(board.healthy())
            self.assertIn("does not accept this station", board.problem)

    def test_unreachable_is_unhealthy_fast(self):
        started = time.monotonic()
        board = board_for(dead_url(), check_timeout=1)
        self.assertFalse(board.healthy())
        self.assertLess(time.monotonic() - started, 2)
        self.assertIn("could not be reached", board.problem)

    def test_slow_relay_counts_as_unhealthy(self):
        board = board_for("http://127.0.0.1:1", check_timeout=0.2)
        with mock.patch.object(board, "_call", side_effect=lambda *a, **k: time.sleep(1) or {"ok": True}):
            started = time.monotonic()
            self.assertFalse(board.healthy())
            self.assertLess(time.monotonic() - started, 0.6)
            self.assertEqual(board.problem, "the relay did not answer within 0.2 seconds")

    def test_wait_reports_offline(self):
        with RelayServer() as server:
            board = board_for(server.url)
            code = board.issue(600)
        # server gone
        self.assertEqual(board.wait(code), ("offline", []))

    def test_page_stop_button_stops_printing(self):
        with RelayServer() as server:
            board = board_for(server.url)
            code = board.issue(600)
            server.post("/api/jobs", {"code": code, "text": "HELLO"})
            board.wait(code)
            stopped = threading.Event()
            board.stop_printing = lambda reason: stopped.set()
            board.start_printing(code)
            server.post("/api/stop", {"code": code})
            self.assertTrue(stopped.wait(2))
            board.finish(code, "stopped")

    def test_cancel_from_page_while_waiting(self):
        with RelayServer() as server:
            board = board_for(server.url)
            code = board.issue(600)
            server.post("/api/stop", {"code": code})
            self.assertEqual(board.wait(code), ("cancelled", []))

    def test_lan_address_shape(self):
        address = lan_address()
        if address is not None:
            self.assertEqual(len(address.split(".")), 4)
            self.assertFalse(address.startswith("127."))


# ── Photo program: relay first, Wi-Fi fallback ──────────────────────────────

class Link:
    echoes_input = False

    def __init__(self):
        self.sent = bytearray()

    def write(self, data):
        self.sent += data

    def read(self, timeout):
        time.sleep(0.01)
        return b""

    def discard_input(self):
        pass

    def discard_output(self):
        pass

    def break_received(self):
        return False

    def close(self):
        pass


CONFIG = {"station": {"name": "TEST STATION"}, "printer": {"code": "us"}}
SETTINGS = {"wait_minutes": 10, "feed_lines": 1, "wifi_name": "MUSEUM-GUEST"}


def text(link):
    return BaudotCodec().decode(bytes(link.sent)).replace("\r", "")


def send_when_registered(server_or_board, text_, local=False):
    """A visitor: wait for a code to exist, then send the picture."""
    def visitor():
        for _ in range(300):
            if local:
                codes = [c for c, t in server_or_board._tickets.items() if t.state == "waiting"]
                if codes:
                    server_or_board.submit(codes[0], text_)
                    return
            else:
                store = server_or_board.server.RequestHandlerClass.relay.store
                codes = [k.split(":")[2] for k in list(store._data) if k.startswith("tty:code:")]
                if codes:
                    server_or_board.post("/api/jobs", {"code": codes[0], "text": text_})
                    return
            time.sleep(0.02)
    threading.Thread(target=visitor, daemon=True).start()


class PhotoFallbackTests(unittest.TestCase):
    def program(self, relay, local):
        services = {"relay": relay, "jobs": local, "url": "http://192.168.1.20:8080"}
        return PhotoProgram(SETTINGS, CONFIG, services)

    def test_uses_relay_when_healthy(self):
        with RelayServer() as server:
            # talk to the local test relay, print the hosted address
            relay = board_for(server.url, public_url="https://teletype-station.vercel.app")
            send_when_registered(server, "RELAYED ART")
            link = Link()
            with mock.patch("sys.stderr"):
                self.program(relay, JobBoard()).run(Teletype(link, BaudotCodec))
        out = text(link)
        self.assertIn("ON YOUR PHONE, GO TO\n    TELETYPE-STATION.VERCEL.APP", out)
        self.assertIn("RELAYED ART", out)

    def test_falls_back_to_wifi_when_relay_down(self):
        local = JobBoard()
        send_when_registered(local, "LOCAL ART", local=True)
        link = Link()
        with mock.patch("sys.stderr"):
            self.program(board_for(dead_url(), check_timeout=1), local).run(Teletype(link, BaudotCodec))
        out = text(link)
        self.assertIn("JOIN THE WI-FI NETWORK MUSEUM-GUEST", out)
        self.assertIn("192.168.1.20:8080", out)
        self.assertIn("LOCAL ART", out)

    def test_switches_to_wifi_when_connection_drops(self):
        local = JobBoard()
        server = RelayServer().__enter__()
        relay = board_for(server.url)
        threading.Timer(0.3, server.__exit__, args=(None, None, None)).start()  # internet drops
        send_when_registered(local, "AFTER THE DROP", local=True)
        link = Link()
        with mock.patch("sys.stderr"):
            self.program(relay, local).run(Teletype(link, BaudotCodec))
        out = text(link)
        self.assertIn("THE CONNECTION WAS LOST. USE THIS INSTEAD:", out)
        self.assertEqual(out.count("CODE  "), 2)
        self.assertIn("AFTER THE DROP", out)

    def test_nothing_available(self):
        link = Link()
        with mock.patch("sys.stderr"):
            PhotoProgram(SETTINGS, CONFIG, {"relay": board_for(dead_url(), check_timeout=1)}).run(
                Teletype(link, BaudotCodec))
        self.assertIn("NOT AVAILABLE", text(link))


# ── Station's own server: same limits ────────────────────────────────────────

try:
    from fastapi.testclient import TestClient

    from ttystation.webserver import create_app
    HAVE_WEB = True
except ImportError:
    HAVE_WEB = False


@unittest.skipUnless(HAVE_WEB, "web extra not installed")
class LocalLimitTests(unittest.TestCase):
    def test_wrong_codes_lock_out(self):
        board = JobBoard(Limits())
        code = board.issue(600)
        client = TestClient(create_app(board))
        for _ in range(BAD_CODE[0]):
            self.assertEqual(client.post("/api/jobs", json={"code": "ZZZZ", "text": "A"}).status_code, 404)
        self.assertEqual(client.post("/api/jobs", json={"code": code, "text": "A"}).status_code, 429)

    def test_query_status(self):
        board = JobBoard(Limits())
        code = board.issue(600)
        client = TestClient(create_app(board))
        self.assertEqual(client.get(f"/api/jobs?code={code}").json(), {"status": "waiting"})


if __name__ == "__main__":
    unittest.main()

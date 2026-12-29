"""The live connection (websocket) with a real server: messages arrive at once and one bad phone never holds up the game."""
import base64
import json
import os
import struct
import time

import gevent
import pytest
from gevent import socket
from gevent.pywsgi import WSGIServer
from geventwebsocket.handler import WebSocketHandler

from conftest import make_user
from test_catch_items_shelters import CODE, login, move, setup_game
from test_jachtseizoen import BOXES, state


class Phone:
    """A minimal websocket client."""

    def __init__(self, server, client, uid, code=CODE, rcvbuf=None):
        login(client, uid)
        self.s, self.buf = socket.socket(), b""
        if rcvbuf:
            self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        self.s.connect(("127.0.0.1", server.server_port))
        self.s.sendall((f"GET /ws/{code} HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n"
                        f"Cookie: session={client.get_cookie('session').value}\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            self.buf += self.s.recv(4096)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        assert b"101" in head.split(b"\r\n")[0]

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise EOFError
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def next(self, wait=2):
        """The next message, "closed" when the server hung up, None when nothing comes."""
        with gevent.Timeout(wait, False):
            try:
                kind, size = self._read(2)
                if size == 126:
                    size = struct.unpack("!H", self._read(2))[0]
                body = self._read(size)
                return json.loads(body) if kind & 15 == 1 else "closed"
            except (EOFError, OSError):
                return "closed"

    def say(self, text):
        mask, data = os.urandom(4), text.encode()
        self.s.sendall(bytes([0x81, 0x80 | len(data)]) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))


@pytest.fixture()
def server(appmodule):
    s = WSGIServer(("127.0.0.1", 0), appmodule.app, handler_class=WebSocketHandler, log=None)
    s.start()
    yield s
    s.stop(timeout=.2)


def wait_for(check, sec=2):
    end = time.time() + sec
    while time.time() < end and not check():
        gevent.sleep(.02)
    return check()


def test_messages_arrive_and_closing_cleans_up(appmodule, client, server):
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    tim, noa = Phone(server, client, hid), Phone(server, client, rids[0])
    assert wait_for(lambda: m.hub.count(CODE) == 2)
    noa.say('{"event": "ping"}')
    assert noa.next()["event"] == "pong"
    m.hub.broadcast(CODE, "zone_final", {"x": 1})
    assert tim.next() == noa.next() == {"event": "zone_final", "data": {"x": 1}}
    noa.s.close()
    assert wait_for(lambda: m.hub.count(CODE) == 1)
    tim.s.close()
    assert wait_for(lambda: CODE not in m.hub._rooms)


def test_strangers_and_other_games_are_refused(appmodule, client, server):
    m = appmodule
    setup_game(m, {})
    stranger = make_user(m, "Vreemde", "vreemd@example.com")
    assert Phone(server, client, stranger).next() == "closed"
    assert Phone(server, client, stranger, code="BESTAATNIET").next() == "closed"
    assert m.hub.count(CODE) == 0


def test_team_chat_only_goes_to_the_team(appmodule, client, server):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, runners=2)
    tim, noa, esther = (Phone(server, client, uid) for uid in (hid, *rids))
    assert wait_for(lambda: m.hub.count(CODE) == 3)
    login(client, rids[0])
    client.post(f"/api/game/{CODE}/chat", json={"message": "Ik zit bij de schuur", "team": "team"})
    assert noa.next()["data"]["message"] == esther.next()["data"]["message"] == "Ik zit bij de schuur"
    client.post(f"/api/game/{CODE}/chat", json={"message": "Pak ons dan", "team": "all"})
    assert tim.next()["data"]["message"] == "Pak ons dan"                                 # and nothing before it


def test_many_phones_leave_the_database_free(appmodule, client, server):
    """A connection stays open for the whole game; the database pool only has 15 places."""
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    phones = [Phone(server, client, hid) for _ in range(25)]
    assert wait_for(lambda: m.hub.count(CODE) == 25)
    t = time.time()
    assert state(client, rids[0])["status"] == "active" and time.time() - t < 3
    with m.app.app_context():
        assert m.db.engine.pool.checkedout() <= 1
    assert phones[24].next(.05) is None


def test_a_sleeping_phone_holds_up_nobody_and_is_dropped(appmodule, client, server, monkeypatch):
    m = appmodule
    monkeypatch.setattr(m.hub, "SEND_SEC", .3)
    gid, hid, rids = setup_game(m, {})
    asleep, awake = Phone(server, client, hid, rcvbuf=2048), Phone(server, client, rids[0])
    assert wait_for(lambda: m.hub.count(CODE) == 2)
    got, big = [], "x" * 60000

    def listen():
        while (msg := awake.next(3)) not in (None, "closed"):
            got.append(msg["data"]["i"])
    reader = gevent.spawn(listen)
    slowest = 0
    for i in range(200):
        t = time.time()
        m.hub.broadcast(CODE, "chat", {"i": i, "message": big})
        slowest = max(slowest, time.time() - t)
        gevent.sleep(.005)
    assert slowest < .1
    assert wait_for(lambda: m.hub.count(CODE) == 1), "the sleeping phone is gone"
    m.hub.broadcast(CODE, "chat", {"i": "last"})
    assert wait_for(lambda: got and got[-1] == "last")
    assert got[:-1] == list(range(200)), "the other one missed nothing"
    reader.kill()


def test_a_phone_that_says_nothing_is_dropped(appmodule, client, server, monkeypatch):
    m = appmodule
    monkeypatch.setattr(m, "WS_SILENT_SEC", .2)
    gid, hid, rids = setup_game(m, {})
    tim = Phone(server, client, hid)
    assert wait_for(lambda: m.hub.count(CODE) == 1)
    assert tim.next() == "closed" and wait_for(lambda: m.hub.count(CODE) == 0)


def test_emergency_button_reaches_everybody_live_and_with_the_next_refresh(appmodule, client, server):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, runners=2)
    tim = Phone(server, client, hid)
    assert wait_for(lambda: m.hub.count(CODE) == 1)
    assert state(client, hid)["emergencies"] == []
    login(client, rids[0])
    assert client.post(f"/api/game/{CODE}/emergency").get_json()["success"]
    live = tim.next()
    assert live["event"] == "emergency" and live["data"]["user_id"] == rids[0] and live["data"]["lat"]
    for uid in (hid, rids[1], rids[0]):                                 # also without a live connection
        assert state(client, uid)["emergencies"] == [live["data"]]
    with m.app.app_context():
        m.GamePlayer.query.filter_by(user_id=rids[0]).update({"emergency_at": m.datetime.utcnow() - m.timedelta(minutes=11)})
        m.db.session.commit()
    assert state(client, hid)["emergencies"] == []


def test_messages_to_everybody_hold_no_secrets(appmodule, client, monkeypatch):
    m = appmodule
    sent = []
    monkeypatch.setattr(m.hub, "broadcast", lambda code, event, data, **kw: sent.append((event, data)))
    gid, hid, rids = setup_game(m, BOXES)
    monkeypatch.setattr(m, "get_player_class", lambda game, uid: {"id": "signal_scout", "name": "Scout"})
    login(client, hid)
    r = client.post(f"/api/game/{CODE}/class_power").get_json()
    assert "richting" in r["message"]                                   # the scout knows it
    data = dict(sent)["class_power"]
    assert data["class_name"] == "Scout" and data["message"] is None    # the others only see that he looked
    box = next(b for b in state(client, hid)["lootboxes"] if b["mine"])
    move(m, gid, hid, box["lat"], box["lng"])
    r = client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").get_json()
    data = dict(sent)["lootbox_claimed"]
    assert r["success"] and data["message"] == "Wolf heeft een dropbox geopend."   # not what was in it

"""Feedback from a real game: running is visible, last quarter, tagging side by side, boxes per side, keys, no target option."""
import json
from datetime import datetime, timedelta

import gevent
import pytest

import ground
import zone
from bots import haversine
from conftest import make_user
from test_catch_items_shelters import CODE, LAT, LON, caught, login, move, setup_game
from test_christmas_release import set_player

M = 1 / 111320.0                                                       # one metre in degrees of latitude


@pytest.fixture()
def events(appmodule, monkeypatch):
    sent = []
    monkeypatch.setattr(appmodule.hub, "broadcast", lambda code, event, data: sent.append((event, data)))
    return sent


def state(client, uid=None):
    if uid:
        login(client, uid)
    return client.get(f"/api/game/{CODE}/state").get_json()


def player(client, viewer, uid):
    return next(p for p in state(client, viewer)["players"] if p["id"] == uid)


def game_minute(m, gid, minutes, **values):
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        g.started_at = datetime.utcnow() - timedelta(minutes=minutes)
        for k, v in values.items():
            setattr(g, k, v)
        m.db.session.commit()


# ---- Target system off = no target option anywhere ------------------------------------------------
@pytest.mark.parametrize("on", [True, False])
def test_target_button_only_when_the_target_system_is_on(appmodule, client, on):
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    game_minute(m, gid, 70, target_enabled=on)
    login(client, hid)
    page = client.get(f"/game/{CODE}").get_data(as_text=True)
    assert ('id="am-target"' in page) is on
    assert f"TARGET_ENABLED={'true' if on else 'false'}" in page
    assert (client.post(f"/api/game/{CODE}/target", json={"runner_id": rids[0]}).status_code == 200) is on
    game_minute(m, gid, 0, status="lobby")
    lobby = client.get(f"/lobby/{CODE}").get_data(as_text=True)
    assert lobby.count("data-target-field hidden") == (0 if on else 2)


# ---- Tagging: two phones side by side ---------------------------------------------------------------
def tag(client, hid, rid):
    login(client, hid)
    return client.post(f"/api/game/{CODE}/catch", json={"runner_id": rid})


def test_tagging_works_when_gps_puts_two_phones_side_by_side_some_metres_apart(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    for uid in (hid, rids[0]):
        set_player(m, gid, uid, last_accuracy=6)
    move(m, gid, rids[0], LAT + 14 * M, LON)                            # next to each other, says GPS: 14 m
    r = tag(client, hid, rids[0]).get_json()
    assert r["caught"] and caught(m, gid, rids[0])


def test_precise_gps_and_clearly_apart_asks_the_runner_and_far_away_is_refused(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, runners=2)
    for uid in (hid, *rids):
        set_player(m, gid, uid, last_accuracy=5)
    move(m, gid, rids[0], LAT + 40 * M, LON)
    r = tag(client, hid, rids[0]).get_json()
    assert r["asked"] and not caught(m, gid, rids[0])
    assert ("catch_ask", {"runner_id": rids[0], "hunter_id": hid, "by_codename": "Wolf", "seconds": 60}) in events
    assert tag(client, hid, rids[0]).get_json()["asked"] and [e for e, _ in events].count("catch_ask") == 1   # no spam
    # only that runner sees the question, and "yes" is a normal catch
    assert state(client, rids[1])["catch_ask"] is None and state(client, hid)["catch_ask"] is None
    q = state(client, rids[0])["catch_ask"]
    assert q["by_codename"] == "Wolf" and 50 < q["left"] <= 60
    login(client, rids[1])
    assert client.post(f"/api/game/{CODE}/catch_answer", json={"yes": True}).status_code == 400
    login(client, rids[0])
    assert client.post(f"/api/game/{CODE}/catch_answer", json={"yes": True}).get_json()["caught"]
    assert caught(m, gid, rids[0]) and ("runner_caught" in [e for e, _ in events])
    # 300 m away: no question
    move(m, gid, rids[1], LAT + 300 * M, LON)
    r = tag(client, hid, rids[1])
    assert r.status_code == 400 and "te ver weg" in r.get_json()["error"] and state(client, rids[1])["catch_ask"] is None


def test_runner_says_no_then_the_hunter_waits(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    move(m, gid, rids[0], LAT + 60 * M, LON)
    assert tag(client, hid, rids[0]).get_json()["asked"]
    login(client, rids[0])
    assert client.post(f"/api/game/{CODE}/catch_answer", json={"yes": False}).get_json() == {"success": True, "caught": False}
    assert ("catch_denied", {"hunter_id": hid, "runner_codename": "Vos0"}) in events
    assert client.post(f"/api/game/{CODE}/catch_answer", json={"yes": True}).status_code == 400          # answered already
    r = tag(client, hid, rids[0])
    assert r.status_code == 400 and "klopt" in r.get_json()["error"] and not caught(m, gid, rids[0])


def test_a_phone_that_slept_can_still_be_tagged_by_asking(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {})
    set_player(m, gid, rids[0], last_gps_at=datetime.utcnow() - timedelta(minutes=2), last_lat=LAT + 200 * M)
    assert tag(client, hid, rids[0]).get_json()["asked"]                # 2 minutes old: she can be anywhere near
    login(client, rids[0])
    assert client.post(f"/api/game/{CODE}/catch_answer", json={"yes": True}).get_json()["caught"]


def test_bots_are_never_asked_and_lives_still_count(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {"runner_lives": 2}, runners=2)
    with m.app.app_context():
        m.db.session.get(m.User, rids[1]).is_bot = True
        m.db.session.commit()
    move(m, gid, rids[1], LAT + 60 * M, LON)
    assert tag(client, hid, rids[1]).status_code == 400
    move(m, gid, rids[0], LAT + 60 * M, LON)
    tag(client, hid, rids[0])
    login(client, rids[0])
    r = client.post(f"/api/game/{CODE}/catch_answer", json={"yes": True}).get_json()
    assert r == {"success": True, "caught": False, "lives": 1} and not caught(m, gid, rids[0])


def test_gps_error_at_the_edge_of_the_field_does_not_block_tagging(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {})                                  # field: radius 700 m
    for uid, north in ((hid, 698), (rids[0], 706)):
        move(m, gid, uid, LAT + north * M, LON)
        set_player(m, gid, uid, last_accuracy=8)
    assert tag(client, hid, rids[0]).get_json()["caught"]


def test_freezegun_grab_allows_for_gps_error(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {"catch_mode": "freeze"})
    for uid in (hid, rids[0]):
        set_player(m, gid, uid, last_accuracy=6)
    login(client, hid)
    assert client.post(f"/api/game/{CODE}/catch_action", json={"action": "freeze"}).get_json()["frozen"]
    move(m, gid, rids[0], LAT + 13 * M, LON)                            # 8 m + 6 m of GPS error
    assert client.post(f"/api/game/{CODE}/catch_action", json={"action": "grab"}).get_json()["caught"]


# ---- Last quarter: twice as often --------------------------------------------------------------------
def clock(m, gid):
    with m.app.app_context():
        return m.location_clock(m.db.session.get(m.Game, gid))


def test_one_hour_game_goes_from_ten_to_five_minutes_after_45_minutes(appmodule, client):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, duration=60)                     # 5 min head start, every 10 min
    seen = []
    for minute in range(5, 60):
        game_minute(m, gid, minute + .01)
        c = clock(m, gid)
        if not seen or seen[-1][0] != c["slot"]:
            seen.append((c["slot"], minute))
        assert c["start"] <= c["elapsed"] < c["next"]
    assert seen == [(0, 5), (1, 15), (2, 25), (3, 35), (4, 45), (5, 50), (6, 55)]
    game_minute(m, gid, 46)
    s = state(client, rids[0])
    assert s["final_phase"] and s["hunter_interval"] == 300 and 238 <= s["loc_view"]["next_in"] <= 241
    game_minute(m, gid, 44)
    s = state(client, rids[0])
    assert not s["final_phase"] and s["hunter_interval"] == 600 and 58 <= s["loc_view"]["next_in"] <= 61


@pytest.mark.parametrize("normal,fast", [(300, 150), (180, 90), (600, 300)])
def test_runner_distance_interval_halves_too(appmodule, client, normal, fast):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, duration=60)
    game_minute(m, gid, 44, runner_interval_sec=normal, show_distance=True)
    assert state(client, rids[0])["runner_interval"] == normal
    game_minute(m, gid, 46)
    assert state(client, rids[0])["runner_interval"] == fast
    game_minute(m, gid, 46, runner_interval_sec=None)
    assert state(client, rids[0])["runner_interval"] is None


@pytest.mark.parametrize("duration,headstart,interval", [(60, 5, 600), (45, 5, 420), (90, 10, 1200), (50, 0, 900), (120, 5, 180), (30, 7, 600), (20, 5, 7200)])
def test_clock_never_skips_or_repeats_a_location(appmodule, duration, headstart, interval):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, duration=duration, interval=interval)
    game_minute(m, gid, 0, headstart_minutes=headstart)
    switch = duration * 45 - headstart * 60
    updates, slots = [], []
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        prev = None
        for sec in range(headstart * 60, duration * 60, 5):
            g.started_at = datetime.utcnow() - timedelta(seconds=sec + .2)
            c = m.location_clock(g)
            if prev and c["slot"] != prev["slot"]:
                assert c["slot"] == prev["slot"] + 1 and c["start"] == prev["next"]                 # the countdown was right
                updates.append(c["start"]); slots.append(c["slot"])
            prev = c
    for a, b in zip([0] + updates, updates):
        assert b - a in (interval, interval / 2)
        if a >= switch:
            assert b - a == interval / 2
        if b < switch:
            assert b - a == interval


def test_last_quarter_can_be_switched_off(appmodule, client):
    m = appmodule
    gid, hid, rids = setup_game(m, {"final_sprint": False}, duration=60)
    game_minute(m, gid, 50, runner_interval_sec=300)
    s = state(client, rids[0])
    assert not s["final_phase"] and s["hunter_interval"] == 600 and s["runner_interval"] == 300


# ---- Running = live on the map of the other side ---------------------------------------------------------
class Walk:
    """Sends location updates of one player with a fake clock."""
    def __init__(self, m, client, monkeypatch, gid, uid):
        self.m, self.client, self.gid, self.uid, self.north = m, client, gid, uid, 100.0
        self.t = [m.time.time()]
        monkeypatch.setattr(m, "_now_ts", lambda: self.t[0])

    def go(self, seconds, kmh, step=3, speed=True, accuracy=5):
        login(self.client, self.uid)
        for _ in range(int(seconds / step)):
            self.t[0] += step
            self.north += kmh / 3.6 * step
            set_player(self.m, self.gid, self.uid, last_gps_at=datetime.utcnow() - timedelta(seconds=step))
            r = self.client.post(f"/api/game/{CODE}/location", json={"lat": LAT + self.north * M, "lon": LON, "accuracy": accuracy,
                                                                    "speed": kmh / 3.6 if speed else None}).get_json()
        return r

    @property
    def lat(self):
        return LAT + self.north * M


def test_a_running_runner_is_live_for_hunters_until_he_walks_again(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, started_min_ago=8)
    before = player(client, hid, rids[0])
    w = Walk(m, client, monkeypatch, gid, rids[0])
    assert not w.go(9, 5)["running"]                                     # walking
    assert player(client, hid, rids[0])["lat"] == before["lat"]
    assert not w.go(3, 13)["running"]                                    # one jump is not running
    assert w.go(9, 13)["running"] and [e for e, _ in events].count("player_running") == 1
    p = player(client, hid, rids[0])
    assert p["running"] and p["location_live"] and abs(p["lat"] - w.lat) < 1e-6
    assert state(client, rids[0])["my_running"]
    ran_to = w.lat
    assert not w.go(15, 4)["running"]                                    # walks on: gone after about 12 seconds
    p = player(client, hid, rids[0])
    assert not p.get("running") and not p["location_live"] and p["lat"] != w.lat
    assert ran_to <= p["lat"] <= ran_to + 20 * M, "the marker stays where he was last seen, it does not jump back"
    assert abs(state(client, rids[0])["loc_view"]["view"]["lat"] - p["lat"]) < 1e-9          # and the runner knows
    # the next normal update replaces it
    game_minute(m, gid, 16)
    assert abs(player(client, hid, rids[0])["lat"] - w.lat) < 1e-6


def test_a_running_hunter_is_live_for_runners(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, started_min_ago=8)
    assert "lat" not in player(client, rids[0], hid)
    w = Walk(m, client, monkeypatch, gid, hid)
    w.go(12, 12)
    p = player(client, rids[0], hid)
    assert p["running"] and abs(p["lat"] - w.lat) < 1e-6
    assert any(e == "player_running" and d["role"] == "hunter" for e, d in events)
    w.go(18, 5)
    assert "lat" not in player(client, rids[0], hid)


def test_phones_without_a_speed_are_measured_by_distance(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, started_min_ago=8)
    w = Walk(m, client, monkeypatch, gid, rids[0])
    assert not w.go(15, 5, speed=False)["running"]
    assert w.go(15, 15, speed=False)["running"]


def test_running_stays_hidden_in_the_headstart_offline_and_when_switched_off(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, started_min_ago=2)                # 5 min head start: run as far as you can
    w = Walk(m, client, monkeypatch, gid, rids[0])
    assert not w.go(15, 14)["running"]
    game_minute(m, gid, 8)
    set_player(m, gid, rids[0], is_offline=True, offline_since=datetime.utcnow())
    assert not w.go(15, 14)["running"]
    assert "lat" not in player(client, hid, rids[0]) and not state(client, rids[0])["my_running"]
    set_player(m, gid, rids[0], is_offline=False, offline_since=None)
    game_minute(m, gid, 8, bike_allowed=True)
    assert not w.go(15, 14)["running"]
    game_minute(m, gid, 8, bike_allowed=False)
    with m.app.app_context():
        m.SiteSetting.set(m._extras_key(gid), json.dumps({"run_live": False}))
    assert not w.go(15, 14)["running"]
    assert not [e for e, _ in events if e == "player_running"]


def test_bad_gps_says_nothing_about_speed(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, started_min_ago=8)
    w = Walk(m, client, monkeypatch, gid, rids[0])
    assert not w.go(15, 20, accuracy=60)["running"]


# ---- Boxes: who sees what, and where they lie ----------------------------------------------------------------
BOXES = {"dropboxes": True, "dropboxes_global": 1, "dropboxes_per_team": 2}


def test_runners_see_their_own_and_general_boxes_hunters_see_all(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, BOXES)
    mine = state(client, rids[0])["lootboxes"]
    assert sorted(b["team"] for b in mine) == ["all", "runner", "runner"] and all(b["mine"] for b in mine)
    boxes = state(client, hid)["lootboxes"]
    assert sorted(b["team"] for b in boxes) == ["all", "hunter", "hunter", "runner", "runner"]
    assert all(b["mine"] == (b["team"] != "runner") for b in boxes)
    # opening one gives back the same filtered list, and a red box stays shut for the hunter
    box = next(b for b in mine if b["team"] == "runner")
    move(m, gid, hid, box["lat"], box["lng"])
    login(client, hid)
    assert client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").status_code == 403
    move(m, gid, rids[0], box["lat"], box["lng"])
    login(client, rids[0])
    r = client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").get_json()
    assert r["success"] and {b["team"] for b in r["lootboxes"]} == {"all", "runner"}


def test_boxes_stay_out_of_forbidden_areas_and_only_boxes_outside_a_smaller_field_move(appmodule):
    m = appmodule
    gid, hid, rids = setup_game(m, {**BOXES, "dropboxes_per_team": 5, "dropboxes_global": 3})
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        pond = [{"type": "circle", "lat": LAT, "lng": LON, "radius": 450}]                 # the maker marked the pond red
        field = lambda r: json.dumps({"enabled": True, "color": "storm", "points": zone.regular_polygon(LAT, LON, r, 32), "forbidden": pond})
        m.SiteSetting.set(m._playfield_key(gid), field(700))
        first = {b["id"]: (b["lat"], b["lng"]) for b in m.get_game_lootboxes(g)}
        assert len(first) == 13 and all(450 < haversine(LAT, LON, *p) < 701 for p in first.values())
        m.SiteSetting.set(m._playfield_key(gid), field(600))
        for b in m.get_game_lootboxes(g):
            old = first[b["id"]]
            if haversine(LAT, LON, *old) < 590:
                assert (b["lat"], b["lng"]) == old, "a box that is still inside stays where it is"
            assert 450 < haversine(LAT, LON, b["lat"], b["lng"]) < 601


KX = zone._kx(LAT)


def fake_map(m, monkeypatch, delay=0, fail=0):
    """OpenStreetMap answer without network: a lake with a footpath around it and one straight through it."""
    pt = lambda x, y: {"lat": LAT + y * M, "lon": LON + x / KX}
    ring = lambda r: [pt(r, -r), pt(r, r), pt(-r, r), pt(-r, -r), pt(r, -r)]
    elements = [{"type": "way", "tags": {"natural": "water"}, "geometry": ring(300)},
                {"type": "way", "tags": {"highway": "path"}, "geometry": ring(330)},
                {"type": "way", "tags": {"highway": "footway", "bridge": "yes"}, "geometry": [pt(-600, 0), pt(600, 0)]}]
    calls = []

    def load(bbox, url, cache=None):
        calls.append(bbox)
        m.time.sleep(delay)
        if len(calls) <= fail:
            raise OSError("504 Gateway Timeout")
        return ground.Ground(elements, bbox)
    monkeypatch.setattr(m, "OVERPASS_URL", "http://overpass.test")
    monkeypatch.setattr(m.groundlib, "load", load)
    return calls


def on_path(b):
    x, y = (b["lng"] - LON) * KX, (b["lat"] - LAT) / M
    return abs(max(abs(x), abs(y)) - 330) < 1


def test_boxes_shelters_and_missions_wait_for_the_map_and_lie_on_a_path_not_in_the_water(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {**BOXES, "shelters": 2, "missions": True})
    calls = fake_map(m, monkeypatch, delay=.2)
    s = state(client, hid)
    assert s["lootboxes"] == [] and s["shelters"] == [] and s["missions"] == []            # nothing in the water first
    gevent.sleep(.6)
    s = state(client, hid)
    assert len(s["lootboxes"]) == 5 and len(s["shelters"]) == 2 and s["missions"]
    assert all(on_path(b) for b in s["lootboxes"] + s["shelters"] + s["missions"])
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        assert all(on_path(dict(zip(("lat", "lng"), m._spot_from(g, LAT, LON + 330 / KX, 100, 200)))) for _ in range(20))
    assert len(calls) == 1
    # a box that was opened comes back on dry ground as well
    box = next(b for b in state(client, rids[0])["lootboxes"])
    move(m, gid, rids[0], box["lat"], box["lng"])
    r = client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").get_json()
    again = next(b for b in r["lootboxes"] if b["id"] == box["id"])
    assert on_path(again) and (again["lat"], again["lng"]) != (box["lat"], box["lng"])


def test_without_map_the_game_goes_on_and_boxes_move_out_of_the_water_when_it_arrives(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, BOXES)
    calls = fake_map(m, monkeypatch, fail=1)
    state(client, hid)
    gevent.sleep(.2)
    assert len(state(client, hid)["lootboxes"]) == 5 and len(calls) == 1                   # download failed: boxes anyway
    monkeypatch.setattr(m, "GROUND_RETRY_SEC", 0)
    state(client, hid)
    gevent.sleep(.3)
    boxes = state(client, hid)["lootboxes"]
    assert len(calls) == 2 and len(boxes) == 5 and all(on_path(b) for b in boxes)
    assert state(client, hid)["lootboxes"] == boxes                                        # and there they stay
    with m.app.app_context():
        m.finish_game(m.db.session.get(m.Game, gid), "manual")
    assert not m._GROUNDS and not m._RUNS


def test_without_a_field_boxes_lie_on_paths_within_the_chosen_distance(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, {**BOXES, "dropbox_min_m": 100, "dropbox_max_m": 900})
    with m.app.app_context():
        m.SiteSetting.set(m._playfield_key(gid), "")
    fake_map(m, monkeypatch)
    state(client, hid)
    gevent.sleep(.3)
    boxes = state(client, hid)["lootboxes"]
    assert len(boxes) == 5 and all(on_path(b) and 100 <= haversine(LAT, LON, b["lat"], b["lng"]) <= 900 for b in boxes)


# ---- A key for the shelter --------------------------------------------------------------------------------------
KEYED = {**BOXES, "shelters": 1, "shelter_key": True}


def test_runner_finds_a_key_opens_the_shelter_and_is_protected(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, KEYED, started_min_ago=10)
    s = state(client, rids[0])
    shelter, box = s["shelters"][0], next(b for b in s["lootboxes"] if b["team"] == "runner")
    assert s["shelters_locked"]
    here = {"lat": shelter["lat"], "lon": shelter["lng"], "accuracy": 5}
    at = lambda north: {**here, "lat": shelter["lat"] + north * M}
    loc = lambda body: client.post(f"/api/game/{CODE}/location", json=body).get_json()["shelter"]
    assert loc(here) == {"id": shelter["id"], "locked": True, "has_key": False}            # locked: no protection
    # the key comes from a box
    offered = []
    monkeypatch.setattr(m.random, "choices", lambda pop, weights=None, k=1: [1] if pop == [1, 2, 3] else (offered.append(pop), ["key"])[1])
    move(m, gid, rids[0], box["lat"], box["lng"])
    r = client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").get_json()
    assert r["rewards"][0]["type"] == "key" and "Sleutel gevonden" in r["rewards"][0]["title"]
    assert [(i["id"], i["count"]) for i in r["items"]] == [("key", 1)]
    # not at the shelter: kept
    r = client.post(f"/api/game/{CODE}/item", json={"item": "key"})
    assert r.status_code == 400 and "bewaard" in r.get_json()["error"]
    game_minute(m, gid, 11)                                                                 # four minutes before the next location
    assert loc(here)["has_key"]
    assert 239 <= state(client)["loc_view"]["next_in"] <= 241
    r = client.post(f"/api/game/{CODE}/item", json={"item": "key"}).get_json()
    assert r["success"] and r["items"] == []
    lv = state(client)["loc_view"]
    assert lv["sheltered"] and 329 <= lv["next_in"] <= 331                                  # 90 s later than without
    assert loc(at(30)) == {"id": shelter["id"], "open": True}, "GPS wobble at the edge does not cost you the key"
    # the moment of the update: the hunters have to wait 90 s, and then they get the spot of that moment
    before = player(client, hid, rids[0])["lat"]
    game_minute(m, gid, 15 + 5 / 60)
    p = player(client, hid, rids[0])
    assert p.get("location_delayed") and p["lat"] == before
    login(client, rids[0])
    assert 84 <= state(client)["loc_view"]["delayed_in"] <= 86
    game_minute(m, gid, 15 + 92 / 60)
    p = player(client, hid, rids[0])
    assert not p.get("location_delayed") and abs(p["lat"] - at(30)["lat"]) < 1e-9
    # one key = one update
    login(client, rids[0])
    assert loc(here)["locked"] and "sheltered" not in state(client)["loc_view"]
    game_minute(m, gid, 25 + 5 / 60)
    assert not player(client, hid, rids[0]).get("location_delayed")


def test_walking_out_of_an_opened_shelter_closes_it(appmodule, client, events):
    m = appmodule
    gid, hid, rids = setup_game(m, KEYED, started_min_ago=11)
    s = state(client, rids[0])["shelters"][0]
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        fx = m.get_game_effects(g)
        fx["items"] = {str(rids[0]): {"key": 2}}
        m.save_game_effects(g, fx)
    loc = lambda north: client.post(f"/api/game/{CODE}/location", json={"lat": s["lat"] + north * M, "lon": s["lng"], "accuracy": 5}).get_json()["shelter"]
    use = lambda: client.post(f"/api/game/{CODE}/item", json={"item": "key"})
    loc(0)
    assert use().status_code == 200
    r = use()
    assert r.status_code == 400 and "al open" in r.get_json()["error"]                      # the second key is kept
    assert loc(10)["open"] and loc(60) is None and loc(0)["locked"] and loc(0)["has_key"]
    game_minute(m, gid, 15 + 5 / 60)
    assert not player(client, hid, rids[0]).get("location_delayed")


def test_hunters_never_find_keys_and_without_boxes_shelters_are_open(appmodule, client, monkeypatch, events):
    m = appmodule
    gid, hid, rids = setup_game(m, KEYED, started_min_ago=10)
    offered = []
    monkeypatch.setattr(m.random, "choices", lambda pop, weights=None, k=1: [1] if pop == [1, 2, 3] else (offered.extend(pop), ["points_small"])[1])
    for uid, team in ((hid, "hunter"), (rids[0], "runner")):
        box = next(b for b in state(client, uid)["lootboxes"] if b["team"] == team)
        move(m, gid, uid, box["lat"], box["lng"])
        offered.clear()
        assert client.post(f"/api/game/{CODE}/lootbox/{box['id']}/claim").get_json()["success"]
        assert ("key" in offered) is (uid != hid)
    with m.app.app_context():
        m.SiteSetting.set(m._extras_key(gid), json.dumps({"shelters": 1, "shelter_key": True}))
    s = state(client, rids[0])
    assert not s["shelters_locked"]
    spot = s["shelters"][0]
    r = client.post(f"/api/game/{CODE}/location", json={"lat": spot["lat"], "lon": spot["lng"], "accuracy": 5}).get_json()
    assert r["shelter"]["just_entered"]


# ---- Options in "Nieuw spel" -----------------------------------------------------------------------------------------
def test_new_game_switches_are_on_by_default_and_can_be_switched_off(appmodule, client):
    m = appmodule
    login(client, make_user(m, username="maker", email="maker@example.com"))
    page = client.get("/new_game").get_data(as_text=True)
    base = {"role": "hunter", "duration": "60", "headstart": "5", "difficulty": "medium", "extra_shelter": "on", "extra_dropboxes": "on"}
    names = ("run_live", "final_sprint", "shelter_key")
    for n in names:                                                       # the checkbox first: templates fill in the first one
        assert page.index(f'type="checkbox" name="{n}" checked') < page.index(f'type="hidden" name="{n}" value="off"')
    for title, sent, expected in (("Alles aan", {n: ["on", "off"] for n in names}, True),
                                  ("Alles uit", {n: ["off"] for n in names}, False), ("Oud formulier", {}, True)):
        assert client.post("/new_game", data={**base, "name": title, **sent}).status_code == 302
        with m.app.app_context():
            g = m.Game.query.filter_by(name=title).one()
            ex = m.get_game_extras(g)
            assert all(ex[n] is expected for n in names)
            assert m.run_live_on(g) is expected and (m.final_phase_at(g) == 2700) is expected and m.shelters_locked(g) is expected
            code = g.code
        lobby = client.get(f"/lobby/{code}").get_data(as_text=True)
        assert ("Ze zitten op slot" in lobby) is expected and "Rennen = live zichtbaar" in lobby
        with m.app.app_context():
            m.db.session.delete(m.Game.query.filter_by(name=title).one()); m.db.session.commit()


def test_lobby_keeps_an_interval_that_is_not_in_the_list(appmodule, client):
    m = appmodule
    gid, hid, rids = setup_game(m, {}, interval=420)
    game_minute(m, gid, 0, status="lobby", runner_interval_sec=150, show_distance=False)
    login(client, hid)
    page = client.get(f"/lobby/{CODE}").get_data(as_text=True)
    assert '<option value="420" selected>Elke 7 min</option>' in page and '<option value="150" selected>Elke 2.5 min</option>' in page
    assert "<small>Runners zien afstand</small><b>uit</b>" in page        # "Afstand tonen" is off, so they see nothing

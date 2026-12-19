"""Regression tests for the 2026 Christmas release; no live GPS or accounts needed."""
import json
import random
import time
from datetime import datetime, timedelta

import zone
from conftest import make_user
from test_catch_items_shelters import setup_game, login, CODE, LAT, LON


def setup_snowball(m, **extras):
    gid, hunter, runners = setup_game(m, {"snowball_enabled": True, "hunter_lives": 2, **extras})
    with m.app.app_context():
        for p in m.GamePlayer.query.filter_by(game_id=gid):
            p.last_accuracy = 5
        m.db.session.commit()
    return gid, hunter, runners[0]


def set_player(m, gid, uid, **values):
    with m.app.app_context():
        p = m.GamePlayer.query.filter_by(game_id=gid, user_id=uid).one()
        for k, v in values.items():
            setattr(p, k, v)
        m.db.session.commit()


def shoot(client, heading=180):
    return client.post(f"/api/game/{CODE}/snowball", json={"heading": heading})


def test_snowball_hits_one_life_then_cooldown_and_end(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    login(client, rid)
    assert shoot(client).get_json()["lives"] == 1
    assert shoot(client).status_code == 429
    set_player(m, gid, hid, last_hit_at=datetime.utcnow()-timedelta(seconds=30))
    set_player(m, gid, rid, last_shot_at=datetime.utcnow()-timedelta(seconds=30))
    assert shoot(client).get_json()["lives"] == 0
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        p = m.GamePlayer.query.filter_by(game_id=gid, user_id=hid).one()
        assert p.is_caught and g.status == "finished"
        assert m.get_game_end_result(g)["winner_role"] == "runner"


def test_snowball_misses_wrong_direction_and_out_of_range(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    login(client, rid)
    assert shoot(client, 0).get_json()["hit"] is False
    set_player(m, gid, rid, last_shot_at=None, last_lat=LAT + .0007)
    assert shoot(client).get_json()["hit"] is False
    with m.app.app_context():
        p = m.GamePlayer.query.filter_by(game_id=gid, user_id=hid).one()
        assert m.lives_remaining(p) == 2


def test_snowball_requires_recent_accurate_fix_and_runner(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    login(client, hid)
    assert shoot(client).status_code == 403
    login(client, rid)
    set_player(m, gid, rid, last_gps_at=datetime.utcnow()-timedelta(seconds=60))
    assert shoot(client).status_code == 400
    set_player(m, gid, rid, last_gps_at=datetime.utcnow(), last_accuracy=80)
    assert shoot(client).status_code == 400
    set_player(m, gid, rid, last_accuracy=5)
    assert shoot(client, float("nan")).status_code == 400


def test_lobby_lives_and_stale_gps(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        g.status = "lobby"
        m.db.session.commit()
    login(client, rid)
    assert client.post(f"/api/game/{CODE}/lives", json={"user_id": rid, "max_lives": 4}).status_code == 403
    login(client, hid)
    assert client.post(f"/api/game/{CODE}/lives", json={"user_id": rid, "max_lives": 11}).status_code == 400
    assert client.post(f"/api/game/{CODE}/lives", json={"user_id": rid, "max_lives": 4}).get_json()["max_lives"] == 4
    set_player(m, gid, rid, last_gps_at=datetime.utcnow()-timedelta(seconds=90))
    login(client, rid)
    assert client.post(f"/api/game/{CODE}/ready", json={"ready": True}).status_code == 400


def test_gps_rejects_bad_and_stale_fixes(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    login(client, rid)
    endpoint = f"/api/game/{CODE}/location"
    assert client.post(endpoint, json={"lat": 1000, "lon": LON}).status_code == 400
    assert client.post(endpoint, json={"lat": LAT, "lon": LON, "accuracy": 5, "fix_at": (time.time()-40)*1000}).status_code == 400
    assert client.post(endpoint, json={"lat": LAT, "lon": LON, "accuracy": 5, "fix_at": time.time()*1000}).status_code == 200
    data = client.get(f"/api/game/{CODE}/state").get_json()
    assert data["my_lives"] == 1 and data["max_lives"] == 1


def test_guest_join_opt_in_csrf_and_game_isolation(appmodule, client):
    m = appmodule
    uid = make_user(m)
    with m.app.app_context():
        g = m.Game(name="Kerst", code="GUE123", creator_id=uid, status="lobby")
        other = m.Game(name="Ander", code="GUE456", creator_id=uid, status="lobby")
        m.db.session.add_all([g, other]); m.db.session.commit()
        gid = g.id
        m.SiteSetting.set(m._extras_key(gid), json.dumps({"guest_join": False}))
    url = "/join/GUE123/guest"
    assert client.get("/join?code=GUE123").location.endswith(url)
    assert client.get(url).status_code == 200
    with client.session_transaction() as sess:
        csrf = sess["guest_csrf"]
    form = {"name": "Kerst Gast", "role": "hunter", "csrf": csrf}
    assert client.post(url, data=form).status_code == 403
    with m.app.app_context():
        m.SiteSetting.set(m._extras_key(gid), json.dumps({"guest_join": True}))
    assert client.post(url, data={**form, "csrf": "bad"}).status_code == 400
    assert client.post(url, data={**form, "name": "<script>"}).status_code == 400
    assert client.post(url, data=form).location.endswith("/lobby/GUE123")
    assert client.get("/lobby/GUE123").status_code == 200
    assert client.get("/api/game/GUE456/state").status_code == 403
    assert client.get("/admin").status_code == 403
    assert client.post("/api/game/GUE123/leave", json={}).status_code == 200
    with client.session_transaction() as sess:
        assert "_user_id" not in sess
    with m.app.app_context():
        assert m.User.query.filter_by(is_guest=True).count() == 1


def test_shrink_uses_playable_area_not_railway():
    from shapely.geometry import Polygon, LineString, Point
    kx = zone._kx(LAT)
    def ll(x, y):
        return {"lat": LAT+y/zone.M_LAT, "lng": LON+x/kx}
    def xy(p):
        return ((p["lng"]-LON)*kx, (p["lat"]-LAT)*zone.M_LAT)
    pts = [ll(x,y) for x,y in [(0,0),(1800,0),(1800,600),(900,600),(900,1500),(0,1500)]]
    rail = [ll(600,-100), ll(600,1600)]
    forbidden = [{"type":"line","points":rail,"width":200}]
    blocked = LineString([xy(p) for p in rail]).buffer(100)
    before = Polygon([xy(p) for p in pts]).difference(blocked)
    new, center = zone.shrink_polygon(pts, .7**.5, random.Random(12), forbidden)
    after = Polygon([xy(p) for p in new]).difference(blocked)
    assert .68 <= after.area/before.area <= .72
    assert before.buffer(.1).covers(after)
    assert after.covers(Point(xy(center)))


def test_christmas_assets_and_tracking_code(appmodule):
    from pathlib import Path
    with appmodule.app.app_context():
        th = appmodule.SoundTheme.query.filter_by(slug="kerst").one()
        assert th.skin == "christmas"
    for asset in ("bg", "hunter", "runner"):
        assert Path(f"static/img/vx-christmas-{asset}.webp").stat().st_size > 10000
    script = Path("static/js/vxtracking.js").read_text()
    assert "wakeLock.request('screen')" in script
    assert "permission('geolocation')) === 'granted'" in script


def test_release_pages_render_both_roles_and_lobby(appmodule, client):
    m = appmodule
    gid, hid, rid = setup_snowball(m)
    for uid in (hid, rid):
        login(client, uid)
        r = client.get(f"/game/{CODE}")
        assert r.status_code == 200 and b'id="lifeCount"' in r.data
        if uid == rid:
            assert b'id="snowballBtn"' in r.data
    with m.app.app_context():
        g = m.db.session.get(m.Game, gid)
        g.status = "lobby"
        m.db.session.commit()
    login(client, hid)
    r = client.get(f"/lobby/{CODE}")
    assert r.status_code == 200
    assert r.get_data(as_text=True).count("const IS_MAKER =") == 1

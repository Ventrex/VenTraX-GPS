"""Shrinking zone maths (zone.py) and the game wiring."""
import random

import zone

LAT, LON = 52.1, 5.38


def square(half_m):
    return zone.regular_polygon(LAT, LON, half_m, 4)


def test_new_zone_is_smaller_and_always_inside_the_old_one():
    rng = random.Random(1)
    pts = zone.regular_polygon(LAT, LON, 500, 16)
    for _ in range(50):
        new, center = zone.shrink_polygon(pts, 0.7, rng)
        assert zone.mean_radius_m(new) < zone.mean_radius_m(pts)
        assert abs(zone.mean_radius_m(new) / zone.mean_radius_m(pts) - 0.7) < 0.02
        assert all(zone.point_in_polygon(p["lat"], p["lng"], pts) for p in new)
        assert zone.point_in_polygon(center["lat"], center["lng"], pts)


def test_new_centre_moves_but_stays_inside_for_awkward_shapes():
    rng = random.Random(2)
    l_shape = [{"lat": LAT + a / 111320, "lng": LON + b / 68400} for a, b in
               [(0, 0), (0, 400), (150, 400), (150, 150), (400, 150), (400, 0)]]
    moved = False
    for _ in range(30):
        new, center = zone.shrink_polygon(l_shape, 0.6, rng)
        assert all(zone.point_in_polygon(p["lat"], p["lng"], l_shape) for p in new)
        moved |= abs(center["lat"] - zone.centroid(l_shape)[0]) > 1e-5
    assert moved


CFG = dict(headstart_sec=300, first_sec=600, interval_sec=480, warning_sec=90, factor=0.7)


def test_schedule_warns_then_shrinks_at_the_right_times():
    pts = zone.regular_polygon(LAT, LON, 600, 16)
    state, rng = {}, random.Random(3)
    t_first = 300 + 600
    state, ev = zone.step(state, t_first - 100, CFG, pts, rng)
    assert ev == []                                             # too early
    state, ev = zone.step(state, t_first - 90, CFG, pts, rng)
    assert [e[0] for e in ev] == ["warn"] and ev[0][1]["phase"] == 1 and ev[0][1]["in_sec"] == 90
    warned = ev[0][1]["points"]
    state, ev = zone.step(state, t_first - 30, CFG, pts, rng)
    assert ev == []                                             # warned once only
    state, ev = zone.step(state, t_first, CFG, pts, rng)
    assert [e[0] for e in ev] == ["shrink"] and ev[0][1]["points"] == warned    # exactly what was announced
    assert state["phase"] == 1 and state["pending"] is None
    pts = ev[0][1]["points"]
    state, ev = zone.step(state, t_first + 480 - 90, CFG, pts, rng)
    assert ev[0][0] == "warn" and ev[0][1]["phase"] == 2


def test_catching_up_after_a_server_restart_does_not_skip_the_announcement_logic():
    pts = zone.regular_polygon(LAT, LON, 600, 16)
    state, ev = zone.step({}, 5000, CFG, pts, random.Random(4))       # restarted very late: warn and shrink at once
    assert [e[0] for e in ev] == ["warn", "shrink"] and state["phase"] == 1


def test_it_stops_at_a_final_zone():
    pts = zone.regular_polygon(LAT, LON, 350, 16)
    state, ev = zone.step({"phase": 2, "start_m": 600}, 99999, CFG, pts, random.Random(5))     # at the 350 m minimum
    assert [e[0] for e in ev] == ["final"]
    state, ev = zone.step(state, 999999, CFG, pts, random.Random(5))
    assert ev == []                                                      # and it says so only once


# ---- wiring in the app ------------------------------------------------------------------------
import json
from datetime import datetime, timedelta

import gevent

from conftest import make_user


def zone_game(appmodule, with_field, started_min_ago, first=1, interval=2):
    uid = make_user(appmodule, username="zoner", email="zoner@example.com")
    with appmodule.app.app_context():
        g = appmodule.Game(name="Z", code="ZON123", creator_id=uid, status="active", headstart_minutes=1,
                           duration_minutes=60, started_at=datetime.utcnow() - timedelta(minutes=started_min_ago))
        appmodule.db.session.add(g); appmodule.db.session.commit()
        appmodule.db.session.add(appmodule.GamePlayer(game_id=g.id, user_id=uid, role="runner", last_lat=LAT, last_lon=LON,
                                                      gps_enabled=True, last_seen=datetime.utcnow()))
        appmodule.SiteSetting.set(appmodule._extras_key(g.id), json.dumps(
            {"shrinking_zone": True, "zone_first_min": first, "zone_interval_min": interval,
             "zone_shrink_pct": 30}))
        if with_field:
            appmodule.SiteSetting.set(appmodule._playfield_key(g.id), json.dumps(
                {"enabled": True, "color": "storm", "points": zone.regular_polygon(LAT, LON, 500, 12), "forbidden": []}))
        appmodule.db.session.commit()
        return g.id, uid


def run_zone_loop(appmodule, monkeypatch, seconds=0.6):
    sent = []
    monkeypatch.setattr(appmodule, "ZONE_TICK", 0.02)
    monkeypatch.setattr(appmodule.hub, "broadcast", lambda code, ev, data=None: sent.append((ev, data)))
    loop = gevent.spawn(appmodule._zone_loop, "ZON123")
    gevent.sleep(seconds)
    loop.kill()
    return sent


def test_zone_loop_announces_then_shrinks_and_stores_the_new_field(appmodule, monkeypatch):
    gid, _ = zone_game(appmodule, True, started_min_ago=2.5)      # shrink time = 1 min headstart + 1 min = 2.0 min
    with appmodule.app.app_context():
        before = appmodule.get_playfield(appmodule.db.session.get(appmodule.Game, gid))["points"]
    sent = run_zone_loop(appmodule, monkeypatch, .15)
    assert [e for e, _ in sent] == ["zone_warning"]
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        assert appmodule.zone_info(game)["next_in"] >= 179
        st=appmodule.zone_state(game);st['last_tick']=game.effective_elapsed+180
        appmodule.SiteSetting.set(appmodule._zone_shrink_key(game.id),json.dumps(st))
        game.started_at -= timedelta(seconds=181); appmodule.db.session.commit()
    sent += run_zone_loop(appmodule, monkeypatch, .15)
    kinds = [e for e, _ in sent]
    assert kinds[:2] == ["zone_warning", "zone_shrunk"]
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        after = appmodule.get_playfield(game)["points"]
        assert zone.mean_radius_m(after) < zone.mean_radius_m(before) * 0.9          # 30% smaller AREA = radius x 0.84
        assert after == sent[1][1]["points"] == sent[0][1]["points"]            # announced = applied
        info = appmodule.zone_info(game)
        assert info["phase"] == 1 and info["pending"] is None and info["next_in"] > 0
        game.status = "finished"; appmodule.db.session.commit()


def test_players_outside_the_new_field_are_under_pressure(appmodule, monkeypatch):
    gid, uid = zone_game(appmodule, True, started_min_ago=2.5)
    run_zone_loop(appmodule, monkeypatch, .15)
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        st=appmodule.zone_state(game);st['last_tick']=game.effective_elapsed+180
        appmodule.SiteSetting.set(appmodule._zone_shrink_key(game.id),json.dumps(st))
        game.started_at -= timedelta(seconds=181); appmodule.db.session.commit()
    run_zone_loop(appmodule, monkeypatch, .15)
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        new = appmodule.get_playfield(game)["points"]                    # its centre is random: take the side it moved away from
        edge = max(zone.regular_polygon(LAT, LON, 480, 12), key=lambda p: zone.outside_m(p, new))
        assert appmodule.playfield_outside_distance_m(game, edge["lat"], edge["lng"]) > 5
        game.status = "finished"; appmodule.db.session.commit()


def test_without_a_field_a_circle_around_the_players_is_made(appmodule, monkeypatch):
    gid, _ = zone_game(appmodule, False, started_min_ago=0.5)
    run_zone_loop(appmodule, monkeypatch, 0.3)
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        pf = appmodule.get_playfield(game)
        assert pf and 550 < zone.mean_radius_m(pf["points"]) < 650
        game.status = "finished"; appmodule.db.session.commit()


def test_state_endpoint_tells_late_joiners_about_the_zone(appmodule, client, monkeypatch):
    gid, uid = zone_game(appmodule, True, started_min_ago=1.7)       # in the warning window (shrink at 2.0, warn 30 s before)
    run_zone_loop(appmodule, monkeypatch, 0.3)
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid); sess["_fresh"] = True
    d = client.get("/api/game/ZON123/state").get_json()
    assert d["zone"]["pending"]["phase"] == 1 and len(d["zone_points"]) == 12
    with appmodule.app.app_context():
        game = appmodule.db.session.get(appmodule.Game, gid)
        game.status = "finished"; appmodule.db.session.commit()
    gevent.sleep(0.1)


def test_new_game_stores_the_zone_settings(appmodule, client):
    uid = make_user(appmodule, username="maker3", email="maker3@example.com")
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid); sess["_fresh"] = True
    r = client.post("/new_game", data={"name": "Krimp", "role": "hunter", "duration": "60", "headstart": "5", "difficulty": "medium",
                                       "hunter_interval": "600", "runner_interval": "600", "target_duration": "300",
                                       "target_cooldown": "600", "max_offline": "300", "shrinking_zone": "on",
                                       "zone_first_min": "15", "zone_interval_min": "10", "zone_step": "40%"})
    assert r.status_code == 302
    with appmodule.app.app_context():
        g = appmodule.Game.query.filter_by(name="Krimp").first()
        ex = appmodule.get_game_extras(g)
        assert ex["shrinking_zone"] and ex["zone_first_min"] == 15 and ex["zone_shrink_pct"] == 40
        cfg = appmodule.zone_config(g)
        assert abs(cfg["factor"] - (0.6 ** 0.5)) < 1e-9 and cfg["first_sec"] == 900 and cfg["warning_sec"] == 300     # announced halfway through the 10 min interval


def test_last_field_is_never_smaller_than_the_minimum_and_not_shrunk_in_the_last_5_minutes():
    cfg = dict(CFG, min_radius_m=200, duration_sec=3600)
    pts = zone.regular_polygon(LAT, LON, 260, 16)               # 260 * 0.7 = 182 m is below 200 m
    state, ev = zone.step({}, 900 - 90, cfg, pts, random.Random(6))
    assert ev[0][0] == "warn"
    assert 190 < zone.mean_radius_m(ev[0][1]["points"]) <= 205  # the last step stops at the minimum
    big = zone.regular_polygon(LAT, LON, 900, 16)
    state, ev = zone.step({}, 99999, dict(cfg, first_sec=3600 - 100), big, random.Random(7))
    assert [e[0] for e in ev] == ["final"]                      # a shrink in the last 5 minutes is not done


def test_announcement_comes_halfway_the_interval():
    cfg = dict(CFG, warning_sec=240, min_radius_m=70)
    pts = zone.regular_polygon(LAT, LON, 600, 16)
    state, ev = zone.step({"phase": 1}, 300 + 600 + 480 - 240, cfg, pts, random.Random(8))
    assert ev and ev[0][0] == "warn" and ev[0][1]["in_sec"] == 240


def test_warning_centres_outline_and_marker_on_all_players_and_freezes_target():
    points = zone.regular_polygon(LAT, LON, 1000)
    players = [{'lat': LAT, 'lng': LON + x / zone._kx(LAT)} for x in (-100, 200, 260)]
    cfg = dict(headstart_sec=0, first_sec=120, interval_sec=240, warning_sec=60, factor=.7)
    state, events = zone.step({}, 60, cfg, points, players=players)
    kind, warning = events[0]
    assert kind == 'warn'
    for pos in (warning['center'], dict(zip(('lat', 'lng'), zone.centroid(warning['points'])))):
        assert abs((pos['lng']-LON)*zone._kx(LAT)-120) < .1
    _, events = zone.step(state, 120, cfg, points, players=players[:1])
    assert events[0][1]['center'] == warning['center']
    assert events[0][1]['points'] == warning['points']


def test_average_in_red_circle_or_strip_moves_to_nearby_playable_ground():
    points = zone.regular_polygon(LAT, LON, 1000)
    players = [{'lat': LAT, 'lng': LON + x / zone._kx(LAT)} for x in (-200, 200)]
    for obstacle in [dict(type='circle', lat=LAT, lng=LON, radius=60),
                     dict(type='line', width=40, points=[dict(lat=LAT+d, lng=LON) for d in (-.01,.01)])]:
        outline, c = zone.shrink_polygon(points, forbidden=[obstacle], players=players)
        assert outline != points
        assert zone.point_in_polygon(c['lat'], c['lng'], outline)
        dx = (c['lng']-LON)*zone._kx(LAT)
        dy = (c['lat']-LAT)*zone.M_LAT
        if obstacle['type'] == 'circle':
            assert 60 < (dx**2+dy**2)**.5 < 65
        else:
            assert 20 < abs(dx) < 25


def test_edge_group_keeps_outline_inside_old_field():
    field = zone.regular_polygon(LAT, LON, 900)
    player = dict(lat=LAT+.007, lng=LON)
    outline, c = zone.shrink_polygon(field, players=[player])
    assert outline != field and zone.centroid(outline)[0] > LAT+.002
    assert all(zone.point_in_polygon(p['lat'], p['lng'], field) for p in outline)
    assert zone.point_in_polygon(c['lat'], c['lng'], outline)


# ---- the zone has to shrink, also in a small field and with players who are not where they should be ----------------
GAME = dict(headstart_sec=300, first_sec=600, interval_sec=480, warning_sec=240, factor=.7 ** .5, transition_min_sec=180,
            duration_sec=3600, final_hold_sec=300, spread=.25)                  # the defaults of a new game of one hour


def spot(x, y):
    return {"lat": LAT + y / zone.M_LAT, "lng": LON + x / zone._kx(LAT)}


def play(field, players=(), forbidden=None, **cfg):
    """A whole game. players: spots, or a function of the time. -> [(minute, event, radius)], fields"""
    state, points, log, rng = {}, field, [], random.Random(3)
    for t in range(0, 3600, 5):
        state, events = zone.step(state, t, dict(GAME, **cfg), points, rng, forbidden,
                                  players(t) if callable(players) else list(players))
        for kind, info in events:
            if kind == "shrink":
                assert all(zone.outside_m(p, points) < 1 for p in info["points"]), "always inside the previous field"
                points = info["points"]
            log.append((t / 60, kind, round(zone.mean_radius_m(points))))
    return log


def shrinks(log):
    return [r for _, kind, r in log if kind == "shrink"]


def test_a_quick_field_of_300_m_shrinks():
    """Quick fields are 300 m, the smallest field was 350 m: the zone said "last zone" and never moved."""
    field = zone.regular_polygon(LAT, LON, 300)
    for wanted in (0, 350):                                             # automatic, and games saved with the old default
        log = play(field, [spot(0, 0), spot(50, 0)], min_radius_m=wanted)
        assert [round(r, -1) for r in shrinks(log)] == [250, 210, 180, 150] and log[-1][1] == "final"
        assert [m for m, kind, _ in log if kind == "shrink"] == [15, 23, 31, 39]


def test_smallest_field():
    assert zone.smallest_radius(600, 0) == 300 and zone.smallest_radius(2000, 0) == 350 and zone.smallest_radius(80, 0) == 50
    assert zone.smallest_radius(500, 350) == 350 and zone.smallest_radius(260, 200) == 200      # chosen, and it fits
    assert zone.smallest_radius(400, 350) == 200 and zone.smallest_radius(100, 350) == 50       # chosen, but too big


def test_players_outside_the_field_or_far_away_do_not_stop_the_zone():
    field = zone.regular_polygon(LAT, LON, 600)
    normal = play(field, [spot(0, 0), spot(100, 50)], min_radius_m=350)
    assert shrinks(normal) and [k for _, k, _ in normal].count("warn") == 3
    for somebody in (spot(650, 0), spot(5000, 0), spot(-600, 300)):
        log = play(field, [spot(0, 0), somebody], min_radius_m=350)
        assert len(shrinks(log)) == 3, somebody
    red = [{"type": "circle", **spot(200, 0), "radius": 80}]                                     # somebody in a red area
    assert len(shrinks(play(field, [spot(0, 0), spot(200, 0)], red, min_radius_m=350))) == 3


def test_somebody_just_outside_gets_time_to_walk_back():
    field, target = zone.regular_polygon(LAT, LON, 1000), zone.regular_polygon(LAT, LON, 300)
    inside, outside = (zone.travel_seconds(field, target, [], [spot(x, 0)]) for x in (980, 1100))
    assert 100 < outside - inside < 180                                                         # 120 m at 4 km/h, with a margin


def test_many_red_areas_do_not_stop_the_zone():
    red = [{"type": "circle", **spot(x, y), "radius": 40} for x, y in
           ((150, 0), (-150, 50), (0, 200), (50, -200), (250, 200), (-250, -200), (300, -100), (-300, 150))]
    log = play(zone.regular_polygon(LAT, LON, 600), [spot(-500, 0), spot(500, 0)], red, min_radius_m=350)
    assert len(shrinks(log)) == 3


def test_nobody_is_sent_across_a_railway():
    rail = [{"type": "line", "width": 20, "points": [spot(0, -900), spot(0, 900)]}]
    field = zone.regular_polygon(LAT, LON, 600)
    state, points, rng = {}, field, random.Random(9)
    both = [spot(-300, 0), spot(300, 0)]
    for t in range(0, 3600, 5):
        state, events = zone.step(state, t, dict(GAME, min_radius_m=350), points, rng, rail, both)
        for kind, info in events:
            if kind == "shrink":
                assert zone.travel_seconds(points, info["points"], rail, both) is not None
                points = info["points"]
    assert state["phase"] >= 1


def test_centre_does_not_tell_where_the_other_player_is():
    field, two = zone.regular_polygon(LAT, LON, 300), [spot(-60, 0), spot(100, 40)]
    off = []
    for seed in range(30):
        _, events = zone.step({}, 700, GAME, field, random.Random(seed), players=two)
        c = events[0][1]["center"]
        off.append((((c["lng"] - LON) * zone._kx(LAT) - 20) ** 2 + ((c["lat"] - LAT) * zone.M_LAT - 20) ** 2) ** .5)
    assert min(off) > 20 and max(off) < 80                              # near the players, never exactly in the middle


def test_zone_loop_goes_on_after_an_error_and_forgets_silent_phones(appmodule, monkeypatch):
    m = appmodule
    gid, uid = zone_game(m, True, started_min_ago=2.5)
    asked, real = [], zone.step

    def step(state, elapsed, cfg, points, **kw):
        asked.append(kw["players"])
        if len(asked) == 1:
            raise RuntimeError("database is locked")
        return real(state, elapsed, cfg, points, **kw)
    monkeypatch.setattr(m.zonelib, "step", step)
    with m.app.app_context():
        gone = make_user(m, username="naarhuis", email="naarhuis@example.com")
        m.db.session.add(m.GamePlayer(game_id=gid, user_id=gone, role="hunter", last_lat=LAT + 1, last_lon=LON,
                                      last_gps_at=datetime.utcnow() - timedelta(minutes=11), last_seen=datetime.utcnow()))
        m.db.session.commit()
    sent = run_zone_loop(m, monkeypatch, 1.5)
    assert [e for e, _ in sent] == ["zone_warning"] and len(asked) > 2, "the round after the error works again"
    assert all(len(players) == 1 for players in asked)
    with m.app.app_context():
        m.db.session.get(m.Game, gid).status = "finished"
        m.db.session.commit()


def test_wizard_default_is_automatic_and_a_chosen_size_is_kept(appmodule, client):
    m = appmodule
    uid = make_user(m, username="maker4", email="maker4@example.com")
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid); sess["_fresh"] = True
    page = client.get("/new_game").get_data(as_text=True)
    assert '<option value="0" selected>Automatisch' in page
    form = {"role": "hunter", "duration": "60", "headstart": "5", "difficulty": "medium", "hunter_interval": "600", "runner_interval": "600",
            "target_duration": "300", "target_cooldown": "600", "max_offline": "300", "shrinking_zone": "on"}
    for name, sent, kept in (("A", {"zone_min_m": "0"}, 0), ("B", {}, 0), ("C", {"zone_min_m": "200"}, 200)):
        client.post("/new_game", data={"name": name, **form, **sent})
        with m.app.app_context():
            g = m.Game.query.filter_by(name=name).first()
            assert m.zone_config(g)["min_radius_m"] == kept, name
            m.db.session.delete(g)
            m.db.session.commit()


def test_walking_round_a_railway_in_a_busy_field_takes_the_real_detour(monkeypatch):
    """A railway with an opening at the far end, and so many red areas that the field has hundreds of corners."""
    field, target = zone.regular_polygon(LAT, LON, 600), zone.regular_polygon(spot(-300, -250)["lat"], spot(-300, -250)["lng"], 150)
    red = [{"type": "line", "width": 20, "points": [spot(-700, 0), spot(450, 0)]}]
    red += [{"type": "circle", **spot(x, y), "radius": 30} for x in (-250, -150, -50, 50, 150, 250) for y in (150, 250, -300)]
    seconds = zone.travel_seconds(field, target, red, [spot(-300, 60)])
    detour = 750 + 600                                                  # to the opening and back, as the crow flies
    assert detour * 1.35 / (4 / 3.6) < seconds < 2 * detour * 1.35 / (4 / 3.6)
    monkeypatch.setattr(zone, "MAX_CORNERS", 10)                        # even busier: rather too much time than too little
    assert zone.travel_seconds(field, target, red, [spot(-300, 60)]) >= seconds


# ---- spread over the whole game --------------------------------------------------------------------------------------
AUTO = dict(GAME, interval_sec=0, warning_sec=0, step_m=50, min_radius_m=0)                                     # the defaults of a new game


def whole_game(minutes, start_m, slow=(0, 0), **cfg):
    """slow: (from, till) minutes in which somebody needs a very long time to walk to the new field.
    -> [(whole minutes, radius)] and the minute in which the last field was announced as the last"""
    cfg = {**AUTO, "duration_sec": minutes * 60, **cfg}
    state, points, out, final, rng = {}, zone.regular_polygon(LAT, LON, start_m), [], None, random.Random(5)
    for t in range(2, minutes * 60, 5):                                                         # never exactly on the second
        far = slow[0] * 60 <= t < slow[1] * 60
        state, events = zone.step(state, t, {**cfg, "walk_kmh": .2 if far else 4}, points, rng, None,
                                  [spot(-start_m * .95, 0), spot(start_m * .95, 0)] if far else [spot(0, 0)])
        for kind, info in events:
            if kind == "shrink":
                points = info["points"]
                out.append((t // 60, round(zone.mean_radius_m(points), -1)))
            elif kind == "final":
                final = t // 60
    return out, final


def test_shrinks_are_spread_over_the_whole_game():
    """A field of 300 m was at its smallest after 39 minutes, in a game of 2 hours as well."""
    assert whole_game(120, 300) == ([(15, 250), (61, 200), (108, 150)], 108)
    assert whole_game(60, 300) == ([(15, 250), (32, 200), (50, 150)], 50)
    assert whole_game(120, 300, step_m=0) == ([(15, 250), (46, 210), (77, 180), (108, 150)], 108)       # in percentages
    out, final = whole_game(180, 600)
    gaps = [b - a for (a, _), (b, _) in zip(out, out[1:])]
    assert [r for _, r in out] == [550, 500, 450, 400, 350, 300] and final == 162 and max(gaps) - min(gaps) <= 1


def test_steps_are_bigger_when_there_is_no_time_for_all_of_them():
    out, final = whole_game(60, 1000)                                                           # 13 steps of 50 m do not fit
    assert out[-1] == (50, 350) and final == 50 and len(out) == 8
    assert all(b - a >= 5 for (a, _), (b, _) in zip(out, out[1:]))
    out, _ = whole_game(30, 300)
    assert [m for m, _ in out] == [15, 20] and out[-1][1] == 150
    assert whole_game(15, 300)[0] == []                                                         # too short for a shrink
    for minutes in range(20, 301, 20):
        for start in (100, 300, 700, 1500):
            rows, _ = zone.plan(dict(AUTO, duration_sec=minutes * 60), start)
            assert all(at <= minutes * 60 - 300 for _, at, _ in rows)
            assert all(b / a >= .599 for a, b in zip([start] + [r for *_, r in rows], [r for *_, r in rows]))


def test_a_late_shrink_is_made_up_for():
    on_time, _ = whole_game(120, 600)
    assert [m for m, _ in on_time] == [15, 33, 52, 70, 89, 108]
    late, final = whole_game(120, 600, slow=(20, 30))
    assert late[0] == (15, 550) and late[1][0] > 45                                             # waited for who is far away ...
    assert late[-1] == (108, 300) and final == 108                                              # ... and the rest is still in time
    for until in range(25, 60, 5):
        out, final = whole_game(60, 600, slow=(10, until))
        assert out[-1][0] <= 55 and final <= 56                                                 # never in the last 5 minutes


def test_everybody_hears_it_in_time_and_the_last_field_is_called_the_last_at_once():
    for minutes in (30, 60, 120, 300):
        rows, _ = zone.plan(dict(AUTO, duration_sec=minutes * 60), 600)
        assert rows[0][0] >= 300                                                                # not before the headstart ends
        assert all(180 <= at - warned <= 600 for warned, at, _ in rows)
    log = play(zone.regular_polygon(LAT, LON, 300), [spot(0, 0)])                               # also with a fixed interval
    assert log[-1][:2] == (log[-2][0] + 5 / 60, "final")


def test_the_plan_is_what_the_game_does():
    for minutes, start, cfg in ((60, 300, {}), (120, 1000, {}), (90, 600, dict(step_m=0)), (60, 300, dict(step_m=100)),
                                (60, 600, dict(interval_sec=480, warning_sec=240)), (120, 1000, dict(interval_sec=300, warning_sec=150)),
                                (120, 1000, dict(transition_min_sec=600)), (120, 300, dict(min_radius_m=100, step_m=25))):
        rows, _ = zone.plan(dict(AUTO, duration_sec=minutes * 60, **cfg), start)
        out, _ = whole_game(minutes, start, **cfg)
        assert len(out) == len(rows) > 1
        for (minute, radius), (_, at, planned) in zip(out, rows):
            assert -1 < at / 60 - minute < 3 and abs(radius - planned) <= 12, (minutes, start, cfg, out, rows)


def test_new_game_spreads_by_default_and_shows_the_plan(appmodule, client):
    uid = make_user(appmodule, username="maker4", email="maker4@example.com")
    assert client.get("/api/zone_plan").status_code in (302, 401)                               # only for who may make a game
    with client.session_transaction() as sess:
        sess["_user_id"] = str(uid); sess["_fresh"] = True
    form = {"name": "Verdeeld", "role": "hunter", "duration": "120", "headstart": "5", "difficulty": "medium", "shrinking_zone": "on"}
    lobby = client.post("/new_game", data=form, follow_redirects=True).get_data(as_text=True)
    assert "(50 m per keer, verdeeld over het spel)" in lobby
    with appmodule.app.app_context():
        game = appmodule.Game.query.filter_by(name="Verdeeld").first()
        ex, cfg = appmodule.get_game_extras(game), appmodule.zone_config(game)
        assert ex["zone_interval_min"] == 0 and ex["zone_step_m"] == 50 and cfg["interval_sec"] == 0 and cfg["step_m"] == 50
        appmodule.SiteSetting.set(appmodule._playfield_key(game.id), json.dumps(
            {"enabled": True, "points": zone.regular_polygon(LAT, LON, 300)}))
        assert 14 * 60 < appmodule.zone_info(game)["next_in"] <= 15 * 60
        rows, smallest = zone.plan(cfg, 300)
    plan = client.get("/api/zone_plan?duration=120&headstart=5&first=10&interval=0&transition=3&step=50&min=0&radius=300").get_json()
    assert plan == {"start": 300, "smallest": 150, "rows": [{"warn": 10, "at": 15, "radius": 250}, {"warn": 52, "at": 62, "radius": 200},
                                                            {"warn": 98, "at": 108, "radius": 150}]}
    assert len(rows) == 3 and smallest == 150
    fixed = client.get("/api/zone_plan?duration=120&interval=8&step=30%25&radius=300").get_json()
    assert [r["at"] for r in fixed["rows"]] == [15, 23, 31, 39]
    assert client.get("/api/zone_plan?duration=x&radius=nan&step=abc&first=-1&interval=1e999").status_code == 200


def test_games_from_before_keep_their_own_schedule(appmodule):
    old = appmodule.zone_settings({"shrinking_zone": True, "zone_first_min": 10, "zone_interval_min": 8, "zone_shrink_pct": 30}, 60, 5)
    assert old["interval_sec"] == 480 and old["warning_sec"] == 240 and not old["step_m"]
    assert appmodule.zone_step("30%") == {"zone_step_m": 0, "zone_shrink_pct": 30} and appmodule.zone_step(None)["zone_step_m"] == 50

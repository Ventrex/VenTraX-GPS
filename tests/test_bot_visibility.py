"""Virtual runner sightings are live, nearby, and private to a hunter."""
from datetime import datetime, timedelta

from conftest import make_user
from test_catch_items_shelters import setup_game, login, move, CODE, LAT, LON
from test_christmas_release import set_player


def get_players(client):
    response = client.get(f'/api/game/{CODE}/state')
    assert response.status_code == 200
    return {p['id']: p for p in response.get_json()['players']}


def make_bot(m, uid):
    with m.app.app_context():
        m.db.session.get(m.User, uid).is_bot = True
        m.db.session.commit()


def test_nearby_bot_is_live_only_for_viewer_and_falls_back_to_ping(appmodule, client):
    m = appmodule
    gid, hunter, (bot, human) = setup_game(m, {}, started_min_ago=7, runners=2)
    make_bot(m, bot)
    far = make_user(m, username='far_hunter', email='far@example.com')
    with m.app.app_context():
        m.db.session.add(m.GamePlayer(game_id=gid, user_id=far, role='hunter',
                                     last_lat=LAT+.004, last_lon=LON, gps_enabled=True,
                                     last_seen=datetime.utcnow(), last_gps_at=datetime.utcnow()))
        m.db.session.commit()
    # Initially the bot is beyond the visual radius. Only the scheduled ping is visible.
    move(m,gid,bot,LAT+.001,LON)
    login(client,hunter)
    initial = get_players(client)
    ping = initial[bot]['last_visible']
    assert 'bot_sighting' not in initial[bot]
    # The bot moves near the hunter; the old ping remains untouched.
    move(m,gid,bot,LAT+.0003,LON)
    near = get_players(client)
    assert near[bot]['bot_sighting']['lat'] == LAT+.0003
    assert 32 <= near[bot]['bot_sighting']['distance'] <= 35
    assert near[bot]['last_visible'] == ping
    assert 'bot_sighting' not in near[human]  # never reveal a human this way
    login(client,far)
    distant = get_players(client)
    assert 'bot_sighting' not in distant[bot]
    assert distant[bot]['last_visible'] == ping
    # A runner must not receive the hunter's private sighting either.
    login(client,human)
    assert 'bot_sighting' not in get_players(client)[bot]
    login(client,hunter)
    move(m,gid,bot,LAT+.002,LON)
    out = get_players(client)[bot]
    assert 'bot_sighting' not in out
    assert out['last_visible'] == ping


def test_sight_requires_fresh_fixes_and_respects_pause_and_headstart(appmodule,client):
    m=appmodule
    gid,hunter,(bot,) = setup_game(m,{},started_min_ago=7)
    make_bot(m,bot)
    login(client,hunter)
    assert 'bot_sighting' in get_players(client)[bot]
    set_player(m,gid,hunter,last_gps_at=datetime.utcnow()-timedelta(seconds=30))
    assert 'bot_sighting' not in get_players(client)[bot]
    move(m,gid,hunter,LAT,LON)
    set_player(m,gid,bot,last_gps_at=datetime.utcnow()-timedelta(seconds=15))
    assert 'bot_sighting' not in get_players(client)[bot]
    move(m,gid,bot,LAT+.0002,LON)
    set_player(m,gid,bot,is_paused=True)
    assert 'bot_sighting' not in get_players(client)[bot]
    set_player(m,gid,bot,is_paused=False,is_offline=True,offline_since=datetime.utcnow())
    assert 'bot_sighting' not in get_players(client)[bot]
    set_player(m,gid,bot,is_offline=False,offline_since=None,gps_enabled=False)
    assert 'bot_sighting' not in get_players(client)[bot]
    set_player(m,gid,bot,gps_enabled=True)
    with m.app.app_context():
        g=m.db.session.get(m.Game,gid)
        g.started_at=datetime.utcnow()-timedelta(seconds=10)
        m.db.session.commit()
    state=get_players(client)
    assert 'bot_sighting' not in state[bot] and 'last_visible' not in state[bot]

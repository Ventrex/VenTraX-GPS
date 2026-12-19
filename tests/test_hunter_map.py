from datetime import datetime, timedelta
from test_catch_items_shelters import setup_game, login, CODE, LAT, LON
from test_christmas_release import set_player

def test_all_released_runner_positions_survive_offline_and_reload(appmodule, client):
    m=appmodule
    gid,hid,rids=setup_game(m, {}, runners=3)
    login(client,hid)
    def runners():
        return {p['id']:p for p in client.get(f'/api/game/{CODE}/state').get_json()['players'] if p['role']=='runner'}
    original=runners()
    assert len(original)==3 and all(p.get('last_visible') for p in original.values())
    rid=rids[0]
    set_player(m,gid,rid,is_offline=True,offline_since=datetime.utcnow(),last_lat=LAT+.01,last_lon=LON+.01)
    after=runners()
    assert 'lat' not in after[rid] and after[rid]['last_visible']==original[rid]['last_visible']
    login(client,rids[1])
    state=client.get(f'/api/game/{CODE}/state').get_json()
    assert all('last_visible' not in p for p in state['players'])

def test_headstart_does_not_disclose_positions(appmodule,client):
    m=appmodule
    gid,hid,rids=setup_game(m,{})
    with m.app.app_context():
        g=m.db.session.get(m.Game,gid);g.headstart_minutes=20;g.started_at=datetime.utcnow()-timedelta(seconds=5)
        m.db.session.commit()
    login(client,hid)
    state=client.get(f'/api/game/{CODE}/state').get_json()
    assert all('lat' not in p and 'last_visible' not in p for p in state['players'])

def test_hunter_focus_only_uses_own_target(appmodule,client):
    from conftest import make_user
    m=appmodule;gid,hid,rids=setup_game(m,{},runners=3)
    second=make_user(m,username='jager2',email='jager2@example.com')
    with m.app.app_context():
        m.db.session.add(m.GamePlayer(game_id=gid,user_id=second,role='hunter',last_lat=LAT,last_lon=LON))
        m.db.session.add(m.Target(game_id=gid,hunter_id=hid,runner_id=rids[0],is_active=True,expires_at=datetime.utcnow()+timedelta(seconds=60)))
        m.db.session.commit()
    login(client,hid)
    assert client.get(f'/api/game/{CODE}/state').get_json()['hunter_active_target']['runner_id']==rids[0]
    login(client,second)
    d=client.get(f'/api/game/{CODE}/state').get_json()
    assert d['hunter_active_target'] is None
    assert len([p for p in d['players'] if p.get('last_visible')])==3

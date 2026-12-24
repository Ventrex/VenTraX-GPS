import json
from datetime import datetime, timedelta
from conftest import make_user
from test_catch_items_shelters import setup_game, login, CODE, LAT, LON

def test_zombie_theme_style_and_morality(appmodule, client):
    m=appmodule
    uid=make_user(m,username='host',email='host@example.com')
    login(client,uid)
    page=client.get('/new_game').get_data(as_text=True)
    assert 'style-zombie' in page and 'quickRadius' in page
    field={'points':[{'lat':52.1,'lng':5.1},{'lat':52.11,'lng':5.1},{'lat':52.1,'lng':5.11}]}
    response=client.post('/new_game', data={'name':'Uitbraak','game_style':'zombie','guest_join':'on','role':'runner','playfield_json':json.dumps(field)})
    assert response.status_code==302
    with m.app.app_context():
        g=m.Game.query.filter_by(name='Uitbraak').one()
        e=m.get_game_extras(g)
        assert e['dropboxes'] and e['shrinking_zone'] and e['runner_lives']==3
        assert m.get_game_sound_theme(g).slug=='zombiesurvival'
        assert m.catch_min_progress(g)==0
        assert all(b['team']=='runner' for b in m.get_game_lootboxes(g))
        assert m.loot_theme(g)['box']=='Voorraadkist'
        assert 'Besmette jager' in m.theme_codenames(m.get_game_sound_theme(g),'hunter')
        code=g.code
    guest=m.app.test_client()
    assert guest.get('/join?code='+code).location.endswith('/guest')
    page=guest.get('/join/'+code+'/guest').get_data(as_text=True)
    assert 'Overlevende' in page and 'optioneel' in page
    with guest.session_transaction() as sess: token=sess['guest_csrf']
    response=guest.post('/join/'+code+'/guest',data={'csrf':token,'name':''})
    assert response.status_code==302 and response.location.endswith('/lobby/'+code)
    assert guest.get(response.location).status_code==200
    with m.app.app_context():
        assert m.User.query.filter_by(is_guest=True).one().username.startswith('Gast ')

def test_zombies_cannot_claim_supply_crates(appmodule,client):
    m=appmodule
    gid,hid,rids=setup_game(m,{'game_style':'zombie','dropboxes':True,'dropboxes_global':1,'dropboxes_per_team':1})
    login(client,hid)
    assert client.post(f'/api/game/{CODE}/lootbox/1/claim').status_code==403

import base64
import time
from test_catch_items_shelters import setup_game, login, CODE, LAT, LON
import vxpush

def subscription(endpoint='https://fcm.googleapis.com/fcm/send/test'):
    return {'endpoint':endpoint,'keys':{'p256dh':base64.urlsafe_b64encode(b'\x04'+b'a'*64).decode(), 'auth':base64.urlsafe_b64encode(b'b'*16).decode()}}

def test_reject_arbitrary_push_endpoint():
    assert vxpush.valid_subscription(subscription())
    for bad in ['http://fcm.googleapis.com/x','https://fcm.googleapis.com.evil.example/x','https://127.0.0.1/x','https://a@fcm.googleapis.com/x','https://fcm.googleapis.com:444/x']:
        assert not vxpush.valid_subscription(subscription(bad))

def test_push_registration_only_in_lobby_and_private(appmodule, client, monkeypatch):
    m=appmodule; gid,hid,rids=setup_game(m,{})
    login(client,hid)
    monkeypatch.setattr(m.vxpush,'enabled',lambda:True)
    assert client.post(f'/api/game/{CODE}/push',json=subscription()).status_code==400
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid);game.status='lobby';m.db.session.commit()
    assert client.post(f'/api/game/{CODE}/push',json=subscription('https://localhost/x')).status_code==400
    assert client.post(f'/api/game/{CODE}/push',json=subscription()).get_json()['success']
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid);game.status='active';m.db.session.commit()
    state=client.get(f'/api/game/{CODE}/state').get_data(as_text=True)
    assert 'fcm.googleapis.com' not in state
    assert client.post(f'/api/game/{CODE}/presence',json={'visible':False}).get_json()['success']

def test_duplicate_fix_cannot_charge_drain_again(appmodule,client):
    m=appmodule;gid,hid,rids=setup_game(m,{})
    login(client,rids[0])
    fix={'lat':LAT+.02,'lon':LON,'accuracy':5,'fix_at':time.time()*1000}
    endpoint=f'/api/game/{CODE}/location'
    first=client.post(endpoint,json=fix).get_json()
    duplicate=client.post(endpoint,json=fix).get_json()
    assert first['success'] and duplicate['duplicate']
    assert first['zone_pressure']['pct']==duplicate['zone_pressure']['pct']

def test_rendered_game_and_lobby_javascript(appmodule,client,tmp_path):
    import re, shutil, subprocess
    import pytest
    if not shutil.which('node'):
        pytest.skip('Node.js unavailable')
    m=appmodule;gid,hid,rids=setup_game(m,{})
    for uid in (hid,rids[0]):
        login(client,uid)
        response=client.get(f'/game/{CODE}')
        assert response.status_code==200
        for i,script in enumerate(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>',response.get_data(as_text=True),re.S)):
            if not script.strip():continue
            path=tmp_path/f'{uid}-{i}.js';path.write_text(script)
            subprocess.run(['node','--check',str(path)],check=True,capture_output=True)
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid);game.status='lobby';m.db.session.commit()
    response=client.get(f'/lobby/{CODE}')
    for i,script in enumerate(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>',response.get_data(as_text=True),re.S)):
        if not script.strip():continue
        path=tmp_path/f'lobby-{i}.js';path.write_text(script)
        subprocess.run(['node','--check',str(path)],check=True,capture_output=True)

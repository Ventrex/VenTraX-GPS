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

def test_resume_grace_does_not_allow_leaving_original_field(appmodule,client):
    from datetime import datetime,timedelta
    import json,zone
    m=appmodule; gid,hid,rids=setup_game(m,{})
    rid=rids[0]
    with m.app.app_context():
        g=m.db.session.get(m.Game,gid)
        old=zone.regular_polygon(LAT,LON,700)
        new=zone.regular_polygon(LAT,LON,200)
        m.SiteSetting.set(m._playfield_key(gid),json.dumps({'enabled':True,'color':'storm','points':new,'forbidden':[]}))
        m.SiteSetting.set(m._zone_shrink_key(gid),json.dumps({'phase':1,'last_transition':{'phase':1,'at':g.effective_elapsed-10,'announced_at':g.effective_elapsed-180,'previous_points':old}}))
        p=m.GamePlayer.query.filter_by(game_id=gid,user_id=rid).one()
        p.last_gps_at=datetime.utcnow()-timedelta(seconds=60)
        p.last_lat=LAT+.003;p.last_lon=LON;m.db.session.commit()
    login(client,rid);url=f'/api/game/{CODE}/location'
    d=client.post(url,json={'lat':LAT+.003,'lon':LON,'accuracy':5}).get_json()
    assert d['zone_pressure']['outside'] and d['zone_pressure']['grace_remaining']>0
    d=client.post(url,json={'lat':LAT+.02,'lon':LON,'accuracy':5}).get_json()
    assert d['zone_pressure']['grace_remaining']==0

def test_tracker_lifecycle_with_mock_phone():
    import shutil,subprocess,pytest
    if not shutil.which('node'):pytest.skip('Node.js unavailable')
    subprocess.run(['node','tests/test_tracker_lifecycle.cjs'],check=True,capture_output=True)

def test_new_game_preview_javascript(appmodule,client,tmp_path):
    import re,shutil,subprocess,pytest
    from conftest import make_user
    if not shutil.which('node'):pytest.skip('Node.js unavailable')
    login(client,make_user(appmodule,username='maker_preview'))
    response=client.get('/new_game')
    assert response.status_code==200 and b'THEME_PREVIEWS' in response.data
    for i,script in enumerate(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>',response.get_data(as_text=True),re.S)):
        if not script.strip():continue
        path=tmp_path/f'newgame-{i}.js';path.write_text(script)
        subprocess.run(['node','--check',str(path)],check=True,capture_output=True)
    # Exercise the actual rendered preview function, not merely its syntax.
    html=response.get_data(as_text=True)
    js=re.search(r"(const THEME_PREVIEWS=.*?)(?=document.addEventListener\('DOMContentLoaded',previewSelectedTheme\))",html,re.S).group(1)
    mock=r"""
const assert=require('node:assert/strict');
const entries=Object.entries(THEME_PREVIEWS);
const [christmasId,christmas]=entries.find(([,p])=>p.skin==='christmas');
const [classicId,classic]=entries.find(([,p])=>p.slug==='klassiek');
let selected=christmasId;
const icon={style:{}}, picture={className:'ph',style:{},dataset:{vxPicture:'img_role_hunter'},querySelectorAll:()=>[icon]};
picture.classList={contains:c=>picture.className===c};
const bg={style:{}},status={textContent:''},vars={},select={get value(){return selected;}}, nodes={soundThemeSelect:select,themePreviewStatus:status};
const root={dataset:{},style:{setProperty:(k,v)=>vars[k]=v,removeProperty:k=>delete vars[k]}};
global.window={};global.localStorage={getItem:()=>null};
global.document={documentElement:root,head:{append:n=>nodes[n.id]=n},createElement:()=>({removeAttribute:()=>{}}),
querySelector:s=>s==='.site-bg'?bg:null,getElementById:id=>nodes[id]||null,querySelectorAll:s=>s==='[data-vx-picture]'?[picture]:[]};
global.applyTheme=()=>{};
previewSelectedTheme();
assert.equal(root.dataset.skin,'christmas');
assert.equal(vars['--accent'],christmas.accent);
assert.match(bg.style.backgroundImage,/vx-christmas-town/);
assert.match(picture.style.backgroundImage,/hunter.webp/);
assert.equal(picture.className,'bg');
assert.equal(icon.style.display,'none');
selected=classicId;
previewSelectedTheme();
assert.equal(root.dataset.skin,'classic');
assert.match(bg.style.backgroundImage,/vx-season-klassiek-town/);
assert.match(picture.style.backgroundImage,/vx-season-klassiek-hunter/);
assert.equal(picture.className,'bg');
assert.equal(icon.style.display,'none');
assert.match(status.textContent,/Klassiek/);
"""
    path=tmp_path/'preview-toggle.cjs';path.write_text(js+mock)
    subprocess.run(['node',str(path)],check=True,capture_output=True)


def test_gps_and_class_help_are_in_flow(appmodule,client):
    m=appmodule;gid,hid,rids=setup_game(m,{"classes_enabled":True})
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid)
        m.assign_game_classes(game)
        m.db.session.commit()
    login(client,hid)
    html=client.get(f"/game/{CODE}").get_data(as_text=True)
    assert html.index('id="classIntro"') < html.index('class="map-wrap"') < html.index('id="gpsStrip"') < html.index('class="bbar"')
    assert "Mijn class &amp; power" in html and 'id="gpsRetry"' in html
    assert "Locatie staat niet permanent op Toestaan" not in html

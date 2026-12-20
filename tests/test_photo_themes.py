import io
import json
from PIL import Image
from conftest import make_user
from test_catch_items_shelters import setup_game, login, CODE

def image():
    buf=io.BytesIO()
    Image.new('RGB',(20,20),'red').save(buf,'PNG');buf.seek(0)
    return (buf,'task.png')

def enabled_game(m,slug):
    gid,hid,rids=setup_game(m,{})
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid)
        game.feat_photo_missions=True
        th=m.SoundTheme.query.filter_by(slug=slug).one()
        m.SiteSetting.set(m._extras_key(gid),json.dumps({'sound_theme':str(th.id)}))
    return gid,hid,rids[0]

def test_catalogs_match_game_theme_and_have_unique_ids(appmodule):
    m=appmodule
    gid,hid,rid=enabled_game(m,'kerst')
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid)
        for slug,word in [('kerst','kerstboom'),('sinterklaas','Piet'),('koningsdag','Nederlandse vlag'),('pasen','paashaas'),('gaming','controller')]:
            theme=m.SoundTheme.query.filter_by(slug=slug).one()
            m.SiteSetting.set(m._extras_key(gid),json.dumps({'sound_theme':str(theme.id)}))
            tasks=m.photo_missions_for_game(game,'runner')
            assert any(word in t['desc'] for t in tasks)
            assert all(t['role']=='both' for t in tasks)
        all_ids=[t['id'] for t in m.PHOTO_MISSIONS]+[t['id'] for tasks in m.PHOTO_THEME_MISSIONS.values() for t in tasks]
        assert len(set(all_ids))==len(all_ids)

def test_photo_mission_submits_and_awards_once(appmodule,client,monkeypatch,tmp_path):
    m=appmodule
    gid,host,runner=enabled_game(m,'kerst')
    monkeypatch.setitem(m.app.config,'UPLOAD_FOLDER',str(tmp_path))
    monkeypatch.setattr(m.hub,'broadcast',lambda *a,**kw:None)
    login(client,runner)
    tasks=client.get(f'/api/game/{CODE}/photo_missions').get_json()
    assert tasks[0]['status']=='open'
    mid=tasks[0]['id']
    assert client.post(f'/game/{CODE}/post',data={'mission_id':mid,'caption':'not a photo'}).status_code==400
    assert client.post(f'/game/{CODE}/post',data={'mission_id':200,'image':image()}).status_code==400
    r=client.post(f'/game/{CODE}/post',data={'mission_id':mid,'image':image()})
    assert r.status_code==200,r.get_json()
    post=r.get_json()['post'];pid=post['id']
    assert post['mission_desc']==tasks[0]['desc'] and not post['can_approve']
    assert client.get(f'/api/game/{CODE}/photo_missions').get_json()[0]['status']=='pending'
    assert client.post(f'/game/{CODE}/post',data={'mission_id':mid,'image':image()}).status_code==409
    assert client.post(f'/post/{pid}/approve',json={'approved':True}).status_code==403
    login(client,host)
    assert client.get(f'/api/game/{CODE}/posts').get_json()[0]['can_approve']
    approved=client.post(f'/post/{pid}/approve',json={'approved':True}).get_json()
    assert approved['success'] and approved['points']>0
    assert client.post(f'/post/{pid}/approve',json={'approved':True}).get_json()['success']
    with m.app.app_context():
        gp=m.GamePlayer.query.filter_by(game_id=gid,user_id=runner).one()
        assert gp.points==approved['points']
    login(client,runner)
    assert client.get(f'/api/game/{CODE}/photo_missions').get_json()[0]['status']=='done'
    assert client.post(f'/post/{pid}/delete').status_code==200
    assert client.get(f'/api/game/{CODE}/photo_missions').get_json()[0]['status']=='done'
    assert client.post(f'/game/{CODE}/post',data={'mission_id':mid,'image':image()}).status_code==409
    login(client,make_user(m,username='outsider',email='outsider@example.com'))
    assert client.get(f'/api/game/{CODE}/posts').status_code==403
    assert client.get(f'/api/game/{CODE}/photo_missions').status_code==403

def test_photo_mission_feature_in_wizard_and_saved_template(appmodule,client):
    m=appmodule
    uid=make_user(m,username='creator',email='creator@example.com')
    login(client,uid)
    response=client.get('/new_game')
    assert response.status_code==200
    assert 'id="photoMissionsPanel"' in response.get_data(as_text=True)
    with m.app.app_context():
        kerst=m.SoundTheme.query.filter_by(slug='kerst').one()
        tid=kerst.id
    r=client.post('/new_game',data={'name':'Foto','role':'hunter','duration':'120','difficulty':'medium',
                                  'feat_photo_missions':'on','sound_theme':str(tid)})
    assert r.status_code==302
    with m.app.app_context():
        g=m.Game.query.filter_by(creator_id=uid).one()
        assert g.feat_photo_missions
        assert m.game_to_template(g)['feat_photo_missions']
        assert m.photo_missions_for_game(g,'hunter')[0]['id']==100

def test_host_can_reject_and_player_can_retry(appmodule,client,monkeypatch,tmp_path):
    m=appmodule
    gid,host,runner=enabled_game(m,'sinterklaas')
    monkeypatch.setitem(m.app.config,'UPLOAD_FOLDER',str(tmp_path))
    monkeypatch.setattr(m.hub,'broadcast',lambda *a,**kw:None)
    login(client,runner)
    tasks=client.get(f'/api/game/{CODE}/photo_missions').get_json()
    assert tasks[0]['id']==200
    response=client.post(f'/game/{CODE}/post',data={'mission_id':200,'image':image()}).get_json()
    login(client,host)
    assert client.post(f"/post/{response['post']['id']}/approve",json={'approved':False}).status_code==200
    login(client,runner)
    assert client.get(f'/api/game/{CODE}/photo_missions').get_json()[0]['status']=='open'
    assert client.post(f'/game/{CODE}/post',data={'mission_id':200,'image':image()}).status_code==200

"""Regression coverage for mobile cards, help and forbidden line terminology."""
import re
from conftest import make_user
from test_catch_items_shelters import login

def test_readable_wizard_and_role_help(appmodule,client):
    login(client,make_user(appmodule,username='playful_wizard'))
    page=client.get('/new_game')
    assert page.status_code==200
    html=page.get_data(as_text=True)
    # No seasonal particle styling may apply to rule badges.
    assert 'class="rule-impact"' in html
    assert 'class="rule-impact fx"' not in html
    assert 'id="wzTools"' in html
    tiles=re.findall(r'<div class="tile"><label>(.*?)</label>\s*<button type="button" class="ibtn tile-info"[^>]+>',html,re.S)
    assert len(tiles)==8
    for tile in tiles:
        assert '<input type="checkbox"' in tile
        assert 'tile-info' not in tile
    for loot in ['Medkit','EMP','Intel','Schild','Punten']:
        assert loot in html
    assert 'Verboden strook' in html and 'niet alles erbinnen' in html
    assert 'Alleen de rode strook is verboden' in html

def test_closed_line_is_corridor_not_filled_polygon(appmodule):
    m=appmodule
    # closed 200m rectangle; the centre is permitted, a point on the edge is not
    p=[{'lat':52.50,'lng':4.95},{'lat':52.502,'lng':4.95},{'lat':52.502,'lng':4.954},{'lat':52.50,'lng':4.954},{'lat':52.50,'lng':4.95}]
    pf={'forbidden':[{'type':'line','points':p,'width':12}]}
    assert m.forbidden_penetration_m(pf,52.501,4.952)==0
    assert 5.9 < m.forbidden_penetration_m(pf,52.501,4.95) <= 6.01

def test_loot_shield_actually_protects_both_roles(appmodule,client):
    from test_catch_items_shelters import setup_game, CODE, LAT, LON
    m=appmodule; gid,hid,rids=setup_game(m)
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid)
        runner=m.GamePlayer.query.filter_by(game_id=gid,user_id=rids[0]).one()
        hunter=m.GamePlayer.query.filter_by(game_id=gid,user_id=hid).one()
        fx=m.get_game_effects(game)
        fx['shields']={str(runner.user_id):m._now_ts()+120,str(hunter.user_id):m._now_ts()+120}
        fx['hazards']=[{'kind':'landmine','owner_role':'hunter','lat':runner.last_lat,'lng':runner.last_lon,'triggered_by':[]}]
        m.save_game_effects(game,fx)
        assert m.hit_protected(runner) and m.hit_protected(hunter)
        assert m.loot_shield_left(game,runner.user_id)>0
        points=runner.points
        m.check_hazard_triggers(game,runner,CODE)
        assert runner.points==points
    login(client,hid)
    assert client.post(f'/api/game/{CODE}/catch',json={'runner_id':rids[0]}).status_code==400
    with m.app.app_context():
        game=m.db.session.get(m.Game,gid)
        runner=m.GamePlayer.query.filter_by(game_id=gid,user_id=rids[0]).one()
        fx=m.get_game_effects(game);fx['shields']={str(runner.user_id):m._now_ts()-1}
        m.save_game_effects(game,fx)
        assert not m.hit_protected(runner)

def test_seasonal_music_and_main_cues_use_correct_theme(appmodule,client):
    from pathlib import Path
    m=appmodule
    with m.app.app_context():
        for slug in m.SEASONAL_AUDIO:
            theme=m.SoundTheme.query.filter_by(slug=slug).one()
            payload=m.sound_theme_payload(theme)
            for event in ('site_music','intro','ambient','go','lootbox_open','zone_out','hunter_close','end_win'):
                clip=payload['events'][event][0]
                assert clip['url']==f'/static/sfx/seasonal/v1/{slug}/{event}.mp3'
                response=client.get(clip['url'])
                assert response.status_code==200 and len(response.data)>1000
                assert response.mimetype=='audio/mpeg'
            assert payload['events']['site_music'][0]['volume']<payload['events']['zone_out'][0]['volume']
            theme.synth=False
            no_ambience=m.sound_theme_payload(theme)
            assert 'site_music' not in no_ambience['events'] and 'ambient' not in no_ambience['events']
            assert 'zone_out' in no_ambience['events']

def test_seven_ready_seasonal_packs_and_christmas_upgrade(appmodule,client):
    from pathlib import Path
    from zipfile import ZipFile
    from PIL import Image
    from io import BytesIO
    m=appmodule
    with m.app.app_context():
        assert set(m.SEASONAL_ART)==set(m.IMAGE_KEYS)
        for slug in ('klassiek','halloween','pasen','koningsdag','oudennieuw','neon','kerst'):
            theme=m.SoundTheme.query.filter_by(slug=slug).one()
            with ZipFile(Path('static/seasons')/(slug+'.zip')) as z:
                assert len(z.namelist())==16
                for file in z.namelist():
                    with Image.open(BytesIO(z.read(file))) as im:
                        assert im.format=='WEBP' and im.size==(310,310)
            for key in m.IMAGE_KEYS:
                uri=m.site_image(key,theme.id)
                assert uri and client.get(uri).status_code==200, (slug,key)
                if slug!='kerst':
                    assert f'vx-season-{slug}-' in uri, (slug,key)
            assert m.site_image('img_role_hunter',theme.id).endswith(f'vx-season-{slug}-hunter.webp')
            assert m.site_image('img_role_runner',theme.id).endswith(f'vx-season-{slug}-runner.webp')
            assert m.site_image('img_role_hunter',theme.id)!=m.site_image('img_role_runner',theme.id)
            assert m.theme_ui(theme)['bg_image']
        # A specific theme can still use its custom artwork, not overwritten by seasonal defaults.
        th=m.SoundTheme.query.filter_by(slug='pasen').one()
        filename='playful-custom.png'
        from pathlib import Path
        folder=Path(m.app.config['BG_FOLDER'])
        folder.mkdir(parents=True,exist_ok=True)
        Image.new('RGB',(16,16)).save(folder/filename)
        try:
            m.SiteSetting.set(m._img_setting('img_role_hunter',th.id),filename)
            assert m.site_image('img_role_hunter',th.id)=='/backgrounds/'+filename
            th.bg_image=filename
            assert m.theme_ui(th)['bg_image']==filename
        finally:
            (folder/filename).unlink()
        assert client.get('/backgrounds/vx-season-pasen-nonexistent.webp').status_code==404
        assert client.get('/static/sfx/seasonal/v1/pasen/invalid.mp3').status_code==404
        assert client.get('/static/sfx/seasonal/v1/pasen/go.mp3',headers={'Range':'bytes=0-63'}).status_code==206

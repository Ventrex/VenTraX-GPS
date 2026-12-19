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

def test_all_eleven_seasonal_packs_and_christmas_upgrade(appmodule,client):
    from pathlib import Path
    from zipfile import ZipFile
    from PIL import Image
    from io import BytesIO
    m=appmodule
    with m.app.app_context():
        assert set(m.SEASONAL_ART)==set(m.IMAGE_KEYS)
        for slug in sorted(m.SEASONAL_ART_SLUGS):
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


def test_new_adventure_packs_upgrade_existing_database_once(appmodule):
    m = appmodule
    with m.app.app_context():
        # Simulate an existing installation with a Christmas default and an
        # administrator-created Gaming theme that already uses this slug.
        kerst = m.SoundTheme.query.filter_by(slug='kerst').one()
        m.activate_sound_theme(kerst)
        gaming = m.SoundTheme.query.filter_by(slug='gaming').one()
        gaming.name = 'Mijn eigen Gaming'
        gaming.accent = '#123456'
        m.db.session.delete(m.SoundTheme.query.filter_by(slug='film').one())
        m.db.session.delete(m.db.session.get(m.SiteSetting, 'migr_gaming_film_2026'))
        m.db.session.commit()
        gaming_id = gaming.id
        m.init_db()
        assert m.get_default_sound_theme().slug == 'kerst'
        assert m.SoundTheme.query.filter_by(slug='film').count() == 1
        assert m.SoundTheme.query.filter_by(slug='gaming').one().id == gaming_id
        assert m.db.session.get(m.SoundTheme, gaming_id).name == 'Mijn eigen Gaming'
        assert m.db.session.get(m.SoundTheme, gaming_id).accent == '#123456'
        m.db.session.delete(m.SoundTheme.query.filter_by(slug='film').one())
        m.db.session.commit()
        m.init_db()
        assert m.SoundTheme.query.filter_by(slug='film').count() == 0
        assert m.get_default_sound_theme().slug == 'kerst'


def test_gaming_and_film_are_selectable_with_separate_game_assets(appmodule, client):
    from test_themes_pages import login as login_admin
    m = appmodule
    login_admin(client, m)
    with m.app.app_context():
        gaming = m.SoundTheme.query.filter_by(slug='gaming').one()
        film = m.SoundTheme.query.filter_by(slug='film').one()
        gaming_id, film_id = gaming.id, film.id
    wizard = client.get('/new_game').get_data(as_text=True)
    for name in ['Gaming', 'Filmavontuur']:
        assert name in wizard
    for slug in ['gaming', 'film']:
        assert f'vx-season-{slug}-hunter.webp' in wizard
        assert f'vx-season-{slug}-runner.webp' in wizard
    client.post(f'/admin/sounds/theme/{gaming_id}/default')
    assert 'data-theme-slug="gaming"' in client.get('/').get_data(as_text=True)
    assert client.get('/api/sound_theme').json['slug'] == 'gaming'
    response = client.post('/new_game', data={'name': 'Filmavontuurtest', 'role': 'hunter',
                                                  'sound_theme': str(film_id), 'guest_join': 'on'})
    assert response.status_code == 302
    code = response.location.rsplit('/', 1)[1]
    lobby = client.get(f'/lobby/{code}').get_data(as_text=True)
    guest = m.app.test_client().get(f'/join/{code}/guest').get_data(as_text=True)
    assert 'data-theme-slug="film"' in lobby
    assert 'data-theme-slug="film"' in guest
    assert 'vx-season-film-hunter.webp' in guest and 'vx-season-film-runner.webp' in guest
    assert client.get(f'/api/sound_theme/{code}').json['slug'] == 'film'
    assert m.app.test_client().get('/api/sound_theme').json['slug'] == 'gaming'

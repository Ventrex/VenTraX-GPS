from pathlib import Path
import json
from PIL import Image
from test_catch_items_shelters import setup_game, login, CODE

def test_all_original_art_is_packaged():
    assets=list(Path('static/img').glob('vx-christmas-*.webp'))
    assert len(assets)==17
    for p in assets:
        with Image.open(p) as im:
            assert im.format=='WEBP'
            if p.stem!='vx-christmas-bg':
                assert im.size==(320,320) and 'A' in im.getbands()

def test_christmas_assets_follow_game_not_default(appmodule,client):
    m=appmodule;gid,hid,rids=setup_game(m,{})
    with m.app.app_context():
        th=m.SoundTheme.query.filter_by(slug='kerst').one()
        personas=m.ThemePersona.query.filter_by(theme_id=th.id).all()
        assert len({p.image for p in personas})==6
        m.SiteSetting.set(m._extras_key(gid),json.dumps({'sound_theme':th.id,'snowball_enabled':True}))
    login(client,hid)
    page=client.get(f'/game/{CODE}').get_data(as_text=True)
    assert 'data-skin="christmas"' in page and 'vx-christmas-gift.webp' in page
    assert 'vx-christmas-shelter.webp' in page and 'vx-christmas-mission.webp' in page
    assert client.get('/backgrounds/vx-christmas-gift.webp').status_code==200

def test_original_sound_pack_used_for_christmas(appmodule,client):
    m=appmodule
    with m.app.app_context():
        th=m.SoundTheme.query.filter_by(slug='kerst').one()
        payload=m.sound_theme_payload(th)
        assets=list(Path('static/sfx/christmas').glob('*.mp3'))
        assert len(assets)==40
        for event in m.SOUND_EVENT_KEYS:
            if event=='site_music':continue
            clip=payload['events'][event][0]
            assert clip['url'].startswith('/static/sfx/christmas/')
            assert Path(clip['url'].lstrip('/')).stat().st_size>1000
        classic=m.SoundTheme.query.filter_by(slug='klassiek').one()
        assert not any(c['url'].startswith('/static/sfx/christmas/') for clips in m.sound_theme_payload(classic)['events'].values() for c in clips)
    assert client.get('/static/sfx/christmas/zone_out.mp3').status_code==200

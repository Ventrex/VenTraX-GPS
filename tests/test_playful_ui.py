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

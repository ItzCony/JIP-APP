"""Samokontrola kvízu bez DB. Spuštění z kořene repa: .venv/bin/python tests/test_kviz.py"""
import json
import os
import sys
import tempfile
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_tmp = tempfile.TemporaryDirectory()
os.chdir(_tmp.name)  # modul píše relativně (kviz_rozpracovane/, Vysledky_Web/)


def _zapis_json(cesta, data, **kw):
    with open(cesta, 'w', encoding='utf-8') as f:
        json.dump(data, f, default=str)


# Okolní moduly intranetu jako stuby: žádná DB, žádné sezení.
for _nazev, _attrs in {'intranet_data': {'nacti_mysql': lambda: {'enabled': False}, 'zapis_json_atomicky': _zapis_json},
                       'intranet_logger': {}, 'intranet_session': {}, 'intranet_static': {},
                       'intranet_ui_utils': {'refreshable_na_klienta': lambda f: f}}.items():
    _m = types.ModuleType(_nazev)
    _m.__dict__.update(_attrs)
    _m.__getattr__ = lambda attr: (lambda *a, **k: None)
    sys.modules[_nazev] = _m

import intranet_kviz as K  # noqa: E402

HLAVA = 'OTÁZKA;A;B;C;D;správná odpověď\n'


def csv(text):
    with open('otazky.csv', 'w', encoding='utf-8') as f:
        f.write(text)
    return 'otazky.csv'


# CSV: platný projde (malé písmeno, prázdný řádek z Excelu), vadný se odmítne už při načtení.
assert len(K._nacti_csv(csv(HLAVA + 'Kolik je 1+1?;1;2;3;4;b\n;;;;;\n'))) == 1
df = K._nacti_csv(csv(HLAVA + 'Kolik je 1+1?;1;2;3;4;B;\n'))  # středník na konci řádku neposune sloupce
assert (df['OTÁZKA'][0], df['správná odpověď'][0]) == ('Kolik je 1+1?', 'B')
for vadny in (HLAVA.replace(';', ',') + 'Kolik je 1+1?,1,2,3,4,B\n',  # čárky místo středníků
              HLAVA + 'Kolik je 1+1?;1;2;3;4;B)\n'):                    # odpověď, která se nikdy netrefí
    try:
        K._nacti_csv(csv(vadny))
        raise AssertionError(f'vadný CSV prošel: {vadny!r}')
    except ValueError:
        pass
assert K.get_max_questions(csv(HLAVA + '"Otázka na\ndva řádky";1;2;3;4;B\nDruhá;1;2;3;4;A\n')) == 2

# Jméno hosta: běžná jména projdou, vzorec ani cesta ne.
for ok in ('Jana', 'Nováková-Svobodová', "O'Neil", 'Ondřej Jr.'):
    assert K._JMENO_HOSTA.fullmatch(ok), ok
for zle in ('', ' ', '=1+1', '+420', '@SUM(A1)', '-1', 'Jana/Nováková', '=HYPERLINK("x")'):
    assert not K._JMENO_HOSTA.fullmatch(zle), zle

# Barva historie: úspěšnost proti uloženému prahu; starý výsledek bez prahu bere dnešní práh.
assert K._splnil({'uspesnost': '80.00%', 'min_procento': 80})
assert not K._splnil({'uspesnost': '79.99%', 'min_procento': 80})
K.config[K.config['aktivni_skupina']]['min_procento_uspesnosti'] = 90
assert not K._splnil({'uspesnost': '85.00%', 'min_procento': None})


def zaznam(i, jmeno='Student'):
    ted = time.time()
    return {'klic': f'u{i}', 'jmeno': jmeno, 'user_id': i, 'typ': 'oz', 'host_krestni': None, 'host_prijmeni': None,
            'pristup_token': None, 'otazky': [{}], 'aktualni_index': 1, 'body': 1, 'historie_odpovedi': [],
            'vybrana_odpoved': None, 'zacatek_ts': ted - 60, 'konec_ts': ted + 600, 'min_procento': 80}


# Záloha výsledku vznikne i pro jméno s „/“ (dřív tiše žádná).
z = zaznam(0, 'Jana/Nováková')
K.ROZPRACOVANE[z['klic']] = z
_, v = K._uzavri_test(z['klic'])
assert K._zapis_vysledek(z, v) is True
assert any(f.startswith('Vysledek_Jana_Nováková_') for f in os.listdir('Vysledky_Web')), os.listdir('Vysledky_Web')

# Live Monitor drží jen posledních 100 dokončených testů.
for i in range(1, 151):
    K.ROZPRACOVANE[f'u{i}'] = zaznam(i)
    K._uzavri_test(f'u{i}')
assert len(K.dokoncene_testy) == 100

print('test_kviz: OK')

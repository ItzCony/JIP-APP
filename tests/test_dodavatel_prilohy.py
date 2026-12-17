"""Samokontrola Nový dodavatel – přílohy základní smlouvy a dokumenty ostatních smluv, bez DB.
Spuštění z kořene repa: .venv/bin/python tests/test_dodavatel_prilohy.py"""
import io
import os
import re
import sys
import zipfile

from lxml import etree

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_dodavatel as M  # noqa: E402

assert len(M.NABIDKA) == 9 and len(M.DOKUMENTY) == 11 and not set(M.NABIDKA) & set(M.DOKUMENTY)
for typ in M.NABIDKA:
    klice = [k for k, _, _ in M.POLE_SMLOUVY[typ]]
    assert len(klice) == len(set(klice)), typ
    data = {k: f'<{k}>' for k in klice}
    dokument = zipfile.ZipFile(io.BytesIO(M.smlouva_docx(typ, data))).read('word/document.xml')
    # Vyměněná šablona s jiným počtem polí by hodnoty tiše posunula.
    assert dokument.count(b'FORMTEXT') == len(M.MAPA_WORD[typ]), typ
    text = ''.join(t.text or '' for t in etree.fromstring(dokument).iter(M._W + 't'))
    chybi = [k for k, _, _ in M.POLE_PRILOH[typ] + M._PODPIS[-2:] if data[k] not in text]
    assert not chybi, (typ, chybi)
    assert 'doplnit' not in text, typ
    # Hodnoty sedí u svého textu, ne o pole vedle.
    vzory = ([r'<sleva7_procent>% při ročním obratu nad: <sleva7_obrat>Kč,- \(<sleva7_zavorka>\)',
              r'období roku <slevy_rok> ', r'v\sroce <predpoklad_rok> .* ve výši <predpoklad_obrat> Kč']
             if typ == 'priloha4' else
             [r'dne <smlouva_dne> ', r'Příloze č\. 4 ze dne <priloha4_dne>',
              r'\(gastro\) o celkovém počtu <letak1_oken> oken', r'CC 7denní leták o celkovém počtu <letak6_oken>',
              r'oken x 8400 Kč, ve výši <letak7_celkem>', r'činit <mkt_procent> % .* roce <mkt_rok>\.'])
    vzory += [r'Obchodní firma: <firma>', r'IČ: <ico>', r'vedeném u <soud> soudu v\s<soud_mesto>', r'Zástupce: <podpis_jmeno>', r'Funkce: <podpis_funkce>']
    if typ.startswith('prilohaA'):
        vzory.append(r'Dodatku č\. <dodatek>')
    for v in vzory:
        assert re.search(v, text), (typ, v)
    assert ('Odhad nákladů' in text) == ('zvts' in typ), typ
    if typ != 'priloha4':
        assert bool(re.search(r'kalendářním roce překročit 3\s%', text)) == ('3mkt' in typ), typ
    nahled = M.nahled_html(typ, data)
    assert '⟦' not in nahled and '&lt;podpis_funkce&gt;' in nahled, typ

# --- Dokumenty ostatních smluv: hodnota u svého textu.
VZORY = {
    'obaly_potraviny': [r'osoba<firma>\s*IČO:\s*<ico>DIČ:\s*<dic>', r'číslem\s*EK-<ekokom>.*číslem\s*EK-<ekokom>',
                        r'JIP východočeská, a\.s\. a WINE LIFE a\.s\.byl společností <firma>\s*na základě',
                        r'producentem je společnost <firma> a tato', r'Společnost\s*<firma>\s*si je', r'Za společnost\s*<firma>'],
    'ekokom': [r'podnikání\)\s*<sidlo>', r'EK-<ekokom>'],
    'ppwr_obecne': [r'IČO:\s*<ico>', r'podnikání\)\s*<sidlo>'],
    'eso_bez': [r'vedeném <soud> soudem v <soud_mesto>, oddíl <oddil>, vložka <vlozka>', r'řízení: <email>',
                r'spojení: <banka>', r'účtu: <ucet>', r'<okna_dny> oken v\srámci', r'smlouvy\):\s*<cerpano_letaky> oken'],
    'msc_jednoducha': [r'Country: <stat>', r'SWIFT: <swift>', r'document is <splatnost> \(in words: <splatnost_slovy>\)',
                       r'at least <prevzeti> calendar', r'within <dodani> calendar', r'at least <spotreba> of their',
                       r'delivery shall be: <mista>', r'subsequent\s+<garance> \(', r'sanction is <vypoved> \('],
    'msc_unibrands': [r'Buyer at <prevzeti_misto> \(address\)', r'from <hodina_od> to <hodina_do> ',
                      r'document is <splatnost> \(', r'At least <zdrazeni> \(', r'at least <prevzeti> from the order',
                      r'Goods within <prevzeti_zaloha>, or deliver them within <dodani_zaloha>', r'EX WORKS to <exw> \(address\)',
                      r'Supplier:\s*<firma>\s*<sidlo>\s*<stat>', r'Attn\.: <kontakt>'],
    'edi': [r'vedeném u <soud> soudu v\s<soud_mesto>', r'GLN:\s*<gln>', r'pozici \[<kontakt_pozice>\]', r'telefon:\s*<telefon>',
            r'zastoupena:\s*<podpis_jmeno>'],
    'plus_jip': [r'vedeném <soud> soudem v <soud_mesto>, spisová značka <oddil> <vlozka>, zastoupená: <zastoupena>',
                 r'minimálně <zdrazeni> kalendářních', r'odmítnout do <odmitnuti> hodin', r'maximálně <spotreba>\s%',
                 r'do <vady> hodin od jejich', r'vyjádřit do <reklamace> kal', r'růstovou provizi ve výši <provize_rust>\s%',
                 r'zvýšila o <rust>\s%', r'odměnu ve výši <okno_kc> Kč/1', r'výrobků <okna_vyrobku> kusů', r'hradit <podpora_procent>\s%',
                 r'na adresu <ceny_email>\. Sjednáním', r'výši <pokuta_letak> Kč/položka', r'oznámení a\sdo <neletak_dnu> pracovních',
                 r'až <pokuta_rozsah_dalsi>\s% z\shodnoty nedodaného Zboží bez DPH za každých', r'výši <pokuta_ean> Kč/položka',
                 r'Jméno: Jan Plšek', r'Jméno: <podpis_jmeno>'],
}
VZORY |= {'obaly_nepotraviny': VZORY['obaly_potraviny'], 'ppwr_privatky': VZORY['ppwr_obecne'], 'eso_zvts': VZORY['eso_bez']}


def _text(typ, data):
    dokument = zipfile.ZipFile(io.BytesIO(M.smlouva_docx(typ, data))).read('word/document.xml')
    assert dokument.count(b'FORMTEXT') == len(M._mapa(typ, data)[0]), typ
    return ''.join(t.text or '' for t in etree.fromstring(dokument).iter(M._W + 't')).replace('\xa0', ' ')


for typ in M.DOKUMENTY:
    assert len(typ) <= 20      # sloupec druh VARCHAR(20)
    klice = [k for k, _, _ in M.POLE_SMLOUVY[typ]]
    # každé pole formuláře má místo v živém náhledu (sortiment se překresluje celý)
    assert all(M.klic_nahledu(typ, k) in M.MAPA_WORD[typ] for k in klice if k != 'sortiment'), typ
    assert len(klice) == len(set(klice)), typ
    data = {k: f'<{k}>' for k in klice} | {'ulice': '<sidlo>', 'psc': '', 'mesto': ''}
    data.pop('sortiment', None)
    text = _text(typ, data)
    chybi = [k for k, _, _ in M.POLE_PRILOH[typ] if k in data and data[k] not in text]
    assert not chybi and 'doplnit' not in text, (typ, chybi)
    for v in VZORY[typ]:
        assert re.search(v, text), (typ, v)
    assert '⟦' not in M.nahled_html(typ, data), typ
    assert set(M.VYCHOZI.get(typ, {})) <= set(klice), typ

assert [k for k, _, _ in M.POLE_SMLOUVY['ppwr_obecne']] == ['firma', 'ulice', 'psc', 'mesto', 'ico', 'dic']
assert all(M.klic_nahledu('zakladni', k) == 'sidlo' for k in ('ulice', 'psc', 'mesto'))
assert M.klic_nahledu('plus_jip', 'soud') == 'rejstrik' and M.klic_nahledu('edi', 'soud') == 'soud_2p'
assert M.prevzate_ze_smlouvy('edi', {'firma': 'A'})['smlouva'] == 'mimořádná'
assert set(M.NAZVY) == set(M.DRUHY)

# --- Sortiment z Excelu: prázdná první buňka, víc řádků než šablona, středníky.
for typ, radku in M.RADKU_SORTIMENTU.items():
    data = {'sortiment': '\n'.join(['\tK0\tMáslo\tano'] + [f'Z{i};K{i};Výrobek {i};ne' for i in range(1, radku + 5)])}
    text, nahled = re.sub(r'\s+(?=[ZK]\d|Máslo|Výrobek|ano|ne)', '', _text(typ, data)), M.nahled_html(typ, data)
    assert f'Z{radku + 4}K{radku + 4}Výrobek {radku + 4}ne' in text and 'K0Másloano' in text, typ
    assert f'Výrobek {radku + 4}<' in nahled and '⟦' not in nahled, typ

assert M.hodnota_nahledu('soud_2p', {'soud': 'Krajským'}) == 'Krajského'
assert M.hodnota_nahledu('soud_2p', {'soud': 'Městského'}) == 'Městského'

# --- Historie: přílohy jako čitelný text, beze změny žádný záznam.
p = {'druh': 'zakladni', 'stav': 'rozpracovano', 'data': {'firma': 'A'}, 'podepsano_nazev': None}
nove = {'firma': 'A', 'prilohy': [{'typ': 'priloha4', 'data': {'sleva1_procent': '5', 'sleva1_obrat': ''}}]}
assert M._zmeny_pro_historii(p, {'data': nove}) == [
    ('Další přílohy', None, 'Příloha č. 4 – množstevní slevy a bonusy: 1. sleva – procent = 5')]
assert M._zmeny_pro_historii(p, {'data': {'firma': 'A', 'prilohy': []}}) == []
assert M._zmeny_pro_historii(p | {'data': nove}, {'data': nove}) == []

# --- Formulář jde založit i bez podepsané smlouvy; stav se bere od smlouvy, v každé fázi schvalování.
r = {'druh': 'formular', 'stav': 'ke_schvaleni', 'data': '{}', 'podepsano': None}
assert M.stav_podpisu(M._radek(r | {'smlouva_podepsano': None})) == 'Formulář bez smlouvy'
assert M.stav_podpisu(M._radek(r | {'smlouva_podepsano': 'x.pdf'})) == 'Formulář se smlouvou'
assert M.stav_podpisu(M._radek(r | {'druh': 'zakladni', 'stav': 'schvaleno'})) == 'Chybí podepsaná smlouva'

# --- Právo „Podepsané smlouvy": do modulu pustí, správcem nedělá; klíče sedí s katalogem práv.
assert M.ma_pristup([M.PRAVO_PODPISY]) and not M.je_spravce([M.PRAVO_PODPISY]) and not M.ma_pristup([M.PRAVO_PRIJEMCE])
katalog = open(os.path.join(os.path.dirname(M.__file__), 'intranet_prava.py'), encoding='utf-8').read()
for pravo in (M.PRAVO_CTENAR, M.PRAVO_NAKUPCI, M.PRAVO_SPRAVCE, M.PRAVO_PRIJEMCE, M.PRAVO_PODPISY):
    assert f"'{pravo}':" in katalog, pravo

# --- Živý náhled příloh: pole přílohy má v náhledu místo a nekryje se s polem smlouvy.
for typ in M.NABIDKA:
    klice = {k for k, _, _ in M.POLE_PRILOH[typ]}
    assert klice <= set(M.MAPA_WORD[typ]) and not klice & {k for k, _, _ in M.POLE_SMLOUVY['zakladni']}, typ

# --- „Stáhnout vše": každý dokument zvlášť, údaje dodavatele i v přílohách, stejná příloha dvakrát se nepřepíše.
def _pdf(docx):     # místo převodu LibreOffice jen nalezené hodnoty
    text = zipfile.ZipFile(io.BytesIO(docx)).read('word/document.xml').decode()
    return ' '.join(x for x in ('ACME', 'U999', 'S777', 'S888', 'L555') if x in text).encode()


puvodni, M._docx_na_pdf = M._docx_na_pdf, _pdf
data = {'firma': 'ACME', 'prilohy': [{'typ': 'prilohaA_bez', 'data': {'letak1_oken': 'L555'}},
                                     {'typ': 'priloha4', 'data': {'sleva1_procent': 'S777'}},
                                     {'typ': 'priloha4', 'data': {'sleva1_procent': 'S888'}}]}
p4 = M.PRILOHY['priloha4']
for d, p3, cekam in ((data, {'ucet': 'U999'}, {
        'Rámcová smlouva – základní.pdf': b'ACME',
        'Příloha č. 3 – kontaktní údaje prodávajícího.pdf': b'ACME U999',
        f'{p4}.pdf': b'ACME S777', f'{p4} (2).pdf': b'ACME S888',
        f'{M.PRILOHY["prilohaA_bez"]}.pdf': b'ACME L555'}),
        ({'firma': 'ACME'}, None, {'Rámcová smlouva – základní.pdf': b'ACME'})):
    z = zipfile.ZipFile(io.BytesIO(M.smlouva_vse_zip('zakladni', d, p3)))
    assert {n: z.read(n) for n in z.namelist()} == cekam, z.namelist()
assert not any(set(n) & set('\\/:*?"<>|') for n in M.PRILOHY.values())     # názvy souborů ve Windows
M._docx_na_pdf = puvodni

print('OK')

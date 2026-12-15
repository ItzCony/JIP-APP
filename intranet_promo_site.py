"""Prodejní aktivity – sítě: evidence promo akcí odběratelských sítí a jejich přefakturace.

Dvě dlaždice:
- Přehled akcí — zadávací datová sada, dva listy jako soubor „Promo akce_evidence_sítě…_zadávání“:
  „Akce“ (s číslem akce) a „Kompenzace ostatní“ (bez čísla akce). Office vkládá formulářem nebo
  importem Excelu ve formátu „vzor formulář akce“ a upravuje; analytik po skončení akce importuje
  vypočtenou částku ke kompenzaci (akce = číslo akce, ostatní = měsíc + odběratel + dodavatel).
- Fakturace — zápis_{rok} / zápis_OST._{rok} jsou součty Přehledu akcí za měsíc + odběratele +
  dodavatele, zápis_mimořádné_{rok} jsou ruční řádky; účetní k nim píše Č.OOD a poznámku.
  Rozpad pobočky = kontingenční tabulka nad importovanými daty (list „data“ přefakturačního souboru).

Každá změna jde do logu řádku (👁 očičko) i do audit logu portálu. Očičko ve Fakturaci svítí,
když od posledního otevření historie řádek (nebo jeho položky v Přehledu akcí) změnil někdo jiný.
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import io
import json
import re
import unicodedata
import uuid
from collections import defaultdict
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from nicegui import app, background_tasks, ui

import intranet_data
import intranet_logger

_LOG = 'Prodejní aktivity – sítě'

PRAVO_OFFICE, PRAVO_ANALYTIK, PRAVO_UCETNI, PRAVO_ADMIN = (
    'promo_site_office', 'promo_site_analytik', 'promo_site_ucetni', 'promo_site_admin')
PRAVA = (PRAVO_OFFICE, PRAVO_ANALYTIK, PRAVO_UCETNI, PRAVO_ADMIN)

LISTY = {'akce': 'Akce', 'ostatni': 'Kompenzace ostatní'}
LIST_DRUH = {'akce': 'zapis', 'ostatni': 'ost'}            # list Přehledu akcí → záložka Fakturace
DRUHY = {'zapis': 'zápis_{rok}', 'ost': 'zápis_OST._{rok}', 'mim': 'zápis_mimořádné_{rok}'}

# Přehled akcí: pole → popisek (pořadí = pořadí sloupců); délky textů = VARCHAR v DB.
POLE = {
    'mesic': 'Měsíc',
    'cislo_akce': 'Číslo akce',
    'odberatel': 'Název odběratele',
    'dodavatel': 'Dodavatel',
    'kod': 'Kód zboží',
    'nazev': 'Název zboží',
    'termin_od': 'Termín trvání od',
    'termin_do': 'Termín trvání do',
    'kc_mj': 'Zpětná kompenzace v Kč/MJ',
    'vypoctena': 'Vypočtená částka ke kompenzaci',
    'email': 'e-mail pro odeslání akce',
}
_DELKY = {'cislo_akce': 50, 'odberatel': 120, 'dodavatel': 120, 'kod': 50, 'nazev': 255, 'email': 500,
          'cislo_ood': 100, 'poznamka': 1000}
POLE_FAKT = {
    'mesic': 'Měsíc',
    'odberatel': 'Název odběratele',
    'dodavatel': 'Dodavatel',
    'kompenzace': 'Vypočtená částka ke kompenzaci',
    'cislo_ood': 'Č.OOD',
    'poznamka': 'Poznámka',
}
_POLE_SKUPINY = ('mesic', 'odberatel', 'dodavatel')   # v zápisech dané skupinou, needitují se

_MAX_CASTKA = Decimal('1e12')


# =========================================================
# PRÁVA
# =========================================================
def role(prava) -> dict:
    p = set(prava or ())
    admin = 'vse' in p or PRAVO_ADMIN in p
    return {
        'admin': admin,
        'office': admin or PRAVO_OFFICE in p,         # vkládá a upravuje akce
        'analytik': admin or PRAVO_ANALYTIK in p,     # import kompenzace a rozpadu
        'ucetni': admin or PRAVO_UCETNI in p,         # Č.OOD, poznámka, mimořádné
        'vidi_akce': admin or bool(p & {PRAVO_OFFICE, PRAVO_ANALYTIK}),
        'vidi_fakt': admin or bool(p & set(PRAVA)),
    }


def ma_pristup(prava) -> bool:
    return role(prava)['vidi_fakt']


# =========================================================
# PŘEVODY HODNOT (čisté funkce — testy)
# =========================================================
def _bez_diakritiky(s: str) -> str:
    return ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))


def _norm_hlavicka(v) -> str:
    return re.sub(r'[^a-z0-9]', '', _bez_diakritiky(str(v or '')).lower())


def _text(v, delka: int) -> str:
    if v is None:
        return ''
    if isinstance(v, float) and v.is_integer():
        v = int(v)                                   # kód z Excelu jako číslo: 2215101.0
    return ' '.join(str(v).split())[:delka]


def _cislo(v) -> Decimal | None:
    """„1 234,56 Kč“, 1234.56, Decimal → Decimal; prázdno → None; nesmysl → ValueError."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError(f'„{v}“ není číslo')
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
    else:
        t = str(v).replace('\xa0', '').replace(' ', '').replace('Kč', '').replace('kč', '').strip()
        if not t:
            return None
        if ',' in t:                                 # český zápis: tečky jsou tisíce
            t = t.replace('.', '').replace(',', '.')
        try:
            d = Decimal(t)
        except InvalidOperation:
            raise ValueError(f'„{v}“ není číslo') from None
    if not d.is_finite() or abs(d) >= _MAX_CASTKA:
        raise ValueError(f'„{v}“ není rozumné číslo')
    return d


def _castka(v, mista: int = 2) -> Decimal | None:
    d = _cislo(v)
    return None if d is None else d.quantize(Decimal(1).scaleb(-mista), ROUND_HALF_UP)


def _datum(v) -> datetime.date | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    t = str(v).strip().replace(' ', '')
    for f in ('%d.%m.%Y', '%Y-%m-%d', '%d/%m/%Y', '%d.%m.%y', '%Y-%m-%dT%H:%M:%S'):
        try:
            return datetime.datetime.strptime(t, f).date()
        except ValueError:
            pass
    raise ValueError(f'„{v}“ není datum (např. 31.1.2026)')


def _mesic(v) -> int | None:
    if isinstance(v, (datetime.date, datetime.datetime)):   # buňka naformátovaná jako datum
        return v.month
    d = _cislo(v)
    if d is None:
        return None
    if d != d.to_integral_value() or not 1 <= d <= 12:
        raise ValueError('měsíc musí být číslo 1–12')
    return int(d)


_PREVOD = {
    'mesic': _mesic,
    'termin_od': _datum,
    'termin_do': _datum,
    'kc_mj': lambda v: _castka(v, 4),
    'vypoctena': _castka,
    'kompenzace': _castka,
}


def preved(pole: str, v):
    """Hodnota pole z Excelu / formuláře / buňky gridu → hodnota pro DB (ValueError = neplatná)."""
    if pole in _PREVOD:
        return _PREVOD[pole](v)
    return _text(v, _DELKY[pole])


def _kod_klic(kod) -> str:
    """Kód pro párování: bez mezer a úvodních nul (Excel z „02215101“ udělá 2215101)."""
    return (_text(kod, 50).replace(' ', '').lstrip('0') or '0').casefold()


def klic_skupiny(rok, druh, mesic, odberatel, dodavatel) -> str:
    """Řádek zápisu ve Fakturaci = rok + záložka + měsíc + odběratel + dodavatel (bez ohledu na velikost)."""
    s = '|'.join(str(x) for x in (rok, druh, mesic, ' '.join(str(odberatel).split()).casefold(),
                                    ' '.join(str(dodavatel).split()).casefold()))
    return hashlib.sha1(s.encode()).hexdigest()


def _povinna(seznam: str) -> list[str]:
    return [k for k in POLE if k != 'vypoctena' and (seznam == 'akce' or k != 'cislo_akce')]


def priprav_radek(surovy: dict, seznam: str) -> tuple[dict, list[str]]:
    """Surové hodnoty jedné položky → (hodnoty pro DB, chyby). Povinné je vše kromě vypočtené částky."""
    r, chyby = {'list': seznam}, []
    for k in POLE:
        if k == 'cislo_akce' and seznam != 'akce':
            r[k] = ''
            continue
        try:
            r[k] = preved(k, surovy.get(k))
        except ValueError as e:
            chyby.append(f'{POLE[k]}: {e}')
            r[k] = None
    spatne = {c.split(':')[0] for c in chyby}
    for k in _povinna(seznam):
        if r[k] in (None, '') and POLE[k] not in spatne:
            chyby.append(f'{POLE[k]}: chybí')
    if r.get('termin_od') and r.get('termin_do') and r['termin_od'] > r['termin_do']:
        chyby.append('Termín trvání od je po termínu do')
    if r.get('email') and '@' not in r['email']:
        chyby.append('e-mail pro odeslání akce: chybí @')
    return r, chyby


def _zobraz(v) -> str:
    """Hodnota do logu / historie."""
    if v is None or v == '':
        return ''
    if isinstance(v, datetime.date):
        return f'{v.day}.{v.month}.{v.year}'
    if isinstance(v, Decimal):
        t = f'{v:,.4f}'.rstrip('0').rstrip('.') if v != v.quantize(Decimal('0.01')) else f'{v:,.2f}'
        return t.replace(',', ' ').replace('.', ',')
    return str(v)


def popis_polozky(r: dict) -> str:
    akce = f"akce {r['cislo_akce']}, " if r.get('cislo_akce') else ''
    return f"{akce}{r['mesic']}. měsíc, {r['odberatel']} / {r['dodavatel']}, {r['kod']} {r['nazev']}"


# =========================================================
# EXCEL — ČTENÍ (čisté funkce nad bytes)
# =========================================================
# (začátek normalizované hlavičky jako regex, pole); „Termín trvání akce od“ i „Termín trvání od“
_HLAVICKY_VZOR = (('mesic', 'mesic'), ('cisloakce', 'cislo_akce'), ('nazevodberatele', 'odberatel'),
                  ('dodavatel', 'dodavatel'), ('kodzbozi', 'kod'), ('nazevzbozi', 'nazev'),
                  ('termintrvani(akce)?od', 'termin_od'), ('termintrvani(akce)?do', 'termin_do'),
                  ('zpetnakompenzace', 'kc_mj'), ('vypoctenacastka', 'vypoctena'), ('email', 'email'))
_HLAVICKY_ROZPAD = (('mesic', 'mesic'), ('akce', 'akce'), ('zakaznik', 'zakaznik'), ('nazevodberatele', 'zakaznik'),
                    ('dodavatel', 'dodavatel'), ('pobocka', 'pobocka'), ('kompenzace', 'kompenzace'))


def _mapuj(hlavicka, vzory) -> dict:
    """Řádek hlavičky → {pole: index sloupce}; první výskyt vyhrává, stačí začátek názvu."""
    mapa = {}
    for i, h in enumerate(hlavicka or ()):
        n = _norm_hlavicka(h)
        for pref, k in vzory:
            if k not in mapa and re.match(pref, n):
                mapa[k] = i
                break
    return mapa


def _prazdne(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _sesit(obsah: bytes):
    import openpyxl
    try:
        return openpyxl.load_workbook(io.BytesIO(obsah), read_only=True, data_only=True)
    except Exception:
        raise ValueError('Soubor nejde otevřít jako Excel (.xlsx).') from None


def nacti_vzor(obsah: bytes, s_vypoctenou: bool = False) -> tuple[list[dict], list[str]]:
    """Excel ve formátu „vzor formulář akce“ (nebo zadávací soubor) → (položky, chyby).

    List se sloupcem „Číslo akce“ jde do Akcí, list bez něj do Kompenzace ostatní; listy bez
    sloupců vzoru se přeskočí. Vypočtená částka se bere jen s_vypoctenou (admin)."""
    wb = _sesit(obsah)
    radky, chyby = [], []
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            mapa = _mapuj(next(it, None), _HLAVICKY_VZOR)
            if not {'odberatel', 'dodavatel', 'kod'} <= mapa.keys():
                continue
            seznam = 'akce' if 'cislo_akce' in mapa else 'ostatni'
            if not s_vypoctenou:
                mapa.pop('vypoctena', None)
            for i, hodnoty in enumerate(it, start=2):
                surovy = {k: hodnoty[c] if c < len(hodnoty) else None for k, c in mapa.items()}
                if all(_prazdne(v) for v in surovy.values()):
                    continue
                r, ch = priprav_radek(surovy, seznam)
                if ch:
                    chyby.append(f'List {ws.title}, řádek {i}: ' + '; '.join(ch))
                else:
                    radky.append(r)
    finally:
        wb.close()
    if not radky and not chyby:
        chyby.append('V souboru není list se sloupci vzoru (Název odběratele, Dodavatel, Kód zboží…) '
                     'nebo je prázdný.')
    return radky, chyby


def nacti_polozky_formulare(text: str) -> list[tuple[int, dict]]:
    """Vkládací pole: řádek = „Kód zboží ⇥ Název zboží ⇥ Kč/MJ“ (vložené z Excelu, nebo oddělené ;)."""
    vysledek = []
    for i, radek in enumerate((text or '').splitlines(), 1):
        if not radek.strip():
            continue
        casti = [c.strip() for c in (radek.split('\t') if '\t' in radek else radek.split(';'))]
        while casti and not casti[-1]:
            casti.pop()
        kod = casti[0] if casti else ''
        kc = casti[-1] if len(casti) >= 3 else ''
        nazev = ' '.join(casti[1:-1]) if len(casti) >= 3 else (casti[1] if len(casti) == 2 else '')
        vysledek.append((i, {'kod': kod, 'nazev': nazev, 'kc_mj': kc}))
    return vysledek


def nacti_kompenzaci(text: str) -> tuple[list[tuple[str, Decimal]], list[str]]:
    """Vložené „Kód ⇥ Částka“ → [(kód, částka)], chyby. Nečíselný první řádek = hlavička."""
    polozky, chyby = [], []
    for i, radek in enumerate((text or '').splitlines(), 1):
        casti = [c.strip() for c in re.split(r'[\t;]', radek) if c.strip()]
        if not casti:
            continue
        if len(casti) < 2:
            chyby.append(f'Řádek {i}: čekám kód a částku')
            continue
        try:
            castka = _castka(casti[-1])
        except ValueError as e:
            if i == 1:
                continue
            chyby.append(f'Řádek {i}: {e}')
            continue
        polozky.append((casti[0], castka))
    if not polozky and not chyby:
        chyby.append('Nejsou vložené žádné kódy s částkou.')
    return polozky, chyby


def kompenzace_z_xlsx(obsah: bytes) -> str:
    """První list Excelu → text „kód ⇥ částka“ do vkládacího pole (sloupce podle hlavičky, jinak A a B)."""
    wb = _sesit(obsah)
    try:
        radky = list(wb.worksheets[0].iter_rows(values_only=True))
    finally:
        wb.close()
    ik, ic, start = 0, 1, 0
    if radky:
        hl = [_norm_hlavicka(h) for h in radky[0]]
        kod = next((i for i, h in enumerate(hl) if h.startswith('kod')), None)
        castka = next((i for slovo in ('vypoct', 'castka', 'kompenz')
                       for i, h in enumerate(hl) if slovo in h), None)
        if kod is not None and castka is not None:
            ik, ic, start = kod, castka, 1
    out = []
    for r in radky[start:]:
        if len(r) > max(ik, ic) and not _prazdne(r[ik]) and not _prazdne(r[ic]):
            out.append(f'{_text(r[ik], 50)}\t{r[ic]}')
    return '\n'.join(out)


def sparuj_kompenzaci(polozky_akce: list[dict], vlozene) -> tuple[list[tuple[dict, Decimal]], list[str]]:
    """Kódy z importu → položky vybrané akce. Chyba, když kód v akci není, je tam víckrát nebo 2× v importu."""
    podle_kodu = defaultdict(list)
    for r in polozky_akce:
        podle_kodu[_kod_klic(r['kod'])].append(r)
    zmeny, chyby, videne = [], [], set()
    for kod, castka in vlozene:
        k = _kod_klic(kod)
        cil = podle_kodu.get(k, [])
        if k in videne:
            chyby.append(f'Kód {kod} je v importu vícekrát')
        elif not cil:
            chyby.append(f'Kód {kod} ve vybrané akci není')
        elif len(cil) > 1:
            chyby.append(f'Kód {kod} je ve vybrané akci {len(cil)}× – doplňte ho ručně')
        else:
            zmeny.append((cil[0], castka))
        videne.add(k)
    return zmeny, chyby


def nacti_rozpad_xlsx(obsah: bytes) -> tuple[list[dict], list[str]]:
    """List se sloupci MĚSÍC, AKCE, ZÁKAZNÍK, DODAVATEL, POBOČKA, KOMPENZACE → (řádky, chyby)."""
    wb = _sesit(obsah)
    radky, chyby, nalezeno = [], [], False
    try:
        for ws in wb.worksheets:
            it = ws.iter_rows(values_only=True)
            mapa, cislo = {}, 0
            for cislo, hl in enumerate(it, start=1):          # hlavička v prvních 5 řádcích
                mapa = _mapuj(hl, _HLAVICKY_ROZPAD)
                if {'mesic', 'zakaznik', 'dodavatel', 'pobocka', 'kompenzace'} <= mapa.keys() or cislo >= 5:
                    break
            if not {'mesic', 'zakaznik', 'dodavatel', 'pobocka', 'kompenzace'} <= mapa.keys():
                continue
            nalezeno = True
            for i, h in enumerate(it, start=cislo + 1):
                s = {k: h[c] if c < len(h) else None for k, c in mapa.items()}
                if all(_prazdne(v) for v in s.values()):
                    continue
                try:
                    kompenzace = _castka(s['kompenzace'])
                    mesic = _mesic(s['mesic'])
                except ValueError as e:
                    chyby.append(f'List {ws.title}, řádek {i}: {e}')
                    continue
                if kompenzace is None:
                    continue                                    # pobočka bez částky
                r = {'mesic': mesic, 'akce': _text(s.get('akce'), 50), 'zakaznik': _text(s['zakaznik'], 120),
                     'dodavatel': _text(s['dodavatel'], 120), 'pobocka': _text(s['pobocka'], 120),
                     'kompenzace': kompenzace}
                chybi = [n for k, n in (('mesic', 'měsíc'), ('zakaznik', 'zákazník'), ('dodavatel', 'dodavatel'),
                                        ('pobocka', 'pobočka')) if not r[k]]
                if chybi:
                    chyby.append(f'List {ws.title}, řádek {i}: chybí {", ".join(chybi)}')
                else:
                    radky.append(r)
            break                                               # stačí první list s daty
    finally:
        wb.close()
    if not nalezeno:
        chyby.append('V souboru není list se sloupci MĚSÍC, AKCE, ZÁKAZNÍK, DODAVATEL, POBOČKA, KOMPENZACE.')
    return radky, chyby


# =========================================================
# FAKTURACE — SKLÁDÁNÍ ŘÁDKŮ (čisté funkce)
# =========================================================
def skupiny(akce: list[dict], rok: int, seznam: str) -> dict:
    """Položky jednoho listu Přehledu → {klíč: {mesic, odberatel, dodavatel, soucet, ids}}."""
    druh = LIST_DRUH[seznam]
    out = {}
    for r in akce:
        if r['list'] != seznam:
            continue
        k = klic_skupiny(rok, druh, r['mesic'], r['odberatel'], r['dodavatel'])
        g = out.setdefault(k, {'mesic': r['mesic'], 'odberatel': r['odberatel'], 'dodavatel': r['dodavatel'],
                               'soucet': None, 'ids': []})
        g['ids'].append(r['id'])
        if r['vypoctena'] is not None:
            g['soucet'] = (g['soucet'] or Decimal(0)) + r['vypoctena']
    return out


def radky_fakturace(akce: list[dict], fakturace: list[dict], rok: int, druh: str) -> list[dict]:
    """Řádky záložky Fakturace. Zápisy = skupiny z Přehledu + uložené řádky, které už skupinu nemají,
    ale nesou zápis účetní (aby nezmizely). Mimořádné = jen uložené řádky."""
    zaznamy = {f['klic']: f for f in fakturace if f['druh'] == druh}
    out = []
    if druh == 'mim':
        for f in zaznamy.values():
            out.append({'klic': f['klic'], 'fid': f['id'], 'ids': [], 'soucet': None, 'mesic': f['mesic'],
                        'odberatel': f['odberatel'], 'dodavatel': f['dodavatel'], 'kompenzace': f['kompenzace'],
                        'auto': False, 'cislo_ood': f['cislo_ood'], 'poznamka': f['poznamka']})
        return sorted(out, key=lambda r: (r['mesic'] or 99, r['fid']))
    seznam = next(s for s, d in LIST_DRUH.items() if d == druh)
    sk = skupiny(akce, rok, seznam)
    for k in sk.keys() | {k for k, f in zaznamy.items()
                          if f['kompenzace'] is not None or f['cislo_ood'] or f['poznamka']}:
        g, f = sk.get(k), zaznamy.get(k)
        zdroj = g or f
        rucni = f['kompenzace'] if f else None
        out.append({'klic': k, 'fid': f['id'] if f else None, 'ids': g['ids'] if g else [],
                    'soucet': g['soucet'] if g else None, 'mesic': zdroj['mesic'],
                    'odberatel': zdroj['odberatel'], 'dodavatel': zdroj['dodavatel'],
                    'kompenzace': rucni if rucni is not None else (g['soucet'] if g else None),
                    'auto': rucni is None, 'cislo_ood': f['cislo_ood'] if f else '',
                    'poznamka': f['poznamka'] if f else ''})
    return sorted(out, key=lambda r: (r['mesic'] or 99, r['odberatel'].casefold(), r['dodavatel'].casefold()))


def kontingence(data: list[dict]) -> tuple[list[str], list[dict]]:
    """Rozpad pobočky: řádky (měsíc, akce, zákazník, dodavatel) × sloupce pobočky, hodnota = součet kompenzace."""
    pobocky = sorted({r['pobocka'] for r in data})
    radky = {}
    for r in data:
        k = (r['mesic'], r['akce'].casefold(), r['zakaznik'].casefold(), r['dodavatel'].casefold())
        rr = radky.setdefault(k, {'mesic': r['mesic'], 'akce': r['akce'], 'zakaznik': r['zakaznik'],
                                  'dodavatel': r['dodavatel'], 'pobocky': defaultdict(Decimal),
                                  'celkem': Decimal(0)})
        rr['pobocky'][r['pobocka']] += r['kompenzace']
        rr['celkem'] += r['kompenzace']
    return pobocky, sorted(radky.values(), key=lambda x: (x['mesic'], x['zakaznik'].casefold(),
                                                          x['dodavatel'].casefold(), x['akce']))


# =========================================================
# DATABÁZE (blokující — volat přes asyncio.to_thread)
# =========================================================
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS promo_site_akce (
        id INT AUTO_INCREMENT PRIMARY KEY,
        rok SMALLINT NOT NULL,
        list VARCHAR(10) NOT NULL,
        mesic TINYINT NOT NULL,
        cislo_akce VARCHAR(50) NOT NULL DEFAULT '',
        odberatel VARCHAR(120) NOT NULL,
        dodavatel VARCHAR(120) NOT NULL,
        kod VARCHAR(50) NOT NULL,
        nazev VARCHAR(255) NOT NULL,
        termin_od DATE NOT NULL,
        termin_do DATE NOT NULL,
        kc_mj DECIMAL(16,4) NOT NULL,
        vypoctena DECIMAL(15,2) NULL,
        email VARCHAR(500) NOT NULL,
        INDEX idx_rok (rok, list)
    ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS promo_site_fakturace (
        id INT AUTO_INCREMENT PRIMARY KEY,
        klic CHAR(40) NOT NULL,
        rok SMALLINT NOT NULL,
        druh VARCHAR(10) NOT NULL,
        mesic TINYINT NULL,
        odberatel VARCHAR(120) NOT NULL DEFAULT '',
        dodavatel VARCHAR(120) NOT NULL DEFAULT '',
        kompenzace DECIMAL(15,2) NULL,
        cislo_ood VARCHAR(100) NOT NULL DEFAULT '',
        poznamka VARCHAR(1000) NOT NULL DEFAULT '',
        UNIQUE KEY uk_klic (klic),
        INDEX idx_rok (rok, druh)
    ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS promo_site_rozpad (
        id INT AUTO_INCREMENT PRIMARY KEY,
        rok SMALLINT NOT NULL,
        mesic TINYINT NOT NULL,
        akce VARCHAR(50) NOT NULL DEFAULT '',
        zakaznik VARCHAR(120) NOT NULL,
        dodavatel VARCHAR(120) NOT NULL,
        pobocka VARCHAR(120) NOT NULL,
        kompenzace DECIMAL(15,2) NOT NULL,
        INDEX idx_rok (rok, mesic)
    ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS promo_site_log (
        id INT AUTO_INCREMENT PRIMARY KEY,
        objekt CHAR(1) NOT NULL,
        ref_id INT NOT NULL,
        user_id INT NULL,
        kdo VARCHAR(255),
        kam VARCHAR(80) NOT NULL,
        bylo TEXT,
        je TEXT,
        cas DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        INDEX idx_ref (objekt, ref_id)
    ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS promo_site_videno (
        user_id INT NOT NULL,
        klic CHAR(40) NOT NULL,
        log_id INT NOT NULL,
        PRIMARY KEY (user_id, klic)
    ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci""",
)
_DB_HOTOVO = False
_SL_AKCE = 'id, rok, list, ' + ', '.join(POLE)
_SL_FAKT = 'id, klic, rok, druh, ' + ', '.join(POLE_FAKT)


@contextmanager
def _transakce():
    """Kurzor v jedné transakci: commit na konci, rollback při výjimce."""
    conn = intranet_data.get_db_connection()
    if not conn:
        raise RuntimeError('Databáze není dostupná.')
    try:
        cur = conn.cursor(dictionary=True, buffered=True)
        yield cur
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def inicializace_db():
    global _DB_HOTOVO
    if _DB_HOTOVO:
        return
    with _transakce() as cur:
        for prikaz in _SCHEMA:
            cur.execute(prikaz)
    _DB_HOTOVO = True


def _loguj(cur, objekt, ref_id, user_id, kdo, kam, bylo=None, je=None):
    cur.execute('INSERT INTO promo_site_log (objekt, ref_id, user_id, kdo, kam, bylo, je) '
                'VALUES (%s, %s, %s, %s, %s, %s, %s)',
                (objekt, ref_id, user_id, kdo, kam[:80], bylo or None, je or None))


def _zajisti_fakturaci(cur, rok, druh, mesic, odberatel, dodavatel) -> int:
    """Id řádku zápisu pro skupinu; když ještě není, založí ho (prázdný)."""
    cur.execute('INSERT INTO promo_site_fakturace (klic, rok, druh, mesic, odberatel, dodavatel) '
                'VALUES (%s, %s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE id = LAST_INSERT_ID(id)',
                (klic_skupiny(rok, druh, mesic, odberatel, dodavatel), rok, druh, mesic, odberatel, dodavatel))
    return cur.lastrowid


def nacti_roky() -> list[int]:
    with _transakce() as cur:
        cur.execute('SELECT rok FROM promo_site_akce UNION SELECT rok FROM promo_site_fakturace '
                    'UNION SELECT rok FROM promo_site_rozpad')
        return [r['rok'] for r in cur.fetchall()]


def nacti_akce(rok: int) -> list[dict]:
    with _transakce() as cur:
        cur.execute(f'SELECT {_SL_AKCE} FROM promo_site_akce WHERE rok = %s ORDER BY id', (rok,))
        return cur.fetchall()


def nacti_fakturaci(rok: int) -> list[dict]:
    with _transakce() as cur:
        cur.execute(f'SELECT {_SL_FAKT} FROM promo_site_fakturace WHERE rok = %s ORDER BY id', (rok,))
        return cur.fetchall()


def nacti_novinky(rok: int, user_id) -> tuple[dict, dict, dict]:
    """Poslední log od někoho jiného: {id položky: log id}, {id zápisu: log id} + co uživatel viděl {klíč: log id}."""
    with _transakce() as cur:
        cur.execute("SELECT l.ref_id AS id, MAX(l.id) AS m FROM promo_site_log l "
                    "JOIN promo_site_akce a ON a.id = l.ref_id "
                    "WHERE l.objekt = 'a' AND a.rok = %s AND NOT (l.user_id <=> %s) GROUP BY l.ref_id",
                    (rok, user_id))
        akce = {r['id']: r['m'] for r in cur.fetchall()}
        cur.execute("SELECT l.ref_id AS id, MAX(l.id) AS m FROM promo_site_log l "
                    "JOIN promo_site_fakturace f ON f.id = l.ref_id "
                    "WHERE l.objekt = 'f' AND f.rok = %s AND NOT (l.user_id <=> %s) GROUP BY l.ref_id",
                    (rok, user_id))
        fakt = {r['id']: r['m'] for r in cur.fetchall()}
        cur.execute('SELECT klic, log_id FROM promo_site_videno WHERE user_id = %s', (user_id,))
        return akce, fakt, {r['klic']: r['log_id'] for r in cur.fetchall()}


def oznac_videno(user_id, zaznamy: list[tuple[str, int]]):
    if not zaznamy:
        return
    with _transakce() as cur:
        cur.executemany('INSERT INTO promo_site_videno (user_id, klic, log_id) VALUES (%s, %s, %s) '
                        'ON DUPLICATE KEY UPDATE log_id = GREATEST(log_id, VALUES(log_id))',
                        [(user_id, k, m) for k, m in zaznamy])


def _klic_duplicity(r: dict) -> tuple:
    return (r['list'], int(r['mesic']), (r.get('cislo_akce') or '').casefold(), r['odberatel'].casefold(),
            r['dodavatel'].casefold(), _kod_klic(r['kod']), r['termin_od'])


def vloz_akce(rok: int, radky: list[dict], user_id, kdo) -> tuple[int, int]:
    """Vloží připravené položky (priprav_radek). Položku, která v roce už je, přeskočí. → (vloženo, přeskočeno)."""
    sloupce = [k for k in POLE]
    with _transakce() as cur:
        cur.execute('SELECT list, mesic, cislo_akce, odberatel, dodavatel, kod, termin_od '
                    'FROM promo_site_akce WHERE rok = %s', (rok,))
        existuje = {_klic_duplicity(r) for r in cur.fetchall()}
        n = preskoceno = 0
        for r in radky:
            if _klic_duplicity(r) in existuje:
                preskoceno += 1
                continue
            cur.execute(f'INSERT INTO promo_site_akce (rok, list, {", ".join(sloupce)}) '
                        f'VALUES ({", ".join(["%s"] * (len(sloupce) + 2))})',
                        (rok, r['list'], *(r.get(k) for k in sloupce)))
            _loguj(cur, 'a', cur.lastrowid, user_id, kdo, 'Vložena položka', None, popis_polozky(r))
            n += 1
        return n, preskoceno


def zmen_akci(aid: int, pole: str, hodnota, user_id, kdo) -> tuple[dict, bool]:
    """Zapíše jedno pole položky + log. → (aktuální řádek, změněno). LookupError = smazáno, ValueError = neplatné."""
    if pole not in POLE:
        raise ValueError('Neznámý sloupec.')
    with _transakce() as cur:
        cur.execute(f'SELECT {_SL_AKCE} FROM promo_site_akce WHERE id = %s FOR UPDATE', (aid,))
        r = cur.fetchone()
        if r is None:
            raise LookupError('Položku mezitím někdo smazal.')
        if pole == 'cislo_akce' and r['list'] != 'akce':
            raise ValueError('Kompenzace ostatní nemají číslo akce.')
        if r[pole] == hodnota:
            return r, False
        if (pole == 'termin_od' and hodnota > r['termin_do']) or (pole == 'termin_do' and hodnota < r['termin_od']):
            raise ValueError('Termín trvání od musí být nejpozději v den termínu do.')
        if pole in _POLE_SKUPINY:     # položka odchází z řádku zápisu — ať to účetní uvidí i tam
            fid = _zajisti_fakturaci(cur, r['rok'], LIST_DRUH[r['list']], r['mesic'], r['odberatel'], r['dodavatel'])
            _loguj(cur, 'f', fid, user_id, kdo, 'Položka přesunuta jinam', popis_polozky(r),
                   f'{POLE[pole]}: {_zobraz(hodnota)}')
        cur.execute(f'UPDATE promo_site_akce SET {pole} = %s WHERE id = %s', (hodnota, aid))
        _loguj(cur, 'a', aid, user_id, kdo, POLE[pole], _zobraz(r[pole]), _zobraz(hodnota))
        r[pole] = hodnota
        return r, True


def smaz_akci(aid: int, user_id, kdo) -> dict:
    with _transakce() as cur:
        cur.execute(f'SELECT {_SL_AKCE} FROM promo_site_akce WHERE id = %s FOR UPDATE', (aid,))
        r = cur.fetchone()
        if r is None:
            raise LookupError('Položku mezitím někdo smazal.')
        fid = _zajisti_fakturaci(cur, r['rok'], LIST_DRUH[r['list']], r['mesic'], r['odberatel'], r['dodavatel'])
        _loguj(cur, 'f', fid, user_id, kdo, 'Smazána položka', popis_polozky(r) +
               (f", kompenzace {_zobraz(r['vypoctena'])} Kč" if r['vypoctena'] is not None else ''))
        _loguj(cur, 'a', aid, user_id, kdo, 'Smazána položka', popis_polozky(r))
        cur.execute('DELETE FROM promo_site_akce WHERE id = %s', (aid,))
        return r


def uloz_kompenzaci(zmeny: list[tuple[int, Decimal]], user_id, kdo) -> int:
    """Import vypočtené částky: [(id položky, částka)] v jedné transakci. → počet změněných."""
    n = 0
    with _transakce() as cur:
        for aid, castka in zmeny:
            cur.execute('SELECT vypoctena FROM promo_site_akce WHERE id = %s FOR UPDATE', (aid,))
            r = cur.fetchone()
            if r is None:
                raise LookupError('Některou položku mezitím někdo smazal – načtěte akci znovu.')
            if r['vypoctena'] == castka:
                continue
            cur.execute('UPDATE promo_site_akce SET vypoctena = %s WHERE id = %s', (castka, aid))
            _loguj(cur, 'a', aid, user_id, kdo, f"{POLE['vypoctena']} (import)",
                   _zobraz(r['vypoctena']), _zobraz(castka))
            n += 1
    return n


def zajisti_fakturaci(rok, druh, mesic, odberatel, dodavatel) -> int:
    with _transakce() as cur:
        return _zajisti_fakturaci(cur, rok, druh, mesic, odberatel, dodavatel)


def zmen_fakturaci(fid: int, pole: str, hodnota, user_id, kdo) -> tuple[dict, object, bool]:
    """Zapíše pole řádku Fakturace + log. → (aktuální řádek, původní hodnota, změněno)."""
    if pole not in POLE_FAKT:
        raise ValueError('Neznámý sloupec.')
    with _transakce() as cur:
        cur.execute(f'SELECT {_SL_FAKT} FROM promo_site_fakturace WHERE id = %s FOR UPDATE', (fid,))
        r = cur.fetchone()
        if r is None:
            raise LookupError('Řádek mezitím někdo smazal.')
        if pole in _POLE_SKUPINY and r['druh'] != 'mim':
            raise ValueError('Měsíc, odběratele a dodavatele zápisu určuje Přehled akcí.')
        stara = r[pole]
        if stara == hodnota:
            return r, stara, False
        cur.execute(f'UPDATE promo_site_fakturace SET {pole} = %s WHERE id = %s', (hodnota, fid))
        _loguj(cur, 'f', fid, user_id, kdo, POLE_FAKT[pole], _zobraz(r[pole]),
               _zobraz(hodnota) or ('(součet z Přehledu akcí)' if pole == 'kompenzace' else ''))
        r[pole] = hodnota
        return r, stara, True


def pridej_mimoradny(rok: int, user_id, kdo) -> int:
    with _transakce() as cur:
        cur.execute("INSERT INTO promo_site_fakturace (klic, rok, druh) VALUES (%s, %s, 'mim')",
                    (hashlib.sha1(f'mim|{uuid.uuid4()}'.encode()).hexdigest(), rok))
        fid = cur.lastrowid
        _loguj(cur, 'f', fid, user_id, kdo, 'Nový řádek')
        return fid


def smaz_mimoradny(fid: int) -> dict:
    with _transakce() as cur:
        cur.execute(f"SELECT {_SL_FAKT} FROM promo_site_fakturace WHERE id = %s AND druh = 'mim'", (fid,))
        r = cur.fetchone()
        if r is None:
            raise LookupError('Řádek mezitím někdo smazal.')
        cur.execute('DELETE FROM promo_site_fakturace WHERE id = %s', (fid,))
        return r


def historie(fid: int | None, akce_ids=()) -> list[dict]:
    """Log zápisu (fid) a/nebo položek Přehledu (akce_ids), nejnovější první."""
    podminky, args = [], []
    if fid:
        podminky.append("(l.objekt = 'f' AND l.ref_id = %s)")
        args.append(fid)
    if akce_ids:
        podminky.append(f"(l.objekt = 'a' AND l.ref_id IN ({', '.join(['%s'] * len(akce_ids))}))")
        args += list(akce_ids)
    if not podminky:
        return []
    with _transakce() as cur:
        cur.execute('SELECT l.id, l.cas, l.kdo, l.kam, l.bylo, l.je, l.objekt, a.kod, a.nazev '
                    "FROM promo_site_log l LEFT JOIN promo_site_akce a ON l.objekt = 'a' AND a.id = l.ref_id "
                    f'WHERE {" OR ".join(podminky)} ORDER BY l.id DESC LIMIT 3000', args)
        return cur.fetchall()


def nacti_rozpad(rok: int) -> list[dict]:
    with _transakce() as cur:
        cur.execute('SELECT mesic, akce, zakaznik, dodavatel, pobocka, kompenzace FROM promo_site_rozpad '
                    'WHERE rok = %s ORDER BY id', (rok,))
        return cur.fetchall()


def uloz_rozpad(rok: int, radky: list[dict]) -> list[int]:
    """Nahradí data rozpadu za měsíce, které jsou v importu. → seznam nahrazených měsíců."""
    mesice = sorted({r['mesic'] for r in radky})
    if not mesice:
        return []
    with _transakce() as cur:
        cur.execute(f'DELETE FROM promo_site_rozpad WHERE rok = %s AND mesic IN ({", ".join(["%s"] * len(mesice))})',
                    (rok, *mesice))
        cur.executemany('INSERT INTO promo_site_rozpad (rok, mesic, akce, zakaznik, dodavatel, pobocka, kompenzace) '
                        'VALUES (%s, %s, %s, %s, %s, %s, %s)',
                        [(rok, r['mesic'], r['akce'], r['zakaznik'], r['dodavatel'], r['pobocka'], r['kompenzace'])
                         for r in radky])
    return mesice


def _upozorni_ucetni(text: str, krome_id):
    """Zvoneček účetním (a adminům modulu): doplněná kompenzace = je co fakturovat."""
    import intranet_notifikace
    for uid in intranet_data.ziskej_uzivatele_s_pravem(PRAVO_UCETNI):
        if uid != krome_id:
            intranet_notifikace.pridej(uid, text, 'info')


# =========================================================
# EXCEL — ZÁPIS
# =========================================================
_FMT_KC = '#,##0.00'
_FMT_MJ = '#,##0.00##'
_FMT_DATUM = 'd.m.yyyy'


def _xlsx(listy) -> bytes:
    """listy = [(název, hlavička, řádky, {index sloupce: number_format})] → .xlsx."""
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nazev, hlavicka, radky, formaty in listy:
        ws = wb.create_sheet(re.sub(r'[\\/*?:\[\]]', '_', nazev)[:31])
        ws.append(hlavicka)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in radky:
            ws.append(list(r))
            for c in ws[ws.max_row]:
                if isinstance(c.value, str):
                    c.data_type = 's'          # text „=…“ nesmí v Excelu skončit jako vzorec
        for i, fmt in (formaty or {}).items():
            for (c,) in ws.iter_rows(min_row=2, min_col=i + 1, max_col=i + 1):
                c.number_format = fmt
        for i, h in enumerate(hlavicka):
            ws.column_dimensions[get_column_letter(i + 1)].width = max(10, min(45, len(str(h)) + 4))
        ws.freeze_panes = 'A2'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sloupce_listu(seznam: str) -> list[str]:
    return [k for k in POLE if seznam == 'akce' or k != 'cislo_akce']


def _formaty_akci(seznam: str) -> dict:
    sl = _sloupce_listu(seznam)
    return {sl.index('termin_od'): _FMT_DATUM, sl.index('termin_do'): _FMT_DATUM,
            sl.index('kc_mj'): _FMT_MJ, sl.index('vypoctena'): _FMT_KC}


def xlsx_prehled(rok: int, akce: list[dict]) -> bytes:
    return _xlsx([(f'{rok}' if s == 'akce' else f'{rok}_kompenzace ostatní',
                   [POLE[k] for k in _sloupce_listu(s)],
                   [[r[k] or None if k == 'cislo_akce' else r[k] for k in _sloupce_listu(s)]
                    for r in akce if r['list'] == s],
                   _formaty_akci(s)) for s in LISTY])


def xlsx_vzor() -> bytes:
    """Prázdný „vzor formulář akce“: list kompenzace (s číslem akce) a kompenzace ostatní."""
    return _xlsx([(nazev, [POLE[k] for k in _sloupce_listu(s) if k != 'vypoctena'], [], {})
                  for s, nazev in (('akce', 'kompenzace'), ('ostatni', 'kompenzace ostatní'))])


def xlsx_fakturace(rok: int, akce: list[dict], fakturace: list[dict], rozpad: list[dict]) -> bytes:
    hl = [POLE_FAKT[k] for k in POLE_FAKT]
    listy = [(DRUHY[d].format(rok=rok), hl,
              [[r['mesic'], r['odberatel'], r['dodavatel'], r['kompenzace'], r['cislo_ood'] or None,
                r['poznamka'] or None] for r in radky_fakturace(akce, fakturace, rok, d)],
              {3: _FMT_KC}) for d in DRUHY]
    pobocky, kont = kontingence(rozpad)
    listy.append((f'Rozpad_pobočky_{rok}', ['MĚSÍC', 'AKCE', 'ZÁKAZNÍK', 'DODAVATEL', *pobocky, 'Celkový součet'],
                  [[r['mesic'], r['akce'], r['zakaznik'], r['dodavatel'],
                    *(r['pobocky'].get(p) for p in pobocky), r['celkem']] for r in kont]
                  + ([['Celkový součet', None, None, None,
                       *(sum((r['pobocky'].get(p, 0) for r in kont), Decimal(0)) for p in pobocky),
                       sum((r['celkem'] for r in kont), Decimal(0))]] if kont else []),
                  {i: _FMT_KC for i in range(4, 5 + len(pobocky))}))
    listy.append(('data', ['MĚSÍC', 'AKCE', 'ZÁKAZNÍK', 'DODAVATEL', 'POBOČKA', 'KOMPENZACE'],
                  [[r['mesic'], r['akce'], r['zakaznik'], r['dodavatel'], r['pobocka'], r['kompenzace']]
                   for r in rozpad], {5: _FMT_KC}))
    return _xlsx(listy)


def export_prehled(rok: int) -> bytes:
    """Čerstvá data z DB, ne to, co visí na obrazovce."""
    return xlsx_prehled(rok, nacti_akce(rok))


def export_fakturace(rok: int) -> bytes:
    return xlsx_fakturace(rok, nacti_akce(rok), nacti_fakturaci(rok), nacti_rozpad(rok))


# =========================================================
# UI
# =========================================================
_CSS = ('.ps-grid .ag-cell{border-right:1px solid #e2e2e2}'
        '.ps-grid .ag-row-pinned{font-weight:700;background:#f8fafc}'
        '.ps-grid .ps-auto{color:#64748b;font-style:italic}'
        '.ps-grid .ps-ro{background:#fafafa}')
# Sdíleně do hlavičky všech stránek už při importu (modul se dokresluje na pozadí).
ui.add_css(_CSS, shared=True)


def _fmt_cislo(desetinna_max: int, desetinna_min: int = 2) -> str:
    return ('p => (p.value === null || p.value === undefined || p.value === "") ? "" : '
            f'Number(p.value).toLocaleString("cs-CZ", {{minimumFractionDigits: {desetinna_min}, '
            f'maximumFractionDigits: {desetinna_max}}})')


_FMT_DATUM_JS = 'p => p.value ? p.value.split("-").reverse().map(Number).join(".") : ""'
_DATUM_FILTR = {':comparator': '(f, v) => { if (!v) return -1; const d = new Date(v + "T00:00:00"); '
                               'return d < f ? -1 : d > f ? 1 : 0; }'}
_OKO_JS = ('p => p.node.rowPinned ? "" : (p.data && p.data.novinka '
           '? \'<span title="Změny od posledního otevření historie" style="position:relative;cursor:pointer">'
           '<i class="material-icons" style="font-size:18px;line-height:inherit;color:#ea580c">visibility</i>'
           '<span style="position:absolute;top:-1px;right:-3px;width:8px;height:8px;border-radius:50%;'
           'background:#dc2626"></span></span>\' '
           ': \'<i class="material-icons" title="Historie změn" style="font-size:18px;line-height:inherit;'
           'color:#757575;cursor:pointer">visibility</i>\')')
_KOS_JS = ('p => p.node.rowPinned ? "" : \'<i class="material-icons" title="Smazat řádek" '
           'style="font-size:18px;line-height:inherit;color:#b91c1c;cursor:pointer">delete</i>\'')


def _js_soucet(sloupce: list[str], popisek_pole: str) -> str:
    """Součtový řádek dole = součet řádků po filtru (přepočítá se po filtru i změně dat)."""
    return (f'p => {{ const c = {json.dumps(sloupce)}; const t = {{{json.dumps(popisek_pole)}: "Součet"}}; '
            'c.forEach(k => t[k] = 0); '
            'p.api.forEachNodeAfterFilter(n => { if (n.data) c.forEach(k => { const v = Number(n.data[k]); '
            'if (n.data[k] !== null && n.data[k] !== "" && !isNaN(v)) t[k] += v; }); }); '
            'c.forEach(k => t[k] = Math.round(t[k] * 100) / 100); '
            'p.api.setGridOption("pinnedBottomRowData", [t]); }')


def _grid(sloupce: list[dict], radky: list[dict], soucet: list[str] | None, popisek_pole: str):
    moznosti = {
        'columnDefs': sloupce,
        'rowData': radky,
        ':getRowId': 'p => String(p.data.k)',
        'stopEditingWhenCellsLoseFocus': True,
        'enterNavigatesVertically': True,
        'enterNavigatesVerticallyAfterEdit': True,
        'enableCellTextSelection': True,
        'defaultColDef': {'sortable': True, 'resizable': True, 'filter': 'agTextColumnFilter',
                          'floatingFilter': True, 'cellDataType': False, 'minWidth': 70},
        'localeText': {'noRowsToShow': 'Žádné řádky'},
    }
    if soucet:
        js = _js_soucet(soucet, popisek_pole)
        moznosti.update({':onGridReady': js, ':onFilterChanged': js, ':onRowDataUpdated': js})
    return ui.aggrid(moznosti, theme='balham', auto_size_columns=False) \
        .classes('w-full ps-grid').style('height: calc(100vh - 330px); min-height: 420px')


def _ed(muze: bool) -> dict:
    return {':editable': 'p => !p.node.rowPinned'} if muze else {'editable': False, 'cellClass': 'ps-ro'}


async def _dialog_historie(host, nadpis: str, zaznamy: list[dict], s_polozkou: bool):
    sloupce = [{'name': c, 'label': n, 'field': c, 'align': 'left'}
               for c, n in (('kdy', 'Kdy'), ('kdo', 'Kdo'), *((('polozka', 'Položka'),) if s_polozkou else ()),
                            ('kam', 'Co'), ('bylo', 'Bylo'), ('je', 'Je'))]
    rows = [{'id': z['id'], 'kdy': z['cas'].strftime('%d.%m.%Y %H:%M'), 'kdo': z['kdo'] or '',
             'polozka': f"{z['kod']} {z['nazev']}" if z.get('objekt') == 'a' and z.get('kod') else
             ('položka (smazaná)' if z.get('objekt') == 'a' else '—'),
             'kam': z['kam'], 'bylo': z['bylo'] or '', 'je': z['je'] or ''} for z in zaznamy]
    with host, ui.dialog() as dlg, ui.card().classes('w-full max-w-5xl'):
        ui.label(nadpis).classes('text-lg font-semibold')
        ui.table(columns=sloupce, rows=rows, row_key='id', pagination=25) \
            .props('flat bordered dense separator=cell wrap-cells' + ('' if rows else ' no-data-label="Zatím žádné zápisy"')) \
            .classes('w-full')
        ui.button('Zavřít', on_click=dlg.close).props('flat').classes('self-end')
    await dlg
    dlg.delete()


@contextmanager
def _zamceno(dlg, *prvky):
    """Dialog během zpracování nejde zavřít (Esc, klik mimo, Zavřít/Zrušit) a ovládací prvky jsou vypnuté.
    Jinak šel zavřít uprostřed importu: zápis doběhl naslepo, ui.notify spadl na smazaném dialogu
    a tabulka se nepřekreslila."""
    dlg.props(add='persistent')
    for p in prvky:
        p.disable()
    try:
        yield
    finally:
        if not dlg.is_deleted:
            dlg.props(remove='persistent')
            for p in prvky:
                p.enable()


def _zpracovavam(box, text: str = 'Zpracovávám soubor…'):
    box.clear()
    with box, ui.row().classes('items-center gap-2'):
        ui.spinner(size='sm')
        ui.label(text).classes('text-sm text-gray-600')


async def vykresli(user_id, user_name, vsechna_prava):
    r = role(vsechna_prava)
    if not r['vidi_fakt']:
        ui.label('K modulu Prodejní aktivity – sítě nemáte přístup.').classes('text-gray-400 text-lg')
        return
    import intranet_bonusy_ao as ao   # dlaždice a hlavička ve stylu ostatních modulů
    try:
        await asyncio.to_thread(inicializace_db)
        roky = await asyncio.to_thread(nacti_roky)
    except Exception as e:
        ui.label(f'Modul nejde načíst: {e}').classes('text-red-600')
        return
    k_sekce, k_rok, k_list = (f'promo_site_sekce_{user_id}', f'promo_site_rok_{user_id}',
                              f'promo_site_list_{user_id}')
    letos = datetime.date.today().year
    roky = sorted(set(roky) | {letos, letos + 1}, reverse=True)
    if app.storage.user.get(k_rok) not in roky:
        app.storage.user[k_rok] = letos
    host = ui.element('div')          # dialogy mimo překreslovaný obsah
    obal = ui.column().classes('w-full')
    zamek = asyncio.Lock()            # zápisy jednoho uživatele po sobě
    kresli = asyncio.Lock()           # klik na dlaždici volá handler 2× (karta + tlačítko) → po sobě, ne přes sebe

    def _log(text):
        intranet_logger.log_activity(user_name, _LOG, text)

    def _rok() -> int:
        return app.storage.user.get(k_rok) or letos

    async def prekresli():
        async with kresli:
            obal.clear()
            with obal:
                await _sekce()

    async def _sekce():
        sekce = app.storage.user.get(k_sekce)
        if sekce == 'akce' and r['vidi_akce']:
            await _prehled_akci()
        elif sekce == 'fakturace':
            await _fakturace()
        else:
            ui.label('Prodejní aktivity – sítě').classes('text-3xl font-bold text-gray-800 mb-6')
            with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
                if r['vidi_akce']:
                    ao._dlazdice('📋', 'Přehled akcí', lambda: _jdi('akce'))
                ao._dlazdice('🧾', 'Fakturace', lambda: _jdi('fakturace'))

    async def _jdi(sekce):
        app.storage.user[k_sekce] = sekce
        await prekresli()

    def _vyber_roku():
        async def zmena(e):
            app.storage.user[k_rok] = e.value
            await prekresli()
        ui.select({x: str(x) for x in roky}, value=_rok(), label='Rok', on_change=zmena) \
            .props('dense outlined').classes('w-28')

    async def _stahni(nazev_souboru, fn, *args):
        try:
            obsah = await asyncio.to_thread(fn, *args)
        except Exception as e:
            ui.notify(f'Export se nepodařil: {e}', type='negative')
            return
        ui.download.content(obsah, nazev_souboru)
        _log(f'Export do Excelu: {nazev_souboru}')

    # ───────────────────────── Přehled akcí ─────────────────────────
    async def _prehled_akci():
        rok = _rok()
        seznam = app.storage.user.get(k_list) if app.storage.user.get(k_list) in LISTY else 'akce'
        try:
            akce = await asyncio.to_thread(nacti_akce, rok)
        except Exception as e:
            ui.label(f'Akce se nepodařilo načíst: {e}').classes('text-red-600')
            return
        with ui.row().classes('w-full items-center gap-3'):
            ao._hlavicka('Přehled akcí', lambda: _jdi(None), 'Zpět na Prodejní aktivity – sítě')
            ui.space()
            _vyber_roku()
        with ui.row().classes('w-full items-center gap-2 mb-2'):
            async def prepni(e):
                app.storage.user[k_list] = e.value
                await prekresli()
            ui.toggle({s: f'{n} {rok}' for s, n in LISTY.items()}, value=seznam, on_change=prepni) \
                .props('no-caps unelevated toggle-color=primary')
            ui.space()
            if r['office']:
                ui.button('Nová akce', icon='add', on_click=lambda: _nova_akce(seznam, akce)).props('no-caps')
                ui.button('Import z Excelu', icon='upload_file', on_click=_import_vzoru).props('no-caps outline')
                ui.button('Vzor formuláře', icon='description',
                          on_click=lambda: _stahni('vzor formulář akce.xlsx', xlsx_vzor)) \
                    .props('no-caps flat').tooltip('Prázdný Excel „vzor formulář akce“ pro import')
            if r['analytik']:
                ui.button('Import kompenzace', icon='price_check',
                          on_click=lambda: _import_kompenzace(seznam)).props('no-caps outline color=teal')
            ui.button('Export do Excelu', icon='download',
                      on_click=lambda: _stahni(f'Promo_akce_site_prehled_{rok}.xlsx', export_prehled, rok)) \
                .props('no-caps flat color=primary')
        await _grid_akci(rok, seznam, akce)

    async def _grid_akci(rok, seznam, akce):
        radky = {x['id']: x for x in akce if x['list'] == seznam}
        muze = r['office']

        def do_gridu(x):
            g = {k: x[k] for k in POLE}
            g.update(k=x['id'], termin_od=x['termin_od'].isoformat(), termin_do=x['termin_do'].isoformat(),
                     kc_mj=float(x['kc_mj']), vypoctena=None if x['vypoctena'] is None else float(x['vypoctena']),
                     log=True)
            return g

        sloupce = []
        for k in _sloupce_listu(seznam):
            c = {'field': k, 'headerName': POLE[k], 'headerTooltip': POLE[k],
                 **_ed(r['admin'] if k == 'vypoctena' else muze)}
            if k == 'mesic':
                c.update(width=90, filter='agNumberColumnFilter', pinned='left')
            elif k in ('termin_od', 'termin_do'):
                c.update(width=125, filter='agDateColumnFilter', filterParams=_DATUM_FILTR,
                         **{':valueFormatter': _FMT_DATUM_JS})
            elif k in ('kc_mj', 'vypoctena'):
                c.update(width=150, type='rightAligned', filter='agNumberColumnFilter',
                         **{':valueFormatter': _fmt_cislo(4 if k == 'kc_mj' else 2)})
            elif k in ('nazev', 'email'):
                c.update(flex=1, minWidth=200)
            else:
                c.update(width=140)
            sloupce.append(c)
        sloupce.append({'field': 'log', 'headerName': '', 'width': 46, 'sortable': False, 'filter': False,
                        ':cellRenderer': _OKO_JS, ':valueFormatter': '() => ""'})
        if r['admin']:
            sloupce.append({'field': 'smazat', 'headerName': '', 'width': 46, 'sortable': False, 'filter': False,
                            ':cellRenderer': _KOS_JS, ':valueFormatter': '() => ""'})
        grid = _grid(sloupce, [do_gridu(x) for x in radky.values()], ['vypoctena'], 'odberatel')

        def tx(**t):
            grid.run_grid_method('applyTransaction', t)

        async def zmena(e):
            a = e.args
            k, g = a.get('colId'), a.get('data') or {}
            x = radky.get(g.get('k'))
            if a.get('rowPinned') or x is None or k not in POLE:
                return
            if not (r['admin'] if k == 'vypoctena' else muze):
                tx(update=[do_gridu(x)])
                return
            async with zamek:
                try:
                    nova = preved(k, a.get('newValue'))
                    if nova in (None, '') and k != 'vypoctena':
                        raise ValueError(f'{POLE[k]} je povinné – nejde vymazat')
                    if k == 'email' and '@' not in nova:
                        raise ValueError('e-mail musí obsahovat @')
                    novy, zmeneno = await asyncio.to_thread(zmen_akci, x['id'], k, nova, user_id, user_name)
                except ValueError as ex:
                    ui.notify(str(ex), type='warning')
                    tx(update=[do_gridu(x)])
                    return
                except LookupError as ex:
                    ui.notify(str(ex), type='warning')
                    radky.pop(x['id'], None)
                    tx(remove=[{'k': x['id']}])
                    return
                except Exception as ex:
                    ui.notify(f'Uložení se nepodařilo: {ex}', type='negative')
                    tx(update=[do_gridu(x)])
                    return
                if zmeneno:
                    _log(f'Přehled akcí — {popis_polozky(x)} — {POLE[k]}: {_zobraz(x[k]) or "—"} → '
                         f'{_zobraz(novy[k]) or "—"}')
                radky[x['id']] = novy
                tx(update=[do_gridu(novy)])

        async def klik(e):
            a = e.args
            x = radky.get((a.get('data') or {}).get('k'))
            if x is None or a.get('rowPinned'):
                return
            if a.get('colId') == 'log':
                try:
                    zaznamy = await asyncio.to_thread(historie, None, [x['id']])
                except Exception as ex:
                    ui.notify(f'Historii se nepodařilo načíst: {ex}', type='negative')
                    return
                await _dialog_historie(host, f"Historie: {popis_polozky(x)}", zaznamy, False)
            elif a.get('colId') == 'smazat' and r['admin']:
                with host, ui.dialog() as dlg, ui.card():
                    ui.label(f'Smazat položku {popis_polozky(x)}?').classes('font-semibold')
                    with ui.row().classes('w-full justify-end'):
                        ui.button('Zrušit', on_click=lambda: dlg.submit(False)).props('flat')
                        ui.button('Smazat', color='red', on_click=lambda: dlg.submit(True))
                ano = await dlg
                dlg.delete()
                if not ano:
                    return
                try:
                    await asyncio.to_thread(smaz_akci, x['id'], user_id, user_name)
                except LookupError:
                    pass
                except Exception as ex:
                    ui.notify(f'Smazání se nepodařilo: {ex}', type='negative')
                    return
                _log(f'Přehled akcí — smazána položka {popis_polozky(x)}')
                radky.pop(x['id'], None)
                tx(remove=[{'k': x['id']}])

        grid.on('cellValueChanged', zmena)
        grid.on('cellClicked', klik)

    async def _nova_akce(seznam, akce):
        rok = _rok()
        odberatele = sorted({x['odberatel'] for x in akce}, key=str.casefold)
        dodavatele = sorted({x['dodavatel'] for x in akce}, key=str.casefold)
        with host, ui.dialog() as dlg, ui.card().classes('w-full max-w-3xl gap-2'):
            ui.label(f'Nová akce – rok {rok}').classes('text-lg font-semibold')
            vyber = ui.toggle(LISTY, value=seznam).props('no-caps unelevated toggle-color=primary')
            with ui.row().classes('w-full gap-3 no-wrap'):
                mesic = ui.select(list(range(1, 13)), label='Měsíc', value=datetime.date.today().month) \
                    .props('outlined dense').classes('w-28')
                cislo = ui.input('Číslo akce', placeholder='např. 1/1/2026').props('outlined dense').classes('w-48')
                cislo.bind_visibility_from(vyber, 'value', value='akce')
                odb = ui.input('Název odběratele', autocomplete=odberatele).props('outlined dense').classes('flex-1')
                dod = ui.input('Dodavatel', autocomplete=dodavatele).props('outlined dense').classes('flex-1')
            with ui.row().classes('w-full gap-3 no-wrap'):
                od = ui.input('Termín trvání od').props('outlined dense type=date stack-label').classes('w-44')
                do = ui.input('Termín trvání do').props('outlined dense type=date stack-label').classes('w-44')
                email = ui.input('e-mail pro odeslání akce', placeholder='více adres oddělte čárkou') \
                    .props('outlined dense').classes('flex-1')
            ui.label('Položky – jeden řádek = Kód zboží ⇥ Název zboží ⇥ Zpětná kompenzace v Kč/MJ '
                     '(stačí zkopírovat tři sloupce z Excelu, nebo oddělit středníkem)').classes('text-sm text-gray-600')
            polozky = ui.textarea(placeholder='02215101\tKofola PET 0.5l\t1,2').props('outlined') \
                .classes('w-full font-mono').style('min-height: 160px')
            chyby_box = ui.column().classes('w-full gap-0')
            with ui.row().classes('w-full justify-end'):
                zrusit = ui.button('Zrušit', on_click=lambda: dlg.submit(None)).props('flat')
                tl = ui.button('Vložit do přehledu', icon='playlist_add')

            async def vloz():
                s = vyber.value
                hlava = {'mesic': mesic.value, 'cislo_akce': cislo.value, 'odberatel': odb.value,
                         'dodavatel': dod.value, 'termin_od': od.value, 'termin_do': do.value, 'email': email.value}
                pripravene, chyby = [], []
                radky_formulare = nacti_polozky_formulare(polozky.value)
                if not radky_formulare:
                    chyby.append('Vložte aspoň jednu položku.')
                for i, p in radky_formulare:
                    x, ch = priprav_radek({**hlava, **p}, s)
                    if ch:
                        chyby.append(f'Řádek {i}: ' + '; '.join(ch))
                    else:
                        pripravene.append(x)
                chyby_box.clear()
                if chyby:
                    with chyby_box:
                        for c in dict.fromkeys(chyby[:12]):
                            ui.label(c).classes('text-sm text-red-700')
                        if len(chyby) > 12:
                            ui.label(f'… a dalších {len(chyby) - 12}').classes('text-sm text-red-700')
                    return
                tl.props('loading')
                try:
                    with _zamceno(dlg, zrusit):
                        n, preskoceno = await asyncio.to_thread(vloz_akce, rok, pripravene, user_id, user_name)
                except Exception as ex:
                    if not dlg.is_deleted:
                        tl.props(remove='loading')
                        ui.notify(f'Vložení se nepodařilo: {ex}', type='negative')
                    return
                _log(f'Přehled akcí — vložena akce ({LISTY[s]}, {rok}): {odb.value} / {dod.value}, '
                     f'{n} položek' + (f', přeskočeno {preskoceno} existujících' if preskoceno else ''))
                if dlg.is_deleted:            # stránka mezitím zavřená/obnovená – uloženo, není co ukázat
                    return
                ui.notify(f'Vloženo položek: {n}' + (f' (přeskočeno {preskoceno} už existujících)' if preskoceno
                                                    else ''), type='positive')
                app.storage.user[k_list] = s
                dlg.submit(True)
            tl.on_click(vloz)
        hotovo = await dlg
        dlg.delete()
        if hotovo:
            await prekresli()

    async def _import_vzoru():
        rok = _rok()
        with host, ui.dialog() as dlg, ui.card().classes('w-full max-w-3xl gap-2'):
            ui.label(f'Import akcí z Excelu – rok {rok}').classes('text-lg font-semibold')
            ui.label('Formát „vzor formulář akce“: list „kompenzace“ (se sloupcem Číslo akce) jde do Akcí, '
                     'list „kompenzace ostatní“ do Kompenzace ostatní. Vyplněné musí být všechny sloupce kromě '
                     'Vypočtené částky ke kompenzaci. Když je v souboru jediná chyba, nevloží se nic; '
                     'položky, které v přehledu už jsou, se přeskočí.').classes('text-sm text-gray-600')
            vysledek = ui.column().classes('w-full gap-0')

            async def nahrano(e):
                with _zamceno(dlg, upload, zavrit):
                    await _zpracuj_vzor(e)

            async def _zpracuj_vzor(e):
                _zpracovavam(vysledek)
                obsah = await e.file.read()
                try:
                    radky, chyby = await asyncio.to_thread(nacti_vzor, obsah, r['admin'])
                except ValueError as ex:
                    radky, chyby = [], [str(ex)]
                if dlg.is_deleted:
                    return
                vysledek.clear()
                if chyby:
                    with vysledek:
                        ui.label(f'Nic nevloženo – chyb: {len(chyby)}').classes('font-semibold text-red-700')
                        with ui.scroll_area().classes('w-full h-60 border rounded'):
                            for c in chyby[:300]:
                                ui.label(c).classes('text-sm text-red-700')
                    return
                _zpracovavam(vysledek, f'Ukládám {len(radky)} položek…')
                try:
                    n, preskoceno = await asyncio.to_thread(vloz_akce, rok, radky, user_id, user_name)
                except Exception as ex:
                    if not dlg.is_deleted:
                        vysledek.clear()
                        ui.notify(f'Import se nepodařil: {ex}', type='negative')
                    return
                _log(f'Přehled akcí — import z Excelu {e.file.name} ({rok}): vloženo {n}, přeskočeno {preskoceno}')
                if dlg.is_deleted:            # stránka mezitím zavřená/obnovená – uloženo, není co ukázat
                    return
                ui.notify(f'Vloženo položek: {n}' + (f', přeskočeno {preskoceno} už existujících' if preskoceno
                                                    else ''), type='positive')
                dlg.submit(True)
            upload = ui.upload(label='Excel (.xlsx)', on_upload=nahrano, auto_upload=True,
                               max_file_size=20 * 1024 * 1024).props('accept=".xlsx"').classes('w-full')
            zavrit = ui.button('Zavřít', on_click=lambda: dlg.submit(False)).props('flat').classes('self-end')
        hotovo = await dlg
        dlg.delete()
        if hotovo:
            await prekresli()

    async def _import_kompenzace(seznam):
        rok = _rok()
        try:
            akce = await asyncio.to_thread(nacti_akce, rok)     # čerstvě: kódy mohl mezitím někdo opravit
        except Exception as ex:
            ui.notify(f'Akce se nepodařilo načíst: {ex}', type='negative')
            return
        akce_list = [x for x in akce if x['list'] == 'akce']
        moznosti_akce = {}
        for x in akce_list:
            moznosti_akce.setdefault(x['cislo_akce'], f"{x['cislo_akce']} – {x['odberatel']} / {x['dodavatel']}")
        moznosti_ost = {}
        for k, g in skupiny(akce, rok, 'ostatni').items():
            moznosti_ost[k] = f"{g['mesic']}. měsíc – {g['odberatel']} / {g['dodavatel']}"
        with host, ui.dialog() as dlg, ui.card().classes('w-full max-w-3xl gap-2'):
            ui.label(f'Import vypočtené kompenzace – rok {rok}').classes('text-lg font-semibold')
            vyber = ui.toggle(LISTY, value=seznam).props('no-caps unelevated toggle-color=teal')
            sel_akce = ui.select(dict(sorted(moznosti_akce.items(), key=lambda i: i[1].casefold())),
                                 label='Číslo akce', with_input=True).props('outlined dense').classes('w-full')
            sel_akce.bind_visibility_from(vyber, 'value', value='akce')
            sel_ost = ui.select(dict(sorted(moznosti_ost.items(), key=lambda i: i[1].casefold())),
                                label='Měsíc, odběratel a dodavatel', with_input=True) \
                .props('outlined dense').classes('w-full')
            sel_ost.bind_visibility_from(vyber, 'value', value='ostatni')
            ui.label('Kódy a částky – jeden řádek = Kód zboží ⇥ Vypočtená částka ke kompenzaci '
                     '(zkopírujte dva sloupce z Excelu), nebo nahrajte Excel.').classes('text-sm text-gray-600')
            text = ui.textarea(placeholder='02215101\t4694,40').props('outlined').classes('w-full font-mono') \
                .style('min-height: 160px')

            async def nahrano(e):
                with _zamceno(dlg, upload, zrusit, tl):
                    try:
                        hodnota = await asyncio.to_thread(kompenzace_z_xlsx, await e.file.read())
                    except ValueError as ex:
                        if not dlg.is_deleted:
                            ui.notify(str(ex), type='warning')
                        return
                    if not dlg.is_deleted:
                        text.value = hodnota
            upload = ui.upload(label='nebo Excel (sloupce Kód zboží a Vypočtená částka)', on_upload=nahrano,
                               auto_upload=True, max_file_size=10 * 1024 * 1024) \
                .props('accept=".xlsx" flat bordered').classes('w-full')
            chyby_box = ui.column().classes('w-full gap-0')
            with ui.row().classes('w-full justify-end'):
                zrusit = ui.button('Zrušit', on_click=lambda: dlg.submit(False)).props('flat')
                tl = ui.button('Vložit', icon='price_check', color='teal')

            async def vloz():
                chyby_box.clear()
                if vyber.value == 'akce':
                    if not sel_akce.value:
                        ui.notify('Vyberte číslo akce.', type='warning')
                        return
                    cil = [x for x in akce_list if x['cislo_akce'] == sel_akce.value]
                    popis = f'akce {sel_akce.value}'
                else:
                    if not sel_ost.value:
                        ui.notify('Vyberte měsíc, odběratele a dodavatele.', type='warning')
                        return
                    g = skupiny(akce, rok, 'ostatni').get(sel_ost.value) or {'ids': []}
                    cil = [x for x in akce if x['id'] in set(g['ids'])]
                    popis = moznosti_ost[sel_ost.value]
                vlozene, chyby = nacti_kompenzaci(text.value)
                zmeny, chyby2 = sparuj_kompenzaci(cil, vlozene) if not chyby else ([], [])
                chyby += chyby2
                if chyby:
                    with chyby_box:
                        ui.label('Nic nevloženo:').classes('font-semibold text-red-700')
                        for c in chyby[:15]:
                            ui.label(c).classes('text-sm text-red-700')
                        if len(chyby) > 15:
                            ui.label(f'… a dalších {len(chyby) - 15}').classes('text-sm text-red-700')
                    return
                tl.props('loading')
                try:
                    with _zamceno(dlg, zrusit, upload):
                        n = await asyncio.to_thread(uloz_kompenzaci, [(x['id'], c) for x, c in zmeny],
                                                    user_id, user_name)
                except Exception as ex:
                    if not dlg.is_deleted:
                        tl.props(remove='loading')
                        ui.notify(f'Import se nepodařil: {ex}', type='negative')
                    return
                celkem = sum((c for _, c in zmeny), Decimal(0))
                _log(f'Přehled akcí — import kompenzace, {popis}: změněno {n} z {len(zmeny)} položek, '
                     f'celkem {_zobraz(celkem)} Kč')
                if n:
                    background_tasks.create(asyncio.to_thread(
                        _upozorni_ucetni, f'Prodejní aktivity – sítě: {user_name} doplnil(a) kompenzaci – {popis} '
                                          f'({_zobraz(celkem)} Kč). Zkontrolujte Fakturaci {rok}.', user_id))
                if dlg.is_deleted:            # stránka mezitím zavřená/obnovená – uloženo, není co ukázat
                    return
                ui.notify(f'Kompenzace doplněna: {n} položek (beze změny {len(zmeny) - n}).', type='positive')
                dlg.submit(True)
            tl.on_click(vloz)
        hotovo = await dlg
        dlg.delete()
        if hotovo:
            await prekresli()

    # ───────────────────────── Fakturace ─────────────────────────
    async def _fakturace():
        rok = _rok()
        zalozky = {**{d: n.format(rok=rok) for d, n in DRUHY.items()}, 'rozpad': 'Rozpad pobočky'}
        druh = app.storage.user.get(f'{k_list}_f') if app.storage.user.get(f'{k_list}_f') in zalozky else 'zapis'
        try:
            akce, fakturace, rozpad = await asyncio.gather(
                asyncio.to_thread(nacti_akce, rok), asyncio.to_thread(nacti_fakturaci, rok),
                asyncio.to_thread(nacti_rozpad, rok))
        except Exception as e:
            ui.label(f'Fakturaci se nepodařilo načíst: {e}').classes('text-red-600')
            return
        with ui.row().classes('w-full items-center gap-3'):
            ao._hlavicka('Fakturace', lambda: _jdi(None), 'Zpět na Prodejní aktivity – sítě')
            ui.space()
            _vyber_roku()
        with ui.row().classes('w-full items-center gap-2 mb-2'):
            async def prepni(e):
                app.storage.user[f'{k_list}_f'] = e.value
                await prekresli()
            ui.toggle(zalozky, value=druh, on_change=prepni).props('no-caps unelevated toggle-color=primary')
            ui.space()
            mista = ui.row().classes('items-center gap-2')
            ui.button('Export do Excelu', icon='download',
                      on_click=lambda: _stahni(f'Promo_akce_site_fakturace_{rok}.xlsx', export_fakturace, rok)) \
                .props('no-caps flat color=primary')
        if druh == 'rozpad':
            with mista:
                if r['analytik']:
                    ui.button('Import dat rozpadu', icon='upload_file', on_click=_import_rozpadu) \
                        .props('no-caps outline color=teal')
            _grid_rozpadu(rozpad)
        else:
            await _grid_fakturace(rok, druh, akce, fakturace, mista)

    def _grid_rozpadu(rozpad):
        pobocky, kont = kontingence(rozpad)
        if not kont:
            ui.label('Pro tento rok zatím nejsou data rozpadu po pobočkách.').classes('text-gray-500')
        # pobočky a součet se roztáhnou na šířku okna (bez bílé plochy vpravo); při mnoha pobočkách drží
        # minWidth a tabulka se posouvá vodorovně
        num = {'type': 'rightAligned', 'filter': 'agNumberColumnFilter', 'flex': 1, 'minWidth': 110,
               ':valueFormatter': _fmt_cislo(2)}
        sloupce = [{'field': 'mesic', 'headerName': 'MĚSÍC', 'width': 90, 'pinned': 'left',
                    'filter': 'agNumberColumnFilter'},
                   {'field': 'akce', 'headerName': 'AKCE', 'width': 110, 'pinned': 'left'},
                   {'field': 'zakaznik', 'headerName': 'ZÁKAZNÍK', 'width': 140, 'pinned': 'left'},
                   {'field': 'dodavatel', 'headerName': 'DODAVATEL', 'width': 150, 'pinned': 'left'},
                   *({'field': f'p{i}', 'headerName': p, 'headerTooltip': p, **num} for i, p in enumerate(pobocky)),
                   {'field': 'celkem', 'headerName': 'Celkový součet', **num, 'minWidth': 130}]
        radky = [{'k': i, 'mesic': x['mesic'], 'akce': x['akce'], 'zakaznik': x['zakaznik'],
                  'dodavatel': x['dodavatel'], 'celkem': float(x['celkem']),
                  **{f'p{j}': float(x['pobocky'][p]) if p in x['pobocky'] else None for j, p in enumerate(pobocky)}}
                 for i, x in enumerate(kont)]
        _grid(sloupce, radky, [f'p{j}' for j in range(len(pobocky))] + ['celkem'], 'zakaznik')

    async def _import_rozpadu():
        rok = _rok()
        with host, ui.dialog() as dlg, ui.card().classes('w-full max-w-2xl gap-2'):
            ui.label(f'Import dat rozpadu po pobočkách – rok {rok}').classes('text-lg font-semibold')
            ui.label('Excel s listem se sloupci MĚSÍC, AKCE, ZÁKAZNÍK, DODAVATEL, POBOČKA, KOMPENZACE '
                     '(např. list „data“ přefakturačního souboru). Data za měsíce, které soubor obsahuje, '
                     'se celá nahradí; ostatní měsíce zůstanou.').classes('text-sm text-gray-600')
            vysledek = ui.column().classes('w-full gap-0')

            async def nahrano(e):
                with _zamceno(dlg, upload, zavrit):
                    await _zpracuj_rozpad(e)

            async def _zpracuj_rozpad(e):
                _zpracovavam(vysledek)
                try:
                    radky, chyby = await asyncio.to_thread(nacti_rozpad_xlsx, await e.file.read())
                except ValueError as ex:
                    radky, chyby = [], [str(ex)]
                if dlg.is_deleted:
                    return
                vysledek.clear()
                if chyby or not radky:
                    with vysledek:
                        ui.label('Nic nenahráno:').classes('font-semibold text-red-700')
                        for c in (chyby or ['Soubor neobsahuje žádné částky.'])[:30]:
                            ui.label(c).classes('text-sm text-red-700')
                    return
                _zpracovavam(vysledek, f'Ukládám {len(radky)} řádků…')
                try:
                    mesice = await asyncio.to_thread(uloz_rozpad, rok, radky)
                except Exception as ex:
                    if not dlg.is_deleted:
                        vysledek.clear()
                        ui.notify(f'Import se nepodařil: {ex}', type='negative')
                    return
                _log(f'Fakturace — import rozpadu po pobočkách {e.file.name} ({rok}): {len(radky)} řádků, '
                     f'nahrazené měsíce {", ".join(map(str, mesice))}')
                if dlg.is_deleted:            # stránka mezitím zavřená/obnovená – uloženo, není co ukázat
                    return
                ui.notify(f'Nahráno {len(radky)} řádků za měsíce {", ".join(map(str, mesice))}.', type='positive')
                dlg.submit(True)
            upload = ui.upload(label='Excel (.xlsx)', on_upload=nahrano, auto_upload=True,
                               max_file_size=20 * 1024 * 1024).props('accept=".xlsx"').classes('w-full')
            zavrit = ui.button('Zavřít', on_click=lambda: dlg.submit(False)).props('flat').classes('self-end')
        hotovo = await dlg
        dlg.delete()
        if hotovo:
            await prekresli()

    async def _grid_fakturace(rok, druh, akce, fakturace, mista):
        try:
            akce_max, fakt_max, videno = await asyncio.to_thread(nacti_novinky, rok, user_id)
        except Exception:
            akce_max, fakt_max, videno = {}, {}, {}
        radky = {}
        for x in radky_fakturace(akce, fakturace, rok, druh):
            x['posledni'] = max([fakt_max.get(x['fid'], 0), *(akce_max.get(i, 0) for i in x['ids'])])
            radky[x['klic']] = x
        mim = druh == 'mim'
        muze = r['ucetni']
        pise_skupinu = muze and mim

        def do_gridu(x):
            return {'k': x['klic'], 'mesic': x['mesic'], 'odberatel': x['odberatel'], 'dodavatel': x['dodavatel'],
                    'kompenzace': None if x['kompenzace'] is None else float(x['kompenzace']), 'auto': x['auto'],
                    'cislo_ood': x['cislo_ood'], 'poznamka': x['poznamka'], 'log': True,
                    'novinka': x['posledni'] > videno.get(x['klic'], 0)}

        tip_auto = ('Bez ručního zápisu = součet Vypočtené částky z Přehledu akcí (šedě). '
                    'Ruční částku vymažete smazáním obsahu buňky.') if not mim else POLE_FAKT['kompenzace']
        sloupce = [
            {'field': 'mesic', 'headerName': 'Měsíc', 'width': 90, 'filter': 'agNumberColumnFilter',
             **_ed(pise_skupinu)},
            {'field': 'odberatel', 'headerName': POLE_FAKT['odberatel'], 'flex': 1, 'minWidth': 160,
             **_ed(pise_skupinu)},
            {'field': 'dodavatel', 'headerName': POLE_FAKT['dodavatel'], 'flex': 1, 'minWidth': 160,
             **_ed(pise_skupinu)},
            {'field': 'kompenzace', 'headerName': POLE_FAKT['kompenzace'], 'headerTooltip': tip_auto, 'width': 200,
             'type': 'rightAligned', 'filter': 'agNumberColumnFilter', ':valueFormatter': _fmt_cislo(2),
             **_ed(muze), 'cellClassRules': {':ps-auto': 'p => p.data && p.data.auto && !p.node.rowPinned'}},
            {'field': 'cislo_ood', 'headerName': POLE_FAKT['cislo_ood'], 'width': 150, **_ed(muze)},
            {'field': 'poznamka', 'headerName': POLE_FAKT['poznamka'], 'flex': 2, 'minWidth': 200,
             'wrapText': True, 'autoHeight': True, **_ed(muze)},
            {'field': 'log', 'headerName': '', 'width': 46, 'sortable': False, 'filter': False,
             ':cellRenderer': _OKO_JS, ':valueFormatter': '() => ""'},
        ]
        if mim and r['admin']:
            sloupce.append({'field': 'smazat', 'headerName': '', 'width': 46, 'sortable': False, 'filter': False,
                            ':cellRenderer': _KOS_JS, ':valueFormatter': '() => ""'})
        grid = _grid(sloupce, [do_gridu(x) for x in radky.values()], ['kompenzace'], 'odberatel')

        def tx(**t):
            grid.run_grid_method('applyTransaction', t)

        def prevezmi(x, f):
            """Uložený řádek zápisu (DB) → řádek gridu."""
            x['fid'] = f['id']
            for k in ('mesic', 'odberatel', 'dodavatel', 'cislo_ood', 'poznamka') if mim else ('cislo_ood', 'poznamka'):
                x[k] = f[k]
            x['auto'] = f['kompenzace'] is None and not mim
            x['kompenzace'] = x['soucet'] if x['auto'] else f['kompenzace']

        async def zmena(e):
            a = e.args
            k, g = a.get('colId'), a.get('data') or {}
            x = radky.get(g.get('k'))
            if a.get('rowPinned') or x is None or k not in POLE_FAKT:
                return
            if not muze or (k in _POLE_SKUPINY and not mim):
                tx(update=[do_gridu(x)])
                return
            async with zamek:
                try:
                    nova = preved(k, a.get('newValue'))
                    if k == 'kompenzace' and not mim and x['auto'] and nova == x['soucet']:
                        tx(update=[do_gridu(x)])       # potvrzení součtu není ruční zápis
                        return
                    if x['fid'] is None:
                        x['fid'] = await asyncio.to_thread(zajisti_fakturaci, rok, druh, x['mesic'],
                                                           x['odberatel'], x['dodavatel'])
                    f, stara, zmeneno = await asyncio.to_thread(zmen_fakturaci, x['fid'], k, nova,
                                                                user_id, user_name)
                except ValueError as ex:
                    ui.notify(str(ex), type='warning')
                    tx(update=[do_gridu(x)])
                    return
                except LookupError as ex:
                    ui.notify(str(ex), type='warning')
                    radky.pop(x['klic'], None)
                    tx(remove=[{'k': x['klic']}])
                    return
                except Exception as ex:
                    ui.notify(f'Uložení se nepodařilo: {ex}', type='negative')
                    tx(update=[do_gridu(x)])
                    return
                if zmeneno:
                    _log(f"Fakturace {DRUHY[druh].format(rok=rok)} — {x['mesic'] or '?'}. měsíc, {x['odberatel']} / "
                         f"{x['dodavatel']} — {POLE_FAKT[k]}: {_zobraz(stara) or '—'} → {_zobraz(f[k]) or '—'}")
                prevezmi(x, f)
                tx(update=[do_gridu(x)])

        async def klik(e):
            a = e.args
            x = radky.get((a.get('data') or {}).get('k'))
            if x is None or a.get('rowPinned'):
                return
            if a.get('colId') == 'log':
                try:
                    zaznamy = await asyncio.to_thread(historie, x['fid'], x['ids'])
                except Exception as ex:
                    ui.notify(f'Historii se nepodařilo načíst: {ex}', type='negative')
                    return
                nejvyssi = max([x['posledni'], *(z['id'] for z in zaznamy)])
                if nejvyssi > videno.get(x['klic'], 0):
                    videno[x['klic']] = nejvyssi
                    tx(update=[do_gridu(x)])
                    try:
                        await asyncio.to_thread(oznac_videno, user_id, [(x['klic'], nejvyssi)])
                    except Exception:
                        pass
                await _dialog_historie(host, f"Historie: {x['mesic'] or '?'}. měsíc, {x['odberatel'] or '—'} / "
                                             f"{x['dodavatel'] or '—'}", zaznamy, not mim)
            elif a.get('colId') == 'smazat' and mim and r['admin']:
                with host, ui.dialog() as dlg, ui.card():
                    ui.label('Smazat mimořádný řádek '
                             f"{x['odberatel'] or '—'} / {x['dodavatel'] or '—'}?").classes('font-semibold')
                    with ui.row().classes('w-full justify-end'):
                        ui.button('Zrušit', on_click=lambda: dlg.submit(False)).props('flat')
                        ui.button('Smazat', color='red', on_click=lambda: dlg.submit(True))
                ano = await dlg
                dlg.delete()
                if not ano:
                    return
                try:
                    f = await asyncio.to_thread(smaz_mimoradny, x['fid'])
                except LookupError:
                    f = None
                except Exception as ex:
                    ui.notify(f'Smazání se nepodařilo: {ex}', type='negative')
                    return
                if f:
                    _log(f"Fakturace {DRUHY['mim'].format(rok=rok)} — smazán řádek {f['mesic'] or '?'}. měsíc, "
                         f"{f['odberatel'] or '—'} / {f['dodavatel'] or '—'}, {_zobraz(f['kompenzace']) or '—'} Kč, "
                         f"Č.OOD {f['cislo_ood'] or '—'}, {f['poznamka'] or ''}")
                radky.pop(x['klic'], None)
                tx(remove=[{'k': x['klic']}])

        async def pridej():
            try:
                await asyncio.to_thread(pridej_mimoradny, rok, user_id, user_name)
            except Exception as ex:
                ui.notify(f'Řádek se nepodařilo přidat: {ex}', type='negative')
                return
            _log(f"Fakturace {DRUHY['mim'].format(rok=rok)} — nový řádek")
            ui.notify('Přidán prázdný řádek – vyplňte ho v tabulce.', position='bottom', timeout=1500)
            await prekresli()

        async def vse_videno():
            zaznamy = [(x['klic'], x['posledni']) for x in radky.values()
                       if x['posledni'] > videno.get(x['klic'], 0)]
            try:
                await asyncio.to_thread(oznac_videno, user_id, zaznamy)
            except Exception as ex:
                ui.notify(f'Nepodařilo se uložit: {ex}', type='negative')
                return
            for k, m in zaznamy:
                videno[k] = m
            tx(update=[do_gridu(radky[k]) for k, _ in zaznamy])

        with mista:
            if any(x['posledni'] > videno.get(x['klic'], 0) for x in radky.values()):
                ui.button('Označit vše jako viděné', icon='done_all', on_click=vse_videno).props('no-caps flat')
            if mim and muze:
                ui.button('Přidat řádek', icon='add', on_click=pridej).props('no-caps')
        grid.on('cellValueChanged', zmena)
        grid.on('cellClicked', klik)

    await prekresli()

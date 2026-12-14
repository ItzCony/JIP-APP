"""Modul Monitor — sledování cen konkurence ve čtyřech sestavách:

  • KUPI   (Kupi …-vše.xlsm,               list „porovnání")
  • MAKRO  (Makro-…-vše.xlsm,              listy „makro-akce" + „makro-ceny")
  • VO     (Monitor VO letáky …-vše.xlsb,  list „porovnání"; formáty z monitor_vo_sablona.xlsx)
  • TAMDA  (Porovnání tamda …-vše.xlsx,    list „porovnání"; jen .xlsx — formáty bere ze sešitu)

Princip je stejný jako u Sankcí → „Nedodávky dod. k vyjádření": nahraje se
týdenní sestava, nákupčí k řádkům píší vyjádření, kdokoliv s právem čtení
exportuje do XLSX. Data přibývají po týdnech, období nese každý řádek a
re-import stejného období dávku nahradí — vyjádření se zachovají (párují se
přes row_hash).

Rozdíl proti sankcím: hlavička každého monitoru je jiná (30–45 sloupců) a v
čase se mění. Ruční mapování sloupec→DB by tedy znamenalo čtyři schémata, která
se rozbijí při první úpravě exportu. Proto se celý řádek ukládá do JSON sloupce
`data` a sloupce gridu se berou z hlavičky POSLEDNÍHO importu (tabulka
`monitor_meta`). Přidaný/odebraný sloupec v souboru tak projde bez migrace.

Role (intranet_prava.py), pro každý monitor zvlášť:
  • monitor_<typ>_ctenar  – vidí sestavu, filtruje, exportuje.
  • monitor_<typ>_zadatel – navíc píše vyjádření.
  • monitor_<typ>_admin   – navíc import dat a mazání sestavy.
  • 'vse'                 – vše ve všech monitorech.
"""

from nicegui import ui, app
import intranet_data
import intranet_emaily
import intranet_logger
import intranet_notifikace
import intranet_sankce
import intranet_sankce_rozesilka
from intranet_ui_utils import prekryv_kolecko, refreshable_na_klienta
import datetime
import hashlib
import os
import inspect
import io
import re
import json
import unicodedata
import asyncio
import calendar
from collections import OrderedDict

# Sdílené helpery ze Sankcí — tenhle modul je jejich mladší sourozenec a nemá
# smysl je psát podruhé (čtení sešitu, export XLSX, audit, historie řádku).
_norm = intranet_sankce._norm
_f = intranet_sankce._f
_s = intranet_sankce._s
_cti_list_data = intranet_sankce._cti_list_data
_parse_obdobi_z_nazvu = intranet_sankce._parse_obdobi_z_nazvu
_obdobi_label = intranet_sankce._obdobi_label
_zobraz_historii = intranet_sankce._zobraz_historii
_nacti_upload = intranet_sankce_rozesilka._nacti_upload
zapis_audit = intranet_sankce.zapis_audit

_META_TABULKA = 'monitor_meta'
_SABLONA_TABULKA = 'monitor_sablona'
_SORT_TABULKA = intranet_data.MONITOR_SORT_TABULKA
_ROZESLANO_TABULKA = 'monitor_rozeslano'

# Sloupec s nákupním sortimentem. Listy ho pojmenovaly různě („nák-sort"
# v Kupi/VO/Tamda/makro-akce, „nak" v makro-ceny) — bereme první, který
# v hlavičce listu je. Kódy jsou napříč monitory stejné (CK, NP, DR, …),
# proto je i právo jedno společné, ne čtvero per monitor.
_SORT_KLICE = ('nak_sort', 'nak')
# Prázdná hodnota a #N/A = nezařazené zboží. Vidí ho jen správce monitoru.
_SORT_PRAZDNE = {'', '#n/a', 'n/a', '#nd', 'none', '-'}
# Kód „není k dispozici" (u Makra XX a #N/A ve sloupcích nák-sort/nak) se při načtení
# přepíše na tenhle text a řádek dostane příznak `_nedostupne`. Takové zboží
# nepatří jednomu nákupčímu, ale všem: vidí ho každý a Export dat ho přidá
# do souboru každého nákupčího.
_NEDOSTUPNE = 'není k dispozici'
_NAK_SLOUPEC = re.compile(r'nak(_|$)')

# ── Konfigurace monitorů ─────────────────────────────────────
# `listy`  – názvy listů v sešitu (porovnává se bez diakritiky a velikosti
#            písmen); importují se všechny, které v souboru jsou.
# `klic`   – sloupce, ze kterých se skládá row_hash (stabilní identita řádku
#            napříč re-importem téhož období). Berou se jen ty, které v hlavičce
#            opravdu jsou; když není žádný, hashuje se celý řádek.
# `pravidla` – plné znění termínů; ukazuje se v detailu monitoru.
MONITORY = OrderedDict([
    ('kupi', {
        'nazev': 'KUPI', 'emoji': '🛒', 'tabulka': 'monitor_kupi',
        'listy': ('porovnání',), 'klic': ('kod', 'k2', 'id', 'dodavatel'),
        'pravidla': (
            'Jednou týdně. Chodí každou středu do půlnoci na nákupní oddělení. '
            'Termín na odevzdání vyjádření od nákupu je do následujícího týdne '
            'v pondělí do 9:00 hod.'),
        'border': 'border-indigo-200', 'btn': 'bg-indigo-600 hover:bg-indigo-700',
    }),
    ('makro', {
        'nazev': 'MAKRO', 'emoji': '🏬', 'tabulka': 'monitor_makro',
        'listy': ('makro-akce', 'makro-ceny'), 'klic': ('kod', 'k2', 'ean', 'id'),
        # „XX" i „#N/A" ve sloupcích nákupčího = zboží není k dispozici (viz
        # _NEDOSTUPNE). Makro rozdělení dělá z XX =NA() a #N/A dává všem.
        'nedostupne': ('XX', '#N/A'),
        # Export dat podle „makro rozdělení.xlsm" — viz _rozdel_dle_makra.
        'export_dat_makrem': True,
        'pravidla': (
            'Jednou za 14 dní. Leták v PDF formě je na webu Makra od cca čtvrtku, '
            'tedy týden před platností letáku. Ceny na e-shopu Makra jsou následně '
            'změněny následující týden ve středu ráno. Sestava z IT oddělení bude '
            'dodána do druhého dne po středě, tedy do čtvrtka do 12:00 hodin. '
            'Nákup obdrží porovnání a monitor v ten stejný den do půlnoci. Termín '
            'na odevzdání s vyjádřením nákupního oddělení je do následujícího '
            'týdne v pondělí do 12:00 hod.'),
        'border': 'border-amber-200', 'btn': 'bg-amber-600 hover:bg-amber-700',
    }),
    ('vo', {
        'nazev': 'VO letáky', 'emoji': '📰', 'tabulka': 'monitor_vo',
        'listy': ('porovnání',), 'klic': ('kod', 'k2', 'id', 'dodavatel'),
        # Sestava chodí jako .xlsb, který styly nenese — formáty bere odsud.
        'sablona_xlsb': 'monitor_vo_sablona.xlsx',
        'pravidla': (
            'Jednou za měsíc. Podklady nákupní oddělení obdrží na přelomu měsíce, '
            'nejdéle do prvního kalendářního dne v měsíci. Termín zpracování '
            'podkladů nákupního oddělení je do 7. dne v každém měsíci. Tyto '
            'podklady zašle nákupní oddělení analytickému oddělení, které do '
            'druhého pracovního dne zpracuje zaslané podklady do xls formátu '
            'a zašle zpět na nákupní oddělení. Pokud to vyjde na víkend (sobota, '
            'neděle) nebo na svátek, pak se zaslání posouvá na následující první '
            'pracovní den po 8. dni v měsíci. Nákupní oddělení má následně '
            '5 pracovních dní na vyhodnocení.'),
        'border': 'border-emerald-200', 'btn': 'bg-emerald-600 hover:bg-emerald-700',
    }),
    ('tamda', {
        'nazev': 'TAMDA', 'emoji': '🛍️', 'tabulka': 'monitor_tamda',
        'listy': ('porovnání',), 'klic': ('id', 'kod_jip', 'k2'),
        'pravidla': (
            'Jednou za měsíc. IT stahuje vždy k pátému v měsíci a dále se jde '
            'zpracovat. Zasílá se na nákupní oddělení do desátého dne v měsíci. '
            'Je jedno, jaký den to obdrží. Jako nejpozdější termín pro vyjádření '
            'ze strany nákupního oddělení se vždy bere pondělí (jako „obdržení“) '
            '+ 3 pracovní dny. Tedy vždy první pondělí + 3 dny je jejich termín.'),
        # #N/A v nák-sort = není k dispozici (viz _NEDOSTUPNE).
        'nedostupne': ('#N/A',),
        # Jen .xlsx: formáty (netto, % marže…), CF i vzorce pro export nese
        # sešit sám. .xlsb styly nemá a grid by ukázal holá čísla (0,2448).
        'pripony': ('xlsx',),
        # Oznámení bez přílohy odkáže na stažení v exportu.
        'oznameni_export': True,
        # Hustší grid: písmo, šířky a výšky × 0,8 (jen obrazovka, export ne).
        'meritko': 0.8,
        'border': 'border-sky-200', 'btn': 'bg-sky-600 hover:bg-sky-700',
    }),
    # Jen archiv (sada „itesco" v ARCHIVY) — žádná sestava, grid ani vyjádření.
    ('itesco', {
        'nazev': 'iTesco', 'emoji': '🧺', 'jen_archiv': True,
        'border': 'border-red-200', 'btn': 'bg-red-600 hover:bg-red-700',
    }),
])

_VSE_OBD = '(všechna období)'


# ============================================================
# ==                  POMOCNÉ FUNKCE                        ==
# ============================================================

def _klic_sloupce(hlavicka) -> list:
    """Hlavička souboru → klíče pro JSON/grid. Názvy se normalizují (bez
    diakritiky, malá písmena, `_` místo mezer); duplicitní hlavičky — a ty mají
    všechny čtyři sestavy (Makro 2× „Kód", Tamda 2× „ID") — dostanou sufix _2."""
    klice, videno = [], {}
    for i, h in enumerate(hlavicka):
        txt = unicodedata.normalize('NFKD', _s(h).strip())
        txt = ''.join(c for c in txt if not unicodedata.combining(c)).lower()
        zaklad = ''.join(c if c.isalnum() else '_' for c in txt).strip('_')
        while '__' in zaklad:
            zaklad = zaklad.replace('__', '_')
        if not zaklad:
            zaklad = f'sl{i + 1}'
        videno[zaklad] = videno.get(zaklad, 0) + 1
        klice.append(zaklad if videno[zaklad] == 1 else f'{zaklad}_{videno[zaklad]}')
    return klice


def _row_hash(tabulka: str, list_nazev: str, obdobi: str, casti: list, poradi: int = 1) -> str:
    """Stabilní otisk řádku v rámci období — přes něj se při re-importu téhož
    období párují ručně zapsaná vyjádření.

    `poradi` je pořadí stejného klíče v souboru: totéž zboží je v monitorech
    běžně na víc řádcích (jiná prodejna, jiná akce), takže samotný klíč
    (Kód/K2/…) unikátní není a bez rozlišení by se řádky slévaly."""
    klic = '|'.join([tabulka, list_nazev, obdobi] + [_s(c) for c in casti] + [f'#{poradi}'])
    return hashlib.md5(klic.encode('utf-8')).hexdigest()


def _obdobi_z_nazvu(nazev: str) -> tuple:
    """Období z názvu souboru monitoru. Sankce mají v názvu rozsah „01.05 -15.05.2026",
    monitory jedno datum („Kupi 2026-09-16-vše") nebo měsíc („…VO letáky 2026-09-vše").
    Vrací (od_iso, do_iso) nebo (None, None)."""
    od, do = _parse_obdobi_z_nazvu(nazev)        # nejdřív formát ze sankcí
    if od and do:
        return od, do
    if not nazev:
        return None, None
    m = re.search(r'(20\d{2})[-_.](\d{1,2})[-_.](\d{1,2})', nazev)
    if m:
        try:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat(), d.isoformat()
        except ValueError:
            pass
    m = re.search(r'(\d{1,2})\.(\d{1,2})\.(20\d{2})', nazev)
    if m:
        try:
            d = datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return d.isoformat(), d.isoformat()
        except ValueError:
            pass
    m = re.search(r'(20\d{2})[-_.](\d{1,2})(?!\d)', nazev)     # celý měsíc
    if m:
        try:
            od = datetime.date(int(m.group(1)), int(m.group(2)), 1)
            do = (datetime.date(od.year + (od.month == 12), od.month % 12 + 1, 1)
                  - datetime.timedelta(days=1))
            return od.isoformat(), do.isoformat()
        except ValueError:
            pass
    return None, None


# ============================================================
# ==      ŠABLONA SEŠITU (vzorce, formáty, CF, šířky)       ==
# ============================================================
# Export má být 1:1 vůči zdroji. Nejlevnější cesta, jak toho dosáhnout, je
# nechat originál dělat práci za nás: při importu se sešit ořízne na hlavičku
# + první datový řádek a uloží se do `monitor_meta.sablona`. Ten zbytek nese
# všechno podstatné — styly, vzorce, podmíněné formátování, šířky sloupců,
# příčky. Export pak jen dosype řádky a vzorce přeloží na jejich čísla řádků.
# Zároveň si vytáhnu formáty čísel a CF pravidla pro zobrazení v gridu.
_ADRESAR = os.path.dirname(os.path.abspath(__file__))
_SABLONA_MAX = 8 * 1024 * 1024        # pojistka proti obřím sešitům v DB
_CHYBY_XL = {'#N/A', '#DIV/0!', '#VALUE!', '#REF!', '#NAME?', '#NUM!', '#NULL!'}
_CF_ZNAK = {'lessThan': '<', 'lessThanOrEqual': '<=', 'greaterThan': '>',
            'greaterThanOrEqual': '>=', 'equal': '==', 'notEqual': '!='}


def _paleta(wb) -> list:
    """Barvy motivu sešitu v pořadí, jak je čísluje `theme=` v buňkách.
    Excel prohazuje první dvě dvojice: 0=lt1, 1=dk1, 2=lt2, 3=dk2, pak
    accent1–6, hlink, folHlink — v XML jsou ale dk1, lt1, dk2, lt2, …"""
    import xml.etree.ElementTree as ET
    try:
        koren = ET.fromstring(wb.loaded_theme)
    except Exception:
        return []
    a = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
    schema = koren.find(f'.//{a}clrScheme')
    if schema is None:
        return []
    barvy = {}
    for el in schema:
        for c in el:
            hexa = c.get('lastClr') or c.get('val')
            if hexa and len(hexa) == 6:
                barvy[el.tag.replace(a, '')] = hexa.upper()
    poradi = ['lt1', 'dk1', 'lt2', 'dk2', 'accent1', 'accent2', 'accent3',
              'accent4', 'accent5', 'accent6', 'hlink', 'folHlink']
    return [barvy.get(n) for n in poradi]


def _odstin(hexa: str, tint: float) -> str:
    """Excelový tint: zesvětlení/ztmavení v HLS (stejně jako Excel a POI)."""
    import colorsys
    r, g, b = (int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    l = l * (1 + tint) if tint < 0 else l * (1 - tint) + tint
    return '%02X%02X%02X' % tuple(round(x * 255) for x in colorsys.hls_to_rgb(h, l, s))


def _barva(o, paleta: list = None):
    """openpyxl Color → '#RRGGBB', nebo None. Color.rgb vrací u theme/auto
    barev místo None hlášku descriptoru ("Values must be of type <class
    'str'>"). Ta je pravdivostně true, takže se z ní dřív skládalo CSS
    `#'str'>` a prohlížeč pravidlo zahodil — proto se dívám na `type`.
    Theme barvy se dopočtou z `paleta` (viz `_paleta`), bez ní se zahodí."""
    if o is None:
        return None
    typ = getattr(o, 'type', None)
    hexa = None
    if typ == 'rgb' and isinstance(o.rgb, str) and len(o.rgb) in (6, 8):
        hexa = o.rgb[-6:]
    elif typ == 'theme' and paleta and isinstance(o.theme, int) \
            and o.theme < len(paleta):
        hexa = paleta[o.theme]
    elif typ == 'indexed' and isinstance(o.indexed, int) and o.indexed < 64:
        from openpyxl.styles.colors import COLOR_INDEX
        hexa = COLOR_INDEX[o.indexed][-6:]
    if not hexa:
        return None
    try:
        int(hexa, 16)
    except ValueError:
        return None
    if o.tint:
        hexa = _odstin(hexa, o.tint)
    return '#' + hexa.upper()


def _bunka_styl(bunka, paleta: list = None) -> dict:
    """Statický styl buňky ze sešitu → CSS dict pro grid. Bílou výplň a černé
    písmo vynechávám — to grid kreslí tak jako tak a jen by to nafouklo meta."""
    s = {}
    f = bunka.fill
    if f is not None and f.patternType == 'solid':
        bg = _barva(f.fgColor, paleta)
        if bg and bg != '#FFFFFF':
            s['backgroundColor'] = bg
    font = bunka.font
    if font is not None:
        if font.b:
            s['fontWeight'] = 'bold'
        if font.i:
            s['fontStyle'] = 'italic'
        fg = _barva(font.color, paleta)
        if fg and fg != '#000000':
            s['color'] = fg
        if font.sz:
            s['fontSize'] = f'{round(font.sz * 4 / 3, 1)}px'   # body → px jako Excel při 100 %
    al = bunka.alignment.horizontal if bunka.alignment is not None else None
    if al in ('left', 'center', 'right'):
        s['textAlign'] = al
    return s


def _styly_radku(ws, paleta: list, bunky: dict) -> tuple:
    """Barvy po řádcích, které vzorový řádek 2 nezachytí (Makro: název bez
    výplně / fialový / žlutý, cena Stodůlky modrá jen u části řádků).
    Sloupci, kde se styl mezi řádky liší, nechá v `bunky` za základ jen to,
    co mají všechny řádky stejné; zbytek nese každý řádek sám.
    Vrací ({číslo řádku: {písmeno: css}}, {písmeno: [vlastnosti, co se liší]})."""
    from openpyxl.utils import get_column_letter
    # `_cells` přímo — iter_rows by u 20 tisíc řádků zakládal prázdné buňky.
    # Formátované prázdné řádky pod daty se nepočítají, import je stejně zahodí.
    plne = {r for (r, _), b in ws._cells.items() if r >= 2 and b.value not in (None, '')}
    cache, sloupce = {}, {}
    for (r, c), bunka in ws._cells.items():
        if r not in plne:
            continue
        klic = tuple(bunka._style)
        if klic not in cache:
            cache[klic] = _bunka_styl(bunka, paleta)
        sloupce.setdefault(c, {})[r] = klic
    radky, radkove = {}, {}
    for c, po_radcich in sloupce.items():
        # Různé XF můžou dát stejné css (liší se jen rámečkem apod.).
        ruzne = {json.dumps(cache[k], sort_keys=True): cache[k]
                 for k in set(po_radcich.values())}
        if len(ruzne) < 2:
            continue
        styly = list(ruzne.values())
        zaklad = {k: v for k, v in styly[0].items()
                  if all(s.get(k) == v for s in styly[1:])}
        pismeno = get_column_letter(c)
        if zaklad:
            bunky[pismeno] = zaklad
        else:
            bunky.pop(pismeno, None)
        radkove[pismeno] = sorted({k for s in styly for k in s} - set(zaklad))
        for r, klic in po_radcich.items():
            navic = {k: v for k, v in cache[klic].items() if k not in zaklad}
            if navic:
                radky.setdefault(r, {})[pismeno] = navic
    return radky, radkove


def _cf_pravidlo(r, paleta: list = None):
    """CF pravidlo z openpyxl → jednoduchý dict pro grid, nebo None (dataBary,
    barevné škály a pravidla bez viditelného formátu grid nekreslí — v exportu
    zůstanou, ty jedou přes šablonu). `prio`/`stop` nesou pořadí a stopIfTrue,
    podle nich `_cf_js` skládá styl stejně jako Excel."""

    dxf = getattr(r, 'dxf', None)
    if dxf is None:
        return None
    bg = _barva(dxf.fill.bgColor, paleta) if dxf.fill is not None else None
    fg = _barva(dxf.font.color, paleta) if dxf.font is not None else None
    tucne = bool(dxf.font.b) if dxf.font is not None else False
    if not (bg or fg or tucne):
        return None
    p = {'bg': bg, 'fg': fg, 'b': tucne, 'prio': r.priority or 0,
         'stop': bool(r.stopIfTrue)}
    if r.type == 'containsText' and r.text:
        return dict(p, op='contains', v=r.text)
    if r.type == 'cellIs' and r.formula:
        hod = [_f(x) for x in list(r.formula)[:2]]
        if hod[0] is None:
            return None
        return dict(p, op=r.operator, v=hod[0],
                    v2=hod[1] if len(hod) > 1 else None)
    return None


def _sablona_a_styly(raw: bytes, po_radcich: bool = True):
    """(bajty šablony | None, {norm(list): {'fmt': {písmeno: formát},
    'cf': {písmeno: [pravidla]}, 'hdr': {písmeno: css}, 'bunka': {písmeno:
    css}, 'sirka': {písmeno: px}, 'skryte': [písmena], 'vyska': [hlavička,
    řádek], 'radky': {řádek: {písmeno: css}}, 'radkove': {písmeno:
    [vlastnosti]}}}). Jen pro .xlsx/.xlsm — .xlsb styly nenese.
    `po_radcich=False` u přibalené šablony — její řádky nejsou importovaná data."""
    try:
        import openpyxl
        from openpyxl.utils import (column_index_from_string, get_column_letter,
                                    range_boundaries)
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=False)
    except Exception as e:
        print(f'[monitory] Šablonu nelze načíst ({e}) — export bude bez formátů.')
        return None, {}

    styly = {}
    paleta = _paleta(wb)
    for ws in wb.worksheets:
        fmt, cf, hdr, bunky = {}, {}, {}, {}
        for c in range(1, (ws.max_column or 0) + 1):
            pismeno = get_column_letter(c)
            f = ws.cell(2, c).number_format
            if f and f != 'General':
                fmt[pismeno] = f
            # Hlavička z řádku 1, statický styl dat ze vzorového řádku 2.
            h = _bunka_styl(ws.cell(1, c), paleta)
            if h:
                hdr[pismeno] = h
            b = _bunka_styl(ws.cell(2, c), paleta)
            if b:
                bunky[pismeno] = b
        for rng in ws.conditional_formatting:
            for r in rng.rules:
                pravidlo = _cf_pravidlo(r, paleta)
                if not pravidlo:
                    continue
                for sq in str(rng.sqref).split():
                    c1, _, c2, _ = range_boundaries(sq)
                    for c in range(c1, c2 + 1):
                        cf.setdefault(get_column_letter(c), []).append(pravidlo)
        # Priorita je v Excelu napříč celým listem — pravidla z různých
        # rozsahů na jednom sloupci se řadí podle ní, ne podle pořadí v XML.
        for pravidla in cf.values():
            pravidla.sort(key=lambda p: p['prio'])
        # Rozložení listu, ať grid vypadá jako sešit: šířky (Excel je má ve
        # znacích, znak = 7 px), skryté sloupce a výšky hlavičky a řádku
        # (body → px). Sousedy se stejnou šířkou drží openpyxl jako skupinu
        # min–max pod písmenem prvního z nich.
        pocet = ws.max_column or 0
        vychozi = round((ws.sheet_format.defaultColWidth or 9.14) * 7)
        sirka = {get_column_letter(c): vychozi for c in range(1, pocet + 1)}
        skryte = []
        for d in ws.column_dimensions.values():
            od = d.min or column_index_from_string(d.index)
            for c in range(od, min(d.max or od, pocet) + 1):
                if d.hidden or d.width == 0:
                    skryte.append(get_column_letter(c))
                elif d.width:
                    sirka[get_column_letter(c)] = round(d.width * 7)
        vyska = []
        for r in (1, 2):
            rd = ws.row_dimensions.get(r)
            vyska.append(round(((rd.height if rd is not None else None)
                                or ws.sheet_format.defaultRowHeight or 15) * 4 / 3))
        # `radky` jdou při importu do dat řádků (do meta by byly obří),
        # `radkove` zůstává v meta pro grid a export.
        radky, radkove = _styly_radku(ws, paleta, bunky) if po_radcich else ({}, {})
        styly[_norm(ws.title)] = {'fmt': fmt, 'cf': cf, 'hdr': hdr,
                                  'bunka': bunky, 'sirka': sirka,
                                  'skryte': skryte, 'vyska': vyska,
                                  'radky': radky, 'radkove': radkove,
                                  'hlavicka': [_s(ws.cell(1, c).value).strip()
                                               for c in range(1, (ws.max_column or 0) + 1)]}

        # Ořez na hlavičku + vzorový řádek. `_cells` sahám záměrně přímo —
        # delete_rows() přeskládává buňky po jedné a u 20 tisíc řádků to trvá
        # minuty, tohle je konstantní.
        ws._cells = {k: v for k, v in ws._cells.items() if k[0] <= 2}
        ws._current_row = 2
        for r in [x for x in ws.row_dimensions if x > 2]:
            del ws.row_dimensions[r]

    try:
        bio = io.BytesIO()
        wb.save(bio)
        data = bio.getvalue()
    except Exception as e:
        print(f'[monitory] Šablonu nelze uložit: {e}')
        return None, styly
    if len(data) > _SABLONA_MAX:
        print(f'[monitory] Šablona má {len(data)} B — neukládám.')
        return None, styly
    return data, styly


_MONITORY_DB_INIT_HOTOVO = False  # schéma jen jednou za běh procesu


def inicializace_monitor_db():
    """Čtyři tabulky monitorů + tabulka hlaviček. Volá se při startu."""
    global _MONITORY_DB_INIT_HOTOVO
    if _MONITORY_DB_INIT_HOTOVO:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        for spec in (s for s in MONITORY.values() if not s.get('jen_archiv')):
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {spec['tabulka']} (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    obdobi VARCHAR(60),
                    obdobi_od DATE, obdobi_do DATE,
                    list_nazev VARCHAR(60) NOT NULL DEFAULT '',
                    row_hash VARCHAR(40),
                    data JSON NOT NULL,
                    vyjadreni TEXT,
                    vyjadreni_by VARCHAR(255),
                    vyjadreni_at DATETIME DEFAULT NULL,
                    import_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    imported_by VARCHAR(255),
                    INDEX idx_obdobi (obdobi), INDEX idx_hash (row_hash),
                    INDEX idx_list (list_nazev)
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
            """)
        # Hlavičky: co který list naposledy přinesl (pořadí + popisky + čísla).
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_META_TABULKA} (
                tabulka VARCHAR(40) NOT NULL,
                list_nazev VARCHAR(60) NOT NULL,
                sloupce JSON NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                                    ON UPDATE CURRENT_TIMESTAMP,
                PRIMARY KEY (tabulka, list_nazev)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE "
                    "TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND "
                    "COLUMN_NAME='styly'", (_META_TABULKA,))
        if cur.fetchone()[0] == 0:
            cur.execute(f'ALTER TABLE {_META_TABULKA} ADD COLUMN styly JSON')
        # Prázdný sešit ze zdroje (hlavička + vzorový řádek) pro export 1:1.
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_SABLONA_TABULKA} (
                tabulka VARCHAR(40) NOT NULL PRIMARY KEY,
                pripona VARCHAR(10) NOT NULL,
                data LONGBLOB NOT NULL,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                                    ON UPDATE CURRENT_TIMESTAMP
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Číselník nákupních sortimentů — zdroj práv „monitor_sort_*".
        # Kódy se jen přidávají, nikdy nemažou (viz ziskej_sortimenty_monitoru).
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_SORT_TABULKA} (
                kod VARCHAR(20) NOT NULL PRIMARY KEY,
                popis VARCHAR(80) NOT NULL DEFAULT '',
                prvni_videno DATETIME DEFAULT CURRENT_TIMESTAMP,
                posledni_videno DATETIME DEFAULT CURRENT_TIMESTAMP
                                    ON UPDATE CURRENT_TIMESTAMP
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Kdo kdy rozeslal oznámení o období (zvoneček / Rozeslat vše).
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_ROZESLANO_TABULKA} (
                id INT AUTO_INCREMENT PRIMARY KEY,
                typ VARCHAR(20) NOT NULL,
                druh VARCHAR(10) NOT NULL,
                obdobi VARCHAR(60) NOT NULL,
                prijemcu INT NOT NULL DEFAULT 0,
                kdo VARCHAR(255),
                kdy DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_typ (typ, druh)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Archiv „bez OP" (viz ARCHIVY). Index (sada, datum) nese i id, takže
        # export s ORDER BY datum, id jde bez třídění.
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_ARCHIV_TABULKA} (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                sada VARCHAR(10) NOT NULL,
                datum DATE NOT NULL,
                misto VARCHAR(20) NOT NULL DEFAULT '',
                data JSON NOT NULL,
                imported_by VARCHAR(255),
                imported_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_sada_datum (sada, datum)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        conn.commit()
        cur.execute(f'SELECT COUNT(*) FROM {_SORT_TABULKA}')
        prazdny = cur.fetchone()[0] == 0
        cur.close()
        if prazdny:
            _backfill_sortimenty(conn)   # chyby polyká → příznak nastaví až další volání s daty
        else:
            _MONITORY_DB_INIT_HOTOVO = True
    except Exception as e:
        print(f'Chyba při inicializaci DB Monitorů: {e}')
    finally:
        conn.close()


def _backfill_sortimenty(conn):
    """Jednorázově: kódy z už naimportovaných dat, ať se nemusí reimportovat."""
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT tabulka, list_nazev, sloupce FROM {_META_TABULKA}')
        listy = cur.fetchall()
        kody = set()
        for tabulka, list_nazev, sloupce in listy:
            try:
                sl = json.loads(sloupce) if isinstance(sloupce, str) else (sloupce or [])
            except Exception:
                continue
            klic = _sort_klic(sl)
            if not klic:
                continue
            cur.execute(
                f"SELECT DISTINCT JSON_UNQUOTE(JSON_EXTRACT(data, %s)) "
                f"FROM {tabulka} WHERE list_nazev=%s", (f'$.{klic}', list_nazev))
            kody |= {_sort_kod(v) for (v,) in cur.fetchall()}
        cur.close()
        kody = {k for k in kody if k}
        if not kody:
            return
        cur = conn.cursor()
        cur.executemany(f'INSERT IGNORE INTO {_SORT_TABULKA} (kod) VALUES (%s)',
                        [(k,) for k in sorted(kody)])
        conn.commit()
        cur.close()
        intranet_data.zneplatni_cache_sortimentu()
        print(f'[monitory] Číselník sortimentů doplněn z dat: {len(kody)} kódů.')
    except Exception as e:
        print(f'[monitory] Backfill sortimentů selhal: {e}')


def _uloz_meta(tabulka: str, list_nazev: str, sloupce: list, styly: dict = None):
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(
            f'INSERT INTO {_META_TABULKA} (tabulka,list_nazev,sloupce,styly) '
            f'VALUES (%s,%s,%s,%s) '
            f'ON DUPLICATE KEY UPDATE sloupce=VALUES(sloupce), styly=VALUES(styly)',
            (tabulka, list_nazev, json.dumps(sloupce, ensure_ascii=False),
             json.dumps(styly, ensure_ascii=False) if styly else None))
        conn.commit()
        cur.close()
    finally:
        conn.close()


def _uloz_sablonu(tabulka: str, pripona: str, data: bytes):
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(
            f'INSERT INTO {_SABLONA_TABULKA} (tabulka,pripona,data) VALUES (%s,%s,%s) '
            f'ON DUPLICATE KEY UPDATE pripona=VALUES(pripona), data=VALUES(data)',
            (tabulka, pripona, data))
        conn.commit()
        cur.close()
    finally:
        conn.close()


def _smaz_sablonu(tabulka: str):
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {_SABLONA_TABULKA} WHERE tabulka=%s', (tabulka,))
        conn.commit()
        cur.close()
    finally:
        conn.close()


def _nacti_sablonu(tabulka: str):
    """(bajty, přípona) posledního importovaného sešitu, nebo (None, None)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return None, None
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT data, pripona FROM {_SABLONA_TABULKA} WHERE tabulka=%s',
                    (tabulka,))
        r = cur.fetchone()
        cur.close()
        return (r[0], r[1]) if r else (None, None)
    finally:
        conn.close()


def _nacti_styly(tabulka: str) -> dict:
    """{list_nazev: {'fmt': {…}, 'cf': {…}}} z posledního importu."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT list_nazev, styly FROM {_META_TABULKA} WHERE tabulka=%s',
                    (tabulka,))
        out = {}
        for ln, st in cur.fetchall():
            if not st:
                continue
            try:
                out[ln] = json.loads(st) if isinstance(st, str) else st
            except Exception:
                pass
        cur.close()
        return out
    finally:
        conn.close()


def _nacti_meta(tabulka: str) -> dict:
    """{list_nazev: [{'k','h','num'}, …]} podle posledního importu."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT list_nazev, sloupce FROM {_META_TABULKA} WHERE tabulka=%s',
                    (tabulka,))
        out = {}
        for ln, sl in cur.fetchall():
            try:
                out[ln] = json.loads(sl) if isinstance(sl, str) else sl
            except Exception:
                pass
        cur.close()
        return out
    finally:
        conn.close()


def _posledni_nahrani(typ: str) -> str:
    """„Naposledy nahráno …" — nejnovější import monitoru i jeho archivu bez OP.
    Import maže a znovu vkládá, takže nejvyšší id = poslední nahrání."""
    spec = MONITORY[typ]
    sady = [s for s, sp in ARCHIVY.items() if sp['monitor'] == typ]
    dotazy = []
    if not spec.get('jen_archiv'):
        dotazy.append((f'SELECT import_at FROM {spec["tabulka"]} '
                       'ORDER BY id DESC LIMIT 1', ()))
    if sady:
        dotazy.append((f'SELECT imported_at FROM {_ARCHIV_TABULKA} WHERE id = '
                       f'(SELECT MAX(id) FROM {_ARCHIV_TABULKA} WHERE sada IN '
                       f'({",".join(["%s"] * len(sady))}))', tuple(sady)))
    conn = intranet_data.get_db_connection()
    if not conn:
        return ''
    try:
        cur = conn.cursor()
        radky = []
        for sql, params in dotazy:
            cur.execute(sql, params)
            radky += [r for r in cur.fetchall() if r[0]]
        cur.close()
    except Exception as e:
        print(f'[monitory] Poslední nahrání ({typ}): {e}')
        return ''
    finally:
        conn.close()
    if not radky:
        return 'Zatím nic nenahráno.'
    return f'Naposledy nahráno {max(radky)[0]:%d.%m.%Y %H:%M}'


def _nacti(tabulka: str, list_nazev: str = None, obdobi: str = None) -> list:
    """Řádky sestavy: JSON `data` rozbalené do plochého dictu pro grid."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        sql = (f'SELECT id,obdobi,list_nazev,row_hash,data,vyjadreni,vyjadreni_by,'
               f'vyjadreni_at FROM {tabulka} WHERE 1=1')
        params = ()
        if list_nazev:
            sql += ' AND list_nazev=%s'
            params += (list_nazev,)
        if obdobi:
            sql += ' AND obdobi=%s'
            params += (obdobi,)
        sql += ' ORDER BY obdobi_od DESC, id ASC'
        cur.execute(sql, params)
        nedostupne = next((s.get('nedostupne') for s in MONITORY.values()
                           if s.get('tabulka') == tabulka), None)
        rows = []
        for r in cur.fetchall():
            try:
                data = json.loads(r['data']) if isinstance(r['data'], str) else (r['data'] or {})
            except Exception:
                data = {}
            radek = dict(data)
            if nedostupne:
                for k, v in data.items():
                    if _NAK_SLOUPEC.match(k) and _s(v).strip().upper() in nedostupne:
                        radek[k] = _NEDOSTUPNE
                # Všem patří jen podle sloupce, kterým se dělí (u Makra nak-sort
                # / nak) — #N/A v jiném sloupci nákupčího (nak_2) řádek nikomu nepřidá.
                k_sort = next((k for k in _SORT_KLICE if k in data), None)
                if k_sort and radek.get(k_sort) == _NEDOSTUPNE:
                    radek['_nedostupne'] = True
            radek.update({
                'id': r['id'], 'obdobi': r['obdobi'], 'list_nazev': r['list_nazev'],
                'row_hash': r['row_hash'], 'vyjadreni': r['vyjadreni'] or '',
                'vyjadreni_by': r['vyjadreni_by'] or '',
                'vyjadreni_at': r['vyjadreni_at'].strftime('%d.%m.%Y %H:%M')
                                if r['vyjadreni_at'] else '',
            })
            rows.append(radek)
        cur.close()
        return rows
    finally:
        conn.close()


def _seznam_obdobi(tabulka: str, list_nazev: str = None) -> list:
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor()
        sql = f'SELECT obdobi FROM {tabulka} WHERE obdobi IS NOT NULL'
        params = ()
        if list_nazev:
            sql += ' AND list_nazev=%s'
            params = (list_nazev,)
        cur.execute(sql + ' GROUP BY obdobi, obdobi_od ORDER BY obdobi_od DESC', params)
        return [r[0] for r in cur.fetchall() if r[0]]
    finally:
        conn.close()


# ============================================================
# ==                       IMPORT                           ==
# ============================================================

def _importuj_sync(raw: bytes, typ: str, obdobi: str, od_iso: str, do_iso: str,
                   user_name: str, pokrok=None, nazev_souboru: str = '') -> tuple:
    """Naimportuje VŠECHNY listy monitoru ze sešitu. Dávku daného období
    nahradí, vyjádření se zachovají (párování přes row_hash).
    Vrací (počet_řádků, seznam_listů, chyba|None)."""
    spec = MONITORY[typ]
    tabulka = spec['tabulka']
    celkem, hotove = 0, []

    # Šablona pro export 1:1. .xlsb openpyxl neotevře a pyxlsb styly nečte —
    # u monitorů s přibalenou šablonou (převod originálu do .xlsx) se formáty,
    # barvy i CF vezmou z ní, jinak zůstane export bez formátů.
    pripona = (nazev_souboru.rsplit('.', 1)[-1] or '').lower()
    if spec.get('pripony') and pripona not in spec['pripony']:
        return 0, [], (f'Monitor {spec["nazev"]} se nahrává jen jako '
                       f'{" / ".join("." + p for p in spec["pripony"])} — '
                       f'otevřete sestavu v Excelu a uložte ji jako sešit .xlsx.')
    styly_listu, sablona_xlsb = {}, None
    if pripona in ('xlsx', 'xlsm'):
        sablona, styly_listu = _sablona_a_styly(raw)
        if sablona:
            _uloz_sablonu(tabulka, pripona, sablona)
    elif spec.get('sablona_xlsb'):
        try:
            with open(os.path.join(_ADRESAR, spec['sablona_xlsb']), 'rb') as f:
                sablona_xlsb, styly_listu = _sablona_a_styly(f.read(), po_radcich=False)
        except OSError as e:
            print(f'[monitory] Přibalená šablona chybí ({e}) — import bez formátů.')

    conn = intranet_data.get_db_connection()
    if not conn:
        return 0, [], 'Chyba připojení k databázi.'
    try:
        for idx, nazev_listu in enumerate(spec['listy']):
            def _dil(x, _i=idx):
                if pokrok:
                    pokrok((_i + x) / max(len(spec['listy']), 1))

            header, rows_iter, chyba = _cti_list_data(raw, _dil, list_nazev=nazev_listu)
            if chyba:
                # Makro má dva listy; když v souboru jeden chybí, není to chyba
                # celého importu — jen se nenaimportuje.
                if len(spec['listy']) > 1:
                    continue
                return 0, [], chyba

            klice = _klic_sloupce(header)
            popisky = [_s(h).strip() or k for h, k in zip(header, klice)]
            zaznamy, cisla = [], {k: [0, 0] for k in klice}   # [číselných, neprázdných]
            klic_idx = [i for i, k in enumerate(klice) if k in spec['klic']]
            poradi = {}      # klíč řádku → kolikátý výskyt v souboru
            k_sort = next((k for k in _SORT_KLICE if k in klice), None)
            sorty = set()    # kódy sortimentů viděné v tomhle listu

            # `styly_listu` je klíčované normalizovaným názvem listu v sešitu;
            # u jednolistých monitorů („DATA") se název hledá volně, tak vezmu
            # ten jediný, co tam je.
            st = styly_listu.get(_norm(nazev_listu))
            if st is None and len(styly_listu) == 1:
                st = next(iter(styly_listu.values()))
            # Barvy po řádcích (u přibalené šablony prázdné) — do meta nejdou,
            # nesou je data řádků.
            radky_st = st.pop('radky', None) if st else None
            pole = {_pismeno(i + 1): k for i, k in enumerate(klice)}

            # Read-only list vrací i prázdné řádky → pořadí = číslo řádku v sešitu.
            for cislo, r in enumerate(rows_iter, start=2):
                if r is None or all(c is None or c == '' for c in r):
                    continue
                data = {}
                for i, k in enumerate(klice):
                    v = r[i] if i < len(r) else None
                    if v is None or v == '':
                        continue
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        data[k] = v
                        cisla[k][0] += 1
                        cisla[k][1] += 1
                    else:
                        txt = _s(v).strip()
                        if not txt:
                            continue
                        data[k] = txt
                        # Chyba vzorce o typu sloupce nerozhoduje — Makro má
                        # #N/A ve 40 % řádků a marže by jinak byly „text".
                        if txt in _CHYBY_XL:
                            continue
                        cisla[k][1] += 1
                        if _f(txt) is not None:
                            cisla[k][0] += 1
                if not data:
                    continue
                # Styl řádku pod `_styl` — {klíč sloupce: css}; hash ho nezahrnuje,
                # takže přebarvení v sešitu vyjádření neodpojí.
                rs = radky_st.get(cislo) if radky_st else None
                if rs:
                    data['_styl'] = {pole[p]: css for p, css in rs.items() if p in pole}
                if k_sort:
                    sorty.add(_sort_kod(data.get(k_sort)))
                casti = ([r[i] if i < len(r) else '' for i in klic_idx] if klic_idx
                         else [data.get(k, '') for k in klice])
                ck = '|'.join(_s(c) for c in casti)
                poradi[ck] = poradi.get(ck, 0) + 1
                zaznamy.append((_row_hash(tabulka, nazev_listu, obdobi, casti, poradi[ck]),
                                json.dumps(data, ensure_ascii=False, default=str)))

            if not zaznamy:
                if len(spec['listy']) > 1:
                    continue
                return 0, [], f'List „{nazev_listu}" neobsahuje žádné datové řádky.'

            cur = conn.cursor(dictionary=True)
            cur.execute(f'SELECT row_hash,vyjadreni,vyjadreni_by,vyjadreni_at FROM {tabulka} '
                        f'WHERE obdobi=%s AND list_nazev=%s', (obdobi, nazev_listu))
            zachov = {x['row_hash']: x for x in cur.fetchall()}
            cur.close()

            cur2 = conn.cursor()
            cur2.execute(f'DELETE FROM {tabulka} WHERE obdobi=%s AND list_nazev=%s',
                         (obdobi, nazev_listu))
            davka = []
            for rh, js in zaznamy:
                z = zachov.get(rh, {})
                davka.append((obdobi, od_iso or None, do_iso or None, nazev_listu, rh, js,
                              z.get('vyjadreni'), z.get('vyjadreni_by'),
                              z.get('vyjadreni_at'), user_name))
            cur2.executemany(
                f'INSERT INTO {tabulka} (obdobi,obdobi_od,obdobi_do,list_nazev,row_hash,'
                f'data,vyjadreni,vyjadreni_by,vyjadreni_at,imported_by) '
                f'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)', davka)
            conn.commit()
            cur2.close()

            if sablona_xlsb:
                # Přibalená šablona platí jen pro hlavičku, ze které vznikla —
                # styly i export jdou po pozici sloupce, posunutý sloupec by
                # dostal cizí formát.
                def _hl(seznam):
                    hl = [_norm(_s(h).strip()) for h in seznam]
                    while hl and not hl[-1]:
                        hl.pop()
                    return hl
                if st and _hl(st.get('hlavicka', [])) == _hl(header):
                    _uloz_sablonu(tabulka, 'xlsx', sablona_xlsb)
                else:
                    # Stará šablona v DB by v exportu nalila data pod cizí nadpisy.
                    print(f'[monitory] Hlavička „{nazev_listu}" neodpovídá přibalené '
                          f'šabloně — import bez formátů, aktualizuj {spec["sablona_xlsb"]}.')
                    _smaz_sablonu(tabulka)
                    st = None
            _uloz_meta(tabulka, nazev_listu, [
                {'k': k, 'h': h, 'num': cisla[k][1] > 0 and cisla[k][0] >= cisla[k][1] * 0.8}
                for k, h in zip(klice, popisky)
            ], st)
            _uloz_sortimenty(sorty)
            celkem += len(davka)
            hotove.append(nazev_listu)

        if not hotove:
            listy = '" / „'.join(spec['listy'])
            return 0, [], f'Soubor neobsahuje list „{listy}".'
        if pokrok:
            pokrok(1.0)
        return celkem, hotove, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, [], f'Chyba zápisu do databáze: {e}'
    finally:
        conn.close()


def _smaz_data(tabulka: str, obdobi=None) -> tuple:
    """Nevratně smaže sestavu (celou, nebo jedno období) i s historií změn."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0, 'Chyba připojení k databázi.'
    try:
        cur = conn.cursor()
        if obdobi is None:
            cur.execute(f'SELECT COUNT(*) FROM {tabulka}')
            pocet = cur.fetchone()[0]
            cur.execute('DELETE FROM sankce_audit WHERE tabulka=%s', (tabulka,))
            cur.execute(f'DELETE FROM {tabulka}')
        else:
            cur.execute(f'SELECT COUNT(*) FROM {tabulka} WHERE obdobi=%s', (obdobi,))
            pocet = cur.fetchone()[0]
            cur.execute(
                'DELETE FROM sankce_audit WHERE tabulka=%s AND row_hash IN '
                f'(SELECT row_hash FROM {tabulka} WHERE obdobi=%s)', (tabulka, obdobi))
            cur.execute(f'DELETE FROM {tabulka} WHERE obdobi=%s', (obdobi,))
        conn.commit()
        cur.close()
        return pocet, None
    except Exception as e:
        return 0, f'Chyba mazání: {e}'
    finally:
        conn.close()


# ============================================================
# ==        ARCHIV BEZ OP (Kupi, Makro, Makro promo)        ==
# ============================================================
# Surová data z webu se jen kumulují pod sebe a exportují za období; v aplikaci
# je jen náhled po importech a stránkách. Sloupce souboru se berou podle POŘADÍ — názvy se mezi exporty
# liší („nak"/„nák", u Makra chybí název „EAN (vnitřní):"). Datum importu (u Makra
# i pobočka z názvu souboru) se v exportu přidá na konec, jako v ručním archivu.
_ARCHIV_TABULKA = 'monitor_bez_op'
_EXCEL_MAX_RADKU = 1_048_575          # list Excelu minus hlavička
_POBOCKY = ('Ostrava', 'Praha')
ARCHIVY = OrderedDict([
    ('kupi', {'monitor': 'kupi', 'nazev': 'Kupi', 'list': 'Monitor-Kupi',
              'sloupce': ['Kód', 'Název', 'Název karty 2', 'Kód 2', 'NCK3', 'Dodavatel',
                          'Dodavatel-popis', 'nák', 'Bežná cena', 'akce s DPH', 'koef',
                          'poznámka', 'Prodejna'],
              'navic': ['datum'],
              # Archiv drží jen zboží v akci (vyplněná Prodejna) — ~1 000 z 30 000 řádků.
              'povinny': 12,
              # Vzor má výchozí písmo Arial CE 10, ceny a koef 12 b s formátem čísla.
              'font': 'Arial CE', 'pismo': 10,
              'formaty': {4: ('General', 'right'), 8: ('#,##0.00', None, 12),
                          9: ('#,##0.00', None, 12), 10: ('0.0000', None, 12)},
              # Hlavička exportu: (výška řádku, [(šířka sloupce, styl z _styly_hlavicky)])
              'hlavicka': (24.75, [(10.71, 'kupi_ram'), (30.71, 'kupi_ram'), (20.71, 'kupi_ram'),
                                   (10.71, 'kupi_ram'), (8.71, 'kupi_ram_vpravo'),
                                   (10.71, 'kupi_ram'), (30.71, 'kupi_ram'), (3.86, 'kupi_modra'),
                                   (11.71, 'kupi_fialova'), (13.86, 'kupi_fialova'),
                                   (14.14, 'kupi_fialova12'), (39, 'kupi_fialova12'),
                                   (28.43, 'kupi_fialova'), (10.14, 'kupi_fialova')])}),
    # Ve vzorovém archivu je mezi „bez" a „DPH" pevná mezera ( ) — exporty ji drží taky.
    ('makro', {'monitor': 'makro', 'nazev': 'Makro', 'list': 'Worksheet',
               'sloupce': ['kód', 'Množství', 'MJ', 'Název položky', 'Cena za kus bez DPH',
                           'Cena za kus s DPH', 'Cena za jednotku bez DPH',
                           'Cena za jednotku s DPH', 'Cena za balení bez DPH',
                           'Cena za balení s DPH', 'EAN (vnitřní):', 'EAN:',
                           'Oblíbený sortiment', 'Akční zboží', 'Platnost akce do'],
               # Ve vzoru je „staženo z webu" text rrrr-mm-dd (formát @), ne datum.
               'navic': ['staženo z webu', 'makro'], 'pobocka': True, 'datum_text': True,
               'hlavicka': (50.25, [(8.29, 'makro_zluta10'), (3, 'makro_zluta8'),
                                    (3.57, 'makro_zluta8'), (77.14, 'makro_zluta10'),
                                    (14.29, 'makro_zluta_stred')]
                            + [(2.57, 'makro_stred')] * 5 + [(2.57, 'makro')] * 4
                            + [(15.57, 'makro_stred'), (15.14, 'makro_stred'), (16.14, 'makro')]),
               'autosirka': True}),
    ('promo', {'monitor': 'makro', 'nazev': 'Promo', 'list': 'promo',
               'sloupce': ['Kód zboží', 'URL', 'Název položky', 'EAN', 'bal', 'Cena za kus',
                           'Cena za balení', 'Cena za jednotku', 'Množ. sleva',
                           'Množ. sleva/kus'],
               'navic': ['staženo z webu', 'makro'], 'pobocka': True, 'datum_text': True,
               'hlavicka': (None, [(13.14, 'promo_ram'), (2.43, 'promo_ram'), (66.71, 'promo_ram'),
                                   (1, 'promo')] + [(1, 'promo_ram')] * 5
                            + [(15.57, 'promo_ram'), (14.71, 'makro_stred'), (12, 'makro')]),
               'autosirka': True}),
    # iTesco (vzor „itesco.xlsx"): hlavička začíná „Kategorie", výchozí písmo sešitu
    # Calibri 12, Cena (text) zarovnaná vpravo s formátem Kč, datum v krátkém formátu
    # Excelu (č. 14) a sloupec „datum" v hlavičce bez stylu.
    ('itesco', {'monitor': 'itesco', 'nazev': 'iTesco', 'list': 'data', 'prvni': 'kategorie',
                'sloupce': ['Kategorie', 'Název položky', 'Cena', 'Cena za jednotku', 'Akce',
                            'Cena AKCE', 'Kód zboží', 'URL'],
                'navic': ['datum'], 'soubor': 'iTesco',
                'pismo': 12, 'format_data': 'mm-dd-yy',
                'formaty': {2: ('#,##0.00\\ "Kč"', 'right')},
                'hlavicka': (None, [(29, 'itesco'), (89.75, 'itesco'), (10.25, 'itesco'),
                                    (14, 'itesco'), (39.125, 'itesco'), (12.125, 'itesco'),
                                    (3.5, 'itesco'), (4.375, 'itesco'), (10.125, None)])}),
])


def _styly_hlavicky() -> dict:
    """Styly buněk hlavičky exportu bez OP okopírované ze vzorových archivů
    („Kupi 2024-2026.xlsx", „Archiv Makro akce i běžné ceny 2026.xlsx", „itesco.xlsx")."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    t = Side(style='thin')
    ram = Border(left=t, right=t, top=t, bottom=t)
    zluta = PatternFill('solid', fgColor='FFFFFF00')

    def al(vodorovne=None, zalom=None):
        return Alignment(horizontal=vodorovne, vertical='top', wrap_text=zalom)

    def arial(velikost, barva):
        return Font(name='Arial CE', size=velikost, bold=True, color=barva)

    def calibri(velikost=11, tucne=False):
        return Font(name='Calibri', size=velikost, bold=tucne, color=None if tucne else 'FF000000')

    return {
        'kupi_ram': dict(font=arial(10, '0000FF'), alignment=al('left'), border=ram),
        'kupi_ram_vpravo': dict(font=arial(10, '0000FF'), alignment=al('right'), border=ram),
        'kupi_modra': dict(font=arial(10, '0000FF'), alignment=al('left')),
        'kupi_fialova': dict(font=arial(10, '7030A0'), alignment=al()),
        'kupi_fialova12': dict(font=arial(12, '7030A0'), alignment=al()),
        'makro_zluta10': dict(font=calibri(10), alignment=al(zalom=True), fill=zluta),
        'makro_zluta8': dict(font=calibri(8), alignment=al(zalom=True), fill=zluta),
        'makro_zluta_stred': dict(font=calibri(), alignment=al('center', True), fill=zluta),
        'makro_stred': dict(font=calibri(), alignment=al('center', True)),
        'makro': dict(font=calibri(), alignment=al(zalom=True)),
        'promo_ram': dict(font=calibri(tucne=True), alignment=al('center'), border=ram),
        'promo': dict(font=calibri(tucne=True), alignment=al('center')),
        'itesco': dict(font=calibri(tucne=True), alignment=al('center'), border=ram),
    }


def _archiv_radky(raw: bytes, sady: list) -> tuple:
    """(sada, seznam řádků jako JSON, chyba|None) z prvního listu sešitu. Sadu
    pozná podle počtu sloupců hlavičky (Makro 15 × Promo 10) a jejího začátku
    (`prvni`, výchozí „kód")."""
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:
        return None, [], f'Soubor nelze otevřít: {e}'
    try:
        rows = wb.worksheets[0].iter_rows(values_only=True)
        hlavicka = list(next(rows, None) or [])
        while hlavicka and hlavicka[-1] is None:
            hlavicka.pop()
        sada = next((s for s in sady if len(ARCHIVY[s]['sloupce']) == len(hlavicka)
                     and _norm(hlavicka[0]).startswith(ARCHIVY[s].get('prvni', 'kod'))), None)
        if sada is None:
            cekam = ' nebo '.join(f'„{ARCHIVY[s]["sloupce"][0]}…" v počtu '
                                  f'{len(ARCHIVY[s]["sloupce"])} ({ARCHIVY[s]["nazev"]})'
                                  for s in sady)
            return None, [], (f'Soubor nemá známou strukturu: čekám sloupce začínající '
                              f'{cekam}, v souboru je {len(hlavicka)}.')
        spec = ARCHIVY[sada]
        n = len(spec['sloupce'])
        povinny = spec.get('povinny')
        vysledek = []
        for r in rows:
            r = list(r[:n]) + [None] * (n - len(r))
            if all(v in (None, '') for v in r) or (povinny is not None and r[povinny] in (None, '')):
                continue
            vysledek.append(json.dumps(r, ensure_ascii=False, default=str))
        return sada, vysledek, None
    finally:
        wb.close()


def _archiv_import_sync(raw: bytes, sady: list, datum_iso: str, nazev_souboru: str,
                        user_name: str) -> tuple:
    """Přidá řádky souboru do archivu té sady (z `sady`), jejíž strukturu má.
    Stejná sada + datum (+ pobočka) se nahradí, ať dvojí nahrání téhož souboru
    nezdvojí data. Vrací (sada, přidáno, nahrazeno, pobočka, chyba|None)."""
    try:
        datum = datetime.date.fromisoformat(datum_iso or '')
    except ValueError:
        return None, 0, 0, '', 'Zadejte platné datum.'
    sada, radky, chyba = _archiv_radky(raw, sady)
    if chyba:
        return sada, 0, 0, '', chyba
    pobocka = ''
    if ARCHIVY[sada].get('pobocka'):
        pobocka = next((p for p in _POBOCKY if _norm(p) in _norm(nazev_souboru)), '')
        if not pobocka:
            return sada, 0, 0, '', (f'Z názvu souboru „{nazev_souboru}" nejde poznat Makro '
                                    f'({" / ".join(_POBOCKY)}).')
    if not radky:
        return sada, 0, 0, pobocka, 'Soubor neobsahuje žádné řádky k uložení.'

    conn = intranet_data.get_db_connection()
    if not conn:
        return sada, 0, 0, pobocka, 'Chyba připojení k databázi.'
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {_ARCHIV_TABULKA} WHERE sada=%s AND datum=%s AND misto=%s',
                    (sada, datum, pobocka))
        nahrazeno = cur.rowcount
        sql = (f'INSERT INTO {_ARCHIV_TABULKA} (sada, datum, misto, data, imported_by) '
               'VALUES (%s,%s,%s,%s,%s)')
        for i in range(0, len(radky), 5000):   # po dávkách kvůli max_allowed_packet
            cur.executemany(sql, [(sada, datum, pobocka, d, user_name)
                                  for d in radky[i:i + 5000]])
        conn.commit()
        cur.close()
        return sada, len(radky), nahrazeno, pobocka, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return sada, 0, 0, pobocka, f'Chyba zápisu do databáze: {e}'
    finally:
        conn.close()


def _archiv_sort_idx(sada: str):
    """Pozice sloupce nákupního sortimentu v řádku archivu, nebo None (Makro, Promo)."""
    return next((i for i, s in enumerate(ARCHIVY[sada]['sloupce'])
                 if _norm(s) in _SORT_KLICE), None)


def _archiv_export_sync(sada: str, od_iso: str, do_iso: str, povolene=None,
                        po_nakupcich: bool = False) -> tuple:
    """(bajty .xlsx, počet řádků, chyba|None). Řádky jdou z DB proudem rovnou do
    write-only sešitu — rok Makra má ~700 tisíc řádků a v paměti by se nevešel.
    `povolene` = kódy sortimentů nákupčího; None = správce, bez filtru.
    `po_nakupcich` = Export dat: místo jednoho .xlsx vrátí ZIP se sešitem pro
    každý kód sortimentu (limit řádků Excelu pak platí na sešit, ne na celek)."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    from openpyxl.utils.indexed_list import IndexedList
    spec = ARCHIVY[sada]
    i_sort = _archiv_sort_idx(sada)
    if povolene is not None and (i_sort is None or not povolene):
        return None, 0, 'Nemáte přiřazený nákupní sortiment pro tento export.'
    if po_nakupcich and i_sort is None:
        return None, 0, 'Archiv nemá sloupec nákupčího — po nákupčích rozdělit nejde.'
    podminka = f'FROM {_ARCHIV_TABULKA} WHERE sada=%s AND datum BETWEEN %s AND %s'
    params = (sada, od_iso, do_iso)
    conn = intranet_data.get_db_connection()
    if not conn:
        return None, 0, 'Chyba připojení k databázi.'
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT COUNT(*) {podminka}', params)
        pocet = cur.fetchone()[0]
        cur.close()
        if not pocet:
            return None, 0, 'Za zvolené období nejsou žádná data.'
        if pocet > _EXCEL_MAX_RADKU and not po_nakupcich:
            return None, pocet, (f'{pocet} řádků se do jednoho listu Excelu nevejde '
                                 f'— zužte období.')
        vyska, sloupce = spec['hlavicka']
        styly = _styly_hlavicky()
        pismo = spec.get('font', 'Calibri')

        def _novy_sesit():
            wb = Workbook(write_only=True)
            if spec.get('pismo'):
                # Výchozí písmo sešitu (font č. 0) — buňky bez stylu ho dědí, takže
                # se nemusí stylovat statisíce datových buněk po jedné. scheme=minor
                # by z jiného písma než Calibri udělalo písmo motivu (Calibri).
                wb._fonts = IndexedList([Font(name=pismo, sz=spec['pismo'], family=2,
                                              scheme='minor' if pismo == 'Calibri' else None)])
            ws = wb.create_sheet(spec['list'])
            ws.freeze_panes = 'A2'
            if vyska:
                ws.row_dimensions[1].height = vyska
            hlavicka = []
            for i, (text, (sirka, styl)) in enumerate(zip(spec['sloupce'] + spec['navic'], sloupce), 1):
                ws.column_dimensions[get_column_letter(i)].width = sirka
                c = WriteOnlyCell(ws, value=text)
                for atribut, hodnota in (styly[styl] if styl else {}).items():
                    setattr(c, atribut, hodnota)
                hlavicka.append(c)
            ws.append(hlavicka)
            return wb, ws

        # Sešity podle klíče: kód sortimentu (Export dat), jinak jediný pod None —
        # ten vzniká hned, aby i bez řádků vyšel platný soubor.
        # Hodnota = [sešit, list, kód jak stál v archivu, počet řádků].
        sesity = {} if po_nakupcich else {None: [*_novy_sesit(), '', 0]}
        format_data = spec.get('format_data', 'd.m.yyyy')
        # formaty: {sloupec: (formát, zarovnání[, velikost písma])}
        formaty = {i: (f[0], Alignment(horizontal=f[1]),
                       Font(name=pismo, sz=f[2]) if len(f) > 2 else None)
                   for i, f in spec.get('formaty', {}).items()}
        stred = Alignment(horizontal='center')
        cur = conn.cursor(buffered=False)
        cur.execute(f'SELECT datum, misto, data {podminka} ORDER BY datum, id', params)
        pocet = 0
        chyba = None
        for datum, misto, data in cur:
            if chyba:
                continue      # proudový kurzor se musí dočíst, jinak spadne close()
            radek = json.loads(data)
            kod = _sort_kod(radek[i_sort]) if i_sort is not None else ''
            if povolene is not None and kod not in povolene:
                continue
            klic = kod if po_nakupcich else None
            sesit = sesity.get(klic)
            if sesit is None:
                sesit = sesity[klic] = [*_novy_sesit(), _s(radek[i_sort]).strip(), 0]
            if sesit[3] >= _EXCEL_MAX_RADKU:
                chyba = (f'Nákupčí {sesit[2] or "bez kódu"} má víc řádků, než se vejde '
                         f'do jednoho listu Excelu — zužte období.')
                continue
            ws = sesit[1]
            for i, (fmt, zarovnani, font) in formaty.items():
                if radek[i] is not None:
                    radek[i] = WriteOnlyCell(ws, value=radek[i])
                    radek[i].number_format = fmt
                    radek[i].alignment = zarovnani
                    if font:
                        radek[i].font = font
            if spec.get('datum_text'):
                # „staženo z webu" — ve vzoru text rrrr-mm-dd na střed.
                bunka = WriteOnlyCell(ws, value=datum.isoformat())
                bunka.number_format = '@'
                bunka.alignment = stred
            else:
                bunka = WriteOnlyCell(ws, value=datum)
                bunka.number_format = format_data
            ws.append(radek + [bunka] + ([misto] if spec.get('pobocka') else []))
            sesit[3] += 1
            pocet += 1
        cur.close()
        vystup = []
        for klic in sorted(sesity, key=lambda k: (not k, k or '')):   # nezařazené na konec
            wb, _, puvodni, _ = sesity[klic]
            buf = io.BytesIO()
            wb.save(buf)      # vždy — neuložený proudový sešit sype chyby do logu
            vystup.append((klic, puvodni, buf.getvalue()))
        if chyba:
            return None, pocet, chyba
        if not pocet:
            return None, 0, 'Za zvolené období nejsou žádná data vašich sortimentů.'
        if not po_nakupcich:
            return vystup[0][2], pocet, None
        zaklad = f'{spec.get("soubor", spec["nazev"] + "_bez_OP")}_{od_iso}_{do_iso}'
        return _zip_souboru([(_soubor_nakupciho(zaklad, kod, puvodni, 'xlsx'), bajty)
                             for kod, puvodni, bajty in vystup]), pocet, None
    except Exception as e:
        return None, 0, f'Chyba exportu: {e}'
    finally:
        conn.close()


def _archiv_mesice_sync(sada: str) -> list:
    """[(rok, měsíc, počet řádků)] už importovaných měsíců sady, nejnovější první."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT YEAR(datum), MONTH(datum), COUNT(*) FROM {_ARCHIV_TABULKA} '
                    'WHERE sada=%s GROUP BY 1, 2 ORDER BY 1 DESC, 2 DESC', (sada,))
        return cur.fetchall()
    except Exception as e:
        print(f'[Monitory] Přehled měsíců bez OP: {e}')
        return []
    finally:
        conn.close()


# Volba počtu řádků v náhledu uložených dat (0 = všechny; iTesco ~20 tis. řádků
# je ~5 MB dat do prohlížeče, proto výchozích 500).
_ARCHIV_RADKU = {100: '100', 500: '500', 1000: '1 000', 5000: '5 000', 0: 'Vše'}
_ARCHIV_RADKU_VYCHOZI = 500


def _archiv_davky_sync(sada: str) -> list:
    """[(datum, místo, počet řádků)] uložených importů sady, nejnovější první."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT datum, misto, COUNT(*) FROM {_ARCHIV_TABULKA} WHERE sada=%s '
                    'GROUP BY datum, misto ORDER BY datum DESC, misto', (sada,))
        return cur.fetchall()
    except Exception as e:
        print(f'[Monitory] Přehled importů bez OP: {e}')
        return []
    finally:
        conn.close()


def _datum_cz(d: datetime.date) -> str:
    return f'{d.day}.{d.month}.{d.year}'


def _archiv_nahled_sync(sada: str, datum_iso: str, misto: str, limit: int,
                        povolene=None) -> tuple:
    """(řádky gridu, celkem) náhledu importu sada + datum + místo — prvních
    `limit` řádků (0 = všechny). Řádek = uložený řádek 1:1 + datum importu
    (u Makra i pobočka) na konci, jako v exportu. `povolene` = sortimenty
    nákupčího — filtruje se v Pythonu (sloupec nákupčího má jen malý archiv
    Kupi); None = vše, omezuje rovnou databáze."""
    spec = ARCHIVY[sada]
    i_sort = _archiv_sort_idx(sada)
    if povolene is not None and (i_sort is None or not povolene):
        return [], 0
    conn = intranet_data.get_db_connection()
    if not conn:
        return [], 0
    try:
        cur = conn.cursor()
        podminka = f'FROM {_ARCHIV_TABULKA} WHERE sada=%s AND datum=%s AND misto=%s'
        params = (sada, datum_iso, misto)
        if povolene is None:
            cur.execute(f'SELECT COUNT(*) {podminka}', params)
            celkem = cur.fetchone()[0]
            cur.execute(f'SELECT data {podminka} ORDER BY id'
                        + (' LIMIT %s' if limit else ''),
                        params + ((limit,) if limit else ()))
            radky = [json.loads(d) for (d,) in cur.fetchall()]
        else:
            cur.execute(f'SELECT data {podminka} ORDER BY id', params)
            radky = [r for r in (json.loads(d) for (d,) in cur.fetchall())
                     if _sort_kod(r[i_sort]) in povolene]
            celkem = len(radky)
            if limit:
                radky = radky[:limit]
        # Hodnoty jdou syrové, formát čísel a datumů dělá grid (viz _archiv_grid).
        # Datum importu je datum jako ty uložené z Excelu, u Makra text rrrr-mm-dd.
        d = datetime.date.fromisoformat(datum_iso).isoformat()
        konec = [d if spec.get('datum_text') else f'{d} 00:00:00'] \
            + ([misto] if spec.get('pobocka') else [])
        return [{f'c{i}': v for i, v in enumerate(r + konec)} for r in radky], celkem
    except Exception as e:
        print(f'[Monitory] Náhled dat bez OP: {e}')
        return [], 0
    finally:
        conn.close()


def _uloz_vyjadreni(tabulka: str, radky: list, text: str, user_id, user_name: str) -> int:
    """Zápis vyjádření do daných řádků (DB + audit + razítko kdo/kdy)."""
    cile = [r for r in radky if (r.get('vyjadreni') or '') != (text or '')]
    if not cile:
        return 0
    kdy = datetime.datetime.now().strftime('%d.%m.%Y %H:%M')
    conn = intranet_data.get_db_connection()
    if not conn:
        ui.notify('Není spojení s databází — vyjádření se neuložilo.', type='negative')
        return 0
    try:
        cur = conn.cursor()
        cur.executemany(
            f'UPDATE {tabulka} SET vyjadreni=%s, vyjadreni_by=%s, vyjadreni_at=NOW() '
            f'WHERE id=%s', [(text, user_name, r.get('id')) for r in cile])
        conn.commit()
        cur.close()
    finally:
        conn.close()
    for r in cile:
        zapis_audit(tabulka, r.get('row_hash'), r.get('id'), 'vyjadreni',
                    r.get('vyjadreni'), text, user_id, user_name)
        r['vyjadreni'] = text
        r['vyjadreni_by'] = user_name
        r['vyjadreni_at'] = kdy
    return len(cile)


# ============================================================
# ==                        PRÁVA                           ==
# ============================================================

def prava_typu(typ: str, vsechna_prava) -> tuple:
    """(vidí, smí psát vyjádření, je správce, smí nahrávat data) pro jeden
    monitor. Vkladatel je role napříč — data nahraje, ale žádná neuvidí,
    proto se nedědí ze čtenáře."""
    ma_vse = 'vse' in vsechna_prava
    admin = ma_vse or f'monitor_{typ}_admin' in vsechna_prava
    psat = admin or f'monitor_{typ}_zadatel' in vsechna_prava
    vidi = psat or f'monitor_{typ}_ctenar' in vsechna_prava
    vklad = admin or f'monitor_{typ}_vkladatel' in vsechna_prava
    return vidi, psat, admin, vklad


def dostupne_typy(vsechna_prava) -> list:
    """Monitory, kam uživatel vůbec smí — ke čtení NEBO k nahrání dat."""
    return [t for t in MONITORY
            if any(prava_typu(t, vsechna_prava)[i] for i in (0, 3))]


# ── Sortiment: kdo vidí které řádky ──────────────────────────
# Právo `monitor_sort_<kód>` = „vidím zboží tohoto nákupního sortimentu".
# Platí napříč všemi monitory; správce monitoru filtru nepodléhá, jinak by
# neměl jak zkontrolovat, co mu import přinesl.

_SORT_PREFIX = 'monitor_sort_'


def pravo_sortimentu(kod: str) -> str:
    return f'{_SORT_PREFIX}{_norm(kod)}'


def povolene_sorty(vsechna_prava) -> set:
    """Kódy sortimentů z práv uživatele (normalizované, malými)."""
    return {p[len(_SORT_PREFIX):] for p in vsechna_prava
            if isinstance(p, str) and p.startswith(_SORT_PREFIX)}


def _sort_klic(sloupce: list):
    """Klíč sloupce s nákupním sortimentem v tomhle listu, nebo None."""
    klice = {s.get('k') for s in sloupce}
    return next((k for k in _SORT_KLICE if k in klice), None)


def _sort_kod(hodnota) -> str:
    """Hodnota buňky → kód sortimentu; '' pro nezařazené (#N/A, prázdno)."""
    txt = _norm(_s(hodnota).strip())
    return '' if txt in _SORT_PRAZDNE else txt


def filtruj_dle_sortimentu(radky: list, sloupce: list, vsechna_prava,
                           je_admin: bool) -> list:
    """Řádky, které uživatel smí vidět. Správce dostane vše beze změny."""
    if je_admin or 'vse' in vsechna_prava:
        return radky
    klic = _sort_klic(sloupce)
    if not klic:          # list bez sloupce sortimentu — nemáme podle čeho dělit
        return radky
    povolene = povolene_sorty(vsechna_prava)
    if not povolene:
        return []
    return [r for r in radky
            if _sort_kod(r.get(klic)) in povolene or r.get('_nedostupne')]


# ── Export dat: soubor pro každého nákupčího ─────────────────
# Kód sortimentu (CK, DR, NP…) je zároveň kód nákupčího, takže „po nákupčích"
# = jeden sešit na kód, všechny v jednom ZIPu. Zboží bez kódu dostane vlastní
# sešit, ať se při rozesílání nic neztratí.

def _rozdel_po_nakupcich(data: list, k_sort: str) -> list:
    """[(kód, kód jak stál v listu, řádky)] — nákupčí podle abecedy, nezařazené
    ('') na konci. Řádky „není k dispozici" jdou do souboru každého nákupčího;
    do nezařazených jen tehdy, když žádný nákupčí není. Pořadí řádků zůstává."""
    puvodni = {}
    for r in data:
        if not r.get('_nedostupne'):
            p = _s(r.get(k_sort)).strip()
            puvodni.setdefault(_sort_kod(p), p)
    kody = sorted(k for k in puvodni if k)
    vystup = [(kod, puvodni[kod],
               [r for r in data if r.get('_nedostupne') or _sort_kod(r.get(k_sort)) == kod])
              for kod in kody]
    zbytek = [r for r in data if not _sort_kod(r.get(k_sort))
              and (not r.get('_nedostupne') or not kody)]
    if zbytek:
        vystup.append(('', '', zbytek))
    return vystup

def _soubor_nakupciho(zaklad: str, kod: str, puvodni: str, pripona: str) -> str:
    """Název sešitu v ZIPu: kód tak, jak stál v listu (DR, ne dr)."""
    cast = intranet_sankce._safe_filename(puvodni) if kod else 'nezarazene'
    return f'{zaklad}_{cast}.{pripona}'


def _zip_souboru(soubory: list) -> bytes:
    """[(název, bajty)] → bajty ZIPu."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for nazev, bajty in soubory:
            zf.writestr(nazev, bajty)
    return buf.getvalue()


# Makro podle „makro rozdělení.xlsm" (Sub UpravaSouboru): sešit pro každého
# nákupčího s OBĚMA listy. Nákupčí = hodnota ve sloupci nak-sort (makro-akce)
# / nak (makro-ceny); v sešitu zůstanou jeho řádky a řádky #N/A (u nás „není
# k dispozici"), řádky bez nákupčího makro zahodí. Název souboru = sloupec D
# číselníku (list „data", kód ve sloupci B); chybí-li tam kód, zůstane kód.
_CISELNIK_NAKUPCICH = 'Aktuální číselník nákupčí sortiment.xlsx'
_ciselnik_cache = {}   # cesta → (mtime, {kód: název})


def _nazvy_nakupcich() -> dict:
    """{kód (_sort_kod): název souboru} z číselníku v KontaktyASM; nejde-li přečíst, {}."""
    import intranet_kontakty_asm
    import openpyxl
    cesta = intranet_kontakty_asm._cesta(_CISELNIK_NAKUPCICH)
    try:
        mtime = os.path.getmtime(cesta)
    except OSError:
        print(f'[monitory] Číselník nákupčích chybí ({cesta}) — soubory ponesou kód.')
        return {}
    hit = _ciselnik_cache.get(cesta)
    if hit and hit[0] == mtime:
        return hit[1]
    nazvy = {}
    try:
        wb = openpyxl.load_workbook(cesta, read_only=True, data_only=True)
        try:
            ws = next((wb[s] for s in wb.sheetnames if _norm(s) == 'data'), wb.worksheets[0])
            for r in ws.iter_rows(min_row=2, max_col=4, values_only=True):
                kod = _sort_kod(r[1] if len(r) > 1 else None)
                nazev = _s(r[3] if len(r) > 3 else None).strip()
                if kod and nazev and kod not in nazvy:   # jako makro: platí první výskyt
                    nazvy[kod] = nazev
        finally:
            wb.close()
    except Exception as e:
        print(f'[monitory] Číselník nákupčích nejde přečíst: {e}')
        return {}
    _ciselnik_cache[cesta] = (mtime, nazvy)
    return nazvy


def _jmeno_souboru(nazev: str) -> str:
    """Název z číselníku jako část jména souboru — diakritika zůstává (jako
    u makra), pryč jen znaky, které Windows v názvu nesnese."""
    nazev = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', _s(nazev)).strip(' .')
    return nazev or 'nakupci'


def _rozdel_dle_makra(listy: list, nazvy: dict) -> list:
    """listy = [(list, sloupec nákupčího, řádky)] → [(název souboru, {list: řádky})].
    Nákupčí se sbírají z obou listů. Kódy, které mají v číselníku stejný název,
    jdou do jednoho sešitu (makro by druhým souborem přepsalo první)."""
    skupiny = {}   # bezpečný název → [název, {kódy}]
    for _, k_sort, rows in listy:
        for r in rows:
            if r.get('_nedostupne'):
                continue
            puvodni = _s(r.get(k_sort)).strip()
            kod = _sort_kod(puvodni)
            if kod:
                nazev = _jmeno_souboru(nazvy.get(kod) or puvodni)
                skupiny.setdefault(nazev.lower(), [nazev, set()])[1].add(kod)
    return [(nazev, {ln: [r for r in rows
                          if r.get('_nedostupne') or _sort_kod(r.get(k_sort)) in kody]
                     for ln, k_sort, rows in listy})
            for nazev, kody in sorted(skupiny.values(), key=lambda s: _norm(s[0]))]


def _uloz_sortimenty(kody):
    """Doplní číselník o nově viděné kódy. Existující nechá být."""
    kody = {k for k in kody if k}
    if not kody:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.executemany(
            f'INSERT INTO {_SORT_TABULKA} (kod) VALUES (%s) '
            f'ON DUPLICATE KEY UPDATE posledni_videno=CURRENT_TIMESTAMP',
            [(k,) for k in sorted(kody)])
        conn.commit()
        cur.close()
        intranet_data.zneplatni_cache_sortimentu()
    except Exception as e:
        print(f'[monitory] Číselník sortimentů nelze doplnit: {e}')
    finally:
        conn.close()


# ============================================================
# ==                     GRID + EXPORT                      ==
# ============================================================

def _do_sablony(raw: bytes, pripona: str, list_nazev: str, sloupce: list,
                rows: list, extra: list, radkove: dict = None) -> bytes:
    """Naleje řádky do uložené šablony: zachová vzorce (přeložené na svůj řádek),
    formáty a podmíněné formátování z originálu. Vrací bajty sešitu.
    `radkove` ({písmeno: [vlastnosti]}) jsou sloupce, kde se barva liší po
    řádcích — ty dostanou styl z `_styl` řádku místo vzoru z řádku 2."""
    return _do_sablony_listy(raw, pripona, [(list_nazev, sloupce, rows, radkove)], extra)


def _do_sablony_listy(raw: bytes, pripona: str, listy: list, extra: list) -> bytes:
    """Jako `_do_sablony`, jen pro víc listů jednoho sešitu:
    listy = [(název listu, sloupce, řádky, radkove)]. Ostatní listy šablony
    zmizí. U jediného listu, který v šabloně chybí, poslouží první list;
    u víc listů je chybějící list chyba (volající pak jede bez šablony)."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=False,
                                keep_vba=(pripona == 'xlsm'))
    cile = []
    for list_nazev, sloupce, rows, radkove in listy:
        jmeno = next((s for s in wb.sheetnames if _norm(s) == _norm(list_nazev)), None)
        if jmeno is None and len(listy) > 1:
            raise ValueError(f'Šablona nemá list „{list_nazev}".')
        cile.append((wb[jmeno] if jmeno else wb.worksheets[0], sloupce, rows, radkove))
    nechat = [c[0] for c in cile]
    for s in wb.worksheets:
        if not any(s is n for n in nechat):
            wb.remove(s)
    # Otevře se na prvním listu (makro: ws1.Activate) — a jen ten je vybraný,
    # jinak by Excel listy seskupil.
    for i, s in enumerate(wb.worksheets):
        s.sheet_view.tabSelected = i == 0
    wb.active = 0

    for ws, sloupce, rows, radkove in cile:
        _do_listu_sablony(ws, sloupce, rows, extra, radkove)

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _do_listu_sablony(ws, sloupce: list, rows: list, extra: list, radkove: dict = None):
    """Naplní jeden list šablony (viz `_do_sablony`)."""
    import copy
    from openpyxl.formatting.formatting import ConditionalFormattingList
    from openpyxl.formula.translate import Translator
    from openpyxl.styles import PatternFill
    from openpyxl.utils import column_index_from_string, get_column_letter
    from openpyxl.worksheet.formula import ArrayFormula

    # Řádek 2 je vzor: z něj beru vzorec i styl pro každý sloupec. Maticový
    # vzorec (Kupi má takový ve sloupci „nejvýhodnější NC") nese openpyxl jako
    # ArrayFormula, ne jako řetězec — bez téhle větve by z něj v exportu zbyla
    # jen napočtená hodnota.
    def _vzor_vzorec(v):
        if isinstance(v, ArrayFormula):
            return v.text, True
        if isinstance(v, str) and v.startswith('='):
            return v, False
        return None, False

    n = len(sloupce)
    vzor = [ws.cell(2, c) for c in range(1, n + 1)]
    sablona_vzorce = [_vzor_vzorec(v.value) for v in vzor]
    styly_bunek = [v._style for v in vzor]
    radkove = {column_index_from_string(p): (sloupce[column_index_from_string(p) - 1]['k'], set(v))
               for p, v in (radkove or {}).items()
               if column_index_from_string(p) <= n}
    hotove_styly = {}   # (sloupec, css) → StyleArray; openpyxl styly jinak skládá znovu

    def _prebarvi(bunka, c, css):
        pole, vlastnosti = radkove[c]
        klic = (c, json.dumps(css, sort_keys=True))
        if klic in hotove_styly:
            bunka._style = copy.copy(hotove_styly[klic])
            return
        # Vlastnost, kterou řádek nenese, je ve sloupci „výchozí" (bez výplně,
        # černé, netučné) — vzor z řádku 2 ji mít může, ale nesmí ji rozlít.
        bunka._style = copy.copy(styly_bunek[c - 1])   # sdílený vzor nesmí zmutovat
        if 'backgroundColor' in vlastnosti:
            bg = css.get('backgroundColor')
            bunka.fill = (PatternFill('solid', fgColor='FF' + bg[1:]) if bg
                          else PatternFill(fill_type=None))
        if vlastnosti & {'color', 'fontWeight', 'fontStyle', 'fontSize'}:
            font = copy.copy(bunka.font)
            if 'color' in vlastnosti:
                font.color = 'FF' + css['color'][1:] if css.get('color') else None
            if 'fontWeight' in vlastnosti:
                font.b = css.get('fontWeight') == 'bold'
            if 'fontStyle' in vlastnosti:
                font.i = css.get('fontStyle') == 'italic'
            if 'fontSize' in vlastnosti and css.get('fontSize'):
                font.sz = round(float(css['fontSize'][:-2]) * 3 / 4, 1)
            bunka.font = font
        if 'textAlign' in vlastnosti:
            zarovnani = copy.copy(bunka.alignment)
            zarovnani.horizontal = css.get('textAlign')
            bunka.alignment = zarovnani
        hotove_styly[klic] = copy.copy(bunka._style)

    # Vzorec se tokenizuje jednou na sloupec — translate_formula tokeny nemění,
    # jen z nich skládá text pro cílový řádek (tokenizace byla půlka exportu).
    prekladace = [Translator(f, origin=f'{get_column_letter(c)}2') if f else None
                  for c, (f, _) in enumerate(sablona_vzorce, start=1)]
    pismena = [get_column_letter(c) for c in range(1, n + 1)]

    for i, r in enumerate(rows):
        radek = 2 + i
        for c in range(1, n + 1):
            bunka = ws.cell(radek, c)
            prekladac = prekladace[c - 1]
            if prekladac:
                adresa = f'{pismena[c - 1]}{radek}'
                prelozeny = prekladac.translate_formula(adresa)
                bunka.value = (ArrayFormula(adresa, prelozeny) if sablona_vzorce[c - 1][1]
                               else prelozeny)
            else:
                bunka.value = r.get(sloupce[c - 1]['k'])
            bunka._style = styly_bunek[c - 1]
            if c in radkove:
                _prebarvi(bunka, c, (r.get('_styl') or {}).get(radkove[c][0]) or {})

    # Vyjádření a metadata za poslední sloupec originálu — v šabloně nejsou.
    for j, (nadpis, pole) in enumerate(extra):
        c = n + 1 + j
        ws.cell(1, c).value = nadpis
        ws.cell(1, c)._style = ws.cell(1, max(1, n))._style
        for i, r in enumerate(rows):
            ws.cell(2 + i, c).value = r.get(pole)
        ws.column_dimensions[get_column_letter(c)].width = 40 if j == 0 else 18

    zbytek = ws.max_row - (1 + len(rows))
    if zbytek > 0:   # šablona nese jen řádek 2, tohle je pojistka
        ws.delete_rows(2 + len(rows), zbytek)

    # Podmíněné formátování i autofiltr si ze šablony nesou rozsah původního
    # sešitu (u Kupi …1005). Exportovaných řádků je jiný počet — u „všech
    # období" násobně víc — takže rozsahy přetáhnu na skutečnou velikost, jinak
    # by řádky pod hranicí zůstaly bez CF. Celosloupcové rozsahy sedí samy.
    posledni = 1 + len(rows)
    prepis = []
    for rng in ws.conditional_formatting:
        casti = []
        for cr in rng.sqref.ranges:
            cr = copy.copy(cr)   # in-place by rozbilo hash v ConditionalFormattingList
            if cr.max_row < 1048576:
                cr.max_row = max(posledni, cr.min_row)
            casti.append(str(cr))
        prepis.append((' '.join(casti), list(rng.rules)))
    ws.conditional_formatting = ConditionalFormattingList()
    for sqref, pravidla in prepis:
        for pravidlo in pravidla:
            ws.conditional_formatting.add(sqref, pravidlo)

    if ws.auto_filter.ref:
        ws.auto_filter.ref = f'A1:{get_column_letter(n + len(extra))}{posledni}'


def _pismeno(i: int) -> str:
    """1 → 'A'. Bez importu openpyxl kvůli jedné funkci."""
    s = ''
    while i > 0:
        i, z = divmod(i - 1, 26)
        s = chr(65 + z) + s
    return s


def _fmt_js(fmt: str):
    """Excel formát čísla → JS valueFormatter. Umí to, co se ve sbírkách
    monitorů reálně vyskytuje: desetinná místa, oddělovač tisíců, procenta.
    Zbytek (datumy, měny s textem) nechá být — grid ukáže holou hodnotu, ale
    v exportu formát zůstane, ten jede přes šablonu."""
    f = fmt.split(';')[0]
    if any(z in f for z in ('y', 'd', 'h', 's')) and '0' not in f.replace('0%', ''):
        return None
    proc = '%' in f
    des = len(f.split('.')[1].split('%')[0].rstrip('_-)" ')) if '.' in f else 0
    tis = ',#' in f
    if not proc and not tis and des == 0:
        return None
    # Jako Excel: formát platí jen na čísla. Text ve sloupci s formátem „0.00"
    # (TAMDA: Dod „100", K2 „234") zůstává, jak je, ne „100,00".
    return (f"(p) => {{ const v = p.value; "
            f"if (typeof v !== 'number') return v; "
            f"return (v * {100 if proc else 1}).toLocaleString('cs-CZ', "
            f"{{minimumFractionDigits: {des}, maximumFractionDigits: {des}, "
            f"useGrouping: {'true' if tis else 'false'}}}) + '{'%' if proc else ''}'; }}")


def _cf_js(pravidla: list, zaklad: dict = None, pole: str = None):
    """CF pravidla → JS cellStyle, sémantika jako v Excelu: pravidla jdou
    podle priority a platí všechna, která sedí; o stejnou vlastnost (pozadí,
    písmo, tučné) rozhoduje to s vyšší prioritou a stopIfTrue další utne.
    Makro tak má na marži „< 0 růžová, stop" před „< 0,13 tučně" — dřív
    vyhrálo první shodné v pořadí z XML a záporné marže nezrůžověly.
    `zaklad` je statický styl buňky: CF přepíše jen to, co dxf nese.
    S `pole` se k základu přidá styl řádku z `data._styl[pole]` (barvy, které
    se v sešitu liší řádek od řádku)."""
    vetve = []
    for p in pravidla:
        if p.get('op') == 'contains':
            podm = f"String(p.value ?? '').includes({json.dumps(p['v'])})"
        elif p.get('op') == 'between' and p.get('v2') is not None:
            podm = f"!isNaN(v) && v >= {p['v']} && v <= {p['v2']}"
        else:
            znak = _CF_ZNAK.get(p.get('op'))
            if not znak or p.get('v') is None:
                continue
            podm = f"!isNaN(v) && v {znak} {p['v']}"
        styl = {}
        if p.get('bg'):
            styl['backgroundColor'] = p['bg']
        if p.get('fg'):
            styl['color'] = p['fg']
        if p.get('b'):
            styl['fontWeight'] = 'bold'
        konec = ' return h();' if p.get('stop') else ''
        vetve.append(f"if ({podm}) {{ d({json.dumps(styl)});{konec} }}")
    if not vetve and not pole:
        return None
    # d() doplní jen vlastnosti, které ještě nastavilo žádné silnější pravidlo.
    radek = (f"(p.data && p.data._styl && p.data._styl[{json.dumps(pole)}]) || {{}}"
             if pole else '{}')
    return ("(p) => { const v = Number(p.value); const s = {}; "
            "const d = (o) => { for (const k in o) if (!(k in s)) s[k] = o[k]; }; "
            f"const z = Object.assign({{}}, {json.dumps(zaklad or {})}, {radek}); "
            "const h = () => { const o = Object.assign(z, s); "
            "return Object.keys(o).length ? o : null; }; "
            + ' '.join(vetve) + " return h(); }")


# Grid „jako přes kopírák" ze sešitu: písmo sešitů (šířky sloupců jsou laděné
# na něj), úzké odsazení buněk, linky mezi sloupci a filtr v rohu hlavičky
# (jen při najetí nebo zapnutý) — v úzkých sloupcích by jinak sebral místo
# nadpisu.
_GRID_STYLE = (intranet_sankce._GRID_STYLE
               + '; --ag-font-family: Calibri, Carlito, Arial, sans-serif'
               '; --ag-cell-horizontal-padding: 3px'
               '; --ag-column-border: 1px solid #d4d4d8'
               '; --ag-header-column-border: 1px solid #d4d4d8'
               '; --ag-header-column-border-height: 100%')
# Grid s třídou fit-vyska natáhne do spodku okna (rezerva = spodní odsazení
# karty a stránky): při vykreslení, zobrazení (přepnutí záložky) i změně okna.
# Argument % = id gridu.
_FIT_VYSKA_JS = '''() => {
  const el = getHtmlElement(%d);
  if (!el) return;
  if (!window.__fitVyska) {
    window.__fitVyska = () => document.querySelectorAll('.fit-vyska')
      .forEach((e) => e.__fit && e.__fit());
    window.addEventListener('resize', window.__fitVyska);
  }
  if (!el.__fit) {
    el.__fit = () => {
      if (!el.offsetParent) return;
      const top = el.getBoundingClientRect().top + window.scrollY;
      el.style.height = Math.max(420, Math.floor(window.innerHeight - top - 64)) + 'px';
    };
    new IntersectionObserver(() => el.__fit()).observe(el);
  }
  el.__fit();
}'''
_GRID_CSS = (
    '.monitor-grid .ag-header-cell-filter-button{position:absolute;right:1px;bottom:1px;'
    'margin:0;opacity:0;background:#fff;border-radius:3px}'
    '.monitor-grid .ag-header-cell:hover .ag-header-cell-filter-button,'
    '.monitor-grid .ag-header-cell-filtered .ag-header-cell-filter-button{opacity:1}'
    # Nadpisy všech sloupců na střed — jinak číselné vpravo, textové vlevo
    # a ze sešitu napůl vycentrované, hlavička pak vypadá rozházeně.
    '.monitor-grid .ag-header-cell-label{justify-content:center}'
    '.monitor-grid .ag-header-cell-text{text-align:center}'
    # Dělicí čáru má připnutá hlavička na obalu, buňky v sobě — nadpis
    # Vyjádření by seděl o 1 px vedle sloupce.
    '.monitor-grid .ag-pinned-right-header{border-left:0}'
    '.monitor-grid .ag-pinned-right-header .ag-header-cell'
    '{border-left:var(--ag-pinned-column-border)}'
)
# Vyjádření je připnuté vpravo. Když se sloupce vejdou celé (oddálená stránka,
# široký monitor), zbylo by před ním prázdno — to místo si vezme Vyjádření.
# `__navic` = kolik má právě přidáno, ať se při zúžení vrátí na svou šířku.
# Po prudkém zúžení je střed gridu stlačený na nulu a volné místo nejde
# změřit — přídavek se nejdřív zahodí a změří se znovu (proto smyčka).
#
# Při velkém přiblížení by ukotvené sloupce nenechaly na zbytek místo. Pod
# 200 px středu se proto pouští uživatelova ukotvení zprava (`__pusteno`);
# oko zůstává. Po oddálení se puštěné sloupce zase
# ukotví na svou stranu, Vyjádření první. Pouští se po jednom a střed se
# přeměřuje — ze stlačeného středu není poznat, kolik místa chybí.
_DOROVNEJ_JS = (
    "function(p){var a=p.api,c=a.getColumn('vyjadreni');if(!c)return;var v=0,s=0;"
    "for(var i=0;i<3;i++){var r=a.getHorizontalPixelRange(),e=c.__navic||0;v=r.right-r.left;"
    "s=a.getDisplayedCenterColumns().reduce(function(x,k){return x+k.getActualWidth();},0);"
    "var n=v>0?Math.max(0,Math.round(v-s+e)):0;"
    "if(n===e)break;c.__navic=n;"
    "a.setColumnWidths([{key:'vyjadreni',newWidth:c.getActualWidth()-e+n}]);}"
    "if(v<200&&s>v){for(var q=0;q<99;q++){var L=a.getDisplayedLeftColumns(),u=null;"
    "for(var j=L.length-1;j>=0&&!u;j--)if(L[j].getColId()!=='_eye')u=L[j];"
    "if(!u)break;u.__pusteno='left';a.setColumnsPinned([u],null);"
    "r=a.getHorizontalPixelRange();if(r.right-r.left>=200)break;}return;}"
    "var zpet={left:[],right:[]},dost=0;"
    "a.getColumns().filter(function(k){return k.__pusteno;})"
    ".sort(function(x,y){return (y===c)-(x===c);}).forEach(function(k){"
    "if(k.isPinned()){k.__pusteno=0;return;}var w=k.getActualWidth();"
    "if(dost||v-w<220){dost=1;return;}zpet[k.__pusteno].push(k);k.__pusteno=0;v-=w;});"
    "['left','right'].forEach(function(t){"
    "if(zpet[t].length)a.setColumnsPinned(zpet[t],t);});}"
)
# Totéž, když grid sáhne k odepínání sám (střed pod 50 px) — začal by
# Vyjádřením. Roztažené Vyjádření se nejdřív vrátí na svou šířku. Výběr gridu
# (i Vyjádření a oko) se přidá až tehdy, když nestačí pustit všechno ostatní.
_NEODEPINEJ_JS = (
    "function(p){var a=p.api,c=a.getColumn('vyjadreni'),e=c&&c.__navic;"
    "if(e){c.__navic=0;a.setColumnWidths([{key:'vyjadreni',newWidth:c.getActualWidth()-e}]);}"
    "var w=function(x,k){return x+k.getActualWidth();},L=a.getDisplayedLeftColumns(),ven=[],"
    "moc=L.reduce(w,0)+a.getDisplayedRightColumns().reduce(w,0)-(p.viewportWidth-200);"
    "for(var j=L.length-1;j>=0&&moc>0;j--){if(L[j].getColId()==='_eye')continue;"
    "L[j].__pusteno='left';ven.push(L[j]);moc-=L[j].getActualWidth();}"
    "if(moc>0)p.columns.forEach(function(k){"
    "if(ven.indexOf(k)<0){k.__pusteno=k.getPinned();ven.push(k);}});"
    "return ven;}"
)
# Uživatel ukotvení změnil sám (tlačítko „Ukotvit sloupce") — platí jeho nová
# volba: co bylo puštěné dřív, se už nevrací, a místo se přepočítá znovu.
_PO_KOTVE_JS = (
    "function(a){a.getColumns().forEach(function(k){k.__pusteno=0;});"
    "setTimeout(function(){(%s)({api:a});},50);}" % _DOROVNEJ_JS
)
# Dorovnání podle obsahu jen pro sloupce ze sešitu — prázdné Vyjádření,
# Zapsal a Kdy by se jinak smrskly na nic.
_AUTOSIZE_JS = ("p.api.autoSizeColumns(p.api.getColumns().filter(function(c)"
                "{return !c.getColDef().suppressAutoSize;}),true);")


def _volby_rozlozeni(rozlozeni: dict) -> dict:
    """Volby gridu, které drží rozložení jako v sešitu."""
    vyska_hl, vyska_radku = rozlozeni.get('vyska') or (48, 32)
    return {
        # Nadpisy se lámou jako v sešitu; výška hlavičky ze sešitu je minimum,
        # delší nadpis si ji natáhne.
        # cellDataType False: AG jinak odhadne typ z 1. řádku a text ve sloupci
        # s čísly (#N/A) bez vlastního formátu zobrazí jako „Invalid Number".
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True,
                          'wrapHeaderText': True, 'autoHeaderHeight': True,
                          'cellDataType': False},
        'rowHeight': vyska_radku,
        'headerHeight': vyska_hl,
        # Výška hlavičky se měří jen z vykreslených sloupců — s virtualizací
        # by při posunu do stran skákala.
        'suppressColumnVirtualisation': True,
        # Změna ukotvení bez animace — sloupce by se během ní překrývaly.
        'suppressColumnMoveAnimation': True,
        # Šířky jsou ze sešitu. Kde nejsou (.xlsb bez šablony, starý import),
        # dorovnají se podle obsahu — bez nadpisu, ten se zalomí.
        ':onFirstDataRendered': 'function(p){%s(%s)(p);}' % (
            '' if rozlozeni.get('sirka') else _AUTOSIZE_JS, _DOROVNEJ_JS),
        ':onGridSizeChanged': _DOROVNEJ_JS,
        # Ruční změna šířky sloupce mění volné místo taky ('api' = vlastní
        # dorovnání, to znovu nepouštět).
        ':onColumnResized': "function(p){if(p.finished&&p.source!=='api')(%s)(p);}" % _DOROVNEJ_JS,
        ':processUnpinnedColumns': _NEODEPINEJ_JS,
    }


def _pismo(css: dict, k: float) -> dict:
    """Css buňky s písmem × k (fontSize je v px, viz _bunka_styl)."""
    fs = (css or {}).get('fontSize')
    return dict(css, fontSize=f'{round(float(fs[:-2]) * k, 1)}px') if fs else css


def _zmensene(styly: dict, k: float) -> dict:
    """Styly listu pro hustší grid (MONITORY[…]['meritko']): šířky, výšky
    a písmo ze sešitu × k. Jen pro obrazovku, export jde z původních."""
    if k == 1:
        return styly or {}
    st = dict(styly or {})
    st['sirka'] = {p: round(w * k) for p, w in (st.get('sirka') or {}).items()}
    hl, rd = st.get('vyska') or (48, 32)
    st['vyska'] = [max(28, round(hl * k)), max(22, round(rd * k))]
    for co in ('hdr', 'bunka'):
        st[co] = {p: _pismo(css, k) for p, css in (st.get(co) or {}).items()}
    return st


def _col_defs(sloupce: list, editovatelne: bool, styly: dict = None, k: float = 1) -> list:
    cols = [
        {'headerName': '', 'field': '_eye', 'width': 46, 'minWidth': 46, 'maxWidth': 46,
         'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True,
         ':cellRenderer': intranet_sankce._EYE_RENDERER,
         'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
         'headerTooltip': 'Historie změn řádku'},
    ]   # Období se filtruje nahoře → vlastní sloupec netřeba
    fmt = (styly or {}).get('fmt') or {}
    cf = (styly or {}).get('cf') or {}
    hdr = (styly or {}).get('hdr') or {}
    bunky = (styly or {}).get('bunka') or {}
    sirka = (styly or {}).get('sirka') or {}
    skryte = set((styly or {}).get('skryte') or ())
    radkove = (styly or {}).get('radkove') or {}
    for idx, s in enumerate(sloupce):
        # Sloupce jdou v pořadí, v jakém byly v sešitu → n-tý = písmeno n.
        pismeno = _pismeno(idx + 1)
        if pismeno in skryte:
            continue   # v sešitu skrytý → není ani tady (v exportu zůstává)
        c = {'headerName': s['h'], 'field': s['k'], 'sortable': True}
        if pismeno in sirka:
            c['width'] = sirka[pismeno]
        else:
            # Bez rozložení ze sešitu se šířka dorovná podle obsahu (viz grid).
            c.update(width=round(150 * k), minWidth=60)
        if s.get('num'):
            c['type'] = 'numericColumn'
            # Bez odhadu typu (cellDataType False) by filtr spadl na textový.
            c['filter'] = 'agNumberColumnFilter'
        if fmt.get(pismeno):
            js = _fmt_js(fmt[pismeno])
            if js:
                c[':valueFormatter'] = js
        if hdr.get(pismeno):
            c['headerStyle'] = hdr[pismeno]
        zaklad = bunky.get(pismeno)
        js = (_cf_js(cf.get(pismeno) or [], zaklad, s['k'] if pismeno in radkove else None)
              if cf.get(pismeno) or pismeno in radkove else None)
        if js:
            c[':cellStyle'] = js
        elif zaklad:
            c['cellStyle'] = zaklad
        cols.append(c)
    cols += [
        # Připnuté vpravo — položka i vyjádření jsou vidět naráz, bez posunu.
        {'headerName': 'Vyjádření', 'field': 'vyjadreni', 'width': round(320 * k), 'pinned': 'right',
         'editable': editovatelne, 'cellEditor': 'agLargeTextCellEditor',
         'cellEditorPopup': True, 'cellStyle': {'backgroundColor': '#fffbeb'},
         'headerTooltip': 'Vyjádření k řádku monitoru', 'suppressAutoSize': True},
        {'headerName': 'Zapsal', 'field': 'vyjadreni_by', 'width': round(150 * k), 'editable': False,
         'suppressAutoSize': True},
        {'headerName': 'Kdy', 'field': 'vyjadreni_at', 'width': round(130 * k), 'editable': False,
         'suppressAutoSize': True,
         'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
    ]
    return cols


def _export_cols(sloupce: list, s_obdobim: bool = False) -> list:
    # Období jen při exportu všech období — jinak je celý soubor z jednoho.
    cols = [('Období', 'obdobi', 'text', 16)] if s_obdobim else []
    cols += [(s['h'], s['k'], 'num' if s.get('num') else 'text', 16) for s in sloupce]
    cols += [('Vyjádření', 'vyjadreni', 'text', 40),
             ('Zapsal', 'vyjadreni_by', 'text', 18),
             ('Kdy', 'vyjadreni_at', 'text', 16)]
    return cols


# ============================================================
# ==                  VSTUPNÍ OBRAZOVKA                     ==
# ============================================================

@refreshable_na_klienta
async def vykresli_monitor(user_id, user_name: str, vsechna_prava):
    # DB dotazy běží ve vlákně — nedrží event loop celého serveru
    await asyncio.to_thread(inicializace_monitor_db)
    typy = dostupne_typy(vsechna_prava)
    otevreny = app.storage.user.get('monitor_typ')
    if otevreny not in typy:
        otevreny = None

    if otevreny:
        await _vykresli_typ(otevreny, user_id, user_name, vsechna_prava)
        return

    if not typy:
        with ui.column().classes('items-center py-20 gap-3 w-full'):
            ui.icon('lock', size='4rem', color='grey-4')
            ui.label('Nemáte přístup k žádnému monitoru.') \
                .classes('text-lg text-gray-400')
        return

    with ui.row().classes('w-full items-center gap-3 mb-1'):
        ui.icon('monitor_heart', size='2.2rem').classes('text-sky-600')
        ui.label('Monitor').classes('text-3xl font-extrabold text-gray-800')
        ui.label('Sledování cen konkurence – zápis vyjádření a export') \
            .classes('text-sm text-gray-500')

    # Plné znění termínů všech monitorů pod nadpisem (stejně jako v detailu).
    with ui.column().classes('w-full gap-1 mb-6'):
        for t in typy:
            if MONITORY[t].get('pravidla'):
                ui.label(f"{MONITORY[t]['nazev']}: {MONITORY[t]['pravidla']}") \
                    .classes('w-full text-sm text-gray-500 leading-relaxed')

    def _otevri(t):
        async def _fn():
            app.storage.user['monitor_typ'] = t
            # Tamda/makro-ceny mají přes 20 tisíc řádků — než se sestaví grid,
            # ať uživatel vidí, že se něco děje. Překryv musí viset MIMO
            # refreshovaný kontejner, jinak ho překreslení smaže i s dialogem.
            with ui.context.client.layout:
                dlg, _kruh, _popisek = prekryv_kolecko('Načítám přehled…',
                                                       procenta=False)
            dlg.open()
            try:
                await vykresli_monitor.refresh()
            finally:
                dlg.close()
                dlg.delete()
        return _fn

    with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
        for t in typy:
            spec = MONITORY[t]
            intranet_sankce._dlazdice(spec['emoji'], spec['nazev'], spec['border'],
                                      spec['btn'], _otevri(t))


@refreshable_na_klienta
async def _vykresli_typ(typ: str, user_id, user_name: str, vsechna_prava):
    spec = MONITORY[typ]
    vidi, _, je_admin, smi_vkladat = prava_typu(typ, vsechna_prava)

    def _zpet():
        app.storage.user['monitor_typ'] = None
        vykresli_monitor.refresh()

    pravidla = spec.get('pravidla')
    with ui.row().classes('w-full items-center gap-3 mb-1'):
        ui.button(icon='arrow_back', on_click=_zpet).props('flat round color=grey-7') \
            .tooltip('Zpět na přehled monitorů')
        ui.icon('monitor_heart', size='2.2rem').classes('text-sky-600')
        ui.label(f'Monitor {spec["nazev"]}').classes('text-3xl font-extrabold text-gray-800')

    # Termíny monitoringu v plném znění přímo pod nadpisem.
    if pravidla:
        ui.label(pravidla).classes('w-full text-sm text-gray-500 leading-relaxed mb-1')

    # Všichni vidí, že data jsou aktuální; vkladatel bez práva čtení, že import prošel.
    posledni = ui.label().classes('text-sm font-semibold text-emerald-700 mb-6')

    async def _obnov_posledni():
        posledni.set_text(await asyncio.to_thread(_posledni_nahrani, typ))
    await _obnov_posledni()

    # Sekce „bez OP" (Kupi, Makro): import kdo smí nahrávat; export správce celý,
    # čtenář s právy sortimentů jen svoje řádky ze sad se sloupcem sortimentu.
    sady = [s for s, sp in ARCHIVY.items() if sp['monitor'] == typ]
    if spec.get('jen_archiv'):
        # Sestava ani sloupec sortimentu tu nejsou — čtenář exportuje celý archiv.
        _vykresli_bez_op(sady if smi_vkladat else [], sady if vidi else [], user_name, None,
                         _obnov_posledni)
        return
    povolene = None if je_admin else povolene_sorty(vsechna_prava)
    sady_imp = sady if smi_vkladat else []
    sady_exp = sady if povolene is None else \
        [s for s in sady if vidi and povolene and _archiv_sort_idx(s) is not None]
    if not sady_imp and not sady_exp:
        await _vykresli_obsah_typu(typ, user_id, user_name, vsechna_prava)
        return
    with ui.tabs().props('align=left active-color=primary indicator-color=primary') \
            .classes('w-full border-b border-gray-200') as tabs:
        ui.tab('monitor', label='📈 Monitor')
        ui.tab('bez_op', label=f'📦 {ARCHIVY[sady[0]]["nazev"]} bez OP')
    with ui.tab_panels(tabs, value='monitor').classes('w-full pt-4'):
        with ui.tab_panel('monitor'):
            await _vykresli_obsah_typu(typ, user_id, user_name, vsechna_prava)
        with ui.tab_panel('bez_op'):
            _vykresli_bez_op(sady_imp, sady_exp, user_name, povolene, _obnov_posledni)


async def _vykresli_obsah_typu(typ: str, user_id, user_name: str, vsechna_prava):
    spec = MONITORY[typ]
    tabulka = spec['tabulka']
    vidi, psat_vse, je_admin, smi_vkladat = prava_typu(typ, vsechna_prava)

    meta = await asyncio.to_thread(_nacti_meta, tabulka)
    vsechny_styly = await asyncio.to_thread(_nacti_styly, tabulka)
    listy = [l for l in spec['listy'] if l in meta] or list(meta.keys())

    # Vkladatel bez práva čtení: končíme dřív, než se sáhne na řádky — do UI
    # se tak nemá co propsat (žádný grid, export ani počty).
    if not vidi:
        # Kdo data nahrál, dá o nich vědět (zvoneček / Rozeslat vše), i když je sám nevidí.
        obd_vklad = (await asyncio.to_thread(_seznam_obdobi, tabulka, listy[0])
                     if listy and _sort_klic(meta[listy[0]]) else None)
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('upload_file', size='4rem', color='grey-4')
            ui.label('Máte právo pouze nahrávat data.') \
                .classes('text-xl text-gray-400 font-bold')
            ui.label('Sestavu si prohlédnout nemůžete — po importu ji uvidí '
                     'čtenáři monitoru.').classes('text-sm text-gray-400')
            with ui.row().classes('w-full justify-center items-center mt-2'):
                _import_button(typ, user_name, _vykresli_typ.refresh)
                if obd_vklad is not None:
                    _zvonek_button(typ, user_id, user_name, obd_vklad, lambda: None, je_admin)
        return

    if not listy:
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('inventory_2', size='4rem', color='grey-4')
            ui.label('Zatím nejsou naimportována žádná data.') \
                .classes('text-xl text-gray-400 font-bold')
            if smi_vkladat:
                ui.label('Nahrajte soubor tlačítkem „Nahrát data" vpravo nahoře.') \
                    .classes('text-sm text-gray-400')
                with ui.row().classes('w-full justify-center mt-2'):
                    _import_button(typ, user_name, _vykresli_typ.refresh)
        return

    ulozeny_list = app.storage.user.get(f'monitor_{typ}_list')
    aktualni_list = ulozeny_list if ulozeny_list in listy else listy[0]
    sloupce = meta.get(aktualni_list, [])
    meritko = spec.get('meritko', 1)
    styly_gridu = _zmensene(vsechny_styly.get(aktualni_list), meritko)

    vsechny = await asyncio.to_thread(_nacti, tabulka, aktualni_list)
    # Ořez na sortimenty uživatele. Jediné místo — grid, export i počty
    # čtou přes `_zobrazene()`, takže se nikam nedostane víc, než smí vidět.
    pred_orezem = len(vsechny)
    vsechny = filtruj_dle_sortimentu(vsechny, sloupce, vsechna_prava, je_admin)
    if pred_orezem and not vsechny and not je_admin:
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('lock', size='4rem', color='grey-4')
            ui.label('Nemáte přiřazený žádný nákupní sortiment.') \
                .classes('text-xl text-gray-400 font-bold')
            ui.label('O přiřazení požádejte správce portálu — ve správě '
                     'uživatelů se práva jmenují „Sortiment: …".') \
                .classes('text-sm text-gray-400')
        return
    obdobi_list = _seznam_obdobi(tabulka, aktualni_list)
    ulozene_obd = app.storage.user.get(f'monitor_{typ}_obdobi')
    stav = {'obdobi': ulozene_obd if ulozene_obd in obdobi_list
                      else (obdobi_list[0] if obdobi_list else None),
            'jen_bez': False}

    def _zobrazene():
        data = vsechny
        if stav['obdobi']:
            data = [r for r in data if r.get('obdobi') == stav['obdobi']]
        if stav['jen_bez']:
            data = [r for r in data if not (r.get('vyjadreni') or '').strip()]
        return data

    def _info_text(data=None):
        data = _zobrazene() if data is None else data
        bez = sum(1 for r in data if not (r.get('vyjadreni') or '').strip())
        return f'Zobrazeno řádků: {len(data)} · bez vyjádření: {bez}'

    zaklad_exportu = f'monitor_{typ}_{intranet_sankce._safe_filename(aktualni_list)}'
    k_sort = _sort_klic(sloupce)    # bez sloupce sortimentu nejde Export dat rozdělit

    async def _radky_exportu():
        """Řádky tak, jak je uživatel vidí (filtry v hlavičkách, řazení); None = nic."""
        data = _zobrazene()
        ids = await intranet_sankce._viditelne_ids(grid)
        if ids:
            data, _ = intranet_sankce._serad_dle_ids(data, ids)
        if not data:
            ui.notify('Aktuální filtr nevrací žádné řádky — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return None
        return data

    def _sesit(rows: list, sablona, pripona) -> tuple:
        """(bajty, přípona) — přes uloženou šablonu, když selže, obyčejný .xlsx."""
        if sablona:
            try:
                return _do_sablony(
                    sablona, pripona, aktualni_list, sloupce, rows,
                    [('Vyjádření', 'vyjadreni'), ('Zapsal', 'vyjadreni_by'),
                     ('Kdy', 'vyjadreni_at')],
                    (vsechny_styly.get(aktualni_list) or {}).get('radkove')), pripona
            except Exception as e:
                print(f'[monitory] Export ze šablony selhal ({e}) — jedu bez formátů.')
        return intranet_sankce._xlsx_bytes(
            _export_cols(sloupce, stav['obdobi'] is None), rows, None, spec['nazev']), 'xlsx'

    async def _export():
        data = await _radky_exportu()
        if not data:
            return
        sablona, pripona = await asyncio.to_thread(_nacti_sablonu, tabulka)
        bajty, pripona = await asyncio.to_thread(_sesit, data, sablona, pripona)
        intranet_sankce._stahni_pres_http(
            bajty, f'{zaklad_exportu}_{datetime.datetime.now():%Y-%m-%d_%H%M}.{pripona}')

    def _sestav_makrem(pokrok=None) -> tuple:
        """Makro podle „makro rozdělení.xlsm": pro každého nákupčího jeden sešit
        s OBĚMA listy (jeho řádky + „není k dispozici"). Bere se celý zvolený
        rozsah (období, „jen bez vyjádření") jako u makra — filtry v hlavičkách
        gridu platí jen pro jeden list, tak se nepoužijí.
        Vrací (bajty ZIPu, souborů, řádků)."""
        def _rozsah(rows):
            if stav['obdobi']:
                rows = [r for r in rows if r.get('obdobi') == stav['obdobi']]
            if stav['jen_bez']:
                rows = [r for r in rows if not (r.get('vyjadreni') or '').strip()]
            return rows

        listy_dat = []   # (list, sloupce, sloupec nákupčího, řádky)
        for ln in listy:
            sl = meta.get(ln, [])
            ks = _sort_klic(sl)
            if not ks:
                continue
            rows = vsechny if ln == aktualni_list else filtruj_dle_sortimentu(
                _nacti(tabulka, ln, stav['obdobi']), sl, vsechna_prava, je_admin)
            listy_dat.append((ln, sl, ks, _rozsah(rows)))
        skupiny = _rozdel_dle_makra([(ln, ks, rows) for ln, _, ks, rows in listy_dat],
                                    _nazvy_nakupcich())
        if not skupiny:
            return None, 0, 0

        sablona, pripona = _nacti_sablonu(tabulka)
        extra = [('Vyjádření', 'vyjadreni'), ('Zapsal', 'vyjadreni_by'), ('Kdy', 'vyjadreni_at')]
        zaklad = f'monitor_{typ}' + (f'_{intranet_sankce._safe_filename(stav["obdobi"])}'
                                     if stav['obdobi'] else '')
        soubory, radku = [], 0
        for i, (nazev, po_listech) in enumerate(skupiny):
            if pokrok:
                pokrok(i / len(skupiny))
            bajty = None
            if sablona:
                try:
                    bajty = _do_sablony_listy(sablona, pripona, [
                        (ln, sl, po_listech[ln], (vsechny_styly.get(ln) or {}).get('radkove'))
                        for ln, sl, _, _ in listy_dat], extra)
                    pri = pripona
                except Exception as e:
                    print(f'[monitory] Export dat ze šablony selhal ({e}) — jedu bez formátů.')
            if bajty is None:
                bajty = intranet_sankce._xlsx_bytes_listy([
                    (ln, _export_cols(sl, stav['obdobi'] is None), po_listech[ln], None)
                    for ln, sl, _, _ in listy_dat])
                pri = 'xlsx'
            soubory.append((f'{zaklad}-{nazev}.{pri}', bajty))
            radku += sum(len(r) for r in po_listech.values())
        return _zip_souboru(soubory), len(soubory), radku

    async def _export_dat_makrem():
        # Sešit na nákupčího trvá i několik sekund (každý nese i všechny řádky
        # „není k dispozici") — ukazujeme procenta.
        stav_pokrok = {'f': 0.0}
        kol_dlg, kruh, kol_popisek = prekryv_kolecko('Připravuji export po nákupčích…')
        kol_dlg.open()

        def _tik():
            kruh.set_value(stav_pokrok['f'] * 100)
            kol_popisek.set_text(f'{stav_pokrok["f"] * 100:.0f} %')
        casovac = ui.timer(0.3, _tik)
        try:
            bajty, souboru, radku = await asyncio.to_thread(
                _sestav_makrem, lambda f: stav_pokrok.update(f=f))
        except Exception as e:
            ui.notify(f'Export dat selhal: {e}', type='negative', timeout=8000)
            return
        finally:
            casovac.cancel()
            kol_dlg.close()
        if not souboru:
            ui.notify('Ve zvoleném období není žádný řádek s nákupčím — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return
        intranet_sankce._stahni_pres_http(
            bajty, f'monitor_{typ}_po_nakupcich_{datetime.datetime.now():%Y-%m-%d_%H%M}.zip')
        intranet_logger.log_activity(
            user_name, 'Monitor',
            f'Export dat po nákupčích – {spec["nazev"]}: {souboru} souborů, {radku} řádků')

    async def _export_dat():
        """Stejný export, jen rozdělený: ZIP se sešitem pro každého nákupčího."""
        if spec.get('export_dat_makrem'):
            await _export_dat_makrem()
            return
        data = await _radky_exportu()
        if not data:
            return
        skupiny = _rozdel_po_nakupcich(data, k_sort)

        def _sestav(sablona, pripona) -> bytes:
            soubory = []
            for kod, puvodni, rows in skupiny:
                bajty, pri = _sesit(rows, sablona, pripona)
                soubory.append((_soubor_nakupciho(zaklad_exportu, kod, puvodni, pri), bajty))
            return _zip_souboru(soubory)

        kol_dlg, _, _ = prekryv_kolecko('Připravuji export po nákupčích…', procenta=False)
        kol_dlg.open()
        try:
            sablona, pripona = await asyncio.to_thread(_nacti_sablonu, tabulka)
            bajty = await asyncio.to_thread(_sestav, sablona, pripona)
        except Exception as e:
            ui.notify(f'Export dat selhal: {e}', type='negative', timeout=8000)
            return
        finally:
            kol_dlg.close()
        intranet_sankce._stahni_pres_http(
            bajty, f'{zaklad_exportu}_po_nakupcich_{datetime.datetime.now():%Y-%m-%d_%H%M}.zip')
        intranet_logger.log_activity(
            user_name, 'Monitor',
            f'Export dat po nákupčích – {spec["nazev"]} / {aktualni_list}: '
            f'{len(skupiny)} souborů, {len(data)} řádků')

    grid = None   # vzniká až pod lištou; spadne-li lišta, filtry nemají co plnit

    def _aplikuj():
        if grid is None:
            return
        data = _zobrazene()
        grid.options['rowData'] = data
        grid.update()
        info.set_text(_info_text(data))

    # -- Ovládací lišta --
    with ui.row().classes('w-full items-center gap-3 mb-2 flex-wrap'):
        if len(listy) > 1:
            def _on_list(e):
                app.storage.user[f'monitor_{typ}_list'] = e.value
                _vykresli_typ.refresh()
            ui.select(listy, value=aktualni_list, label='List') \
                .props('outlined dense options-dense').classes('w-56') \
                .on_value_change(_on_list) \
                .tooltip('Sešit monitoru obsahuje víc sestav — vyberte, kterou chcete vidět.')

        def _on_obd(e):
            stav['obdobi'] = None if e.value == _VSE_OBD else e.value
            app.storage.user[f'monitor_{typ}_obdobi'] = stav['obdobi']
            _aplikuj()
        ui.select([_VSE_OBD] + obdobi_list, value=stav['obdobi'] or _VSE_OBD,
                  label='Období').props('outlined dense options-dense').classes('w-60') \
            .on_value_change(_on_obd)

        def _on_bez(e):
            stav['jen_bez'] = bool(e.value)
            _aplikuj()
        ui.switch('Jen bez vyjádření', value=False).on_value_change(_on_bez) \
            .tooltip('Zobrazí pouze řádky, ke kterým zatím nikdo nic nenapsal.')

        # Ukotvení sloupců — stejné tlačítko jako v Nedodávkách. Volba se pamatuje
        # zvlášť pro každý monitor i list (Makro má na listech jiné sloupce);
        # 👁 je připnuté vždy.
        def _defs_s_kotvou(k):
            return intranet_sankce._s_kotvou(
                _col_defs(sloupce, psat_vse, styly_gridu, meritko), k)
        _, kotva = intranet_sankce._kotva_tlacitko(
            f'monitor_{typ}_kotva_{_norm(aktualni_list)}', _defs_s_kotvou, lambda: grid,
            po_zmene=lambda g: ui.run_javascript(f'({_PO_KOTVE_JS})(getElement({g.id}).api)'))
        if k_sort and smi_vkladat:
            _zvonek_button(typ, user_id, user_name, obdobi_list, lambda: stav['obdobi'],
                           je_admin)

        ui.space()
        info = ui.label(_info_text()).classes('text-sm text-gray-500')
        ui.button(icon='download', text='Export', on_click=_export) \
            .props('color=secondary outline dense no-caps') \
            .tooltip('Stáhne .xlsx podle aktuálního filtru (včetně filtrů v hlavičkách).')
        if k_sort:
            ui.button(icon='folder_zip', text='Export dat', on_click=_export_dat) \
                .props('color=secondary outline dense no-caps') \
                .tooltip('Stáhne ZIP: pro každého nákupčího jeden sešit se všemi listy '
                         'za zvolené období (jako makro rozdělení), pojmenovaný podle '
                         f'číselníku nákupčích. Řádky „{_NEDOSTUPNE}" dostane každý.'
                         if spec.get('export_dat_makrem') else
                         'Stáhne ZIP: pro každého nákupčího (kód sortimentu) zvlášť '
                         '.xlsx podle aktuálního filtru.'
                         + (f' Řádky „{_NEDOSTUPNE}" dostane každý nákupčí.'
                            if spec.get('nedostupne') else ''))
        if smi_vkladat:
            _import_button(typ, user_name, _vykresli_typ.refresh)
        if je_admin:
            _smazat_button(typ, user_name, _vykresli_typ.refresh)

    if psat_vse:
        ui.label('✍️ Vyjádření píšete přímo do žlutého sloupce — zápis se propíše '
                 'do všech označených řádků.').classes('text-xs text-gray-500 mb-1')
    else:
        ui.label('👁️ Sestavu vidíte jen pro čtení – filtrovat, řadit a exportovat '
                 'ale můžete.').classes('text-xs text-gray-500 mb-1')

    ui.add_css(_GRID_CSS)
    grid = ui.aggrid({
        'columnDefs': _defs_s_kotvou(kotva),
        'rowData': _zobrazene(),
        **_volby_rozlozeni(styly_gridu),
        'singleClickEdit': True,
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        'rowSelection': 'multiple',
        'suppressRowClickSelection': True,
        ':getRowId': intranet_sankce._GET_ROW_ID,
        # NiceGUI by jinak sloupce smáčkl na šířku gridu.
    }, auto_size_columns=False).classes('w-full monitor-grid').style(
        _GRID_STYLE + (f'; --ag-font-size: {max(12, round(14 * meritko))}px'   # Quartz má 14
                       if meritko != 1 else ''))

    # -- Zápis vyjádření --
    async def _on_change(e):
        a = e.args or {}
        if a.get('colId') != 'vyjadreni':
            return
        d = a.get('data') or {}
        rid = d.get('id')
        nova = a.get('newValue')
        radek = next((r for r in vsechny if r.get('id') == rid), None)
        if radek is None:
            return
        # Zápis se propíše do všech právě označených řádků (jinak jen do toho jednoho).
        cile = [radek]
        try:
            sel_ids = await ui.run_javascript(
                f"const c=getElement({grid.id});"
                "return (c&&c.api&&c.api.getSelectedRows)?"
                "c.api.getSelectedRows().map(r=>r.id):[];", timeout=5)
        except Exception:
            sel_ids = []
        if sel_ids and rid in sel_ids:
            cile = [r for r in vsechny if r.get('id') in set(sel_ids)]
        pocet = _uloz_vyjadreni(tabulka, cile, _s(nova or ''), user_id, user_name)
        if not pocet:
            return
        intranet_logger.log_activity(
            user_name, 'Monitor',
            f'Vyjádření {spec["nazev"]} – {pocet} řádků')
        if pocet > 1:
            ui.notify(f'Vyjádření zapsáno u {pocet} řádků.', type='positive',
                      position='top', timeout=4000)
        grid.run_grid_method('applyTransaction', {'update': cile})
        info.set_text(_info_text())
    grid.on('cellValueChanged', _on_change)

    # -- Klik na očičko: historie řádku --
    def _on_click(e):
        a = e.args or {}
        if a.get('colId') != '_eye':
            return
        d = a.get('data') or {}
        popis = ' – '.join(x for x in ((d.get(s['k']) and _s(d.get(s['k'])))
                                       for s in sloupce[:2]) if x)
        _zobraz_historii(tabulka, d.get('row_hash'), popis)
    grid.on('cellClicked', _on_click)


# ============================================================
# ==                  IMPORT / MAZÁNÍ (správce)             ==
# ============================================================

def _otevri_import_dialog(typ: str, user_name: str, refresh_fn):
    spec = MONITORY[typ]
    drzeny = {'raw': None, 'name': ''}
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 480px; max-width: 560px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('upload_file', color='primary').classes('text-2xl')
            ui.label(f'Nahrát data – Monitor {spec["nazev"]}') \
                .classes('text-xl font-bold text-gray-800')
        ui.label('Vyberte období, ke kterému data patří. Dávka stejného období se '
                 'nahradí, dříve zapsaná vyjádření zůstanou zachována.') \
            .classes('text-xs text-gray-500 -mt-1')
        ui.label('Listy v sešitu: ' + ', '.join(f'„{l}"' for l in spec['listy'])) \
            .classes('text-xs text-gray-400')

        with ui.row().classes('items-end gap-3 w-full') as row_datum:
            inp_od = ui.input('Období OD').props('type=date outlined dense').classes('flex-1')
            inp_do = ui.input('Období DO').props('type=date outlined dense').classes('flex-1')
        row_datum.set_visibility(True)
        hint = ui.label('Necháte-li prázdné, zkusím období načíst z názvu souboru.') \
            .classes('text-xs text-gray-400 -mt-1')

        stav_lbl = ui.label('').classes('text-sm text-gray-600')
        stav_lbl.set_visibility(False)

        async def _zprac(raw: bytes, name: str):
            od_iso = (inp_od.value or '').strip()
            do_iso = (inp_do.value or '').strip()
            if not (od_iso and do_iso):
                p_od, p_do = _obdobi_z_nazvu(name)
                od_iso = od_iso or p_od
                do_iso = do_iso or p_do
            drzeny['raw'] = raw
            drzeny['name'] = name
            if not (od_iso and do_iso):
                stav_lbl.set_text(f'Soubor „{name}" je načten. Doplňte období OD i DO '
                                  'a klikněte na „Importovat".')
                stav_lbl.set_visibility(True)
                btn_import.set_visibility(True)
                return
            await _spust(raw, name, od_iso, do_iso)

        async def _spust(raw: bytes, name: str, od_iso: str, do_iso: str):
            obdobi = _obdobi_label(od_iso, do_iso)
            stav_pokrok = {'f': 0.0}
            dlg.close()
            kol_dlg, kruh, kol_popisek = prekryv_kolecko(f'Importuji {name}…')
            kol_dlg.open()

            def _tik():
                kruh.set_value(stav_pokrok['f'] * 100)
                kol_popisek.set_text(f'{stav_pokrok["f"] * 100:.0f} %')
            casovac = ui.timer(0.2, _tik)
            try:
                count, listy, err = await asyncio.to_thread(
                    _importuj_sync, raw, typ, obdobi, od_iso, do_iso, user_name,
                    lambda f: stav_pokrok.update(f=f), name)
            finally:
                casovac.cancel()
                kol_dlg.close()
            if err:
                ui.notify(f'Import se nezdařil: {err}', type='negative', timeout=10000)
                dlg.open()
                return
            intranet_logger.log_activity(
                user_name, 'Monitor',
                f'Import {spec["nazev"]} ({", ".join(listy)}) – období {obdobi}: '
                f'{count} řádků')
            ui.notify(f'Import dokončen — období {obdobi}, {count} řádků '
                      f'({", ".join(listy)}).', type='positive', position='top-right',
                      timeout=6000)
            drzeny['raw'] = None
            refresh_fn()

        async def _on_upload(e):
            # Napříč verzemi NiceGUI se obsah nahraného souboru jmenuje různě.
            zdroj = None
            for attr in ('content', 'file', 'stream', 'data', 'file_obj'):
                val = getattr(e, attr, None)
                if val is not None and hasattr(val, 'read'):
                    zdroj = val
                    break
            if zdroj is None:
                ui.notify('Nepodařilo se načíst obsah souboru.', type='negative')
                up.reset()
                return
            try:
                raw = zdroj.read()
                if inspect.isawaitable(raw):
                    raw = await raw
            except Exception as exc:
                ui.notify(f'Chyba čtení souboru: {exc}', type='negative')
                up.reset()
                return
            # Bytes si držíme sami; widget hned uvolníme, ať jde příště nahrát znovu.
            up.reset()
            # NiceGUI 2.x mělo jméno na události, 3.x na FileUpload (e.file.name).
            # Bez jména se neurčí přípona → nevytáhne se šablona a padá i období.
            jmeno = getattr(e, 'name', '') or getattr(zdroj, 'name', '') or drzeny['name']
            await _zprac(raw, jmeno)

        pripony = spec.get('pripony') or ('xlsx', 'xlsm', 'xlsb')
        up = ui.upload(on_upload=_on_upload, auto_upload=True, max_file_size=50_000_000,
                       label='Vybrat soubor ' + ' / '.join('.' + p for p in pripony)) \
            .props('accept=' + ','.join('.' + p for p in pripony)).classes('w-full')

        btn_import = ui.button('Importovat', icon='play_arrow', on_click=lambda: _spust(
            drzeny['raw'], drzeny['name'],
            (inp_od.value or '').strip(), (inp_do.value or '').strip())) \
            .props('unelevated no-caps').classes('bg-blue-600 text-white')
        btn_import.set_visibility(False)

        with ui.row().classes('w-full justify-end'):
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps color=grey-7')
    dlg.open()


def _import_button(typ: str, user_name: str, refresh_fn):
    ui.button('Nahrát data', icon='upload_file',
              on_click=lambda: _otevri_import_dialog(typ, user_name, refresh_fn)) \
        .props('unelevated no-caps') \
        .classes('bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-lg shadow-md px-5')


def _smazat_button(typ: str, user_name: str, refresh_fn):
    spec = MONITORY[typ]

    def _otevri():
        obdobi_list = _seznam_obdobi(spec['tabulka'])
        VSE = '(všechna období)'
        with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3'):
            with ui.row().classes('items-center gap-2'):
                ui.icon('warning', color='red').classes('text-2xl')
                ui.label(f'Smazat data – Monitor {spec["nazev"]}') \
                    .classes('text-xl font-bold text-gray-800')
            ui.label('Mazání je nevratné a smaže i historii změn (včetně zapsaných '
                     'vyjádření). Vyberte rozsah:').classes('text-sm text-gray-600')
            sel = ui.select([VSE] + obdobi_list, value=obdobi_list[0] if obdobi_list else VSE,
                            label='Období').props('outlined dense options-dense').classes('w-72')

            def _smaz():
                obd = None if sel.value == VSE else sel.value
                pocet, err = _smaz_data(spec['tabulka'], obd)
                dlg.close()
                if err:
                    ui.notify(err, type='negative')
                    return
                intranet_logger.log_activity(
                    user_name, 'Monitor',
                    f'Smazání {spec["nazev"]} – {obd or "vše"}: {pocet} řádků')
                ui.notify(f'Smazáno {pocet} řádků.', type='positive', position='top')
                refresh_fn()

            with ui.row().classes('w-full justify-end gap-2'):
                ui.button('Zrušit', on_click=dlg.close).props('flat no-caps color=grey-7')
                ui.button('Smazat', icon='delete_forever', on_click=_smaz) \
                    .props('unelevated no-caps color=red')
        dlg.open()

    ui.button('Smazat data', icon='delete_forever', on_click=_otevri) \
        .props('outline no-caps color=red dense')


def _sorty_uzivatelu() -> dict:
    """{id uživatele: [kód sortimentu, …]} podle práv monitor_sort_*."""
    out = {}
    for kod in intranet_data.ziskej_sortimenty_monitoru():
        for uid in intranet_data.ziskej_uzivatele_s_pravem(pravo_sortimentu(kod)) or {}:
            out.setdefault(int(uid), []).append(kod)
    return out


def _prijemci(ids, autor_id, sorty: dict) -> list:
    """[(id, jméno, e-mail, [kódy sortimentů])] aktivních uživatelů z `ids`
    kromě autora, podle jména."""
    ids = {int(i) for i in ids or ()} - {int(autor_id)}
    return sorted(((u['id'], u['jmeno_cele'], email, sorty.get(int(u['id']), []))
                   for email, u in intranet_data.ziskej_vsechny_uzivatele().items()
                   if int(u['id']) in ids and u['aktivni'] and email),
                  key=lambda x: x[1])


def _nakupci_monitoru(typ: str, autor_id) -> list:
    """Nákupčí: právo na nákupní sortiment a zároveň přístup k monitoru."""
    prava = [f'monitor_{typ}_{r}' for r in ('ctenar', 'zadatel', 'vkladatel', 'admin')]
    sorty = _sorty_uzivatelu()
    return _prijemci(set(sorty) & {int(i) for i in
                                   intranet_data.ziskej_uzivatele_s_pravem(*prava, 'vse') or {}},
                     autor_id, sorty)


def _spravci_monitoru(typ: str, autor_id) -> list:
    """Správci monitoru a SuperAdmini (`vse`) — bez sortimentů, dostanou vše."""
    return _prijemci(intranet_data.ziskej_uzivatele_s_pravem(f'monitor_{typ}_admin', 'vse'),
                     autor_id, {})


def _kody_obdobi(typ: str, obdobi: str) -> set:
    """Kódy nákupčích s vlastními řádky v období — tedy ti, komu Export dat
    vyrobí soubor. Řádky „není k dispozici" se nepočítají."""
    tabulka = MONITORY[typ]['tabulka']
    meta = _nacti_meta(tabulka)
    kody = set()
    for ln in [l for l in MONITORY[typ]['listy'] if l in meta] or list(meta):
        ks = _sort_klic(meta[ln])
        if ks:
            kody |= {_sort_kod(r.get(ks)) for r in _nacti(tabulka, ln, obdobi)
                     if not r.get('_nedostupne')}
    kody.discard('')
    return kody


def _rozeslano(typ: str, druh: str) -> dict:
    """{období: (kdy, kdo)} posledního rozeslání daného druhu."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT obdobi, kdy, kdo FROM {_ROZESLANO_TABULKA} '
                    'WHERE typ=%s AND druh=%s ORDER BY kdy, id', (typ, druh))
        out = {o: (kdy, kdo) for o, kdy, kdo in cur.fetchall()}
        cur.close()
        return out
    except Exception as e:
        print(f'[monitory] Historie rozeslání nejde načíst: {e}')
        return {}
    finally:
        conn.close()


def _zapis_rozeslani(typ: str, druh: str, obdobi: str, prijemcu: int, kdo: str):
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(f'INSERT INTO {_ROZESLANO_TABULKA} (typ, druh, obdobi, prijemcu, kdo) '
                    'VALUES (%s, %s, %s, %s, %s)', (typ, druh, obdobi, prijemcu, kdo))
        conn.commit()
        cur.close()
    except Exception as e:
        print(f'[monitory] Zápis rozeslání selhal: {e}')
    finally:
        conn.close()


def _rozesli(typ: str, prijemci: list, navic: str = '', priloha=None) -> int:
    """Notifikace do zvonečku + e-mail každému z `prijemci`. Bez data/období —
    to chybovalo. Vrací počet e-mailů, které se NEpodařilo odeslat."""
    spec = MONITORY[typ]
    mon = spec['nazev']
    if spec.get('oznameni_export'):
        navic = navic or ' Stáhněte si soubor v exportu.'
    text = (f'Dobrý den,\n\ndo Monitoru {mon} byla nahrána data.{navic}\n\n'
            f'Otevřít portál: {intranet_data.APP_URL}\n\n'
            'Tato zpráva byla odeslána automaticky systémem MojeJIPka.')
    chyb = 0
    for uid, _, email, _ in prijemci:
        intranet_notifikace.pridej(uid, f'Monitor {mon}: nahrána data.')
        if not intranet_emaily.odesli_upozorneni_email(
                email, f'Monitor {mon} – nahrána data', text,
                prilohy=[priloha] if priloha else None):
            chyb += 1
    return chyb


def _sestav_vse(typ: str, obdobi: str) -> tuple:
    """(bajty sešitu, název souboru, řádků) — celé období, všechny listy v jednom
    sešitu, bez rozdělení na nákupčí. Bez řádků (None, None, 0)."""
    spec = MONITORY[typ]
    tabulka = spec['tabulka']
    meta = _nacti_meta(tabulka)
    styly = _nacti_styly(tabulka)
    listy = [l for l in spec['listy'] if l in meta] or list(meta.keys())
    dat = [(ln, meta[ln], _nacti(tabulka, ln, obdobi)) for ln in listy]
    radku = sum(len(rows) for _, _, rows in dat)
    if not radku:
        return None, None, 0
    sablona, pripona = _nacti_sablonu(tabulka)
    bajty = None
    if sablona:
        try:
            bajty = _do_sablony_listy(sablona, pripona, [
                (ln, sl, rows, (styly.get(ln) or {}).get('radkove')) for ln, sl, rows in dat],
                [('Vyjádření', 'vyjadreni'), ('Zapsal', 'vyjadreni_by'), ('Kdy', 'vyjadreni_at')])
        except Exception as e:
            print(f'[monitory] Rozeslat vše ze šablony selhalo ({e}) — jedu bez formátů.')
    if bajty is None:
        bajty = intranet_sankce._xlsx_bytes_listy(
            [(ln, _export_cols(sl), rows, None) for ln, sl, rows in dat])
        pripona = 'xlsx'
    zaklad = f'monitor_{typ}_{intranet_sankce._safe_filename(obdobi)}'
    return bajty, f'{zaklad}.{pripona}', radku


# Když SMTP server limit nehlásí: 10 MB celé zprávy projde skoro všude.
_MAX_ZPRAVA = 10 * 1024 * 1024


def _rozesli_vse(typ: str, obdobi: str, prijemci: list):
    """Sešit celého období e-mailem správcům. Vrací (nedoručených e-mailů, poznámka),
    None = bez dat. Sešit větší, než pošta pustí, nejde — e-mail odejde bez přílohy."""
    bajty, nazev, radku = _sestav_vse(typ, obdobi)
    if not radku:
        return None
    limit = intranet_emaily.max_velikost_zpravy() or _MAX_ZPRAVA
    # base64 nafoukne přílohu o třetinu, + rezerva na text a hlavičky
    if len(bajty) * 4 // 3 + 100_000 > limit:
        mb = f'{len(bajty) / 1024 / 1024:.1f}'.replace('.', ',')
        navic = (f' Data mají {mb} MB, což je víc, než pošta pustí, proto je neposíláme '
                 'v příloze — stáhněte si je v portálu tlačítkem Export.')
        return (_rozesli(typ, prijemci, navic),
                f'Soubor má {mb} MB, přes limit pošty — e-maily odešly bez přílohy.')
    return (_rozesli(typ, prijemci,
                     ' V příloze je posíláme kompletní, za všechny nákupčí.', (nazev, bajty)), '')


def _zvonek_button(typ: str, user_id, user_name: str, obdobi_list: list, vychozi,
                   je_admin: bool):
    """Malý zvoneček (notifikace + e-mail nákupčím) a vedle „Rozeslat vše"
    (totéž správcům monitoru, navíc sešit celého období). `vychozi()` = období
    zvolené právě v gridu. E-mailové adresy příjemců vidí jen správce."""
    spec = MONITORY[typ]

    async def _dialog(druh, nadpis, popis, prazdno, nacti, akce, ikona):
        """Období, seznam příjemců, Rozeslat. `akce(typ, období, příjemci)` běží
        ve vlákně a vrací (nedoručených e-mailů, poznámka), None = bez dat."""
        if not obdobi_list:
            ui.notify('Zatím nejsou nahraná žádná data.', type='warning')
            return
        vsichni = await asyncio.to_thread(nacti, typ, user_id)
        rozeslano = await asyncio.to_thread(_rozeslano, typ, druh)
        prijemci = []      # pro zvolené období; plní _obnov
        bezi = [False]     # pojistka proti dvojkliku na Rozeslat
        with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3'):
            ui.label(f'{nadpis} – Monitor {spec["nazev"]}') \
                .classes('text-xl font-bold text-gray-800')
            ui.label(popis).classes('text-sm text-gray-600')
            obd = vychozi()
            sel = ui.select(obdobi_list, value=obd if obd in obdobi_list else obdobi_list[0],
                            label='Období') \
                .props('outlined dense options-dense').classes('w-72')
            with ui.row().classes('items-center gap-1 text-orange-700') as varovani:
                ui.icon('warning', size='1.2rem')
                varovani_txt = ui.label().classes('text-sm font-bold')
            seznam = ui.column().classes('gap-1')

            async def _obnov():
                obdobi = sel.value
                r = rozeslano.get(obdobi)
                varovani.set_visibility(bool(r))
                if r:
                    kdy = r[0].strftime('%d.%m.%Y %H:%M') if r[0] else '?'
                    varovani_txt.set_text(f'Toto období už bylo rozesláno {kdy} ({r[1]}).')
                btn.set_enabled(False)
                seznam.clear()
                with seznam:
                    ui.label('Načítám příjemce…').classes('text-sm text-gray-500')
                if druh == 'nakupci':
                    # jen nákupčí, kteří v období mají vlastní řádky
                    kody = await asyncio.to_thread(_kody_obdobi, typ, obdobi)
                    if sel.value != obdobi:   # mezitím přepnuto — doběhne novější _obnov
                        return
                    prijemci[:] = [p for p in vsichni if {_sort_kod(k) for k in p[3]} & kody]
                else:
                    prijemci[:] = vsichni
                seznam.clear()
                with seznam:
                    if prijemci:
                        ui.label(f'Příjemci ({len(prijemci)}):') \
                            .classes('text-sm font-bold text-gray-700')
                        with ui.column().classes('gap-0 max-h-60 overflow-auto'):
                            for _, jmeno, email, kody_p in prijemci:
                                with ui.row().classes('items-baseline gap-2 no-wrap'):
                                    if druh == 'nakupci':
                                        ui.label(', '.join(kody_p).upper()) \
                                            .classes('text-sm font-bold text-primary min-w-[3rem]')
                                    ui.label(f'{jmeno} <{email}>' if je_admin else jmeno) \
                                        .classes('text-sm text-gray-700')
                    else:
                        ui.label(prazdno if not vsichni else
                                 'Za toto období nemá vlastní řádky žádný nákupčí '
                                 's přístupem k monitoru.').classes('text-sm text-red-600')
                btn.set_enabled(bool(prijemci))

            async def _rozesli_klik():
                if bezi[0] or not prijemci:
                    return
                bezi[0] = True
                obdobi, komu = sel.value, list(prijemci)
                dlg.close()
                kol_dlg, _, _ = prekryv_kolecko('Rozesílám…', procenta=False)
                kol_dlg.open()
                try:
                    vysl = await asyncio.to_thread(akce, typ, obdobi, komu)
                except Exception as e:
                    ui.notify(f'Rozeslání selhalo: {e}', type='negative', timeout=8000)
                    return
                finally:
                    kol_dlg.close()
                if vysl is None:
                    ui.notify('Za zvolené období nejsou žádná data.', type='warning')
                    return
                chyb, poznamka = vysl
                # Rozesláno = aspoň jeden e-mail došel; jinak by varování lhalo.
                if chyb < len(komu):
                    await asyncio.to_thread(_zapis_rozeslani, typ, druh, obdobi,
                                            len(komu) - chyb, user_name)
                intranet_logger.log_activity(
                    user_name, 'Monitor',
                    f'{nadpis} {spec["nazev"]} – {obdobi}: {len(komu)} příjemců, '
                    f'{chyb} e-mailů selhalo' + (f' ({poznamka})' if poznamka else ''))
                zprava = f'Rozesláno {len(komu)} příjemcům.'
                if chyb:
                    zprava = (f'Rozesláno {len(komu)} příjemcům, {chyb} z nich se nepodařilo '
                              'poslat e-mail (důvod je v logu e-mailů).')
                    if chyb == len(komu):
                        zprava += ' Období se proto nezapsalo jako rozeslané.'
                if poznamka:
                    zprava += ' ' + poznamka
                problem = bool(chyb or poznamka)
                ui.notify(zprava, type='warning' if problem else 'positive', position='top',
                          timeout=10000 if problem else 5000)

            with ui.row().classes('w-full justify-end gap-2'):
                ui.button('Zrušit', on_click=dlg.close).props('flat no-caps color=grey-7')
                btn = ui.button('Rozeslat', icon=ikona, on_click=_rozesli_klik) \
                    .props('unelevated no-caps color=primary')
            sel.on_value_change(lambda _: _obnov())
        dlg.open()
        await _obnov()

    ui.button(icon='notifications', on_click=lambda: _dialog(
        'nakupci', 'Rozeslat oznámení',
        'Nákupčí, kteří mají v období vlastní řádky a přístup k monitoru, dostanou '
        'notifikaci a e-mail, že byla nahrána data za období:',
        'Žádný nákupčí kromě vás nemá přístup k monitoru.',
        _nakupci_monitoru, lambda t, o, p: (_rozesli(t, p), ''), 'notifications')) \
        .props('flat round dense color=grey-7') \
        .tooltip('Rozeslat nákupčím oznámení (notifikace + e-mail), že byla nahrána data.')

    ui.button('Rozeslat vše', icon='forward_to_inbox', on_click=lambda: _dialog(
        'spravci', 'Rozeslat vše',
        'Správci monitoru dostanou notifikaci a e-mail se sešitem všech dat za období '
        '(bez rozdělení na nákupčí):',
        f'Nikdo kromě vás nemá právo „Správce – {spec["nazev"]}".',
        _spravci_monitoru, _rozesli_vse, 'forward_to_inbox')) \
        .props('flat dense no-caps color=grey-7') \
        .tooltip('Pošle e-mailem sešit se všemi daty za období správcům monitoru.')


# ============================================================
# ==                ARCHIV BEZ OP — ZÁLOŽKA                 ==
# ============================================================

def _vykresli_bez_op(sady_imp: list, sady_exp: list, user_name: str, povolene,
                     po_nahrani=None):
    """Záložka „bez OP" u Kupi a Makra (u iTesco celá stránka): náhled uložených dat
    po sadách (víc sad → podzáložky), v jeho liště Export / Export dat / Nahrát data
    jako u monitoru. Import je společný (Makro × Promo pozná sám podle souboru).
    `povolene` = sortimenty nákupčího, export pak nese jen jeho řádky; None = správce."""
    obnov = {}    # sada → znovunačtení seznamu importů v jejím náhledu

    async def _po_importu(sady_s_daty):
        for s in sady_s_daty:
            if s in obnov:
                await obnov[s]()
        if po_nahrani:
            await po_nahrani()

    nahrat = (lambda: _otevri_archiv_import(sady_imp, user_name, _po_importu)) \
        if sady_imp else None
    if not sady_exp:
        # Smí nahrávat, ale do archivu nevidí — zbude samotné tlačítko.
        if nahrat:
            with ui.row().classes('w-full justify-end'):
                _archiv_nahrat_button(nahrat)
        return
    if len(sady_exp) == 1:
        obnov[sady_exp[0]] = _archiv_data_karta(sady_exp[0], user_name, povolene, nahrat)
        return
    with ui.tabs().props('align=left active-color=primary indicator-color=primary') \
            .classes('w-full border-b border-gray-200') as tabs:
        for s in sady_exp:
            ui.tab(s, label=ARCHIVY[s]['nazev'])
    with ui.tab_panels(tabs, value=sady_exp[0]).classes('w-full pt-4'):
        for s in sady_exp:
            with ui.tab_panel(s):
                obnov[s] = _archiv_data_karta(s, user_name, povolene, nahrat)


def _archiv_nahrat_button(on_click):
    """Stejné tlačítko jako „Nahrát data" u monitoru (_import_button)."""
    ui.button('Nahrát data', icon='upload_file', on_click=on_click) \
        .props('unelevated no-caps') \
        .classes('bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-lg shadow-md px-5')


def _otevri_archiv_import(sady: list, user_name: str, po_importu):
    """Dialog „Nahrát data" sekce bez OP: víc souborů najednou, sadu (Makro × Promo)
    i pobočku pozná import sám podle souboru. Po importu zavolá po_importu(sady)."""
    spec = ARCHIVY[sady[0]]
    cekajici = []    # (jméno, bajty) — nahrané, čekají na „Importovat"
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 480px; max-width: 560px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('upload_file', color='primary').classes('text-2xl')
            ui.label(f'Nahrát data – {spec["nazev"]} bez OP') \
                .classes('text-xl font-bold text-gray-800')
        s_pobockou = ' a pobočkou' if any(ARCHIVY[s].get('pobocka') for s in sady) else ''
        ui.label(f'Data se do archivu přidávají; import se stejným datem{s_pobockou} '
                 'nahradí dříve nahraná data.'
                 + (' Sestavu (' + ' × '.join(ARCHIVY[s]['nazev'] for s in sady)
                    + ') pozná import podle souboru.' if len(sady) > 1 else '')) \
            .classes('text-xs text-gray-500 -mt-1')
        inp_datum = ui.input(spec['navic'][0].capitalize(),
                             value=datetime.date.today().isoformat()) \
            .props('type=date outlined dense').classes('w-56')
        seznam = ui.label('').classes('text-sm text-gray-600')
        seznam.set_visibility(False)

        async def _on_upload(e):
            raw, jmeno = await _nacti_upload(e)
            up.reset()
            if raw is None:
                ui.notify('Nepodařilo se načíst obsah souboru.', type='negative')
                return
            cekajici.append((jmeno or 'soubor.xlsx', raw))
            seznam.set_text('Připraveno: ' + ', '.join(j for j, _ in cekajici))
            seznam.set_visibility(True)
            btn_import.set_visibility(True)

        up = ui.upload(on_upload=_on_upload, auto_upload=True, multiple=True,
                       max_file_size=50_000_000,
                       label='Vybrat soubory .xlsx (lze víc najednou)') \
            .props('accept=.xlsx batch').classes('w-full')    # batch: reset() nezruší rozpracované soubory

        async def _importuj():
            datum = (inp_datum.value or '').strip()
            if not datum:
                ui.notify('Zadejte datum.', type='warning')
                return
            soubory = list(cekajici)
            cekajici.clear()
            # Kolečko vzniká nad otevřeným dialogem; ten se zavře až po importu.
            kol_dlg, _, _ = prekryv_kolecko('Importuji…', procenta=False)
            kol_dlg.open()
            vysledky = []
            try:
                for jmeno, raw in soubory:
                    vysledky.append((jmeno, *await asyncio.to_thread(
                        _archiv_import_sync, raw, sady, datum, jmeno, user_name)))
            finally:
                kol_dlg.close()
                dlg.close()
            for jmeno, sada, pridano, nahrazeno, pobocka, err in vysledky:
                if err:
                    ui.notify(f'{jmeno}: {err}', type='negative', timeout=10000)
                    continue
                kde = f'{ARCHIVY[sada]["nazev"]} {pobocka}'.strip()
                navic = f', nahrazeno {nahrazeno} řádků se stejným datem' if nahrazeno else ''
                intranet_logger.log_activity(
                    user_name, 'Monitor', f'Import bez OP – {kde} {datum}: {pridano} řádků{navic}')
                ui.notify(f'{kde} {datum}: přidáno {pridano} řádků{navic}.',
                          type='positive', position='top-right', timeout=6000)
            await po_importu({v[1] for v in vysledky if not v[5]})

        with ui.row().classes('w-full justify-end gap-2'):
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps color=grey-7')
            btn_import = ui.button('Importovat', icon='play_arrow', on_click=_importuj) \
                .props('unelevated no-caps').classes('bg-blue-600 text-white')
            btn_import.set_visibility(False)
    dlg.open()


async def _otevri_archiv_export(sada: str, user_name: str, povolene, po_nakupcich: bool):
    """Dialog exportu jedné sady za zvolené období — .xlsx, u „Export dat" ZIP
    s .xlsx pro každého nákupčího (kód sortimentu) zvlášť."""
    spec = ARCHIVY[sada]
    dnes = datetime.date.today()
    nadpis = 'Export dat' if po_nakupcich else 'Export'
    ikona = 'folder_zip' if po_nakupcich else 'download'
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 480px; max-width: 560px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon(ikona, color='primary').classes('text-2xl')
            ui.label(f'{nadpis} – {spec["nazev"]} bez OP') \
                .classes('text-xl font-bold text-gray-800')
        ui.label(('Stáhne ZIP: pro každého nákupčího (kód sortimentu) zvlášť .xlsx'
                  if po_nakupcich else 'Stáhne .xlsx')
                 + ' se všemi importy zvoleného období.'
                 + (' Jen řádky vašich sortimentů.' if povolene is not None else '')) \
            .classes('text-xs text-gray-500 -mt-1')
        # Klíč volby je rovnou „od|do" měsíce — výběr jen předvyplní období níže.
        vyber_mesic = ui.select({}, label='Importované měsíce') \
            .props('outlined dense').classes('w-full')
        with ui.row().classes('items-center gap-2 w-full no-wrap'):
            inp_od = ui.input('Od', value=dnes.replace(month=1, day=1).isoformat()) \
                .props('type=date outlined dense').classes('flex-1')
            inp_do = ui.input('Do', value=dnes.isoformat()) \
                .props('type=date outlined dense').classes('flex-1')

        def _na_mesic(e):
            if e.value:
                inp_od.value, inp_do.value = e.value.split('|')
        vyber_mesic.on_value_change(_na_mesic)

        async def _exportuj():
            od, do = (inp_od.value or '').strip(), (inp_do.value or '').strip()
            if not od or not do or od > do:
                ui.notify('Zadejte platné období (Od ≤ Do).', type='warning')
                return
            kol_dlg, _, _ = prekryv_kolecko('Připravuji export…', procenta=False)
            kol_dlg.open()
            try:
                data, pocet, err = await asyncio.to_thread(
                    _archiv_export_sync, sada, od, do, povolene, po_nakupcich)
            finally:
                kol_dlg.close()
            if err:
                ui.notify(err, type='negative', timeout=8000)
                return
            dlg.close()
            zaklad = f'{spec.get("soubor", spec["nazev"] + "_bez_OP")}_{od}_{do}'
            intranet_sankce._stahni_pres_http(
                data, f'{zaklad}_po_nakupcich.zip' if po_nakupcich else f'{zaklad}.xlsx')
            intranet_logger.log_activity(
                user_name, 'Monitor',
                f'Export {"dat po nákupčích " if po_nakupcich else ""}bez OP – '
                f'{spec["nazev"]} {od}–{do}: {pocet} řádků')

        with ui.row().classes('w-full justify-end gap-2'):
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps color=grey-7')
            ui.button('Exportovat', icon=ikona, on_click=_exportuj) \
                .props('unelevated no-caps').classes('bg-blue-600 text-white')
    dlg.open()
    # Měsíce se načtou až v otevřeném dialogu — vždy čerstvé, i hned po importu.
    mesice = await asyncio.to_thread(_archiv_mesice_sync, sada)
    vyber_mesic.set_options({
        f'{datetime.date(r, m, 1)}|{datetime.date(r, m, calendar.monthrange(r, m)[1])}':
            f'{m:02d}/{r} — {n:,} řádků'.replace(',', ' ')
        for r, m, n in mesice})


# Náhled uložených dat bez OP vypadá jako vzorový sešit (viz _archiv_grid).
# Písmo a velikost vzoru nese prvek gridu v proměnných, hlavička je bílá jako
# řádek sešitu, její text dědí styl buňky hlavičky (barva, tučnost, velikost).
_XL_CSS = (
    # Excel přečnívající text ořízne, nedává „…".
    '.xl-grid .ag-cell,.xl-grid .ag-cell-value,.xl-grid .ag-header-cell-text'
    '{text-overflow:clip}'
    '.xl-grid .ag-cell{font-family:var(--xl-pismo);font-size:var(--xl-velikost);color:#000}'
    '.xl-grid .ag-header-cell{font-family:var(--xl-pismo);font-size:var(--xl-velikost);'
    'font-weight:normal;color:#000;background:#fff}'
    '.xl-grid .ag-header-cell-label,.xl-grid .ag-header-cell-text{font:inherit;color:inherit}'
    '.xl-grid .xl-h-center .ag-header-cell-label{justify-content:center}'
    '.xl-grid .xl-h-right .ag-header-cell-label{justify-content:flex-end}'
    '.xl-grid .xl-h-top .ag-header-cell-label{align-self:stretch;align-items:flex-start}'
    '.xl-grid .xl-h-bottom .ag-header-cell-label{align-self:stretch;align-items:flex-end}'
)
# Datumy z Excelu leží v datech jako „rrrr-mm-dd hh:mm:ss" (Makro „Platnost
# akce do" i s časem) — datumové formáty vzorů ukazují jen datum.
_XL_DATUM = r'/^(\d{4})-(\d{2})-(\d{2}) \d{2}:\d{2}:\d{2}(\.\d+)?$/'


# Sady s 'autosirka': šířka sloupce = nejdelší text (všech řádků, ne jen
# vykreslených jako u autoSizeColumns AG Gridu) nebo hlavička — zalamovaná
# hlavička jen nejdelším slovem. Výsledek jde do minWidth i flex, takže
# zbylé místo se dělí poměrově a nic se neořízne. Měří canvas písmem buněk.
_AUTOSIRKA_JS = '''(p) => {
  const ctx = (window.__xlCtx ||= document.createElement('canvas').getContext('2d'));
  const radky = [];
  p.api.forEachNode((n) => radky.push(n.data));
  const defs = p.api.getColumnDefs();
  for (const c of defs) {
    const cs = (typeof c.cellStyle === 'object' && c.cellStyle) || {}, hs = c.headerStyle || {};
    ctx.font = `${hs.fontWeight || 'normal'} ${hs.fontSize || __VEL__} ${__FAM__}`;
    const slova = c.wrapHeaderText ? (c.headerName || '').split(/\\s+/) : [c.headerName || ''];
    let w = Math.max(...slova.map((s) => ctx.measureText(s).width)) + 16;
    ctx.font = `${cs.fontWeight || 'normal'} ${cs.fontSize || __VEL__} ${__FAM__}`;
    for (const r of radky) {
      const v = r[c.field];
      if (v === null || v === undefined || v === '') continue;
      w = Math.max(w, ctx.measureText(c.valueFormatter ? c.valueFormatter({value: v}) : String(v)).width + 10);
    }
    c.minWidth = c.flex = Math.ceil(w);
    delete c.width;
  }
  p.api.setGridOption('columnDefs', defs);
}'''


def _xl_cislo_js(fmt) -> str:
    """JS výraz: číslo `v` → text jako v českém Excelu podle formátu sloupce
    (0.0000, #,##0.00, #,##0.00 "Kč"); jinak General — nejvýš 15 platných číslic."""
    m = re.fullmatch(r'(#,##)?0(?:\.(0+))?(.*)', fmt or '')
    if not m:
        return "String(+v.toPrecision(15)).replace('.', ',')"
    des = len(m[2] or '')
    pripona = re.sub(r'\\(.)', r'\1', m[3]).replace('"', '')
    return (f"v.toLocaleString('cs-CZ', {{minimumFractionDigits: {des}, "
            f"maximumFractionDigits: {des}, useGrouping: {'true' if m[1] else 'false'}}})"
            + (f' + {json.dumps(pripona)}' if pripona else ''))


def _archiv_grid(spec: dict) -> tuple:
    """(volby gridu, styl prvku) náhledu archivu jako vzorový sešit: šířky
    sloupců (znaky → px), výšky řádků, hlavička ze _styly_hlavicky(), buňky
    podle `font`/`pismo`/`formaty` (stejně jako export). Excel zarovná čísla
    a datumy vpravo, text vlevo, pokud sloupec nemá zarovnání vlastní.
    Šířka vzoru je minimum, flex sloupce poměrově roztáhne na celý grid."""
    from types import SimpleNamespace
    pismo, pt = spec.get('font', 'Calibri'), spec.get('pismo', 11)
    # Šířka číslice výchozího písma a výchozí řádek, z nich Excel počítá
    # rozměry: Calibri 11 / Arial 10 → 7 px a 15 b, Calibri 12 → 8 px a 15,75 b.
    cislice, radek_pt = (8, 15.75) if pt >= 12 else (7, 15)
    styly = _styly_hlavicky()
    vyska, sloupce = spec['hlavicka']
    defs = []
    for i, (nazev, (sirka, styl)) in enumerate(zip(spec['sloupce'] + spec['navic'], sloupce)):
        s = styly.get(styl, {})
        al = s.get('alignment')
        hlav = _bunka_styl(SimpleNamespace(fill=s.get('fill'), font=s.get('font'), alignment=al))
        if s.get('border'):
            hlav['boxShadow'] = 'inset -1px -1px 0 #000'
        tridy = ['xl-h-top' if al is not None and al.vertical == 'top' else 'xl-h-bottom']
        if al is not None and al.horizontal in ('center', 'right'):
            tridy.append('xl-h-' + al.horizontal)
        fmt, zarovnani, bodu = (tuple(spec.get('formaty', {}).get(i, ())) + (None,) * 3)[:3]
        if spec.get('datum_text') and i == len(spec['sloupce']):
            zarovnani = 'center'       # „staženo z webu" — viz export
        bunka = {'fontSize': f'{round(bodu * 4 / 3, 1)}px'} if bodu else {}
        c = {'field': f'c{i}', 'headerName': nazev, 'headerStyle': hlav,
             'headerClass': ' '.join(tridy), 'wrapHeaderText': bool(al is not None and al.wrap_text),
             'minWidth': (w := int((256 * sirka + 128 // cislice) / 256 * cislice)), 'flex': w,
             'sortable': False, 'resizable': True,
             ':valueFormatter': ('(p) => { const v = p.value; if (typeof v === "number") return '
                                 + _xl_cislo_js(fmt) + '; const m = ' + _XL_DATUM
                                 + '.exec(v); return m ? +m[3] + "." + +m[2] + "." + m[1] : (v ?? ""); }'),
             ':tooltipValueGetter': '(p) => p.valueFormatted ?? p.value'}
        if zarovnani:
            c['cellStyle'] = {**bunka, 'textAlign': zarovnani}
        else:
            c[':cellStyle'] = (f'(p) => Object.assign({json.dumps(bunka)}, {{textAlign: '
                               f'typeof p.value === "number" || {_XL_DATUM}.test(p.value) '
                               f'? "right" : "left"}})')
        defs.append(c)
    volby ={'columnDefs': defs, 'defaultColDef': {'cellDataType': False},
             'headerHeight': round((vyska or radek_pt) * 4 / 3),
             'rowHeight': round(radek_pt * 4 / 3)}
    rodina = f'"{pismo}", ' + ('Carlito, ' if pismo == 'Calibri' else '') + 'Arial, sans-serif'
    velikost = f'{round(pt * 4 / 3, 1)}px'
    if spec.get('autosirka'):
        volby[':onFirstDataRendered'] = _AUTOSIRKA_JS.replace('__FAM__', json.dumps(rodina)) \
            .replace('__VEL__', json.dumps(velikost))
    return volby, f'; --xl-pismo: {rodina}; --xl-velikost: {velikost}'


def _archiv_data_karta(sada: str, user_name: str, povolene=None, nahrat=None):
    """Náhled uložených dat jednoho importu — sloupce a hodnoty jako ve vzoru
    (export), prvních N řádků podle volby (nebo všechny); grid sahá do spodku
    okna. V liště Export / Export dat / Nahrát data (nahrat = otevření importu,
    None = uživatel nahrávat nesmí). Vrací funkci, která znovu načte seznam importů."""
    spec = ARCHIVY[sada]
    radku = app.storage.user.get('monitor_archiv_radku', _ARCHIV_RADKU_VYCHOZI)
    if radku not in _ARCHIV_RADKU:
        radku = _ARCHIV_RADKU_VYCHOZI

    with ui.card().classes('p-6 rounded-2xl gap-3 w-full'):
        with ui.row().classes('items-center gap-3 w-full'):
            ui.label('Uložená data').classes('text-base font-bold text-gray-700')
            vyber = ui.select({}, label='Import').props('outlined dense').classes('w-48')
            vyber_radku = ui.select(_ARCHIV_RADKU, value=radku, label='Řádků') \
                .props('outlined dense').classes('w-28')
            info = ui.label('').classes('text-sm text-gray-500')
            ui.space()
            # Stejná trojice tlačítek jako v liště monitoru; období se volí v dialogu.
            ui.button(icon='download', text='Export',
                      on_click=lambda: _otevri_archiv_export(sada, user_name, povolene, False)) \
                .props('color=secondary outline dense no-caps') \
                .tooltip('Stáhne .xlsx za zvolené období.')
            if _archiv_sort_idx(sada) is not None:
                ui.button(icon='folder_zip', text='Export dat',
                          on_click=lambda: _otevri_archiv_export(sada, user_name, povolene, True)) \
                    .props('color=secondary outline dense no-caps') \
                    .tooltip('Stáhne ZIP: pro každého nákupčího (kód sortimentu) zvlášť .xlsx '
                             'za zvolené období.')
            if nahrat:
                _archiv_nahrat_button(nahrat)
        ui.add_css(_XL_CSS)
        volby, styl = _archiv_grid(spec)
        grid = ui.aggrid({
            **volby,
            'rowData': [],
            'suppressMovableColumns': True,
            'enableCellTextSelection': True,
        }, auto_size_columns=False).classes('w-full fit-vyska xl-grid') \
            .style(_GRID_STYLE + '; height: calc(100vh - 230px)' + styl)
        # Výšku do spodku okna dopočítá prohlížeč — nad gridem je podle stránky
        # různě záložek. gridReady přijde po každém grid.update().
        grid.on('gridReady', js_handler=_FIT_VYSKA_JS % grid.id)

    async def _nacti(_=None):
        radky, celkem = [], 0
        limit = vyber_radku.value or 0
        app.storage.user['monitor_archiv_radku'] = limit
        if vyber.value:
            datum_iso, misto = vyber.value.split('|')
            radky, celkem = await asyncio.to_thread(
                _archiv_nahled_sync, sada, datum_iso, misto, limit, povolene)
        grid.options['rowData'] = radky
        grid.update()
        info.set_text(f'zobrazeno {len(radky):,} z {celkem:,}'.replace(',', ' ')
                      if len(radky) < celkem else '')

    vyber.on_value_change(_nacti)
    vyber_radku.on_value_change(_nacti)

    async def _nacti_importy():
        davky = await asyncio.to_thread(_archiv_davky_sync, sada)
        volby = {f'{d.isoformat()}|{m}': f'{_datum_cz(d)} {m}'.strip()
                 for d, m, _ in davky}
        stara = vyber.value
        nova = stara if stara in volby else next(iter(volby), None)
        vyber.set_options(volby, value=nova)
        if nova == stara:          # jinak načte změna výběru
            await _nacti()

    ui.timer(0, _nacti_importy, once=True)
    return _nacti_importy

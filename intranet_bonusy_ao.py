# -*- coding: utf-8 -*-
"""Analytické oddělení → Pobočkové bonusy — 14 pobočkových dlaždic, v každé sekce „Podkladová tabulka“.

Struktura podkladové tabulky je 1:1 podle vzoru
„vzorová podkladová tabulka.xlsx“ (list Podklad_*): 47 sloupců od
„IČO - zadané“ po „nastavení Sklad6“.
"""

import asyncio
import datetime
import inspect
import io
import math
import os
import re
import tempfile
import unicodedata
import zipfile
from collections import Counter
from xml.sax.saxutils import escape

import mysql.connector
from nicegui import app, ui

import intranet_data
import intranet_jobs
import intranet_kontakty_asm
import intranet_kpi
import intranet_logger
import intranet_prava
import intranet_sankce
from intranet_ui_utils import prekryv_kolecko, refreshable_na_klienta

POBOCKY = [
    'Praha', 'Pardubice', 'Most', 'Jilemnice', 'Liberec', 'Nová role', 'Brno',
    'Ostrava', 'Plzeň', 'Olomouc', 'České Budějovice', 'Hodonín',
    'Horšovský Týn', 'Zlín',
]

INTERVALY = ['Měsíční', 'Kvartální', 'Pololetní', 'Roční']
SKLAD6 = ['Ano', 'Ano – Centrála', 'Ano – Skupinový']
AN = ['A', 'N']

# (db pole, hlavička ve vzoru, typ, šířka v gridu)
# typ: text | an | datum | cislo | procento | interval | sklad6
SLOUPCE = [
    ('ico_zadane',             'IČO - zadané',                            'text',     110),
    ('pobocka',                'Pobočka',                                 'text',     110),
    ('databaze',               'Databáze',                                'text',      90),
    ('ico_kontrola',           'IČO - kontrola',                          'text',     110),
    ('nazev_jmeno',            'Název jméno',                             'text',     200),
    ('nazev_provozovny',       'Název provozovny',                        'text',     200),
    ('dalsi_odbery',           'Další odběry (pobočky)',                  'text',     160),
    ('typ_bonusu',             'Typ bonusu',                              'text',     120),
    ('interval',               'Interval',                                'interval', 120),
    ('datum_od',               'Od',                                      'datum',    105),
    ('datum_do',               'Do',                                      'datum',    105),
    ('majetek',                'Majetek',                                 'text',     130),
    ('investice',              'Investice',                               'text',     130),
    ('cislo_dokladu',          'Číslo dokladu s prodlouženou splatností', 'text',     170),
    ('obrat_dp',               'Obrat - DP',                              'an',        95),
    ('bonus_dp',               'Bonus - DP',                              'an',        95),
    ('obrat_akce',             'Obrat - Akce',                            'an',       100),
    ('bonus_akce',             'Bonus - Akce',                            'an',       100),
    ('tabak',                  'Tabák',                                   'an',        80),
    ('ceniny',                 'Ceniny',                                  'an',        80),
    ('nektar_natura',          'Nektar Natura',                           'an',       110),
    ('premier_wines',          'Premier Wines',                           'an',       110),
    ('eso',                    'ESO',                                     'an',        70),
    ('pivo',                   'Pivo',                                    'an',        70),
    ('vyjmuto_z_obratu',       'Vyjmuto z obratu',                        'text',     160),
    ('bonus_pouze_nadrazena',  'Bonus pouze z nadřazené skupiny',         'text',     200),
    ('minimalni_odber',        'Minimální odběr',                         'cislo',    120),
    ('skupina',                'Skupina',                                 'text',     140),
    ('poznamka',               'Poznámka',                                'text',     200),
    ('poznamka_investice',     'Poznámka k investici',                    'text',     200),
    ('procento_bonusu',        '% bonusu',                                'procento',  95),
    ('procento_bonusu_tabak',  '% bonusu tabák',                          'procento', 110),
] + [
    sl
    for i in range(1, 8)
    for sl in ((f'interval_bonusu_{i}', 'interval bonusu', 'cislo', 120),
               (f'procento_{i}',        '%',               'procento', 80))
] + [
    ('sklad6',                 'nastavení Sklad6',                        'sklad6',   150),
]

_SQL_TYP = {
    'text':     'TEXT',
    'an':       'VARCHAR(3)',
    'datum':    'DATE',
    'cislo':    'DECIMAL(18,2)',
    'procento': 'DECIMAL(9,6)',
    'interval': 'VARCHAR(30)',
    'sklad6':   'VARCHAR(30)',
}
_TYP = {f: t for f, _h, t, _w in SLOUPCE}
POLE = [f for f, _h, _t, _w in SLOUPCE]
# `interval` je v MySQL rezervované slovo → všechna pole v SQL v backticích.
POLE_SQL = ', '.join(f'`{f}`' for f in POLE)

TABULKA = 'bonusy_ao_podklad'


# ─── normalizace / převody ────────────────────────────────────────────────────

def _norm(s) -> str:
    """Malá písmena bez diakritiky, sloučené mezery — pro porovnávání hlaviček."""
    s = ''.join(c for c in unicodedata.normalize('NFKD', str(s or ''))
                if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', s).strip().lower()


_INTERVAL_MAPA = {
    'mesicne': 'Měsíční', 'mesicni': 'Měsíční',
    'ctvrtletne': 'Kvartální', 'kvartalni': 'Kvartální', 'ctvrtletni': 'Kvartální',
    'pololetne': 'Pololetní', 'pololetni': 'Pololetní',
    'rocne': 'Roční', 'rocni': 'Roční',
}
_SKLAD6_MAPA = {
    'ano': 'Ano',
    'ano - centrala': 'Ano – Centrála', 'ano - na centrale': 'Ano – Centrála',
    'ano centrala': 'Ano – Centrála',
    'ano - skupinovy': 'Ano – Skupinový', 'ano skupinovy': 'Ano – Skupinový',
}


def preved(typ: str, hodnota):
    """Hodnota z Excelu / z editace gridu → hodnota do DB (nebo None)."""
    if hodnota is None:
        return None
    if isinstance(hodnota, str):
        hodnota = hodnota.strip()
        if not hodnota:
            return None

    if typ == 'datum':
        if isinstance(hodnota, datetime.datetime):
            return hodnota.date()
        if isinstance(hodnota, datetime.date):
            return hodnota
        for fmt in ('%d.%m.%Y', '%Y-%m-%d', '%d.%m.%y', '%d/%m/%Y'):
            try:
                return datetime.datetime.strptime(str(hodnota).strip(), fmt).date()
            except ValueError:
                continue
        return None

    if typ in ('cislo', 'procento'):
        if isinstance(hodnota, bool):
            return None
        if isinstance(hodnota, (int, float)):
            cislo = float(hodnota)
        else:
            txt = re.sub(r'[^\d,.\-]', '', str(hodnota)).replace(',', '.')
            if txt.count('.') > 1:            # 1.234.567 → oddělovač tisíců
                txt = txt.replace('.', '')
            try:
                cislo = float(txt)
            except ValueError:
                return None
            # ponytail: procento zadané jako „3" bereme jako 3 %, „0,03" jako zlomek.
            # Hranice 1 = 100 %; vyšší bonus než 100 % neexistuje.
            if typ == 'procento' and cislo > 1:
                cislo /= 100.0
        return round(cislo, 6 if typ == 'procento' else 2)

    if typ == 'an':
        z = _norm(hodnota)[:1].upper()
        return z if z in ('A', 'N') else None

    if typ == 'interval':
        return _INTERVAL_MAPA.get(_norm(hodnota)) or (
            hodnota if hodnota in INTERVALY else None)

    if typ == 'sklad6':
        return _SKLAD6_MAPA.get(_norm(hodnota).replace('–', '-')) or (
            hodnota if hodnota in SKLAD6 else None)

    return str(hodnota)[:2000]


# Jiné názvy téhož sloupce v podkladovkách jednotlivých poboček.
_ALIASY_HLAVICEK = {
    'dalsi_odbery':       ('Odběr další pobočky',),
    'poznamka_investice': ('Poznámka investice',),
    'skupina':            ('Za celé IČO',),
}


def _klic_hlavicky(s) -> str:
    """_norm bez mezer a pomlček — „IČO-zadané" == „IČO - zadané"."""
    return re.sub(r'[\s\-–—_]+', '', _norm(s))


def mapuj_hlavicky(hlavicka: list) -> dict:
    """Hlavičkový řádek z Excelu → {index sloupce: db pole}.

    Opakující se hlavičky („interval bonusu", „%") se párují zleva doprava,
    takže sedmice dvojic skončí ve správných polích.
    """
    volne = list(enumerate(_klic_hlavicky(h) for h in hlavicka))
    mapa = {}
    for pole, hlav, _t, _w in SLOUPCE:
        cile = {_klic_hlavicky(x) for x in (hlav, *_ALIASY_HLAVICEK.get(pole, ()))}
        for poz, (idx, h) in enumerate(volne):
            if h in cile:
                mapa[idx] = pole
                del volne[poz]
                break
    return mapa


# ─── DB ───────────────────────────────────────────────────────────────────────

_BONUSY_DB_INIT_HOTOVO = False  # schéma jen jednou za běh procesu


def inicializace_bonusy_ao_db():
    global _BONUSY_DB_INIT_HOTOVO
    if _BONUSY_DB_INIT_HOTOVO:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        sloupce_ddl = ',\n                '.join(
            f'`{f}` {_SQL_TYP[t]}' for f, _h, t, _w in SLOUPCE)
        cur = conn.cursor()
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA} (
                id      INT AUTO_INCREMENT PRIMARY KEY,
                pobocka_klic VARCHAR(50) NOT NULL,
                poradi  INT NOT NULL DEFAULT 0,
                {sloupce_ddl},
                INDEX idx_pobocka (pobocka_klic, poradi)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        conn.commit()
        cur.close()
        _BONUSY_DB_INIT_HOTOVO = True
    except Exception as e:
        print(f'[bonusy_ao] Chyba inicializace DB: {e}')
    finally:
        conn.close()


def nacti_radky(pobocka: str) -> list[dict]:
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            f'SELECT id, {POLE_SQL} FROM {TABULKA} '
            f'WHERE pobocka_klic=%s ORDER BY poradi, id', (pobocka,))
        radky = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    for r in radky:
        for f in POLE:
            v = r[f]
            if _TYP[f] == 'datum':
                r[f] = v.strftime('%d.%m.%Y') if v else ''
            elif _TYP[f] in ('cislo', 'procento'):
                r[f] = float(v) if v is not None else None
            else:
                r[f] = v or ''
    return radky


def pridej_radek(pobocka: str, typ_bonusu: str | None = None) -> int:
    """Nový prázdný řádek. `typ_bonusu` ho rovnou zařadí do sekce."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT COALESCE(MAX(poradi), 0) + 1 FROM {TABULKA} '
                    f'WHERE pobocka_klic=%s', (pobocka,))
        poradi = cur.fetchone()[0]
        cur.execute(f'INSERT INTO {TABULKA} '
                    f'(pobocka_klic, poradi, `pobocka`, `typ_bonusu`) '
                    f'VALUES (%s, %s, %s, %s)',
                    (pobocka, poradi, pobocka, typ_bonusu or ''))
        conn.commit()
        rid = cur.lastrowid
        cur.close()
        return rid
    finally:
        conn.close()


def uloz_bunku(rid: int, pole: str, hodnota) -> None:
    if pole not in POLE:                       # název sloupce jde do SQL přímo
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(f'UPDATE {TABULKA} SET `{pole}`=%s WHERE id=%s',
                    (preved(_TYP[pole], hodnota), rid))
        conn.commit()
        cur.close()
    finally:
        conn.close()


def smaz_radky(ids: list[int]) -> list[dict]:
    """Smaže řádky a vrátí jejich úplnou zálohu pro `obnov_radky` (undo)."""
    if not ids:
        return []
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        misto = ','.join(['%s'] * len(ids))
        cur.execute(f'SELECT * FROM {TABULKA} WHERE id IN ({misto})', tuple(ids))
        zaloha = cur.fetchall()
        cur.execute(f'DELETE FROM {TABULKA} WHERE id IN ({misto})', tuple(ids))
        conn.commit()
        cur.close()
        return zaloha
    finally:
        conn.close()


def obnov_radky(zaloha: list[dict]) -> int:
    """Vrátí zpět řádky smazané přes `smaz_radky` – včetně id a pořadí."""
    if not zaloha:
        return 0
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        sl = list(zaloha[0])
        cur = conn.cursor()
        cur.executemany(
            f'INSERT INTO {TABULKA} ({", ".join(f"`{s}`" for s in sl)}) '
            f'VALUES ({", ".join(["%s"] * len(sl))})',
            [tuple(r[s] for s in sl) for r in zaloha])
        conn.commit()
        pocet = cur.rowcount
        cur.close()
        return pocet
    finally:
        conn.close()


def uloz_import(pobocka: str, radky: list[dict], nahradit: bool) -> int:
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        if nahradit:
            cur.execute(f'DELETE FROM {TABULKA} WHERE pobocka_klic=%s', (pobocka,))
            poradi = 0
        else:
            cur.execute(f'SELECT COALESCE(MAX(poradi), 0) FROM {TABULKA} '
                        f'WHERE pobocka_klic=%s', (pobocka,))
            poradi = cur.fetchone()[0]
        sql = (f'INSERT INTO {TABULKA} (pobocka_klic, poradi, {POLE_SQL}) '
               f'VALUES ({", ".join(["%s"] * (len(POLE) + 2))})')
        data = []
        for r in radky:
            poradi += 1
            data.append((pobocka, poradi, *[r.get(f) for f in POLE]))
        cur.executemany(sql, data)
        conn.commit()
        cur.close()
        return len(data)
    finally:
        conn.close()


# ─── import z Excelu ──────────────────────────────────────────────────────────

def nacti_listy(raw: bytes) -> list[str]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def parsuj_excel(raw: bytes, list_nazev: str, pobocka: str) -> tuple[list[dict], str]:
    """Vrátí (řádky připravené k uložení, chybová hláška)."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb[list_nazev]
        radky_it = ws.iter_rows(values_only=True)
        try:
            hlavicka = next(radky_it)
        except StopIteration:
            return [], 'List je prázdný.'
        mapa = mapuj_hlavicky(list(hlavicka))
        if len(mapa) < 10:
            return [], ('V prvním řádku listu nejsou hlavičky podkladové tabulky '
                        f'(rozpoznáno {len(mapa)} sloupců).')
        vysledek = []
        for radek in radky_it:
            if not any(v is not None and str(v).strip() != '' for v in radek):
                continue
            zaznam = {f: None for f in POLE}
            for idx, pole in mapa.items():
                if idx < len(radek):
                    zaznam[pole] = preved(_TYP[pole], radek[idx])
            zaznam['pobocka'] = zaznam.get('pobocka') or pobocka
            vysledek.append(zaznam)
        return vysledek, ''
    except KeyError:
        return [], f'List „{list_nazev}" v souboru není.'
    finally:
        wb.close()


# ─── UI ───────────────────────────────────────────────────────────────────────

# Chování gridu 1:1 jako tabulky v modulu Sankce: výška do patičky okna a
# sloupce nejdřív roztažené na obsah, pak dorovnané na plnou šířku tabulky.
_GRID_STYLE = 'height: calc(100vh - 360px); min-height: 420px'
_BEZ_TYPU = '(bez typu)'


def _typ_bonusu(radek: dict) -> str:
    return str(radek.get('typ_bonusu') or '').strip() or _BEZ_TYPU


def _klic_typu(radek: dict) -> str:
    """Klíč záložky — „ODD + Zápočet", „ODD + zápočet" i „ODD+ZÁPOČET" jsou jeden typ."""
    t = _typ_bonusu(radek)
    return t if t == _BEZ_TYPU else _klic_hlavicky(t)


_AUTOSIZE_FIT = (
    "function(p){var api=p.api;if(!api||!api.autoSizeAllColumns||!api.sizeColumnsToFit)return;"
    "requestAnimationFrame(function(){api.autoSizeAllColumns();"
    "var cols=api.getColumns?api.getColumns():null;if(!cols)return;"
    "var lim=cols.filter(function(c){return c.isVisible();})"
    ".map(function(c){return{key:c.getColId(),minWidth:Math.ceil(c.getActualWidth())};});"
    "api.sizeColumnsToFit({columnLimits:lim});});}"
)

_FMT_PROCENTO = ("function(p){return (p.value===null||p.value===undefined||p.value==='')"
                 " ? '' : (p.value*100).toFixed(2).replace('.',',')+' %';}")
_FMT_CISLO = ("function(p){return (p.value===null||p.value===undefined||p.value==='')"
              " ? '' : Number(p.value).toLocaleString('cs-CZ');}")


def _col_defs() -> list[dict]:
    cols = [{
        'headerName': '', 'field': '_sel', 'width': 44, 'minWidth': 44, 'maxWidth': 44,
        'pinned': 'left', 'checkboxSelection': True, 'headerCheckboxSelection': True,
        'sortable': False, 'editable': False, 'resizable': False, 'filter': False,
        'suppressMovable': True, 'headerTooltip': 'Označení řádků ke smazání',
    }]
    for pole, hlav, typ, sirka in SLOUPCE:
        col = {'headerName': hlav, 'field': pole, 'width': sirka,
               'editable': pole != 'pobocka', 'sortable': True, 'filter': True,
               'headerTooltip': hlav}
        if typ in ('interval', 'sklad6', 'an'):
            col['cellEditor'] = 'agSelectCellEditor'
            col['cellEditorParams'] = {
                'values': {'interval': INTERVALY, 'sklad6': SKLAD6, 'an': AN}[typ]}
        elif typ == 'procento':
            col[':valueFormatter'] = _FMT_PROCENTO
            col['type'] = 'numericColumn'
        elif typ == 'cislo':
            col[':valueFormatter'] = _FMT_CISLO
            col['type'] = 'numericColumn'
        cols.append(col)
    return cols


def _podkladova_tabulka(pobocka: str, user_name: str) -> None:
    # `kos` = zásobník smazaných dávek (undo), `kotva` = element mimo _grid_box,
    # na kterém přežije timer refresh gridu
    stav = {'radky': nacti_radky(pobocka), 'grids': {}, 'tab': None,
            'kos': [], 'kotva': None, 'jen_aktivni': False}

    def _viditelne(radky: list[dict]) -> list[dict]:
        if not stav['jen_aktivni']:
            return radky
        dnes = datetime.date.today()
        return [r for r in radky if podklad_aktivni(r, dnes)]

    def _tlacitko_import():
        # dlg_import vzniká až níž — lambda ho dohledá až při kliknutí
        ui.button('Import z Excelu', icon='upload_file',
                  on_click=lambda: dlg_import.open()) \
            .props('color=teal outline no-caps dense')

    @ui.refreshable
    def _grid_box():
        stav['grids'] = {}
        skupiny: dict[str, list[dict]] = {}
        zapisy: dict[str, Counter] = {}
        for r in stav['radky']:
            k = _klic_typu(r)
            skupiny.setdefault(k, []).append(r)
            zapisy.setdefault(k, Counter())[_typ_bonusu(r)] += 1
        # popisek záložky = nejčastější zápis typu v datech
        stav['nazvy'] = {k: c.most_common(1)[0][0] for k, c in zapisy.items()}
        poradi = sorted(skupiny, key=lambda k: (k == _BEZ_TYPU, stav['nazvy'][k].lower()))

        def _on_change(e):
            a = e.args or {}
            pole = a.get('colId')
            if pole not in POLE:
                return
            rid = (a.get('data') or {}).get('id')
            if not rid:
                return
            uloz_bunku(int(rid), pole, a.get('newValue'))
            for r in stav['radky']:
                if r['id'] == rid:
                    r[pole] = a.get('newValue')
                    break
            if pole == 'typ_bonusu':      # řádek patří do jiné podsekce
                _grid_box.refresh()

        def _panel(typ: str, vsechny: list[dict]):
            radky = _viditelne(vsechny)
            # grid se staví až pro aktivní záložku – jinak má nulovou šířku
            # a autosize sloupců na obsah se spočítá špatně
            # aggrid má template `<div></div>` bez slotu → potomci se nevykreslí;
            # kontextové menu musí viset na obalu, event z gridu k němu probublá
            obal = ui.element('div').classes('w-full')
            with obal:
                grid = ui.aggrid({
                    'columnDefs': _col_defs(),
                    'rowData': radky,
                    'defaultColDef': {'resizable': True, 'sortable': True, 'filter': True},
                    'rowHeight': 32,
                    'rowSelection': 'multiple',
                    'suppressRowClickSelection': True,
                    'suppressMovableColumns': True,
                    'singleClickEdit': True,
                    'stopEditingWhenCellsLoseFocus': True,
                    ':onFirstDataRendered': _AUTOSIZE_FIT,
                    ':onGridSizeChanged': _AUTOSIZE_FIT,
                    ':getRowId': 'function(p){return String(p.data.id);}',
                }).classes('w-full').style(_GRID_STYLE)
                with ui.context_menu():         # pravý klik kamkoliv do dat
                    ui.menu_item('Přidat řádek', _pridej)
            stav['grids'][typ] = grid
            grid.on('cellValueChanged', _on_change)

            # Delete smaže označené řádky, jinak ten pod kurzorem (ne při editaci).
            # Event je pojmenovaný po kotvě, ne po gridu – ui.on visí na layoutu
            # a při každém refreshi by přibyl mrtvý listener.
            grid._props['options'][':onCellKeyDown'] = (
                "function(p){"
                "var e=p.event;if(!e)return;"
                "if(e.key!=='Delete'&&e.key!=='Del')return;"
                "if(p.api.getEditingCells().length)return;"
                "var s=p.api.getSelectedRows().filter(function(r){return r&&r.id;})"
                ".map(function(r){return r.id;});"
                "if(!s.length&&p.data&&p.data.id)s=[p.data.id];"
                "if(!s.length)return;"
                "e.preventDefault();"
                f"emitEvent('bonusy_del_{stav['kotva'].id}',{{ids:s}});"
                "}")

            async def _smaz(g=grid):
                vybrane = await g.get_selected_rows()
                _smaz_ids([int(r['id']) for r in vybrane if r.get('id')])

            with ui.row().classes('w-full justify-between items-center mt-2'):
                pocet = (f'{len(radky)} z {len(vsechny)}' if stav['jen_aktivni']
                         else str(len(radky)))
                ui.label(f'Řádků: {pocet} · pravý klik = přidat řádek '
                         f'· Delete = smazat řádek').classes('text-sm text-gray-500')
                with ui.row().classes('items-center gap-2'):
                    if stav['kos']:
                        ui.button(f'Vrátit smazání ({len(stav["kos"][-1])})',
                                  icon='undo', on_click=_vrat_smazani) \
                            .props('color=primary outline no-caps dense')
                    ui.button('Smazat označené', icon='delete', on_click=_smaz) \
                        .props('color=negative outline no-caps dense')

        if not poradi:
            ui.label('Žádné řádky.').classes('text-sm text-gray-500')
            with ui.row().classes('items-center gap-2'):
                # prázdná tabulka nemá kam kliknout pravým tlačítkem
                ui.button('Přidat řádek', icon='add', on_click=_pridej) \
                    .props('color=primary outline no-caps dense')
                if stav['kos']:     # smazaný poslední řádek musí jít vrátit
                    ui.button(f'Vrátit smazání ({len(stav["kos"][-1])})',
                              icon='undo', on_click=_vrat_smazani) \
                        .props('color=primary outline no-caps dense')
                _tlacitko_import()
            return

        if stav.get('tab') not in poradi:
            stav['tab'] = poradi[0]

        def _prepni(e):
            if e.value and e.value != stav['tab']:
                stav['tab'] = e.value
                _grid_box.refresh()

        def _prepni_aktivni(e):
            if bool(e.value) != stav['jen_aktivni']:
                stav['jen_aktivni'] = bool(e.value)
                _grid_box.refresh()

        with ui.row().classes('w-full items-center no-wrap gap-2 border-b border-gray-200'):
            with ui.tabs(value=stav['tab'], on_change=_prepni) \
                    .props('align=left active-color=primary indicator-color=primary') \
                    .classes('flex-grow min-w-0'):
                for typ in poradi:
                    ui.tab(typ, label=f'📋 {stav["nazvy"][typ].upper()}')
            ui.checkbox('Pouze aktivní záznamy', value=stav['jen_aktivni'],
                        on_change=_prepni_aktivni) \
                .classes('text-sm whitespace-nowrap')
            _tlacitko_import()

        with ui.column().classes('w-full pt-2 gap-0'):
            _panel(stav['tab'], skupiny[stav['tab']])

    def _skoc_na_konec():
        typ = stav.get('tab') or _BEZ_TYPU
        grid = stav['grids'].get(typ)
        radky = _viditelne([r for r in stav['radky'] if _klic_typu(r) == typ])
        if grid is None or not radky:
            return
        idx = len(radky) - 1
        grid.run_grid_method('ensureIndexVisible', idx, 'bottom')
        grid.run_grid_method('startEditingCell', {'rowIndex': idx, 'colKey': POLE[0]})

    def _pridej():
        # řádek vzniká v sekci, kde uživatel právě je → typ se předvyplní
        typ = stav.get('tab')     # klíč záložky → do řádku jde její popisek
        if not pridej_radek(pobocka, None if typ in (None, _BEZ_TYPU)
                            else stav.get('nazvy', {}).get(typ, typ)):
            ui.notify('Řádek se nepodařilo přidat.', type='negative')
            return
        stav['radky'] = nacti_radky(pobocka)
        stav['tab'] = typ or _BEZ_TYPU
        _grid_box.refresh()
        # grid se po refreshi staví znovu – skok až je na klientovi.
        # Timer musí viset na kotvě: v handleru je aktivní slot uvnitř _grid_box,
        # takže refresh() by ho smazal dřív, než vystřelí.
        with stav['kotva']:
            ui.timer(0.3, _skoc_na_konec, once=True)

    def _smaz_ids(ids: list[int]) -> None:
        if not ids:
            ui.notify('Nejsou označené žádné řádky.', type='warning')
            return
        zaloha = smaz_radky(ids)
        if not zaloha:
            return
        stav['kos'].append(zaloha)
        stav['radky'] = nacti_radky(pobocka)
        _grid_box.refresh()
        ui.notify(f'Smazáno řádků: {len(zaloha)} · lze vrátit tlačítkem Vrátit smazání',
                  type='positive')
        intranet_logger.log_activity(
            user_name, 'Bonusy AO',
            f'{pobocka}: smazáno {len(zaloha)} řádků podkladové tabulky')

    def _vrat_smazani():
        if not stav['kos']:
            return
        pocet = obnov_radky(stav['kos'].pop())
        stav['radky'] = nacti_radky(pobocka)
        _grid_box.refresh()
        ui.notify(f'Vráceno řádků: {pocet}', type='positive')
        intranet_logger.log_activity(
            user_name, 'Bonusy AO',
            f'{pobocka}: vráceno {pocet} smazaných řádků podkladové tabulky')

    # ── dialog importu ──
    imp = {'raw': None, 'listy': [], 'nazev': ''}
    with ui.dialog() as dlg_import, ui.card().classes('w-[560px]'):
        ui.label(f'Import podkladové tabulky – {pobocka}').classes('text-lg font-bold')
        ui.label('Očekává se .xlsx se stejnými hlavičkami jako vzorová podkladová '
                 'tabulka (hlavičky v prvním řádku listu).') \
            .classes('text-xs text-gray-500')

        list_sel = ui.select([], label='List v sešitu').classes('w-full')
        nahradit = ui.checkbox('Před importem smazat stávající řádky pobočky')

        async def _on_upload(e):
            zdroj = next((getattr(e, a, None) for a in ('content', 'file', 'stream', 'data')
                          if hasattr(getattr(e, a, None), 'read')), None)
            if zdroj is None:
                ui.notify('Nepodařilo se načíst obsah souboru.', type='negative')
                return
            raw = zdroj.read()
            if inspect.isawaitable(raw):
                raw = await raw
            try:
                listy = await asyncio.to_thread(nacti_listy, raw)
            except Exception as exc:
                ui.notify(f'Soubor nejde otevřít: {exc}', type='negative')
                return
            imp['raw'] = raw
            imp['listy'] = listy
            list_sel.options = listy
            list_sel.value = listy[0] if listy else None
            list_sel.update()
            ui.notify(f'Načteno, listů: {len(listy)}', type='positive')

        ui.upload(on_upload=_on_upload, auto_upload=True, max_file_size=50_000_000,
                  label='Vybrat .xlsx soubor').props('accept=.xlsx').classes('w-full')

        async def _importuj():
            if not imp['raw'] or not list_sel.value:
                ui.notify('Nejdřív nahrajte soubor a vyberte list.', type='warning')
                return
            radky, err = await asyncio.to_thread(
                parsuj_excel, imp['raw'], list_sel.value, pobocka)
            if err:
                ui.notify(f'Chyba: {err}', type='negative', timeout=10000)
                return
            if not radky:
                ui.notify('List neobsahuje žádné datové řádky.', type='warning')
                return
            pocet = await asyncio.to_thread(uloz_import, pobocka, radky, nahradit.value)
            stav['radky'] = nacti_radky(pobocka)
            _grid_box.refresh()
            dlg_import.close()
            ui.notify(f'Importováno řádků: {pocet}', type='positive')
            intranet_logger.log_activity(
                user_name, 'Bonusy AO',
                f'{pobocka}: import podkladové tabulky – {pocet} řádků '
                f'(list {list_sel.value}{", nahrazeno" if nahradit.value else ""})')

        with ui.row().classes('w-full justify-end gap-2 mt-2'):
            ui.button('Zavřít', on_click=dlg_import.close).props('flat no-caps')
            ui.button('Importovat', icon='upload', on_click=_importuj).props('color=primary no-caps')

    with ui.column().classes('w-full gap-2') as kotva:
        stav['kotva'] = kotva
        ui.on(f'bonusy_del_{kotva.id}', lambda e: _smaz_ids(
            [int(i) for i in (e.args or {}).get('ids', []) if i]))
        _grid_box()


# ─── Data (SLK/XLSX z pobočkových složek) ─────────────────────────────────────

DATA_DIR = 'Bonusy'                 # kořen vedle aplikace: Bonusy/<pobočka>/Edit|Zpracovano
TABULKA_DATA = 'bonusy_ao_data'
TABULKA_KONTAKTY = 'bonusy_ao_kontakty'

# (db pole, hlavička, sql typ, šířka v gridu)
DATA_SLOUPCE = [
    ('ico',              'IČO',                       'VARCHAR(20)',   110),
    ('jmeno',            'Jméno',                     'VARCHAR(200)',  200),
    ('k_jmeno',          'K. Jméno',                  'VARCHAR(200)',  200),
    ('zakazka',          'Zakázka',                   'VARCHAR(30)',    90),
    ('typ_dokladu',      'Typ dokladu',               'VARCHAR(30)',   110),
    ('cislo_dokladu',    'Číslo dokladu',             'VARCHAR(30)',   120),
    ('datum',            'Datum zdanitelného plnění', 'DATE',          140),
    ('ext_id',           'Ext.ID',                    'VARCHAR(30)',   110),
    ('kod_zbozi',        'Kód zboží',                 'VARCHAR(30)',   100),
    ('nazev_zbozi',      'Název zboží',               'VARCHAR(150)',  220),
    ('skupina2',         'Skupina2',                  'VARCHAR(20)',    90),
    ('skupina2_popis',   'Skupina2-popis',            'VARCHAR(150)',  180),
    ('nadr_skup2',       'Nadř.skup.2',               'VARCHAR(20)',   100),
    ('nadr_skup2_popis', 'Nadř.skup.2 pop.',          'VARCHAR(150)',  180),
    ('dodavatel_popis',  'Dodavatel-popis',           'VARCHAR(150)',  180),
    ('sazba_dph',        'Sazba DPH',                 'VARCHAR(10)',    90),
    ('pouzita_ic',       'Použitá IC',                'VARCHAR(30)',   110),
    ('celk_bez_dph',     'Celk.bez DPH',              'DECIMAL(15,2)', 120),
]
DATA_POLE = [f for f, _h, _s, _w in DATA_SLOUPCE]
DATA_POLE_SQL = ', '.join(f'`{f}`' for f in DATA_POLE)

# pořadí sloupců ve zdrojovém souboru (hlavička je 5. řádek, data od 6.)
ZDROJ_POLE = [
    'ico', 'zakazka', 'typ_dokladu', 'cislo_dokladu', 'datum', 'ext_id', 'kod_zbozi',
    'nazev_zbozi', 'skupina2', 'skupina2_popis', 'nadr_skup2', 'nadr_skup2_popis',
    'dodavatel_popis', 'sazba_dph', 'pouzita_ic', 'celk_bez_dph',
]
PRVNI_DATOVY_RADEK = 6
VYNECHAT_DODAVATELE = {'fu', 'obaly'}       # DOD. popis „FÚ.“ a „Obaly“ → smazat řádky


def _slozka(pobocka: str, pod: str) -> str:
    cesta = os.path.join(DATA_DIR, pobocka, pod)
    os.makedirs(cesta, exist_ok=True)
    return cesta


def _datum_hodnota(hodnota):
    if isinstance(hodnota, datetime.datetime):
        return hodnota.date()
    if isinstance(hodnota, datetime.date):
        return hodnota
    txt = str(hodnota or '').strip().replace('/', '.')      # „/“ → „.“
    if not txt:
        return None
    for fmt in ('%d.%m.%Y', '%d.%m.%y', '%Y-%m-%d'):
        try:
            return datetime.datetime.strptime(txt, fmt).date()
        except ValueError:
            continue
    return None


def _cislo_hodnota(hodnota):
    if isinstance(hodnota, (int, float)):
        return float(hodnota)
    txt = str(hodnota or '').strip().replace(' ', '').replace(',', '.')
    try:
        return float(txt)
    except ValueError:
        return None


_SLK_BUNKA = re.compile(r'C;(?:Y(\d+);)?(?:X(\d+);)?K(.*)')


def _radky_slk(cesta: str, pokrok=None):
    y = x = 0
    radek: dict = {}
    velikost = max(os.path.getsize(cesta), 1)       # postup podle přečtených znaků
    nacteno = i_line = 0
    with io.open(cesta, 'r', encoding='cp1250', errors='replace') as f:
        for line in f:
            if pokrok:
                nacteno += len(line)
                i_line += 1
                if i_line % 2000 == 0:
                    pokrok(min(nacteno / velikost, 1.0))
            if not line.startswith('C;'):
                continue
            m = _SLK_BUNKA.match(line.rstrip('\r\n'))
            if not m:
                continue
            sy, sx, k = m.groups()
            if sy and int(sy) != y:
                if radek:
                    yield y, radek
                radek = {}
                y = int(sy)
            if sx:
                x = int(sx)
            v = k.strip()
            if v.startswith('"'):
                v = v[1:-1] if v.endswith('"') else v[1:]
            # SLK: středník v textu je escapovaný zdvojením
            radek[x] = v.replace(';;', ';').strip()
    if radek:
        yield y, radek


def zdrojove_radky(cesta: str, pokrok=None):
    """Datové řádky zdroje (jen SLK) – prvních 5 řádků (4 hlavičkové + názvy
    sloupců) pryč.

    pokrok: volitelný callback(0.0–1.0) s podílem načteného zdroje.
    """
    if not cesta.lower().endswith('.slk'):
        raise ValueError(f'Ke zpracování jen .SLK soubory: {os.path.basename(cesta)}')
    for y, radek in _radky_slk(cesta, pokrok):
        if y >= PRVNI_DATOVY_RADEK:
            yield radek
    if pokrok:
        pokrok(1.0)


def uprav_radek(zdroj: dict, kontakty: dict) -> list | None:
    """Pravidla úpravy. None = řádek se zahazuje."""
    hod = {}
    for i, pole in enumerate(ZDROJ_POLE, 1):
        v = zdroj.get(i)
        hod[pole] = v.strip() if isinstance(v, str) else v
    ico = str(hod['ico'] or '').strip()
    if not ico or _norm(ico) == 'celkem':
        return None                                     # prázdný / součtový řádek
    if ico == '00000000':
        ico = str(hod['ext_id'] or '').strip()          # Ext.ID → IČO
    if _norm(hod['typ_dokladu']).replace('.', '').startswith('zavst'):
        return None                                     # ZAVStrvzenka
    if _norm(hod['dodavatel_popis']).replace('.', '') in VYNECHAT_DODAVATELE:
        return None                                     # FÚ. / Obaly
    jmeno, k_jmeno = kontakty.get(ico, ('', ''))        # SVYHLEDAT podle IČO
    hod['ico'] = ico
    hod['jmeno'] = jmeno
    hod['k_jmeno'] = k_jmeno
    hod['datum'] = _datum_hodnota(hod['datum'])
    hod['celk_bez_dph'] = _cislo_hodnota(hod['celk_bez_dph'])
    return [None if hod.get(p) == '' else hod.get(p) for p in DATA_POLE]


def _obdobi_z_nazvu(nazev: str) -> str:
    m = re.search(r'(\d{2})[_\-. ](\d{4})', nazev)
    if m:
        return f'{m.group(2)}-{m.group(1)}'
    return datetime.date.today().strftime('%Y-%m')


# ─── Kontaktní údaje VO (číselník pro Jméno / K. jméno) ──────────────────────

def parsuj_kontakty(raw: bytes) -> list[tuple]:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        radky = [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()

    def klic(v):
        return _norm(v).replace(' ', '').replace('.', '')

    mapa, start = {}, None
    for idx, r in enumerate(radky):
        volne = {klic(v): i for i, v in enumerate(r) if v not in (None, '')}
        if 'ico' in volne and 'jmeno' in volne:
            mapa, start = volne, idx + 1
            break
    if start is None:
        raise ValueError('V souboru nejsou hlavičky IČO / Jméno.')
    vysledek, videna = [], set()
    for r in radky[start:]:
        ico = str(r[mapa['ico']] or '').strip() if mapa['ico'] < len(r) else ''
        if not ico:
            continue
        def bunka(k):
            i = mapa.get(k)
            return str(r[i] or '').strip()[:200] if i is not None and i < len(r) else ''
        ico = ico[:20]
        if ico in videna:
            continue            # SVYHLEDAT bere první výskyt IČO
        videna.add(ico)
        vysledek.append((ico, bunka('jmeno'), bunka('kjmeno')))
    return vysledek


def uloz_kontakty(dvojice: list[tuple]) -> int:
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {TABULKA_KONTAKTY}')
        sql = f'INSERT INTO {TABULKA_KONTAKTY} (ico, jmeno, k_jmeno) VALUES (%s, %s, %s)'
        for i in range(0, len(dvojice), 5000):
            cur.executemany(sql, dvojice[i:i + 5000])
        conn.commit()
        cur.close()
        return len(dvojice)
    finally:
        conn.close()


class ChybiKontakty(RuntimeError):
    """Zpracování bez kontaktů by nechalo Jméno a K. jméno prázdné."""


def _prime_spojeni():
    """Samostatné DB spojení mimo pool – pro zpracuj_soubor, který běží ve
    worker-procesu intranet_jobs.cpu(). Pool hlavního procesu tam není a
    get_db_connection() by ve workeru založil nový = JIPKA_DB_POOL spojení navíc."""
    cfg = intranet_data.nacti_mysql()
    if not cfg.get('enabled'):
        return None
    return mysql.connector.connect(
        host=cfg['host'], port=cfg['port'], user=cfg['user'],
        password=cfg['pass'], database=cfg['db'],
        charset='utf8mb4', collation='utf8mb4_unicode_ci')


def nacti_kontakty() -> dict:
    conn = _prime_spojeni()     # volá ho zpracuj_soubor ve worker-procesu
    if not conn:    # ne {} – výpadek DB by se hlásil jako chybějící kontakty
        raise RuntimeError('Databáze není dostupná.')
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT ico, jmeno, k_jmeno FROM {TABULKA_KONTAKTY}')
        return {r[0]: (r[1] or '', r[2] or '') for r in cur.fetchall()}
    finally:
        conn.close()


def pocet_kontaktu() -> int:
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT COUNT(*) FROM {TABULKA_KONTAKTY}')
        return cur.fetchone()[0]
    finally:
        conn.close()


# ─── Rychlý zápis XLSX ───────────────────────────────────────────────────────
# openpyxl zvládne i ve write_only ~14 000 řádků/s a u velkých importů spolkne
# většinu času. Tohle je proud XML rovnou do ZIPu – měřeno 5× rychlejší.
# Umí jen to, co export dat potřebuje: jeden list, text / číslo / datum.
# ponytail: bez stylů, vzorců a víc listů – na ty zůstává openpyxl.

_XLSX_EPOCH = datetime.date(1899, 12, 30)       # Excel: sériové 1 = 31. 12. 1899
_XLSX_ZAKAZANE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')   # v XML nepřípustné
_XLSX_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
_XLSX_KOSTRA = (
    ('[Content_Types].xml',
     '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats'
     '.org/package/2006/content-types"><Default Extension="rels" ContentType="application'
     '/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType'
     '="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/'
     'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName='
     '"/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument'
     '.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType='
     '"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>'),
    ('_rels/.rels',
     '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
     'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://'
     'schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target='
     '"xl/workbook.xml"/></Relationships>'),
    ('xl/workbook.xml',
     f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{_XLSX_NS}" xmlns:r="http://'
     'schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name='
     '"data" sheetId="1" r:id="rId1"/></sheets></workbook>'),
    ('xl/_rels/workbook.xml.rels',
     '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.'
     'openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://'
     'schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target='
     '"worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats'
     '.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'),
    ('xl/styles.xml',
     f'<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{_XLSX_NS}"><numFmts '
     'count="1"><numFmt numFmtId="164" formatCode="dd\\.mm\\.yyyy"/></numFmts><fonts '
     'count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2">'
     '<fill><patternFill patternType="none"/></fill><fill><patternFill patternType='
     '"gray125"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs '
     'count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
     '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
     '<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat='
     '"1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId='
     '"0"/></cellStyles></styleSheet>'),
)


def _xlsx_sloupce(pocet: int) -> list[str]:
    """['A', 'B', … 'AA'] pro daný počet sloupců."""
    out = []
    for i in range(pocet):
        znacka, x = '', i
        while x >= 0:
            znacka = chr(65 + x % 26) + znacka
            x = x // 26 - 1
        out.append(znacka)
    return out


class _XlsxZapis:
    """Streamovaný zápis jednoho listu:

        with _XlsxZapis(cesta, hlavicka) as sesit:
            sesit.radek([...])

    Píše do <cesta>.tmp a přejmenuje až po zavření – chyba uprostřed nenechá
    ve Zpracovano poloviční soubor.
    """

    def __init__(self, cesta: str, hlavicka: list):
        self.cesta = cesta
        self.docasna = cesta + '.tmp'
        self.sloupce = _xlsx_sloupce(len(hlavicka))
        self.y = 0
        self.buf: list[str] = []
        # compresslevel=1: XML se komprimuje skoro stejně, ale výrazně rychleji
        self.zip = zipfile.ZipFile(self.docasna, 'w', zipfile.ZIP_DEFLATED,
                                   compresslevel=1)
        self.list = self.zip.open('xl/worksheets/sheet1.xml', 'w')
        self.list.write(f'<?xml version="1.0" encoding="UTF-8"?>'
                        f'<worksheet xmlns="{_XLSX_NS}"><sheetData>'.encode())
        self.radek(hlavicka)

    def radek(self, hodnoty) -> None:
        self.y += 1
        y = self.y
        cast = [f'<row r="{y}">']
        for sl, v in zip(self.sloupce, hodnoty):
            if v is None or v == '':
                continue                                # prázdná buňka se nepíše
            if isinstance(v, datetime.datetime):
                v = v.date()
            if isinstance(v, datetime.date):
                cast.append(f'<c r="{sl}{y}" s="1"><v>{(v - _XLSX_EPOCH).days}</v></c>')
            elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                    and math.isfinite(v):
                cast.append(f'<c r="{sl}{y}"><v>{v}</v></c>')
            else:                                       # nan/inf spadne sem jako text
                txt = escape(_XLSX_ZAKAZANE.sub('', str(v)))
                cast.append(f'<c r="{sl}{y}" t="inlineStr">'
                            f'<is><t xml:space="preserve">{txt}</t></is></c>')
        cast.append('</row>')
        self.buf.append(''.join(cast))
        if len(self.buf) >= 2000:
            self.list.write(''.join(self.buf).encode())
            self.buf.clear()

    def close(self) -> None:
        self.list.write((''.join(self.buf) + '</sheetData></worksheet>').encode())
        self.buf.clear()
        self.list.close()
        for jmeno, obsah in _XLSX_KOSTRA:
            self.zip.writestr(jmeno, obsah)
        self.zip.close()
        os.replace(self.docasna, self.cesta)

    def __enter__(self):
        return self

    def __exit__(self, typ, *_):
        if typ is None:
            self.close()
            return
        for zavri in (self.list.close, self.zip.close):      # úklid po chybě
            try:
                zavri()
            except Exception:
                pass
        if os.path.exists(self.docasna):
            os.remove(self.docasna)


# ─── Zpracování souboru ──────────────────────────────────────────────────────

_BONUSY_DATA_DB_INIT_HOTOVO = False  # schéma jen jednou za běh procesu


def inicializace_bonusy_data_db():
    global _BONUSY_DATA_DB_INIT_HOTOVO
    if _BONUSY_DATA_DB_INIT_HOTOVO:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        sloupce_ddl = ',\n                '.join(
            f'`{f}` {t}' for f, _h, t, _w in DATA_SLOUPCE)
        cur = conn.cursor()
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA_DATA} (
                id      BIGINT AUTO_INCREMENT PRIMARY KEY,
                pobocka_klic VARCHAR(50) NOT NULL,
                obdobi  VARCHAR(7) NOT NULL,
                {sloupce_ddl},
                INDEX idx_pob_obd (pobocka_klic, obdobi),
                INDEX idx_ico (ico)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA_KONTAKTY} (
                ico     VARCHAR(20) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
                jmeno   VARCHAR(200),
                k_jmeno VARCHAR(200)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        conn.commit()
        cur.close()
        _BONUSY_DATA_DB_INIT_HOTOVO = True
    except Exception as e:
        print(f'[bonusy_ao] Chyba inicializace DB dat: {e}')
    finally:
        conn.close()


def zpracuj_soubor(pobocka: str, nazev: str, pokrok=None) -> tuple[int, str, str]:
    """Načte soubor z Edit, aplikuje pravidla, uloží do DB a do Zpracovano.

    Období řádku = měsíc data zdanitelného plnění; bez data → z názvu souboru.
    Celý import je jedna transakce – pád nenechá období z poloviny smazané.
    Vrací (pocet, cil, prevazujici_obdobi).
    """
    zdroj = os.path.join(_slozka(pobocka, 'Edit'), nazev)
    zaloha_obdobi = _obdobi_z_nazvu(nazev)
    pocty_obdobi: dict[str, int] = {}
    smazana: set[str] = set()
    kontakty = nacti_kontakty()
    if not kontakty:
        raise ChybiKontakty('Chybí kontaktní údaje VO – nejdřív je nahrajte.')
    conn = _prime_spojeni()
    if not conn:
        raise RuntimeError('Databáze není dostupná.')
    cil = os.path.join(_slozka(pobocka, 'Zpracovano'),
                       f'{os.path.splitext(nazev)[0]}_zpracovano.xlsx')
    sql = (f'INSERT INTO {TABULKA_DATA} (pobocka_klic, obdobi, {DATA_POLE_SQL}) '
           f'VALUES ({", ".join(["%s"] * (len(DATA_POLE) + 2))})')
    smaz = f'DELETE FROM {TABULKA_DATA} WHERE pobocka_klic=%s AND obdobi=%s'
    davka, pocet = [], 0
    i_datum = DATA_POLE.index('datum')
    try:
        cur = conn.cursor()
        with _XlsxZapis(cil, [h for _f, h, _s, _w in DATA_SLOUPCE]) as sesit:
            for zdrojovy in zdrojove_radky(zdroj, pokrok):
                radek = uprav_radek(zdrojovy, kontakty)
                if radek is None:
                    continue
                datum = radek[i_datum]
                obdobi = (datum.strftime('%Y-%m')
                          if isinstance(datum, (datetime.date, datetime.datetime))
                          else zaloha_obdobi)
                if obdobi not in smazana:   # staré řádky období pryč před importem
                    cur.execute(smaz, (pobocka, obdobi))
                    smazana.add(obdobi)
                pocty_obdobi[obdobi] = pocty_obdobi.get(obdobi, 0) + 1
                sesit.radek(radek)
                davka.append((pobocka, obdobi, *radek))
                pocet += 1
                if len(davka) >= 10000:     # executemany = jeden víceřádkový INSERT
                    cur.executemany(sql, davka)
                    davka = []
            if davka:
                cur.executemany(sql, davka)
        conn.commit()
        cur.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    os.remove(zdroj)                     # zdrojový SLK po zpracování pryč
    hlavni = max(pocty_obdobi, key=pocty_obdobi.get) if pocty_obdobi else zaloha_obdobi
    return pocet, cil, hlavni


def _zapis_pokrok(cesta: str, podil: float) -> None:
    try:
        with open(cesta, 'w') as f:
            f.write(f'{podil:.4f}')
    except OSError:
        pass


def zpracuj_soubor_job(pobocka: str, nazev: str, pokrok_cesta: str) -> tuple[int, str, str]:
    """Vstup pro intranet_jobs.cpu() – zpracuj_soubor v ODDĚLENÉM PROCESU.

    Ve vlákně (asyncio.to_thread) čistě pythonový parser držel GIL, event loop
    vyhladověl, socket.io nestihl heartbeat (ping_timeout = 0,4 × reconnect_timeout)
    a klienti spadli na „Connection lost“. Průběh jde přes soubor pokrok_cesta
    (callback ani closure do procesu předat nejde), UI ho čte timerem.
    Výjimky → RuntimeError: výjimky konektoru se mezi procesy špatně picklují
    a TypeError/AttributeError by intranet_jobs.cpu() spustil znovu ve vlákně."""
    try:
        return zpracuj_soubor(pobocka, nazev,
                              lambda f: _zapis_pokrok(pokrok_cesta, f))
    except ChybiKontakty:
        raise
    except Exception as exc:
        raise RuntimeError(str(exc) or type(exc).__name__) from None


def nacti_obdobi(pobocka: str) -> list[str]:
    """Období pobočky v DB, nejnovější první. DISTINCT přes prefix indexu –
    COUNT(*) by skenoval miliony řádků a zablokoval UI."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor()
        cur.execute(
            f'SELECT DISTINCT pobocka_klic, obdobi FROM {TABULKA_DATA} '
            f'WHERE pobocka_klic=%s', (pobocka,))
        out = sorted((r[1] for r in cur.fetchall()), reverse=True)
        cur.close()
        return out
    finally:
        conn.close()


def smaz_obdobi(pobocka: str, obdobi: str) -> int:
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {TABULKA_DATA} WHERE pobocka_klic=%s AND obdobi=%s',
                    (pobocka, obdobi))
        pocet = cur.rowcount
        conn.commit()
        cur.close()
        return pocet
    finally:
        conn.close()


def nacti_data_nahled(pobocka: str, obdobi: str | None = None,
                      limit: int = 500) -> tuple[list[dict], int]:
    conn = intranet_data.get_db_connection()
    if not conn:
        return [], 0
    kde = 'pobocka_klic=%s' + (' AND obdobi=%s' if obdobi else '')
    par = (pobocka, obdobi) if obdobi else (pobocka,)
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT COUNT(*) AS c FROM {TABULKA_DATA} WHERE {kde}', par)
        celkem = cur.fetchone()['c']
        cur.execute(
            f'SELECT {DATA_POLE_SQL} FROM {TABULKA_DATA} WHERE {kde} '
            f'ORDER BY id LIMIT {int(limit)}', par)
        radky = cur.fetchall()
        cur.close()
        for r in radky:
            if isinstance(r.get('datum'), (datetime.date, datetime.datetime)):
                r['datum'] = r['datum'].strftime('%d.%m.%Y')
            if r.get('celk_bez_dph') is not None:
                r['celk_bez_dph'] = float(r['celk_bez_dph'])
        return radky, celkem
    finally:
        conn.close()


# ─── Výpočet bonusů (port logiky z App.java) ──────────────────────────────────

# klíč, popisek, předpona typu bonusu v podkladu (normalizovaná: „fakturačně“ i
# „fakturační“). Ostatní typy (zboží, odd + zápočet…) se nepočítají – jako v Javě.
BONUS_TYPY = [
    ('fakturacni', 'Fakturační', 'fakturac'),
    ('konto_o',    'Konto O',    'konto o'),
    ('konto_r',    'Konto R',    'konto r'),
]


def _bonus_typ_klic(hodnota) -> str | None:
    t = _norm(hodnota)
    for klic, _lbl, predpona in BONUS_TYPY:
        if t.startswith(predpona):
            return klic
    return None

# výstupní sloupce = data + 4 dopočtené
BONUS_SLOUPCE = DATA_SLOUPCE + [
    ('bonus_proc', 'bonus v %',           'procento',      100),
    ('bonus_kc',   'bonus v Kč bez DPH',  'DECIMAL(15,2)', 150),
    ('skupina',    'skupina',             'text',          120),
    ('min_odber',  'minimální odběr',     'DECIMAL(15,2)', 130),
]

# indexy v datovém řádku (pořadí DATA_POLE)
_I_ICO, _I_TYP_DOKL, _I_DATUM = 0, 4, 6
_I_NADR_POPIS, _I_DOD_POPIS, _I_POUZITA_IC, _I_CASTKA = 13, 14, 16, 17

_BONUS_CACHE: dict[str, dict] = {}      # náhled posledního výpočtu (per pobočka|okno|režim)

_MAX_RADKU_LIST = 1_000_000             # limit XLSX je 1 048 576 vč. hlavičky

# režimy okna výpočtu (klíč, popisek, délka v měsících)
BONUS_REZIMY = [
    ('mesic',    'Měsíc',        1),
    ('kvartal',  'Kvartál',      3),
    ('pololeti', 'Pololetí',     6),
    ('rok',      'Rok',         12),
    ('podklad',  'Dle podkladu', 0),
]
_REZIM_DELKA = {k: n for k, _l, n in BONUS_REZIMY if n}
_REZIM_LBL = {k: lbl for k, lbl, _n in BONUS_REZIMY}
# sloupec Interval v podkladu -> režim okna
_IVL_REZIM = {'mesicni': 'mesic', 'kvartalni': 'kvartal',
              'pololetni': 'pololeti', 'rocni': 'rok'}


def _ivl_rezim(hodnota) -> str:
    return _IVL_REZIM.get(_norm(hodnota), 'mesic')


def _okno_mesice(obdobi: str, rezim: str) -> tuple[str, list[str]]:
    """Kalendářní okno kolem období 'YYYY-MM'. Vrací (popisek, [měsíce])."""
    rok, mes = int(obdobi[:4]), int(obdobi[5:7])
    delka = _REZIM_DELKA.get(rezim, 1)
    if delka == 1:
        return obdobi, [obdobi]
    zac = ((mes - 1) // delka) * delka + 1
    mesice = [f'{rok}-{m:02d}' for m in range(zac, zac + delka)]
    if delka == 3:
        popis = f'{rok}-Q{(zac - 1) // 3 + 1}'
    elif delka == 6:
        popis = f'{rok}-H{(zac - 1) // 6 + 1}'
    else:
        popis = str(rok)
    return popis, mesice


def _predchozi_okno(rezim: str, dnes: datetime.date | None = None) -> str:
    """Kotevní měsíc 'YYYY-MM' posledního uzavřeného okna daného režimu.

    Pro 'mesic' minulý měsíc, pro 'kvartal' první měsíc minulého kvartálu,
    pro 'pololeti' minulé pololetí, pro 'rok' leden minulého roku.
    """
    dnes = dnes or datetime.date.today()
    delka = _REZIM_DELKA.get(rezim, 1)
    poradi = dnes.year * 12 + dnes.month - 1        # index měsíce (leden roku 0 = 0)
    zac = (poradi // delka) * delka - delka         # začátek předchozího okna
    return f'{zac // 12}-{zac % 12 + 1:02d}'


def _volby_obdobi(v_db: list[str], vybrane: str | None, rezim: str = 'mesic',
                  pocet: int = 24) -> dict:
    """Nabídka oken pro zvolený interval: měsíce v DB + posledních `pocet`
    měsíců zpátky, sbalené do oken režimu. Klíč = první měsíc okna."""
    dnes = datetime.date.today()
    zac = dnes.year * 12 + dnes.month - 1
    mesice = {f'{m // 12}-{m % 12 + 1:02d}' for m in range(zac - pocet + 1, zac + 1)}
    mesice.update(v_db)
    if vybrane:
        mesice.add(vybrane)
    v_db = set(v_db)
    out: dict[str, str] = {}
    for m in sorted(mesice, reverse=True):
        popis, okno = _okno_mesice(m, rezim)
        if okno[0] in out:
            continue
        chybi = [x for x in okno if x not in v_db]
        if not chybi:
            out[okno[0]] = popis
        elif len(chybi) == len(okno):
            out[okno[0]] = f'{popis} (bez dat)'
        else:
            out[okno[0]] = f'{popis} (chybí {len(chybi)} z {len(okno)} měs.)'
    return out


def _bonus_datum(txt) -> datetime.date | None:
    txt = str(txt or '').strip()
    if not txt:
        return None
    try:
        return datetime.datetime.strptime(txt, '%d.%m.%Y').date()
    except ValueError:
        return None


def _bonus_mapy(pobocka: str) -> dict[str, dict]:
    """{typ bonusu: {IČO: [řádky podkladu]}} – jedno IČO může mít víc období
    platnosti (Od–Do). Seřazeno od nejnovějšího Od, aby při překryvu vyhrál
    novější řádek. Do řádku dopočte _od, _do (platnost) a _rezim (z Intervalu)."""
    mapy: dict[str, dict] = {k: {} for k, _l, _n in BONUS_TYPY}
    for r in nacti_radky(pobocka):
        klic = _bonus_typ_klic(r.get('typ_bonusu'))
        ico = str(r.get('ico_zadane') or '').strip()
        if klic and ico:
            r['_od'] = _bonus_datum(r.get('datum_od'))
            r['_do'] = _bonus_datum(r.get('datum_do'))
            r['_rezim'] = _ivl_rezim(r.get('interval'))
            mapy[klic].setdefault(ico, []).append(r)
    for mapa in mapy.values():
        for radky in mapa.values():
            radky.sort(key=lambda p: p['_od'] or datetime.date.min, reverse=True)
    return mapy


def _mapy_pro_rezim(mapy: dict[str, dict], rezim: str) -> dict[str, dict]:
    """Pevný režim počítá jen řádky podkladu s odpovídajícím Intervalem.
    Režim 'podklad' bere vše, každý řádek ve svém okně."""
    if rezim == 'podklad':
        return mapy
    out: dict[str, dict] = {}
    for k, mapa in mapy.items():
        out[k] = {i: [p for p in radky if p['_rezim'] == rezim]
                  for i, radky in mapa.items()}
        out[k] = {i: radky for i, radky in out[k].items() if radky}
    return out


def _podklad_pro(mapa: dict, ico: str, datum):
    """Řádek podkladu IČO platný k datu zdanitelného plnění; jinak None."""
    for p in mapa.get(ico, ()):
        if not _mimo_platnost(p, datum):
            return p
    return None


def _mimo_platnost(p: dict, datum) -> bool:
    """Datum zdanitelného plnění mimo Od–Do podkladu (obě hranice včetně)."""
    if isinstance(datum, datetime.datetime):
        datum = datum.date()
    if p['_od'] and datum < p['_od']:
        return True
    if p['_do'] and datum > p['_do']:
        return True
    return False


def podklad_aktivni(r: dict, dnes: datetime.date | None = None) -> bool:
    """Řádek podkladu je aktivní, když jeho platnost Od–Do zasahuje do běžícího
    okna jeho Intervalu (měsíc / kvartál / pololetí / rok, ve kterém je dnešek).
    Prázdné nebo nečitelné Od/Do = bez omezení, stejně jako ve výpočtu."""
    dnes = dnes or datetime.date.today()
    _popis, mesice = _okno_mesice(f'{dnes.year}-{dnes.month:02d}',
                                  _ivl_rezim(r.get('interval')))
    zac = datetime.date(int(mesice[0][:4]), int(mesice[0][5:7]), 1)
    rok, mes = int(mesice[-1][:4]), int(mesice[-1][5:7])
    kon = datetime.date(rok + mes // 12, mes % 12 + 1, 1) - datetime.timedelta(days=1)
    od = _bonus_datum(r.get('datum_od'))
    do = _bonus_datum(r.get('datum_do'))
    return (od is None or od <= kon) and (do is None or do >= zac)


def _okno_pro_vypocet(pobocka: str, obdobi: str, rezim: str) -> tuple[str, list[str]]:
    """Okno pevného režimu; u 'podklad' sjednocení oken všech intervalů v podkladu."""
    if rezim != 'podklad':
        return _okno_mesice(obdobi, rezim)
    mesice: set[str] = set()
    for r in nacti_radky(pobocka):
        if _bonus_typ_klic(r.get('typ_bonusu')):
            mesice.update(_okno_mesice(obdobi, _ivl_rezim(r.get('interval')))[1])
    return f'{obdobi}-podklad', sorted(mesice or [obdobi])


def bonus_predkontrola(pobocka: str, obdobi: str, rezim: str) -> dict:
    """Kontroly před výpočtem: uzavřenost okna, data bez datumu, podklad bez platnosti."""
    popis, mesice = _okno_pro_vypocet(pobocka, obdobi, rezim)
    v_db = set(nacti_obdobi(pobocka))
    chybi = [m for m in mesice if m not in v_db]
    bez_data = 0
    if not chybi:
        conn = intranet_data.get_db_connection()
        if not conn:
            raise RuntimeError('Databáze není dostupná.')
        try:
            cur = conn.cursor()
            cur.execute(
                f'SELECT COUNT(*) FROM {TABULKA_DATA} WHERE pobocka_klic=%s '
                f'AND obdobi IN ({", ".join(["%s"] * len(mesice))}) AND datum IS NULL',
                (pobocka, *mesice))
            bez_data = cur.fetchone()[0] or 0
            cur.close()
        finally:
            conn.close()
    mapy = _mapy_pro_rezim(_bonus_mapy(pobocka), rezim)
    podklad = [p for mapa in mapy.values() for radky in mapa.values() for p in radky]
    bez_platnosti = sum(1 for p in podklad if not p['_od'] and not p['_do'])
    return {'popis': popis, 'mesice': mesice, 'chybi_obdobi': chybi,
            'bez_data': bez_data, 'bez_platnosti': bez_platnosti,
            'podklad': len(podklad)}


def _bonus_vyhodit(p: dict, d: tuple) -> bool:
    """A/N příznaky podkladu, které řádek z výstupu úplně odstraní."""
    typ_dokl = str(d[_I_TYP_DOKL] or '').strip()
    nadr = str(d[_I_NADR_POPIS] or '')
    dod = str(d[_I_DOD_POPIS] or '')
    ic = str(d[_I_POUZITA_IC] or '')
    return bool(
        (p['obrat_dp'] == 'N' and typ_dokl == 'Dr.prodej')
        or (p['obrat_akce'] == 'N' and 'PC' in ic)
        or (p['tabak'] == 'N' and 'tabák' in nadr)
        or (p['pivo'] == 'N' and 'pivo' in nadr)
        or (p['ceniny'] == 'N' and 'provize' in nadr)
        or (p['nektar_natura'] == 'N' and 'Nektar' in dod)
        or (p['eso'] == 'N' and dod.startswith('ESO'))
        or (p['premier_wines'] == 'N' and 'Premier Wines' in dod)
    )


def _bonus_nulovat(p: dict, d: tuple) -> bool:
    """Řádek zůstává, ale bonus je nulový."""
    return bool(
        (p['bonus_dp'] == 'N' and str(d[_I_TYP_DOKL] or '').strip() == 'Dr.prodej')
        or (p['bonus_akce'] == 'N' and 'PC' in str(d[_I_POUZITA_IC] or ''))
    )


def _bonus_data_radky(conn, pobocka: str, mesice: list[str]):
    """Streamuje datové řádky okna po dávkách (ať se 150k řádků nevejde naráz)."""
    cur = conn.cursor()
    cur.execute(f'SELECT {DATA_POLE_SQL} FROM {TABULKA_DATA} '
                f'WHERE pobocka_klic=%s AND obdobi IN '
                f'({", ".join(["%s"] * len(mesice))}) ORDER BY obdobi, id',
                (pobocka, *mesice))
    try:
        while True:
            davka = cur.fetchmany(5000)
            if not davka:
                return
            yield from davka
    finally:
        cur.close()


def _bonus_nazev(klic: str, popis: str) -> str:
    return f'bonusy_{klic}_{popis}.xlsx'


def _bonus_mesic(datum) -> str:
    return datum.strftime('%Y-%m')


def _novy_list(wb, hlavicka: list):
    """Nový list s hlavičkou – kvůli limitu 1 048 576 řádků na list."""
    poradi = len(wb.worksheets) + 1
    w = wb.create_sheet(title='bonusy' if poradi == 1 else f'bonusy_{poradi}')
    w.append(hlavicka)
    return w


def spocitej_bonusy(pobocka: str, obdobi: str, rezim: str = 'mesic', pokrok=None) -> dict:
    """Dopočte bonusy pro 3 typy za zvolené okno, zapíše XLSX do Zpracovano.
    Vrací {'pocty': {...}, 'radky': {...náhled}, 'soubory': {...}}."""
    import openpyxl
    from openpyxl.cell import WriteOnlyCell

    mapy = _mapy_pro_rezim(_bonus_mapy(pobocka), rezim)
    popis, mesice = _okno_pro_vypocet(pobocka, obdobi, rezim)
    # okno pro součet min. odběru: pevné pro všechny, nebo per řádek podkladu
    okna: dict[int, set[str]] = {}
    okno_pevne = set(mesice)

    def _okno_radku(p: dict) -> set[str]:
        if rezim != 'podklad':
            return okno_pevne
        ms = okna.get(id(p))
        if ms is None:
            ms = set(_okno_mesice(obdobi, p['_rezim'])[1])
            okna[id(p)] = ms
        return ms

    hotovo = _slozka(pobocka, 'Zpracovano')
    conn = intranet_data.get_db_connection()
    if not conn:
        raise RuntimeError('Databáze není dostupná.')
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT COUNT(*) FROM {TABULKA_DATA} WHERE pobocka_klic=%s '
                    f'AND obdobi IN ({", ".join(["%s"] * len(mesice))})',
                    (pobocka, *mesice))
        celkem = cur.fetchone()[0] or 0
        cur.close()

        # 1. průchod – obrat za klíč (skupina, jinak IČO) a měsíc, pro min. odběr
        soucty = {k: {} for k, _l, _n in BONUS_TYPY}
        for i, d in enumerate(_bonus_data_radky(conn, pobocka, mesice)):
            ico = str(d[_I_ICO] or '').strip()
            mes = _bonus_mesic(d[_I_DATUM])
            for klic, mapa in mapy.items():
                p = _podklad_pro(mapa, ico, d[_I_DATUM])
                if p is None or _bonus_vyhodit(p, d):
                    continue
                if mes not in _okno_radku(p):
                    continue
                kl = str(p['skupina'] or '').strip() or ico
                po_mesicich = soucty[klic].setdefault(kl, {})
                po_mesicich[mes] = po_mesicich.get(mes, 0.0) + float(d[_I_CASTKA] or 0)
            if pokrok and celkem and i % 2000 == 0:
                pokrok(i / (2 * celkem))

        # 2. průchod – výstupní řádky + zápis
        hlavicka = [h for _f, h, _t, _w in BONUS_SLOUPCE]
        wb = {k: openpyxl.Workbook(write_only=True) for k, _l, _n in BONUS_TYPY}
        ws = {k: _novy_list(wb[k], hlavicka) for k, _l, _n in BONUS_TYPY}
        na_listu = {k: 0 for k, _l, _n in BONUS_TYPY}
        pocty = {k: 0 for k, _l, _n in BONUS_TYPY}
        nahled = {k: [] for k, _l, _n in BONUS_TYPY}

        for i, d in enumerate(_bonus_data_radky(conn, pobocka, mesice)):
            ico = str(d[_I_ICO] or '').strip()
            mes = _bonus_mesic(d[_I_DATUM])
            for klic, mapa in mapy.items():
                p = _podklad_pro(mapa, ico, d[_I_DATUM])
                if p is None or _bonus_vyhodit(p, d):
                    continue
                okno = _okno_radku(p)
                if mes not in okno:
                    continue
                castka = float(d[_I_CASTKA] or 0)
                proc = p['procento_bonusu'] or 0.0
                if _bonus_nulovat(p, d):
                    proc = 0.0
                kc = round(castka * proc, 2)
                skupina = str(p['skupina'] or '').strip()
                min_odber = p['minimalni_odber']
                if min_odber is not None:
                    po_mesicich = soucty[klic].get(skupina or ico, {})
                    if sum(po_mesicich.get(m, 0.0) for m in okno) < min_odber:
                        kc = 0.0
                radek = list(d) + [proc, kc, skupina, min_odber]

                if na_listu[klic] >= _MAX_RADKU_LIST:   # limit XLSX -> další list
                    ws[klic] = _novy_list(wb[klic], hlavicka)
                    na_listu[klic] = 0
                bunky = list(radek)
                datum = bunky[_I_DATUM]
                if isinstance(datum, (datetime.date, datetime.datetime)):
                    b = WriteOnlyCell(ws[klic], value=datum)
                    b.number_format = 'DD.MM.YYYY'
                    bunky[_I_DATUM] = b
                b = WriteOnlyCell(ws[klic], value=proc)
                b.number_format = '0.00%'
                bunky[len(DATA_POLE)] = b
                ws[klic].append(bunky)
                na_listu[klic] += 1
                pocty[klic] += 1
                if len(nahled[klic]) < 500:
                    n = dict(zip(DATA_POLE, d))
                    if isinstance(n.get('datum'), (datetime.date, datetime.datetime)):
                        n['datum'] = n['datum'].strftime('%d.%m.%Y')
                    n['celk_bez_dph'] = castka
                    n.update(bonus_proc=proc, bonus_kc=kc,
                             skupina=skupina, min_odber=min_odber)
                    nahled[klic].append(n)
            if pokrok and celkem and i % 2000 == 0:
                pokrok(0.5 + i / (2 * celkem))
    finally:
        conn.close()

    soubory = {}
    for klic, _lbl, _n in BONUS_TYPY:
        cil = os.path.join(hotovo, _bonus_nazev(klic, popis))
        wb[klic].save(cil)
        soubory[klic] = cil
    if pokrok:
        pokrok(1.0)
    return {'pocty': pocty, 'radky': nahled, 'soubory': soubory,
            'popis': popis, 'mesice': mesice, 'rezim': rezim,
            'cas': datetime.datetime.now()}


def _bonus_col_defs() -> list[dict]:
    cols = []
    for f, h, typ, sirka in BONUS_SLOUPCE:
        col = {'headerName': h, 'field': f, 'width': sirka,
               'sortable': True, 'filter': True, 'headerTooltip': h}
        if typ.startswith('DECIMAL'):
            col['type'] = 'numericColumn'
            col['valueFormatter'] = _FMT_CISLO
        elif typ == 'procento':
            col['type'] = 'numericColumn'
            col['valueFormatter'] = _FMT_PROCENTO
        cols.append(col)
    return cols


@refreshable_na_klienta
def _bonusy_sekce(pobocka: str, user_name: str) -> None:
    inicializace_bonusy_data_db()
    hotovo = _slozka(pobocka, 'Zpracovano')
    obdobi_klice = nacti_obdobi(pobocka)
    stav_klic = f'bonusy_ao_bonus_obdobi_{pobocka}'
    obdobi_sel = app.storage.user.get(stav_klic)
    rezim_klic = f'bonusy_ao_bonus_rezim_{pobocka}'
    rezim_sel = app.storage.user.get(rezim_klic)
    if rezim_sel not in [k for k, _l, _n in BONUS_REZIMY]:
        rezim_sel = 'mesic'
        app.storage.user[rezim_klic] = rezim_sel
    try:        # volba se zarovná na začátek okna zvoleného intervalu
        obdobi_sel = _okno_mesice(obdobi_sel, rezim_sel)[1][0] if obdobi_sel else None
    except ValueError:
        obdobi_sel = None
    app.storage.user[stav_klic] = obdobi_sel
    obdobi_volby = _volby_obdobi(obdobi_klice, obdobi_sel, rezim_sel)
    nahled_klic = f'bonusy_ao_bonus_nahled_{pobocka}'
    nahled_sel = bool(app.storage.user.get(nahled_klic))
    okno_popis, _ = (
        _okno_pro_vypocet(pobocka, obdobi_sel, rezim_sel) if obdobi_sel else ('', []))
    vysledek = _BONUS_CACHE.get(f'{pobocka}|{okno_popis}|{rezim_sel}')

    async def _spocitej():
        if not obdobi_sel:
            return
        try:
            kontrola = await asyncio.to_thread(
                bonus_predkontrola, pobocka, obdobi_sel, rezim_sel)
        except Exception as exc:
            ui.notify(f'Chyba kontroly: {exc}', type='negative', timeout=10000)
            return
        if kontrola['chybi_obdobi']:
            ui.notify(f'Okno {kontrola["popis"]} není uzavřené – nejdřív zpracujte '
                      f'období: {", ".join(kontrola["chybi_obdobi"])}',
                      type='negative', timeout=15000)
            return
        if not kontrola['podklad']:
            ui.notify(f'Podkladová tabulka nemá žádný řádek s intervalem '
                      f'{_REZIM_LBL.get(rezim_sel, rezim_sel)}.',
                      type='negative', timeout=10000)
            return
        if kontrola['bez_data']:
            ui.notify(f'{kontrola["bez_data"]} řádků dat nemá Datum zdanitelného '
                      f'plnění – nelze ověřit platnost bonusu, výpočet zastaven.',
                      type='negative', timeout=15000)
            return
        with ui.dialog() as dlg_upoz, ui.card().classes('w-[460px]'):
            ui.label('Podklad bez platnosti' if kontrola['bez_platnosti']
                     else f'Spočítat bonusy {okno_popis}').classes('text-lg font-bold')
            if kontrola['bez_platnosti']:
                ui.label(f'{kontrola["bez_platnosti"]} řádků podkladové tabulky nemá '
                         f'vyplněno Od ani Do. Počítají se bez omezení platnosti.') \
                    .classes('text-sm text-gray-600')
            volba_nahled = ui.checkbox('Zobrazit data po výpočtu', value=nahled_sel) \
                .props('dense').classes('text-sm')
            with ui.row().classes('w-full justify-end gap-2'):
                ui.button('Zrušit', on_click=lambda: dlg_upoz.submit(False)) \
                    .props('flat no-caps')
                ui.button('Pokračovat', on_click=lambda: dlg_upoz.submit(True)) \
                    .props('color=primary no-caps')
        if not await dlg_upoz:
            return
        app.storage.user[nahled_klic] = bool(volba_nahled.value)
        stav_pokrok = {'f': 0.0}
        dlg, kruh, popisek = prekryv_kolecko(f'Počítám bonusy {okno_popis}…')

        def _tik():
            proc = stav_pokrok['f'] * 100
            kruh.set_value(proc)
            popisek.set_text(f'{proc:.0f} %')

        dlg.open()
        casovac = ui.timer(0.2, _tik)
        try:
            out = await asyncio.to_thread(
                spocitej_bonusy, pobocka, obdobi_sel, rezim_sel,
                lambda f: stav_pokrok.update(f=f))
        except Exception as exc:
            ui.notify(f'Chyba výpočtu: {exc}', type='negative', timeout=10000)
            return
        finally:
            casovac.cancel()
            dlg.close()
        _BONUS_CACHE[f'{pobocka}|{out["popis"]}|{rezim_sel}'] = out
        ui.notify(f'Bonusy {out["popis"]} spočteny: ' + ', '.join(
            f'{lbl} {out["pocty"][k]}' for k, lbl, _n in BONUS_TYPY), type='positive')
        intranet_logger.log_activity(
            user_name, 'Bonusy AO',
            f'{pobocka}: spočteny bonusy za {out["popis"]} '
            f'({sum(out["pocty"].values())} řádků)')
        _bonusy_sekce.refresh()

    def _zmen_obdobi(e):
        app.storage.user[stav_klic] = e.value
        _bonusy_sekce.refresh()

    def _zmen_rezim(e):
        app.storage.user[rezim_klic] = e.value
        _bonusy_sekce.refresh()

    def _rychla_volba(e):
        """Skok na poslední uzavřené okno zvoleného typu (minulý měsíc/kvartál…)."""
        if not e.value:
            return
        app.storage.user[rezim_klic] = e.value
        app.storage.user[stav_klic] = _predchozi_okno(e.value)
        _bonusy_sekce.refresh()

    with ui.column().classes('w-full gap-2'):
        with ui.row().classes('w-full items-center gap-3'):
            ui.label('Bonusy').classes('text-lg font-bold text-gray-800')
            if obdobi_klice:
                ui.select(obdobi_volby,
                          value=obdobi_sel, label='Období', on_change=_zmen_obdobi) \
                    .props('dense outlined options-dense').style('min-width: 220px')
                ui.select({k: lbl for k, lbl, _n in BONUS_REZIMY},
                          value=rezim_sel, label='Interval', on_change=_zmen_rezim) \
                    .props('dense outlined options-dense').style('min-width: 160px')
                ui.select({k: f'Předchozí {lbl.lower()}'
                           for k, lbl, n in BONUS_REZIMY if n},
                          value=None, label='Rychlá volba', on_change=_rychla_volba) \
                    .props('dense outlined options-dense clearable') \
                    .style('min-width: 190px')
                ui.button('Spočítat', icon='calculate', on_click=_spocitej) \
                    .props('color=primary outline no-caps dense')
            else:
                ui.label('Nejdřív zpracujte data v sekci Data.') \
                    .classes('text-sm text-gray-400')
            ui.space()
            for klic, lbl, _n in BONUS_TYPY:
                plna = os.path.join(hotovo, _bonus_nazev(klic, okno_popis))
                if obdobi_sel and os.path.isfile(plna):
                    ui.button(f'Stáhnout {lbl}', icon='download',
                              on_click=lambda _e, c=plna:
                                  ui.download.file(c, os.path.basename(c))) \
                        .props('color=green outline no-caps dense')
        if not vysledek:
            return
        ui.label(f'Spočteno {vysledek["cas"]:%d.%m.%Y %H:%M} • '
                 f'zdroj: podkladová tabulka + data {vysledek["popis"]}') \
            .classes('text-xs text-gray-500')
        if not nahled_sel:
            ui.label('Náhled dat je vypnutý – výstup je v XLSX (tlačítka Stáhnout). '
                     'Zaškrtněte „Zobrazit data po výpočtu“.') \
                .classes('text-sm text-gray-400')
            return
        with ui.tabs().props(
            'align=left active-color=primary indicator-color=primary'
        ).classes('w-full border-b border-gray-200') as taby:
            for klic, lbl, _n in BONUS_TYPY:
                ui.tab(klic, label=f'{lbl} ({vysledek["pocty"][klic]})')
        with ui.tab_panels(taby, value=BONUS_TYPY[0][0]).classes('w-full pt-2'):
            for klic, _lbl, _n in BONUS_TYPY:
                with ui.tab_panel(klic).classes('p-0'):
                    ui.aggrid({
                        'columnDefs': _bonus_col_defs(),
                        'rowData': vysledek['radky'][klic],
                        'defaultColDef': {'resizable': True, 'sortable': True,
                                          'filter': True},
                        'rowHeight': 32,
                        'suppressMovableColumns': True,
                        ':onFirstDataRendered': _AUTOSIZE_FIT,
                        ':onGridSizeChanged': _AUTOSIZE_FIT,
                    }).classes('w-full').style(_GRID_STYLE)
                    if vysledek['pocty'][klic] > len(vysledek['radky'][klic]):
                        ui.label(f'Náhled prvních {len(vysledek["radky"][klic])} '
                                 f'z {vysledek["pocty"][klic]} řádků – '
                                 f'celý výstup je v XLSX.') \
                            .classes('text-xs text-gray-500')


def _soubory(cesta: str, pripona: str) -> list[tuple]:
    out = []
    for nazev in sorted(os.listdir(cesta)):
        plna = os.path.join(cesta, nazev)
        if (os.path.isfile(plna) and not nazev.startswith('~$')
                and nazev.lower().endswith(pripona)):
            out.append((nazev, os.path.getsize(plna)))
    return out


# výstupy výpočtu bonusů (_bonus_nazev) leží taky ve Zpracovano – v sekci Data je nechceme
_BONUS_SOUBOR_RE = re.compile(
    r'^bonusy_(?:' + '|'.join(re.escape(k) for k, _l, _n in BONUS_TYPY) + r')_', re.I)


def _je_bonus_soubor(nazev: str) -> bool:
    return bool(_BONUS_SOUBOR_RE.match(nazev))


def _kratky_nazev(nazev: str) -> str:
    """Název souboru pro UI: bonusy_Pardubice_10_2026_data.SLK → Pardubice_10_2026."""
    s = os.path.splitext(nazev)[0]
    s = re.sub(r'^bonusy_', '', s, flags=re.I)
    s = re.sub(r'_zpracovano$', '', s, flags=re.I)
    return re.sub(r'_?data$', '', s, flags=re.I) or nazev


def _data_col_defs() -> list[dict]:
    cols = []
    for f, h, typ, sirka in DATA_SLOUPCE:
        col = {'headerName': h, 'field': f, 'width': sirka,
               'sortable': True, 'filter': True, 'headerTooltip': h}
        if typ.startswith('DECIMAL'):
            col['type'] = 'numericColumn'
            col['valueFormatter'] = _FMT_CISLO
        cols.append(col)
    return cols


@refreshable_na_klienta
def _data_sekce(pobocka: str, user_name: str) -> None:
    inicializace_bonusy_data_db()
    edit = _slozka(pobocka, 'Edit')
    hotovo = _slozka(pobocka, 'Zpracovano')
    obdobi_klic = f'bonusy_ao_obdobi_{pobocka}'
    obdobi_klice = nacti_obdobi(pobocka)
    obdobi_sel = app.storage.user.get(obdobi_klic)
    if obdobi_sel not in obdobi_klice:      # náhled je prázdný, než si uživatel zvolí
        obdobi_sel = None
        app.storage.user[obdobi_klic] = None
    radky, celkem = nacti_data_nahled(pobocka, obdobi_sel) if obdobi_sel else ([], 0)

    async def _zpracuj(nazev: str):
        fd, pokrok_cesta = tempfile.mkstemp(prefix='jipka_bonusy_', suffix='.pokrok')
        os.close(fd)
        dlg, kruh, popisek = prekryv_kolecko(f'Zpracovávám {nazev}…')
        dlg.open()

        def _tik():
            try:
                with open(pokrok_cesta) as f:
                    proc = float(f.read()) * 100
            except (OSError, ValueError):   # ještě/už nic, nebo worker právě zapisuje
                return
            kruh.set_value(proc)
            popisek.set_text(f'{proc:.0f} %')

        casovac = ui.timer(0.2, _tik)
        try:
            # Proces, ne vlákno – viz zpracuj_soubor_job.
            pocet, cil, _obdobi_sou = await intranet_jobs.cpu(
                zpracuj_soubor_job, pobocka, nazev, pokrok_cesta)
        except ChybiKontakty as exc:
            ui.notify(str(exc), type='warning', timeout=8000)
            dlg_kontakty.open()
            return
        except Exception as exc:
            ui.notify(f'Chyba zpracování: {exc}', type='negative', timeout=10000)
            return
        finally:
            casovac.cancel()
            dlg.close()
            try:
                os.remove(pokrok_cesta)
            except OSError:
                pass
        ui.notify(f'{nazev}: {pocet} řádků → {os.path.basename(cil)}', type='positive')
        intranet_logger.log_activity(
            user_name, 'Bonusy AO',
            f'{pobocka}: zpracován soubor {nazev} ({pocet} řádků)')
        _data_sekce.refresh()       # náhled zůstává prázdný, dokud si ho uživatel nezvolí

    async def _zmen_obdobi(e):
        app.storage.user[obdobi_klic] = e.value
        if not e.value:                     # vyčištěná volba → prázdný náhled
            _data_sekce.refresh()
            return
        dlg, _kruh, _popisek = prekryv_kolecko(f'Načítám období {e.value}…',
                                                procenta=False)
        dlg.open()
        await asyncio.sleep(0.15)   # ať se překryv vykreslí před načtením z DB
        dlg.close()
        _data_sekce.refresh()

    async def _smaz_obdobi():
        if not obdobi_sel:
            return
        dlg_smaz.close()
        dlg, _kruh, _popisek = prekryv_kolecko(f'Mažu období {obdobi_sel}…',
                                                procenta=False)
        dlg.open()
        try:
            pocet = await asyncio.to_thread(smaz_obdobi, pobocka, obdobi_sel)
        except Exception as exc:
            ui.notify(f'Chyba mazání: {exc}', type='negative', timeout=10000)
            return
        finally:
            dlg.close()
        ui.notify(f'Smazáno období {obdobi_sel}: {pocet} řádků.', type='positive')
        intranet_logger.log_activity(
            user_name, 'Bonusy AO',
            f'{pobocka}: smazáno období {obdobi_sel} ({pocet} řádků)')
        app.storage.user.pop(obdobi_klic, None)
        _data_sekce.refresh()

    with ui.dialog() as dlg_smaz, ui.card().classes('w-[420px]'):
        ui.label('Smazat období').classes('text-lg font-bold')
        ui.label(f'Opravdu smazat všechna data pobočky {pobocka} za období '
                 f'{obdobi_sel}? ({celkem} řádků) Akce je nevratná – soubory ve '
                 f'složce Zpracovano zůstanou.').classes('text-sm text-gray-600')
        with ui.row().classes('w-full justify-end gap-2'):
            ui.button('Zrušit', on_click=dlg_smaz.close).props('flat no-caps')
            ui.button('Smazat', icon='delete', on_click=_smaz_obdobi) \
                .props('color=negative no-caps')

    async def _on_kontakty(e):
        zdroj = None
        for att in ('content', 'file', 'stream', 'data', 'file_obj'):
            val = getattr(e, att, None)
            if val is not None and hasattr(val, 'read'):
                zdroj = val
                break
        if zdroj is None:
            ui.notify('Nepodařilo se načíst obsah souboru.', type='negative')
            return
        raw = zdroj.read()
        if inspect.isawaitable(raw):
            raw = await raw
        # NiceGUI 3.x má jméno na e.file.name, starší verze na e.name.
        nazev = (getattr(getattr(e, 'file', None), 'name', None)
                 or getattr(e, 'name', None) or '')
        if not nazev.lower().endswith('.xlsx'):   # accept= je jen nápověda
            ui.notify('Kontaktní údaje VO nahrajte jako .xlsx.', type='warning')
            return
        try:
            # openpyxl je čistý Python → proces, jinak to samé co SLK
            dvojice = await intranet_jobs.cpu(parsuj_kontakty, raw)
            pocet = await asyncio.to_thread(uloz_kontakty, dvojice)
        except Exception as exc:
            ui.notify(f'Chyba: {exc}', type='negative', timeout=10000)
            return
        ui.notify(f'Načteno {pocet} kontaktů.', type='positive')
        dlg_kontakty.close()
        _data_sekce.refresh()

    with ui.dialog() as dlg_kontakty, ui.card().classes('w-[560px]'):
        ui.label('Kontaktní údaje VO').classes('text-lg font-bold')
        ui.label('Nahraj nejnovější soubor „Kontaktní údaje – Změna OZ k DD.MM.YYYY“ '
                 '(.xlsx). Podle IČO se z něj doplňuje Jméno a K. jméno.') \
            .classes('text-xs text-gray-500')
        ui.label(f'V databázi: {pocet_kontaktu()} záznamů').classes('text-sm')
        ui.upload(on_upload=_on_kontakty, auto_upload=True, max_file_size=50_000_000,
                  label='Vybrat soubor').props('accept=.xlsx').classes('w-full')
        with ui.row().classes('w-full justify-end'):
            ui.button('Zavřít', on_click=dlg_kontakty.close).props('flat no-caps')

    with ui.column().classes('w-full gap-2'):
        def _popis_radku(text: str, ikona: str) -> None:
            """Popisek řádku panelu – pevná šířka, aby ovládací prvky lícovaly pod sebou."""
            with ui.row().classes('items-center gap-1 w-36 shrink-0 no-wrap'):
                ui.icon(ikona, size='18px', color='grey-6')
                ui.label(text).classes('text-sm font-semibold text-gray-600')

        sirka_volby = 'width: 300px'
        with ui.card().classes('w-full p-3 gap-2'):
            # 1) ke zpracování – složka Edit
            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                _popis_radku('Ke zpracování', 'upload_file')
                soubory = _soubory(edit, '.slk')
                if soubory:
                    vyber = ui.select(
                        {n: _kratky_nazev(n) for n, _ in soubory},
                        value=soubory[0][0], label='Soubor') \
                        .props('dense outlined options-dense').style(sirka_volby)

                    async def _klik(_e=None, v=vyber):
                        if not v.value:
                            ui.notify('Vyberte soubor.', type='warning')
                            return
                        await _zpracuj(v.value)

                    ui.button('Zpracovat', icon='play_arrow', on_click=_klik) \
                        .props('color=primary outline no-caps dense')

            # 2) hotové – složka Zpracovano; stažení přes pravé tlačítko myši
            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                _popis_radku('Zpracováno', 'task_alt')
                hotove = [s for s in _soubory(hotovo, '.xlsx')
                          if not _je_bonus_soubor(s[0])]
                if not hotove:
                    ui.label('Zatím nic zpracovaného.').classes('text-sm text-gray-400')
                else:
                    with ui.row().classes('items-center gap-2'):
                        for nazev, _ in hotove:
                            with ui.element('div').classes(
                                    'flex items-center gap-1 px-2 py-1 rounded-md border '
                                    'border-green-200 bg-green-50 hover:bg-green-100 '
                                    'text-sm text-green-900 select-none cursor-context-menu'):
                                ui.icon('description', size='16px', color='green-7')
                                ui.label(_kratky_nazev(nazev))
                                with ui.context_menu():
                                    with ui.menu_item(
                                            on_click=lambda _e, n=nazev: ui.download.file(
                                                os.path.join(hotovo, n), n)):
                                        with ui.item_section().props('avatar'):
                                            ui.icon('download')
                                        ui.item_section('Stáhnout')

            # 3) data v databázi – volba období pro náhled / mazání
            with ui.row().classes('w-full items-center gap-3 no-wrap'):
                _popis_radku('V databázi', 'storage')
                if obdobi_klice:
                    ui.select(obdobi_klice,
                              value=obdobi_sel,
                              label='Období' if obdobi_sel else 'Vyberte období',
                              on_change=_zmen_obdobi) \
                        .props('dense outlined options-dense clearable').style(sirka_volby)
                    if obdobi_sel:
                        ui.button('Smazat období', icon='delete', on_click=dlg_smaz.open) \
                            .props('color=negative outline no-caps dense')
                else:
                    ui.label('Žádná data v databázi.').classes('text-sm text-gray-400')
                ui.space()
                ui.button('Kontaktní údaje VO', icon='contacts',
                          on_click=dlg_kontakty.open) \
                    .props('color=primary outline no-caps dense')
                ui.button('Obnovit', icon='refresh', on_click=_data_sekce.refresh) \
                    .props('color=teal outline no-caps dense')
        if not obdobi_sel:
            return
        ui.aggrid({
            'columnDefs': _data_col_defs(),
            'rowData': radky,
            'defaultColDef': {'resizable': True, 'sortable': True, 'filter': True},
            'rowHeight': 32,
            'suppressMovableColumns': True,
            ':onFirstDataRendered': _AUTOSIZE_FIT,
            ':onGridSizeChanged': _AUTOSIZE_FIT,
        }).classes('w-full').style(_GRID_STYLE)


def _dlazdice(emoji: str, nazev: str, on_click):
    """Velká dlaždice ve stylu modulu Sankce (emoji, nadpis, tlačítko Otevřít)."""
    intranet_sankce._dlazdice(emoji, nazev, 'border-amber-200',
                              'bg-amber-500 hover:bg-amber-600', on_click)


def _hlavicka(nadpis: str, zpet, tooltip: str):
    with ui.row().classes('items-center gap-3 mb-4'):
        ui.button(icon='arrow_back', on_click=zpet).props('flat round').tooltip(tooltip)
        ui.label(nadpis).classes('text-2xl font-bold text-gray-800')


def vykresli_analyticke(user_id: int, user_name: str, vsechna_prava: list):
    """Záložka Analytické oddělení: rozcestník → Pobočkové bonusy → 14 poboček → detail."""
    if not intranet_prava.ma_pristup_analyticke(vsechna_prava):
        with ui.column().classes('items-center py-24 gap-4'):
            ui.icon('lock', size='4rem', color='grey-4')
            ui.label('K Analytickému oddělení nemáte přístup.') \
                .classes('text-gray-400 text-lg')
        return

    inicializace_bonusy_ao_db()
    sekce_klic = f'analyticke_sekce_{user_id}'       # dlaždice v Přehledu ho nuluje
    pobocka_klic = f'bonusy_ao_pobocka_{user_id}'

    def _nastav(klic, hodnota):
        app.storage.user[klic] = hodnota
        _panel.refresh()

    def _otevri_bonusy():
        app.storage.user[pobocka_klic] = None         # vždy začít výběrem pobočky
        _nastav(sekce_klic, 'bonusy')

    @ui.refreshable
    def _panel():
        sekce = app.storage.user.get(sekce_klic)
        if sekce == 'kpi':
            _hlavicka('KPI', lambda: _nastav(sekce_klic, None), 'Zpět na Analytické oddělení')
            intranet_kpi.vykresli(user_name)
            return
        if sekce == 'kontakty':
            _hlavicka('Kontakty Nákupčí', lambda: _nastav(sekce_klic, None), 'Zpět na Analytické oddělení')
            intranet_kontakty_asm.vykresli(user_name)
            return
        if sekce != 'bonusy':
            ui.label('Analytické oddělení').classes('text-3xl font-bold text-gray-800 mb-6')
            with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
                _dlazdice('💰', 'Pobočkové bon', _otevri_bonusy)
                _dlazdice('📈', 'KPI', lambda: _nastav(sekce_klic, 'kpi'))
                _dlazdice('📇', 'Kontakty Nákupčí', lambda: _nastav(sekce_klic, 'kontakty'))
            return
        sel = app.storage.user.get(pobocka_klic)
        if sel not in POBOCKY:
            _hlavicka('Pobočkové bonusy', lambda: _nastav(sekce_klic, None),
                      'Zpět na Analytické oddělení')
            with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
                for p in POBOCKY:
                    _dlazdice('🏬', p, lambda pb=p: _nastav(pobocka_klic, pb))
        else:
            with ui.column().classes('w-full gap-0'):
                _hlavicka(f'Pobočkové bonusy – {sel}', lambda: _nastav(pobocka_klic, None),
                          'Zpět na výběr pobočky')
                _sekce_defs = {
                    'podklad': ('📋 Podkladová tabulka',
                                lambda: _podkladova_tabulka(sel, user_name)),
                    'data':    ('🗂️ Data',
                                lambda: _data_sekce(sel, user_name)),
                    'bonusy':  ('💰 Bonusy',
                                lambda: _bonusy_sekce(sel, user_name)),
                }
                with ui.tabs().props(
                    'align=left active-color=primary indicator-color=primary'
                ).classes('w-full border-b border-gray-200') as _tabs_sekce:
                    for _k, (_lbl, _) in _sekce_defs.items():
                        ui.tab(_k, label=_lbl)
                with ui.tab_panels(_tabs_sekce, value='podklad').classes('w-full pt-4'):
                    for _k, (_, _fn) in _sekce_defs.items():
                        with ui.tab_panel(_k):
                            _fn()

    _panel()


if __name__ == '__main__':      # rychlá kontrola zapisovače XLSX
    assert _xlsx_sloupce(28)[-3:] == ['Z', 'AA', 'AB']
    with tempfile.TemporaryDirectory() as slozka:
        cesta = os.path.join(slozka, 'test.xlsx')
        with _XlsxZapis(cesta, ['a', 'b', 'c', 'd']) as sesit:
            sesit.radek(['<&"ampersand"', datetime.date(2025, 5, 19), 12.5, None])
            sesit.radek(['0123', datetime.datetime(2025, 1, 2, 3, 4), float('nan'), ''])
        import openpyxl
        ws = openpyxl.load_workbook(cesta).worksheets[0]
        assert [b.value for b in ws[1]] == ['a', 'b', 'c', 'd']
        r = list(ws[2])
        assert r[0].value == '<&"ampersand"', r[0].value
        assert r[1].value == datetime.datetime(2025, 5, 19), r[1].value
        assert r[1].number_format == 'dd\\.mm\\.yyyy', r[1].number_format
        assert r[2].value == 12.5 and r[3].value is None
        r = list(ws[3])
        assert r[0].value == '0123', r[0].value       # IČO s nulou zůstává text
        assert r[1].value == datetime.datetime(2025, 1, 2)
        assert r[2].value == 'nan'                    # nan/inf nesmí rozbít XML
    print('OK: _XlsxZapis')


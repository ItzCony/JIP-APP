"""Analytické oddělení → Účtárna.

Evidence dokumentů předaných na účetní oddělení, vedená po měsících
(předloha: Excel „účtárna", list 2).

* Každý měsíc má vlastní snímek všech řádků (ucetarna_radky, klíč mesic+radek).
  Snímek vznikne při prvním otevření měsíce kopií posledního dřívějšího
  měsíce — co se v aktuálním měsíci přepíše (poznámka, komu, pobočka…), jde
  dál do dalších měsíců, ale historii to nezmění.
* Nepřenáší se sloupce 4, 5, 7, 9 a 10 z předlohy (období FA bonusů, Reklamy,
  OOOO a Investic + Stav final): období začínají každý měsíc znovu na „xxx",
  Stav final prázdný. Prázdné období = „netýká se" a prázdné zůstane.
* Upravuje se aktuální měsíc = minulý kalendářní (v únoru se vyplňuje leden,
  v březnu únor). Starší měsíc jen po zapnutí „Upravit historii"
  a změna zůstane jen v něm.
* Přístup: superadmin nebo právo „Účtárna" (intranet_prava.ma_pristup_ucetarna).
"""
from __future__ import annotations

import datetime

from nicegui import ui

import intranet_data
import intranet_logger

TABULKA = 'ucetarna_radky'
TABULKA_MESICE = 'ucetarna_mesice'      # které měsíce už mají snímek

NEVYPLNENO = 'xxx'
OBDOBI = [
    NEVYPLNENO,
    'Měsíc ok',
    'Kvartál ok',
    'Měsíc, kvartál ok',
    'Pololetí ok',
    'Měsíc, pololetí ok',
    'Měsíc, kvartál, pololetí ok',
    'Rok ok',
    'Měsíc, rok ok',
    'Měsíc, kvartál, rok ok',
    'Kvartál, rok ok',
    'Pololetí, rok ok',
    'Měsíc, kvartál, pololetí, rok ok',
    'Měsíc, pololetí, rok ok',
]
STAV_FINAL = ['Vše ok', 'Čekám']

_OBD = 'měsíc/kvartál/pololetí/rok'
# (pole, skupina v hlavičce, hlavička, typ, šířka) — pořadí = sloupce 1–11 předlohy
SLOUPCE = [
    ('cislo',          None,        'Číslo pobočky', 'text',    95),
    ('pobocka',        None,        'Pobočka',       'text',   150),
    ('fa_kdo',         'FA bonusy', 'Komu',          'text',   230),
    ('fa_obdobi',      'FA bonusy', _OBD,            'obdobi', 175),
    ('reklama_obdobi', 'Reklama',   _OBD,            'obdobi', 175),
    ('oooo_kdo',       'OOOO',      'Komu',          'text',   130),
    ('oooo_obdobi',    'OOOO',      _OBD,            'obdobi', 175),
    ('inv_kdo',        'Investice', 'Komu',          'text',   130),
    ('inv_obdobi',     'Investice', _OBD,            'obdobi', 175),
    ('stav_final',     None,        'Stav final',    'stav',   115),
    ('poznamka',       None,        'Poznámka',      'text',   260),
]
POLE = [s[0] for s in SLOUPCE]
_TYP = {s[0]: s[3] for s in SLOUPCE}
_NAZEV = {s[0]: (f'{s[1]} – {s[2]}' if s[1] else s[2]) for s in SLOUPCE}
_DELKA = {p: 1000 if p == 'poznamka' else 60 if _TYP[p] != 'text' else 255 for p in POLE}
# Sloupce 4, 5, 7, 9 a 10 předlohy — každý měsíc začínají znovu.
RESETOVANE = ('fa_obdobi', 'reklama_obdobi', 'oooo_obdobi', 'inv_obdobi', 'stav_final')
_POLE_SQL = ', '.join(f'`{p}`' for p in POLE)

# Výchozí stav (Excel „účtárna", list 2) — založí se jím úplně první měsíc.
VYCHOZI = [
    ('10', 'Pardubice', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('11', 'Praha', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('12', 'Jilemnice', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('13', 'Most', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('14', 'Liberec', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('19', 'Hodonín', 'p. Procházková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Procházková', 'xxx', '', ''),
    ('17', 'HT', '', 'xxx', 'xxx', 'p. Hloušková', 'xxx', '', 'xxx', '', ''),
    ('20', 'Zlín', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('26', 'Ostrava', 'p. Vašková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Vašková', 'xxx', '', ''),
    ('28', 'Wine Life', 'p. Procházková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Procházková', 'xxx', '', ''),
    ('32', 'Olomouc', 'p. Vašková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Vašková', 'xxx', '', ''),
    ('33', 'Č.Budějovice', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('34', 'Plzeň', 'p. Vašková - jen výroba a prodej lahůdek - ostatní p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Vašková', 'xxx', '', ''),
    ('37', 'Nová Role', 'p. Janečková', 'xxx', 'xxx', 'p. Hloušková', 'xxx', 'p. Janečková', 'xxx', '', ''),
    ('26', 'Amco', 'p. Vašková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('26', 'Provial', 'p. Vašková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('11', 'Saunia', 'p. Hloušková', 'xxx', 'xxx', '', '', '', '', '', 'neposílá se, jenom donést'),
    ('20+26', 'Masařík, s.r.o', 'p. Janečková + p. Vašková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Zlata Hvězda', 'p. Procházková', 'xxx', 'xxx', '', '', '', '', '', 'neposílá se, jenom donést'),
    ('', 'Leko', 'p. Hloušková', 'xxx', 'xxx', '', '', '', '', '', 'jen se posílá, ale neodnáší'),
    ('', 'Designex', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'CPI', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'ČMPS', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Delirest', 'p. Vašková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'MJ food', 'p. Vašková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'HM Gastro', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Kajot', 'p. Prochazková - WL, JIP na Možíšová', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Admirál', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Koruna PB', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Kampa, Cihelna', '', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Tamda Ferrero', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Tabda Jan Becher', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Hamico Stock', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Premium', 'p. Hloušková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'READ s.r.o.', 'p. Vašková, p. Procházka', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'EMOI', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'OREA', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'BOBY-H Stock', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'BOBY H Tchibo', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'BOBY H LECO', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Vrtal  - Shock', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
    ('', 'Bonté', 'p. Janečková', 'xxx', 'xxx', '', '', '', '', '', ''),
]

_MESICE = ('leden', 'únor', 'březen', 'duben', 'květen', 'červen', 'červenec',
           'srpen', 'září', 'říjen', 'listopad', 'prosinec')


# ─── Logika (bez DB) ──────────────────────────────────────────────────────────

def aktualni_mesic(dnes: datetime.date | None = None) -> str:
    """Měsíc, který se právě vyplňuje = minulý kalendářní (v únoru leden)."""
    d = dnes or datetime.date.today()
    rok, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
    return f'{rok:04d}-{m:02d}'


def mesice_k_vyberu(existujici: list[str], aktualni: str, pocet: int = 12) -> list[str]:
    """Do výběru jdou vždy poslední `pocet` měsíců (rok zpětně, i bez dat)
    plus všechny starší měsíce, které už data mají. Budoucí ne."""
    rok, m = map(int, aktualni.split('-'))
    posledni = set()
    for _ in range(pocet):
        posledni.add(f'{rok:04d}-{m:02d}')
        rok, m = (rok, m - 1) if m > 1 else (rok - 1, 12)
    return sorted({x for x in existujici if x <= aktualni} | posledni)


def popis_mesice(mesic: str) -> str:
    rok, m = mesic.split('-')
    return f'{_MESICE[int(m) - 1]} {rok}'


def radek_dalsiho_mesice(predchozi: dict) -> dict:
    """Řádek nového měsíce z řádku minulého: vše se přenese kromě RESETOVANE —
    vyplněné období začne znovu na „xxx", prázdné (netýká se) zůstane prázdné,
    Stav final je prázdný."""
    novy = dict(predchozi)
    for p in RESETOVANE:
        novy[p] = NEVYPLNENO if p != 'stav_final' and predchozi.get(p) else ''
    return novy


def normalizuj(pole: str, hodnota) -> str:
    """Hodnota z gridu → hodnota do DB; nepovolenou volbu / dlouhý text odmítne."""
    if pole not in POLE:
        raise ValueError(f'neznámý sloupec {pole}')
    v = '' if hodnota is None else str(hodnota).strip()
    if _TYP[pole] == 'obdobi' and v not in ('', *OBDOBI):
        raise ValueError(f'„{v}" není platná volba')
    if _TYP[pole] == 'stav' and v not in ('', *STAV_FINAL):
        raise ValueError(f'„{v}" není platná volba')
    if len(v) > _DELKA[pole]:
        raise ValueError(f'text je delší než {_DELKA[pole]} znaků')
    return v


# ─── DB ───────────────────────────────────────────────────────────────────────

_DB_INIT_HOTOVO = False


def inicializace_db():
    global _DB_INIT_HOTOVO
    if _DB_INIT_HOTOVO:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA_MESICE} (
                mesic    CHAR(7) PRIMARY KEY,
                zalozeno DATETIME NOT NULL,
                zalozil  VARCHAR(100) NOT NULL DEFAULT ''
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        sloupce = ',\n                '.join(
            f"`{p}` VARCHAR({_DELKA[p]}) NOT NULL DEFAULT ''" for p in POLE)
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA} (
                id       INT AUTO_INCREMENT PRIMARY KEY,
                mesic    CHAR(7) NOT NULL,
                radek    INT NOT NULL,
                poradi   INT NOT NULL DEFAULT 0,
                {sloupce},
                upraveno DATETIME NULL,
                upravil  VARCHAR(100) NULL,
                UNIQUE KEY uk_mesic_radek (mesic, radek)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        conn.commit()
        cur.close()
        _DB_INIT_HOTOVO = True
    except Exception as e:
        print(f'[ucetarna] Chyba inicializace DB: {e}')
    finally:
        conn.close()


def _spojeni():
    conn = intranet_data.get_db_connection()
    if not conn:
        raise RuntimeError('databáze není dostupná')
    return conn


def zajisti_mesic(mesic: str, kdo: str) -> None:
    """Založí snímek měsíce, pokud ještě není: kopií posledního dřívějšího
    měsíce, a když žádný není, výchozí tabulkou."""
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT 1 FROM {TABULKA_MESICE} WHERE mesic=%s', (mesic,))
        if cur.fetchone():
            cur.close()
            return
        # INSERT IGNORE na primárním klíči serializuje souběžné zakládání:
        # druhé sezení počká na commit prvního a dostane rowcount 0
        cur.execute(f'INSERT IGNORE INTO {TABULKA_MESICE} (mesic, zalozeno, zalozil) '
                    f'VALUES (%s, NOW(), %s)', (mesic, (kdo or '')[:100]))
        if cur.rowcount == 0:
            conn.rollback()
            cur.close()
            return
        cur.execute(f'SELECT MAX(mesic) AS m FROM {TABULKA_MESICE} WHERE mesic < %s', (mesic,))
        pred = (cur.fetchone() or {}).get('m')
        if pred:
            cur.execute(f'SELECT radek, poradi, {_POLE_SQL} FROM {TABULKA} '
                        f'WHERE mesic=%s ORDER BY poradi, radek', (pred,))
            radky = [radek_dalsiho_mesice(r) for r in cur.fetchall()]
        else:
            radky = [dict(zip(POLE, hodnoty), radek=i, poradi=i)
                     for i, hodnoty in enumerate(VYCHOZI, start=1)]
        if radky:
            cur.executemany(
                f'INSERT INTO {TABULKA} (mesic, radek, poradi, {_POLE_SQL}) '
                f'VALUES (%s, %s, %s, {", ".join(["%s"] * len(POLE))})',
                [(mesic, r['radek'], r['poradi'], *(r[p] or '' for p in POLE))
                 for r in radky])
        conn.commit()
        cur.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def nacti_mesice() -> list[str]:
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT mesic FROM {TABULKA_MESICE} ORDER BY mesic')
        mesice = [r[0] for r in cur.fetchall()]
        cur.close()
        return mesice
    finally:
        conn.close()


def nacti_radky(mesic: str) -> list[dict]:
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT radek, {_POLE_SQL} FROM {TABULKA} '
                    f'WHERE mesic=%s ORDER BY poradi, radek', (mesic,))
        radky = cur.fetchall()
        cur.close()
        return radky
    finally:
        conn.close()


def uloz_bunku(mesic: str, radek: int, pole: str, hodnota, kdo: str) -> str:
    """Uloží buňku jen do daného měsíce a vrátí uloženou hodnotu. Při neplatné
    hodnotě, smazaném řádku nebo nedostupné DB vyhodí výjimku a nic nezmění."""
    v = normalizuj(pole, hodnota)
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f'UPDATE {TABULKA} SET `{pole}`=%s, upraveno=NOW(), upravil=%s '
                    f'WHERE mesic=%s AND radek=%s', (v, (kdo or '')[:100], mesic, radek))
        if cur.rowcount == 0:      # 0 i při stejné hodnotě → ověřit, že řádek ještě je
            cur.execute(f'SELECT 1 FROM {TABULKA} WHERE mesic=%s AND radek=%s', (mesic, radek))
            if cur.fetchone() is None:
                raise LookupError('řádek mezitím smazal jiný uživatel – obnovte stránku')
        conn.commit()
        cur.close()
    finally:
        conn.close()
    return v


def pridej_radek(mesic: str, kdo: str) -> dict:
    """Nový řádek na konec měsíce. Číslo řádku je nové napříč všemi měsíci,
    aby se nespletl se smazaným řádkem z historie."""
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT COALESCE(MAX(radek), 0) + 1 FROM {TABULKA}')
        radek = cur.fetchone()[0]
        cur.execute(f'SELECT COALESCE(MAX(poradi), 0) + 1 FROM {TABULKA} WHERE mesic=%s',
                    (mesic,))
        poradi = cur.fetchone()[0]
        novy = {p: '' for p in POLE}
        novy.update(fa_obdobi=NEVYPLNENO, reklama_obdobi=NEVYPLNENO)
        cur.execute(
            f'INSERT INTO {TABULKA} (mesic, radek, poradi, {_POLE_SQL}, upraveno, upravil) '
            f'VALUES (%s, %s, %s, {", ".join(["%s"] * len(POLE))}, NOW(), %s)',
            (mesic, radek, poradi, *(novy[p] for p in POLE), (kdo or '')[:100]))
        conn.commit()
        cur.close()
    finally:
        conn.close()
    return {'radek': radek, **novy}


def smaz_radky(mesic: str, radky: list[int]) -> int:
    if not radky:
        return 0
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {TABULKA} WHERE mesic=%s AND radek IN '
                    f'({", ".join(["%s"] * len(radky))})', (mesic, *radky))
        pocet = cur.rowcount
        conn.commit()
        cur.close()
        return pocet
    finally:
        conn.close()


# ─── UI ───────────────────────────────────────────────────────────────────────

_CSS = (
    '.ucetarna-grid .ag-header-cell,.ucetarna-grid .ag-header-group-cell'
    '{background:#d9ead3!important;color:#1f2937!important;}'
    '.ucetarna-grid .ag-header-cell-label,.ucetarna-grid .ag-header-group-cell-label'
    '{font-weight:700;justify-content:center;text-align:center;}'
    '.ucetarna-grid .uct-xxx{color:#dc2626!important;font-weight:600;}'
    '.ucetarna-grid .uct-ok{color:#15803d!important;}'
    '.ucetarna-grid .uct-vse-ok{background:#dcfce7!important;color:#15803d!important;font-weight:600;}'
    '.ucetarna-grid .uct-cekam{background:#fef3c7!important;color:#b45309!important;font-weight:600;}'
)
# cellClassRules (ne cellStyle/cellClass) — jen ty po změně hodnoty starou třídu i odeberou
_TRIDY = ("{'uct-xxx':function(p){return p.value==='xxx';},"
          "'uct-ok':function(p){return !!p.value&&p.value!=='xxx'&&p.value!=='Čekám'&&p.value!=='Vše ok';},"
          "'uct-vse-ok':function(p){return p.value==='Vše ok';},"
          "'uct-cekam':function(p){return p.value==='Čekám';}}")
_GRID_STYLE = 'height: calc(100vh - 330px); min-height: 420px'


def vloz_css() -> None:
    """Styl tabulky do hlavičky stránky (volá intranet.py — tab se kreslí lazy,
    kdy už hlavička nejde měnit)."""
    ui.add_head_html(f'<style>{_CSS}</style>')


def _col_defs(editovatelne: bool) -> list[dict]:
    cols: list[dict] = []
    if editovatelne:
        cols.append({
            'headerName': '', 'field': '_sel', 'width': 44, 'minWidth': 44, 'maxWidth': 44,
            'pinned': 'left', 'checkboxSelection': True, 'headerCheckboxSelection': True,
            'headerCheckboxSelectionFilteredOnly': True,   # jinak označí i řádky skryté filtrem
            'sortable': False, 'editable': False, 'resizable': False, 'filter': False,
            'suppressMovable': True, 'headerTooltip': 'Označení řádků ke smazání',
        })
    skupiny: dict[str, dict] = {}
    for pole, skupina, hlav, typ, sirka in SLOUPCE:
        col = {'headerName': hlav, 'field': pole, 'width': sirka,
               'editable': editovatelne, 'headerTooltip': _NAZEV[pole]}
        if typ in ('obdobi', 'stav'):
            col['cellEditor'] = 'agSelectCellEditor'
            col['cellEditorParams'] = {'values': ['', *(OBDOBI if typ == 'obdobi' else STAV_FINAL)]}
            col[':cellClassRules'] = _TRIDY
        elif pole == 'poznamka':
            col['cellEditor'] = 'agLargeTextCellEditor'
            col['cellEditorPopup'] = True
            col['cellEditorParams'] = {'maxLength': _DELKA[pole], 'rows': 6, 'cols': 50}
        if pole in ('fa_kdo', 'poznamka'):
            col.update(wrapText=True, autoHeight=True)
        if pole == 'poznamka':
            col.update(flex=1, minWidth=sirka)
        if skupina is None:
            cols.append(col)
        else:
            if skupina not in skupiny:
                skupiny[skupina] = {'headerName': skupina, 'marryChildren': True, 'children': []}
                cols.append(skupiny[skupina])
            skupiny[skupina]['children'].append(col)
    return cols


def vykresli(user_name: str) -> None:
    """Obsah dlaždice Účtárna (přístup hlídá volající)."""
    inicializace_db()
    stav = {'mesic': aktualni_mesic(), 'historie': False, 'radky': []}

    def _prejdi(mesic: str):
        if mesic and mesic != stav['mesic']:
            stav.update(mesic=mesic, historie=False)
            _obsah.refresh()

    def _prepni_historii(e):
        stav['historie'] = bool(e.value)
        _obsah.refresh()

    @ui.refreshable
    def _obsah():
        dnes = aktualni_mesic()
        try:
            zajisti_mesic(dnes, user_name)
            mesice = mesice_k_vyberu(nacti_mesice(), dnes)
            if stav['mesic'] not in mesice:
                stav.update(mesic=dnes, historie=False)
            mesic = stav['mesic']
            # starší měsíc bez dat se založí až při otevření (z nejbližšího
            # dřívějšího měsíce, jinak z výchozí tabulky) — pozdější měsíce nemění
            zajisti_mesic(mesic, user_name)
            stav['radky'] = nacti_radky(mesic)
        except Exception as exc:
            ui.label(f'Účtárnu se nepodařilo načíst: {exc}').classes('text-red-600')
            return
        aktualni = mesic == dnes
        editovatelne = aktualni or stav['historie']
        i = mesice.index(mesic)

        with ui.row().classes('w-full items-center gap-2'):
            zpet = ui.button(icon='chevron_left', on_click=lambda: _prejdi(mesice[i - 1])) \
                .props('flat round dense').tooltip('Předchozí měsíc')
            zpet.set_enabled(i > 0)
            ui.select({m: popis_mesice(m).capitalize() for m in reversed(mesice)},
                      value=mesic, on_change=lambda e: _prejdi(e.value)) \
                .props('dense outlined options-dense').classes('w-48')
            vpred = ui.button(icon='chevron_right',
                              on_click=lambda: _prejdi(mesice[min(i + 1, len(mesice) - 1)])) \
                .props('flat round dense').tooltip('Další měsíc')
            vpred.set_enabled(i < len(mesice) - 1)
            if not aktualni:
                ui.switch('Upravit historii', value=stav['historie'],
                          on_change=_prepni_historii).props('dense color=orange')
                ui.button('Na aktuální měsíc', icon='today',
                          on_click=lambda: _prejdi(dnes)) \
                    .props('flat dense no-caps color=primary')
        if not aktualni:
            ui.label('Úprava historie se týká jen tohoto měsíce — do dalších měsíců se nepropíše.'
                     if stav['historie'] else
                     'Historie je jen pro čtení. Změny v aktuálním měsíci se do ní nepropisují.') \
                .classes('text-sm ' + ('text-orange-700' if stav['historie'] else 'text-gray-500'))

        def _hlidej_konec_mesice():
            # měsíc mohl během otevřené stránky skončit → stal se historií
            if mesic != aktualni_mesic() and not stav['historie']:
                raise PermissionError('měsíc mezitím skončil – obnovte stránku')

        def _on_change(e):
            a = e.args or {}
            pole = a.get('colId')
            radek = (a.get('data') or {}).get('radek')
            if pole not in POLE or not radek:
                return
            r = next((r for r in stav['radky'] if r['radek'] == radek), None)
            stara = a.get('oldValue') or ''
            try:
                _hlidej_konec_mesice()
                v = uloz_bunku(mesic, int(radek), pole, a.get('newValue'), user_name)
                if v != stara:
                    nazev = (r or {}).get('pobocka') or f'řádek {radek}'
                    intranet_logger.log_activity(
                        user_name, 'Účtárna',
                        f'{popis_mesice(mesic)}: {nazev} – {_NAZEV[pole]}: „{stara}" → „{v}"')
            except Exception as exc:      # neplatná volba / řádek smazán / DB → vrátit
                ui.notify(f'Neuloženo: {exc}', type='warning')
                v = stara
            if r is not None:
                r[pole] = v
                # setData (ne setDataValue) – nevyvolá znovu cellValueChanged
                e.sender.run_row_method(str(radek), 'setData', r)

        def _pridej():
            try:
                _hlidej_konec_mesice()
                novy = pridej_radek(mesic, user_name)
            except Exception as exc:
                ui.notify(f'Řádek nepřidán: {exc}', type='warning')
                return
            intranet_logger.log_activity(user_name, 'Účtárna',
                                         f'{popis_mesice(mesic)}: přidán řádek')
            _obsah.refresh()
            ui.notify('Řádek přidán na konec tabulky', type='positive')

        obal = ui.element('div').classes('w-full')
        with obal:
            # auto_size_columns=False: NiceGUI 3.x (ostrý server) jinak přidá autoSizeStrategy,
            # kterou AG Grid s flex sloupcem (Poznámka) odmítne a tabulku schová
            grid = ui.aggrid({
                'columnDefs': _col_defs(editovatelne),
                'rowData': stav['radky'],
                'defaultColDef': {'resizable': True, 'sortable': True, 'filter': True,
                                  'wrapHeaderText': True, 'autoHeaderHeight': True},
                'rowHeight': 32,
                'rowSelection': 'multiple',
                'suppressRowClickSelection': True,
                'suppressMovableColumns': True,
                'singleClickEdit': True,
                'stopEditingWhenCellsLoseFocus': True,
                ':getRowId': 'function(p){return String(p.data.radek);}',
            }, auto_size_columns=False).classes('w-full ucetarna-grid').style(_GRID_STYLE)
            if editovatelne:
                # aggrid nemá slot → kontextové menu visí na obalu
                with ui.context_menu():
                    ui.menu_item('Přidat řádek', _pridej)
        grid.on('cellValueChanged', _on_change)

        if not editovatelne:
            return

        async def _smaz():
            vybrane = await grid.get_selected_rows()
            ids = [int(r['radek']) for r in vybrane if r.get('radek')]
            if not ids:
                ui.notify('Nejdřív zaškrtněte řádky vlevo.', type='info')
                return
            with ui.dialog() as dlg, ui.card():
                ui.label(f'Smazat {len(ids)} řádků z měsíce {popis_mesice(mesic)}?') \
                    .classes('text-lg font-semibold')
                ui.label('Ostatní měsíce se nezmění.' if not aktualni else
                         'Historie zůstane; do dalších měsíců se smazané řádky už nepřenesou.') \
                    .classes('text-sm text-gray-500')
                with ui.row().classes('w-full justify-end gap-2'):
                    ui.button('Zrušit', on_click=lambda: dlg.submit(False)).props('flat no-caps')
                    ui.button('Smazat', icon='delete', on_click=lambda: dlg.submit(True)) \
                        .props('color=negative no-caps')
            ok = await dlg
            dlg.delete()
            if not ok:
                return
            try:
                _hlidej_konec_mesice()
                pocet = smaz_radky(mesic, ids)
            except Exception as exc:
                ui.notify(f'Nesmazáno: {exc}', type='warning')
                return
            nazvy = ', '.join(r.get('pobocka') or f'řádek {r["radek"]}' for r in vybrane)
            intranet_logger.log_activity(user_name, 'Účtárna',
                                         f'{popis_mesice(mesic)}: smazáno {pocet} řádků ({nazvy})')
            _obsah.refresh()
            ui.notify(f'Smazáno řádků: {pocet}', type='positive')

        with ui.row().classes('w-full justify-between items-center mt-2'):
            ui.label('Klik do buňky = úprava · pravý klik = přidat řádek') \
                .classes('text-sm text-gray-500')
            with ui.row().classes('items-center gap-2'):
                ui.button('Přidat řádek', icon='add', on_click=_pridej) \
                    .props('color=primary outline no-caps dense')
                ui.button('Smazat označené', icon='delete', on_click=_smaz) \
                    .props('color=negative outline no-caps dense')

    _obsah()


if __name__ == '__main__':      # rychlá kontrola logiky měsíců (bez DB)
    d = datetime.date
    assert aktualni_mesic(d(2027, 1, 15)) == '2026-12'
    assert aktualni_mesic(d(2026, 3, 1)) == '2026-02'
    v = mesice_k_vyberu([], '2027-01')
    assert len(v) == 12 and v[0] == '2026-02' and v[-1] == '2027-01', v
    v = mesice_k_vyberu(['2025-05', '2027-05'], '2027-01')     # starší s daty ano, budoucí ne
    assert len(v) == 13 and v[0] == '2025-05' and v[-1] == '2027-01', v
    r = radek_dalsiho_mesice({'radek': 1, 'poznamka': 'x', 'fa_obdobi': 'Měsíc ok',
                              'reklama_obdobi': '', 'oooo_obdobi': 'xxx',
                              'inv_obdobi': '', 'stav_final': 'Vše ok'})
    assert r == {'radek': 1, 'poznamka': 'x', 'fa_obdobi': 'xxx', 'reklama_obdobi': '',
                 'oooo_obdobi': 'xxx', 'inv_obdobi': '', 'stav_final': ''}, r
    assert normalizuj('fa_obdobi', ' Rok ok ') == 'Rok ok'
    assert normalizuj('poznamka', None) == ''
    for pole, hodnota in (('fa_obdobi', 'blbost'), ('stav_final', 'Hotovo'),
                          ('pobocka', 'x' * 256), ('neznamy', '')):
        try:
            normalizuj(pole, hodnota)
        except ValueError:
            continue
        raise AssertionError(f'{pole}={hodnota!r} mělo selhat')
    print('OK')

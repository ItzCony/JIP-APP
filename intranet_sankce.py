"""Modul Sankce — tři sestavy nad importovanými daty z listu DATA:

  • Zamítnuté dodávky dodavatelem  (pro nákupní oddělení + analytika importuje)
  • Sankce k vystavení             (pro účtárnu + analytika importuje)
  • Nedodávky dod. k vyjádření     (nákupčí píší důvod nevykrytí dodavatelem)

Data přibývají po týdnech. Každý import nese „období", podle kterého se pozná,
co je nové. Re-import stejného období dávku nahradí, ale ručně zadané stavy a
poznámky se zachovají (párují se přes row_hash).

Zámek filtru:
  • Zamítnuté dodávky – filtr na OBDOBÍ se zámkem. Analytik po importu nastaví
    „čerstvé" období jako výchozí pro všechny; kdokoliv si může rozkliknout vše.
  • Sankce k vystavení – období je sloupcem v řádku; výchozí (zamčený) filtr je
    na STAV: defaultně Nová data + Nevyfakturovat + Rozpracováno + Nákup + Provoz. Kdokoliv může
    zobrazit vše.

Role (intranet_prava.py):
  • sankce_analytik – import dat do obou sestav + nastavení zámku období.
  • sankce_ucetni   – Sankce k vystavení: mění stav + píše poznámky.
  • sankce_nakup    – Zamítnuté dodávky: píše poznámky.
  • sankce_ctenar   – obě sestavy jen pro čtení (filtry/řazení/export + diskuze).
  • sankce_tiket_XX – nákupčí s kódem XX: řeší tikety svých dodavatelů a píše
    vyjádření k Nedodávkám u řádků se svým kódem NAK.
  • sankce_tiket_vsichni_nakupci – zástup v tiketech: jako by měl všechna sankce_tiket_XX kromě VN (Nedodávky ne).
  • sankce_tiket_provoz  – tikety předané na provoz.
  • sankce_tiket_kontrola – druhotná kontrola: schvaluje storno i abnormalitu.
  • sankce_tiket_tvrde_storno – storno bez kontroly a bez mailu (rovnou Nevyfakturovat).
  • sankce_tiket_unibrands – POUZE dlaždice „Nedodávky dod. k vyjádření" a zápis
    do sloupce „Vyjádření nákupčího" u dodavatele UNIBRANDS. Nic jiného v modulu.
  • sankce_vedouci_pobocky – POUZE dlaždice „Nedodávky dod. k vyjádření", vše jen
    pro čtení (všechny řádky i vyjádření nákupčích).
  • 'vse'           – vše.
"""

from nicegui import ui, app
import intranet_data
import intranet_logger
import intranet_notifikace
import intranet_emaily
import intranet_static
from intranet_ui_utils import prekryv_kolecko, refreshable_na_klienta
import datetime
import hashlib
import io
import os
import re
import json
import time
import inspect
import tempfile
import unicodedata
import asyncio
import zipfile
import uuid
import email
import email.policy
import email.utils
from functools import lru_cache
from collections import OrderedDict
from html import escape as _esc

# Přílohy diskuze k případu. Servírují se jen přihlášeným (intranet_static);
# soubor na disku má jméno {uuid}{přípona} — originální název žije jen v DB,
# takže nahraným jménem nejde vyskočit z adresáře ani přepsat cizí soubor.
SANKCE_PRILOHY_DIR = 'sankce_prilohy'
os.makedirs(SANKCE_PRILOHY_DIR, exist_ok=True)
intranet_static.chranene_soubory('/sankce_prilohy', SANKCE_PRILOHY_DIR)

# Whitelist přípon — kontroluje se na serveru, `accept` v prohlížeči je jen nápověda.
PRILOHA_POVOLENE = ('.png', '.jpg', '.jpeg', '.pdf', '.xlsx', '.xls',
                    '.docx', '.doc', '.eml', '.msg')   # .msg = e-mail přetažený z Outlooku
PRILOHA_MAX_BYTU = 15 * 1024 * 1024                  # 15 MB / soubor
_PRILOHA_OBRAZKY = ('.png', '.jpg', '.jpeg')
_PRILOHA_SIRKA = 'width:260px;max-width:100%'      # strop náhledu i karty v bublině

# =========================================================
# KONSTANTY
# =========================================================
# Pozn.: kódy v DB zůstávají historicky stejné ('nevyfakturovano' / 'vyfakturovano'),
# přejmenoval se jen LABEL — z popisu STAVU (Nevyfakturováno / Vyfakturováno) na
# AKCI, kterou má účtárna provést (Nevyfakturovat / Fakturovat). Pořadí klíčů
# odpovídá workflow a zároveň pořadí ve filtru i v editoru buňky.
STAV_LABEL = {
    'nova_data':         'Nová data',
    'nevyfakturovano':   'Nevyfakturovat',
    'rozpracovano':      'Rozpracováno',
    'nakup':             'Nákup',
    'provoz':            'Provoz',
    'vyfakturovano':     'Fakturovat',
    'odevzdano_uctarne': 'Odevzdáno účtárně',
}
STAV_LABEL_REV = {v: k for k, v in STAV_LABEL.items()}
# Výchozí (zamčený) filtr stavu — „věci, které čekají na vyřízení".
# Nová data se nově zahrnují, aby čerstvě importované řádky byly hned vidět.
# Nákup a Provoz = předáno oddělení, stále čeká na vyřízení → patří do výchozích.
STAV_DEFAULT = ['nova_data', 'nevyfakturovano', 'rozpracovano', 'nakup', 'provoz']

# Druhý, nezávislý stav „Aktivita 2" (poslední sloupec) — roletka se dvěma hodnotami.
STAV2_LABEL = {
    'v_procesu': 'V procesu',
    'uzavreno':  'Uzavřeno',
}
STAV2_LABEL_REV = {v: k for k, v in STAV2_LABEL.items()}
STAV2_DEFAULT = 'v_procesu'

_NAST_KLIC_ZAMEK = 'sankce_zamitnute_obdobi'         # globálně zamčené období (Zamítnuté)

# ── Zálohy / body obnovení sestavy „Sankce k vystavení" ──
# Celá tabulka se ukládá jako JSON snímek; zálohy NEJDOU stahovat, jen obnovit.
_ZALOHA_TABLE = 'sankce_vystaveni_zalohy'
_ZALOHA_INTERVAL_H = 4                               # jak často se dělá AUTO záloha (hodiny)
_ZALOHA_AUTO_MAX = 10                                # kolik AUTO záloh držet (přebytek se prořezává – padá nejstarší)
_ZALOHA_TYP_LABEL = {'auto': 'Automatická záloha', 'rucni': 'Ruční bod obnovy'}
# Sestavy, které se automaticky zálohují (nesou ručně zadané hodnoty).
_ZALOHOVANE_SESTAVY = ('sankce_vystaveni', 'sankce_nedodavky')

# Mapování hlaviček listu DATA → DB sloupce (klíč = normalizovaný název hlavičky).
_MAPA_ZAMITNUTE = {
    'ico-dodavatel':      'ico',
    'jmenododavatele':    'jmeno_dodavatele',
    'kodzbozi':           'kod_zbozi',
    'nazevzbozi':         'nazev_zbozi',
    'datumpozadovano':    'datum_pozadovano',
    'typadresy':          'typ_adresy',
    'k2':                 'k2',
    'c.objednavky':       'cislo_objednavky',
    'id.pobocky':         'id_pobocky',
    'dodavatel':          'dodavatel',
    'nakupci(cen.)':      'nakupci',
    'objednanomj':        'objednano_mj',
    'dodanomj':           'dodano_mj',
    'odmitnutomj':        'odmitnuto_mj',
    'obj.-cena':          'obj_cena',
    'typsankce':          'typ_sankce',
    'hodn.sankce':        'hodn_sankce',
    'odmitnutokccelkem':  'odmitnuto_kc_celkem',
}
_MAPA_VYSTAVENI = {
    'ico-dodavatel':   'ico',
    'jmenododavatele': 'jmeno_dodavatele',
    'kodzbozi':        'kod_zbozi',
    'nazevzbozi':      'nazev_zbozi',
    'c.objednavky':    'cislo_objednavky',
    'id.pobocky':      'id_pobocky',
    'objednanomj':     'objednano_mj',
    'dodanomj':        'dodano_mj',
    'dod.pozdemj':     'dod_pozde_mj',
    'obj.-cena':       'obj_cena',
    'hodn.sankce':     'hodn_sankce',
    'nakupci(pob.)':   'nakupci_pob',
}

# Textové vs. číselné sloupce (pro správné uložení a formátování)
_CISLA_ZAMITNUTE = {'objednano_mj', 'dodano_mj', 'odmitnuto_mj', 'obj_cena',
                    'hodn_sankce', 'odmitnuto_kc_celkem'}
_CISLA_VYSTAVENI = {'objednano_mj', 'dodano_mj', 'dod_pozde_mj', 'obj_cena', 'hodn_sankce'}

# ── Nedodávky dod. k vyjádření ──
# Zdroj je jiný sešit (.xlsb, list „data") s jinými hlavičkami; zajímá nás jen
# podmnožina sloupců — zbytek (mezisoučty, pomocné sloupce) do sestavy nepatří.
_MAPA_NEDODAVKY = {
    'ico':                  'ico',
    'jmeno':                'jmeno_dodavatele',
    'dodavatel-popis':      'dodavatel_popis',
    'kodzbozi':             'kod_zbozi',
    'nazevzbozi':           'nazev_zbozi',
    'kod2':                 'kod2',
    'cisloobj.':            'cislo_obj',
    'c.obj.unibrands':      'cislo_obj_ub',
    'pobocka':              'pobocka',
    'pozadovano':           'pozadovano',
    'dat.zalozenizdokladu': 'datum_zalozeni',
    'rozdildodanokc':       'rozdil_dodano_kc',
    'odmitnutomj':          'odmitnuto_mj',
    'nak':                  'nak',
}
_CISLA_NEDODAVKY = {'rozdil_dodano_kc', 'odmitnuto_mj'}
_DATUMY_NEDODAVKY = {'pozadovano', 'datum_zalozeni'}

# Kontingenční tabulka (kopie listu „Souhrn") potřebuje CELÝ list „data" — i řádky,
# které pevný filtr sestavy vyřadí —, aby šly filtry Stav příjemky / DCERA / STATUS
# přepínat jako v Excelu. Ukládá se proto zvlášť a jen pro čtení (nic ručního).
_NEDOD_KT_TABULKA = 'sankce_nedodavky_kt'
_MAPA_NEDOD_KT = {
    **_MAPA_NEDODAVKY,
    'objednanomj':  'objednano_mj',
    'dodanomj':     'dodano_mj',
    'dcera':        'dcera',
    'status':       'status',
    'stavprijemky': 'stav_prijemky',
    'odmitnuto':    'odmitnuto',
}
_CISLA_NEDOD_KT = _CISLA_NEDODAVKY | {'objednano_mj', 'dodano_mj'}

# Sloupce, které v importovaném souboru chybět SMĚJÍ (import je nepovažuje za chybu).
_VOLITELNE = {'nakupci_pob', 'cislo_obj_ub'}

# Sloupce do připnutého součtového řádku „Celkem" — vše číselné KROMĚ obj_cena.
# (Obj.-cena je cena za 1 MJ; její sečtení napříč řádky nic nevypovídá.)
_SOUCET_ZAMITNUTE = _CISLA_ZAMITNUTE - {'obj_cena'}
_SOUCET_VYSTAVENI = _CISLA_VYSTAVENI - {'obj_cena'}
_SOUCET_NEDODAVKY = set(_CISLA_NEDODAVKY)

# Popis importu per sestava: pole do row_hash, ručně zadané sloupce (re-import je
# zachová a spáruje přes row_hash), datumové sloupce a pevný filtr řádků.
# Filtr = {normalizovaná hlavička v souboru: normalizovaná povolená hodnota};
# u Nedodávek nese list „data" celý sešit včetně dodaných položek, sestavu tvoří
# jen skutečné nedodávky (shodné s listem „Souhrn").
_SESTAVA_IMPORT = {
    'sankce_zamitnute': {
        'nazev': 'Zamítnuté dodávky',
        'hash': ('ico', 'kod_zbozi', 'cislo_objednavky', 'id_pobocky',
                 'datum_pozadovano', 'odmitnuto_mj', 'hodn_sankce'),
        'rucni': ('poznamka',),
    },
    'sankce_vystaveni': {
        'nazev': 'Sankce k vystavení',
        'hash': ('ico', 'kod_zbozi', 'cislo_objednavky', 'id_pobocky', 'hodn_sankce'),
        # odeslano_dod* = razítko e-mailové rozesílky dodavateli — re-import ho musí
        # zachovat, jinak by se sankce po novém importu poslala podruhé.
        'rucni': ('stav', 'stav2', 'sleva', 'poznamka', 'odeslano_dod', 'odeslano_dod_na'),
    },
    'sankce_nedodavky': {
        'nazev': 'Nedodávky dod. k vyjádření',
        'hash': ('ico', 'kod_zbozi', 'cislo_obj', 'pobocka', 'pozadovano',
                 'rozdil_dodano_kc'),
        'rucni': ('vyjadreni', 'vyjadreni_by', 'vyjadreni_at',
                  'vyjadreni_ub', 'vyjadreni_ub_by', 'vyjadreni_ub_at'),
        'datumy': _DATUMY_NEDODAVKY,
        'filtr': {'dcera': 'ne', 'status': 'nedodano', 'stavprijemky': 'prijemka'},
        'kt': _NEDOD_KT_TABULKA,    # + celý list do kontingenční tabulky
    },
}


# =========================================================
# POMOCNÉ FUNKCE
# =========================================================
def _norm(s) -> str:
    """Normalizuje název hlavičky: bez diakritiky, malá písmena, bez mezer."""
    if s is None:
        return ''
    txt = unicodedata.normalize('NFKD', str(s))
    txt = ''.join(c for c in txt if not unicodedata.combining(c))
    return txt.lower().replace(' ', '').strip()


def _f(v):
    """Bezpečný převod na float (None → None)."""
    if v is None or v == '':
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace('\xa0', '').replace(' ', '').replace(',', '.'))
    except (TypeError, ValueError):
        return None


def _s(v) -> str:
    """Bezpečný převod na ořezaný řetězec."""
    if v is None:
        return ''
    return str(v).strip()


def _row_hash(tabulka: str, obdobi: str, casti: list) -> str:
    """Stabilní otisk řádku v rámci období — slouží k párování ručních úprav
    (stav, poznámka, historie) i po opětovném importu téhož období."""
    klic = tabulka + '|' + obdobi + '|' + '|'.join(_s(c) for c in casti)
    return hashlib.md5(klic.encode('utf-8')).hexdigest()


def _parse_obdobi_z_nazvu(nazev: str):
    """Zkusí z názvu souboru vytáhnout období typu „01.05 -15.05.2026".
    Vrací (od_iso, do_iso) nebo (None, None)."""
    if not nazev:
        return None, None
    m = re.search(r'(\d{1,2})\.(\d{1,2})\.?(\d{4})?\s*-\s*(\d{1,2})\.(\d{1,2})\.(\d{4})', nazev)
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    y1 = y1 or y2
    try:
        od = datetime.date(int(y1), int(m1), int(d1)).isoformat()
        do = datetime.date(int(y2), int(m2), int(d2)).isoformat()
        return od, do
    except ValueError:
        return None, None


def _iso_na_cz(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
        return d.strftime('%d.%m.%Y')
    except (ValueError, TypeError):
        return iso or ''


def _obdobi_label(od_iso: str, do_iso: str) -> str:
    return f'{_iso_na_cz(od_iso)} – {_iso_na_cz(do_iso)}'


# ─── Tisk oznámení a podkladu do PDF (server-side: Playwright/Chromium) ────
def _cz_money(n) -> str:
    try:
        return f'{float(n):,.2f}'.replace(',', ' ').replace('.', ',')
    except (TypeError, ValueError):
        return ''


def _cz_num(n) -> str:
    try:
        f = float(n)
    except (TypeError, ValueError):
        return ''
    if f == int(f):
        return f'{int(f):,}'.replace(',', ' ')
    return f'{f:,.2f}'.replace(',', ' ').replace('.', ',')


# Číselník VO poboček (kód střediska → název) pro popisek v podkladu.
# Zdroj: číselník středisek v intranet_vysledky.py (POBOCKY_EXCEL_MAPPING).
# Držíme lokální kopii záměrně — intranet_vysledky je stránkový modul (@ui.page)
# a jeho import sem by tahal vedlejší efekty.
_POBOCKY_NAZVY = {
    '010': 'Pardubice',
    '011': 'Praha',
    '012': 'Jilemnice',
    '013': 'Most',
    '014': 'Liberec',
    '017': 'Horšovský Týn',
    '019': 'Hodonín',
    '020': 'Zlín',
    '026': 'Ostrava',
    '028': 'Brno – Wine Life',
    '032': 'Olomouc',
    '033': 'České Budějovice',
    '034': 'Plzeň',
    '037': 'Nová Role',
}


def _pobocka_kod(v) -> str:
    """Hodnota `id_pobocky` → trojmístný kód střediska ('' když v ní číslo není).
    Snese '10', '010', '010 - Pardubice' i '10.0' (číslo z Excelu)."""
    m = re.search(r'\d+', _s(v))
    return m.group(0).zfill(3) if m else ''


def _pobocka_nazev(v) -> str:
    """Kód střediska → název VO pobočky pro tisk.

    Neznámý kód vrací '' — v podkladu pak zůstane jen holá hodnota z importu.
    POZOR: uložené `id_pobocky` se tímhle NIKDY nepřepisuje, vstupuje do row_hash.
    """
    return _POBOCKY_NAZVY.get(_pobocka_kod(v), '')


def _safe_filename(s: str) -> str:
    s = unicodedata.normalize('NFKD', str(s or ''))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r'[^A-Za-z0-9_\- ]', '', s).strip().replace(' ', '_')
    return s or 'podklad'


_PDF_CSS = """
<style>
  #sankce-print-area * { box-sizing: border-box; }
  .podklad { font-family: Arial, sans-serif; color:#111; width: 190mm; }
  .podklad h1 { font-size: 18px; margin:0 0 2px; }
  .hdr { display:flex; justify-content:space-between; align-items:flex-start;
         border-bottom:2px solid #b91c1c; padding-bottom:8px; margin-bottom:10px; }
  .hdr .meta { font-size:12px; color:#374151; line-height:1.55; text-align:right; }
  .hdr .meta b { color:#111; }
  table.t { width:100%; border-collapse:collapse; font-size:11px; page-break-inside:auto; }
  table.t thead { display:table-header-group; }
  table.t tr { page-break-inside:avoid; break-inside:avoid; }
  table.t th { background:#fee2e2; color:#7f1d1d; border:1px solid #d1d5db; padding:5px 6px; text-align:left; vertical-align:top; }
  table.t td { border:1px solid #e5e7eb; padding:4px 6px; vertical-align:top; }
  table.t td.c { text-align:center; }
  table.t td.r { text-align:right; white-space:nowrap; }
  table.t td.mono { font-family:'Courier New',monospace; }
  table.t td.b { font-weight:bold; }
  table.t td.pob { text-align:center; line-height:1.25; }
  table.t td.pob .pob-kod { font-weight:bold; }
  table.t td.pob .pob-nazev { display:block; font-size:9px; color:#6b7280; }
  table.t tr:nth-child(even) td { background:#fafafa; }
  .total { margin-top:10px; text-align:right; font-size:13px; }
  .total b { font-size:16px; color:#7f1d1d; }
  .pozn { margin-top:18px; font-size:10px; color:#6b7280; }
</style>
"""


_OZNAMENI_CSS = """
<style>
  .oznameni { font-family: Arial, sans-serif; color:#111; width:190mm; font-size:12px; line-height:1.5; }
  .oznameni .ozn-hdr { text-align:center; border-bottom:2px solid #b91c1c; padding-bottom:8px; margin-bottom:16px; }
  .oznameni .ozn-firma { font-size:18px; font-weight:bold; color:#7f1d1d; }
  .oznameni .ozn-sub { font-size:10px; color:#374151; }
  .oznameni .ozn-meta { display:flex; justify-content:space-between; align-items:flex-start; margin-bottom:16px; }
  .oznameni .ozn-lbl { font-size:11px; color:#6b7280; }
  .oznameni .ozn-dod { font-weight:bold; font-size:14px; }
  .oznameni .ozn-ref { text-align:right; line-height:1.7; }
  .oznameni .ozn-vec { font-weight:bold; margin:6px 0 12px; }
  .oznameni p { margin:0 0 9px; text-align:justify; }
  .oznameni .ozn-podpis { margin-top:22px; line-height:1.5; }
  .oznameni .ozn-jmeno { font-weight:bold; }
  .oznameni .ozn-priloha { margin-top:16px; font-size:11px; color:#374151; }
</style>
"""


def _sankce_souhrn(rows: list):
    """Z řádků spočítá (hrubá_sankce, sleva_částka, po_slevě, jednotný_podíl|None).
    `jednotný_podíl` = společný podíl slevy, mají-li ho všechny řádky stejný (jinak None).
    Sleva je podíl (0,05 = 5 %); řádkové částky se nemění, koriguje se jen součet."""
    raw = sum(_f(r.get('hodn_sankce')) or 0 for r in rows)
    sleva_castka = sum((_f(r.get('hodn_sankce')) or 0) * (_f(r.get('sleva')) or 0) for r in rows)
    po_sleve = raw - sleva_castka
    podily = {round(_f(r.get('sleva')) or 0.0, 6) for r in rows}
    jednotny = podily.pop() if len(podily) == 1 else None
    return raw, sleva_castka, po_sleve, jednotny


def _oznameni_pdf_html(rows: list) -> str:
    """První list tisku — „Předběžné oznámení o uplatnění smluvní pokuty" dle šablony.
    Žlutá pole se vyplní z označených řádků: dodavatel, IČO, variabilní symbol
    (rozsah našich čísel), datum (dnes), období dat a celková výše pokuty (po slevě)."""
    dod = (rows[0].get('jmeno_dodavatele') or '').strip()
    ico = (rows[0].get('ico') or '').strip()
    obd = sorted({(r.get('obdobi') or '').strip() for r in rows if r.get('obdobi')})
    obd_txt = ', '.join(obd)
    dnes = datetime.date.today().strftime('%d.%m.%Y')
    raw, sleva_castka, po_sleve, jednotny = _sankce_souhrn(rows)
    # věta o výši pokuty — se slevou ukáže rozpad (smluvní pokuta − sleva = po slevě)
    _uvod = ('Za uvedené prodlení, resp. Nesplnění povinnosti s dodáním zboží, Vám tímto v souladu '
             'se smluvními podmínkami upravujícími naši spolupráci oznamujeme uplatnění smluvní pokuty, ')
    if sleva_castka > 0:
        _sl = f' (sleva {_cz_num(jednotny * 100)} %)' if jednotny else ''
        _vyse = (f'jejíž celková výše za uvedené období po zohlednění slevy{_sl} činí '
                 f'<b>{_cz_money(po_sleve)}</b> Kč (smluvní pokuta {_cz_money(raw)} Kč − sleva '
                 f'{_cz_money(sleva_castka)} Kč). ')
    else:
        _vyse = f'jejíž celková výše za uvedené období činí <b>{_cz_money(raw)}</b> Kč. '
    veta_sankce = _uvod + _vyse + 'Vyčíslení smluvní pokuty u jednotlivých objednávek je uvedeno v přiloženém podkladu.'
    # variabilní symbol = rozsah „našich čísel" označených řádků (min–max)
    cisla = sorted(_s(r.get('nase_cislo')) for r in rows if _s(r.get('nase_cislo')))
    vs = '' if not cisla else (cisla[0] if cisla[0] == cisla[-1] else f'{cisla[0]}–{cisla[-1]}')
    return (
        '<div class="oznameni">'
        '<div class="ozn-hdr">'
        '<div class="ozn-firma">JIP východočeská, a.s.</div>'
        '<div class="ozn-sub">Hradišťská 407, Polabiny, 533 52 Pardubice  ·  IČO: 27464822  ·  DIČ: CZ27464822</div>'
        '<div class="ozn-sub">zapsaná v obchodním rejstříku vedeném Krajským soudem v Hradci Králové, oddíl B, vložka 2413</div>'
        '</div>'
        '<div class="ozn-meta">'
        '<div class="ozn-adr">'
        '<div class="ozn-lbl">Adresát (dodavatel):</div>'
        f'<div class="ozn-dod">{_esc(dod)}</div>'
        f'<div>IČO: <b>{_esc(ico)}</b></div>'
        '</div>'
        '<div class="ozn-ref">'
        f'Naše značka: <b>{_esc(vs)}</b><br>'
        f'V Pardubicích dne {dnes}'
        '</div>'
        '</div>'
        '<div class="ozn-vec">Věc: Předběžné oznámení o uplatnění smluvní pokuty '
        'vyplývající z nedodávek zboží a výzva k vyjádření</div>'
        '<p>Vážení obchodní partneři,</p>'
        f'<p>v rámci kontroly plnění dodavatelských povinností za období <b>{_esc(obd_txt)}</b> '
        'jsme zjistili, že u níže specifikovaných objednávek nebyly Vaše dodavatelské povinnosti '
        'splněny řádně a včas, a to konkrétně došlo k [nedodání objednaného zboží / dodání zboží '
        'po sjednaném termínu dodání / dodání zboží v nižším než objednaném množství ….].</p>'
        '<p>Podrobný přehled dotčených objednávek a vyčíslení smluvní pokuty je uveden v příloze tohoto '
        'oznámení („Podklad ke smluvní pokutě"), který je jeho nedílnou součástí.</p>'
        f'<p>{veta_sankce}</p>'
        '<p>Toto oznámení Vám zasíláme s předstihem, než přistoupíme k fakturaci smluvní pokuty. Máte možnost '
        'se k uvedeným skutečnostem vyjádřit a doložit případné rozhodné okolnosti (zejména že zboží '
        'bylo dodáno v požadovaném termínu a množství, případně z důvodu vyšší moci apod.) ve lhůtě '
        '10 dnů ode dne doručení předběžného oznámení na e-mailovou adresu lenka.novakova@jip-napoje.cz.</p>'
        '<p>Věříme, že se jedná o ojedinělé pochybení a že se nám podaří situaci vyřešit ke '
        'spokojenosti obou stran.</p>'
        '<div class="ozn-podpis">S pozdravem<br>'
        '<span class="ozn-jmeno">Lenka Nováková</span><br>'
        'Vedoucí – správa produktových karet<br>'
        'JIP východočeská, a.s.<br>'
        'e-mail: lenka.novakova@jip-napoje.cz</div>'
        '<div class="ozn-priloha">Příloha: Podklad ke smluvní pokutě – přehled dotčených objednávek</div>'
        '</div>'
    )


def _vystaveni_pdf_html(rows: list) -> str:
    """Sestaví HTML podkladu ke smluvní pokutě za JEDNOHO dodavatele (z označených řádků)."""
    dod = (rows[0].get('jmeno_dodavatele') or '').strip()
    ico = (rows[0].get('ico') or '').strip()
    obd = sorted({(r.get('obdobi') or '').strip() for r in rows if r.get('obdobi')})
    obd_txt = ', '.join(obd)
    dnes = datetime.date.today().strftime('%d.%m.%Y')
    raw, sleva_castka, po_sleve, jednotny = _sankce_souhrn(rows)

    radky = []
    for i, r in enumerate(rows, 1):
        _pob_kod = _s(r.get('id_pobocky'))
        _pob_nazev = _pobocka_nazev(_pob_kod)
        _pob_html = f'<span class="pob-kod">{_esc(_pob_kod)}</span>'
        if _pob_nazev:
            _pob_html += f'<span class="pob-nazev">{_esc(_pob_nazev)}</span>'
        radky.append(
            '<tr>'
            f'<td class="c">{i}</td>'
            f'<td class="mono">{_esc(_s(r.get("kod_zbozi")))}</td>'
            f'<td>{_esc(_s(r.get("nazev_zbozi")))}</td>'
            f'<td class="c">{_esc(_s(r.get("cislo_objednavky")))}</td>'
            f'<td class="pob">{_pob_html}</td>'
            f'<td class="r">{_cz_num(r.get("objednano_mj"))}</td>'
            f'<td class="r">{_cz_num(r.get("dodano_mj"))}</td>'
            f'<td class="r">{_cz_num(r.get("dod_pozde_mj"))}</td>'
            f'<td class="r">{_cz_money(r.get("obj_cena"))}</td>'
            f'<td class="r b">{_cz_money(r.get("hodn_sankce"))}</td>'
            '</tr>'
        )
    return (
        '<div class="podklad">'
        '<div class="hdr">'
        '<div><h1>Podklad ke smluvní pokutě</h1>'
        '<div style="font-size:12px;color:#6b7280">Smluvní pokuta k vystavení dodavateli</div></div>'
        f'<div class="meta">Dodavatel: <b>{_esc(dod)}</b><br>'
        f'IČO: <b>{_esc(ico)}</b><br>'
        f'Období: <b>{_esc(obd_txt)}</b><br>'
        f'Vystaveno: <b>{dnes}</b></div>'
        '</div>'
        '<table class="t"><thead><tr>'
        '<th>#</th><th>Kód zboží</th><th>Název zboží</th><th>Č.obj.</th><th>Pobočka</th>'
        '<th>Obj. MJ</th><th>Dod. MJ</th><th>Dod. pozdě MJ</th><th>Obj.-cena</th><th>Hodn. sml. pokuty</th>'
        '</tr></thead><tbody>' + ''.join(radky) + '</tbody></table>'
        + _vystaveni_total_html(raw, sleva_castka, po_sleve, jednotny)
        + f'<div class="pozn">Počet položek: {len(rows)}. Vygenerováno z firemního portálu JIP.</div>'
        '</div>'
    )


def _vystaveni_total_html(raw, sleva_castka, po_sleve, jednotny) -> str:
    """Součtová část podkladu: bez slevy jen „Celková výše smluvní pokuty", se slevou rozpad
    Smluvní pokuta celkem − Sleva = Celkem po slevě."""
    if sleva_castka and sleva_castka > 0:
        sl_lbl = f'Sleva ({_cz_num(jednotny * 100)} %)' if jednotny else 'Sleva'
        return (
            '<div class="total">'
            f'Smluvní pokuta celkem: {_cz_money(raw)} Kč<br>'
            f'{sl_lbl}: − {_cz_money(sleva_castka)} Kč<br>'
            f'Celkem po slevě: <b>{_cz_money(po_sleve)} Kč</b>'
            '</div>'
        )
    return f'<div class="total">Celková výše smluvní pokuty: <b>{_cz_money(raw)} Kč</b></div>'


_render_lock = None  # globální semafor — serializuje server-side PDF render


def _get_render_lock() -> asyncio.Semaphore:
    """Vrátí globální semafor (max 1 souběžný render). Lazy init, aby modul šel
    importovat i před tím, než je živý event loop."""
    global _render_lock
    if _render_lock is None:
        _render_lock = asyncio.Semaphore(1)
    return _render_lock


_PDF_TMP_DIR = os.path.join(tempfile.gettempdir(), 'jip_sankce_pdf')


def _uklid_stare_pdf(max_age_s: int = 1800):
    """Smaže dočasné PDF/ZIP starší než ~30 min (mohou obsahovat citlivá data)."""
    try:
        now = time.time()
        for f in os.listdir(_PDF_TMP_DIR):
            fp = os.path.join(_PDF_TMP_DIR, f)
            try:
                if os.path.isfile(fp) and now - os.path.getmtime(fp) > max_age_s:
                    os.remove(fp)
            except OSError:
                pass
    except FileNotFoundError:
        pass


async def _smaz_soubor_pozdeji(path: str, delay: int = 300):
    """Po stažení (s rezervou) smaže konkrétní dočasný soubor."""
    try:
        await asyncio.sleep(delay)
        os.remove(path)
    except Exception:
        pass


def _stahni_pres_http(data: bytes, filename: str):
    """Stáhne data do prohlížeče přes HTTP, ne přes WebSocket — obejde WS payload
    limit (engine.io ~1 MB), na který padá ui.download.content u velkých souborů
    („message too large for WebSocket transmission"). Zapíše bajty do dočasného
    souboru, klientovi pošle přes WS jen URL, a soubor po chvíli uklidí."""
    os.makedirs(_PDF_TMP_DIR, exist_ok=True)
    _uklid_stare_pdf()
    tmp_path = os.path.join(_PDF_TMP_DIR, f'{int(time.time() * 1000)}_{filename}')
    with open(tmp_path, 'wb') as fh:
        fh.write(data)
    ui.download.file(tmp_path, filename)   # přes WS jde jen URL, samotná data po HTTP
    try:
        asyncio.create_task(_smaz_soubor_pozdeji(tmp_path))
    except RuntimeError:
        pass  # mimo běžící event loop – uklidí to _uklid_stare_pdf při příštím tisku


# =========================================================
# EXPORT DO XLSX (server-side, openpyxl)
# =========================================================
# Proč ne CSV z AG Gridu: `exportDataAsCsv` prohnal hodnoty valueFormatterem,
# takže do souboru šlo "1 234 567,50" — s NBSP (U+00A0) jako oddělovačem tisíců.
# Excel NBSP nerozpozná → buňka je TEXT, nejde sčítat ani filtrovat jako číslo
# (a projevilo se to zákeřně: čísla pod 1000 prošla, od 1000 výš se rozbila).
# Tady stavíme skutečný .xlsx: čísla zůstávají čísly (zobrazení řeší
# number_format podle locale uživatele), IČO / kódy / čísla objednávek jsou
# explicitně text (nepřijdou o vedoucí nuly), datum je datum. Součtový řádek
# je až pod daty a mimo rozsah autofiltru, takže se neplete mezi data.

_XLSX_FMT = {
    'money': '#,##0.00',
    'num':   '#,##0.###',
    'int':   '#,##0',
    'pct':   '0.00%',
    'text':  '@',
    'date':  'dd.mm.yyyy',
}
_XLSX_CISLA = ('money', 'num', 'int', 'pct')


def _xlsx_format(typ, val) -> str:
    """Formát buňky. U „num" (#,##0.###) Excel vykreslí desetinný oddělovač i u
    celého čísla („2,"), proto celá čísla dostanou formát bez desetin.
    """
    if typ == 'num' and isinstance(val, (int, float)) and float(val).is_integer():
        return _XLSX_FMT['int']
    return _XLSX_FMT.get(typ, 'General')
_DATUM_VZORY = ('%d.%m.%Y', '%Y-%m-%d', '%d.%m.%y', '%d/%m/%Y',
                '%d.%m.%Y %H:%M', '%Y-%m-%d %H:%M:%S')


def _xlsx_hodnota(v, typ):
    """Hodnota z DB → to, co má reálně být v buňce (podle typu sloupce)."""
    if v is None or v == '':
        return None
    if typ in _XLSX_CISLA:
        return _f(v)
    if typ == 'date':
        if isinstance(v, (datetime.datetime, datetime.date)):
            return v
        s = str(v).strip()
        for vzor in _DATUM_VZORY:
            try:
                return datetime.datetime.strptime(s, vzor).date()
            except ValueError:
                continue
        return s      # nerozpoznaný tvar → radši text než rozsypané datum
    return _s(v)


def _xlsx_bytes(cols: list, rows: list, total: dict = None, sheet: str = 'Data') -> bytes:
    """Postaví sešit: zmrazená hlavička s autofiltrem, data, součtový řádek.
    `cols` = [(nadpis, field, typ, šířka)], `total` = dict se součty (nebo None)."""
    return _xlsx_bytes_listy([(sheet, cols, rows, total)])


def _xlsx_bytes_listy(listy: list) -> bytes:
    """Jako `_xlsx_bytes`, jen víc listů: listy = [(název, cols, rows, total)]."""
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    for sheet, cols, rows, total in listy:
        _xlsx_list(wb.create_sheet((sheet or 'Data')[:31]), cols, rows, total)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xlsx_list(ws, cols: list, rows: list, total: dict = None):
    """Naplní jeden list sešitu (viz `_xlsx_bytes`)."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    hlav_font = Font(bold=True, color='FFFFFF', size=11)
    hlav_fill = PatternFill('solid', fgColor='334155')
    hlav_zar = Alignment(horizontal='center', vertical='center', wrap_text=True)
    for ci, (nadpis, _fld, _typ, sirka) in enumerate(cols, start=1):
        c = ws.cell(row=1, column=ci, value=nadpis)
        c.font, c.fill, c.alignment = hlav_font, hlav_fill, hlav_zar
        ws.column_dimensions[get_column_letter(ci)].width = sirka
    ws.row_dimensions[1].height = 28

    sub_font = Font(bold=True)
    sub_fill = PatternFill('solid', fgColor='F5F7FF')  # jemnější než #eef2ff v gridu
    for ri, radek in enumerate(rows, start=2):
        # Mezisoučtové řádky (`_sub`, např. „<IČO> Celkem" v KT) celé tučně
        # a podbarvené.
        sub = bool(radek.get('_sub'))
        for ci, (_nad, field, typ, _w) in enumerate(cols, start=1):
            hod = _xlsx_hodnota(radek.get(field), typ)
            c = ws.cell(row=ri, column=ci, value=hod)
            c.number_format = _xlsx_format(typ, hod)
            if sub:
                c.font, c.fill = sub_font, sub_fill

    posledni = 1 + len(rows)
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(cols))}{posledni}'

    if total:
        # O řádek níž, tedy ZA rozsahem autofiltru — filtrování v Excelu
        # součet neschová a nepočítá ho mezi data.
        tr = posledni + 2
        tucne = Font(bold=True)
        linka = Border(top=Side(style='thin', color='334155'))
        for ci, (_nad, field, typ, _w) in enumerate(cols, start=1):
            hod = _xlsx_hodnota(total.get(field), typ)
            c = ws.cell(row=tr, column=ci, value=hod)
            c.number_format = _xlsx_format(typ, hod)
            c.font, c.border = tucne, linka


async def _export_xlsx(cols: list, rows: list, total, zaklad: str, sheet: str = 'Data'):
    """Sestaví XLSX mimo event loop a pošle ho do prohlížeče přes HTTP."""
    data = await asyncio.to_thread(_xlsx_bytes, cols, rows, total, sheet)
    jmeno = f'{zaklad}_{datetime.datetime.now():%Y-%m-%d_%H%M}.xlsx'
    _stahni_pres_http(data, jmeno)


# ID řádků tak, jak je uživatel právě vidí — po filtrech v hlavičkách sloupců
# a v pořadí podle řazení. Z prohlížeče tahám JEN ID (ne celá data), ať
# nenarazím na limit WS payloadu; kompletní řádky si pak najdu v paměti.
# Pozn.: skládám konkatenací, ne `.format()`/f-stringem — JS tělo obsahuje
# složené závorky a formátovač by na nich spadl.
def _viditelne_ids_js(gid: int) -> str:
    return (
        "const c=getElement(" + str(gid) + ");"
        "const api=c&&(c.api||c.gridApi||(c.grid&&c.grid.api));"
        "if(!api||!api.forEachNodeAfterFilterAndSort)return null;"
        "const out=[];"
        "api.forEachNodeAfterFilterAndSort(function(n){"
        "if(n&&!n.group&&n.data&&n.data.id!=null)out.push(String(n.data.id));});"
        "return out;"
    )


async def _viditelne_ids(g):
    """Vrátí seznam ID v zobrazeném pořadí, nebo None když se to nepovedlo
    (jiná verze AG Gridu, timeout) — volající pak exportuje bez zohlednění
    filtrů v hlavičkách."""
    try:
        ids = await ui.run_javascript(_viditelne_ids_js(g.id), timeout=30)
    except Exception as e:
        print(f'[sankce] Export: nepodařilo se přečíst viditelné řádky: {e!r}')
        return None
    if ids is None:
        print('[sankce] Export: grid API nevrátilo seznam viditelných řádků.')
        return None
    return [str(x) for x in ids if x is not None]


def _serad_dle_ids(rows: list, ids):
    """Seřadí/ořízne řádky podle ID z prohlížeče. `ids=None` → beze změny."""
    if ids is None:
        return rows, False
    podle_id = {str(r.get('id')): r for r in rows}
    return [podle_id[i] for i in ids if i in podle_id], True


# ── Sloupce exportu ──────────────────────────────────────────────────────
# (nadpis, field, typ, šířka) — pořadí i názvy kopírují sestavu na obrazovce;
# typ určuje, jak se hodnota do buňky zapíše a jak se zobrazí.
_EXP_ZAMITNUTE = [
    ('Období',            'obdobi',              'text',  16),
    ('IČO',               'ico',                 'text',  12),
    ('Dodavatel',         'jmeno_dodavatele',    'text',  32),
    ('Kód zboží',         'kod_zbozi',           'text',  14),
    ('Název zboží',       'nazev_zbozi',         'text',  38),
    ('Datum pož.',        'datum_pozadovano',    'date',  13),
    ('Typ adresy',        'typ_adresy',          'text',  13),
    ('K2',                'k2',                  'text',  10),
    ('Č.obj.',            'cislo_objednavky',    'text',  14),
    ('Pobočka',           'id_pobocky',          'text',  11),
    ('Dodavatel (kód)',   'dodavatel',           'text',  14),
    ('Nákupčí',           'nakupci',             'text',  14),
    ('Objedn. MJ',        'objednano_mj',        'num',   12),
    ('Dodáno MJ',         'dodano_mj',           'num',   12),
    ('Odmít. MJ',         'odmitnuto_mj',        'num',   12),
    ('Obj.-cena',         'obj_cena',            'money', 13),
    ('Typ sankce',        'typ_sankce',          'text',  18),
    ('Hodn. sankce',      'hodn_sankce',         'money', 14),
    ('Odmít. Kč celkem',  'odmitnuto_kc_celkem', 'money', 16),
    ('Poznámka',          'poznamka',            'text',  36),
]

_EXP_VYSTAVENI = [
    ('Stav',           'stav_label',       'text',  20),
    ('Aktivita 2',     'stav2_label',      'text',  15),
    ('Období',         'obdobi',           'text',  16),
    ('IČO',            'ico',              'text',  12),
    ('Dodavatel',      'jmeno_dodavatele', 'text',  34),
    ('Kód zboží',      'kod_zbozi',        'text',  14),
    ('Název zboží',    'nazev_zbozi',      'text',  40),
    ('Č.obj.',         'cislo_objednavky', 'text',  14),
    ('Pobočka',        'id_pobocky',       'text',  11),
    ('Objedn. MJ',     'objednano_mj',     'num',   12),
    ('Dodáno MJ',      'dodano_mj',        'num',   12),
    ('Dod. pozdě MJ',  'dod_pozde_mj',     'num',   14),
    ('Obj.-cena',      'obj_cena',         'money', 13),
    ('Hodn. sankce',   'hodn_sankce',      'money', 14),
    ('Nákupčí (pob.)', 'nakupci_pob',      'text',  14),
    ('Sleva na sankci', 'sleva',           'pct',   14),
    ('Poznámka',       'poznamka',         'text',  36),
]

_EXP_NEDODAVKY = [
    ('Období',            'obdobi',           'text',  16),
    ('IČO',               'ico',              'text',  12),
    ('Dodavatel',         'jmeno_dodavatele', 'text',  34),
    ('Dodavatel-popis',   'dodavatel_popis',  'text',  28),
    ('Kód zboží',         'kod_zbozi',        'text',  14),
    ('Název zboží',       'nazev_zbozi',      'text',  40),
    ('KOD 2',             'kod2',             'text',  12),
    ('Č.obj.',            'cislo_obj',        'text',  14),
    ('Č. obj. Unibrands', 'cislo_obj_ub',     'text',  16),
    ('Pobočka',           'pobocka',          'text',  12),
    ('Požadováno',        'pozadovano',       'date',  13),
    ('Dat. založení',     'datum_zalozeni',   'date',  13),
    ('Odmítnuto MJ',      'odmitnuto_mj',     'num',   13),
    ('Rozdíl dodáno Kč',  'rozdil_dodano_kc', 'money', 16),
    ('NAK',               'nak',              'text',  10),
    ('Vyjádření nákupčího', 'vyjadreni',      'text',  46),
]

_EXP_NEDODAVKY_SOUHRN = [
    ('IČO',               'ico',              'text',  13),
    ('Dodavatel',         'jmeno_dodavatele', 'text',  40),
    ('Dodavatel-popis',   'dodavatel_popis',  'text',  28),
    ('NAK',               'nak',              'text',  12),
    ('Položek',           'pocet',            'int',   10),
    ('Odmítnuto MJ',      'odmitnuto_mj',     'num',   13),
    ('Rozdíl dodáno Kč',  'rozdil_dodano_kc', 'money', 16),
    ('Vyjádření nákupčího', 'vyjadreni',      'text',  46),
]

# Kontingenční tabulka = sloupce listu „Souhrn" (grid i export z jednoho místa).
_EXP_NEDOD_KT = [
    ('IČO',                     'ico',              'text',  18),
    ('Jméno',                   'jmeno_dodavatele', 'text',  32),
    ('Dodavatel-popis',         'dodavatel_popis',  'text',  26),
    ('Kód zboží',               'kod_zbozi',        'text',  12),
    ('Název zboží',             'nazev_zbozi',      'text',  40),
    ('KOD 2',                   'kod2',             'text',   9),
    ('Číslo obj.',              'cislo_obj',        'text',  12),
    ('Č. obj. Unibrands',       'cislo_obj_ub',     'text',  16),
    ('Pobočka',                 'pobocka',          'text',  18),
    ('Požadováno',              'pozadovano',       'date',  12),
    ('Dat. Založení z dokladu', 'datum_zalozeni',   'date',  13),
    ('Objednáno MJ',            'objednano_mj',     'num',   13),
    ('Dodáno MJ',               'dodano_mj',        'num',   12),
    ('Rozdíl dodáno MJ',        'rozdil_dodano_mj', 'num',   14),
    ('Rozdíl dodáno Kč',        'rozdil_dodano_kc', 'money', 16),
    ('Odmítnuto MJ',            'odmitnuto_mj',     'num',   13),
    ('Nákupčí',                 'nak',              'text',  10),
    ('Vyjádření nákupčího',     'vyjadreni',        'text',  46),
]

_EXP_SOUHRN = [
    ('IČ',             'ico',              'text',  13),
    ('Dodavatel',      'jmeno_dodavatele', 'text',  40),
    ('Období',         'obdobi',           'text',  16),
    ('Nákupčí (pob.)', 'nakupci_pob',      'text',  16),
    ('Položek',        'pocet',            'int',   10),
    ('Sankce celkem',  'sankce_celkem',    'money', 15),
    ('Sleva',          'sleva_castka',     'money', 14),
    ('Sankce uznaná',  'sankce_uznana',    'money', 15),
    ('Stav',           'stav_label',       'text',  20),
    ('Aktivita 2',     'stav2_label',      'text',  15),
]

_EXP_TIKETY = [
    ('Tiket',         'cislo',            'text',  10),
    ('Stav',          'stav_label',       'text',  20),
    ('Směr',          'typ_label',        'text',  10),
    ('Nákupčí',       'kod_nakupci',      'text',  10),
    ('IČO',           'ico',              'text',  12),
    ('Dodavatel',     'jmeno_dodavatele', 'text',  40),
    ('Období',        'obdobi',           'text',  16),
    ('Položek',       'pocet_radku',      'int',   10),
    ('Zbývá',         'zbyva_radku',      'int',   10),
    ('Sankce celkem', 'castka',           'money', 15),
    ('Předáno dne',   'predano_at_txt',   'text',  17),
    ('Předal',        'predal',           'text',  20),
    ('Poznámka',      'poznamka',         'text',  40),
]


def _slep_dokument(rows: list, jen_podklad: bool = False) -> str:
    """Sestaví kompletní HTML jednoho dokumentu (oznámení + podklad) k renderu.
    `jen_podklad=True` vynechá 1. list (oznámení).
    Vrací string připravený pro Playwright (DOCTYPE, head, body)."""
    oznameni = '' if jen_podklad else (
        _oznameni_pdf_html(rows) + '<div style="page-break-before:always"></div>')
    return (
        '<!DOCTYPE html><html lang="cs"><head><meta charset="utf-8">'
        '<title>Oznámení o smluvní pokutě</title>'
        + _PDF_CSS + _OZNAMENI_CSS
        + '</head><body><div class="sankce-doc">'
        + oznameni
        + _vystaveni_pdf_html(rows)
        + '</div></body></html>'
    )


def _dokumenty_k_tisku(radky: list, jen_podklad: bool = False) -> list:
    """Rozdělí řádky na tiskové dokumenty — jediný zdroj pravdy pro ruční Tisk
    i e-mailovou rozesílku (intranet_sankce_rozesilka).

    Seskupuje po dodavatelích A PODLE SLEVY (klíč = IČO + jméno + podíl slevy),
    aby každé oznámení mělo jednotnou slevu: když dodavatel nemá slevu úplně
    u všech řádků (nebo má různé podíly), rozdělí se do samostatných dokumentů.
    Vrací [(filename, html, rows)] s bezpečnými a unikátními názvy souborů."""
    by_dod = OrderedDict()
    for r in radky:
        sl = round(_f(r.get('sleva')) or 0.0, 6)
        klic = ((r.get('ico') or '').strip(),
                (r.get('jmeno_dodavatele') or '').strip(),
                sl)
        by_dod.setdefault(klic, []).append(r)

    pouzite = set()
    out = []
    for (_ico, dod, sl), rows in by_dod.items():
        nazev = dod or 'dodavatel'
        base_txt = ('Podklad_sankce_' if jen_podklad
                    else 'Oznameni_o_smluvni_pokute_') + nazev
        if sl and sl > 0:
            pct = _cz_num(sl * 100).replace(',', '_').replace(' ', '')
            base_txt += f'_sleva_{pct}pct'
        base = _safe_filename(base_txt)
        fname = base + '.pdf'
        # ošetři duplicitní názvy (stejné safe-jméno)
        k = 2
        while fname in pouzite:
            fname = f'{base}_{k}.pdf'; k += 1
        pouzite.add(fname)
        out.append((fname, _slep_dokument(rows, jen_podklad), rows))
    return out


async def _render_pdf_bytes_batch(html_list: list, status_cb=None,
                                  on_wait=None, on_start=None) -> list:
    """Vyrenderuje seznam (filename, html) přes Playwright/Chromium do PDF.
    V jeden okamžik renderuje JEN JEDEN tisk (modulový semafor) — jinak by tři
    souběžní uživatelé spustili tři Chromia naráz a sežrali serveru paměť.
    Další volání čekají ve frontě (event loop běží dál, portál nezamrzne).

    Callbacky pro UX:
      * on_wait()              — voláno, když se musí čekat ve frontě
      * on_start()             — voláno hned po získání semaforu (start renderu)
      * status_cb(i,total,fn)  — voláno před každým dokumentem v dávce

    Vrací list (filename, pdf_bytes). Vyhazuje RuntimeError s instrukcí, když
    Playwright/Chromium nejsou nainstalované."""
    try:
        from playwright.async_api import async_playwright  # noqa
    except ImportError as e:
        raise RuntimeError(
            'Knihovna Playwright není nainstalovaná na serveru.\n'
            'Doinstalujte:\n'
            '  pip install playwright\n'
            '  playwright install chromium\n'
            '  (Linux: sudo playwright install-deps chromium)\n'
            f'Detail: {e}'
        )

    sem = _get_render_lock()
    # Pokud je semafor obsazený, dej UI vědět, že čekáme ve frontě
    if sem.locked() and on_wait:
        try:
            on_wait()
        except Exception:
            pass

    async with sem:
        if on_start:
            try:
                on_start()
            except Exception:
                pass
        out = []
        async with async_playwright() as p:
            try:
                browser = await p.chromium.launch()
            except Exception as e:
                raise RuntimeError(
                    f'Nepodařilo se spustit Chromium: {e}\n'
                    'Patrně chybí stažený prohlížeč; spusťte na serveru:\n'
                    '  playwright install chromium\n'
                    '  (Linux: sudo playwright install-deps chromium)'
                )
            try:
                for i, (fname, html) in enumerate(html_list, 1):
                    if status_cb:
                        try:
                            status_cb(i, len(html_list), fname)
                        except Exception:
                            pass
                    page = await browser.new_page()
                    try:
                        await page.set_content(html, wait_until='load')
                        pdf = await page.pdf(
                            format='A4',
                            margin={'top': '10mm', 'right': '10mm',
                                    'bottom': '10mm', 'left': '10mm'},
                            print_background=True,
                        )
                        out.append((fname, pdf))
                    finally:
                        await page.close()
            finally:
                await browser.close()
        return out


# JS formátovače / renderery (drží se zvyklostí modulu Výsledky)
_MONEY_FMT = (
    "function(p){"
    "if(p.value===null||p.value===undefined||p.value==='')return '';"
    "var n=parseFloat(p.value);if(isNaN(n))return '';"
    "return new Intl.NumberFormat('cs-CZ',{minimumFractionDigits:2,maximumFractionDigits:2}).format(n);"
    "}"
)
_NUM_FMT = (
    "function(p){"
    "if(p.value===null||p.value===undefined||p.value==='')return '';"
    "var n=parseFloat(p.value);if(isNaN(n))return p.value;"
    "return new Intl.NumberFormat('cs-CZ',{minimumFractionDigits:Number.isInteger(n)?0:2,maximumFractionDigits:2}).format(n);"
    "}"
)
_EYE_RENDERER = (
    "function(p){"
    "if(p.node&&p.node.rowPinned)return '';"
    "return '<span title=\"Historie změn řádku\" style=\"cursor:pointer;font-size:15px;opacity:.65\">👁️</span>';"
    "}"
)
# ── Barvy stavů ────────────────────────────────────────────────────────────
# Jediný zdroj pravdy: label → (bg buňky, barva textu, bg celého řádku).
# Buňka stavu je sytější, celý řádek jemný tint téže barvy (ať jde text číst).
_PALETA = {
    # stavy řádku dat
    'Nová data':           ('#ffe4e6', '#9f1239', '#fff1f2'),   # světle červená
    'Nevyfakturovat':      ('#fecaca', '#991b1b', '#fee2e2'),   # červená
    'Rozpracováno':        ('#ffedd5', '#9a3412', '#fff7ed'),   # oranžová
    'Nákup':               ('#fef08a', '#854d0e', '#fefce8'),   # žlutá
    'Provoz':              ('#ddd6fe', '#5b21b6', '#f5f3ff'),   # fialová
    'Fakturovat':          ('#dbeafe', '#1e40af', '#eff6ff'),   # modrá
    'Odevzdáno účtárně':   ('#dcfce7', '#166534', '#f0fdf4'),   # zelená
    # stavy tiketu
    'U nákupčího':         ('#fef08a', '#854d0e', '#fefce8'),
    'U provozu':           ('#ddd6fe', '#5b21b6', '#f5f3ff'),
    'Částečně rozhodnuto': ('#ccfbf1', '#115e59', '#f0fdfa'),
    'K fakturaci':         ('#dbeafe', '#1e40af', '#eff6ff'),
    'Storno – ke kontrole':('#fecaca', '#991b1b', '#fef2f2'),
    'Nevyfakturováno':     ('#fecaca', '#991b1b', '#fee2e2'),
    'Stornováno':          ('#fecaca', '#991b1b', '#fee2e2'),
    'Abnormalita – ke kontrole': ('#fed7aa', '#9a3412', '#fff7ed'),
    'Abnormalita':         ('#e2e8f0', '#475569', '#f8fafc'),   # světle šedá
    'Předáno na provoz':   ('#fae8ff', '#86198f', '#fdf4ff'),   # archiv – purpurová
    'Předáno na nákup':    ('#fae8ff', '#86198f', '#fdf4ff'),
    'Uzavřeno':            ('#dcfce7', '#166534', '#f0fdf4'),
    # rozhodnutí v tiketu
    'Stornovat':           ('#fecaca', '#991b1b', '#fee2e2'),
    'Na provoz':           ('#ddd6fe', '#5b21b6', '#f5f3ff'),
    'Na nákup':            ('#fef08a', '#854d0e', '#fefce8'),
}
_CELL_MAP = json.dumps({k: {'backgroundColor': v[0], 'color': v[1], 'fontWeight': '600'}
                        for k, v in _PALETA.items()}, ensure_ascii=False)
_ROW_MAP = json.dumps({k: v[2] for k, v in _PALETA.items()}, ensure_ascii=False)
_PINNED_JS = ("{fontWeight:'700',backgroundColor:'#f1f5f9',"
              "borderTop:'2px solid #cbd5e1'}")


def _cell_style(*labels) -> str:
    """cellStyle: obarví buňku podle své hodnoty (jen pro vyjmenované labely)."""
    povol = json.dumps(list(labels), ensure_ascii=False)
    return ("function(p){var M=%s;var OK=%s;var v=p.value;"
            "if(OK.indexOf(v)<0)return null;return M[v]||null;}" % (_CELL_MAP, povol))


def _row_style(*fields) -> str:
    """getRowStyle: obarví CELÝ řádek podle prvního vyplněného pole (pořadí = priorita)."""
    f = json.dumps(list(fields), ensure_ascii=False)
    return ("function(p){if(p.node&&p.node.rowPinned)return %s;"
            "var M=%s;var F=%s;var d=p.data||{};"
            "for(var i=0;i<F.length;i++){var c=M[d[F[i]]];if(c)return{backgroundColor:c};}"
            "return null;}" % (_PINNED_JS, _ROW_MAP, f))


_STAV_LABELS = ('Nová data', 'Nevyfakturovat', 'Rozpracováno', 'Nákup', 'Provoz',
                'Fakturovat', 'Odevzdáno účtárně')
_STAV_STYLE = _cell_style(*_STAV_LABELS)
_ROW_STYLE_STAV = _row_style('stav_label')
_STAV2_STYLE = (
    "function(p){"
    "var v=p.value;"
    "if(v==='V procesu')return{backgroundColor:'#fef9c3',color:'#854d0e',fontWeight:'600'};"
    "if(v==='Uzavřeno')return{backgroundColor:'#dcfce7',color:'#166534',fontWeight:'600'};"
    "return null;}"
)
_GRID_STYLE = 'height: calc(100vh - 360px); min-height: 420px'
_AUTOSIZE_FIT = (
    "function(p){var api=p.api;if(!api||!api.autoSizeAllColumns||!api.sizeColumnsToFit)return;"
    "requestAnimationFrame(function(){api.autoSizeAllColumns();"
    "var cols=api.getColumns?api.getColumns():null;if(!cols)return;"
    "var lim=cols.filter(function(c){return c.isVisible();})"
    ".map(function(c){return{key:c.getColId(),minWidth:Math.ceil(c.getActualWidth())};});"
    "api.sizeColumnsToFit({columnLimits:lim});});}"
)
_PINNED_TOTAL_STYLE = (
    "function(p){"
    "if(p.node&&p.node.rowPinned==='bottom')"
    "return{fontWeight:'700',backgroundColor:'#f1f5f9',borderTop:'2px solid #cbd5e1'};"
    "return null;}"
)


def _grid_bez_prestavby(g):
    """NiceGUI při každé změně `options` i při skrytí/zobrazení gridu volá v prohlížeči
    update_grid(), který grid zahodí a postaví znovu — zmizí filtry v hlavičkách,
    řazení i posun. Takový grid se po prvním vykreslení už nepřestavuje; nová data
    se mu posílají přes `_nastav_grid`."""
    g._update_method = None
    return g


# Schránka v gridech (AG Grid Community clipboard nemá): buňky jde označit myší
# (enableCellTextSelection), Ctrl+C na zaměřené buňce zkopíruje její hodnotu a
# Ctrl+V vloží text do zaměřené buňky — nebo do všech označených řádků.
_GRID_KOPIE_OPTS = {'enableCellTextSelection': True, 'ensureDomOrder': True}
_GRID_KOPIE_CLASS = 'sankce-kopie'


def _kopirovani_bunek_skript() -> None:
    """Delegované posluchače na stránku pro gridy s třídou `sankce-kopie`.

    Ctrl+C: zkopíruje hodnotu zaměřené buňky (označený text má přednost, editor
    se neruší). Zápis přes textarea+execCommand — navigator.clipboard na http
    (intranet bez TLS) nefunguje (viz Lupa).

    Ctrl+V (event `paste`, ten schránku přečte i na http): na zaměřené buňce
    upravitelného sloupce. Jeden text → zaměřený řádek, nebo všechny označené
    řádky, je-li zaměřený mezi nimi (Shift/Ctrl+klik). Výřez z Excelu (HTML
    tabulka) → hodnoty po sobě jdoucím řádkům od zaměřeného dolů. Grid pak
    dostane event 'vlozeni' {pole, polozky: [{id, text, kontrola}], mimo};
    zápis i kontrolu práv dělá server. `kontrola` = klíčová pole řádku, aby
    server poznal, že se tabulka mezitím nepřenačetla."""
    ui.run_javascript(r'''
    (function () {
      if (window.__sankceSchranka) return;
      window.__sankceSchranka = true;
      const KLICE = __KLICE__;
      const hlaska = (zprava) => {
        const d = document.createElement('div');
        d.textContent = zprava;
        d.style.cssText = 'position:fixed;left:50%;bottom:32px;transform:translateX(-50%);'
          + 'background:#1e293b;color:#fff;padding:6px 14px;border-radius:6px;'
          + 'font-size:13px;z-index:9999;pointer-events:none;';
        document.body.appendChild(d);
        setTimeout(() => d.remove(), 2000);
      };
      const zkrat = (t) => (t.length > 60 ? t.slice(0, 60) + '…' : t);
      // Zaměřený prvek, pokud to není pole/editor (tam funguje nativní schránka).
      const mimoEditor = () => {
        const a = document.activeElement;
        if (!a || !a.closest || a.matches('input, textarea, [contenteditable="true"]')) return null;
        return a;
      };
      document.addEventListener('keydown', (ev) => {
        if (!(ev.ctrlKey || ev.metaKey) || ev.altKey || ev.shiftKey) return;
        if (ev.code !== 'KeyC' && (ev.key || '').toLowerCase() !== 'c') return;
        const sel = window.getSelection && window.getSelection();
        if (sel && !sel.isCollapsed && String(sel).trim()) return;
        const a = mimoEditor();
        const bunka = a && a.closest('.sankce-kopie .ag-cell');
        if (!bunka) return;
        const txt = (bunka.innerText || '').trim();
        if (!txt) return;
        ev.preventDefault();
        let ok = false;
        const onCopy = (e) => {
          e.clipboardData.setData('text/plain', txt);
          e.preventDefault(); ok = true;
        };
        try {
          const ta = document.createElement('textarea');
          ta.value = txt;
          ta.style.position = 'fixed'; ta.style.top = '0'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.focus(); ta.select();
          document.addEventListener('copy', onCopy, true);
          document.execCommand('copy');
          document.removeEventListener('copy', onCopy, true);
          ta.remove();
        } catch (_) {
          document.removeEventListener('copy', onCopy, true);
        }
        if (!ok && navigator.clipboard) {
          try { navigator.clipboard.writeText(txt); ok = true; } catch (e) {}
        }
        bunka.focus({preventScroll: true});   // šipky dál chodí po gridu
        hlaska(ok ? 'Zkopírováno: ' + zkrat(txt) : 'Kopie selhala — označte text myší a Ctrl+C');
      }, true);
      document.addEventListener('paste', (ev) => {
        const a = mimoEditor();
        const koren = a && a.closest('.sankce-kopie');
        if (!koren || !a.closest('.ag-cell')) return;
        const komp = getElement(koren);
        const api = komp && komp.api;
        if (!api || api.getEditingCells().length) return;
        const fc = api.getFocusedCell();
        const uzel = (fc && !fc.rowPinned) ? api.getDisplayedRowAtIndex(fc.rowIndex) : null;
        if (!uzel) return;
        ev.preventDefault();
        const sl = fc.column;
        if (!sl.isCellEditable(uzel)) {
          hlaska('Vkládat jde jen do sloupce Vyjádření u řádků, do kterých smíte psát.');
          return;
        }
        const cd = ev.clipboardData;
        const txt = (cd && cd.getData('text/plain')) || '';
        const zExcelu = /<table/i.test((cd && cd.getData('text/html')) || '');
        const radky = zExcelu
          ? txt.replace(/\r/g, '').replace(/\n+$/, '').split('\n').map((r) => r.split('\t')[0].trim())
          : [txt.trim()];
        if (radky.length === 1 && !radky[0]) { hlaska('Schránka je prázdná.'); return; }
        const polozky = [];
        let mimo = 0;
        const pridej = (n, t) => {
          if (n && !n.rowPinned && n.data && sl.isCellEditable(n)) {
            const k = {};
            KLICE.forEach((p) => { if (p in n.data) k[p] = n.data[p]; });
            polozky.push({id: n.data.id, text: t, kontrola: k});
          } else {
            mimo++;
          }
        };
        if (radky.length > 1) {
          radky.forEach((t, i) => pridej(api.getDisplayedRowAtIndex(fc.rowIndex + i), t));
        } else {
          const oz = api.getSelectedNodes().filter((n) => n.rowIndex != null && !n.rowPinned);
          const cile = (oz.length > 1 && oz.includes(uzel)) ? oz : [uzel];
          cile.sort((x, y) => x.rowIndex - y.rowIndex).forEach((n) => pridej(n, radky[0]));
        }
        if (!polozky.length) { hlaska('Do těchto řádků nemůžete psát.'); return; }
        komp.$emit('vlozeni', {pole: sl.getColId(), polozky: polozky, mimo: mimo});
      }, true);
    })();
    '''.replace('__KLICE__', json.dumps(list(_KT_RADKY))))


def _nastav_grid(g, **volby) -> None:
    """Pošle volby běžícímu gridu (setGridOption — filtry zůstanou) a potichu je
    zapíše i do `g.options`, ať server drží aktuální stav."""
    with g._props.suspend_updates():
        g.options.update(volby)
    for klic, hodnota in volby.items():
        g.run_grid_method('setGridOption', klic, hodnota)

# Indikátor diskuze (chat) k řádku: ikona 💬 + odznáček s počtem zpráv.
# Nepřečtené „svítí" červeně, přečtené jsou šedé, prázdné vlákno je decentní.
_CHAT_RENDERER = (
    "function(p){"
    "if(p.node&&p.node.rowPinned)return '';"
    "var d=p.data||{};var n=d._chat_pocet||0;var u=!!d._chat_unread;"
    "var wrap='position:relative;display:inline-block;cursor:pointer;font-size:15px;'+(u?'':'opacity:.55;');"
    "var s='<span title=\"Diskuze k případu\" style=\"'+wrap+'\">💬';"
    "if(n>0){var bg=u?'#dc2626':'#94a3b8';"
    "s+='<span style=\"position:absolute;top:-7px;right:-10px;background:'+bg+';color:#fff;"
    "font-size:9px;font-weight:700;line-height:14px;min-width:15px;height:15px;padding:0 3px;"
    "border-radius:8px;text-align:center;box-shadow:0 0 0 2px #fff;\">'+n+'</span>';}"
    "s+='</span>';return s;}"
)
# Stabilní id řádku (DB id) — nutné pro cílené applyTransaction při živém pollingu chatu.
_GET_ROW_ID = "function(p){var d=p.data||{};return ''+(d.id!=null?d.id:(d.row_hash||''));}"


def _make_filter_recalc_js(soucet_cols, sleva_col: str = None) -> str:
    """JS callback pro `:onFilterChanged` v AG Gridu — přepočte připnutý
    součtový řádek („CELKEM") dole podle aktuálně viditelných (filtrovaných)
    řádků. Pure-client, žádný round-trip do Pythonu — reaguje i na floating
    filtry v hlavičkách sloupců (lupa), které Python nevidí. Volá se i ručně
    přes `api.onFilterChanged()` po změně dat / stavu řádku.

    Když je zadán `sleva_col`, „Hodn. sankce" v součtu se sníží o slevu daného
    řádku: Σ hodn_sankce*(1 − sleva). Ceny v jednotlivých řádcích zůstávají beze
    změny — korekce je jen v součtovém řádku."""
    cols_json = json.dumps(sorted(soucet_cols))
    sleva_json = json.dumps(sleva_col) if sleva_col else 'null'
    return (
        "function(p){"
        "var api=p.api;if(!api||!api.forEachNodeAfterFilter)return;"
        f"var COLS={cols_json};var SLEVA={sleva_json};"
        "var tot={};COLS.forEach(function(k){tot[k]=0;});"
        "var cnt=0;var hsDisc=0;"
        "api.forEachNodeAfterFilter(function(n){"
        "if(n.rowPinned)return;"
        "cnt++;var d=n.data||{};"
        "COLS.forEach(function(k){"
        "var v=parseFloat(d[k]);"
        "if(!isNaN(v))tot[k]+=v;"
        "});"
        "if(SLEVA){var hs=parseFloat(d['hodn_sankce']);if(isNaN(hs))hs=0;"
        "var sl=parseFloat(d[SLEVA]);if(isNaN(sl))sl=0;"
        "hsDisc+=hs*(1-sl);}"
        "});"
        "if(SLEVA){tot['hodn_sankce']=hsDisc;}"
        "tot['obdobi']='CELKEM';"
        "tot['jmeno_dodavatele']=cnt+' pol.';"
        "api.setGridOption('pinnedBottomRowData',[tot]);"
        "}"
    )


# Formátovač slevy: podíl (0,05) zobraz i jako procenta („0,05 = 5 %"); na
# součtovém řádku prázdné (sleva se promítá do „Hodn. sankce").
_SLEVA_FMT = (
    "function(p){"
    "if(p.node&&p.node.rowPinned)return '';"
    "if(p.value===null||p.value===undefined||p.value==='')return '';"
    "var n=parseFloat(p.value);if(isNaN(n)||n===0)return '';"
    "var pod=new Intl.NumberFormat('cs-CZ',{minimumFractionDigits:0,maximumFractionDigits:4}).format(n);"
    "var pct=new Intl.NumberFormat('cs-CZ',{minimumFractionDigits:0,maximumFractionDigits:2}).format(n*100);"
    "return pod+' ('+pct+' %)';"
    "}"
)


# Předgenerované callbacky per sestava — set sčítaných sloupců se v běhu nemění.
_FILTER_RECALC_ZAMITNUTE = _make_filter_recalc_js(_SOUCET_ZAMITNUTE)
_FILTER_RECALC_VYSTAVENI = _make_filter_recalc_js(_SOUCET_VYSTAVENI, sleva_col='sleva')
_FILTER_RECALC_NEDODAVKY = _make_filter_recalc_js(_SOUCET_NEDODAVKY)


# ── Souhrnný pohled po dodavatelích (agregace nad stejnými daty) ──
# Když má dodavatel v podkladových řádcích víc různých stavů, nezobrazí se
# žádný konkrétní — buňka ukáže „různé". Přepsáním se stav nastaví na VŠECHNY
# jeho (aktuálně filtrované) řádky najednou.
_MIX_LABEL = '— různé —'


def _mix_style(base_js: str) -> str:
    """Obalí existující cellStyle callback o vzhled pro smíšenou hodnotu."""
    return ("function(p){if(p.value===%s)return{backgroundColor:'#f1f5f9',"
            "color:'#64748b',fontStyle:'italic'};return (%s)(p);}"
            % (json.dumps(_MIX_LABEL), base_js))


_SOUHRN_STAV_STYLE = _mix_style(_STAV_STYLE)
_SOUHRN_STAV2_STYLE = _mix_style(_STAV2_STYLE)
_FILTER_RECALC_SOUHRN = (
    "function(p){"
    "var api=p.api;if(!api||!api.forEachNodeAfterFilter)return;"
    "var COLS=['pocet','sankce_celkem','sleva_castka','sankce_uznana'];"
    "var tot={};COLS.forEach(function(k){tot[k]=0;});var cnt=0;"
    "api.forEachNodeAfterFilter(function(n){"
    "if(n.rowPinned)return;cnt++;var d=n.data||{};"
    "COLS.forEach(function(k){var v=parseFloat(d[k]);if(!isNaN(v))tot[k]+=v;});"
    "});"
    "tot['ico']='CELKEM';"
    "tot['jmeno_dodavatele']=cnt+' dod.';"
    "api.setGridOption('pinnedBottomRowData',[tot]);"
    "}"
)
_FILTER_RECALC_NEDOD_SOUHRN = (
    "function(p){"
    "var api=p.api;if(!api||!api.forEachNodeAfterFilter)return;"
    "var COLS=['pocet','odmitnuto_mj','rozdil_dodano_kc'];"
    "var tot={};COLS.forEach(function(k){tot[k]=0;});var cnt=0;"
    "api.forEachNodeAfterFilter(function(n){"
    "if(n.rowPinned)return;cnt++;var d=n.data||{};"
    "COLS.forEach(function(k){var v=parseFloat(d[k]);if(!isNaN(v))tot[k]+=v;});"
    "});"
    "tot['ico']='CELKEM';"
    "tot['jmeno_dodavatele']=cnt+' dod.';"
    "api.setGridOption('pinnedBottomRowData',[tot]);"
    "}"
)


# =========================================================
# INICIALIZACE DATABÁZE
# =========================================================
# Schéma + migrace jen jednou za běh procesu (dřív ~27 dotazů vč. information_schema
# při každém otevření Sankcí). Dočíslování po obnově zálohy řeší _obnov_zalohu.
_SANKCE_DB_INIT_HOTOVO = False


def inicializace_sankce_db():
    global _SANKCE_DB_INIT_HOTOVO
    if _SANKCE_DB_INIT_HOTOVO:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_zamitnute (
                id INT AUTO_INCREMENT PRIMARY KEY,
                obdobi VARCHAR(60),
                obdobi_od DATE, obdobi_do DATE,
                row_hash VARCHAR(40),
                nase_cislo VARCHAR(20),
                ico VARCHAR(30), jmeno_dodavatele VARCHAR(255),
                kod_zbozi VARCHAR(40), nazev_zbozi VARCHAR(255),
                datum_pozadovano VARCHAR(30), typ_adresy VARCHAR(60), k2 VARCHAR(40),
                cislo_objednavky VARCHAR(40), id_pobocky VARCHAR(20),
                dodavatel VARCHAR(60), nakupci VARCHAR(120),
                objednano_mj DOUBLE, dodano_mj DOUBLE, odmitnuto_mj DOUBLE,
                obj_cena DOUBLE, typ_sankce VARCHAR(60),
                hodn_sankce DOUBLE, odmitnuto_kc_celkem DOUBLE,
                poznamka TEXT,
                import_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                imported_by VARCHAR(255),
                INDEX idx_obdobi (obdobi), INDEX idx_hash (row_hash)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_vystaveni (
                id INT AUTO_INCREMENT PRIMARY KEY,
                obdobi VARCHAR(60),
                obdobi_od DATE, obdobi_do DATE,
                row_hash VARCHAR(40),
                nase_cislo VARCHAR(20),
                ico VARCHAR(30), jmeno_dodavatele VARCHAR(255),
                kod_zbozi VARCHAR(40), nazev_zbozi VARCHAR(255),
                cislo_objednavky VARCHAR(40), id_pobocky VARCHAR(20),
                objednano_mj DOUBLE, dodano_mj DOUBLE, dod_pozde_mj DOUBLE,
                obj_cena DOUBLE, hodn_sankce DOUBLE,
                nakupci_pob VARCHAR(120),
                stav VARCHAR(20) DEFAULT 'nevyfakturovano',
                stav2 VARCHAR(20) DEFAULT 'v_procesu',
                sleva DOUBLE DEFAULT NULL,
                poznamka TEXT,
                import_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                imported_by VARCHAR(255),
                INDEX idx_obdobi (obdobi), INDEX idx_hash (row_hash)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_audit (
                id INT AUTO_INCREMENT PRIMARY KEY,
                tabulka VARCHAR(20),
                row_hash VARCHAR(40),
                radek_id INT,
                pole VARCHAR(30),
                stara_hodnota TEXT, nova_hodnota TEXT,
                user_id INT, jmeno VARCHAR(255),
                kdy DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_audit (tabulka, row_hash)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Diskuze (chat) k jednotlivým případům — klíč (tabulka, row_hash) jako audit,
        # takže vlákno přežije re-import stejného období.
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_chat (
                id INT AUTO_INCREMENT PRIMARY KEY,
                tabulka VARCHAR(20),
                row_hash VARCHAR(40),
                user_id INT, jmeno VARCHAR(255),
                zprava TEXT,
                kdy DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_chat (tabulka, row_hash)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Stav přečtení vlákna per uživatel (pro „svítící" upozornění na nové zprávy).
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_chat_precteno (
                tabulka VARCHAR(20),
                row_hash VARCHAR(40),
                user_id INT,
                precteno_id INT DEFAULT 0,
                PRIMARY KEY (tabulka, row_hash, user_id)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Nedodávky dod. k vyjádření — důvod nevykrytí dodavatelem.
        # Data z jiného sešitu (.xlsb, list „data"), profiltrovaná na skutečné
        # nedodávky; jediná ručně psaná hodnota je vyjádření nákupčího.
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_nedodavky (
                id INT AUTO_INCREMENT PRIMARY KEY,
                obdobi VARCHAR(60),
                obdobi_od DATE, obdobi_do DATE,
                row_hash VARCHAR(40),
                nase_cislo VARCHAR(20),
                ico VARCHAR(30),
                jmeno_dodavatele VARCHAR(255),
                dodavatel_popis VARCHAR(255),
                kod_zbozi VARCHAR(40),
                nazev_zbozi VARCHAR(255),
                kod2 VARCHAR(40),
                cislo_obj VARCHAR(40),
                cislo_obj_ub VARCHAR(40),
                pobocka VARCHAR(60),
                pozadovano DATE,
                datum_zalozeni DATE,
                rozdil_dodano_kc DOUBLE,
                odmitnuto_mj DOUBLE,
                nak VARCHAR(20),
                vyjadreni TEXT,
                vyjadreni_by VARCHAR(255),
                vyjadreni_at DATETIME DEFAULT NULL,
                vyjadreni_ub TEXT,
                vyjadreni_ub_by VARCHAR(255),
                vyjadreni_ub_at DATETIME DEFAULT NULL,
                import_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                imported_by VARCHAR(255),
                INDEX idx_obdobi (obdobi), INDEX idx_hash (row_hash),
                INDEX idx_nak (nak)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Kontingenční tabulka Nedodávek — celý list „data" (bez pevného filtru),
        # jen pro čtení; každý import období ji pro to období přepíše.
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_NEDOD_KT_TABULKA} (
                id INT AUTO_INCREMENT PRIMARY KEY,
                obdobi VARCHAR(60),
                ico VARCHAR(30),
                jmeno_dodavatele VARCHAR(255),
                dodavatel_popis VARCHAR(255),
                kod_zbozi VARCHAR(40),
                nazev_zbozi VARCHAR(255),
                kod2 VARCHAR(40),
                cislo_obj VARCHAR(40),
                cislo_obj_ub VARCHAR(40),
                pobocka VARCHAR(60),
                pozadovano DATE,
                datum_zalozeni DATE,
                objednano_mj DOUBLE,
                dodano_mj DOUBLE,
                rozdil_dodano_kc DOUBLE,
                odmitnuto_mj DOUBLE,
                nak VARCHAR(20),
                dcera VARCHAR(20),
                status VARCHAR(60),
                stav_prijemky VARCHAR(60),
                odmitnuto VARCHAR(20),
                row_hash VARCHAR(40) NULL,
                INDEX idx_obdobi (obdobi)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Migrace: row_hash = otisk řádku sestavy Nedodávek ze STEJNÉHO řádku listu
        # (vazba vyjádření; NULL = řádek mimo sestavu). Stará kopie bez vazby nejde
        # spárovat jistě → smazat, import období ji vytvoří znovu.
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
                    "AND COLUMN_NAME='row_hash'", (_NEDOD_KT_TABULKA,))
        if cur.fetchone()[0] == 0:
            cur.execute(f'DELETE FROM {_NEDOD_KT_TABULKA}')
            cur.execute(f'ALTER TABLE {_NEDOD_KT_TABULKA} ADD COLUMN row_hash VARCHAR(40) NULL')
        # Zálohy / body obnovení sestav — celá tabulka jako JSON snímek.
        # Druh 'auto' (pravidelná) / 'rucni' (ruční bod obnovy); sloupec `tabulka`
        # říká, ke které sestavě snímek patří.
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {_ZALOHA_TABLE} (
                id INT AUTO_INCREMENT PRIMARY KEY,
                tabulka VARCHAR(30) NOT NULL DEFAULT 'sankce_vystaveni',
                typ VARCHAR(20) NOT NULL,
                vytvoreno DATETIME DEFAULT CURRENT_TIMESTAMP,
                vytvoril VARCHAR(255),
                pocet_radku INT DEFAULT 0,
                data LONGTEXT,
                INDEX idx_typ (typ), INDEX idx_vytvoreno (vytvoreno),
                INDEX idx_zal_tab (tabulka)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Tikety: předání skupiny řádků „Sankce k vystavení" nákupčímu / provozu.
        # Klíč skupiny = dodavatel (IČO) + kód nákupčího; provozní tiket je per dodavatel.
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_tikety (
                id INT AUTO_INCREMENT PRIMARY KEY,
                typ VARCHAR(10) NOT NULL,
                stav VARCHAR(20) NOT NULL,
                kod_nakupci VARCHAR(20),
                ico VARCHAR(30),
                jmeno_dodavatele VARCHAR(255),
                obdobi VARCHAR(120),
                poznamka TEXT,
                predal VARCHAR(255),
                predano_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                zmeneno DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                zdroj_tiket INT DEFAULT NULL,
                INDEX idx_tiket_stav (stav), INDEX idx_tiket_kod (kod_nakupci)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Položky tiketu = odkaz na řádky sankce_vystaveni + rozhodnutí řešitele.
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sankce_tiket_radky (
                id INT AUTO_INCREMENT PRIMARY KEY,
                tiket_id INT NOT NULL,
                radek_id INT,
                row_hash VARCHAR(40),
                rozhodnuti VARCHAR(20) DEFAULT NULL,
                INDEX idx_tr_hash (row_hash),
                UNIQUE KEY uniq_tr (tiket_id, radek_id)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # Migrace: doplň sloupec „naše pořadové číslo" do starších tabulek + dočísluj.
        for _t in ('sankce_zamitnute', 'sankce_vystaveni'):
            cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME='nase_cislo'",
                        (_t,))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE {_t} ADD COLUMN nase_cislo VARCHAR(20) AFTER row_hash')
        # Migrace: druhý stav „Aktivita 2" do sankce_vystaveni (V procesu / Uzavřeno).
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_vystaveni' "
                    "AND COLUMN_NAME='stav2'")
        if cur.fetchone()[0] == 0:
            cur.execute("ALTER TABLE sankce_vystaveni ADD COLUMN stav2 VARCHAR(20) "
                        "DEFAULT 'v_procesu' AFTER stav")
        # Migrace: sleva na sankci (podíl, 0.05 = 5 %) — promítá se jen do součtu.
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_vystaveni' "
                    "AND COLUMN_NAME='sleva'")
        if cur.fetchone()[0] == 0:
            cur.execute("ALTER TABLE sankce_vystaveni ADD COLUMN sleva DOUBLE "
                        "DEFAULT NULL AFTER hodn_sankce")
        # Migrace: nákupčí pobočky (sloupec L exportu) do sankce_vystaveni.
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_vystaveni' "
                    "AND COLUMN_NAME='nakupci_pob'")
        if cur.fetchone()[0] == 0:
            cur.execute("ALTER TABLE sankce_vystaveni ADD COLUMN nakupci_pob VARCHAR(120) "
                        "DEFAULT NULL AFTER hodn_sankce")
        # Migrace: přílohy v diskuzi — jedna příloha = jedna zpráva, takže stačí
        # dva sloupce v sankce_chat (indikátor 💬, nepřečtené i mazání beze změny).
        for _sl, _def in (('soubor_nazev', 'VARCHAR(500) DEFAULT NULL'),
                          ('soubor_cesta', 'VARCHAR(500) DEFAULT NULL')):
            cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_chat' "
                        "AND COLUMN_NAME=%s", (_sl,))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE sankce_chat ADD COLUMN {_sl} {_def}')
        # Migrace: vyjádření Unibrands — vlastní sloupec vedle vyjádření nákupčího.
        for _sl, _def in (('vyjadreni_ub', 'TEXT AFTER vyjadreni_at'),
                          ('vyjadreni_ub_by', 'VARCHAR(255) AFTER vyjadreni_ub'),
                          ('vyjadreni_ub_at', 'DATETIME DEFAULT NULL AFTER vyjadreni_ub_by')):
            cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_nedodavky' "
                        "AND COLUMN_NAME=%s", (_sl,))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE sankce_nedodavky ADD COLUMN {_sl} {_def}')
        # Migrace: „Č. obj. Unibrands" přibyl do sešitu Nedodávek (sestava i KT).
        for _t in ('sankce_nedodavky', _NEDOD_KT_TABULKA):
            cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
                        "AND COLUMN_NAME='cislo_obj_ub'", (_t,))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE {_t} ADD COLUMN cislo_obj_ub VARCHAR(40) AFTER cislo_obj')
        # Migrace: e-mailová rozesílka dodavatelům — kdy a na které adresy řádek
        # odešel (intranet_sankce_rozesilka). NULL = dodavateli ještě neodeslán.
        for _sl, _def in (('odeslano_dod', 'DATETIME DEFAULT NULL'),
                          ('odeslano_dod_na', 'VARCHAR(500) DEFAULT NULL')):
            cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sankce_vystaveni' "
                        "AND COLUMN_NAME=%s", (_sl,))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE sankce_vystaveni ADD COLUMN {_sl} {_def}')
        # Migrace: zálohy byly původně jen pro „Sankce k vystavení" — starým
        # snímkům dopiš, ke které sestavě patří.
        cur.execute("SELECT COUNT(*) FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
                    "AND COLUMN_NAME='tabulka'", (_ZALOHA_TABLE,))
        if cur.fetchone()[0] == 0:
            cur.execute(f"ALTER TABLE {_ZALOHA_TABLE} ADD COLUMN tabulka VARCHAR(30) "
                        f"NOT NULL DEFAULT 'sankce_vystaveni' AFTER id")
            cur.execute(f'ALTER TABLE {_ZALOHA_TABLE} ADD INDEX idx_zal_tab (tabulka)')
        # Migrace: stav „storno" zanikl — splynul s „nevyfakturovano" (Nevyfakturovat).
        cur.execute("UPDATE sankce_vystaveni SET stav='nevyfakturovano' WHERE stav='storno'")
        conn.commit()
        cur.close()
        for _t in ('sankce_zamitnute', 'sankce_vystaveni', 'sankce_nedodavky'):
            _backfill_cisla(_t)
        # Pojistka: tikety, jejichž řádky se vyřídily mimo UI sestavy (stará data,
        # obnova ze zálohy), synchronizuj se sestavou při startu.
        _synchronizuj_tikety()
        _SANKCE_DB_INIT_HOTOVO = True
    except Exception as e:
        print(f'Chyba při inicializaci DB Sankcí: {e}')
    finally:
        conn.close()


def _backfill_cisla(tabulka: str):
    """Přidělí „naše pořadové číslo" řádkům, které ho ještě nemají (rok z období,
    čítač per rok, chronologicky). Po prvním proběhnutí je to už jen prázdný SELECT."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT id, YEAR(obdobi_od) FROM {tabulka} "
                    f"WHERE nase_cislo IS NULL OR nase_cislo='' ORDER BY obdobi_od, id")
        chybi = cur.fetchall()
        if not chybi:
            cur.close()
            return
        cur.execute(f"SELECT LEFT(nase_cislo,4), MAX(CAST(SUBSTRING(nase_cislo,5) AS UNSIGNED)) "
                    f"FROM {tabulka} WHERE nase_cislo IS NOT NULL AND nase_cislo<>'' "
                    f"GROUP BY LEFT(nase_cislo,4)")
        maxseq = {r[0]: int(r[1] or 0) for r in cur.fetchall()}
        dnes_rok = datetime.date.today().year
        upd = []
        for rid, rok in chybi:
            ys = str(rok or dnes_rok)
            nxt = maxseq.get(ys, 0) + 1
            maxseq[ys] = nxt
            upd.append((f'{ys}{nxt:05d}', rid))
        cur.executemany(f'UPDATE {tabulka} SET nase_cislo=%s WHERE id=%s', upd)
        conn.commit()
        cur.close()
    except Exception as e:
        print(f'[sankce] _backfill_cisla({tabulka}) error: {e}')
    finally:
        conn.close()


# =========================================================
# AUDIT (očičko)
# =========================================================
def zapis_audit(tabulka, row_hash, radek_id, pole, stara, nova, user_id, jmeno):
    zapis_audit_hromadne(tabulka, [(row_hash, radek_id, pole, stara, nova)], user_id, jmeno)


def zapis_audit_hromadne(tabulka, zaznamy, user_id, jmeno):
    """Více auditních záznamů jedním spojením a commitem (hromadné vložení hodnot).
    zaznamy = [(row_hash, radek_id, pole, stara, nova)]."""
    if not zaznamy:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.executemany(
            'INSERT INTO sankce_audit '
            '(tabulka,row_hash,radek_id,pole,stara_hodnota,nova_hodnota,user_id,jmeno) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
            [(tabulka, row_hash, radek_id, pole,
              None if stara is None else str(stara),
              None if nova is None else str(nova),
              user_id, jmeno or '')
             for row_hash, radek_id, pole, stara, nova in zaznamy],
        )
        conn.commit(); cur.close()
    except Exception as e:
        print(f'[sankce] zapis_audit error: {e}')
    finally:
        conn.close()


def nacti_audit(tabulka, row_hash) -> list:
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            'SELECT pole,stara_hodnota,nova_hodnota,jmeno,kdy FROM sankce_audit '
            'WHERE tabulka=%s AND row_hash=%s ORDER BY kdy DESC, id DESC',
            (tabulka, row_hash),
        )
        return cur.fetchall()
    finally:
        conn.close()


# =========================================================
# CHAT / DISKUZE K PŘÍPADU (per řádek, klíč tabulka+row_hash)
# =========================================================
def _uloz_prilohu(nazev: str, obsah: bytes) -> tuple[str, str]:
    """Uloží nahraný soubor pod náhodným jménem. Vrací (původní název, cesta).

    Validace na serveru (`accept` v prohlížeči jde obejít): whitelist přípon
    + strop velikosti. Cokoli jiného skončí ValueError a nic se nezapíše.
    """
    nazev = os.path.basename(nazev or '').strip() or 'priloha'
    ext = os.path.splitext(nazev)[1].lower()
    if ext not in PRILOHA_POVOLENE:
        raise ValueError(f'Nepovolený typ souboru „{ext or "bez přípony"}". '
                         f'Povoleno: {", ".join(PRILOHA_POVOLENE)}')
    if len(obsah) > PRILOHA_MAX_BYTU:
        raise ValueError(f'Soubor je větší než {PRILOHA_MAX_BYTU // (1024 * 1024)} MB.')
    if not obsah:
        raise ValueError('Prázdný soubor.')
    os.makedirs(SANKCE_PRILOHY_DIR, exist_ok=True)
    cesta = os.path.join(SANKCE_PRILOHY_DIR, f'{uuid.uuid4()}{ext}')
    with open(cesta, 'wb') as f:
        f.write(obsah)
    if ext == '.pdf':
        _vytvor_pdf_nahled(cesta)
    return nazev, cesta


def _smaz_soubor_prilohy(cesta: str) -> None:
    """Smaže soubor přílohy i jeho případný PDF náhled. Chyby jen zaloguje."""
    for c in (cesta, cesta + '.nahled.png'):
        try:
            if c and os.path.isfile(c):
                os.remove(c)
        except Exception as e:
            print(f'[sankce] _smaz_soubor_prilohy {c}: {e}')


def _vytvor_pdf_nahled(cesta: str) -> None:
    """Vyrenderuje první stránku PDF do `<cesta>.nahled.png` (PyMuPDF už je v projektu).
    Selhání (rozbité/zaheslované PDF) není chyba — jen nebude náhled."""
    try:
        import pymupdf
        with pymupdf.open(cesta) as doc:
            if not doc.page_count:
                return
            doc.load_page(0).get_pixmap(dpi=60).save(cesta + '.nahled.png')
    except Exception as e:
        print(f'[sankce] náhled PDF selhal ({os.path.basename(cesta)}): {e}')


@lru_cache(maxsize=256)
def _eml_hlavicka(cesta: str) -> tuple:
    """(Od, Předmět, Datum) z .eml. Soubory jsou neměnné (jméno = uuid), takže
    se výsledek smí cachovat. Nečitelný soubor = prázdné hodnoty."""
    try:
        with open(cesta, 'rb') as f:
            msg = email.message_from_binary_file(f, policy=email.policy.default)
        dt = msg.get('Date')
        try:
            dt = email.utils.parsedate_to_datetime(dt).strftime('%d.%m.%Y %H:%M')
        except Exception:
            dt = str(dt or '')
        return (str(msg.get('From') or ''), str(msg.get('Subject') or ''), dt)
    except Exception as e:
        print(f'[sankce] _eml_hlavicka {os.path.basename(cesta)}: {e}')
        return ('', '', '')


def _tiket_predci(tid) -> list:
    """Tikety, ze kterých byl tenhle postupně předán – od nejstaršího. Řetěz jde
    přes `zdroj_tiket`, strop 20 skoků kvůli případnému cyklu v datech."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    out, videne = [], {int(tid)}          # videne drží i výchozí tiket – ten se dědit nesmí
    try:
        cur = conn.cursor()
        for _ in range(20):
            cur.execute('SELECT zdroj_tiket FROM sankce_tikety WHERE id=%s', (tid,))
            r = cur.fetchone()
            tid = r[0] if r else None
            if not tid or tid in videne:
                break
            videne.add(tid)
            out.append(tid)
    except Exception as e:
        print(f'[sankce] _tiket_predci error: {e}')
    finally:
        conn.close()
    return list(reversed(out))


def _nacti_chat_zpravy(tabulka, row_hash) -> list:
    """Zprávy vlákna chronologicky (nejstarší nahoře). U tiketu se nad ně poskládá
    i diskuze tiketů, ze kterých vznikl – jen ke čtení (`_zdedeno` = jejich číslo)."""
    hashe, zdedene = [row_hash], {}
    if tabulka == 'sankce_tikety' and (row_hash or ' ')[0] == 'T' and row_hash[1:].isdigit():
        for p in _tiket_predci(int(row_hash[1:])):
            zdedene[_tiket_rh(p)] = _tiket_cislo(p)
        hashe = list(zdedene) + [row_hash]
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT id,row_hash,user_id,jmeno,zprava,kdy,soubor_nazev,soubor_cesta '
                    'FROM sankce_chat '
                    'WHERE tabulka=%s AND row_hash IN (' + ','.join(['%s'] * len(hashe)) + ') '
                    'ORDER BY id ASC',
                    (tabulka, *hashe))
        zpravy = cur.fetchall()
        for z in zpravy:
            z['_zdedeno'] = zdedene.get(z.get('row_hash'))
        return zpravy
    finally:
        conn.close()


def _chat_max_id(tabulka, row_hash) -> int:
    """Id poslední zprávy ve vlákně (0 = žádná)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute('SELECT MAX(id) FROM sankce_chat WHERE tabulka=%s AND row_hash=%s',
                    (tabulka, row_hash))
        r = cur.fetchone()
        return int(r[0]) if r and r[0] else 0
    finally:
        conn.close()


def _oznac_precteno(tabulka, row_hash, user_id):
    """Označí vlákno pro uživatele jako přečtené až po poslední zprávu."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.execute('SELECT MAX(id) FROM sankce_chat WHERE tabulka=%s AND row_hash=%s',
                    (tabulka, row_hash))
        r = cur.fetchone()
        max_id = int(r[0]) if r and r[0] else 0
        cur.execute('INSERT INTO sankce_chat_precteno (tabulka,row_hash,user_id,precteno_id) '
                    'VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE precteno_id=VALUES(precteno_id)',
                    (tabulka, row_hash, user_id, max_id))
        conn.commit(); cur.close()
    except Exception as e:
        print(f'[sankce] _oznac_precteno error: {e}')
    finally:
        conn.close()


def _pridej_chat(tabulka, row_hash, user_id, jmeno, zprava,
                 soubor_nazev=None, soubor_cesta=None) -> int:
    """Vloží zprávu (volitelně s přílohou) a rovnou ji autorovi označí jako
    přečtenou. Vrací id zprávy."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    try:
        cur = conn.cursor()
        cur.execute('INSERT INTO sankce_chat '
                    '(tabulka,row_hash,user_id,jmeno,zprava,soubor_nazev,soubor_cesta) '
                    'VALUES (%s,%s,%s,%s,%s,%s,%s)',
                    (tabulka, row_hash, user_id, jmeno or '', zprava,
                     soubor_nazev, soubor_cesta))
        new_id = cur.lastrowid
        cur.execute('INSERT INTO sankce_chat_precteno (tabulka,row_hash,user_id,precteno_id) '
                    'VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE precteno_id=VALUES(precteno_id)',
                    (tabulka, row_hash, user_id, new_id))
        conn.commit(); cur.close()
        return new_id
    except Exception as e:
        print(f'[sankce] _pridej_chat error: {e}')
        try:
            conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        conn.close()


def _smaz_chat(tabulka, row_hash, msg_id, user_id, muze_mazat_vse=False) -> bool:
    """Smaže zprávu vlákna. Vlastní zprávu smí smazat autor, cizí jen ten, kdo
    `muze_mazat_vse` (správce / analytik). Vrací True při úspěchu."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cur.execute('SELECT soubor_cesta FROM sankce_chat WHERE id=%s AND tabulka=%s '
                    'AND row_hash=%s', (msg_id, tabulka, row_hash))
        _r = cur.fetchone()
        cesta = _r[0] if _r else None
        if muze_mazat_vse:
            cur.execute('DELETE FROM sankce_chat WHERE id=%s AND tabulka=%s AND row_hash=%s',
                        (msg_id, tabulka, row_hash))
        else:
            cur.execute('DELETE FROM sankce_chat WHERE id=%s AND tabulka=%s AND row_hash=%s '
                        'AND user_id=%s', (msg_id, tabulka, row_hash, user_id))
        smazano = cur.rowcount > 0
        conn.commit(); cur.close()
        if smazano and cesta:
            _smaz_soubor_prilohy(cesta)
        return smazano
    except Exception as e:
        print(f'[sankce] _smaz_chat error: {e}')
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        conn.close()


# Práva, kterým „cinkne" zvoneček při novém komentáři — podle sestavy.
_KOMENTAR_PRAVA = {
    # Analytik data jen importuje, případy neřeší — žádná upozornění.
    'sankce_vystaveni': ('vse', 'sankce_ucetni', 'sankce_ctenar'),
    'sankce_zamitnute': ('vse', 'sankce_nakup', 'sankce_ctenar'),
    # U tiketu jen účtárna (vlastník fronty) + řešitel přes `prava_navic`.
    # Analytik tikety neřeší, jen importuje data — komentáře mu necinkají.
    'sankce_tikety':    ('sankce_ucetni',),
}
_KOMENTAR_SESTAVA = {
    'sankce_vystaveni': 'Sankce k vystavení',
    'sankce_zamitnute': 'Zamítnuté dodávky',
    'sankce_tikety':    'Tiket',
}


def _notifikuj_novy_komentar(tabulka, row_hash, autor_id, autor_jmeno, popis,
                             prava_navic=()):
    """Po napsání komentáře k případu „cinkne" oznámení do zvonečku všem, kdo na
    danou sestavu mají právo (kromě autora). Volá se mimo event loop (DB dotazy),
    takže se neblokuje odeslání zprávy. `prava_navic` = adresáti navíc (u tiketu
    jeho řešitel — nákupčí / provoz / kontrola)."""
    try:
        prava = tuple(_KOMENTAR_PRAVA.get(tabulka) or ()) + tuple(prava_navic or ())
        if not prava:
            return
        prijemci = intranet_data.ziskej_uzivatele_s_pravem(*prava)  # {id: jmeno}
        if not prijemci:
            return
        sestava = _KOMENTAR_SESTAVA.get(tabulka, 'Sankce')
        popis_txt = (popis or '').strip(' –') or 'případ'
        text = f'💬 {autor_jmeno} přidal(a) komentář ({sestava}): {popis_txt}'
        for uid in prijemci:
            try:
                if uid is None or int(uid) == int(autor_id):
                    continue
            except (TypeError, ValueError):
                continue
            intranet_notifikace.pridej(uid, text, 'info')
    except Exception as e:
        print(f'[sankce] _notifikuj_novy_komentar error: {e}')


def _chat_stav_radku(tabulka, row_hash, user_id) -> dict:
    """Stav jednoho vlákna pro uživatele: {'pocet': n, 'unread': bool}."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {'pocet': 0, 'unread': False}
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT COUNT(*) AS pocet, MAX(id) AS max_id FROM sankce_chat '
                    'WHERE tabulka=%s AND row_hash=%s', (tabulka, row_hash))
        a = cur.fetchone() or {}
        pocet = a.get('pocet') or 0
        max_id = a.get('max_id') or 0
        cur.execute('SELECT precteno_id FROM sankce_chat_precteno '
                    'WHERE tabulka=%s AND row_hash=%s AND user_id=%s', (tabulka, row_hash, user_id))
        p = cur.fetchone()
        read_id = (p.get('precteno_id') if p else 0) or 0
        return {'pocet': int(pocet), 'unread': bool(max_id and max_id > read_id)}
    finally:
        conn.close()


def _nacti_chat_stav(tabulka, user_id) -> dict:
    """Stav VŠECH vláken sestavy pro uživatele: {row_hash: {'pocet','unread'}}.
    Jeden průchod pro celý grid (kvůli indikátorům i pollingu)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT row_hash, COUNT(*) AS pocet, MAX(id) AS max_id FROM sankce_chat '
                    'WHERE tabulka=%s GROUP BY row_hash', (tabulka,))
        agg = {r['row_hash']: (r['pocet'] or 0, r['max_id'] or 0) for r in cur.fetchall()}
        cur.execute('SELECT row_hash, precteno_id FROM sankce_chat_precteno '
                    'WHERE tabulka=%s AND user_id=%s', (tabulka, user_id))
        read = {r['row_hash']: (r['precteno_id'] or 0) for r in cur.fetchall()}
        out = {}
        for rh, (pocet, max_id) in agg.items():
            out[rh] = {'pocet': int(pocet), 'unread': bool(max_id > read.get(rh, 0))}
        return out
    finally:
        conn.close()


# =========================================================
# ZÁLOHY / BODY OBNOVENÍ („Sankce k vystavení")
# =========================================================
# Celá tabulka sankce_vystaveni (všechny sloupce) se ukládá jako JSON snímek do
# sankce_vystaveni_zalohy. Druhy: 'auto' (hodinová automatická záloha) a 'rucni'
# (ruční bod obnovy). Zálohy NEJDE stahovat — slouží jen k obnovení (přehrání) dat.
def _json_default(o):
    """Serializace hodnot z DB do JSON (datum/čas → string, Decimal → float)."""
    if isinstance(o, datetime.datetime):
        return o.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(o, datetime.date):
        return o.isoformat()
    try:
        import decimal
        if isinstance(o, decimal.Decimal):
            return float(o)
    except Exception:
        pass
    return str(o)


def _vytvor_zalohu(tabulka: str, typ: str, vytvoril: str, skip_if_empty: bool = False):
    """Vytvoří snímek celé tabulky sestavy a uloží ho jako zálohu typu
    'auto' / 'rucni'. U automatické zálohy umí přeskočit prázdnou tabulku
    (skip_if_empty) a po uložení prořeže staré AUTO zálohy TÉŽE sestavy. Ruční body
    obnovy se nemažou. Vrací (id|None, počet_řádků, chyba|None)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return None, 0, 'Není spojení s databází.'
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT * FROM {tabulka} ORDER BY id ASC')
        rows = cur.fetchall()
        cur.close()
        if skip_if_empty and not rows:
            return None, 0, None
        data_json = json.dumps(rows, ensure_ascii=False, default=_json_default)
        cur = conn.cursor()
        cur.execute(
            f'INSERT INTO {_ZALOHA_TABLE} (tabulka, typ, vytvoril, pocet_radku, data) '
            'VALUES (%s,%s,%s,%s,%s)',
            (tabulka, typ, vytvoril or '', len(rows), data_json),
        )
        new_id = cur.lastrowid
        if typ == 'auto':
            # prořež staré automatické zálohy (ruční body obnovy zůstávají)
            cur.execute(
                f'DELETE FROM {_ZALOHA_TABLE} WHERE tabulka=%s AND typ=%s AND id NOT IN '
                f'(SELECT id FROM (SELECT id FROM {_ZALOHA_TABLE} WHERE tabulka=%s AND typ=%s '
                f'ORDER BY id DESC LIMIT %s) keep)',
                (tabulka, 'auto', tabulka, 'auto', _ZALOHA_AUTO_MAX),
            )
        conn.commit()
        cur.close()
        return new_id, len(rows), None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return None, 0, str(e)
    finally:
        conn.close()


def _nacti_zalohy(tabulka: str) -> list:
    """Seznam záloh dané sestavy (jen metadata — bez datového blobu), nejnovější nahoře."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            f'SELECT id, typ, vytvoreno, vytvoril, pocet_radku '
            f'FROM {_ZALOHA_TABLE} WHERE tabulka=%s ORDER BY vytvoreno DESC, id DESC',
            (tabulka,)
        )
        return cur.fetchall()
    finally:
        conn.close()


def _nacti_zaloha_data(zaloha_id: int):
    """Vrátí (tabulka, JSON snímek) zvolené zálohy nebo (None, None), když neexistuje."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return None, None
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT tabulka, data FROM {_ZALOHA_TABLE} WHERE id=%s', (zaloha_id,))
        z = cur.fetchone()
        return ((z.get('tabulka'), z.get('data')) if z else (None, None))
    finally:
        conn.close()


def _posledni_auto_zaloha_cas(tabulka: str):
    """Čas poslední automatické zálohy dané sestavy (datetime) nebo None."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return None
    try:
        cur = conn.cursor()
        cur.execute(f"SELECT MAX(vytvoreno) FROM {_ZALOHA_TABLE} "
                    f"WHERE tabulka=%s AND typ='auto'", (tabulka,))
        r = cur.fetchone()
        return r[0] if r and r[0] else None
    finally:
        conn.close()


def _obnov_zalohu(zaloha_id: int, vytvoril: str):
    """Přehraje data: nejdřív pojistně zazálohuje AKTUÁLNÍ stav (auto), pak nahradí
    celý obsah sestavy daty ze zvolené zálohy. Cílovou tabulku nese sama záloha, takže
    nejde přehrát sestavu snímkem jiné. Vrací (ok, počet_obnovených_řádků, chyba|None)."""
    tabulka, raw = _nacti_zaloha_data(zaloha_id)
    if raw is None or not tabulka:
        return False, 0, 'Záloha nebyla nalezena (možná byla mezitím odstraněna).'
    if tabulka not in _SESTAVA_IMPORT:
        return False, 0, f'Záloha odkazuje na neznámou sestavu „{tabulka}".'
    try:
        rows = json.loads(raw or '[]')
    except Exception as e:
        return False, 0, f'Záloha je poškozená: {e}'

    # Pojistka: aktuální stav ulož jako automatickou zálohu, ať jde obnova vrátit zpět.
    # Bez pojistky se neobnovuje — jinak by DELETE nevratně smazal aktuální data.
    try:
        _, _, chyba = _vytvor_zalohu(tabulka, 'auto', f'{vytvoril} (před obnovou)', skip_if_empty=True)
    except Exception as e:
        chyba = str(e)
    if chyba:
        return False, 0, f'Pojistnou zálohu aktuálního stavu se nepodařilo vytvořit, data nebyla změněna: {chyba}'

    conn = intranet_data.get_db_connection()
    if not conn:
        return False, 0, 'Není spojení s databází.'
    try:
        cur = conn.cursor()
        cur.execute(f'DELETE FROM {tabulka}')
        if rows:
            cols = list(rows[0].keys())
            col_sql = ','.join('`' + c + '`' for c in cols)
            ph = ','.join(['%s'] * len(cols))
            vals = [[r.get(c) for c in cols] for r in rows]
            cur.executemany(
                f'INSERT INTO {tabulka} ({col_sql}) VALUES ({ph})', vals)
        conn.commit()
        cur.close()
        # Stará záloha nemusí mít nase_cislo → dočíslovat hned (init už běží jen jednou).
        _backfill_cisla(tabulka)
        if tabulka == 'sankce_vystaveni':
            _synchronizuj_tikety(user_name=vytvoril)
        return True, len(rows), None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, 0, str(e)
    finally:
        conn.close()


def _smaz_zalohu(zaloha_id: int):
    """Smaže zálohu — POUZE ruční bod obnovy (`typ='rucni'`). Automatické zálohy
    chrání podmínka v SQL, takže je nelze smazat ani omylem. Vrací (ok, chyba|None);
    ok=False bez chyby = nešlo o ruční bod (auto / už neexistuje)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return False, 'Není spojení s databází.'
    try:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {_ZALOHA_TABLE} WHERE id=%s AND typ='rucni'",
                    (zaloha_id,))
        smazano = cur.rowcount
        conn.commit()
        cur.close()
        return (smazano > 0), None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return False, str(e)
    finally:
        conn.close()


def _smaz_zalohy_hromadne(ids: list, povolit_auto: bool = False):
    """Hromadně smaže zálohy podle seznamu id. Když povolit_auto=False, smaže jen
    ruční body obnovy (auto zálohy zůstanou chráněné); povolit_auto=True (hlavní
    administrátor) smaže i automatické. Vrací (počet_smazaných, chyba|None)."""
    ids = [int(i) for i in ids if i is not None]
    if not ids:
        return 0, None
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0, 'Není spojení s databází.'
    try:
        cur = conn.cursor()
        ph = ','.join(['%s'] * len(ids))
        if povolit_auto:
            cur.execute(f'DELETE FROM {_ZALOHA_TABLE} WHERE id IN ({ph})', tuple(ids))
        else:
            cur.execute(f"DELETE FROM {_ZALOHA_TABLE} WHERE typ='rucni' AND id IN ({ph})",
                        tuple(ids))
        smazano = cur.rowcount
        conn.commit()
        cur.close()
        return smazano, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, str(e)
    finally:
        conn.close()


async def bg_sankce_zaloha():
    """Serverová smyčka: každé 4 hodiny (zarovnáno na 00/04/08/12/16/20 h) zazálohuje
    zálohované sestavy jako automatickou zálohu. Stav drží DB (čas poslední auto
    zálohy per sestava), takže záloha přežije restart, neudělá se dvakrát v jednom
    4hodinovém slotu a běží jen jednou pro celý server. Drží se posledních
    _ZALOHA_AUTO_MAX (10) auto záloh každé sestavy — při překročení padá vždy ta
    nejstarší. Prázdnou tabulku přeskakuje."""
    try:
        await asyncio.to_thread(inicializace_sankce_db)
    except Exception as e:
        print(f'[sankce] bg_sankce_zaloha init error: {e}')
    while True:
        try:
            now = datetime.datetime.now()
            # začátek aktuálního 4hodinového slotu (00:00, 04:00, 08:00, …)
            slot_h = (now.hour // _ZALOHA_INTERVAL_H) * _ZALOHA_INTERVAL_H
            tento_slot = now.replace(hour=slot_h, minute=0, second=0, microsecond=0)
            for _tab in _ZALOHOVANE_SESTAVY:
                posledni = await asyncio.to_thread(_posledni_auto_zaloha_cas, _tab)
                if posledni is not None and posledni >= tento_slot:
                    continue
                _id, cnt, err = await asyncio.to_thread(
                    _vytvor_zalohu, _tab, 'auto', 'Systém', True)
                if err:
                    print(f'[sankce] automatická záloha {_tab} CHYBA: {err}')
                elif _id is not None:
                    print(f'[sankce] automatická záloha {_tab} OK (#{_id}, {cnt} řádků)')
        except Exception as e:
            print(f'[sankce] bg_sankce_zaloha error: {e}')
        await asyncio.sleep(60)


app.on_startup(lambda: asyncio.create_task(bg_sankce_zaloha()))


# =========================================================
# ZÁMEK OBDOBÍ (globální výchozí filtr pro Zamítnuté)
# =========================================================
def _ziskej_zamcene_obdobi() -> str:
    return intranet_data.nacti_nastaveni_intranetu().get(_NAST_KLIC_ZAMEK, '')


def _uloz_zamcene_obdobi(obdobi: str):
    n = intranet_data.nacti_nastaveni_intranetu()
    n[_NAST_KLIC_ZAMEK] = obdobi or ''
    intranet_data.uloz_nastaveni_intranetu(n)


# =========================================================
# NAČÍTÁNÍ DAT
# =========================================================
def _nacti(tabulka: str) -> list:
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT * FROM {tabulka} ORDER BY obdobi_od DESC, id ASC')
        rows = cur.fetchall()
        for r in rows:
            # Datum/čas sloupce do gridu nepatří (JSON serializace) — odstraníme je.
            for k in ('obdobi_od', 'obdobi_do', 'import_at', 'imported_by'):
                r.pop(k, None)
            # Ostatní datumové sloupce (Nedodávky) do gridu jako český text.
            for k, v in r.items():
                if isinstance(v, datetime.datetime):
                    r[k] = v.strftime('%d.%m.%Y %H:%M')
                elif isinstance(v, datetime.date):
                    r[k] = v.strftime('%d.%m.%Y')
            if 'stav' in r:
                r['stav_label'] = STAV_LABEL.get(r.get('stav'), 'Nová data')
            if 'stav2' in r:
                r['stav2_label'] = STAV2_LABEL.get(r.get('stav2'), STAV2_LABEL[STAV2_DEFAULT])
        return rows
    finally:
        conn.close()


def _seznam_obdobi(tabulka: str) -> list:
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor()
        cur.execute(f'SELECT obdobi FROM {tabulka} WHERE obdobi IS NOT NULL '
                    f'GROUP BY obdobi, obdobi_od ORDER BY obdobi_od DESC')
        return [r[0] for r in cur.fetchall() if r[0]]
    finally:
        conn.close()


def _seznam_obdobi_detail(tabulka: str) -> list:
    """Existující období i s ISO daty OD/DO (nejnovější nahoře) — pro výběr období
    v import dialogu, ať se nemusí psát ručně. Vrací [{'obdobi','od','do'}]."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT obdobi, MAX(obdobi_od) AS od, MAX(obdobi_do) AS do '
                    f'FROM {tabulka} WHERE obdobi IS NOT NULL '
                    f'GROUP BY obdobi ORDER BY MAX(obdobi_od) DESC')
        out = []
        for r in cur.fetchall():
            if not r.get('obdobi'):
                continue
            od = r.get('od'); do = r.get('do')
            out.append({
                'obdobi': r['obdobi'],
                'od': od.isoformat() if hasattr(od, 'isoformat') else (od or ''),
                'do': do.isoformat() if hasattr(do, 'isoformat') else (do or ''),
            })
        return out
    finally:
        conn.close()


# =========================================================
# IMPORT (list DATA)
# =========================================================
def _je_xlsb(raw: bytes) -> bool:
    """Binární sešit (.xlsb) je jako .xlsx ZIP balíček, ale workbook v něm leží
    binárně (`workbook.bin`) — podle toho ho poznáme bez ohledu na příponu."""
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            return 'xl/workbook.bin' in z.namelist()
    except Exception:
        return False


def _s_pokrokem(it, celkem: int, pokrok):
    """Prožene iterátor a po každých 2 000 řádcích ohlásí podíl načteného.
    Bez callbacku (nebo bez známého počtu řádků) jen propouští data dál."""
    if not pokrok or celkem <= 0:
        yield from it
        return
    for i, r in enumerate(it, 1):
        if i % 2000 == 0:
            pokrok(min(i / celkem, 1.0) * 0.9)
        yield r


def _cti_list_data(raw: bytes, pokrok=None, list_nazev: str = 'data'):
    """Otevře sešit (.xlsx přes openpyxl, .xlsb přes pyxlsb) a vrátí
    (hlavička, iterátor řádků, chyba|None) listu „DATA" (název se porovnává bez
    ohledu na velikost písmen a diakritiku — jiné exporty ho mají jako „data").
    Pozn.: pyxlsb vrací každé číslo jako float, takže kódy a čísla objednávek by
    skončily jako „87527.0" — celá čísla proto vracíme zpět jako int.

    pokrok: volitelný callback(0.0–1.0) s podílem načteného listu; čtení souboru
    zabírá 0–0,9 rozsahu, zbytek dopočítá zápis do DB.
    list_nazev: Monitory mají data na jinak pojmenovaných listech („porovnání",
    „makro-akce", …), sankce si nechají výchozí „DATA".
    """
    hledany = _norm(list_nazev)
    popis = list_nazev.upper() if hledany == 'data' else list_nazev

    if _je_xlsb(raw):
        from pyxlsb import open_workbook
        try:
            wb = open_workbook(io.BytesIO(raw))
        except Exception as e:
            return None, None, f'Soubor nelze otevřít: {e}'
        jmeno = next((s for s in wb.sheets if _norm(s) == hledany), None)
        if not jmeno:
            return None, None, f'Soubor neobsahuje list „{popis}".'

        def _cely(v):
            return int(v) if isinstance(v, float) and v.is_integer() else v

        radky = []
        with wb.get_sheet(jmeno) as sh:
            for r in sh.rows():
                radky.append([_cely(c.v) for c in r])
        if not radky:
            return None, None, f'List {popis} je prázdný.'
        return radky[0], _s_pokrokem(iter(radky[1:]), len(radky) - 1, pokrok), None

    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    except Exception as e:
        return None, None, f'Soubor nelze otevřít: {e}'
    jmeno = next((s for s in wb.sheetnames if _norm(s) == hledany), None)
    if not jmeno:
        return None, None, f'Soubor neobsahuje list „{popis}".'
    ws = wb[jmeno]
    celkem = (ws.max_row or 0) - 1      # read-only list zná rozměr z dimenze sešitu
    rows_iter = ws.iter_rows(values_only=True)
    try:
        header = next(rows_iter)
    except StopIteration:
        return None, None, f'List {popis} je prázdný.'
    return header, _s_pokrokem(rows_iter, celkem, pokrok), None


def _excel_datum(v):
    """Datum z buňky → ISO řetězec. Binární sešit ho podává jako Excel sériové
    číslo (dny od 30. 12. 1899), openpyxl rovnou jako datetime."""
    if v is None or v == '':
        return None
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.date().isoformat() if isinstance(v, datetime.datetime) else v.isoformat()
    if isinstance(v, (int, float)):
        try:
            return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(v))).isoformat()
        except (ValueError, OverflowError):
            return None
    # Text: jen rozpoznatelné datum. Cokoli jiného (např. „x" u řádků bez příjemky)
    # by DATE sloupec v DB odmítl a shodil celý import.
    s = _s(v)
    for vzor in _DATUM_VZORY:
        try:
            return datetime.datetime.strptime(s, vzor).date().isoformat()
        except ValueError:
            continue
    return None


def _importuj_sync(raw: bytes, tabulka: str, mapa: dict, cisla: set,
                   obdobi: str, od_iso: str, do_iso: str, user_name: str,
                   pripoj: bool = False, pokrok=None):
    """Naimportuje list DATA. Dva režimy:
      • pripoj=False (výchozí) — NAHRADÍ celou dávku stejného období a zachová ručně
        zadané poznámky (a u 'Sankce k vystavení' i stavy) párováním přes row_hash;
      • pripoj=True — jen DOPLNÍ k existujícím datům NOVÉ řádky (nové row_hash) ve stavu
        „Rozpracováno". Stará dávka se nemaže, existující řádky (vč. stavu/poznámky)
        zůstanou beze změny; řádky, které už v daném období jsou, se přeskočí.
    Co je pro kterou sestavu specifické (pole do row_hash, ručně psané sloupce,
    datumy, pevný filtr řádků), popisuje `_SESTAVA_IMPORT`.
    Vrací (počet_vložených, počet_přeskočených, chyba|None)."""
    spec = _SESTAVA_IMPORT[tabulka]
    rucni_pole = spec['rucni']
    datumy = spec.get('datumy') or ()
    filtr = spec.get('filtr') or {}

    header, rows_iter, chyba = _cti_list_data(raw, pokrok)
    if chyba:
        return 0, 0, chyba

    # index sloupce → DB pole (a zvlášť sloupce, podle kterých se řádky filtrují)
    idx_na_pole = {}
    filtr_idx = {}
    for i, h in enumerate(header):
        n = _norm(h)
        pole = mapa.get(n)
        if pole:
            idx_na_pole[i] = pole
        if n in filtr:
            filtr_idx[i] = filtr[n]
    # Nákupčí (pob.) přibyl do exportu dodatečně – starší soubory smí přijít bez něj.
    chybi = set(mapa.values()) - set(idx_na_pole.values()) - _VOLITELNE
    if chybi:
        return 0, 0, 'V listu DATA chybí sloupce: ' + ', '.join(sorted(chybi))
    chybi_f = set(filtr) - {_norm(h) for h in header}
    if chybi_f:
        return 0, 0, 'V listu DATA chybí sloupce filtru: ' + ', '.join(sorted(chybi_f))

    # Kontingenční tabulka (Nedodávky): celý list, i řádky mimo pevný filtr.
    # Chybějící sloupec import neshodí, v tabulce jen zůstane prázdný.
    kt = spec.get('kt')
    kt_idx = {i: _MAPA_NEDOD_KT[_norm(h)] for i, h in enumerate(header)
              if _norm(h) in _MAPA_NEDOD_KT} if kt else {}

    def _bunky(r, idx: dict, cisla_: set) -> dict:
        """Řádek listu → {pole: hodnota} podle typu pole (datum / číslo / text)."""
        out = {}
        for i, pole in idx.items():
            v = r[i] if i < len(r) else None
            if pole in datumy:
                out[pole] = _excel_datum(v)
            else:
                out[pole] = _f(v) if pole in cisla_ else _s(v)
        return out

    je_vystaveni = (tabulka == 'sankce_vystaveni')
    zaznamy = []
    kt_zaznamy = []
    for r in rows_iter:
        if r is None or all(c is None or c == '' for c in r):
            continue
        if kt:
            k = _bunky(r, kt_idx, _CISLA_NEDOD_KT)
            if k.get('ico') or k.get('nazev_zbozi'):
                kt_zaznamy.append(k)
        # pevný filtr sestavy (např. Nedodávky: DCERA=NE, STATUS=Nedodáno, s příjemkou)
        if any(_norm(r[i] if i < len(r) else None) != ocek for i, ocek in filtr_idx.items()):
            continue
        radek = _bunky(r, idx_na_pole, cisla)
        # přeskoč úplně prázdné (bez IČO i názvu)
        if not radek.get('ico') and not radek.get('nazev_zbozi'):
            continue
        radek['row_hash'] = _row_hash(tabulka, obdobi,
                                      [radek.get(p) for p in spec['hash']])
        if kt:   # tentýž řádek listu v kontingenční tabulce → vazba na řádek sestavy
            k['row_hash'] = radek['row_hash']
        zaznamy.append(radek)

    if pokrok:
        pokrok(0.9)
    if not zaznamy:
        return 0, 0, 'V listu DATA nejsou žádné datové řádky.'

    conn = intranet_data.get_db_connection()
    if not conn:
        return 0, 0, 'Chyba připojení k databázi.'
    try:
        cur = conn.cursor(dictionary=True)
        existujici = set()
        rucni = {}
        if pripoj:
            # Režim PŘIDÁNÍ: dávku NEMAŽEME. Zjisti, co už v daném období je, ať
            # doplníme jen nové řádky (existující — vč. jejich stavu — neměníme).
            cur.execute(f'SELECT row_hash FROM {tabulka} WHERE obdobi=%s', (obdobi,))
            for x in cur.fetchall():
                existujici.add(x['row_hash'])
        else:
            # Režim NAHRAZENÍ: zachovej ručně zadané hodnoty (vč. „našeho čísla").
            cur.execute(f'SELECT row_hash,nase_cislo,{",".join(rucni_pole)} '
                        f'FROM {tabulka} WHERE obdobi=%s', (obdobi,))
            rucni = {x['row_hash']: x for x in cur.fetchall()}

        # „Naše pořadové číslo": rok z období + další volné pořadí v rámci roku
        # (počítáno PŘED smazáním, takže nová čísla nikdy nekolidují se zachovanými).
        rok = (od_iso or '')[:4] or str(datetime.date.today().year)
        cur.execute(f"SELECT MAX(CAST(SUBSTRING(nase_cislo,5) AS UNSIGNED)) AS mx FROM {tabulka} "
                    f"WHERE nase_cislo LIKE %s", (rok + '%',))
        _mx = cur.fetchone()
        next_seq = int((_mx.get('mx') if _mx else 0) or 0)

        # smaž starou dávku téhož období JEN v režimu nahrazení
        cur2 = conn.cursor()
        if not pripoj:
            cur2.execute(f'DELETE FROM {tabulka} WHERE obdobi=%s', (obdobi,))

        # vlož nové řádky
        pole_data = list(mapa.values())
        sloupce = ['obdobi', 'obdobi_od', 'obdobi_do', 'row_hash', 'nase_cislo'] + \
                  pole_data + list(rucni_pole) + ['imported_by']
        placeholders = ','.join(['%s'] * len(sloupce))
        sql = f"INSERT INTO {tabulka} ({','.join(sloupce)}) VALUES ({placeholders})"

        davka = []
        preskoceno = 0
        videno = set()   # dedup i v rámci jednoho souboru (v režimu přidání)
        for radek in zaznamy:
            rh = radek['row_hash']
            # V režimu přidání přeskoč, co už v období je (nebo se v souboru opakuje).
            if pripoj and (rh in existujici or rh in videno):
                preskoceno += 1
                continue
            videno.add(rh)
            zachov = rucni.get(rh, {})
            cislo = zachov.get('nase_cislo')
            if not cislo:
                next_seq += 1
                cislo = f'{rok}{next_seq:05d}'
            hodnoty = {p: zachov.get(p) for p in rucni_pole}
            if je_vystaveni:
                # Re-import (nahrazení) zachová předchozí stav řádku; nový řádek startuje
                # ve „Nová data". Dodatečně PŘIDANÝ dodavatel (pripoj) startuje rovnou ve
                # stavu „Rozpracováno".
                hodnoty['stav'] = hodnoty['stav'] or ('rozpracovano' if pripoj else 'nova_data')
                hodnoty['stav2'] = hodnoty['stav2'] or STAV2_DEFAULT
            zaklad = [obdobi, od_iso or None, do_iso or None, rh, cislo] + \
                     [radek.get(p) for p in pole_data] + \
                     [hodnoty[p] for p in rucni_pole] + [user_name]
            davka.append(tuple(zaklad))
        if davka:
            cur2.executemany(sql, davka)
        if kt and not pripoj:
            # Celý list pro kontingenční tabulku — import období ho celý přepíše.
            cur2.execute(f'DELETE FROM {kt} WHERE obdobi=%s', (obdobi,))
            kt_pole = list(_MAPA_NEDOD_KT.values()) + ['row_hash']
            kt_sql = (f"INSERT INTO {kt} (obdobi,{','.join(kt_pole)}) "
                      f"VALUES ({','.join(['%s'] * (len(kt_pole) + 1))})")
            kt_davka = [(obdobi, *(z.get(p) for p in kt_pole)) for z in kt_zaznamy]
            # ~60 tis. řádků → po dávkách, ať nenarazíme na max_allowed_packet
            for j in range(0, len(kt_davka), 5000):
                cur2.executemany(kt_sql, kt_davka[j:j + 5000])
        conn.commit()
        cur.close(); cur2.close()
        if pokrok:
            pokrok(1.0)
        return len(davka), preskoceno, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, 0, f'Chyba zápisu do databáze: {e}'
    finally:
        conn.close()


def _smaz_data(tabulka: str, obdobi=None) -> tuple:
    """Nevratně smaže data sestavy včetně jejich historie změn (audit):
      • obdobi=None → VŠECHNA data sestavy,
      • obdobi='…'  → jen dané období (row_hash nese období, takže audit se
        maže bezpečně jen pro toto období).
    `tabulka` je vnitřní konstanta. Vrací (počet_smazaných_řádků, chyba|None)."""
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
            # audit smaž dřív, dokud řádky ještě existují pro poddotaz (jiná tabulka)
            cur.execute(f'DELETE FROM sankce_audit WHERE tabulka=%s AND row_hash IN '
                        f'(SELECT row_hash FROM {tabulka} WHERE obdobi=%s)', (tabulka, obdobi))
            cur.execute(f'DELETE FROM {tabulka} WHERE obdobi=%s', (obdobi,))
        kt = _SESTAVA_IMPORT.get(tabulka, {}).get('kt')
        if kt:   # kontingenční tabulka jde s daty sestavy
            if obdobi is None:
                cur.execute(f'DELETE FROM {kt}')
            else:
                cur.execute(f'DELETE FROM {kt} WHERE obdobi=%s', (obdobi,))
        conn.commit()
        cur.close()
        return pocet, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, f'Chyba mazání: {e}'
    finally:
        conn.close()


def _smaz_radky(tabulka: str, radek_ids: list) -> tuple:
    """Smaže JEDEN nebo VÍC řádků (podle id). Historii změn (audit) k jejich
    row_hash uklidí jen u těch otisků, které už v sestavě nezůstaly. Vrací
    (počet_smazaných, chyba|None)."""
    ids = []
    for x in (radek_ids or []):
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            pass
    if not ids:
        return 0, None
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0, 'Chyba připojení k databázi.'
    try:
        cur = conn.cursor()
        ph = ','.join(['%s'] * len(ids))
        # otisky dotčených řádků (pro pozdější úklid auditu)
        cur.execute(f'SELECT DISTINCT row_hash FROM {tabulka} WHERE id IN ({ph})', tuple(ids))
        hashes = [r[0] for r in cur.fetchall() if r[0]]
        cur.execute(f'DELETE FROM {tabulka} WHERE id IN ({ph})', tuple(ids))
        smazano = cur.rowcount
        # audit smaž jen u otisků, ke kterým už žádný řádek nezůstal
        for rh in hashes:
            cur.execute(f'SELECT COUNT(*) FROM {tabulka} WHERE row_hash=%s', (rh,))
            if cur.fetchone()[0] == 0:
                cur.execute('DELETE FROM sankce_audit WHERE tabulka=%s AND row_hash=%s',
                            (tabulka, rh))
        conn.commit()
        cur.close()
        return smazano, None
    except Exception as e:
        try:
            conn.rollback()
        except Exception:
            pass
        return 0, f'Chyba mazání: {e}'
    finally:
        conn.close()


# =========================================================
# DIALOG HISTORIE ŘÁDKU (očičko)
# =========================================================
_POLE_LABEL = {'stav': 'Stav', 'stav2': 'Aktivita 2', 'sleva': 'Sleva na sankci',
               'poznamka': 'Poznámka', 'tiket': 'Tiket', 'rozhodnuti': 'Rozhodnutí',
               'tiket_stav': 'Stav tiketu', 'vyjadreni': 'Vyjádření nákupčího',
               'vyjadreni_ub': 'Vyjádření Unibrands',
               'odeslano_dod': 'Odesláno dodavateli'}


def _zobraz_historii(tabulka: str, row_hash: str, popis: str):
    zaznamy = nacti_audit(tabulka, row_hash)
    with ui.dialog() as dlg, ui.card().classes('p-5 gap-3') \
            .style('min-width: 560px; max-width: 820px; max-height: 80vh; overflow-y: auto'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('history', color='teal')
            ui.label('Historie změn řádku').classes('text-lg font-bold text-gray-800')
        if popis:
            ui.label(popis).classes('text-sm text-gray-500 -mt-2')
        if not zaznamy:
            ui.label('U tohoto řádku zatím nebyla zaznamenána žádná změna.') \
                .classes('text-sm text-gray-500 italic py-4')
        else:
            columns = [
                {'name': 'cas', 'label': 'Čas', 'field': 'cas', 'align': 'left'},
                {'name': 'kdo', 'label': 'Kdo', 'field': 'kdo', 'align': 'left'},
                {'name': 'pole', 'label': 'Pole', 'field': 'pole', 'align': 'left'},
                {'name': 'zmena', 'label': 'Změna', 'field': 'zmena', 'align': 'left'},
            ]
            t_rows = []
            for z in zaznamy:
                cas = z.get('kdy')
                cas_txt = cas.strftime('%d.%m.%Y %H:%M') if hasattr(cas, 'strftime') else str(cas or '')
                pole = z.get('pole', '')
                if pole == 'stav':
                    stara = STAV_LABEL.get(z.get('stara_hodnota'), z.get('stara_hodnota'))
                    nova = STAV_LABEL.get(z.get('nova_hodnota'), z.get('nova_hodnota'))
                elif pole == 'stav2':
                    stara = STAV2_LABEL.get(z.get('stara_hodnota'), z.get('stara_hodnota'))
                    nova = STAV2_LABEL.get(z.get('nova_hodnota'), z.get('nova_hodnota'))
                else:
                    stara = z.get('stara_hodnota')
                    nova = z.get('nova_hodnota')
                t_rows.append({
                    'cas': cas_txt,
                    'kdo': z.get('jmeno') or '—',
                    'pole': _POLE_LABEL.get(pole, pole),
                    'zmena': f'{stara or "—"} → {nova or "—"}',
                })
            ui.table(columns=columns, rows=t_rows, row_key='cas') \
                .classes('w-full').props('dense flat bordered')
            ui.label(f'Celkem změn: {len(zaznamy)}').classes('text-xs text-gray-400')
        with ui.row().classes('justify-end w-full'):
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps')
    dlg.open()


# =========================================================
# DIALOG OBNOVENÍ DAT (zálohy — „Sankce k vystavení")
# =========================================================
def _potvrd_smaz_zaloha_dialog(zaloha: dict, user_name: str, refresh_list):
    """Potvrzení smazání RUČNÍHO bodu obnovy (automatické zálohy smazat nelze).
    Po smazání se jen překreslí seznam záloh v otevřeném dialogu (živá data zůstávají)."""
    cas = zaloha.get('vytvoreno')
    cas_txt = cas.strftime('%d.%m.%Y %H:%M') if hasattr(cas, 'strftime') else str(cas or '')
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 420px; max-width: 540px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('delete_forever', color='red').classes('text-2xl')
            ui.label('Smazat ruční bod obnovy?').classes('text-xl font-bold text-gray-800')
        ui.label(f'Ruční bod obnovy z {cas_txt} '
                 f'({zaloha.get("pocet_radku") or 0} řádků) bude nevratně odstraněn.') \
            .classes('text-sm text-gray-700 font-medium')
        ui.label('Smaže se jen tato záloha — aktuální data v sestavě ani ostatní zálohy '
                 'se nijak nezmění.').classes('text-sm text-gray-500')

        async def _potvrd():
            ok, err = await asyncio.to_thread(_smaz_zalohu, zaloha.get('id'))
            if err:
                ui.notify(f'Mazání se nezdařilo: {err}',
                          type='negative', position='top', timeout=8000)
                return
            if not ok:
                ui.notify('Bod obnovy se nepodařilo najít (možná už byl smazán).',
                          type='warning', position='top', timeout=5000)
            else:
                intranet_logger.log_activity(
                    user_name, 'Sankce',
                    f'Smazání ručního bodu obnovy #{zaloha.get("id")}')
                ui.notify('Ruční bod obnovy byl smazán.',
                          type='positive', position='top-right', timeout=4000)
            dlg.close()
            refresh_list()

        with ui.row().classes('w-full justify-end mt-2 gap-2'):
            ui.button('Zrušit', on_click=dlg.close).props('flat no-caps')
            ui.button('Smazat', icon='delete_forever', on_click=_potvrd) \
                .props('unelevated no-caps') \
                .classes('bg-red-600 hover:bg-red-700 text-white font-semibold '
                         'rounded-lg shadow-md px-5')
    dlg.open()


def _potvrd_hromadne_smazani_dialog(ids: list, user_name: str, refresh_list, vybrane: set):
    """Potvrzení HROMADNÉHO smazání záloh (jen hlavní administrátor) — smaže i
    automatické zálohy. Po smazání vyčistí výběr a překreslí seznam záloh."""
    n = len(ids)
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 420px; max-width: 540px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('delete_sweep', color='red').classes('text-2xl')
            ui.label('Smazat vybrané zálohy?').classes('text-xl font-bold text-gray-800')
        ui.label(f'Bude nevratně odstraněno označených záloh: {n} (včetně automatických). '
                 'Aktuální data v sestavě se nijak nezmění.') \
            .classes('text-sm text-gray-700 font-medium')

        async def _potvrd():
            pocet, err = await asyncio.to_thread(_smaz_zalohy_hromadne, ids, True)
            if err:
                ui.notify(f'Mazání se nezdařilo: {err}',
                          type='negative', position='top', timeout=8000)
                return
            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'Hromadné smazání záloh — {pocet} ks')
            ui.notify(f'Smazáno {pocet} záloh.',
                      type='positive', position='top-right', timeout=4000)
            vybrane.clear()
            dlg.close()
            refresh_list()

        with ui.row().classes('w-full justify-end mt-2 gap-2'):
            ui.button('Zrušit', on_click=dlg.close).props('flat no-caps')
            ui.button('Smazat', icon='delete_sweep', on_click=_potvrd) \
                .props('unelevated no-caps') \
                .classes('bg-red-600 hover:bg-red-700 text-white font-semibold '
                         'rounded-lg shadow-md px-5')
    dlg.open()


def _potvrd_obnova_dialog(zaloha: dict, user_name: str, refresh_fn, close_parent=None,
                          nazev: str = 'Sankce k vystavení'):
    """Potvrzení „Opravdu přehrát data?" — obnova přepíše celý přehled.
    Po potvrzení („Ano") se data přehrají, zavřou se oba dialogy a sestava se obnoví."""
    cas = zaloha.get('vytvoreno')
    cas_txt = cas.strftime('%d.%m.%Y %H:%M') if hasattr(cas, 'strftime') else str(cas or '')
    typ_lbl = _ZALOHA_TYP_LABEL.get(zaloha.get('typ'), zaloha.get('typ') or '')
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 440px; max-width: 580px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('restore', color='amber-8').classes('text-2xl')
            ui.label('Opravdu přehrát data?').classes('text-xl font-bold text-gray-800')
        ui.label(f'Záloha: {typ_lbl} z {cas_txt} '
                 f'({zaloha.get("pocet_radku") or 0} řádků).') \
            .classes('text-sm text-gray-700 font-medium')
        ui.label(f'Aktuální obsah sestavy „{nazev}" bude nahrazen daty z této '
                 'zálohy. Pro jistotu se současný stav před přehráním sám zazálohuje '
                 '(automatická záloha), takže obnovu lze vrátit zpět.') \
            .classes('text-sm text-gray-500')

        async def _potvrd():
            ok, cnt, err = await asyncio.to_thread(_obnov_zalohu, zaloha.get('id'), user_name)
            if err:
                ui.notify(f'Obnova se nezdařila: {err}',
                          type='negative', position='top', timeout=9000)
                return
            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'Obnova dat ({nazev}) ze zálohy #{zaloha.get("id")} — {cnt} řádků')
            ui.notify(f'Data byla obnovena ({cnt} řádků).',
                      type='positive', position='top-right', timeout=5000)
            dlg.close()
            if close_parent:
                close_parent()
            refresh_fn()

        with ui.row().classes('w-full justify-end mt-2 gap-2'):
            ui.button('Zrušit', on_click=dlg.close).props('flat no-caps')
            ui.button('Ano, přehrát', icon='restore', on_click=_potvrd) \
                .props('unelevated no-caps') \
                .classes('bg-amber-600 hover:bg-amber-700 text-white font-semibold '
                         'rounded-lg shadow-md px-5')
    dlg.open()


def _obnova_button(user_name: str, refresh_fn, text: str = None, je_hlavni_admin: bool = False,
                   tabulka: str = 'sankce_vystaveni', nazev: str = 'Sankce k vystavení'):
    """Tlačítko pro otevření dialogu obnovení dat ze zálohy. Bez textu = kompaktní
    ikonka (do lišty); s textem = popisné tlačítko (do prázdného stavu, kde je obnova
    hlavní akcí). Dostupné účetní i analytikovi; hlavní administrátor (`je_hlavni_admin`)
    navíc může zálohy hromadně mazat."""
    b = ui.button(text or '', icon='restore',
                  on_click=lambda: _otevri_obnova_dialog(user_name, refresh_fn, je_hlavni_admin,
                                                         tabulka, nazev))
    if text:
        b.props('outline color=teal no-caps').classes('font-semibold')
    else:
        b.props('outline color=teal dense')
    b.tooltip('Obnovit starší data ze zálohy nebo vytvořit ruční bod obnovení. '
              'Přehled se každé 4 hodiny automaticky zálohuje.')
    return b


def _otevri_obnova_dialog(user_name: str, refresh_fn, je_hlavni_admin: bool = False,
                          tabulka: str = 'sankce_vystaveni',
                          nazev: str = 'Sankce k vystavení'):
    """Dialog „Obnovení dat" pro jednu sestavu: seznam jejích záloh (automatické +
    ruční body obnovy) s možností přehrát data a tlačítkem pro ruční bod obnovy.
    Hlavní administrátor navíc může označit více záloh (i automatických) a smazat
    je najednou. Zálohy nejdou stahovat — slouží jen k obnovení."""
    vybrane = set()            # id záloh označených k hromadnému smazání (hlavní admin)
    stav_ui = {'btn_smaz': None}

    def _aktualizuj_smaz_btn():
        b = stav_ui['btn_smaz']
        if not b:
            return
        n = len(vybrane)
        b.set_text(f'Smazat vybrané ({n})')
        b.set_enabled(n > 0)

    with ui.dialog() as dlg, ui.card().classes('p-5 gap-3 rounded-2xl') \
            .style('min-width: 640px; max-width: 880px; max-height: 84vh; overflow-y: auto'):
        with ui.row().classes('items-center gap-2 w-full'):
            ui.icon('restore', color='teal').classes('text-2xl')
            ui.label('Obnovení dat — Sankce k vystavení') \
                .classes('text-xl font-bold text-gray-800')
            ui.space()
            ui.button(icon='close', on_click=dlg.close) \
                .props('flat round dense color=grey-7')
        ui.label('Přehled se každé 4 hodiny automaticky zálohuje (drží se posledních '
                 f'{_ZALOHA_AUTO_MAX} záloh, nejstarší se přepisuje). Kliknutím na '
                 '„Obnovit" přehrajete data z vybrané zálohy (nutné potvrzení). Zálohy '
                 'nelze stahovat, slouží jen k obnovení.') \
            .classes('text-xs text-gray-500 -mt-1')

        @ui.refreshable
        def _seznam():
            zalohy = _nacti_zalohy(tabulka)
            # z výběru zahoď id, která už neexistují (např. po prořezání auto záloh)
            vybrane.intersection_update({z.get('id') for z in zalohy})
            _aktualizuj_smaz_btn()
            if not zalohy:
                with ui.column().classes('items-center py-10 gap-2 w-full'):
                    ui.icon('history', size='3rem', color='grey-4')
                    ui.label('Zatím není k dispozici žádná záloha.') \
                        .classes('text-sm text-gray-400')
                return
            with ui.column().classes('w-full gap-0'):
                with ui.row().classes('w-full items-center text-xs font-bold '
                                      'text-gray-500 px-2 pb-1'):
                    if je_hlavni_admin:
                        ui.label('').classes('w-8')
                    ui.label('Datum a čas').classes('w-40')
                    ui.label('Typ').classes('w-44')
                    ui.label('Vytvořil').classes('flex-1')
                    ui.label('Řádků').classes('w-16 text-right')
                    ui.label('').classes('w-36')
                for z in zalohy:
                    cas = z.get('vytvoreno')
                    cas_txt = cas.strftime('%d.%m.%Y %H:%M') if hasattr(cas, 'strftime') \
                        else str(cas or '')
                    je_rucni = z.get('typ') == 'rucni'
                    typ_lbl = _ZALOHA_TYP_LABEL.get(z.get('typ'), z.get('typ') or '')
                    with ui.row().classes('w-full items-center px-2 py-1 '
                                          'hover:bg-gray-50 border-b border-gray-100'):
                        if je_hlavni_admin:
                            with ui.element('div').classes('w-8'):
                                cb = ui.checkbox(value=(z.get('id') in vybrane)).props('dense')

                                def _toggle(e, _id=z.get('id')):
                                    if e.value:
                                        vybrane.add(_id)
                                    else:
                                        vybrane.discard(_id)
                                    _aktualizuj_smaz_btn()
                                cb.on_value_change(_toggle)
                        ui.label(cas_txt).classes('w-40 text-sm text-gray-700 font-medium')
                        with ui.element('div').classes('w-44'):
                            ui.badge(typ_lbl) \
                                .props(f'color={"teal" if je_rucni else "blue-grey"}') \
                                .classes('text-xs px-2 py-1')
                        ui.label(z.get('vytvoril') or '—').classes('flex-1 text-sm text-gray-600')
                        ui.label(str(z.get('pocet_radku') or 0)) \
                            .classes('w-16 text-right text-sm text-gray-600')
                        with ui.row().classes('w-36 justify-end items-center gap-1 flex-nowrap'):
                            if je_rucni:
                                ui.button(icon='delete_outline',
                                          on_click=lambda _z=z: _potvrd_smaz_zaloha_dialog(
                                              _z, user_name, _seznam.refresh)) \
                                    .props('flat round dense color=red') \
                                    .tooltip('Smazat tento ruční bod obnovy')
                            ui.button('Obnovit', icon='restore',
                                      on_click=lambda _z=z: _potvrd_obnova_dialog(
                                          _z, user_name, refresh_fn, dlg.close, nazev)) \
                                .props('outline color=teal dense no-caps')
        _seznam()

        async def _novy_bod():
            _id, cnt, err = await asyncio.to_thread(_vytvor_zalohu, tabulka, 'rucni',
                                                   user_name, False)
            if err:
                ui.notify(f'Bod obnovení se nepodařilo vytvořit: {err}',
                          type='negative', position='top', timeout=8000)
                return
            intranet_logger.log_activity(user_name, 'Sankce',
                                         f'Ruční bod obnovy ({nazev}) — {cnt} řádků')
            ui.notify(f'Ruční bod obnovy vytvořen ({cnt} řádků).',
                      type='positive', position='top-right', timeout=4000)
            _seznam.refresh()

        def _smaz_vybrane():
            ids = sorted(vybrane)
            if not ids:
                return
            _potvrd_hromadne_smazani_dialog(ids, user_name, _seznam.refresh, vybrane)

        with ui.row().classes('w-full justify-between items-center mt-2'):
            with ui.row().classes('items-center gap-2'):
                ui.button('Vytvořit bod obnovení', icon='add_circle', on_click=_novy_bod) \
                    .props('unelevated no-caps') \
                    .classes('bg-teal-600 hover:bg-teal-700 text-white font-semibold '
                             'rounded-lg shadow-md px-5')
                if je_hlavni_admin:
                    stav_ui['btn_smaz'] = ui.button(
                        'Smazat vybrané (0)', icon='delete_sweep', on_click=_smaz_vybrane) \
                        .props('outline color=red no-caps') \
                        .tooltip('Smaže všechny zaškrtnuté zálohy najednou '
                                 '(včetně automatických). Pouze hlavní administrátor.')
                    _aktualizuj_smaz_btn()
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps')
    dlg.open()


# =========================================================
# IMPORTNÍ PANEL (jen analytik)
# =========================================================
def _otevri_import_dialog(tabulka: str, mapa: dict, cisla: set, user_name: str, refresh_fn,
                          pripoj_mode: bool = False):
    """Dialog pro nahrání listu DATA. Dva režimy:
      • pripoj_mode=False („Nahrát data") — zadá se období (OD/DO) a dávka období se
        NAHRADÍ (ručně zadané stavy/poznámky se zachovají přes row_hash);
      • pripoj_mode=True („Přidat k datům") — vybere se EXISTUJÍCÍ období (nebo nové) a
        jen se DOPLNÍ nové řádky ve stavu „Rozpracováno" (stará data se nepřepíšou).

    Bytes vybraného souboru si držíme my (`auto_upload` proběhne jen jednou), takže když
    chybí období, soubor se neztratí: stačí ho doplnit a kliknout na „Importovat"."""
    drzeny = {'raw': None, 'name': ''}   # poslední načtený soubor čekající na období

    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 480px; max-width: 560px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('group_add' if pripoj_mode else 'upload_file', color='primary').classes('text-2xl')
            ui.label('Přidat k existujícím datům' if pripoj_mode else 'Nahrát data (list DATA)') \
                .classes('text-xl font-bold text-gray-800')
        if pripoj_mode:
            ui.label('Vyberte období, ke kterému data patří (nebo vytvořte nové). Doplní se '
                     'jen NOVÉ řádky (noví dodavatelé / nové objednávky) ve stavu „Rozpracováno"; '
                     'stará data se nepřepíšou a co už v období je, se přeskočí.') \
                .classes('text-xs text-gray-500 -mt-1')
        else:
            ui.label('Zadejte období, za které data jsou — podle něj se pozná, co je nové. '
                     'Re-import stejného období dávku nahradí, ručně zadané poznámky' +
                     (' a stavy' if tabulka == 'sankce_vystaveni' else '') +
                     ' zůstanou zachovány.') \
                .classes('text-xs text-gray-500 -mt-1')

        # Období: v režimu PŘIDÁNÍ se vybírá z existujících (+ „Nové období"); v režimu
        # NAHRÁNÍ se zadává klasicky přes OD/DO.
        sel_obdobi = None
        NOVE_OBD = '__nove__'
        obd_mapa = {}
        if pripoj_mode:
            _obd_detail = _seznam_obdobi_detail(tabulka)
            obd_mapa = {o['obdobi']: (o['od'], o['do']) for o in _obd_detail}
            obd_options = {NOVE_OBD: '➕ Nové období (zadat datum)'}
            for _o in _obd_detail:
                obd_options[_o['obdobi']] = _o['obdobi']
            sel_obdobi = ui.select(
                obd_options,
                value=(_obd_detail[0]['obdobi'] if _obd_detail else NOVE_OBD),
                label='Období') \
                .props('outlined dense options-dense').classes('w-full')

        with ui.row().classes('items-end gap-3 w-full') as row_datum:
            inp_od = ui.input('Období OD').props('type=date outlined dense').classes('flex-1')
            inp_do = ui.input('Období DO').props('type=date outlined dense').classes('flex-1')
        hint_datum = ui.label('Necháte-li prázdné, zkusím období načíst z názvu souboru.') \
            .classes('text-xs text-gray-400 -mt-1')

        # Dropdown řídí, jestli jsou datová pole vidět (jen v režimu přidání).
        if sel_obdobi is not None:
            def _on_obdobi_change(e):
                je_nove = (e.value == NOVE_OBD)
                row_datum.set_visibility(je_nove)
                hint_datum.set_visibility(je_nove)
            sel_obdobi.on_value_change(_on_obdobi_change)
            _je_nove0 = (sel_obdobi.value == NOVE_OBD)
            row_datum.set_visibility(_je_nove0)
            hint_datum.set_visibility(_je_nove0)

        async def _zpracuj(raw: bytes, name: str):
            """Zjistí období (z výběru u přidání, jinak z polí/názvu souboru) a naimportuje
            držené bytes. Když chybí období, soubor podrží a vyzve k jeho doplnění."""
            if sel_obdobi is not None and sel_obdobi.value and sel_obdobi.value != NOVE_OBD:
                # přidání k už existujícímu období — datum vezmeme z něj
                obdobi = sel_obdobi.value
                od_iso, do_iso = obd_mapa.get(obdobi, ('', ''))
            else:
                # nové období — datum z polí, jinak zkus z názvu souboru
                od_iso = (inp_od.value or '').strip()
                do_iso = (inp_do.value or '').strip()
                if not (od_iso and do_iso):
                    p_od, p_do = _parse_obdobi_z_nazvu(name)
                    od_iso = od_iso or p_od
                    do_iso = do_iso or p_do
                if not (od_iso and do_iso):
                    drzeny['raw'] = raw
                    drzeny['name'] = name
                    _vyzva = ('Vyberte období, nebo doplňte datum OD i DO'
                              if pripoj_mode else 'Doplňte období OD i DO')
                    stav_lbl.set_text(f'Soubor „{name}" je načten. {_vyzva} '
                                      'a klikněte na „Importovat".')
                    stav_lbl.set_visibility(True)
                    btn_import.set_visibility(True)
                    ui.notify(f'{_vyzva} a klikněte na „Importovat" '
                              '(nepodařilo se ho odvodit z názvu souboru).',
                              type='warning', timeout=7000)
                    return
                obdobi = _obdobi_label(od_iso, do_iso)

            pripoj = pripoj_mode
            stav_pokrok = {'f': 0.0}
            kol_dlg, kruh, kol_popisek = prekryv_kolecko(f'Importuji {name}…')
            dlg.close()             # formulář pryč, ať kolečko svítí na čistém pozadí
            kol_dlg.open()

            def _tik():
                proc = stav_pokrok['f'] * 100
                kruh.set_value(proc)
                kol_popisek.set_text(f'{proc:.0f} %')

            casovac = ui.timer(0.2, _tik)
            try:
                count, skipped, err = await asyncio.to_thread(
                    _importuj_sync, raw, tabulka, mapa, cisla, obdobi, od_iso, do_iso,
                    user_name, pripoj, lambda f: stav_pokrok.update(f=f))
            finally:
                casovac.cancel()
                kol_dlg.close()
            if err:
                dlg.open()          # zpět na formulář, ať lze import opravit a opakovat
                ui.notify(f'Import se nezdařil: {err}', type='negative', timeout=10000)
                return

            if pripoj and count == 0:
                # nic nového — podrž soubor, ať lze upravit období a zkusit znovu
                drzeny['raw'] = raw
                drzeny['name'] = name
                dlg.open()
                stav_lbl.set_text(f'Soubor „{name}": žádný nový řádek — vše už v období '
                                  f'{obdobi} je (přeskočeno {skipped}). Zkontrolujte období.')
                stav_lbl.set_visibility(True)
                btn_import.set_visibility(True)
                ui.notify('Nepřidán žádný nový řádek — vše z tohoto souboru už v období '
                          f'{obdobi} je (přeskočeno {skipped}).',
                          type='warning', position='top', timeout=8000)
                return

            # Zamítnuté: automaticky nastav nově naimportované období jako zamčené
            if tabulka == 'sankce_zamitnute':
                _uloz_zamcene_obdobi(obdobi)

            if pripoj:
                zprava = (f'Přidáno {count} nových řádků (stav „Rozpracováno") k období {obdobi}.')
                if skipped:
                    zprava += f' Přeskočeno {skipped} již existujících.'
                intranet_logger.log_activity(
                    user_name, 'Sankce',
                    f'Doplnění dodavatelů ({_SESTAVA_IMPORT[tabulka]["nazev"]}) – období '
                    f'{obdobi}: +{count} řádků (přeskočeno {skipped})')
            else:
                zprava = f'Import dokončen — období {obdobi}, načteno {count} řádků.'
                intranet_logger.log_activity(
                    user_name, 'Sankce',
                    f'Import {_SESTAVA_IMPORT[tabulka]["nazev"]} '
                    f'– období {obdobi}: {count} řádků')
            ui.notify(zprava, type='positive', position='top-right', timeout=6000)
            drzeny['raw'] = None
            dlg.close()
            refresh_fn()

        async def _on_upload(e):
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
            await _zpracuj(raw, getattr(e, 'name', '') or drzeny['name'])

        async def _on_import_click():
            if not drzeny['raw']:
                ui.notify('Nejdřív vyberte soubor .xlsx / .xlsb.', type='warning')
                return
            await _zpracuj(drzeny['raw'], drzeny['name'])

        up = ui.upload(on_upload=_on_upload, auto_upload=True, max_file_size=50_000_000,
                       label='Vybrat soubor .xlsx / .xlsb') \
            .props('accept=.xlsx,.xlsb').classes('w-full')

        stav_lbl = ui.label('').classes('text-xs text-amber-700 font-medium')
        stav_lbl.set_visibility(False)

        with ui.row().classes('w-full justify-end mt-1 gap-2'):
            btn_import = ui.button('Importovat', icon='cloud_upload', on_click=_on_import_click) \
                .props('unelevated no-caps') \
                .classes('bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-lg shadow-md px-5')
            btn_import.set_visibility(False)
            ui.button('Zavřít', on_click=dlg.close).props('flat no-caps')
    dlg.open()


def _import_button(tabulka: str, mapa: dict, cisla: set, user_name: str, refresh_fn):
    """Elegantní tlačítko „Nahrát data" (vpravo nahoře) — otevře import dialog
    v režimu nahrání (nahradí dávku období)."""
    ui.button('Nahrát data', icon='upload_file',
              on_click=lambda: _otevri_import_dialog(tabulka, mapa, cisla, user_name, refresh_fn)) \
        .props('unelevated no-caps') \
        .classes('bg-blue-600 hover:bg-blue-700 text-white font-semibold rounded-lg shadow-md px-5')


def _pripoj_button(tabulka: str, mapa: dict, cisla: set, user_name: str, refresh_fn):
    """Tlačítko „Přidat k datům" (vedle „Nahrát data") — import dalších dodavatelů
    k existujícímu období; nové řádky spadnou do stavu „Rozpracováno"."""
    ui.button('Přidat k datům', icon='group_add',
              on_click=lambda: _otevri_import_dialog(tabulka, mapa, cisla, user_name,
                                                     refresh_fn, pripoj_mode=True)) \
        .props('unelevated no-caps') \
        .classes('bg-teal-600 hover:bg-teal-700 text-white font-semibold rounded-lg shadow-md px-5') \
        .tooltip('Doplní k vybranému období jen nové dodavatele/řádky ve stavu „Rozpracováno". '
                 'Stávající data se nepřepíšou.')


# =========================================================
# MAZÁNÍ DAT (jen analytik) — výběr období / vše, s potvrzením
# =========================================================
def _otevri_smazat_dialog(tabulka: str, nazev: str, user_name: str, refresh_fn):
    """Dialog před nevratným smazáním dat sestavy — lze zvolit konkrétní období,
    nebo všechna data. Výběr + tlačítko „Smazat" je zároveň potvrzení."""
    obdobi_list = _seznam_obdobi(tabulka)
    rucni_txt = {'sankce_vystaveni': ' a ručně zadané stavy/poznámky.',
                 'sankce_nedodavky': ' a vyjádření nákupčích k nedodávkám.'}.get(
        tabulka, ' a ručně zadané poznámky.')
    VSE = '(všechna období)'

    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 460px; max-width: 560px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('warning', color='red').classes('text-2xl')
            ui.label('Smazat data sestavy').classes('text-xl font-bold text-gray-800')
        ui.label(f'Sestava „{nazev}". Vyberte, co se má nevratně smazat — celá sestava, '
                 'nebo jen jedno období. Smaže se i historie změn (👁)' +
                 rucni_txt) \
            .classes('text-sm text-gray-600')

        sel = ui.select([VSE] + obdobi_list, value=VSE, label='Co smazat') \
            .props('outlined dense options-dense').classes('w-full')

        warn = ui.label('').classes('text-sm font-medium text-red-700')

        def _refresh_warn():
            if sel.value == VSE:
                warn.set_text('⚠ Smaže VŠECHNA data sestavy (všechna období).')
            else:
                warn.set_text(f'⚠ Smaže pouze období „{sel.value}".')
        sel.on_value_change(lambda e: _refresh_warn())
        _refresh_warn()

        async def _potvrd():
            obd = None if sel.value == VSE else sel.value
            pocet, err = await asyncio.to_thread(_smaz_data, tabulka, obd)
            if err:
                ui.notify(f'Mazání se nezdařilo: {err}', type='negative', timeout=10000)
                return
            # Zamítnuté: zruš globálně zamčené období, smazali-li jsme vše nebo právě jeho
            if tabulka == 'sankce_zamitnute' and (obd is None or _ziskej_zamcene_obdobi() == obd):
                _uloz_zamcene_obdobi('')
            kde = 'všechna data' if obd is None else f'období {obd}'
            intranet_logger.log_activity(user_name, 'Sankce',
                                         f'Smazání ({nazev}) – {kde}: {pocet} řádků')
            ui.notify(f'Smazáno {pocet} řádků sestavy „{nazev}" ({kde}).',
                      type='positive', position='top-right', timeout=6000)
            dlg.close()
            refresh_fn()

        with ui.row().classes('w-full justify-end mt-2 gap-2'):
            ui.button('Zrušit', on_click=dlg.close).props('flat no-caps')
            ui.button('Smazat', icon='delete_forever', on_click=_potvrd) \
                .props('unelevated no-caps') \
                .classes('bg-red-600 hover:bg-red-700 text-white font-semibold rounded-lg shadow-md px-5')
    dlg.open()


def _smazat_button(tabulka: str, nazev: str, user_name: str, refresh_fn):
    """Tlačítko „Vymazat data" (vpravo nahoře) — otevře dialog s výběrem období/vše."""
    ui.button('Vymazat data', icon='delete_forever',
              on_click=lambda: _otevri_smazat_dialog(tabulka, nazev, user_name, refresh_fn)) \
        .props('outline color=red dense no-caps') \
        .tooltip('Smaže vybrané období nebo všechna naimportovaná data této sestavy')


# =========================================================
# MAZÁNÍ JEDNOTLIVÉHO ŘÁDKU (Delete / kontextové menu) — s potvrzením
# =========================================================
def _otevri_smazat_radky_dialog(tabulka: str, radek_ids: list, popis: str,
                                user_name: str, refresh_fn):
    """Potvrzovací dialog před smazáním jednoho NEBO více řádků (klávesa Delete
    nebo pravým tlačítkem → „Smazat tento řádek" / „Smazat označené")."""
    nazev = 'Sankce k vystavení' if tabulka == 'sankce_vystaveni' else 'Zamítnuté dodávky'
    n = len(radek_ids)
    je_vic = n > 1
    with ui.dialog() as dlg, ui.card().classes('p-6 rounded-2xl gap-3') \
            .style('min-width: 420px; max-width: 520px'):
        with ui.row().classes('items-center gap-2'):
            ui.icon('delete_forever', color='red').classes('text-2xl')
            ui.label('Opravdu smazat označené řádky?' if je_vic else 'Opravdu smazat tento řádek?') \
                .classes('text-xl font-bold text-gray-800')
        if je_vic:
            ui.label(f'Bude nevratně odstraněno {n} řádků ze sestavy „{nazev}" '
                     'včetně jejich historie změn.').classes('text-sm text-gray-700 font-medium')
        else:
            if popis.strip(' –'):
                ui.label(popis).classes('text-sm text-gray-700 font-medium')
            ui.label(f'Řádek bude nevratně odstraněn ze sestavy „{nazev}" včetně své historie změn.') \
                .classes('text-sm text-gray-500')

        async def _potvrd():
            pocet, err = await asyncio.to_thread(_smaz_radky, tabulka, radek_ids)
            if err:
                ui.notify(f'Mazání se nezdařilo: {err}', type='negative', timeout=8000)
                return
            if not pocet:
                ui.notify('Řádky se nepodařilo najít (možná už byly smazány).', type='warning')
                dlg.close()
                refresh_fn()
                return
            intranet_logger.log_activity(
                user_name, 'Sankce',
                (f'Smazání {pocet} řádků ({nazev})' if pocet > 1
                 else f'Smazání řádku ({nazev}) #{radek_ids[0]}'))
            ui.notify(f'Smazáno {pocet} řádků.' if pocet > 1 else 'Řádek byl smazán.',
                      type='positive', position='top-right', timeout=4000)
            dlg.close()
            refresh_fn()

        with ui.row().classes('w-full justify-end mt-2 gap-2'):
            ui.button('Zrušit', on_click=dlg.close).props('flat no-caps')
            ui.button('Smazat označené' if je_vic else 'Smazat', icon='delete_forever',
                      on_click=_potvrd) \
                .props('unelevated no-caps') \
                .classes('bg-red-600 hover:bg-red-700 text-white font-semibold rounded-lg shadow-md px-5')
    dlg.open()


def _grid_mazani_js(tabulka: str) -> dict:
    """Vrací grid-options callbacky (`:onCellKeyDown` + `:onCellContextMenu`),
    které pošlou do Pythonu event 'sankce_radek_del' s polem `ids`. Delete smaže
    OZNAČENÉ řádky (zaškrtnuté vlevo), jinak zaměřený řádek; pravé tlačítko nabídne
    „Smazat označené (N)" (jsou-li nějaké) a „Smazat tento řádek". Připnutý součtový
    řádek „Celkem" (bez id) se ignoruje."""
    t = json.dumps(tabulka)  # bezpečný JS literál názvu tabulky
    # payload pro 1 řádek (s popisem) a pro N označených řádků
    payload1 = ("function(d){return{tabulka:" + t + ",ids:[d.id],"
                "popis:((d.jmeno_dodavatele||'')+(d.nazev_zbozi?(' – '+d.nazev_zbozi):''))};}")
    sel_ids = ("function(api){var s=(api&&api.getSelectedRows)?api.getSelectedRows():[];"
               "return s.filter(function(r){return r&&r.id;}).map(function(r){return r.id;});}")
    on_key = (
        "function(p){"
        "var e=p.event;if(!e)return;"
        "if(e.key!=='Delete'&&e.key!=='Del')return;"
        "if(p.node&&p.node.rowPinned)return;"
        "if(p.api&&p.api.getEditingCells&&p.api.getEditingCells().length)return;"
        "var ids=(" + sel_ids + ")(p.api);"
        "if(ids.length>0){e.preventDefault();"
        "emitEvent('sankce_radek_del',{tabulka:" + t + ",ids:ids,popis:''});return;}"
        "var d=p.data||{};if(!d.id)return;"
        "e.preventDefault();"
        "emitEvent('sankce_radek_del',(" + payload1 + ")(d));"
        "}"
    )
    on_ctx = (
        "function(p){"
        "if(p.node&&p.node.rowPinned)return;"
        "var d=p.data||{};if(!d.id)return;"
        "var ev=p.event;"  # nativní menu potlačí grid-option preventDefaultOnContextMenu
        "var ids=(" + sel_ids + ")(p.api);"
        "var old=document.getElementById('sankce-ctx-menu');if(old)old.remove();"
        "var x=ev?ev.clientX:0,y=ev?ev.clientY:0;"
        "var m=document.createElement('div');m.id='sankce-ctx-menu';"
        "m.style.cssText='position:fixed;z-index:99999;background:#fff;border:1px solid #e5e7eb;"
        "box-shadow:0 10px 28px rgba(0,0,0,.18);border-radius:10px;padding:4px;min-width:200px;';"
        "m.style.left=x+'px';m.style.top=y+'px';"
        "function zavri(){m.remove();document.removeEventListener('mousedown',ven,true);"
        "document.removeEventListener('keydown',esc,true);}"
        "function ven(e2){if(!m.contains(e2.target))zavri();}"
        # preventDefault: desktopová aplikace pak ESC nebere jako „ukončit aplikaci“
        "function esc(e2){if(e2.key==='Escape'){e2.preventDefault();zavri();}}"
        "function pridej(text,payload){"
        "var it=document.createElement('div');it.textContent=text;"
        "it.style.cssText='padding:8px 12px;cursor:pointer;border-radius:7px;color:#b91c1c;"
        "font-weight:600;font-size:14px;white-space:nowrap;';"
        "it.onmouseenter=function(){it.style.background='#fee2e2';};"
        "it.onmouseleave=function(){it.style.background='transparent';};"
        "it.onclick=function(){emitEvent('sankce_radek_del',payload);zavri();};"
        "m.appendChild(it);}"
        "if(ids.length>0){pridej('\U0001f5d1  Smazat označené ('+ids.length+')',"
        "{tabulka:" + t + ",ids:ids,popis:''});}"
        "pridej('\U0001f5d1  Smazat tento řádek',(" + payload1 + ")(d));"
        "document.body.appendChild(m);"
        "var r=m.getBoundingClientRect();"
        "if(r.right>window.innerWidth)m.style.left=(window.innerWidth-r.width-6)+'px';"
        "if(r.bottom>window.innerHeight)m.style.top=(window.innerHeight-r.height-6)+'px';"
        "setTimeout(function(){document.addEventListener('mousedown',ven,true);"
        "document.addEventListener('keydown',esc,true);},0);"
        "}"
    )
    # preventDefaultOnContextMenu = AG Grid sám potlačí nativní menu prohlížeče
    # (ruční preventDefault v callbacku nestačí – jiný/pasivní listener).
    return {'preventDefaultOnContextMenu': True,
            ':onCellKeyDown': on_key, ':onCellContextMenu': on_ctx}


def _zaregistruj_mazani_radku(user_name, vsechna_prava):
    """Jednorázově (na klienta) zaregistruje obsluhu mazání jednotlivých řádků
    spouštěnou z gridu (event 'sankce_radek_del' z injectnutého JS). Mazat smí
    jen analytik / 'vse'; sám handler oprávnění ještě jednou ověří."""
    try:
        if app.storage.client.get('_sankce_radek_del_on'):
            return
        app.storage.client['_sankce_radek_del_on'] = True
    except Exception:
        # Mimo klientský kontext (např. detached background task) NEregistrujeme —
        # jinak by ui.on() navěsil duplicitní listener na persistentní layout a
        # klient by hlásil „Event listeners changed after initial definition".
        return

    ma_vse = 'vse' in vsechna_prava
    je_analytik = ma_vse or 'sankce_analytik' in vsechna_prava

    def _on_del(e):
        a = e.args
        if isinstance(a, (list, tuple)):
            a = a[0] if a else None
        if not isinstance(a, dict):
            return
        if not je_analytik:
            ui.notify('Nemáte oprávnění mazat data.', type='warning')
            return
        tabulka = a.get('tabulka')
        ids = a.get('ids')
        if ids is None and a.get('id') is not None:
            ids = [a.get('id')]
        cisla = []
        for x in (ids or []):
            try:
                cisla.append(int(x))
            except (TypeError, ValueError):
                pass
        refresh_fn = {'sankce_zamitnute': _vykresli_zamitnute.refresh,
                      'sankce_vystaveni': _vykresli_vystaveni.refresh,
                      'sankce_nedodavky': _vykresli_nedodavky.refresh}.get(tabulka)
        if not refresh_fn or not cisla:
            return
        _otevri_smazat_radky_dialog(tabulka, cisla, a.get('popis') or '', user_name, refresh_fn)

    ui.on('sankce_radek_del', _on_del)


def _col_poradi() -> dict:
    """Levý připnutý sloupec „Poř. č." — TRVALÉ naše pořadové číslo (rok+pořadí,
    např. 202600001), přidělené při importu a uložené v DB (sloupec nase_cislo).
    Slouží i jako variabilní symbol na výzvě k vystavení sankce."""
    return {'headerName': 'Poř. č.', 'field': 'nase_cislo', 'colId': '_poradi',
            'width': 104, 'minWidth': 96, 'maxWidth': 130, 'pinned': 'left',
            'sortable': True, 'editable': False, 'resizable': False, 'filter': False,
            'suppressSizeToFit': True, 'suppressAutoSize': True,
            'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px',
                          'color': '#334155', 'fontWeight': '600', 'textAlign': 'center'},
            'headerTooltip': 'Naše pořadové číslo (trvalé; variabilní symbol)'}


def _col_chat() -> dict:
    """Levý připnutý sloupec „💬" — indikátor diskuze k případu (klik otevře chat)."""
    return {'headerName': '', 'field': '_chat', 'width': 50, 'minWidth': 50, 'maxWidth': 56,
            'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
            'filter': False, 'suppressSizeToFit': True, 'suppressAutoSize': True,
            ':cellRenderer': _CHAT_RENDERER,
            'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
            'headerTooltip': 'Diskuze k případu (chat)'}


# =========================================================
# DIALOG CHATU (diskuze k případu)
# =========================================================
def _otevri_chat(tabulka, row_hash, popis, user_id, user_name, on_badge,
                 muze_mazat_vse=False, prava_navic=()):
    """Okno diskuze k jednomu případu. `on_badge()` překreslí indikátor v gridu.
    Vlákno se otevřením označí jako přečtené; dokud je okno otevřené, nové zprávy
    se průběžně dotahují (~5 s). `muze_mazat_vse` = smí mazat i cizí zprávy."""
    _oznac_precteno(tabulka, row_hash, user_id)
    on_badge()
    stav = {'max_id': _chat_max_id(tabulka, row_hash)}
    cekajici = []                      # [(nazev, cesta)] – vybrané, zatím neodeslané přílohy

    def _smaz(z):
        async def _potvrd():
            with ui.dialog() as d, ui.card():
                ui.label('Opravdu smazat tuto zprávu?').classes('text-sm')
                with ui.row().classes('w-full justify-end gap-2'):
                    ui.button('Zrušit', on_click=lambda: d.submit(False)).props('flat')
                    ui.button('Smazat', on_click=lambda: d.submit(True)) \
                        .props('unelevated color=negative')
            if await d:
                if _smaz_chat(tabulka, row_hash, z.get('id'), user_id, muze_mazat_vse):
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Smazán komentář ({tabulka}) #{row_hash[:8]}')
                    _vykresli()
                    on_badge()
                else:
                    ui.notify('Zprávu se nepodařilo smazat.', type='negative')
        return _potvrd

    def _priloha(z, moje):
        """Příloha v bublině: náhled (obrázek / 1. strana PDF / hlavička .eml)
        + odkaz na stažení. U ostatních typů jen ikona a název.

        Vše je zastropované na `_PRILOHA_SIRKA`; dlouhé řetězce (e-mailová adresa,
        název souboru) se ořezávají inline stylem — samotný `truncate` nestačí,
        flex položka se bez `min-width:0` roztáhne na obsah a přeteče bublinu.
        Plná hodnota zůstává v tooltipu.
        """
        cesta = z['soubor_cesta']
        nazev = z.get('soubor_nazev') or os.path.basename(cesta)
        ext = os.path.splitext(cesta)[1].lower()
        url = f'/{SANKCE_PRILOHY_DIR}/{os.path.basename(cesta)}'
        barva = 'color:#dbeafe' if moje else 'color:#475569'
        oriz = ('min-width:0;max-width:100%;overflow:hidden;'
                'text-overflow:ellipsis;white-space:nowrap;')

        def _radek(text, styl=''):
            ui.label(text).classes('text-xs w-full').style(oriz + barva + ';' + styl) \
                .tooltip(text)

        with ui.column().classes('gap-1 mt-1').style(
                f'{_PRILOHA_SIRKA};min-width:0;overflow:hidden'):
            if ext in _PRILOHA_OBRAZKY:
                ui.image(url).classes('rounded-lg cursor-pointer') \
                    .style('width:100%;max-height:200px') \
                    .on('click', lambda: ui.navigate.to(url, new_tab=True))
            elif ext == '.pdf' and os.path.isfile(cesta + '.nahled.png'):
                ui.image(url + '.nahled.png').classes('rounded-lg cursor-pointer bg-white') \
                    .style('width:100%;max-height:200px;object-fit:contain') \
                    .on('click', lambda: ui.navigate.to(url, new_tab=True))
            elif ext == '.eml':
                od, predmet, kdy_ = _eml_hlavicka(cesta)
                if predmet or od:
                    bg = ('background:rgba(255,255,255,.18)' if moje else 'background:#fff')
                    with ui.column().classes('rounded-lg px-2 py-1 gap-0 w-full') \
                            .style(f'{bg};min-width:0;overflow:hidden'):
                        _radek(predmet or '(bez předmětu)', 'font-weight:600')
                        if od:
                            _radek(f'Od: {od}')
                        if kdy_:
                            _radek(kdy_)
            ikona = {'.pdf': 'picture_as_pdf', '.eml': 'mail', '.msg': 'mail',
                     '.xlsx': 'table_chart', '.xls': 'table_chart',
                     '.docx': 'description', '.doc': 'description'}.get(ext, 'image')
            with ui.row().classes('items-center gap-1 no-wrap w-full') \
                    .style('min-width:0;overflow:hidden'):
                ui.icon(ikona, size='1rem').style(barva + ';flex:none')
                ui.link(nazev, url).classes('text-xs underline') \
                    .style(oriz + barva + ';display:block;flex:1 1 auto') \
                    .props('target=_blank').tooltip(nazev)

    def _bublina(z):
        zdedeno = z.get('_zdedeno')          # zpráva z tiketu, ze kterého byl tenhle předán
        moje = (z.get('user_id') == user_id) and not zdedeno
        muze_smazat = (moje or muze_mazat_vse) and not zdedeno
        cas = z.get('kdy')
        cas_txt = cas.strftime('%d.%m.%Y %H:%M') if hasattr(cas, 'strftime') else str(cas or '')
        with ui.row().classes('w-full items-center group ' +
                              ('justify-end' if moje else 'justify-start')):
            if moje and muze_smazat:
                ui.button(icon='delete', on_click=_smaz(z)) \
                    .props('flat round dense size=sm color=grey-6') \
                    .classes('opacity-0 group-hover:opacity-100').tooltip('Smazat zprávu')
            with ui.column().classes('gap-0').style('max-width:78%'):
                if not moje:
                    with ui.row().classes('items-center gap-1 px-1 no-wrap'):
                        ui.label(z.get('jmeno') or '—').classes('text-xs font-semibold text-gray-600')
                        if zdedeno:
                            rh_z = _s(z.get('row_hash'))
                            ui.label(f'z tiketu {zdedeno}') \
                                .classes('text-gray-500 bg-gray-100 rounded px-1 underline '
                                         'cursor-pointer hover:bg-blue-50 hover:text-blue-700') \
                                .style('font-size:10px') \
                                .tooltip('Zobrazit náhled tiketu') \
                                .on('click', lambda p=rh_z: _nahled_tiketu(int(p[1:]))
                                    if p[1:].isdigit() else None)
                bg = ('background:#f8fafc;color:#475569;border:1px dashed #cbd5e1' if zdedeno
                      else 'background:#2563eb;color:#fff' if moje
                      else 'background:#f1f5f9;color:#1e293b')
                with ui.element('div').classes('rounded-2xl px-3 py-2').style(bg):
                    if (z.get('zprava') or '').strip():
                        ui.label(z['zprava']).classes('text-sm') \
                            .style('white-space:pre-wrap;word-break:break-word')
                    if z.get('soubor_cesta'):
                        _priloha(z, moje)
                ui.label(cas_txt).classes('text-gray-400 px-1 ' + ('self-end' if moje else '')) \
                    .style('font-size:10px')
            if not moje and muze_smazat:
                ui.button(icon='delete', on_click=_smaz(z)) \
                    .props('flat round dense size=sm color=grey-6') \
                    .classes('opacity-0 group-hover:opacity-100').tooltip('Smazat zprávu')

    with ui.dialog() as dlg, ui.card().classes('p-0 rounded-2xl gap-0') \
            .style('min-width:560px;max-width:680px'):
        with ui.row().classes('items-center gap-2 px-5 pt-4 pb-2 w-full'):
            ui.icon('forum', color='primary').classes('text-2xl')
            with ui.column().classes('gap-0'):
                ui.label('Diskuze k případu').classes('text-lg font-bold text-gray-800')
                if popis.strip(' –'):
                    ui.label(popis).classes('text-xs text-gray-500')
            ui.space()
            ui.button(icon='close', on_click=dlg.close).props('flat round dense color=grey-7')
        ui.separator()
        box = ui.scroll_area().classes('w-full').style('height:46vh')

        def _vykresli(scroll=False):
            zpravy = _nacti_chat_zpravy(tabulka, row_hash)
            # jen vlastní vlákno – zděděné zprávy nesmí rozhodit polling proti _chat_max_id
            stav['max_id'] = max([z['id'] for z in zpravy if not z.get('_zdedeno')] or [0])
            box.clear()
            with box:
                with ui.column().classes('w-full gap-2 px-3 py-2'):
                    if not zpravy:
                        with ui.column().classes('items-center w-full py-10 gap-2'):
                            ui.icon('chat_bubble_outline', size='2.5rem', color='grey-4')
                            ui.label('Zatím tu nikdo nic nenapsal.').classes('text-sm text-gray-400')
                    for z in zpravy:
                        _bublina(z)
            if scroll:
                ui.timer(0.05, lambda: box.scroll_to(percent=1.0), once=True)

        ui.separator()
        with ui.row().classes('w-full items-end gap-2 px-4 py-3'):
            inp = ui.textarea(placeholder='Napiš zprávu… (Ctrl+Enter odešle)') \
                .props('outlined autogrow dense input-style=max-height:120px').classes('flex-1')

            async def _send():
                """Odešle text a/nebo čekající přílohy. Jedna příloha = jedna zpráva
                (tak je postavené schéma); text se přilepí k první z nich."""
                txt = (inp.value or '').strip()
                if not txt and not cekajici:
                    return
                davka = list(cekajici)
                cekajici.clear()
                ulozeno = 0
                if davka:
                    for i, (nazev, cesta) in enumerate(davka):
                        if _pridej_chat(tabulka, row_hash, user_id, user_name,
                                        txt if i == 0 else '', nazev, cesta):
                            ulozeno += 1
                            intranet_logger.log_activity(
                                user_name, 'Sankce',
                                f'Příloha v chatu ({tabulka}) #{row_hash[:8]}: {nazev}')
                        else:
                            _smaz_soubor_prilohy(cesta)
                elif _pridej_chat(tabulka, row_hash, user_id, user_name, txt):
                    ulozeno = 1
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Chat ({tabulka}) #{row_hash[:8]}')
                if not ulozeno:
                    ui.notify('Zprávu se nepodařilo uložit.', type='negative')
                    _vykresli_cekajici()
                    return
                inp.value = ''
                _vykresli_cekajici()
                _vykresli(scroll=True)
                on_badge()
                # „cinkni" do zvonečku všem s právy na tuto sestavu (kromě autora)
                asyncio.create_task(asyncio.to_thread(
                    _notifikuj_novy_komentar, tabulka, row_hash,
                    user_id, user_name, popis, tuple(prava_navic or ())))

            async def _nahraj(e):
                """Soubor se uloží na disk hned (ať uživatel zná chybu typu/velikosti
                okamžitě), ale do chatu jde až odesláním. Neodeslané se uklidí
                při odebrání nebo při zavření okna."""
                try:
                    nazev, cesta = _uloz_prilohu(e.file.name, await e.file.read())
                except ValueError as ex:
                    ui.notify(str(ex), type='negative')
                    return
                except Exception as ex:
                    ui.notify(f'Přílohu se nepodařilo uložit: {ex}', type='negative')
                    return
                cekajici.append((nazev, cesta))
                upl.reset()
                _vykresli_cekajici()

            def _zahod(polozka):
                if polozka in cekajici:
                    cekajici.remove(polozka)
                _smaz_soubor_prilohy(polozka[1])
                _vykresli_cekajici()

            inp.on('keydown.ctrl.enter', _send)
            ui.button(icon='send', on_click=_send).props('round unelevated color=primary') \
                .tooltip('Odeslat (Ctrl+Enter)')

        # Fronta vybraných, dosud neodeslaných příloh
        cekajici_box = ui.row().classes('w-full px-4 gap-1 items-center')

        def _vykresli_cekajici():
            cekajici_box.clear()
            with cekajici_box:
                for polozka in cekajici:
                    ui.chip(polozka[0][:40], icon='attach_file', removable=True,
                            on_value_change=lambda _, p=polozka: _zahod(p)) \
                        .props('dense outline color=primary').tooltip(polozka[0])

        with ui.row().classes('w-full px-4 pb-3'):
            # on_rejected: prohlížeč soubor mimo `accept` / nad limit zahodí potichu
            upl = ui.upload(label='Přidat přílohu (PNG, JPG, PDF, XLSX, DOCX, EML, MSG — max 15 MB)',
                            on_upload=_nahraj, auto_upload=True, multiple=True,
                            max_file_size=PRILOHA_MAX_BYTU,
                            on_rejected=lambda: ui.notify(
                                'Soubor je větší než 15 MB nebo má nepodporovaný typ.',
                                type='warning')) \
                .props(f'accept="{",".join(PRILOHA_POVOLENE)}" flat dense color=blue-grey') \
                .classes('w-full')

        _vykresli(scroll=True)

        async def _tick():
            if not dlg.value:          # dialog zavřen → nic nedělej
                return
            try:
                # dotaz ve vlákně — polling neblokuje event loop
                novy = await asyncio.to_thread(_chat_max_id, tabulka, row_hash)
                if not dlg.value:      # dialog se mezitím zavřel
                    return
                if novy != stav['max_id']:
                    await asyncio.to_thread(_oznac_precteno, tabulka, row_hash, user_id)
                    _vykresli(scroll=True)
                    on_badge()
            except Exception:
                pass
        chat_timer = ui.timer(5.0, _tick)
        # po zavření okna polling zastav (jinak by běžel dál na pozadí)
        def _zavri():
            chat_timer.cancel()
            for _, _c in cekajici:        # neodeslané přílohy neplní disk
                _smaz_soubor_prilohy(_c)
            cekajici.clear()
        dlg.on('hide', _zavri)
    dlg.open()


# =========================================================
# POHLED: ZAMÍTNUTÉ DODÁVKY DODAVATELEM
# =========================================================
def _col_defs_zamitnute(muze_psat_pozn: bool) -> list:
    # Poznámku smí psát Nákup, ale NIKDY na připnutém řádku „Celkem" (nemá id).
    _edit = ("function(p){return %s && !(p.node&&p.node.rowPinned);}"
             % ('true' if muze_psat_pozn else 'false'))
    cols = [
        {'headerName': '', 'field': '_eye', 'width': 46, 'minWidth': 46, 'maxWidth': 46,
         'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True,
         ':cellRenderer': _EYE_RENDERER,
         'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
         'headerTooltip': 'Historie změn řádku'},
        _col_chat(),
        _col_poradi(),
        {'headerName': 'Období', 'field': 'obdobi', 'width': 150, 'pinned': 'left', 'sortable': True,
         'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
        {'headerName': 'IČO', 'field': 'ico', 'width': 95, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 200, 'sortable': True},
        {'headerName': 'Kód zboží', 'field': 'kod_zbozi', 'width': 100,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Název zboží', 'field': 'nazev_zbozi', 'width': 260, 'sortable': True},
        {'headerName': 'Datum pož.', 'field': 'datum_pozadovano', 'width': 110},
        {'headerName': 'Typ adresy', 'field': 'typ_adresy', 'width': 100},
        {'headerName': 'K2', 'field': 'k2', 'width': 70},
        {'headerName': 'Č.obj.', 'field': 'cislo_objednavky', 'width': 110},
        {'headerName': 'Pobočka', 'field': 'id_pobocky', 'width': 90, 'sortable': True},
        {'headerName': 'Dodavatel(k.)', 'field': 'dodavatel', 'width': 100},
        {'headerName': 'Nákupčí', 'field': 'nakupci', 'width': 100},
        {'headerName': 'Objedn. MJ', 'field': 'objednano_mj', 'width': 100, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Dodáno MJ', 'field': 'dodano_mj', 'width': 100, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Odmít. MJ', 'field': 'odmitnuto_mj', 'width': 100, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Obj.-cena', 'field': 'obj_cena', 'width': 110, 'type': 'numericColumn', ':valueFormatter': _MONEY_FMT},
        {'headerName': 'Typ sankce', 'field': 'typ_sankce', 'width': 130, 'sortable': True},
        {'headerName': 'Hodn. sankce', 'field': 'hodn_sankce', 'width': 120, 'type': 'numericColumn',
         ':valueFormatter': _MONEY_FMT, 'cellStyle': {'fontWeight': 'bold'}},
        {'headerName': 'Odmít. Kč celkem', 'field': 'odmitnuto_kc_celkem', 'width': 140, 'type': 'numericColumn', ':valueFormatter': _MONEY_FMT},
        {'headerName': 'Poznámka', 'field': 'poznamka', 'width': 220,
         ':editable': _edit, 'cellEditor': 'agLargeTextCellEditor',
         'cellEditorPopup': True,
         'cellStyle': {'backgroundColor': '#fffbeb'} if muze_psat_pozn else None,
         'headerTooltip': 'Poznámku může psát Nákup'},
    ]
    return cols


@refreshable_na_klienta
async def _vykresli_zamitnute(user_id, user_name, vsechna_prava):
    ma_vse = 'vse' in vsechna_prava
    je_analytik = ma_vse or 'sankce_analytik' in vsechna_prava
    muze_psat = ma_vse or 'sankce_nakup' in vsechna_prava

    vsechny = await asyncio.to_thread(_nacti, 'sankce_zamitnute')
    if not vsechny:
        if je_analytik:
            with ui.row().classes('w-full justify-end mb-2'):
                _import_button('sankce_zamitnute', _MAPA_ZAMITNUTE, _CISLA_ZAMITNUTE,
                               user_name, _vykresli_zamitnute.refresh)
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('block', size='4rem', color='grey-4')
            ui.label('Zatím nejsou naimportována žádná data.').classes('text-xl text-gray-400 font-bold')
            if je_analytik:
                ui.label('Nahrajte list DATA tlačítkem „Nahrát data" vpravo nahoře.').classes('text-sm text-gray-400')
        return

    # diskuze (chat) — indikátory nepřečtených zpráv pro tohoto uživatele
    _chat_stav = await asyncio.to_thread(_nacti_chat_stav, 'sankce_zamitnute', user_id)
    for _r in vsechny:
        _st = _chat_stav.get(_r.get('row_hash'))
        _r['_chat_pocet'] = _st['pocet'] if _st else 0
        _r['_chat_unread'] = _st['unread'] if _st else False

    obdobi_list = _seznam_obdobi('sankce_zamitnute')
    zamcene = _ziskej_zamcene_obdobi()
    if zamcene not in obdobi_list:
        zamcene = obdobi_list[0] if obdobi_list else ''

    stav = {'obdobi': zamcene, 'vse': False}

    def _zobrazene():
        if stav['vse']:
            return vsechny
        return [r for r in vsechny if r.get('obdobi') == stav['obdobi']]

    def _celkem_row(data):
        """Připnutý součtový řádek „Celkem" — sečte množstevní a hodnotové sloupce
        (Objednáno/Dodáno/Odmít. MJ, Hodn. sankce, Odmít. Kč celkem); Obj.-cenu ne."""
        radek = {p: sum(_f(r.get(p)) or 0 for r in data) for p in _SOUCET_ZAMITNUTE}
        radek['obdobi'] = 'CELKEM'
        radek['jmeno_dodavatele'] = f'{len(data)} pol.'
        return radek

    async def _export():
        """Export do .xlsx přesně toho, co je právě vidět (období + filtry
        v hlavičkách + řazení). Čísla jdou do sešitu jako čísla."""
        data = _zobrazene()
        ids = await _viditelne_ids(grid)
        data, dle_gridu = _serad_dle_ids(data, ids)
        if not dle_gridu:
            ui.notify('Filtry v hlavičkách sloupců se nepodařilo přečíst — '
                      'exportuji vše za zvolené období.',
                      type='warning', position='top', timeout=6000, multi_line=True)
        if not data:
            ui.notify('Aktuální filtr nevrací žádné řádky — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return
        await _export_xlsx(_EXP_ZAMITNUTE, data, _celkem_row(data),
                           'zamitnute_dodavky', 'Zamítnuté dodávky')

    def _aplikuj():
        data = _zobrazene()
        grid.options['rowData'] = data
        grid.options['pinnedBottomRowData'] = [_celkem_row(data)]
        grid.update()
        # Pokud uživatel měl aktivní AG Grid filtr v hlavičce, re-aplikuj ho
        # na nová data a nech `:onFilterChanged` přepočítat součtový řádek.
        grid.run_grid_method('onFilterChanged')
        info.set_text(f'Zobrazeno řádků: {len(data)} '
                      + ('(všechna období)' if stav['vse'] else f'(období {stav["obdobi"]})'))

    # ── Ovládací lišta (filtr období + zámek) ──
    with ui.row().classes('w-full items-center gap-3 mb-2 flex-wrap'):
        ui.icon('lock' if not stav['vse'] else 'lock_open',
                color='amber-8' if not stav['vse'] else 'grey').classes('text-xl')
        sel_obdobi = ui.select(obdobi_list, value=zamcene, label='Období') \
            .props('outlined dense options-dense').classes('w-72')

        def _on_obdobi(e):
            stav['obdobi'] = e.value
            _aplikuj()
        sel_obdobi.on_value_change(_on_obdobi)

        sw_vse = ui.switch('Zobrazit všechna období', value=False)

        def _on_vse(e):
            stav['vse'] = bool(e.value)
            sel_obdobi.set_enabled(not stav['vse'])
            _aplikuj()
        sw_vse.on_value_change(_on_vse)

        if je_analytik:
            def _zamkni():
                if not sel_obdobi.value:
                    return ui.notify('Nejdřív vyberte období.', type='warning')
                _uloz_zamcene_obdobi(sel_obdobi.value)
                intranet_logger.log_activity(user_name, 'Sankce',
                                             f'Nastaven zámek období (Zamítnuté): {sel_obdobi.value}')
                ui.notify(f'Výchozí (zamčené) období pro všechny: {sel_obdobi.value}', type='positive')
            ui.button('Zamknout jako výchozí', icon='push_pin', on_click=_zamkni) \
                .props('outline color=amber-8 dense no-caps') \
                .tooltip('Toto období se všem zobrazí jako výchozí po otevření sestavy')

        ui.space()
        info = ui.label('').classes('text-sm text-gray-500')
        ui.button(icon='download', text='Export', on_click=_export) \
            .props('color=secondary outline dense no-caps') \
            .tooltip('Stáhne .xlsx s tím, co je právě vidět (období, filtry v hlavičkách '
                     'i řazení). Částky a množství jsou skutečná čísla — jdou rovnou '
                     'sčítat; IČO a čísla objednávek zůstanou textem s vedoucími nulami.')
        if je_analytik:
            _import_button('sankce_zamitnute', _MAPA_ZAMITNUTE, _CISLA_ZAMITNUTE,
                           user_name, _vykresli_zamitnute.refresh)
            _smazat_button('sankce_zamitnute', 'Zamítnuté dodávky',
                           user_name, _vykresli_zamitnute.refresh)

    if je_analytik:
        ui.label('🗑 Jednotlivý řádek smažete klávesou Delete (po kliknutí na něj) nebo '
                 'pravým tlačítkem → „Smazat řádek" — vždy se zobrazí potvrzení.') \
            .classes('text-xs text-gray-500 mb-1')
    if not muze_psat and not je_analytik:
        ui.label('👁 Čtenář: sestavu vidíte jen pro čtení — filtrovat, řadit, exportovat '
                 'a psát do diskuze (💬) můžete, měnit hodnoty ne.') \
            .classes('text-xs text-gray-500 mb-1')

    _opts_z = {
        'columnDefs': _col_defs_zamitnute(muze_psat),
        'rowData': _zobrazene(),
        'pinnedBottomRowData': [_celkem_row(_zobrazene())],
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        'singleClickEdit': True,
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        ':getRowStyle': _PINNED_TOTAL_STYLE,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':onFilterChanged': _FILTER_RECALC_ZAMITNUTE,
        ':getRowId': _GET_ROW_ID,
    }
    if je_analytik:
        _opts_z.update(_grid_mazani_js('sankce_zamitnute'))
    grid = ui.aggrid(_opts_z).classes('w-full').style(_GRID_STYLE)

    info.set_text(f'Zobrazeno řádků: {len(_zobrazene())} (období {stav["obdobi"]})')

    # diskuze (chat): překreslení indikátoru jednoho řádku v gridu
    def _chat_badge(row_hash):
        st = _chat_stav_radku('sankce_zamitnute', row_hash, user_id)
        upd = []
        for r in vsechny:
            if r.get('row_hash') == row_hash:
                r['_chat_pocet'] = st['pocet']; r['_chat_unread'] = st['unread']
                upd.append(r)
        if upd:
            grid.run_grid_method('applyTransaction', {'update': upd})

    # očičko (historie) + chat (diskuze)
    def _on_click(e):
        a = e.args or {}
        col = a.get('colId')
        d = a.get('data') or {}
        rh = d.get('row_hash')
        if not rh:
            return
        popis = f"{d.get('jmeno_dodavatele','')} – {d.get('nazev_zbozi','')}"
        if col == '_eye':
            _zobraz_historii('sankce_zamitnute', rh, popis)
        elif col == '_chat':
            _otevri_chat('sankce_zamitnute', rh, popis, user_id, user_name,
                         lambda: _chat_badge(rh),
                         muze_mazat_vse=je_analytik or 'sankce_ucetni' in vsechna_prava)
    grid.on('cellClicked', _on_click)

    # živé „svítící" upozornění na nové zprávy (~20 s)
    async def _poll_chat():
        try:
            stav_chat = await asyncio.to_thread(_nacti_chat_stav, 'sankce_zamitnute', user_id)
            zmeneno = []
            for r in vsechny:
                st = stav_chat.get(r.get('row_hash')) or {'pocet': 0, 'unread': False}
                if r.get('_chat_pocet') != st['pocet'] or r.get('_chat_unread') != st['unread']:
                    r['_chat_pocet'] = st['pocet']; r['_chat_unread'] = st['unread']
                    zmeneno.append(r)
            if zmeneno:
                grid.run_grid_method('applyTransaction', {'update': zmeneno})
        except Exception:
            pass
    ui.timer(20.0, _poll_chat)

    # editace poznámky
    if muze_psat:
        def _on_change(e):
            a = e.args or {}
            if a.get('colId') != 'poznamka':
                return
            d = a.get('data') or {}
            rid = d.get('id'); rh = d.get('row_hash')
            nova = a.get('newValue'); stara = a.get('oldValue')
            if not rid or str(nova or '') == str(stara or ''):
                return
            conn = intranet_data.get_db_connection()
            if conn:
                try:
                    cur = conn.cursor()
                    cur.execute('UPDATE sankce_zamitnute SET poznamka=%s WHERE id=%s', (nova, rid))
                    conn.commit(); cur.close()
                finally:
                    conn.close()
            zapis_audit('sankce_zamitnute', rh, rid, 'poznamka', stara, nova, user_id, user_name)
            for r in vsechny:
                if r.get('id') == rid:
                    r['poznamka'] = nova
                    break
            intranet_logger.log_activity(user_name, 'Sankce', f'Poznámka (Zamítnuté) #{rid}')
        grid.on('cellValueChanged', _on_change)


# =========================================================
# POHLED: SANKCE K VYSTAVENÍ
# =========================================================
def _col_defs_vystaveni(je_ucetni: bool) -> list:
    # Editovatelnost účtárny, ale NIKDY na připnutém řádku „Celkem" (nemá id —
    # editace by se neuložila a jen mátla).
    _edit = ("function(p){return %s && !(p.node&&p.node.rowPinned);}"
             % ('true' if je_ucetni else 'false'))
    cols = [
        {'headerName': '', 'field': '_sel', 'width': 44, 'minWidth': 44, 'maxWidth': 44,
         'pinned': 'left', 'checkboxSelection': True, 'headerCheckboxSelection': True,
         'headerCheckboxSelectionFilteredOnly': True,
         'sortable': False, 'editable': False, 'resizable': False, 'filter': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True, 'suppressMovable': True,
         'headerTooltip': 'Označení řádků k tisku (rozsah: Shift+klik)'},
        {'headerName': '', 'field': '_eye', 'width': 46, 'minWidth': 46, 'maxWidth': 46,
         'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True,
         ':cellRenderer': _EYE_RENDERER,
         'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
         'headerTooltip': 'Historie změn řádku'},
        _col_chat(),
        _col_poradi(),
        {'headerName': 'Stav', 'field': 'stav_label', 'width': 160, 'pinned': 'left', 'sortable': True,
         ':editable': _edit, 'cellEditor': 'agSelectCellEditor',
         'cellEditorParams': {'values': list(STAV_LABEL.values())},
         ':cellStyle': _STAV_STYLE,
         'headerTooltip': 'Stav mění účtárna' if je_ucetni else 'Stav nastavuje účtárna'},
        {'headerName': 'Období', 'field': 'obdobi', 'width': 150, 'pinned': 'left', 'sortable': True,
         'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
        {'headerName': 'IČO', 'field': 'ico', 'width': 95, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 220, 'sortable': True},
        {'headerName': 'Kód zboží', 'field': 'kod_zbozi', 'width': 100,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Název zboží', 'field': 'nazev_zbozi', 'width': 280, 'sortable': True},
        {'headerName': 'Č.obj.', 'field': 'cislo_objednavky', 'width': 110},
        {'headerName': 'Pobočka', 'field': 'id_pobocky', 'width': 90, 'sortable': True},
        {'headerName': 'Objedn. MJ', 'field': 'objednano_mj', 'width': 100, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Dodáno MJ', 'field': 'dodano_mj', 'width': 100, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Dod. pozdě MJ', 'field': 'dod_pozde_mj', 'width': 110, 'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Obj.-cena', 'field': 'obj_cena', 'width': 110, 'type': 'numericColumn', ':valueFormatter': _MONEY_FMT},
        {'headerName': 'Hodn. sankce', 'field': 'hodn_sankce', 'width': 120, 'type': 'numericColumn',
         ':valueFormatter': _MONEY_FMT, 'cellStyle': {'fontWeight': 'bold'}},
        {'headerName': 'Nákupčí (pob.)', 'field': 'nakupci_pob', 'width': 110, 'sortable': True},
        {'headerName': 'Sleva na sankci', 'field': 'sleva', 'width': 130, 'sortable': True,
         ':editable': _edit, ':valueFormatter': _SLEVA_FMT,
         'cellStyle': ({'textAlign': 'right', 'backgroundColor': '#fffbeb'} if je_ucetni
                       else {'textAlign': 'right'}),
         'headerTooltip': 'Sleva na sankci jako podíl: 0,05 = 5 %. Cena v řádku zůstává '
                          'beze změny, sleva se promítne až do součtu „Hodn. sankce" '
                          'v řádku CELKEM. Lze nastavit hromadně na označené řádky.'},
        {'headerName': 'Poznámka', 'field': 'poznamka', 'width': 240,
         ':editable': _edit, 'cellEditor': 'agLargeTextCellEditor', 'cellEditorPopup': True,
         'cellStyle': {'backgroundColor': '#fffbeb'} if je_ucetni else None,
         'headerTooltip': 'Poznámku píše účtárna'},
        {'headerName': 'Aktivita 2', 'field': 'stav2_label', 'width': 130, 'sortable': True,
         ':editable': _edit, 'cellEditor': 'agSelectCellEditor',
         'cellEditorParams': {'values': list(STAV2_LABEL.values())},
         ':cellStyle': _STAV2_STYLE,
         'headerTooltip': 'Druhý stav (V procesu / Uzavřeno) — mění účtárna'
                          if je_ucetni else 'Druhý stav (V procesu / Uzavřeno)'},
        {'headerName': 'Odesláno dod.', 'field': 'odeslano_dod', 'width': 135,
         'sortable': True, 'tooltipField': 'odeslano_dod_na',
         'headerTooltip': 'Kdy odešla Kompletní sestava e-mailem dodavateli (Rozesílka → '
                          'Rozeslat dodavatelům). Prázdné = zatím neodesláno. '
                          'Po najetí na buňku se ukážou adresy.'},
    ]
    return cols


def _col_defs_souhrn(je_ucetni: bool) -> list:
    """Sloupce souhrnného pohledu — jeden řádek = jeden dodavatel (IČ + název).
    Žádný rozpad na kód zboží ani čísla objednávek; hodnoty jsou součty přes
    aktuálně zobrazené (vyfiltrované) řádky detailní sestavy."""
    _edit = ("function(p){return %s && !(p.node&&p.node.rowPinned);}"
             % ('true' if je_ucetni else 'false'))
    return [
        {'headerName': '', 'field': '_sel', 'width': 44, 'minWidth': 44, 'maxWidth': 44,
         'pinned': 'left', 'checkboxSelection': True, 'headerCheckboxSelection': True,
         'headerCheckboxSelectionFilteredOnly': True,
         'sortable': False, 'editable': False, 'resizable': False, 'filter': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True, 'suppressMovable': True,
         'headerTooltip': 'Označení dodavatelů k tisku (rozsah: Shift+klik)'},
        {'headerName': 'IČ', 'field': 'ico', 'width': 110, 'pinned': 'left', 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 300, 'pinned': 'left',
         'sortable': True, 'cellStyle': {'fontWeight': '600'}},
        {'headerName': 'Období', 'field': 'obdobi', 'width': 150, 'sortable': True,
         'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
        {'headerName': 'Nákupčí (pob.)', 'field': 'nakupci_pob', 'width': 120, 'sortable': True,
         'tooltipField': 'nakupci_pob',
         'headerTooltip': 'Nákupčí pobočky ze zobrazených řádků dodavatele; '
                          'víc hodnot = dodavatel spadá pod víc nákupčích'},
        {'headerName': 'Položek', 'field': 'pocet', 'width': 95, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT,
         'headerTooltip': 'Počet řádků (položek) dodavatele v aktuálním filtru'},
        {'headerName': 'Sankce celkem', 'field': 'sankce_celkem', 'width': 145, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'headerTooltip': 'Σ „Hodn. sankce" před slevou'},
        {'headerName': 'Sleva', 'field': 'sleva_castka', 'width': 120, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'cellStyle': {'color': '#b45309'},
         'headerTooltip': 'Σ poskytnutých slev v Kč (sankce celkem − sankce uznaná)'},
        {'headerName': 'Sankce uznaná', 'field': 'sankce_uznana', 'width': 155, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'cellStyle': {'fontWeight': 'bold'},
         'headerTooltip': 'Σ „Hodn. sankce" po slevě — částka, která jde dodavateli'},
        {'headerName': 'Stav', 'field': 'stav_label', 'width': 175, 'sortable': True,
         ':editable': _edit, 'cellEditor': 'agSelectCellEditor',
         'cellEditorParams': {'values': list(STAV_LABEL.values())},
         ':cellStyle': _SOUHRN_STAV_STYLE,
         'headerTooltip': ('Stav dodavatele. „%s" = řádky mají různé stavy; '
                           'výběrem se stav nastaví na VŠECHNY jeho zobrazené řádky.'
                           % _MIX_LABEL) if je_ucetni else
                          ('Stav dodavatele („%s" = řádky mají různé stavy)' % _MIX_LABEL)},
        {'headerName': 'Aktivita 2', 'field': 'stav2_label', 'width': 150, 'sortable': True,
         ':editable': _edit, 'cellEditor': 'agSelectCellEditor',
         'cellEditorParams': {'values': list(STAV2_LABEL.values())},
         ':cellStyle': _SOUHRN_STAV2_STYLE,
         'headerTooltip': ('Druhý stav dodavatele. „%s" = řádky se liší; výběrem '
                           'se nastaví na všechny jeho zobrazené řádky.' % _MIX_LABEL)
                          if je_ucetni else
                          ('Druhý stav dodavatele („%s" = řádky se liší)' % _MIX_LABEL)},
    ]


@refreshable_na_klienta
async def _vykresli_vystaveni(user_id, user_name, vsechna_prava):
    ma_vse = 'vse' in vsechna_prava
    je_analytik = ma_vse or 'sankce_analytik' in vsechna_prava
    je_ucetni = ma_vse or 'sankce_ucetni' in vsechna_prava

    vsechny = await asyncio.to_thread(_nacti, 'sankce_vystaveni')
    if not vsechny:
        # I v prázdném stavu nech dostupné obnovení dat ze zálohy — po smazání dat
        # je to hlavní cesta, jak je vrátit zpět (pro účetní i analytika, ne pro čtenáře).
        with ui.row().classes('w-full justify-end mb-2 gap-2'):
            if je_ucetni or je_analytik:
                _obnova_button(user_name, _vykresli_vystaveni.refresh, text='Obnovit data',
                               je_hlavni_admin=ma_vse)
            if je_analytik:
                _import_button('sankce_vystaveni', _MAPA_VYSTAVENI, _CISLA_VYSTAVENI,
                               user_name, _vykresli_vystaveni.refresh)
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('receipt_long', size='4rem', color='grey-4')
            ui.label('Zatím nejsou naimportována žádná data.').classes('text-xl text-gray-400 font-bold')
            if je_analytik:
                ui.label('Nahrajte list DATA tlačítkem „Nahrát data" vpravo nahoře, '
                         'nebo obnovte dřívější stav tlačítkem „Obnovit data".') \
                    .classes('text-sm text-gray-400')
            else:
                ui.label('Dřívější stav můžete vrátit tlačítkem „Obnovit data" vpravo nahoře.') \
                    .classes('text-sm text-gray-400')
        return

    # Diskuze (chat) — indikátory nepřečtených zpráv pro tohoto uživatele.
    # Řádek předaný na tiket sdílí vlákno s tiketem (klíč T{id}), aby se diskuze
    # k případu nerozpadla na dvě poloviny.
    def _chat_prehled():
        return (_mapa_tiketu_radku(),
                {'sankce_vystaveni': _nacti_chat_stav('sankce_vystaveni', user_id),
                 'sankce_tikety': _nacti_chat_stav('sankce_tikety', user_id)})

    def _uprav_chat(r, tik, stavy) -> bool:
        """Nastaví řádku klíč vlákna + indikátory; vrací True při změně."""
        tid = tik.get(r.get('row_hash'))
        tab, rh = (('sankce_tikety', _tiket_rh(tid)) if tid
                   else ('sankce_vystaveni', r.get('row_hash')))
        st = stavy.get(tab, {}).get(rh) or {'pocet': 0, 'unread': False}
        zmena = (r.get('_chat_pocet') != st['pocet']
                 or r.get('_chat_unread') != st['unread'])
        r['_chat_tab'], r['_chat_rh'] = tab, rh
        r['_chat_pocet'], r['_chat_unread'] = st['pocet'], st['unread']
        return zmena

    _tik, _chat_stav = await asyncio.to_thread(_chat_prehled)
    for _r in vsechny:
        _uprav_chat(_r, _tik, _chat_stav)

    obdobi_list = _seznam_obdobi('sankce_vystaveni')
    VSE_OBD = '(všechna období)'
    # Filtr období je defaultně na posledním (nejnovějším) nahraném období.
    _vychozi_obd = obdobi_list[0] if obdobi_list else None
    stav = {'stavy': list(STAV_DEFAULT), 'stavy2': list(STAV2_LABEL.keys()),
            'obdobi': _vychozi_obd, 'jen_komentar': False}
    # Který ze dvou pohledů na TATÁŽ data je zobrazený: 'radky' (detail) /
    # 'souhrn' (agregace po dodavatelích). Volba se pamatuje mezi návštěvami.
    pohled = {'v': ('souhrn' if app.storage.user.get('sankce_vystaveni_pohled') == 'souhrn'
                    else 'radky')}

    def _zobrazene():
        data = [r for r in vsechny if r.get('stav') in stav['stavy']]
        data = [r for r in data if (r.get('stav2') or STAV2_DEFAULT) in stav['stavy2']]
        if stav['obdobi']:
            data = [r for r in data if r.get('obdobi') == stav['obdobi']]
        if stav['jen_komentar']:
            data = [r for r in data if (r.get('_chat_pocet') or 0) > 0]
        return data

    def _soucet(data):
        # Σ sankce PO SLEVĚ: hodn_sankce*(1−sleva). Bez slevy (NULL/0) = beze změny.
        return sum((_f(r.get('hodn_sankce')) or 0) * (1 - (_f(r.get('sleva')) or 0)) for r in data)

    def _celkem_row(data):
        """Připnutý součtový řádek „Celkem" — sečte množstevní a hodnotové sloupce
        (Objednáno/Dodáno/Dod. pozdě MJ, Hodn. sankce); Obj.-cenu (cena za 1 MJ) ne.
        „Hodn. sankce" je po slevě: Σ hodn_sankce*(1−sleva) — ceny v řádcích zůstávají."""
        radek = {p: sum(_f(r.get(p)) or 0 for r in data) for p in _SOUCET_VYSTAVENI}
        radek['hodn_sankce'] = sum((_f(r.get('hodn_sankce')) or 0) * (1 - (_f(r.get('sleva')) or 0))
                                   for r in data)
        radek['obdobi'] = 'CELKEM'
        radek['jmeno_dodavatele'] = f'{len(data)} pol.'
        return radek

    # ── Souhrnný pohled: agregace týchž (vyfiltrovaných) řádků po dodavatelích ──
    def _gid(r) -> str:
        """Klíč skupiny = IČ + název dodavatele (bez rozpadu na zboží/objednávky)."""
        return f"{(r.get('ico') or '').strip()}|{(r.get('jmeno_dodavatele') or '').strip()}"

    def _radky_skupiny(gid: str, data=None) -> list:
        """Podkladové řádky jednoho dodavatele — jen ty aktuálně zobrazené."""
        return [r for r in (_zobrazene() if data is None else data) if _gid(r) == gid]

    def _souhrn_data(data=None) -> list:
        data = _zobrazene() if data is None else data
        skup = OrderedDict()
        for r in data:
            k = _gid(r)
            g = skup.get(k)
            if g is None:
                g = skup[k] = {'id': k,
                               'ico': (r.get('ico') or '').strip(),
                               'jmeno_dodavatele': (r.get('jmeno_dodavatele') or '').strip(),
                               'pocet': 0, 'sankce_celkem': 0.0, 'sankce_uznana': 0.0,
                               'sleva_castka': 0.0,
                               '_stavy': set(), '_stavy2': set(), '_obd': set(),
                               '_nak': set()}
            hs = _f(r.get('hodn_sankce')) or 0.0
            sl = _f(r.get('sleva')) or 0.0
            g['pocet'] += 1
            g['sankce_celkem'] += hs
            g['sankce_uznana'] += hs * (1 - sl)
            g['_stavy'].add(r.get('stav'))
            g['_stavy2'].add(r.get('stav2') or STAV2_DEFAULT)
            g['_obd'].add(r.get('obdobi') or '')
            if _s(r.get('nakupci_pob')):
                g['_nak'].add(_s(r.get('nakupci_pob')))
        out = []
        for g in skup.values():
            g['sleva_castka'] = g['sankce_celkem'] - g['sankce_uznana']
            st = g.pop('_stavy'); st2 = g.pop('_stavy2'); obd = sorted(x for x in g.pop('_obd') if x)
            g['stav_label'] = STAV_LABEL.get(next(iter(st)), '') if len(st) == 1 else _MIX_LABEL
            g['stav2_label'] = STAV2_LABEL.get(next(iter(st2)), '') if len(st2) == 1 else _MIX_LABEL
            g['obdobi'] = obd[0] if len(obd) == 1 else (f'{len(obd)} období' if obd else '')
            g['nakupci_pob'] = ', '.join(sorted(g.pop('_nak')))
            out.append(g)
        out.sort(key=lambda x: -x['sankce_uznana'])
        return out

    def _souhrn_celkem(souhrn_rows) -> dict:
        radek = {p: sum(_f(g.get(p)) or 0 for g in souhrn_rows)
                 for p in ('pocet', 'sankce_celkem', 'sleva_castka', 'sankce_uznana')}
        radek['ico'] = 'CELKEM'
        radek['jmeno_dodavatele'] = f'{len(souhrn_rows)} dod.'
        return radek

    async def _export():
        """Export do .xlsx podle právě zvoleného pohledu — detailní řádky, nebo
        souhrn po dodavatelích. Respektuje filtry v hlavičkách i řazení."""
        je_souhrn = pohled['v'] == 'souhrn'
        _g = souhrn if je_souhrn else grid
        data = _souhrn_data() if je_souhrn else _zobrazene()
        ids = await _viditelne_ids(_g)
        data, dle_gridu = _serad_dle_ids(data, ids)
        if not dle_gridu:
            ui.notify('Filtry v hlavičkách sloupců se nepodařilo přečíst — '
                      'exportuji vše podle filtrů nahoře.',
                      type='warning', position='top', timeout=6000, multi_line=True)
        if not data:
            ui.notify('Aktuální filtr nevrací žádné řádky — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return
        if je_souhrn:
            await _export_xlsx(_EXP_SOUHRN, data, _souhrn_celkem(data),
                               'sankce_dodavatele', 'Dodavatelé (souhrn)')
        else:
            await _export_xlsx(_EXP_VYSTAVENI, data, _celkem_row(data),
                               'sankce_k_vystaveni', 'Sankce k vystavení')

    def _aplikuj_souhrn(data=None):
        """Přepočte souhrnný grid z aktuálních dat. `setGridOption` (ne update())
        — díky `getRowId` jde o immutable update, takže označení dodavatelů
        k tisku, řazení i filtry v hlavičkách zůstanou."""
        s = _souhrn_data(data)
        souhrn.options['rowData'] = s
        souhrn.options['pinnedBottomRowData'] = [_souhrn_celkem(s)]
        souhrn.run_grid_method('setGridOption', 'rowData', s)
        souhrn.run_grid_method('onFilterChanged')
        return s

    def _info_text(data=None):
        data = _zobrazene() if data is None else data
        n_dod = len({_gid(r) for r in data})
        return (f'Zobrazeno řádků: {len(data)} • dodavatelů: {n_dod} • Σ sankce: '
                f'{_soucet(data):,.2f} Kč'.replace(',', ' ').replace('.', ','))

    async def _aplikuj():
        data = _zobrazene()
        # Zachovej aktivní filtry v hlavičkách sloupců (lupa) — grid.update() jinak
        # grid plně překreslí a filtr (např. hledaného dodavatele) by zmizel.
        try:
            fm = await grid.run_grid_method('getFilterModel', timeout=5)
        except Exception:
            fm = None
        grid.options['rowData'] = data
        grid.options['pinnedBottomRowData'] = [_celkem_row(data)]
        grid.update()
        if fm:
            grid.run_grid_method('setFilterModel', fm)
        # Re-aplikuj filtr na nová data a nech `:onFilterChanged` přepočítat součet.
        grid.run_grid_method('onFilterChanged')
        # Souhrn po dodavatelích běží nad týmiž daty — drž ho v synchronu.
        _aplikuj_souhrn(data)
        info.set_text(_info_text(data))

    # ── Ovládací lišta (filtr stavu se zámkem + volitelně období) ──
    with ui.row().classes('w-full items-center gap-3 mb-2 flex-wrap'):
        ui.icon('lock', color='amber-8').classes('text-xl') \
            .tooltip('Výchozí filtr: Nová data + Nevyfakturovat + Rozpracováno + Nákup + Provoz')
        sel_stav = ui.select(
            dict(STAV_LABEL),
            value=list(STAV_DEFAULT), multiple=True, label='Stav') \
            .props('outlined dense options-dense').classes('w-72')

        async def _on_stav(e):
            stav['stavy'] = list(e.value or [])
            await _aplikuj()
        sel_stav.on_value_change(_on_stav)

        def _vse_stavy():
            sel_stav.set_value(list(STAV_LABEL.keys()))
        ui.button('Zobrazit vše', icon='lock_open', on_click=_vse_stavy) \
            .props('outline color=grey dense no-caps') \
            .tooltip('Zruší výchozí filtr a zobrazí i uzavřené řádky (Fakturovat, Odevzdáno účtárně)')

        def _vychozi_stavy():
            sel_stav.set_value(list(STAV_DEFAULT))
        ui.button('Výchozí', icon='lock', on_click=_vychozi_stavy) \
            .props('outline color=amber-8 dense no-caps') \
            .tooltip('Zpět na Nová data + Nevyfakturovat + Rozpracováno + Nákup + Provoz')

        sel_stav2 = ui.select(
            dict(STAV2_LABEL),
            value=list(STAV2_LABEL.keys()), multiple=True, label='Aktivita 2') \
            .props('outlined dense options-dense').classes('w-48') \
            .tooltip('Filtr druhého stavu (V procesu / Uzavřeno)')

        async def _on_stav2(e):
            stav['stavy2'] = list(e.value or [])
            await _aplikuj()
        sel_stav2.on_value_change(_on_stav2)

        sel_obd = ui.select([VSE_OBD] + obdobi_list, value=_vychozi_obd or VSE_OBD, label='Období') \
            .props('outlined dense options-dense').classes('w-60')

        async def _on_obd(e):
            stav['obdobi'] = None if e.value == VSE_OBD else e.value
            await _aplikuj()
        sel_obd.on_value_change(_on_obd)

        sw_koment = ui.switch('Jen s komentářem', value=False) \
            .tooltip('Zobrazí pouze řádky, ke kterým už někdo napsal komentář v diskuzi (💬)')

        async def _on_koment(e):
            stav['jen_komentar'] = bool(e.value)
            await _aplikuj()
        sw_koment.on_value_change(_on_koment)

        ui.space()
        info = ui.label('').classes('text-sm text-gray-500')

        async def _tisk_podkladu(jen_podklad: bool = False):
            """Hromadný tisk: seskupí označené řádky podle dodavatele (IČO + jméno),
            pro každého vyrenderuje samostatné PDF (oznámení + podklad) na serveru
            (Playwright/Chromium). Jeden dodavatel → 1 PDF; více dodavatelů → ZIP.
            `jen_podklad=True` vynechá 1. list (oznámení)."""
            # Z prohlížeče tahám JEN ID označených řádků (ne celá data) — celá data
            # by u stovek řádků přesáhla limit WS payloadu („Payload size exceeds…")
            # i defaultní 1s timeout. Kompletní řádky pak vyberu z `vsechny` v paměti.
            # V souhrnném pohledu je označený „řádek" celý dodavatel → rozbalím ho
            # zpět na jeho podkladové (aktuálně zobrazené) řádky.
            je_souhrn = pohled['v'] == 'souhrn'
            _g = souhrn if je_souhrn else grid
            try:
                sel_ids = await ui.run_javascript(
                    f'const c=getElement({_g.id});'
                    "return (c&&c.run_grid_method)?"
                    "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                    timeout=30,
                )
            except TimeoutError:
                ui.notify('Nepodařilo se získat označené řádky z prohlížeče (timeout). '
                          'Zkuste akci zopakovat.',
                          type='negative', position='top', timeout=10000, multi_line=True)
                return
            sel_ids = {str(x) for x in (sel_ids or []) if x is not None}
            if not sel_ids:
                ui.notify(('Označte dodavatele k tisku (zaškrtnutím vlevo).' if je_souhrn else
                           'Označte řádky k tisku (zaškrtnutím vlevo; souvislý rozsah označíte Shift+klikem).'),
                          type='warning', position='top', timeout=8000)
                return
            if je_souhrn:
                sel = [r for r in _zobrazene() if _gid(r) in sel_ids]
            else:
                sel = [r for r in vsechny if str(r.get('id')) in sel_ids]
            if not sel:
                ui.notify('Označené řádky se nepodařilo spárovat s daty (zkuste obnovit stránku).',
                          type='negative', position='top', timeout=9000)
                return

            # Dokument = dodavatel + podíl slevy (viz _dokumenty_k_tisku).
            dokumenty = _dokumenty_k_tisku(sel, jen_podklad)
            n_dok = len(dokumenty)                               # počet dokumentů
            n_dod = len({((rows[0].get('ico') or '').strip(),    # počet dodavatelů
                          (rows[0].get('jmeno_dodavatele') or '').strip())
                         for _fn, _html, rows in dokumenty})
            n_pol = len(sel)
            html_list = [(fn, html) for fn, html, _rows in dokumenty]

            # průběžná notifikace s progress-barem
            notif = ui.notification(
                f'Připravuji {n_dok} PDF…',
                type='ongoing', position='top-right', spinner=True, timeout=None)

            def _on_wait():
                # render je obsazený jiným uživatelem → portál pojede dál, jen čekáme
                try:
                    notif.message = ('Čekám ve frontě — jiný uživatel právě generuje '
                                     'PDF. Portál i moje stránka pojedou dál.')
                except Exception:
                    pass

            def _on_start():
                try:
                    notif.message = f'Generuji PDF na serveru… (0 / {n_dok})'
                except Exception:
                    pass

            def _cb(i, total, fname):
                try:
                    notif.message = f'Generuji PDF… ({i} / {total})'
                except Exception:
                    pass

            try:
                pdfs = await _render_pdf_bytes_batch(
                    html_list, status_cb=_cb, on_wait=_on_wait, on_start=_on_start)
            except RuntimeError as e:
                notif.dismiss()
                ui.notify(str(e), type='negative', position='top', timeout=15000, multi_line=True)
                return
            except Exception as e:
                notif.dismiss()
                ui.notify(f'Generování PDF selhalo: {e}',
                          type='negative', position='top', timeout=15000, multi_line=True)
                return

            # doručení uživateli — VŽDY přes HTTP (ne WS), aby velký ZIP/PDF prošel
            if len(pdfs) == 1:
                fname, pdf_bytes = pdfs[0]
                _stahni_pres_http(pdf_bytes, fname)
                hl = f'PDF připraveno: {fname}'
            else:
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
                    for fname, pdf_bytes in pdfs:
                        zf.writestr(fname, pdf_bytes)
                zip_name = _safe_filename(
                    ('Podklad_sankce_' if jen_podklad else 'Oznameni_o_smluvni_pokute_')
                    + datetime.date.today().isoformat()) + '.zip'
                _stahni_pres_http(buf.getvalue(), zip_name)
                hl = (f'ZIP připraven: {zip_name} ({len(pdfs)} dokumentů'
                      + (f' / {n_dod} dodavatelů' if n_dod != len(pdfs) else '') + ')')

            notif.dismiss()
            ui.notify(hl, type='positive', position='top-right', timeout=8000)
            intranet_logger.log_activity(user_name, 'Sankce',
                f'Tisk {"podkladu" if jen_podklad else "oznámení"} (k vystavení) '
                f'— {n_dod} dod. / {n_dok} dok., {n_pol} pol.')

        async def _predat_na_tiket():
            """Předání označených řádků k rozhodnutí: založí tikety (dodavatel ×
            kód nákupčího) a přepne řádky na stav Nákup / Provoz. Funguje nad
            označenými řádky i nad označenými dodavateli v souhrnu."""
            je_souhrn = pohled['v'] == 'souhrn'
            _g = souhrn if je_souhrn else grid
            try:
                sel_ids = await ui.run_javascript(
                    f'const c=getElement({_g.id});'
                    "return (c&&c.run_grid_method)?"
                    "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                    timeout=30,
                )
            except TimeoutError:
                ui.notify('Nepodařilo se získat označené řádky z prohlížeče (timeout).',
                          type='negative', position='top', timeout=10000)
                return
            sel_ids = {str(x) for x in (sel_ids or []) if x is not None}
            if not sel_ids:
                ui.notify(('Označte dodavatele k předání (zaškrtnutím vlevo).' if je_souhrn else
                           'Označte řádky k předání (zaškrtnutím vlevo).'),
                          type='warning', position='top', timeout=8000)
                return
            if je_souhrn:
                sel = [r for r in _zobrazene() if _gid(r) in sel_ids]
            else:
                sel = [r for r in vsechny if str(r.get('id')) in sel_ids]
            if not sel:
                ui.notify('Označené řádky se nepodařilo spárovat s daty.',
                          type='negative', position='top', timeout=9000)
                return

            volba = {'typ': 'nakup'}
            with ui.dialog() as d, ui.card().classes('p-6 rounded-2xl gap-3') \
                    .style('min-width:520px;max-width:640px'):
                ui.label('Předat na tiket').classes('text-xl font-bold text-gray-800')
                ui.label(f'Označeno {len(sel)} řádků. Vznikne jeden tiket na dodavatele '
                         'a kód nákupčího; provozní tiket je vždy jeden na dodavatele.') \
                    .classes('text-sm text-gray-500')
                tg = ui.toggle({'nakup': '🛒 Nákup', 'provoz': '🏭 Provoz'}, value='nakup') \
                    .props('no-caps unelevated')
                nahled = ui.label('').classes('text-sm text-gray-700 font-medium')
                pozn = ui.textarea(label='Poznámka pro řešitele (nepovinná)') \
                    .props('outlined autogrow').classes('w-full')

                # Řádek už předaný (stav Nákup / Provoz) by dostal druhý tiket —
                # účtárnu na to upozorni, ať nevzniknou dvě fronty nad týmiž daty.
                uz_predane = len([r for r in sel if r.get('stav') in ('nakup', 'provoz')])

                def _nahled():
                    skup = _seskup_do_tiketu(sel, volba['typ'])
                    bez = sum(len(v) for k, v in skup.items()
                              if volba['typ'] == 'nakup' and not k[2])
                    txt = f'Vznikne {len(skup)} tiketů z {len(sel)} řádků.'
                    if bez:
                        txt += f' Pozor: {bez} řádků nemá kód nákupčího — takový tiket '\
                               'uvidí jen účtárna a admin.'
                    if uz_predane:
                        txt += f' Pozor: {uz_predane} řádků už je předaných (stav Nákup / '\
                               'Provoz) — dostanou další tiket.'
                    nahled.set_text(txt)
                tg.on_value_change(lambda e: (volba.__setitem__('typ', e.value or 'nakup'),
                                              _nahled()))
                _nahled()

                async def _potvrd():
                    typ = volba['typ']
                    txt = (pozn.value or '').strip()

                    def _prace():
                        zal = _zaloz_tikety(sel, typ, txt, user_id, user_name)
                        for tid, kod, dod, n in zal:
                            prava = (('sankce_tiket_provoz',) if typ == 'provoz'
                                     else (KOD_PRAVO.get(kod),))
                            _notifikuj_tiket(
                                prava, f'Sankce – nový tiket {_tiket_cislo(tid)} ({dod})',
                                f'{user_name} vám předal(a) {_radku(n)} dodavatele {dod} '
                                f'k rozhodnutí.'
                                + (f'\n\nPoznámka: {txt}' if txt else ''))
                        return zal
                    d.close()
                    zal = await asyncio.to_thread(_prace)
                    if not zal:
                        ui.notify('Tikety se nepodařilo založit.',
                                  type='negative', position='top', timeout=8000)
                        return
                    intranet_logger.log_activity(
                        user_name, 'Sankce',
                        f'Předání na tiket ({TIKET_TYP_LABEL[typ]}): '
                        f'{len(zal)} tiketů / {len(sel)} řádků')
                    ui.notify(f'Založeno {len(zal)} tiketů ({len(sel)} řádků) — '
                              f'{TIKET_TYP_LABEL[typ]}.',
                              type='positive', position='top', timeout=7000)
                    _vykresli_vystaveni.refresh()

                with ui.row().classes('w-full justify-end gap-2 mt-2'):
                    ui.button('Zrušit', on_click=d.close).props('flat no-caps')
                    ui.button('Předat', icon='send', on_click=_potvrd) \
                        .props('unelevated no-caps') \
                        .classes('bg-emerald-600 hover:bg-emerald-700 text-white '
                                 'font-semibold rounded-lg shadow-md px-5')
            d.open()

        # Předání na tiket smí jen účtárna (vlastník fronty podkladů).
        if je_ucetni:
            ui.button('Předat na tiket', icon='confirmation_number',
                      on_click=_predat_na_tiket) \
                .props('unelevated no-caps') \
                .classes('bg-emerald-600 hover:bg-emerald-700 text-white font-semibold '
                         'rounded-lg shadow-md px-5') \
                .tooltip('Označené řádky předá nákupčímu (podle kódu) nebo provozu — '
                         'vznikne tiket a řádky přejdou do stavu Nákup / Provoz.')
        # Tisk oznámení i obnova ze zálohy jsou „ostré" operace → čtenář je nedostane.
        if je_ucetni or je_analytik:
            with ui.button('Tisk', icon='print') \
                    .props('unelevated no-caps') \
                    .classes('bg-rose-600 hover:bg-rose-700 text-white font-semibold rounded-lg shadow-md px-5'):
                with ui.menu():
                    ui.menu_item('Kompletní sestava',
                                 on_click=lambda: _tisk_podkladu(False))
                    ui.menu_item('Pouze podklad',
                                 on_click=lambda: _tisk_podkladu(True))
            # E-mailová rozesílka dodavatelům + databáze adres (líný import —
            # intranet_sankce_rozesilka importuje tento modul).
            import intranet_sankce_rozesilka
            intranet_sankce_rozesilka.tlacitko_rozesilka(
                user_id, user_name, ma_vse, _vykresli_vystaveni.refresh)
            _obnova_button(user_name, _vykresli_vystaveni.refresh, je_hlavni_admin=ma_vse)
        ui.button(icon='download', text='Export', on_click=_export) \
            .props('color=secondary outline dense no-caps') \
            .tooltip('Stáhne .xlsx s tím, co je právě vidět — podle zvoleného pohledu '
                     '(Detail / Dodavatelé), včetně filtrů v hlavičkách a řazení. Částky '
                     'a množství jsou skutečná čísla; IČO a čísla objednávek zůstanou '
                     'textem s vedoucími nulami.')
        if je_analytik:
            _import_button('sankce_vystaveni', _MAPA_VYSTAVENI, _CISLA_VYSTAVENI,
                           user_name, _vykresli_vystaveni.refresh)
            _pripoj_button('sankce_vystaveni', _MAPA_VYSTAVENI, _CISLA_VYSTAVENI,
                           user_name, _vykresli_vystaveni.refresh)
            _smazat_button('sankce_vystaveni', 'Sankce k vystavení',
                           user_name, _vykresli_vystaveni.refresh)

    if je_ucetni or je_analytik:
        ui.label('🖨️ Tisk oznámení dodavateli: zaškrtněte řádky vlevo (Shift+klik = souvislý '
                 'rozsah). Pro každého dodavatele vznikne 1. list „Oznámení o sankci" '
                 '(předvyplněné: dodavatel, IČO, var. symbol = rozsah našich čísel, dnešní '
                 'datum, období, celková částka) + podklad. Řádky s RŮZNOU slevou se rozdělí '
                 'do samostatných oznámení (každé má jednotnou slevu). JEDEN dokument → PDF; '
                 'VÍCE → ZIP.').classes('text-xs text-gray-500 mb-1')
    else:
        ui.label('👁 Čtenář: sestavu vidíte jen pro čtení — filtrovat, řadit, exportovat '
                 'a psát do diskuze (💬) můžete, měnit hodnoty ne.') \
            .classes('text-xs text-gray-500 mb-1')
    if je_ucetni:
        ui.label('💡 Účtárna: stav i poznámku změníte přímo v buňce (klikem). '
                 'Každá změna se zapíše do historie (👁).').classes('text-xs text-gray-500 mb-1')
    if je_analytik:
        ui.label('🗑 Jednotlivý řádek smažete klávesou Delete (po kliknutí na něj) nebo '
                 'pravým tlačítkem → „Smazat řádek" — vždy se zobrazí potvrzení.') \
            .classes('text-xs text-gray-500 mb-1')

    # Přepínač dvou pohledů na TATÁŽ data (filtry nahoře platí pro oba):
    #   • Řádky      – původní detail (kód zboží, čísla objednávek…)
    #   • Dodavatelé – souhrn po IČ/názvu, bez rozpadu na položky
    with ui.row().classes('w-full items-center gap-3 mb-2'):
        prep = ui.toggle({'radky': '📋 Řádky (detail)', 'souhrn': '🏢 Dodavatelé (souhrn)'},
                         value=pohled['v']).props('no-caps dense unelevated')
        lbl_pohled = ui.label('').classes('text-xs text-gray-500')
        if ma_vse:
            # Příjemci pátečního podkladu účtárně podle poboček (líný import —
            # intranet_sankce_rozesilka importuje tento modul).
            import intranet_sankce_rozesilka
            ui.space()
            ui.button(icon='settings',
                      on_click=intranet_sankce_rozesilka.nastaveni_prijemcu(user_name)) \
                .props('flat round dense color=grey-7') \
                .tooltip('Příjemci podkladu účtárně podle poboček')

    _opts_v = {
        'columnDefs': _col_defs_vystaveni(je_ucetni),
        'rowData': _zobrazene(),
        'pinnedBottomRowData': [_celkem_row(_zobrazene())],
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        'singleClickEdit': True,
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        'rowSelection': 'multiple',
        'suppressRowClickSelection': True,
        ':getRowStyle': _ROW_STYLE_STAV,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':onFilterChanged': _FILTER_RECALC_VYSTAVENI,
        ':getRowId': _GET_ROW_ID,
    }
    if je_analytik:
        _opts_v.update(_grid_mazani_js('sankce_vystaveni'))
    grid = ui.aggrid(_opts_v).classes('w-full').style(_GRID_STYLE)

    _d0 = _zobrazene()
    _s0 = _souhrn_data(_d0)
    souhrn = ui.aggrid({
        'columnDefs': _col_defs_souhrn(je_ucetni),
        'rowData': _s0,
        'pinnedBottomRowData': [_souhrn_celkem(_s0)],
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        'singleClickEdit': True,
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        'rowSelection': 'multiple',
        'suppressRowClickSelection': True,
        ':getRowStyle': _ROW_STYLE_STAV,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':onFilterChanged': _FILTER_RECALC_SOUHRN,
        ':getRowId': "function(p){var d=p.data||{};return ''+(d.id!=null?d.id:'');}",
    }).classes('w-full').style(_GRID_STYLE)

    def _prepni(v: str):
        pohled['v'] = v
        app.storage.user['sankce_vystaveni_pohled'] = v
        je_s = v == 'souhrn'
        grid.set_visibility(not je_s)
        souhrn.set_visibility(je_s)
        lbl_pohled.set_text(
            'Jeden řádek = jeden dodavatel (součty přes zobrazené položky). '
            'Tisk i změna stavu se propíší do detailu.' if je_s else
            'Detailní řádky včetně kódu zboží a čísel objednávek.')
        # Grid schovaný přes display:none má nulovou šířku — po zobrazení
        # ho nech znovu rozvrhnout, jinak zůstanou sloupce slepené vlevo.
        (souhrn if je_s else grid).run_grid_method('sizeColumnsToFit')

    prep.on_value_change(lambda e: _prepni(e.value or 'radky'))
    _prepni(pohled['v'])

    info.set_text(_info_text(_d0))

    if je_ucetni:
        async def _on_change_souhrn(e):
            """Změna stavu v souhrnu = změna na VŠECH zobrazených řádcích dodavatele
            (a na všech označených dodavatelích, je-li jich zaškrtnuto víc)."""
            a = e.args or {}
            field = a.get('colId') or ''
            d = a.get('data') or {}
            gid = d.get('id')
            if not gid or field not in ('stav_label', 'stav2_label'):
                return
            nova = a.get('newValue')
            je_stav = field == 'stav_label'
            kod_novy = (STAV_LABEL_REV if je_stav else STAV2_LABEL_REV).get(nova)
            if not kod_novy:      # včetně volby „— různé —"
                _aplikuj_souhrn()
                return
            sloupec = 'stav' if je_stav else 'stav2'

            try:
                sel_ids = await ui.run_javascript(
                    f'const c=getElement({souhrn.id});'
                    "return (c&&c.run_grid_method)?"
                    "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                    timeout=5,
                )
            except Exception:
                sel_ids = []
            sel_ids = {str(x) for x in (sel_ids or []) if x is not None}
            cile = {str(gid)}
            if str(gid) in sel_ids and len(sel_ids) > 1:
                cile = sel_ids

            data = _zobrazene()
            cilove = [r for r in data if _gid(r) in cile
                      and (r.get(sloupec) or (None if je_stav else STAV2_DEFAULT)) != kod_novy]
            if not cilove:
                _aplikuj_souhrn(data)
                return

            conn = intranet_data.get_db_connection()
            if conn:
                try:
                    cur = conn.cursor()
                    cur.executemany(
                        f'UPDATE sankce_vystaveni SET {sloupec}=%s WHERE id=%s',
                        [(kod_novy, r.get('id')) for r in cilove],
                    )
                    conn.commit(); cur.close()
                finally:
                    conn.close()

            for r in cilove:
                zapis_audit('sankce_vystaveni', r.get('row_hash'), r.get('id'),
                            sloupec, r.get(sloupec), kod_novy, user_id, user_name)
                r[sloupec] = kod_novy
                r[field] = nova

            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'Souhrn dodavatelů: {"stav" if je_stav else "aktivita 2"} → {nova} '
                f'({len(cile)} dod. / {len(cilove)} řádků)')
            ui.notify(f'„{nova}" nastaveno u {len(cilove)} řádků '
                      f'({len(cile)} dodavatel(ů)).',
                      type='positive', position='top', timeout=4000)

            # propiš do obou pohledů: detail překresli transakcí (nezmizí označení),
            # souhrn přepočti z čerstvých dat
            grid.run_grid_method('applyTransaction', {'update': cilove})
            grid.run_grid_method('onFilterChanged')
            data = _zobrazene()
            celk = [_celkem_row(data)]
            grid.options['pinnedBottomRowData'] = celk
            grid.run_grid_method('setGridOption', 'pinnedBottomRowData', celk)
            _aplikuj_souhrn(data)
            info.set_text(_info_text(data))

            # vyřízení celého dodavatele v souhrnu → synchronizuj jeho tikety
            if je_stav and kod_novy in _HOTOVE_STAVY:
                zmeny = await asyncio.to_thread(
                    _synchronizuj_tikety, [r.get('id') for r in cilove],
                    user_id, user_name)
                if zmeny:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 _hlaska_synchronizace(zmeny))
                    ui.notify(_hlaska_synchronizace(zmeny), type='info',
                              position='top', timeout=6000, multi_line=True)

        souhrn.on('cellValueChanged', _on_change_souhrn)

    # diskuze (chat): překreslení indikátoru jednoho řádku v gridu
    def _chat_badge(row_hash):
        upd = []
        for r in vsechny:
            if r.get('row_hash') == row_hash:
                st = _chat_stav_radku(r.get('_chat_tab') or 'sankce_vystaveni',
                                      r.get('_chat_rh') or row_hash, user_id)
                r['_chat_pocet'] = st['pocet']; r['_chat_unread'] = st['unread']
                upd.append(r)
        if upd:
            grid.run_grid_method('applyTransaction', {'update': upd})

    # očičko (historie) + chat (diskuze)
    def _on_click(e):
        a = e.args or {}
        col = a.get('colId')
        d = a.get('data') or {}
        rh = d.get('row_hash')
        if not rh:
            return
        popis = f"{d.get('jmeno_dodavatele','')} – {d.get('nazev_zbozi','')}"
        if col == '_eye':
            _zobraz_historii('sankce_vystaveni', rh, popis)
        elif col == '_chat':
            _otevri_chat(d.get('_chat_tab') or 'sankce_vystaveni',
                         d.get('_chat_rh') or rh, popis, user_id, user_name,
                         lambda: _chat_badge(rh),
                         muze_mazat_vse=je_analytik or je_ucetni)
    grid.on('cellClicked', _on_click)

    # živé „svítící" upozornění na nové zprávy (~20 s)
    async def _poll_chat():
        try:
            tik, stav_chat = await asyncio.to_thread(_chat_prehled)
            zmeneno = [r for r in vsechny if _uprav_chat(r, tik, stav_chat)]
            if zmeneno:
                grid.run_grid_method('applyTransaction', {'update': zmeneno})
                # Při aktivním filtru „jen s komentářem" musí nově okomentovaný
                # řádek do gridu přibýt (applyTransaction sám nové řádky nepřidá).
                if stav.get('jen_komentar'):
                    await _aplikuj()
        except Exception:
            pass
    ui.timer(20.0, _poll_chat)

    if je_ucetni:
        async def _on_change(e):
            a = e.args or {}
            field = a.get('colId') or ''
            d = a.get('data') or {}
            rid = d.get('id'); rh = d.get('row_hash')
            if not rid:
                return
            nova = a.get('newValue'); stara = a.get('oldValue')

            # Zachovej aktivní filtry v hlavičkách sloupců (lupa), ať se po změně
            # stavu/slevy nevypnou a uživatel nemusel filtrovaného dodavatele hledat znovu.
            if field in ('stav_label', 'stav2_label', 'sleva'):
                try:
                    _filtr_model = await grid.run_grid_method('getFilterModel', timeout=5)
                except Exception:
                    _filtr_model = None
            else:
                _filtr_model = None

            def _obnov_filtr():
                if _filtr_model:
                    grid.run_grid_method('setFilterModel', _filtr_model)
                    grid.run_grid_method('onFilterChanged')

            if field == 'stav_label':
                kod_novy = STAV_LABEL_REV.get(nova)
                kod_stary = STAV_LABEL_REV.get(stara)
                if not kod_novy or kod_novy == kod_stary:
                    return

                # Pokud má uživatel označeno více řádků (checkboxy vlevo, příp.
                # Shift+klik na rozsah) a edituje stav na jednom z nich, aplikuj
                # stejný stav na všechny označené.
                try:
                    sel_ids = await ui.run_javascript(
                        f'const c=getElement({grid.id});'
                        "return (c&&c.run_grid_method)?"
                        "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                        timeout=5,
                    )
                except Exception:
                    sel_ids = []
                sel_ids = {str(x) for x in (sel_ids or []) if x is not None}

                cilove_ids = {str(rid)}
                if str(rid) in sel_ids and len(sel_ids) > 1:
                    cilove_ids = sel_ids

                cilove = [r for r in vsechny
                          if str(r.get('id')) in cilove_ids and r.get('stav') != kod_novy]
                if not cilove:
                    return

                conn = intranet_data.get_db_connection()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.executemany(
                            'UPDATE sankce_vystaveni SET stav=%s WHERE id=%s',
                            [(kod_novy, r.get('id')) for r in cilove],
                        )
                        conn.commit(); cur.close()
                    finally:
                        conn.close()

                for r in cilove:
                    zapis_audit('sankce_vystaveni', r.get('row_hash'), r.get('id'),
                                'stav', r.get('stav'), kod_novy, user_id, user_name)
                    r['stav'] = kod_novy
                    r['stav_label'] = nova

                if len(cilove) == 1:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Změna stavu (k vystavení) #{cilove[0].get("id")} → {nova}')
                else:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Hromadná změna stavu (k vystavení) — {len(cilove)} řádků → {nova}')
                    ui.notify(f'Stav „{nova}" nastaven u {len(cilove)} označených řádků.',
                              type='positive', position='top', timeout=4000)

                # překresli VŠECHNY změněné řádky — včetně editovaného. AG Grid sice
                # při commitu editoru zapíše novou hodnotu do data['stav_label'], ale
                # data['stav'] zůstane staré a cellStyle se nepřepočte; explicitní
                # update sjednotí stav buňky se zbytkem.
                grid.run_grid_method('applyTransaction', {'update': cilove})

                # přepočet součtu (řádek může vypadnout z filtru až po překreslení)
                _d = _zobrazene()
                info.set_text(_info_text(_d))
                _aplikuj_souhrn(_d)     # drž souhrn dodavatelů v synchronu
                # přepočítej i připnutý řádek „Celkem" (bez plného překreslení, ať
                # nezmizí označení řádků k tisku)
                celk = [_celkem_row(_d)]
                grid.options['pinnedBottomRowData'] = celk
                grid.run_grid_method('setGridOption', 'pinnedBottomRowData', celk)
                # když má uživatel aktivní AG Grid filtr (např. na Stav), nechej
                # ho znovu projet a `:onFilterChanged` přepočte součet jen přes
                # aktuálně viditelné řádky.
                grid.run_grid_method('onFilterChanged')
                _obnov_filtr()

                # Vyřízením řádků v sestavě může tiketu zmizet poslední otevřený
                # řádek — synchronizuj, ať nevisí řešiteli ve frontě.
                if kod_novy in _HOTOVE_STAVY:
                    zmeny = await asyncio.to_thread(
                        _synchronizuj_tikety, [r.get('id') for r in cilove],
                        user_id, user_name)
                    if zmeny:
                        intranet_logger.log_activity(user_name, 'Sankce',
                                                     _hlaska_synchronizace(zmeny))
                        ui.notify(_hlaska_synchronizace(zmeny), type='info',
                                  position='top', timeout=6000, multi_line=True)

            elif field == 'stav2_label':
                kod_novy = STAV2_LABEL_REV.get(nova)
                kod_stary = STAV2_LABEL_REV.get(stara)
                if not kod_novy or kod_novy == kod_stary:
                    return

                # Hromadné nastavení na všechny označené řádky (jako u hlavní roletky).
                try:
                    sel_ids = await ui.run_javascript(
                        f'const c=getElement({grid.id});'
                        "return (c&&c.run_grid_method)?"
                        "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                        timeout=5,
                    )
                except Exception:
                    sel_ids = []
                sel_ids = {str(x) for x in (sel_ids or []) if x is not None}

                cilove_ids = {str(rid)}
                if str(rid) in sel_ids and len(sel_ids) > 1:
                    cilove_ids = sel_ids

                cilove = [r for r in vsechny
                          if str(r.get('id')) in cilove_ids and r.get('stav2') != kod_novy]
                if not cilove:
                    return

                conn = intranet_data.get_db_connection()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.executemany(
                            'UPDATE sankce_vystaveni SET stav2=%s WHERE id=%s',
                            [(kod_novy, r.get('id')) for r in cilove],
                        )
                        conn.commit(); cur.close()
                    finally:
                        conn.close()

                for r in cilove:
                    zapis_audit('sankce_vystaveni', r.get('row_hash'), r.get('id'),
                                'stav2', r.get('stav2'), kod_novy, user_id, user_name)
                    r['stav2'] = kod_novy
                    r['stav2_label'] = nova

                if len(cilove) == 1:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Změna Aktivity 2 (k vystavení) #{cilove[0].get("id")} → {nova}')
                else:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Hromadná změna Aktivity 2 (k vystavení) — {len(cilove)} řádků → {nova}')
                    ui.notify(f'„Aktivita 2 = {nova}" nastaveno u {len(cilove)} označených řádků.',
                              type='positive', position='top', timeout=4000)

                grid.run_grid_method('applyTransaction', {'update': cilove})
                _aplikuj_souhrn()       # drž souhrn dodavatelů v synchronu
                _obnov_filtr()

            elif field == 'sleva':
                # Podíl slevy (0,05 = 5 %). Cena v řádku se NEMĚNÍ; promítne se až
                # do součtu „Hodn. sankce" v řádku CELKEM (server i JS přepočet).
                nova_val = _f(nova)
                if nova_val is None:
                    nova_val = 0.0
                if nova_val < 0:
                    nova_val = 0.0
                if nova_val > 1:
                    nova_val = 1.0
                    ui.notify('Sleva se zadává jako podíl: 0,05 = 5 %. Hodnota nad 1 (100 %) '
                              'byla omezena na 1.', type='warning', position='top', timeout=6000)

                # Hromadné nastavení na všechny označené řádky (jako u stavu).
                try:
                    sel_ids = await ui.run_javascript(
                        f'const c=getElement({grid.id});'
                        "return (c&&c.run_grid_method)?"
                        "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                        timeout=5,
                    )
                except Exception:
                    sel_ids = []
                sel_ids = {str(x) for x in (sel_ids or []) if x is not None}

                cilove_ids = {str(rid)}
                if str(rid) in sel_ids and len(sel_ids) > 1:
                    cilove_ids = sel_ids

                cilove = [r for r in vsechny
                          if str(r.get('id')) in cilove_ids
                          and (_f(r.get('sleva')) or 0.0) != nova_val]
                if not cilove:
                    # Hodnota se nezměnila — jen srovnej zobrazení editované buňky.
                    grid.run_grid_method('applyTransaction', {'update':
                        [r for r in vsechny if str(r.get('id')) == str(rid)]})
                    _obnov_filtr()
                    return

                # NULL místo 0 do DB, ať „bez slevy" zůstane prázdné.
                db_val = nova_val if nova_val else None
                conn = intranet_data.get_db_connection()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.executemany(
                            'UPDATE sankce_vystaveni SET sleva=%s WHERE id=%s',
                            [(db_val, r.get('id')) for r in cilove],
                        )
                        conn.commit(); cur.close()
                    finally:
                        conn.close()

                for r in cilove:
                    zapis_audit('sankce_vystaveni', r.get('row_hash'), r.get('id'),
                                'sleva', r.get('sleva'), db_val, user_id, user_name)
                    r['sleva'] = db_val

                if len(cilove) == 1:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Sleva na sankci (k vystavení) #{cilove[0].get("id")} → {nova_val}')
                else:
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Hromadná sleva na sankci (k vystavení) — {len(cilove)} řádků → {nova_val}')
                    ui.notify(f'Sleva {nova_val} nastavena u {len(cilove)} označených řádků.',
                              type='positive', position='top', timeout=4000)

                grid.run_grid_method('applyTransaction', {'update': cilove})

                # přepočet součtu (Σ i připnutý CELKEM jsou po slevě)
                _d = _zobrazene()
                info.set_text(_info_text(_d))
                _aplikuj_souhrn(_d)     # drž souhrn dodavatelů v synchronu
                celk = [_celkem_row(_d)]
                grid.options['pinnedBottomRowData'] = celk
                grid.run_grid_method('setGridOption', 'pinnedBottomRowData', celk)
                grid.run_grid_method('onFilterChanged')
                _obnov_filtr()

            elif field == 'poznamka':
                if str(nova or '') == str(stara or ''):
                    return
                conn = intranet_data.get_db_connection()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute('UPDATE sankce_vystaveni SET poznamka=%s WHERE id=%s', (nova, rid))
                        conn.commit(); cur.close()
                    finally:
                        conn.close()
                zapis_audit('sankce_vystaveni', rh, rid, 'poznamka', stara, nova, user_id, user_name)
                for r in vsechny:
                    if r.get('id') == rid:
                        r['poznamka'] = nova
                        break
                intranet_logger.log_activity(user_name, 'Sankce', f'Poznámka (k vystavení) #{rid}')
        grid.on('cellValueChanged', _on_change)


# =========================================================
# TIKETY (předání sankcí nákupčímu / provozu)
# =========================================================
# Tiket = balík řádků „Sankce k vystavení", který účtárna předá k rozhodnutí.
# Seskupení: dodavatel + kód nákupčího (provozní tiket kód neřeší → 1 na dodavatele).
# Data řádků mění až POTVRZENÉ rozhodnutí; storno i abnormalita čekají na druhotnou kontrolu.
TIKET_TYP_LABEL = {'nakup': 'Nákup', 'provoz': 'Provoz'}
TIKET_STAV_LABEL = {
    'nakup':         'U nákupčího',
    'provoz':        'U provozu',
    'castecne':      'Částečně rozhodnuto',
    'vyfakturovano': 'K fakturaci',
    'storno_ceka':   'Storno – ke kontrole',
    'storno':        'Stornováno',
    'abnormalita_ceka': 'Abnormalita – ke kontrole',
    'abnormalita':   'Abnormalita',
    'predano_provoz': 'Předáno na provoz',
    'predano_nakup':  'Předáno na nákup',
    'uzavreno':      'Uzavřeno',
}
# „Otevřené" = někdo na nich ještě má něco udělat (výchozí filtr seznamu tiketů).
# Schválená 'abnormalita' sem nepatří — je vyřízená jako storno / k fakturaci,
# nákupčímu z fronty zmizí a účtárna ji jen uzavře.
TIKET_STAV_OTEVRENE = ('nakup', 'provoz', 'castecne', 'storno_ceka',
                       'abnormalita_ceka')
# Archiv: tiket předaný dál. Ze seznamu mizí úplně — práce pokračuje v novém
# tiketu, sem se dostaneš odkazem „z tiketu …" v jeho poznámce nebo diskuzi.
TIKET_STAV_ARCHIV = ('predano_provoz', 'predano_nakup')
# Stavy čekající na palec druhotné kontroly (právo sankce_tiket_kontrola).
TIKET_STAV_KONTROLA = ('storno_ceka', 'abnormalita_ceka')
ROZ_LABEL = {'vyfakturovat': 'Fakturovat', 'storno': 'Stornovat', 'provoz': 'Na provoz',
             'nakup': 'Na nákup'}
ROZ_LABEL_REV = {v: k for k, v in ROZ_LABEL.items()}
# Kódy nákupčích z listu DATA („Nákupčí (pob.)") → individuální právo na tikety.
KODY_NAKUPCI = ['DR', 'SK', 'CK', 'VI', 'LT', 'NP', 'RD', 'HV', 'UP', 'KO', 'ML', 'MR',
                'OZ', 'VN']
KOD_PRAVO = {k: 'sankce_tiket_' + k.lower() for k in KODY_NAKUPCI}
# Unibrands: jediné, co smí — vidět dlaždici Nedodávky a psát tam Vyjádření
# nákupčího – jen řádky dodavatele UNIBRANDS. Žádné tikety.
PRAVO_UNIBRANDS = 'sankce_tiket_unibrands'
# Vedoucí pobočky: jen Nedodávky, vše jen pro čtení (včetně vyjádření nákupčích).
PRAVO_VEDOUCI_POBOCKY = 'sankce_vedouci_pobocky'
# VN nefiguruje v datech jako kód NAK — vedoucí nákupu píše vyjádření všude.
PRAVO_VEDOUCI_NAKUPU = KOD_PRAVO['VN']
# Zástup za všechny nákupčí (jen tikety): rozvine se na všechna KOD_PRAVO kromě VN (viz vykresli_sankce).
PRAVO_VSICHNI_NAKUPCI = 'sankce_tiket_vsichni_nakupci'


def _rozvin_prava(vsechna_prava) -> list:
    """Právo „všichni nákupčí" = jako by uživatel měl každý kód nákupčího.
    Platí JEN pro tikety (seznam + detail) — Nedodávky dostávají nerozvinutá práva.
    VN záměrně ne — vedoucí nákupu je samostatná role."""
    prava = list(vsechna_prava or [])
    if PRAVO_VSICHNI_NAKUPCI in prava:
        prava += [p for k, p in KOD_PRAVO.items() if k != 'VN' and p not in prava]
    return prava

_SANKCE_URL = 'https://analytikasys.jip-napoje.cz/sankce'


def _radku(n: int) -> str:
    """„1 řádek" / „3 řádky" / „5 řádků" — česky do e-mailů."""
    n = int(n or 0)
    return f'{n} ' + ('řádek' if n == 1 else 'řádky' if 2 <= n <= 4 else 'řádků')


_TIKET_STAV_LABELS = ('U nákupčího', 'U provozu', 'Částečně rozhodnuto', 'K fakturaci',
                      'Storno – ke kontrole', 'Stornováno', 'Nevyfakturováno',
                      'Abnormalita – ke kontrole', 'Abnormalita', 'Uzavřeno',
                      'Předáno na provoz', 'Předáno na nákup')
_TIKET_STAV_STYLE = _cell_style(*_TIKET_STAV_LABELS)
_ROZ_LABELS = ('Fakturovat', 'Stornovat', 'Na provoz', 'Na nákup')
_ROZ_STYLE = _cell_style(*_ROZ_LABELS)
# Řádek tiketu = barva podle rozhodnutí; dokud není, podle stavu dat.
_ROW_STYLE_TIKET_RADKY = _row_style('rozhodnuti_label', 'stav_label')
_ROW_STYLE_TIKETY = _row_style('stav_label')


# ── čistá logika (bez DB — testovatelná) ────────────────────────────────────
def _kod_nakupci(r) -> str:
    """Kód nákupčího řádku (sloupec „Nákupčí (pob.)"). Vezme první token, který
    odpovídá číselníku; jinak vrátí hodnotu tak, jak je — ať se řádky různých
    nákupčích neslijí do jednoho tiketu."""
    v = _s(r.get('nakupci_pob')).upper()
    if not v:
        return ''
    for tok in re.split(r'[^A-Z0-9]+', v):
        if tok in KOD_PRAVO:
            return tok
    return v[:20]


def _seskup_do_tiketu(radky: list, typ: str) -> OrderedDict:
    """Rozdělení řádků do tiketů: klíč = (IČO, dodavatel, kód nákupčího).
    Dodavatel s řádky DR i CK dostane 2 nákupní tikety, každý svému nákupčímu.
    Provozní tiket kód neřeší → jeden na dodavatele."""
    skup = OrderedDict()
    for r in radky:
        kod = _kod_nakupci(r) if typ == 'nakup' else ''
        skup.setdefault((_s(r.get('ico')), _s(r.get('jmeno_dodavatele')), kod), []).append(r)
    return skup


def _stav_tiketu_po_odeslani(fakt, prov, stor, nak, zbytek, tvrde_storno) -> str:
    """Stav tiketu po odeslání se řídí tím, co ZBÝVÁ udělat, ne mixem rozhodnutí.
    Pořadí je závazné:
    1. navržené storno čeká na palec → tiket musí být vidět u kontroly,
    2. zbyl nerozhodnutý řádek → „částečně", tiket zůstává u řešitele,
    3. nezbývá nic → tiket se uzavírá podle toho, co se v něm reálně stalo
       (k fakturaci / stornováno / předáno dál = archiv)."""
    if stor and not tvrde_storno:
        return 'storno_ceka'
    if zbytek:
        return 'castecne'
    if fakt:
        return 'vyfakturovano'
    if stor:
        return 'storno'
    return 'predano_provoz' if prov else 'predano_nakup'


def _tiket_cislo(tid) -> str:
    return f'T{int(tid):05d}'


def _tiket_rh(tid) -> str:
    """Klíč vlákna diskuze i historie tiketu (sdílí ho všechny jeho řádky)."""
    return f'T{int(tid)}'


def _tiket_prava(t: dict) -> tuple:
    """Kdo tiket zrovna řeší (adresáti notifikací)."""
    if _s(t.get('stav')) in TIKET_STAV_KONTROLA:
        return ('sankce_tiket_kontrola',)
    if _s(t.get('typ')) == 'provoz':
        return ('sankce_tiket_provoz',)
    p = KOD_PRAVO.get(_s(t.get('kod_nakupci')).upper())
    return (p,) if p else ()


# Práva, která vidí všechny tikety bez ohledu na směrování.
_TIKETY_VIDI_VSE = {'vse', 'sankce_ucetni', 'sankce_analytik', 'sankce_ctenar'}
# Práva, na která může být tiket směrovaný (viz _tiket_prava) → „Moje fronta".
_TIKETY_RESITELSKA = {'sankce_tiket_kontrola', 'sankce_tiket_provoz'} | set(KOD_PRAVO.values())


def _viditelne_tikety(tikety: list, vsechna_prava) -> list:
    """Účtárna, analytik, čtenář a admin vidí všechno; ostatní jen tikety, které
    jsou směrované na jejich právo (nákupčí vidí i své storno u kontroly)."""
    if _TIKETY_VIDI_VSE & set(vsechna_prava):
        return list(tikety)
    out = []
    for t in tikety:
        prava = set()
        kod_p = KOD_PRAVO.get(_s(t.get('kod_nakupci')).upper())
        if kod_p:
            prava.add(kod_p)
        if _s(t.get('typ')) == 'provoz':
            prava.add('sankce_tiket_provoz')
        if _s(t.get('stav')) in TIKET_STAV_KONTROLA:
            prava.add('sankce_tiket_kontrola')
        if prava & set(vsechna_prava):
            out.append(t)
    return out


# ── DB vrstva ───────────────────────────────────────────────────────────────
def _zapis_audit_bulk(zaznamy: list):
    """Hromadný zápis do sankce_audit jedním spojením. Položka =
    (tabulka, row_hash, radek_id, pole, stara, nova, user_id, jmeno)."""
    if not zaznamy:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.executemany(
            'INSERT INTO sankce_audit '
            '(tabulka,row_hash,radek_id,pole,stara_hodnota,nova_hodnota,user_id,jmeno) '
            'VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
            [(t, rh, rid, pole,
              None if st is None else str(st), None if no is None else str(no),
              uid, jm or '') for (t, rh, rid, pole, st, no, uid, jm) in zaznamy])
        conn.commit(); cur.close()
    except Exception as e:
        print(f'[sankce] _zapis_audit_bulk error: {e}')
    finally:
        conn.close()


def _nastav_stav_radku(ids: list, stav: str):
    """Hromadná změna stavu řádků sankce_vystaveni (bez auditu — ten píše volající)."""
    ids = [i for i in ids if i]
    if not ids:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.executemany('UPDATE sankce_vystaveni SET stav=%s WHERE id=%s',
                        [(stav, i) for i in ids])
        conn.commit(); cur.close()
    finally:
        conn.close()


def _zaloz_tikety(radky: list, typ: str, poznamka: str, user_id, user_name,
                  zdroj_tiket=None) -> list:
    """Založí tikety nad označenými řádky a přepne jejich data na Nákup/Provoz.
    Vrací [(tiket_id, kod_nakupci, jmeno_dodavatele, pocet_radku)]."""
    skup = _seskup_do_tiketu(radky, typ)
    if not skup:
        return []
    novy_stav = 'nakup' if typ == 'nakup' else 'provoz'
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    zalozene, audit = [], []
    try:
        cur = conn.cursor()
        for (ico, dod, kod), rows in skup.items():
            obd = sorted({_s(r.get('obdobi')) for r in rows if _s(r.get('obdobi'))})
            obd_txt = obd[0] if len(obd) == 1 else (f'{len(obd)} období' if obd else '')
            cur.execute(
                'INSERT INTO sankce_tikety '
                '(typ,stav,kod_nakupci,ico,jmeno_dodavatele,obdobi,poznamka,predal,zdroj_tiket) '
                'VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                (typ, novy_stav, kod, ico, dod, obd_txt, poznamka or '', user_name, zdroj_tiket))
            tid = cur.lastrowid
            cur.executemany(
                'INSERT IGNORE INTO sankce_tiket_radky (tiket_id,radek_id,row_hash) '
                'VALUES (%s,%s,%s)', [(tid, r.get('id'), r.get('row_hash')) for r in rows])
            cur.executemany('UPDATE sankce_vystaveni SET stav=%s WHERE id=%s',
                            [(novy_stav, r.get('id')) for r in rows])
            conn.commit()
            cislo = _tiket_cislo(tid)
            audit.append(('sankce_tikety', _tiket_rh(tid), tid, 'tiket_stav',
                          None, TIKET_STAV_LABEL[novy_stav], user_id, user_name))
            for r in rows:
                audit.append(('sankce_vystaveni', r.get('row_hash'), r.get('id'), 'stav',
                              STAV_LABEL.get(r.get('stav'), r.get('stav')),
                              STAV_LABEL[novy_stav], user_id, user_name))
                audit.append(('sankce_vystaveni', r.get('row_hash'), r.get('id'), 'tiket',
                              None, f'{cislo} ({TIKET_TYP_LABEL.get(typ, typ)})',
                              user_id, user_name))
            zalozene.append((tid, kod, dod, len(rows)))
        cur.close()
    except Exception as e:
        print(f'[sankce] _zaloz_tikety error: {e}')
    finally:
        conn.close()
    _zapis_audit_bulk(audit)
    return zalozene


def _nacti_tikety() -> list:
    """Seznam tiketů s dopočtem počtu položek a částky (Σ sankce po slevě).
    Částka se počítá živě z dat — po změně slevy sedí i ve starém tiketu.
    Archivované (předané dál) se sem nedostanou — viz TIKET_STAV_ARCHIV."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("""
            SELECT t.*,
              (SELECT COUNT(*) FROM sankce_tiket_radky r WHERE r.tiket_id=t.id) AS pocet_radku,
              (SELECT COUNT(*) FROM sankce_tiket_radky r
                 JOIN sankce_vystaveni v ON v.id=r.radek_id
                WHERE r.tiket_id=t.id
                  AND COALESCE(v.stav,'') NOT IN ('vyfakturovano','nevyfakturovano',
                                                  'odevzdano_uctarne')
                  AND NOT EXISTS (SELECT 1 FROM sankce_tiket_radky p
                                    JOIN sankce_tikety c ON c.id=p.tiket_id
                                   WHERE c.zdroj_tiket=t.id
                                     AND p.radek_id=r.radek_id)) AS zbyva_radku,
              (SELECT COALESCE(SUM(v.hodn_sankce*(1-COALESCE(v.sleva,0))),0)
                 FROM sankce_tiket_radky r JOIN sankce_vystaveni v ON v.id=r.radek_id
                WHERE r.tiket_id=t.id) AS castka,
              (SELECT GROUP_CONCAT(DISTINCT v.obdobi SEPARATOR '|')
                 FROM sankce_tiket_radky r JOIN sankce_vystaveni v ON v.id=r.radek_id
                WHERE r.tiket_id=t.id) AS obdobi_radku
            FROM sankce_tikety t
            WHERE t.stav NOT IN (""" + ','.join(['%s'] * len(TIKET_STAV_ARCHIV)) + """)
            ORDER BY t.id DESC
        """, TIKET_STAV_ARCHIV)
        rows = cur.fetchall()
        for t in rows:
            t['cislo'] = _tiket_cislo(t['id'])
            t['stav_label'] = TIKET_STAV_LABEL.get(t.get('stav'), t.get('stav') or '')
            t['typ_label'] = TIKET_TYP_LABEL.get(t.get('typ'), t.get('typ') or '')
            t['castka'] = float(t.get('castka') or 0)
            # Všechna období řádků tiketu — sloupec `obdobi` má u víc období jen „N období".
            t['obdobi_radku'] = [o for o in (t.get('obdobi_radku') or '').split('|') if o]
            for k in ('predano_at', 'zmeneno'):
                d = t.pop(k, None)
                t[k + '_txt'] = d.strftime('%d.%m.%Y %H:%M') if hasattr(d, 'strftime') else ''
        return rows
    finally:
        conn.close()


def _nacti_tiket_radky(tid) -> list:
    """Položky tiketu i s aktuálními daty řádku (řádek smazaný z dat se přeskočí)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT v.*, r.id AS tr_id, r.rozhodnuti FROM sankce_tiket_radky r '
                    'JOIN sankce_vystaveni v ON v.id=r.radek_id '
                    'WHERE r.tiket_id=%s ORDER BY r.id', (tid,))
        rows = cur.fetchall()
        predane = _predane_radky(tid)
        for r in rows:
            for k in ('obdobi_od', 'obdobi_do', 'import_at', 'imported_by'):
                r.pop(k, None)
            r['stav_label'] = STAV_LABEL.get(r.get('stav'), 'Nová data')
            r['rozhodnuti_label'] = ROZ_LABEL.get(r.get('rozhodnuti'), '')
            # Vyřízený nebo už předaný řádek se v tiketu nedá znovu rozhodnout.
            r['_hotovo'] = bool(_s(r.get('stav')) in _HOTOVE_STAVY
                                or r.get('id') in predane)
        return rows
    finally:
        conn.close()


# Vyřízené stavy řádku. „Odevzdáno účtárně" následuje až po „Fakturovat" — bez
# něj by se řádek po odevzdání v tiketu znovu tvářil jako otevřený.
_HOTOVE_STAVY = ('vyfakturovano', 'nevyfakturovano', 'odevzdano_uctarne')
_FAKT_STAVY = ('vyfakturovano', 'odevzdano_uctarne')


def _je_hlavni_admin(user_id) -> bool:
    """Hlavní administrátor (uživatel id 1) — jediný smí přepsat rozhodnutí
    v tiketu v jakémkoli stavu i u vyřízených a předaných řádků. Právo „vse"
    na to nestačí."""
    return str(user_id) == '1'


def _otevrene_radky(tid, radky: list) -> list:
    """Řádky tiketu, které ještě čekají na vyřízení. Hotové (Fakturovat /
    Nevyfakturovat) ani už předané do navazujícího tiketu se do dalšího
    odeslání nepočítají — jinak by tiket v „částečně rozhodnuto" posílal
    tatáž storna na kontrolu a zakládal tytéž tikety znovu."""
    predane = _predane_radky(tid)
    return [r for r in radky if _s(r.get('stav')) not in _HOTOVE_STAVY
            and r.get('id') not in predane]


def _predane_radky(tid) -> set:
    """{radek_id} řádků tiketu, které už mají navazující (dceřiný) tiket.
    Tiket v „částečně rozhodnuto" jde odeslat opakovaně — bez tohohle filtru
    by se pro tytéž řádky založil další tiket."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return set()
    try:
        cur = conn.cursor()
        cur.execute('SELECT r.radek_id FROM sankce_tiket_radky r '
                    'JOIN sankce_tikety c ON c.id=r.tiket_id '
                    'WHERE c.zdroj_tiket=%s', (tid,))
        return {r[0] for r in cur.fetchall()}
    except Exception as e:
        print(f'[sankce] _predane_radky error: {e}')
        return set()
    finally:
        conn.close()


def _mapa_tiketu_radku() -> dict:
    """{row_hash: tiket_id} — poslední (nejnovější) tiket řádku vyhrává. Slouží
    ke sdílení vlákna diskuze mezi řádkem sestavy a jeho tiketem."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor()
        cur.execute('SELECT row_hash, MAX(tiket_id) FROM sankce_tiket_radky '
                    'WHERE row_hash IS NOT NULL GROUP BY row_hash')
        return {r[0]: r[1] for r in cur.fetchall()}
    finally:
        conn.close()


def _uloz_rozhodnuti(dvojice: list):
    """Uloží rozhodnutí k položkám tiketu. Položka = (rozhodnuti|None, tr_id)."""
    if not dvojice:
        return
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        cur.executemany('UPDATE sankce_tiket_radky SET rozhodnuti=%s WHERE id=%s', dvojice)
        conn.commit(); cur.close()
    finally:
        conn.close()


def _uprav_tiket(tid, stav=None, poznamka=None):
    conn = intranet_data.get_db_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        if stav is not None:
            cur.execute('UPDATE sankce_tikety SET stav=%s WHERE id=%s', (stav, tid))
        if poznamka is not None:
            cur.execute('UPDATE sankce_tikety SET poznamka=%s WHERE id=%s', (poznamka, tid))
        conn.commit(); cur.close()
    finally:
        conn.close()


# Stavy, ve kterých tiket čeká na řešitele — jen ty synchronizace se sestavou zavírá.
# Tikety u druhotné kontroly vyřídí palec (ten vyřízené řádky sám přeskočí).
_TIKET_STAV_SYNC = ('nakup', 'provoz', 'castecne')


def _synchronizuj_tikety(radek_ids=None, user_id=None, user_name=None) -> list:
    """Synchronizace tiketů se sestavou „Sankce k vystavení". Když účtárna vyřídí
    řádky přímo v sestavě (Fakturovat / Nevyfakturovat / Odevzdáno účtárně), tiket
    o tom neví a dál visí řešiteli ve frontě. Tiket, kterému nezbyl žádný otevřený
    řádek, se uzavře stejně, jako kdyby rozhodl řešitel: aspoň jeden řádek
    k fakturaci → „K fakturaci", jinak „Stornováno". Bez e-mailů — řádky vyřídila
    účtárna sama. radek_ids omezí kontrolu na tikety s těmito řádky (None = všechny).
    Vrací [(tiket_id, novy_stav)]."""
    if radek_ids is not None:
        radek_ids = [i for i in radek_ids if i]
        if not radek_ids:
            return []
    hot = ','.join(['%s'] * len(_HOTOVE_STAVY))
    fak = ','.join(['%s'] * len(_FAKT_STAVY))
    syn = ','.join(['%s'] * len(_TIKET_STAV_SYNC))
    params = list(_HOTOVE_STAVY) + list(_FAKT_STAVY) + list(_TIKET_STAV_SYNC)
    filtr = ''
    if radek_ids is not None:
        filtr = ('AND t.id IN (SELECT tiket_id FROM sankce_tiket_radky WHERE radek_id IN ('
                 + ','.join(['%s'] * len(radek_ids)) + '))')
        params += list(radek_ids)
    conn = intranet_data.get_db_connection()
    if not conn:
        return []
    zmeny = []
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f"""
            SELECT t.id, t.stav,
              SUM(COALESCE(v.stav,'') NOT IN ({hot})
                  AND NOT EXISTS (SELECT 1 FROM sankce_tiket_radky p
                                    JOIN sankce_tikety c ON c.id=p.tiket_id
                                   WHERE c.zdroj_tiket=t.id
                                     AND p.radek_id=r.radek_id)) AS otevrene,
              SUM(v.stav IN ({fak})) AS fakt,
              SUM(v.stav = 'nevyfakturovano') AS stor
            FROM sankce_tikety t
            JOIN sankce_tiket_radky r ON r.tiket_id=t.id
            JOIN sankce_vystaveni v ON v.id=r.radek_id
            WHERE t.stav IN ({syn}) {filtr}
            GROUP BY t.id, t.stav
            HAVING otevrene=0 AND (fakt>0 OR stor>0)
        """, tuple(params))
        for t in cur.fetchall():
            novy = 'vyfakturovano' if t['fakt'] else 'storno'
            # Podmínka na starý stav: souběžně odeslané rozhodnutí řešitele vyhrává.
            cur.execute('UPDATE sankce_tikety SET stav=%s WHERE id=%s AND stav=%s',
                        (novy, t['id'], t['stav']))
            if cur.rowcount:
                zmeny.append((t['id'], t['stav'], novy))
        conn.commit(); cur.close()
    except Exception as e:
        print(f'[sankce] _synchronizuj_tikety error: {e}')
        return []
    finally:
        conn.close()
    jmeno = f'{user_name or "Systém"} (řádky vyřízeny v sestavě)'
    _zapis_audit_bulk([('sankce_tikety', _tiket_rh(tid), tid, 'tiket_stav',
                        TIKET_STAV_LABEL.get(stary), TIKET_STAV_LABEL[novy],
                        user_id, jmeno) for tid, stary, novy in zmeny])
    return [(tid, novy) for tid, _, novy in zmeny]


def _hlaska_synchronizace(zmeny: list) -> str:
    """Text notifikace o tiketech uzavřených synchronizací se sestavou."""
    cisla = ', '.join(f'{_tiket_cislo(tid)} → {TIKET_STAV_LABEL[novy]}'
                      for tid, novy in zmeny)
    return f'Tikety uzavřené podle sestavy (žádný řádek už nečeká na řešitele): {cisla}'


def _smaz_tiket(tid, user_id, user_name) -> int:
    """Úplné smazání tiketu (jen 'vse'): vazby, historie i diskuze tiketu zmizí.
    Řádky, které ještě čekají na vyřízení (Nákup/Provoz), se vrátí na Rozpracováno,
    už vyřízené (Fakturovat/Nevyfakturovat) zůstanou. Vrací počet vrácených řádků."""
    rh = _tiket_rh(tid)
    conn = intranet_data.get_db_connection()
    if not conn:
        return 0
    vsechny, vraceno = [], []
    try:
        cur = conn.cursor(buffered=True)
        cur.execute('SELECT v.id, v.row_hash, v.stav FROM sankce_tiket_radky r '
                    'JOIN sankce_vystaveni v ON v.id = r.radek_id WHERE r.tiket_id=%s', (tid,))
        vsechny = list(cur.fetchall())
        vraceno = [r for r in vsechny if r[2] in ('nakup', 'provoz')]
        if vraceno:
            cur.executemany('UPDATE sankce_vystaveni SET stav=%s WHERE id=%s',
                            [('rozpracovano', r[0]) for r in vraceno])
        cur.execute('DELETE FROM sankce_tiket_radky WHERE tiket_id=%s', (tid,))
        cur.execute('DELETE FROM sankce_tikety WHERE id=%s', (tid,))
        for tab in ('sankce_audit', 'sankce_chat', 'sankce_chat_precteno'):
            cur.execute(f'DELETE FROM {tab} WHERE tabulka=%s AND row_hash=%s',
                        ('sankce_tikety', rh))
        conn.commit(); cur.close()
    except Exception as e:
        print(f'[sankce] _smaz_tiket error: {e}')
        return 0
    finally:
        conn.close()
    cislo = _tiket_cislo(tid)
    _zapis_audit_bulk(
        [('sankce_vystaveni', r[1], r[0], 'tiket', cislo, 'smazán', user_id, user_name)
         for r in vsechny]
        + [('sankce_vystaveni', r[1], r[0], 'stav', STAV_LABEL.get(r[2], r[2]),
            STAV_LABEL['rozpracovano'], user_id, user_name) for r in vraceno])
    return len(vraceno)


def _notifikuj_tiket(prava, predmet: str, text: str):
    """Zvoneček + e-mail všem s daným právem. Běží mimo event loop (DB + SMTP).
    Pozdrav, odkaz do modulu a patičku doplní tahle funkce — volající píše jen věc."""
    prava = tuple(p for p in prava if p)
    if not prava:
        return
    telo = (f'Dobrý den,\n\n{text}\n\n'
            f'Otevřít modul Sankce → Tikety: {_SANKCE_URL}\n\n'
            'Tato zpráva byla odeslána automaticky systémem MojeJIPka.')
    try:
        for uid in (intranet_data.ziskej_uzivatele_s_pravem(*prava) or {}):
            try:
                intranet_notifikace.pridej(uid, predmet, 'info')
            except Exception:
                pass
        for em in (intranet_data.ziskej_emaily_s_pravem(*prava) or []):
            try:
                intranet_emaily.odesli_upozorneni_email(em, predmet, telo)
            except Exception as e:
                print(f'[sankce] mail tiketu ({em}): {e}')
    except Exception as e:
        print(f'[sankce] _notifikuj_tiket error: {e}')


def _odesli_rozhodnuti(tiket: dict, radky: list, user_id, user_name,
                       tvrde_storno: bool = False) -> tuple:
    """Odeslání rozhodnutí řešitelem. „Fakturovat", „Na provoz" a „Na nákup" se
    promítnou do dat hned (postoupení navíc založí navazující tiket druhé
    strany), „Stornovat" čeká na palec druhotné kontroly.
    S právem „Tvrdé storno" (tvrde_storno) jde storno rovnou na „Nevyfakturovat"
    a neposílá se o něm žádný e-mail.
    Vrací (novy_stav_tiketu, hlaska)."""
    tid = tiket.get('id')
    zive = _otevrene_radky(tid, radky)  # už vyřízené řádky do rozhodování nevstupují
    if _je_hlavni_admin(user_id):
        # Hlavní admin: vyřízený/předaný řádek vstoupí znovu jen při ZMĚNĚ
        # rozhodnutí — opakované odeslání by jinak zakládalo duplicitní tikety.
        puvodni = {r.get('tr_id'): r.get('rozhodnuti') for r in _nacti_tiket_radky(tid)}
        otevrene = {r.get('tr_id') for r in zive}
        zive += [r for r in radky if r.get('tr_id') not in otevrene and r.get('rozhodnuti')
                 and r.get('rozhodnuti') != puvodni.get(r.get('tr_id'))]
    fakt =[r for r in zive if r.get('rozhodnuti') == 'vyfakturovat']
    prov = [r for r in zive if r.get('rozhodnuti') == 'provoz']
    stor = [r for r in zive if r.get('rozhodnuti') == 'storno']
    nak = [r for r in zive if r.get('rozhodnuti') == 'nakup']
    if not (fakt or prov or stor or nak):
        return None, 'Není vyplněné žádné rozhodnutí.'
    zbytek = [r for r in zive if not r.get('rozhodnuti')]
    novy = _stav_tiketu_po_odeslani(fakt, prov, stor, nak, zbytek, tvrde_storno)
    rh, cislo = _tiket_rh(tid), _tiket_cislo(tid)
    _uloz_rozhodnuti([(r.get('rozhodnuti') or None, r.get('tr_id')) for r in radky])

    audit = [('sankce_tikety', rh, tid, 'tiket_stav',
              TIKET_STAV_LABEL.get(tiket.get('stav')), TIKET_STAV_LABEL[novy],
              user_id, user_name)]
    for r in zive:
        if r.get('rozhodnuti'):
            audit.append(('sankce_tikety', rh, tid, 'rozhodnuti', None,
                          f"{r.get('nase_cislo') or r.get('id')} → "
                          f"{ROZ_LABEL[r['rozhodnuti']]}", user_id, user_name))
    if fakt:
        _nastav_stav_radku([r.get('id') for r in fakt], 'vyfakturovano')
        for r in fakt:
            audit.append(('sankce_vystaveni', r.get('row_hash'), r.get('id'), 'stav',
                          STAV_LABEL.get(r.get('stav')), STAV_LABEL['vyfakturovano'],
                          user_id, user_name))
    if stor and tvrde_storno:
        _nastav_stav_radku([r.get('id') for r in stor], 'nevyfakturovano')
        for r in stor:
            audit.append(('sankce_vystaveni', r.get('row_hash'), r.get('id'), 'stav',
                          STAV_LABEL.get(r.get('stav')), STAV_LABEL['nevyfakturovano'],
                          user_id, user_name))
        audit.append(('sankce_tikety', rh, tid, 'tiket_stav', None,
                      'Tvrdé storno (bez druhotné kontroly)', user_id, user_name))
    _zapis_audit_bulk(audit)

    if prov:
        _zaloz_tikety(prov, 'provoz', f'Postoupeno z tiketu {cislo}',
                      user_id, user_name, zdroj_tiket=tid)
    zal_nak = []
    if nak:
        zal_nak = _zaloz_tikety(nak, 'nakup', f'Vráceno z tiketu {cislo}',
                                user_id, user_name, zdroj_tiket=tid)
    _uprav_tiket(tid, stav=novy)

    dod = _s(tiket.get('jmeno_dodavatele'))
    if fakt:
        _notifikuj_tiket(('vse', 'sankce_ucetni'),
                         f'Sankce – {cislo} k fakturaci ({dod})',
                         f'{user_name} rozhodl(a) o fakturaci {_radku(len(fakt))} '
                         f'dodavatele {dod}. Řádky jsou ve stavu „Fakturovat".')
    if prov:
        _notifikuj_tiket(('sankce_tiket_provoz',),
                         f'Sankce – nový tiket pro provoz ({dod})',
                         f'{user_name} postoupil(a) {_radku(len(prov))} dodavatele {dod} '
                         f'na provoz (z tiketu {cislo}).')
    for ntid, kod, ndod, n in zal_nak:
        _notifikuj_tiket((KOD_PRAVO.get(kod),),
                         f'Sankce – nový tiket pro nákup ({ndod})',
                         f'{user_name} vrátil(a) {_radku(n)} dodavatele {ndod} '
                         f'na nákup (z tiketu {cislo}).')
    if stor and not tvrde_storno:
        _notifikuj_tiket(('sankce_tiket_kontrola',),
                         f'Sankce – {cislo} ke schválení storna ({dod})',
                         f'{user_name} navrhuje stornovat {_radku(len(stor))} dodavatele '
                         f'{dod}. Bez vašeho schválení se data nemění.')
    if stor and tvrde_storno:
        return novy, (f'Rozhodnutí odesláno: {TIKET_STAV_LABEL[novy]} — tvrdé storno, '
                      f'{_radku(len(stor))} rovnou na „Nevyfakturovat" (bez kontroly a mailu). '
                      f'Fakturovat {len(fakt)}, provoz {len(prov)}, nákup {len(nak)}.')
    return novy, (f'Rozhodnutí odesláno: {TIKET_STAV_LABEL[novy]} '
                  f'(fakturovat {len(fakt)}, storno {len(stor)}, provoz {len(prov)}, '
                  f'nákup {len(nak)}).')


def _palec_kontrola(tiket: dict, radky: list, schvaleno: bool, user_id, user_name) -> str:
    """Druhotná kontrola storna i abnormality. Schváleno → tiket jde dál a mail jde
    účtárně. Zamítnuto → data se nemění a tiket se vrací řešiteli."""
    tid = tiket.get('id')
    rh, cislo = _tiket_rh(tid), _tiket_cislo(tid)
    stor = [r for r in radky if r.get('rozhodnuti') == 'storno'
            and _s(r.get('stav')) not in _HOTOVE_STAVY]
    dod = _s(tiket.get('jmeno_dodavatele'))
    je_abn = _s(tiket.get('stav')) == 'abnormalita_ceka'
    if je_abn and schvaleno:
        _uprav_tiket(tid, stav='abnormalita')
        _zapis_audit_bulk([('sankce_tikety', rh, tid, 'tiket_stav',
                            TIKET_STAV_LABEL.get(tiket.get('stav')),
                            TIKET_STAV_LABEL['abnormalita'], user_id, user_name)])
        _notifikuj_tiket(('vse', 'sankce_ucetni'),
                         f'Sankce – {cislo} označen jako abnormalita ({dod})',
                         f'{user_name} schválil(a) abnormalitu u dodavatele {dod}. '
                         f'Data se nezměnila, důvod najdete v diskuzi tiketu.')
        return 'Abnormalita schválena — tiket čeká na účtárnu, data beze změny.'
    if schvaleno:
        _nastav_stav_radku([r.get('id') for r in stor], 'nevyfakturovano')
        # Zbyly nerozhodnuté řádky → tiket se vrací řešiteli, ne do „Storno".
        # Vyřízené / předané řádky bez rozhodnutí tiket nedrží (jinak visí u řešitele).
        zbyva = [r for r in _otevrene_radky(tid, radky) if not r.get('rozhodnuti')]
        novy = ('provoz' if _s(tiket.get('typ')) == 'provoz' else 'nakup') if zbyva \
            else 'storno'
        audit = [('sankce_vystaveni', r.get('row_hash'), r.get('id'), 'stav',
                  STAV_LABEL.get(r.get('stav')), STAV_LABEL['nevyfakturovano'],
                  user_id, user_name)
                 for r in stor]
        audit.append(('sankce_tikety', rh, tid, 'tiket_stav',
                      TIKET_STAV_LABEL.get(tiket.get('stav')), TIKET_STAV_LABEL[novy],
                      user_id, user_name))
        _zapis_audit_bulk(audit)
        _uprav_tiket(tid, stav=novy)
        _notifikuj_tiket(('vse', 'sankce_ucetni'),
                         f'Sankce – {cislo} storno schváleno ({dod})',
                         f'{user_name} schválil(a) storno {_radku(len(stor))} dodavatele '
                         f'{dod}. Řádky jsou ve stavu „Nevyfakturovat".')
        if zbyva:
            return (f'Storno schváleno — {_radku(len(stor))} přešlo na „Nevyfakturovat". '
                    f'Tiket zůstává otevřený, {_radku(len(zbyva))} čeká na rozhodnutí.')
        return f'Storno schváleno — {_radku(len(stor))} přešlo na „Nevyfakturovat".'

    vec = 'Abnormalita' if je_abn else 'Storno'
    zpet = 'provoz' if _s(tiket.get('typ')) == 'provoz' else 'nakup'
    if not je_abn:
        _uloz_rozhodnuti([(None, r.get('tr_id')) for r in stor])
    _uprav_tiket(tid, stav=zpet)
    _zapis_audit_bulk([('sankce_tikety', rh, tid, 'tiket_stav',
                        TIKET_STAV_LABEL.get(tiket.get('stav')), TIKET_STAV_LABEL[zpet],
                        user_id, user_name)])
    _notifikuj_tiket(_tiket_prava({'typ': tiket.get('typ'), 'stav': zpet,
                                   'kod_nakupci': tiket.get('kod_nakupci')}),
                     f'Sankce – {cislo} {vec.lower()} vráceno k přepracování ({dod})',
                     f'{user_name} {vec.lower()} neschválil(a). Tiket {cislo} je zpět u vás '
                     f'a data se nezměnila. Důvod najdete v diskuzi tiketu.')
    return f'{vec} zamítnuto — tiket se vrátil řešiteli, data se nezměnila.'


# ── UI: seznam tiketů + detail ──────────────────────────────────────────────
def _col_defs_tikety() -> list:
    return [
        _col_chat(),
        {'headerName': '', 'field': '_eye', 'width': 46, 'minWidth': 46, 'maxWidth': 46,
         'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
         'filter': False, 'suppressSizeToFit': True, 'suppressAutoSize': True,
         ':cellRenderer': _EYE_RENDERER,
         'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
         'headerTooltip': 'Historie tiketu'},
        {'headerName': 'Tiket', 'field': 'cislo', 'width': 100, 'pinned': 'left',
         'sortable': True, 'cellStyle': {'fontFamily': 'monospace', 'fontWeight': '600',
                                         'color': '#334155'}},
        {'headerName': 'Stav', 'field': 'stav_label', 'width': 180, 'sortable': True,
         ':cellStyle': _TIKET_STAV_STYLE},
        {'headerName': 'Směr', 'field': 'typ_label', 'width': 95, 'sortable': True},
        {'headerName': 'Nákupčí', 'field': 'kod_nakupci', 'width': 100, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace'},
         'headerTooltip': 'Kód nákupčího (vlastník tiketu)'},
        {'headerName': 'IČO', 'field': 'ico', 'width': 100, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px', 'color': '#475569'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 280, 'sortable': True,
         'cellStyle': {'fontWeight': '600'}},
        {'headerName': 'Období', 'field': 'obdobi', 'width': 140, 'sortable': True},
        {'headerName': 'Položek', 'field': 'pocet_radku', 'width': 100, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT,
         'headerTooltip': 'Všechny řádky tiketu včetně už vyřízených a předaných'},
        {'headerName': 'Zbývá', 'field': 'zbyva_radku', 'width': 90, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT,
         'headerTooltip': 'Řádky, které v tiketu ještě čekají na rozhodnutí '
                          '(bez vyřízených a bez předaných do navazujícího tiketu)'},
        {'headerName': 'Sankce celkem', 'field': 'castka', 'width': 150, 'sortable': True,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'cellStyle': {'fontWeight': 'bold'},
         'headerTooltip': 'Σ Hodn. sankce po slevě (počítá se živě z dat)'},
        {'headerName': 'Předáno dne', 'field': 'predano_at_txt', 'width': 140, 'sortable': True},
        {'headerName': 'Předal', 'field': 'predal', 'width': 170, 'sortable': True},
        {'headerName': 'Poznámka', 'field': 'poznamka', 'width': 240, 'sortable': True},
    ]


def _col_defs_tiket_radky(volby: list, editovatelne: bool) -> list:
    cols = []
    if editovatelne:
        cols.append(
            {'headerName': '', 'field': '_sel', 'width': 44, 'minWidth': 44, 'maxWidth': 44,
             'pinned': 'left', 'headerCheckboxSelection': True,
             ':checkboxSelection': "function(p){return !(p.data&&p.data._hotovo);}",
             'headerCheckboxSelectionFilteredOnly': True,
             'sortable': False, 'editable': False, 'resizable': False, 'filter': False,
             'suppressSizeToFit': True, 'suppressAutoSize': True, 'suppressMovable': True,
             'headerTooltip': 'Označení řádků — rozhodnutí se nastaví všem najednou '
                              '(rozsah: Shift+klik)'})
    return cols + [
        {'headerName': 'Poř. č.', 'field': 'nase_cislo', 'width': 104, 'pinned': 'left',
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Kód zboží', 'field': 'kod_zbozi', 'width': 110,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Název zboží', 'field': 'nazev_zbozi', 'width': 260},
        {'headerName': 'Č. objednávky', 'field': 'cislo_objednavky', 'width': 120},
        {'headerName': 'Období', 'field': 'obdobi', 'width': 120},
        {'headerName': 'Dod. pozdě MJ', 'field': 'dod_pozde_mj', 'width': 120,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Hodn. sankce', 'field': 'hodn_sankce', 'width': 130,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'cellStyle': {'fontWeight': 'bold'}},
        {'headerName': 'Stav dat', 'field': 'stav_label', 'width': 150,
         ':cellStyle': _STAV_STYLE, 'editable': False},
        {'headerName': 'Rozhodnutí', 'field': 'rozhodnuti_label', 'width': 150,
         ':editable': ('function(p){return %s && !(p.data&&p.data._hotovo);}'
                       % ('true' if editovatelne else 'false')),
         'cellEditor': 'agSelectCellEditor',
         'cellEditorParams': {'values': volby}, ':cellStyle': _ROZ_STYLE,
         'headerTooltip': 'Co s řádkem uděláme (klikem změníte). Už vyřízené '
                          'a předané řádky měnit nelze.'},
    ]


def _poznamka_tiketu(t: dict):
    """Poznámka pod hlavičkou; „…z tiketu T00024" je odkaz na náhled zdroje."""
    if not _s(t.get('poznamka')):
        return
    lbl = ui.label(f"\U0001F4DD {t['poznamka']}").classes('text-xs text-gray-500 px-5 pb-1')
    zdroj = t.get('zdroj_tiket')
    if zdroj:
        lbl.classes('underline cursor-pointer hover:text-blue-700') \
            .tooltip('Zobrazit náhled zdrojového tiketu') \
            .on('click', lambda z=int(zdroj): _nahled_tiketu(z))


def _nacti_tiket(tid) -> dict:
    """Hlavička jednoho tiketu (pro náhled předchůdce z diskuze)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT * FROM sankce_tikety WHERE id=%s', (tid,))
        t = cur.fetchone() or {}
        if t:
            t['cislo'] = _tiket_cislo(t['id'])
            t['stav_label'] = TIKET_STAV_LABEL.get(t.get('stav'), t.get('stav') or '')
            t['typ_label'] = TIKET_TYP_LABEL.get(t.get('typ'), t.get('typ') or '')
        return t
    finally:
        conn.close()


def _nahled_tiketu(tid):
    """Jen ke čtení: tiket, ze kterého sem byla předána diskuze (odkaz „z tiketu …")."""
    t = _nacti_tiket(tid)
    if not t:
        ui.notify('Tiket už neexistuje.', type='warning', position='top')
        return
    radky = _nacti_tiket_radky(t['id'])
    barvy = _PALETA.get(t['stav_label'])
    with ui.dialog() as d, ui.card().classes('p-0 rounded-2xl gap-0') \
            .style('min-width:900px;max-width:96vw'):
        with ui.row().classes('w-full items-center gap-3 px-5 pt-4 pb-2'):
            ui.icon('history_toggle_off', color='grey-7').classes('text-2xl')
            with ui.column().classes('gap-0'):
                ui.label(f"Tiket {t['cislo']} — {_s(t.get('jmeno_dodavatele')) or '—'}") \
                    .classes('text-lg font-bold text-gray-800')
                ui.label(' · '.join(x for x in (
                    t['typ_label'], _s(t.get('kod_nakupci')), _s(t.get('obdobi')),
                    _radku(len(radky)),
                    f"předal {_s(t.get('predal'))}" if _s(t.get('predal')) else '') if x)) \
                    .classes('text-xs text-gray-500')
            ui.space()
            ui.label(t['stav_label']).classes('px-3 py-1 rounded-lg text-sm font-bold') \
                .style(f'background:{barvy[0]};color:{barvy[1]}' if barvy else '')
            ui.button(icon='close', on_click=d.close).props('flat round dense color=grey-7')
        _poznamka_tiketu(t)
        ui.separator()
        ui.aggrid({'columnDefs': _col_defs_tiket_radky([], False), 'rowData': radky,
                   'defaultColDef': {'resizable': True, 'sortable': True, 'filter': True},
                   'rowHeight': 32, ':getRowStyle': _ROW_STYLE_TIKET_RADKY}) \
            .classes('w-full').style('height:46vh')
        ui.label('Náhled — rozhodovat lze jen v aktuálním tiketu.') \
            .classes('text-xs text-gray-400 px-5 py-2')
    d.open()


def _otevri_tiket(t: dict, user_id, user_name, vsechna_prava, refresh):
    """Detail tiketu: položky s rozhodnutím + akce podle role (řešitel / druhotná
    kontrola / účtárna). Data se mění výhradně přes tlačítka tady."""
    tid = t.get('id')
    rh, cislo = _tiket_rh(tid), _tiket_cislo(tid)
    stav = _s(t.get('stav'))
    typ = _s(t.get('typ'))
    dod = _s(t.get('jmeno_dodavatele'))
    ma_vse = 'vse' in vsechna_prava
    je_ucetni = ma_vse or 'sankce_ucetni' in vsechna_prava
    resitel = ('sankce_tiket_provoz',) if typ == 'provoz' else \
              (KOD_PRAVO.get(_s(t.get('kod_nakupci')).upper()),)
    muze_resit = ma_vse or bool({p for p in resitel if p} & set(vsechna_prava))
    muze_palec = ma_vse or 'sankce_tiket_kontrola' in vsechna_prava
    tvrde_storno = ma_vse or 'sankce_tiket_tvrde_storno' in vsechna_prava
    rozhoduje_se = stav in ('nakup', 'provoz', 'castecne')
    # Hlavní admin (id 1) mění rozhodnutí v kterémkoli stavu tiketu i u řádků,
    # které ostatním zamyká _hotovo (vyřízené / předané).
    hlavni_admin = _je_hlavni_admin(user_id)
    editovatelne = hlavni_admin or (muze_resit and rozhoduje_se)

    radky = _nacti_tiket_radky(tid)
    if hlavni_admin:
        for r in radky:
            r['_hotovo'] = False
    volby = ['', ROZ_LABEL['vyfakturovat'], ROZ_LABEL['storno']]
    volby.append(ROZ_LABEL['provoz'] if typ == 'nakup' else ROZ_LABEL['nakup'])

    with ui.dialog() as dlg, ui.card().classes('p-0 rounded-2xl gap-0') \
            .style('min-width:960px;max-width:96vw'):
        with ui.row().classes('items-center gap-3 px-5 pt-4 pb-2 w-full'):
            ui.icon('confirmation_number', color='primary').classes('text-2xl')
            with ui.column().classes('gap-0'):
                ui.label(f'Tiket {cislo} — {dod or "dodavatel"}') \
                    .classes('text-lg font-bold text-gray-800')
                ui.label(f'{TIKET_TYP_LABEL.get(typ, typ)}'
                         + (f' / {t.get("kod_nakupci")}' if t.get('kod_nakupci') else '')
                         + f' · období {t.get("obdobi") or "—"}'
                         + f' · předal {t.get("predal") or "—"} {t.get("predano_at_txt") or ""}') \
                    .classes('text-xs text-gray-500')
            ui.space()
            ui.label(TIKET_STAV_LABEL.get(stav, stav)).classes(
                'px-3 py-1 rounded-lg text-sm font-bold bg-gray-100 text-gray-700')
            ui.button(icon='close', on_click=dlg.close).props('flat round dense color=grey-7')
        _poznamka_tiketu(t)
        ui.separator()

        g = ui.aggrid({
            'columnDefs': _col_defs_tiket_radky(volby, editovatelne),
            'rowData': radky,
            'defaultColDef': {'resizable': True, 'sortable': True, 'filter': True},
            'rowHeight': 32,
            'singleClickEdit': True,
            'stopEditingWhenCellsLoseFocus': True,
            'rowSelection': 'multiple',
            'suppressRowClickSelection': True,
            ':getRowStyle': _ROW_STYLE_TIKET_RADKY,
            ':getRowId': "function(p){var d=p.data||{};return ''+(d.tr_id!=null?d.tr_id:'');}",
        }).classes('w-full').style('height:46vh')

        async def _on_roz(e):
            a = e.args or {}
            if (a.get('colId') or '') != 'rozhodnuti_label':
                return
            d = a.get('data') or {}
            kod = ROZ_LABEL_REV.get(a.get('newValue') or '')

            # Označené řádky (checkboxy vlevo) → nastav rozhodnutí všem najednou.
            try:
                sel = await ui.run_javascript(
                    f'const c=getElement({g.id});'
                    "return (c&&c.run_grid_method)?"
                    "c.run_grid_method('getSelectedRows').map(r=>r.tr_id):[];",
                    timeout=5,
                )
            except Exception:
                sel = []
            sel = {str(x) for x in (sel or []) if x is not None}

            cile = {str(d.get('tr_id'))}
            if str(d.get('tr_id')) in sel and len(sel) > 1:
                cile = sel

            for r in radky:
                if str(r.get('tr_id')) in cile and not r.get('_hotovo'):
                    r['rozhodnuti'] = kod
                    r['rozhodnuti_label'] = ROZ_LABEL.get(kod, '')
            if len(cile) > 1:
                g.run_grid_method('setGridOption', 'rowData', radky)
                ui.notify(f'„{ROZ_LABEL.get(kod, "—")}" nastaveno u {len(cile)} označených řádků.',
                          type='positive', position='top', timeout=3000)
        g.on('cellValueChanged', _on_roz)

        def _vse(kod):
            for r in radky:
                if r.get('_hotovo'):      # vyřízené a předané řádky se nepřepisují
                    continue
                r['rozhodnuti'] = kod
                r['rozhodnuti_label'] = ROZ_LABEL.get(kod, '')
            g.run_grid_method('setGridOption', 'rowData', radky)

        async def _odeslat(e):
            # vypnuté tlačítko NiceGUI ignoruje i na serveru → dvojklik nezaloží tikety 2×
            e.sender.disable()
            try:
                novy, hlaska = await asyncio.to_thread(
                    _odesli_rozhodnuti, t, radky, user_id, user_name, tvrde_storno)
            finally:
                if not e.sender.is_deleted:
                    e.sender.enable()
            if not novy:
                ui.notify(hlaska, type='warning', position='top', timeout=6000)
                return
            intranet_logger.log_activity(user_name, 'Sankce',
                                         f'Tiket {cislo}: rozhodnutí → {TIKET_STAV_LABEL[novy]}')
            ui.notify(hlaska, type='positive', position='top', timeout=6000, multi_line=True)
            dlg.close()
            refresh()

        async def _palec(schvaleno: bool):
            hlaska = await asyncio.to_thread(
                _palec_kontrola, t, radky, schvaleno, user_id, user_name)
            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'Tiket {cislo}: {"abnormalita" if stav == "abnormalita_ceka" else "storno"} '
                f'{"schváleno" if schvaleno else "zamítnuto"}')
            ui.notify(hlaska, type='positive' if schvaleno else 'warning',
                      position='top', timeout=7000, multi_line=True)
            dlg.close()
            refresh()

        def _abnormalita():
            """Netypický případ — tiket se odloží a data zůstanou beze změny."""
            with ui.dialog() as d2, ui.card().classes('p-5 gap-3').style('min-width:520px'):
                ui.label('Označit případ jako abnormalitu').classes('text-lg font-bold')
                ui.label('Data se nezmění. Popište, co je na případu nestandardní — '
                         'text se uloží do diskuze tiketu a půjde ke schválení '
                         'druhotné kontrole.').classes('text-sm text-gray-500')
                duvod = ui.textarea(placeholder='Důvod…').props('outlined autogrow') \
                    .classes('w-full')

                async def _ok():
                    txt = (duvod.value or '').strip()
                    if not txt:
                        ui.notify('Vyplňte důvod.', type='warning', position='top')
                        return

                    def _prace():
                        _uprav_tiket(tid, stav='abnormalita_ceka')
                        _pridej_chat('sankce_tikety', rh, user_id, user_name,
                                     f'⚠️ Abnormalita: {txt}')
                        _zapis_audit_bulk([('sankce_tikety', rh, tid, 'tiket_stav',
                                            TIKET_STAV_LABEL.get(stav),
                                            TIKET_STAV_LABEL['abnormalita_ceka'],
                                            user_id, user_name)])
                        _notifikuj_tiket(('sankce_tiket_kontrola',),
                                         f'Sankce – {cislo} ke schválení abnormality ({dod})',
                                         f'{user_name} navrhuje označit případ dodavatele '
                                         f'{dod} jako abnormalitu. Bez vašeho schválení se '
                                         f'stav tiketu nemění.\n\nDůvod: {txt}')
                    await asyncio.to_thread(_prace)
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Tiket {cislo}: abnormalita')
                    ui.notify('Abnormalita odeslána ke schválení druhotné kontrole.',
                              type='warning', position='top', timeout=6000)
                    d2.close(); dlg.close(); refresh()

                with ui.row().classes('w-full justify-end gap-2'):
                    ui.button('Zrušit', on_click=d2.close).props('flat no-caps')
                    ui.button('Označit', on_click=_ok).props('unelevated color=warning no-caps')
            d2.open()

        async def _uzavrit():
            await asyncio.to_thread(_uprav_tiket, tid, 'uzavreno')
            await asyncio.to_thread(_zapis_audit_bulk, [
                ('sankce_tikety', rh, tid, 'tiket_stav', TIKET_STAV_LABEL.get(stav),
                 TIKET_STAV_LABEL['uzavreno'], user_id, user_name)])
            intranet_logger.log_activity(user_name, 'Sankce', f'Tiket {cislo}: uzavřen')
            ui.notify('Tiket uzavřen.', type='positive', position='top-right', timeout=4000)
            dlg.close(); refresh()

        def _smazat():
            with ui.dialog() as d3, ui.card().classes('p-5 gap-3 rounded-xl') \
                    .style('min-width:440px'):
                ui.label(f'Opravdu smazat tiket {cislo}?').classes('text-base font-bold')
                ui.label('Tiket, jeho historie i diskuze se nenávratně smažou. Řádky '
                         'čekající na vyřízení (Nákup/Provoz) se vrátí na Rozpracováno, '
                         'už rozhodnuté řádky zůstanou beze změny.') \
                    .classes('text-sm text-gray-600')

                async def _ok():
                    d3.close()
                    n = await asyncio.to_thread(_smaz_tiket, tid, user_id, user_name)
                    intranet_logger.log_activity(user_name, 'Sankce',
                                                 f'Tiket {cislo}: smazán ({n} řádků vráceno)')
                    ui.notify(f'Tiket {cislo} smazán. Vráceno {n} řádků na Rozpracováno.',
                              type='warning', position='top', timeout=6000)
                    dlg.close(); refresh()

                with ui.row().classes('w-full justify-end gap-2'):
                    ui.button('Zrušit', on_click=d3.close).props('flat no-caps')
                    ui.button('Smazat', icon='delete_forever', on_click=_ok) \
                        .props('unelevated color=red-8 no-caps')
            d3.open()

        ui.separator()
        with ui.row().classes('w-full items-center gap-2 px-4 py-3 flex-wrap'):
            ui.button('Historie', icon='history',
                      on_click=lambda: _zobraz_historii('sankce_tikety', rh,
                                                        f'Tiket {cislo} — {dod}')) \
                .props('outline color=teal dense no-caps')
            ui.button('Diskuze', icon='forum',
                      on_click=lambda: _otevri_chat(
                          'sankce_tikety', rh, f'Tiket {cislo} — {dod}', user_id, user_name,
                          lambda: None, muze_mazat_vse=je_ucetni,
                          prava_navic=_tiket_prava(t))) \
                .props('outline color=primary dense no-caps')
            ui.space()
            if editovatelne:
                ui.button('Vše fakturovat', icon='done_all',
                          on_click=lambda: _vse('vyfakturovat')) \
                    .props('outline color=blue-8 dense no-caps')
                ui.button('Vše stornovat', icon='block',
                          on_click=lambda: _vse('storno')) \
                    .props('outline color=red-7 dense no-caps')
                if typ == 'nakup':
                    ui.button('Vše na provoz', icon='engineering',
                              on_click=lambda: _vse('provoz')) \
                        .props('outline color=purple-7 dense no-caps')
                else:
                    ui.button('Vše na nákup', icon='shopping_cart',
                              on_click=lambda: _vse('nakup')) \
                        .props('outline color=orange-9 dense no-caps') \
                        .tooltip('Vrátit řádky nákupčímu — vznikne nový nákupní tiket')
                ui.button('Abnormalita', icon='report_problem', on_click=_abnormalita) \
                    .props('outline color=orange-8 dense no-caps') \
                    .tooltip('Netypický případ — data se nemění, '
                             'půjde ke schválení druhotné kontrole')
                ui.button('Odeslat rozhodnutí', icon='send', on_click=_odeslat) \
                    .props('unelevated no-caps') \
                    .classes('bg-emerald-600 hover:bg-emerald-700 text-white font-semibold '
                             'rounded-lg shadow-md px-5') \
                    .tooltip('Tvrdé storno: řádky jdou rovnou na „Nevyfakturovat", '
                             'bez druhotné kontroly a bez mailu'
                             if tvrde_storno else
                             'Storno půjde ke schválení druhotné kontrole')
            if muze_palec and stav in TIKET_STAV_KONTROLA:
                je_abn = stav == 'abnormalita_ceka'
                ui.button('Vrátit řešiteli', icon='thumb_down',
                          on_click=lambda: _palec(False)) \
                    .props('outline color=red-7 dense no-caps') \
                    .tooltip(f'{"Abnormalita" if je_abn else "Storno"} neschváleno — '
                             'data se nemění')
                ui.button('Schválit abnormalitu' if je_abn else 'Schválit storno',
                          icon='thumb_up', on_click=lambda: _palec(True)) \
                    .props('unelevated no-caps') \
                    .classes('bg-emerald-600 hover:bg-emerald-700 text-white font-semibold '
                             'rounded-lg shadow-md px-5')
            if je_ucetni and stav in ('vyfakturovano', 'storno', 'abnormalita'):
                ui.button('Uzavřít tiket', icon='task_alt', on_click=_uzavrit) \
                    .props('unelevated color=green-8 no-caps')
            if ma_vse:
                ui.button('Smazat tiket', icon='delete_forever', on_click=_smazat) \
                    .props('outline color=red-8 dense no-caps') \
                    .tooltip('Jen admin — tiket, historie i diskuze zmizí, '
                             'čekající řádky se vrátí na Rozpracováno')
            if not (editovatelne or (muze_palec and stav in TIKET_STAV_KONTROLA)):
                ui.label('Tiket je jen ke čtení (není ve vaší frontě).') \
                    .classes('text-xs text-gray-400')
    dlg.open()


@refreshable_na_klienta
async def _vykresli_tikety(user_id, user_name, vsechna_prava):
    vsechny = _viditelne_tikety(await asyncio.to_thread(_nacti_tikety), vsechna_prava)
    if not vsechny:
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('confirmation_number', size='4rem', color='grey-4')
            ui.label('Žádné tikety ve vaší frontě.').classes('text-xl text-gray-400 font-bold')
            ui.label('Tiket vzniká v sestavě „Sankce k vystavení" tlačítkem „Předat na tiket".') \
                .classes('text-sm text-gray-400')
        return

    chat = await asyncio.to_thread(_nacti_chat_stav, 'sankce_tikety', user_id)
    for t in vsechny:
        st = chat.get(_tiket_rh(t['id']))
        t['_chat_pocet'] = st['pocet'] if st else 0
        t['_chat_unread'] = st['unread'] if st else False

    filtr = {'jen_otevrene': True, 'moje': False, 'obdobi': None}
    VSE_OBD = '(všechna období)'
    # Pořadí od nejnovějšího jako v „Sankce k vystavení", jen období, která tikety mají.
    pritomna = {o for t in vsechny for o in t['obdobi_radku']}
    obdobi_list = [o for o in await asyncio.to_thread(_seznam_obdobi, 'sankce_vystaveni')
                   if o in pritomna]

    # „Moje fronta" jen pro ty, kdo vidí všechno a zároveň něco řeší — ostatní
    # už v seznamu mají jen svoje tikety. Admin ('vse') se počítá jen s explicitními
    # řešitelskými právy, jinak by fronta = všechny otevřené.
    moje_prava = _TIKETY_RESITELSKA & set(vsechna_prava)
    ukaz_frontu = bool(_TIKETY_VIDI_VSE & set(vsechna_prava)) and bool(moje_prava)
    moje_fronta = [t for t in vsechny if t.get('stav') in TIKET_STAV_OTEVRENE
                   and set(_tiket_prava(t)) & moje_prava] if ukaz_frontu else []

    def _zobrazene():
        if filtr['moje']:
            data = moje_fronta
        elif filtr['jen_otevrene']:
            data = [t for t in vsechny if t.get('stav') in TIKET_STAV_OTEVRENE]
        else:
            data = vsechny
        if filtr['obdobi']:
            data = [t for t in data if filtr['obdobi'] in t['obdobi_radku']]
        return list(data)

    async def _export():
        """Export do .xlsx toho, co je právě vidět (přepínače nahoře + filtry
        v hlavičkách + řazení)."""
        data, dle_gridu = _serad_dle_ids(_zobrazene(), await _viditelne_ids(grid))
        if not dle_gridu:
            ui.notify('Filtry v hlavičkách sloupců se nepodařilo přečíst — '
                      'exportuji vše podle přepínačů nahoře.',
                      type='warning', position='top', timeout=6000, multi_line=True)
        if not data:
            ui.notify('Aktuální filtr nevrací žádné tikety — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return
        celkem = {p: sum(_f(t.get(p)) or 0 for t in data)
                  for p in ('pocet_radku', 'zbyva_radku', 'castka')}
        celkem['cislo'] = 'CELKEM'
        celkem['jmeno_dodavatele'] = f'{len(data)} tiketů'
        await _export_xlsx(_EXP_TIKETY, data, celkem, 'sankce_tikety', 'Tikety')

    with ui.row().classes('w-full items-center gap-3 mb-2 flex-wrap'):
        sel_obd = ui.select([VSE_OBD] + obdobi_list, value=VSE_OBD, label='Období') \
            .props('outlined dense options-dense').classes('w-60')
        sw = ui.switch('Jen otevřené', value=True) \
            .tooltip('Skryje uzavřené a vyřešené tikety (stornováno / k fakturaci / '
                     'schválená abnormalita / uzavřeno). '
                     'Předané tikety jsou v archivu — v seznamu nejsou vůbec.')
        sw_moje = None
        if ukaz_frontu:
            sw_moje = ui.switch(f'Moje fronta ({len(moje_fronta)})', value=False) \
                .tooltip('Jen otevřené tikety, které teď čekají na vás — podle vašich práv '
                         '(druhotná kontrola / provoz / kód nákupčího).')
        ui.space()
        info = ui.label('').classes('text-sm text-gray-500')
        ui.button(icon='download', text='Export', on_click=_export) \
            .props('color=secondary outline dense no-caps') \
            .tooltip('Stáhne .xlsx s tím, co je právě vidět (období, přepínače, filtry '
                     'v hlavičkách i řazení).')

    grid = ui.aggrid({
        'columnDefs': _col_defs_tikety(),
        'rowData': _zobrazene(),
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        'suppressMovableColumns': True,
        ':getRowStyle': _ROW_STYLE_TIKETY,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':getRowId': _GET_ROW_ID,
    }).classes('w-full').style(_GRID_STYLE)

    def _info(data):
        castka = sum(_f(t.get('castka')) or 0 for t in data)
        return f'Tiketů: {len(data)} · sankce celkem: {_cz_money(castka)}'

    def _aplikuj():
        data = _zobrazene()
        grid.options['rowData'] = data
        grid.run_grid_method('setGridOption', 'rowData', data)
        info.set_text(_info(data))
    sw.on_value_change(lambda e: (filtr.__setitem__('jen_otevrene', bool(e.value)), _aplikuj()))
    sel_obd.on_value_change(lambda e: (filtr.__setitem__(
        'obdobi', None if e.value == VSE_OBD else e.value), _aplikuj()))
    if sw_moje is not None:
        def _on_moje(e):
            filtr['moje'] = bool(e.value)
            sw.set_enabled(not filtr['moje'])  # fronta je vždy jen otevřené
            _aplikuj()
        sw_moje.on_value_change(_on_moje)
    info.set_text(_info(_zobrazene()))

    def _chat_badge(t):
        st = _chat_stav_radku('sankce_tikety', _tiket_rh(t['id']), user_id)
        t['_chat_pocet'] = st['pocet']; t['_chat_unread'] = st['unread']
        grid.run_grid_method('applyTransaction', {'update': [t]})

    def _on_click(e):
        a = e.args or {}
        col = a.get('colId')
        d = a.get('data') or {}
        tid = d.get('id')
        if not tid:
            return
        t = next((x for x in vsechny if x.get('id') == tid), None)
        if not t:
            return
        popis = f'Tiket {_tiket_cislo(tid)} — {_s(t.get("jmeno_dodavatele"))}'
        if col == '_eye':
            _zobraz_historii('sankce_tikety', _tiket_rh(tid), popis)
        elif col == '_chat':
            _otevri_chat('sankce_tikety', _tiket_rh(tid), popis, user_id, user_name,
                         lambda: _chat_badge(t),
                         muze_mazat_vse='vse' in vsechna_prava or 'sankce_ucetni' in vsechna_prava,
                         prava_navic=_tiket_prava(t))
        else:
            _otevri_tiket(t, user_id, user_name, vsechna_prava, _vykresli_tikety.refresh)
    grid.on('cellClicked', _on_click)

    ui.label('💡 Klikem na řádek otevřete detail tiketu (rozhodnutí o jednotlivých '
             'položkách). 👁 = historie, 💬 = diskuze — vlákno je sdílené s řádky '
             'sestavy „Sankce k vystavení".').classes('text-xs text-gray-500 mt-1')


# =========================================================
# POHLED: NEDODÁVKY — VYJÁDŘENÍ NÁKUPČÍCH
# =========================================================
_NEDOD_TABULKA = 'sankce_nedodavky'
_NEDOD_NAZEV = 'Nedodávky dod. k vyjádření'


def _nedod_edit_js(moje_kody, vse_kody: bool) -> str:
    """`:editable` pro sloupec Vyjádření: nikdy na připnutém řádku „Celkem";
    nákupčí smí psát jen do řádků se svým kódem NAK (kontrola se opakuje i na
    serveru, tohle jen zamkne buňku v gridu)."""
    if vse_kody:
        return "function(p){return !(p.node&&p.node.rowPinned);}"
    return ("function(p){if(p.node&&p.node.rowPinned)return false;"
            "var OK=%s;var d=p.data||{};"
            "return String(d.nak||'').split(', ').some(function(k){return OK.indexOf(k)>=0;});}"
            % json.dumps(sorted(moje_kody)))


# Ukotvení sloupců vlevo si v každém pohledu Nedodávek (detail, souhrn, kontingenční
# tabulka) volí uživatel sám — tlačítko „Ukotvit sloupce", volba se pamatuje zvlášť
# pro každý pohled. Výchozí (dokud si uživatel nic nezvolí) viz _NEDOD_KOTVA_VYCHOZI.
# Sloupce připnuté už v definici (👁, Poř. č.) jsou ukotvené vždy a v nabídce nejsou.
_NEDOD_KOTVA_KLIC = {'radky': 'sankce_nedod_kotva', 'souhrn': 'sankce_nedod_kotva_souhrn',
                     'kt': 'sankce_nedod_kotva_kt'}   # app.storage.user → [colId]
_NEDOD_KOTVA_VYCHOZI = {'radky': (), 'souhrn': ('ico',), 'kt': ('ico',)}


def _col_id(c: dict) -> str:
    return c.get('colId') or c['field']


def _s_kotvou(defs: list, kotva) -> list:
    """Ukotví vlevo zvolené sloupce (colId); pevně připnuté nechá být."""
    kotva = set(kotva)
    return [{**c, 'pinned': 'left'} if not c.get('pinned') and _col_id(c) in kotva else c
            for c in defs]


def _kotva_tlacitko(klic: str, defs_fn, grid_fn, vychozi=(), po_zmene=None):
    """Tlačítko „Ukotvit sloupce" s nabídkou zaškrtávátek pro jeden grid.
    `defs_fn(kotva)` vrátí columnDefs s ukotvením, `grid_fn()` grid (ten může
    vzniknout až po tlačítku). Volba se uživateli uloží; běžící grid se
    nepřestavuje — filtry, řazení i posun zůstanou. `po_zmene(grid)` se zavolá
    po každé změně ukotvení (Monitory přes něj dorovnají šířky sloupců).
    Vrací (tlačítko, počáteční seznam ukotvených colId)."""
    volitelne = [(_col_id(c), c.get('headerName') or _col_id(c))
                 for c in defs_fn(()) if not c.get('pinned')]
    ulozena = app.storage.user.get(klic)
    ulozena = set(ulozena if isinstance(ulozena, list) else vychozi)   # nic uloženo → výchozí
    stav = {'v': [k for k, _ in volitelne if k in ulozena], 'ticho': False}

    def _nastav(nove):
        stav['v'] = [k for k, _ in volitelne if k in set(nove)]   # pořadí sloupců
        app.storage.user[klic] = stav['v']
        g = grid_fn()
        # Server drží aktuální columnDefs; do běžícího gridu jde jen stav sloupců.
        with g._props.suspend_updates():
            g.options['columnDefs'] = defs_fn(stav['v'])
        g.run_grid_method('applyColumnState', {'state': [
            {'colId': k, 'pinned': 'left' if k in stav['v'] else None}
            for k, _ in volitelne]})
        if po_zmene:
            po_zmene(g)

    def _chk(k, zapnuto):
        if not stav['ticho']:
            _nastav([x for x in stav['v'] if x != k] + ([k] if zapnuto else []))

    def _zrus():
        stav['ticho'] = True
        try:
            for ch in chk.values():
                ch.set_value(False)
        finally:
            stav['ticho'] = False
        _nastav(())

    with ui.button(icon='push_pin', text='Ukotvit sloupce') \
            .props('flat dense no-caps color=grey-8') as btn:
        btn.tooltip('Zvolte sloupce, které zůstanou vlevo vidět při posunu doprava')
        with ui.menu():
            ui.label('Ukotvené sloupce (vlevo)').classes('text-xs text-gray-500 px-3 pt-2')
            chk = {k: ui.checkbox(nazev, value=k in stav['v'],
                                  on_change=lambda e, k=k: _chk(k, e.value))
                   .props('dense').classes('px-3')
                   for k, nazev in volitelne}
            ui.separator()
            ui.menu_item('↺ Zrušit ukotvení', on_click=_zrus, auto_close=False)
    return btn, stav['v']


def _col_defs_nedodavky(edit_js: str) -> list:
    return [
        {'headerName': '', 'field': '_eye', 'width': 46, 'minWidth': 46, 'maxWidth': 46,
         'pinned': 'left', 'sortable': False, 'editable': False, 'resizable': False,
         'suppressSizeToFit': True, 'suppressAutoSize': True,
         ':cellRenderer': _EYE_RENDERER,
         'cellStyle': {'textAlign': 'center', 'cursor': 'pointer', 'padding': '0'},
         'headerTooltip': 'Historie změn řádku'},
        _col_poradi(),
        {'headerName': 'Období', 'field': 'obdobi', 'width': 150,
         'sortable': True, 'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
        {'headerName': 'IČO', 'field': 'ico', 'width': 95, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 200, 'sortable': True},
        # Ukotvení si volí uživatel (viz _kotva_tlacitko).
        {'headerName': 'Dodavatel-popis', 'field': 'dodavatel_popis', 'width': 180,
         'maxWidth': 220},
        {'headerName': 'Kód zboží', 'field': 'kod_zbozi', 'width': 100, 'maxWidth': 130,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Název zboží', 'field': 'nazev_zbozi', 'width': 260, 'maxWidth': 320,
         'sortable': True},
        {'headerName': 'KOD 2', 'field': 'kod2', 'width': 90},
        {'headerName': 'Č.obj.', 'field': 'cislo_obj', 'width': 110},
        {'headerName': 'Č. obj. Unibrands', 'field': 'cislo_obj_ub', 'width': 140},
        {'headerName': 'Pobočka', 'field': 'pobocka', 'width': 100, 'sortable': True},
        {'headerName': 'Požadováno', 'field': 'pozadovano', 'width': 110},
        {'headerName': 'Dat. založení', 'field': 'datum_zalozeni', 'width': 115},
        {'headerName': 'Odmítnuto MJ', 'field': 'odmitnuto_mj', 'width': 115,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Rozdíl dodáno Kč', 'field': 'rozdil_dodano_kc', 'width': 140,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT,
         'cellStyle': {'fontWeight': 'bold'}},
        {'headerName': 'NAK', 'field': 'nak', 'width': 80, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontWeight': '600'}},
        {'headerName': 'Vyjádření nákupčího', 'field': 'vyjadreni', 'width': 320,
         ':editable': edit_js, 'cellEditor': 'agLargeTextCellEditor',
         'cellEditorPopup': True, 'cellStyle': {'backgroundColor': '#fffbeb'},
         'headerTooltip': 'Důvod nevykrytí dodávky dodavatelem — píše nákupčí (kód NAK)'},
        {'headerName': 'Zapsal', 'field': 'vyjadreni_by', 'width': 150, 'editable': False},
        {'headerName': 'Kdy', 'field': 'vyjadreni_at', 'width': 130, 'editable': False,
         'cellStyle': {'fontSize': '12px', 'color': '#475569'}},
    ]


def _col_defs_nedod_souhrn(edit_js: str) -> list:
    return [
        {'headerName': 'IČO', 'field': 'ico', 'width': 100, 'sortable': True,
         'checkboxSelection': True, 'headerCheckboxSelection': True,
         'headerCheckboxSelectionFilteredOnly': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontSize': '12px'}},
        {'headerName': 'Dodavatel', 'field': 'jmeno_dodavatele', 'width': 260, 'sortable': True,
         'cellStyle': {'fontWeight': '600', 'cursor': 'pointer', 'color': '#1d4ed8'},
         'headerTooltip': 'Klik na jméno rozbalí detailní řádky tohoto dodavatele'},
        {'headerName': 'Dodavatel-popis', 'field': 'dodavatel_popis', 'width': 200},
        {'headerName': 'NAK', 'field': 'nak', 'width': 100, 'sortable': True,
         'cellStyle': {'fontFamily': 'monospace', 'fontWeight': '600'}},
        {'headerName': 'Položek', 'field': 'pocet', 'width': 90, 'type': 'numericColumn',
         ':valueFormatter': _NUM_FMT},
        {'headerName': 'Odmítnuto MJ', 'field': 'odmitnuto_mj', 'width': 125,
         'type': 'numericColumn', ':valueFormatter': _NUM_FMT},
        {'headerName': 'Rozdíl dodáno Kč', 'field': 'rozdil_dodano_kc', 'width': 150,
         'type': 'numericColumn', ':valueFormatter': _MONEY_FMT, 'sortable': True,
         'cellStyle': {'fontWeight': 'bold'}},
        {'headerName': 'Vyjádření nákupčího', 'field': 'vyjadreni', 'width': 420,
         ':editable': edit_js, 'cellEditor': 'agLargeTextCellEditor',
         'cellEditorPopup': True, 'cellStyle': {'backgroundColor': '#fffbeb'},
         'headerTooltip': 'Zápis se propíše do VŠECH zobrazených řádků dodavatele '
                          '(a všech označených dodavatelů)'},
    ]


# -- Kontingenční tabulka (kopie listu „Souhrn") ------------------------------
# Filtry stránky (pole v DB, popisek) — pořadí jako v Excelu.
_KT_FILTRY = (('stav_prijemky', 'Stav příjemky'), ('odmitnuto', 'Odmítnuto'),
              ('dcera', 'DCERA'), ('status', 'STATUS'), ('nak', 'NAK'))
# Řádková pole kontingenční tabulky; mezisoučet se dělá za první z nich (IČO).
_KT_RADKY = ('ico', 'jmeno_dodavatele', 'dodavatel_popis', 'kod_zbozi', 'nazev_zbozi',
             'kod2', 'cislo_obj', 'cislo_obj_ub', 'pobocka', 'pozadovano', 'datum_zalozeni')
_KT_HODNOTY = ('objednano_mj', 'dodano_mj', 'rozdil_dodano_mj', 'rozdil_dodano_kc',
               'odmitnuto_mj')
_KT_SUMY = ('SUM(objednano_mj) objednano_mj, SUM(dodano_mj) dodano_mj, '
            'SUM(dodano_mj) - SUM(objednano_mj) rozdil_dodano_mj, '
            'SUM(rozdil_dodano_kc) rozdil_dodano_kc, SUM(odmitnuto_mj) odmitnuto_mj')
# NAK není řádkové pole (v Excelu je to filtr stránky) — jen se ukáže u řádku,
# aby nerozdělil seskupení; víc nákupčích v jednom řádku = výčet.
_KT_NAK = "GROUP_CONCAT(DISTINCT nak ORDER BY nak SEPARATOR ', ') nak"
# ponytail: nad limit (typicky filtr STATUS = Vše, ~60 tis. řádků) jen součty
# dodavatelů — celé by to šlo přes WebSocket v desítkách MB.
_KT_MAX_RADKU = 10000
_KT_ROW_STYLE = (
    "function(p){"
    "if(p.node&&p.node.rowPinned==='bottom')return{fontWeight:'700',"
    "backgroundColor:'#f1f5f9',borderTop:'2px solid #cbd5e1'};"
    "if(p.data&&p.data._sub)return{fontWeight:'700',backgroundColor:'#eef2ff'};"
    "return null;}"
)
# Filtry v hlavičkách KT. Mezisoučty „… Celkem" platí pro celého dodavatele, ne pro
# vyfiltrované řádky — při aktivním filtru se proto schovají (příznak `_skryt` →
# externí filtr) a „Celkový součet" se přepočte z viditelných řádků. Mezisoučty
# s `_det` mají pod sebou detail; bez něj („Jen součty dodavatelů", přes limit)
# jsou jedinými řádky tabulky, takže zůstávají a sčítají se.
_KT_EXT_FILTR = {
    ':isExternalFilterPresent': 'function(){return true;}',
    ':doesExternalFilterPass': 'function(n){return !(n.data&&n.data._skryt);}',
}
_FILTER_RECALC_KT = (
    "function(p){var api=p.api;if(!api||!api.forEachNodeAfterFilter)return;"
    "var f=api.isColumnFilterPresent(),zmena=false;"
    "api.forEachNode(function(n){var d=n.data;"
    "if(d&&d._det&&!!d._skryt!==f){d._skryt=f;zmena=true;}});"
    "if(zmena){api.onFilterChanged();return;}"
    f"var COLS={json.dumps(list(_KT_HODNOTY))};"
    "var tot={id:'C',ico:'Celkový součet'},n=0;COLS.forEach(function(k){tot[k]=0;});"
    "api.forEachNodeAfterFilter(function(x){var d=x.data||{};"
    "if(x.rowPinned||(d._sub&&d._det))return;n++;"
    "COLS.forEach(function(k){var v=parseFloat(d[k]);if(!isNaN(v))tot[k]+=v;});});"
    "api.setGridOption('pinnedBottomRowData',n?[tot]:[]);}"
)


def _klic_jako_excel(r: dict) -> tuple:
    """Pořadí řádků jako v kontingenční tabulce Excelu (list „Souhrn"): IČO jako
    text, pak další řádková pole (proto je FRoSTA s IČO 0000060990 první)."""
    return tuple(str(r.get(p) or '').casefold() for p in _KT_RADKY
                 if p not in ('pozadovano', 'datum_zalozeni'))


def _kt_serad(radky: list) -> list:
    """Jako makro „Řazení NZisk" z Excelu: dodavatelé podle součtu Rozdíl dodáno Kč
    vzestupně (největší propad nahoře), uvnitř dodavatele řádky stejně, „Celkem"
    zůstává na konci skupiny. Stabilní — shody drží původní pořadí."""
    skupiny, akt = [], []
    for r in radky:        # skupina = detail dodavatele + jeho mezisoučet `_sub`
        akt.append(r)
        if r.get('_sub'):
            skupiny.append(akt)
            akt = []
    def kc(r):
        return _f(r.get('rozdil_dodano_kc')) or 0.0
    skupiny.sort(key=lambda g: kc(g[-1]))
    return [r for g in skupiny for r in sorted(g[:-1], key=kc) + g[-1:]] + akt


# Vyjádření Unibrands — vlastní sloupec hned za „Vyjádření nákupčího". Vidí ho
# všichni v sestavě, píše do něj jen role Unibrands (PRAVO_UNIBRANDS) a jen
# u dodavatele UNIBRANDS (kontrola se opakuje i na serveru, JS jen zamkne buňku).
_VYJ_UB = 'vyjadreni_ub'
_VYJ_UB_NAZEV = 'Vyjádření Unibrands'
_VYJ_UB_SMI_JS = ("var d=p.data||{};return !(p.node&&p.node.rowPinned)&&"
                  "String(d.jmeno_dodavatele||'').toUpperCase().indexOf('UNIBRANDS')>=0;")


def _s_vyj_ub(defs: list, kt: bool = False, psat: bool = False) -> list:
    """Vloží za sloupec „Vyjádření nákupčího" sloupec „Vyjádření Unibrands".
    `psat` = uživatel má roli Unibrands; ostatní ho mají jen pro čtení.
    V kontingenční tabulce rozhoduje o zápisu `_smi_ub` (doplní server)."""
    i = next(i for i, c in enumerate(defs) if c.get('field') == 'vyjadreni')
    ub = {k: v for k, v in defs[i].items()
          if k not in ('pinned', 'cellStyle', ':cellStyle', ':editable', 'headerTooltip')}
    smi = 'p.data&&p.data._smi_ub' if kt else None
    ub.update({
        'headerName': _VYJ_UB_NAZEV, 'field': _VYJ_UB,
        'headerTooltip': 'Vyjádření Unibrands k nedodávce — píše role Unibrands '
                         'u dodavatele UNIBRANDS',
    })
    if not psat:
        ub['editable'] = False
        return defs[:i + 1] + [ub] + defs[i + 1:]
    ub.update({
        ':editable': (f'function(p){{return !!({smi});}}' if kt
                      else f'function(p){{{_VYJ_UB_SMI_JS}}}'),
        ':cellStyle': (f'function(p){{return ({smi})?{{backgroundColor:"#fffbeb"}}:null;}}' if kt
                       else f'function(p){{return (function(){{{_VYJ_UB_SMI_JS}}})()'
                            '?{backgroundColor:"#fffbeb"}:null;}'),
    })
    return defs[:i + 1] + [ub] + defs[i + 1:]


def _exp_s_vyj_ub(sloupce: list) -> list:
    """Export: za „Vyjádření nákupčího" přidá sloupec „Vyjádření Unibrands"."""
    i = next(i for i, s in enumerate(sloupce) if s[1] == 'vyjadreni')
    return sloupce[:i + 1] + [(_VYJ_UB_NAZEV, _VYJ_UB) + tuple(sloupce[i][2:])] + sloupce[i + 1:]


# Vyjádření v kontingenční tabulce: jen na řádcích, které jsou v sestavě Nedodávek
# a uživatel do nich smí psát (`_smi` doplní server).
_KT_VYJ_COL = {
    ':editable': 'function(p){return !!(p.data&&p.data._smi);}',
    'cellEditor': 'agLargeTextCellEditor',
    'cellEditorPopup': True,
    ':cellStyle': 'function(p){return p.data&&p.data._smi?{backgroundColor:"#fffbeb"}:null;}',
    'headerTooltip': 'Totéž vyjádření jako v detailu a souhrnu (zápis jde do řádků '
                     'sestavy, ze kterých je tento řádek). Řádky mimo sestavu nejdou psát.',
}


def _col_defs_nedod_kt() -> list:
    return [{'headerName': nadpis, 'field': field,
             **({'type': 'numericColumn',
                 ':valueFormatter': _MONEY_FMT if typ == 'money' else _NUM_FMT}
                if typ in ('num', 'money') else {}),
             **(_KT_VYJ_COL if field == 'vyjadreni' else {})}
            for nadpis, field, typ, _w in _EXP_NEDOD_KT]


def _kt_where(obdobi: str, filtry, jen_nak, jen_unibrands: bool) -> tuple:
    """WHERE pro kontingenční tabulku: období + viditelnost role + filtry stránky.
    `jen_nak` = kódy NAK, na které je uživatel omezen (None = vidí vše)."""
    w, par = ['obdobi=%s'], [obdobi]
    if jen_unibrands:
        w.append('UPPER(jmeno_dodavatele) LIKE %s')
        par.append('%UNIBRANDS%')
    elif jen_nak is not None:
        w.append(f"nak IN ({','.join(['%s'] * len(jen_nak))})" if jen_nak else '1=0')
        par += list(jen_nak)
    for pole, hodnoty in (filtry or {}).items():
        if hodnoty:   # prázdný výběr = (Vše)
            w.append(f"{pole} IN ({','.join(['%s'] * len(hodnoty))})")
            par += list(hodnoty)
    return ' AND '.join(w), par


def _kt_moznosti(obdobi: str, jen_nak, jen_unibrands: bool) -> dict:
    """Hodnoty, které jdou vybrat ve filtrech (jen z řádků, které uživatel smí vidět)."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return {}
    try:
        w, par = _kt_where(obdobi, None, jen_nak, jen_unibrands)
        pole = [p for p, _n in _KT_FILTRY]
        cur = conn.cursor()
        cur.execute(f"SELECT DISTINCT {','.join(pole)} FROM {_NEDOD_KT_TABULKA} "
                    f"WHERE {w}", par)
        out = {p: set() for p in pole}
        for r in cur.fetchall():
            for p, v in zip(pole, r):
                out[p].add(v or '')
        return {p: sorted(v) for p, v in out.items()}
    finally:
        conn.close()


def _kt_souhrn(obdobi: str, filtry: dict, sbalit: bool, jen_nak, jen_unibrands: bool):
    """Kontingenční tabulka jako list „Souhrn": řádky podle _KT_RADKY, za každým IČO
    řádek „… Celkem", dole „Celkový součet". Agreguje MySQL. None = bez spojení."""
    conn = intranet_data.get_db_connection()
    if not conn:
        return None
    try:
        w, par = _kt_where(obdobi, filtry, jen_nak, jen_unibrands)
        cur = conn.cursor(dictionary=True)
        cur.execute(f"SELECT ico, MIN(jmeno_dodavatele) jmeno_dodavatele, COUNT(*) pocet, "
                    f"{_KT_SUMY}, {_KT_NAK} FROM {_NEDOD_KT_TABULKA} WHERE {w} "
                    f"GROUP BY ico ORDER BY ico", par)
        dod = cur.fetchall()
        pocet = sum(d['pocet'] for d in dod)
        orezano = not sbalit and pocet > _KT_MAX_RADKU
        detail = {}
        if dod and not sbalit and not orezano:
            sl = ','.join(_KT_RADKY)
            # _hashe = otisky řádků sestavy, ze kterých řádek tabulky vznikl (vazba vyjádření)
            cur.execute('SET SESSION group_concat_max_len = 1000000')
            cur.execute(f"SELECT {sl}, {_KT_SUMY}, {_KT_NAK}, "
                        f"GROUP_CONCAT(DISTINCT row_hash) hashe "
                        f"FROM {_NEDOD_KT_TABULKA} WHERE {w} "
                        f"GROUP BY {sl} ORDER BY {sl}", par)
            for r in cur.fetchall():
                for p in ('pozadovano', 'datum_zalozeni'):
                    if r[p]:
                        r[p] = r[p].strftime('%d.%m.%Y')
                h = r.pop('hashe')
                r['_hashe'] = h.split(',') if h else []
                detail.setdefault(r['ico'], []).append(r)
        radky = []
        for d in dod:
            det = detail.get(d['ico'], [])
            radky += det
            radky.append({'ico': f"{d['ico']} Celkem", 'jmeno_dodavatele': d['jmeno_dodavatele'],
                          'nak': d['nak'], '_sub': True, '_det': bool(det),
                          **{p: d[p] for p in _KT_HODNOTY}})
        celkem = {'ico': 'Celkový součet',
                  **{p: sum(d[p] or 0 for d in dod) for p in _KT_HODNOTY}}
        return {'radky': radky, 'celkem': celkem, 'dodavatelu': len(dod),
                'pocet': pocet, 'orezano': orezano}
    finally:
        conn.close()


@refreshable_na_klienta
async def _vykresli_nedodavky(user_id, user_name, vsechna_prava):
    ma_vse = 'vse' in vsechna_prava
    je_analytik = ma_vse or 'sankce_analytik' in vsechna_prava
    # Nákupčí vidí a edituje jen řádky se svým kódem NAK; ostatní role čtou vše.
    moje_kody = {k for k, p in KOD_PRAVO.items() if p in vsechna_prava}
    # Unibrands má vlastní sloupec „Vyjádření Unibrands" (píše do něj u dodavatele
    # UNIBRANDS, ostatní ho jen čtou); do „Vyjádření nákupčího" nepíše.
    ma_ub = PRAVO_UNIBRANDS in vsechna_prava
    # VN = vedoucí nákupu: nemá vlastní kód NAK v datech, píše za všechny nákupčí.
    psat_vse = je_analytik or PRAVO_VEDOUCI_NAKUPU in vsechna_prava
    vidi_vse = psat_vse or ma_ub or bool({'sankce_ucetni', 'sankce_ctenar', 'sankce_nakup',
                                          PRAVO_VEDOUCI_POBOCKY}
                                         & set(vsechna_prava))

    # Unibrands vidí jen řádky dodavatele UNIBRANDS.
    jen_unibrands = not je_analytik and PRAVO_UNIBRANDS in vsechna_prava

    vsechny = await asyncio.to_thread(_nacti, _NEDOD_TABULKA)
    if jen_unibrands:
        vsechny = [r for r in vsechny
                   if 'UNIBRANDS' in (r.get('jmeno_dodavatele') or '').upper()]
    elif not vidi_vse:
        vsechny = [r for r in vsechny if (r.get('nak') or '') in moje_kody]

    # Pořadí 1:1 s kontingenční tabulkou v Excelu; období zůstávají seskupená
    # (nejnovější nahoře), uvnitř období řadí _klic_jako_excel.
    _por_obd = {}
    for r in vsechny:
        _por_obd.setdefault(r.get('obdobi'), len(_por_obd))
    vsechny.sort(key=lambda r: (_por_obd[r.get('obdobi')], _klic_jako_excel(r)))

    if not vsechny:
        if je_analytik:
            with ui.row().classes('w-full justify-end mb-2 gap-2'):
                _import_button(_NEDOD_TABULKA, _MAPA_NEDODAVKY, _CISLA_NEDODAVKY,
                               user_name, _vykresli_nedodavky.refresh)
                _obnova_button(user_name, _vykresli_nedodavky.refresh, text='Obnovit data',
                               je_hlavni_admin=ma_vse, tabulka=_NEDOD_TABULKA,
                               nazev=_NEDOD_NAZEV)
        with ui.column().classes('items-center py-16 gap-3 w-full'):
            ui.icon('inventory_2', size='4rem', color='grey-4')
            ui.label('Zatím nejsou naimportována žádná data.').classes('text-xl text-gray-400 font-bold')
            if je_analytik:
                ui.label('Nahrajte soubor tlačítkem „Nahrát data" vpravo nahoře.') \
                    .classes('text-sm text-gray-400')
            elif moje_kody:
                ui.label(f'Pro váš kód nákupčího ({", ".join(sorted(moje_kody))}) '
                         'nejsou žádné nedodávky.').classes('text-sm text-gray-400')
        return

    obdobi_list = _seznam_obdobi(_NEDOD_TABULKA)
    VSE_OBD = '(všechna období)'
    _ulozeny = app.storage.user.get('sankce_nedodavky_pohled', 'souhrn')
    pohled = {'v': _ulozeny if _ulozeny in ('souhrn', 'kt') else 'radky'}
    VSE_NAK = '(všichni nákupčí)'
    nak_list = sorted({(r.get('nak') or '').strip() for r in vsechny if (r.get('nak') or '').strip()})
    # Filtr nákupčího drží session — po přepnutí souhrn/detail i po návratu do
    # sestavy zůstává nastavený (v hlavičce gridu by se ztratil).
    _nak_ulozeny = app.storage.user.get('sankce_nedodavky_nak')
    stav = {'obdobi': obdobi_list[0] if obdobi_list else None,
            'jen_bez': False, 'ico': None,
            'nak': _nak_ulozeny if _nak_ulozeny in nak_list else None}

    edit_js = _nedod_edit_js(moje_kody, psat_vse)

    def _smi_psat(r) -> bool:
        return psat_vse or (r.get('nak') or '') in moje_kody

    def _smi_ub(r) -> bool:
        return ma_ub and 'UNIBRANDS' in (r.get('jmeno_dodavatele') or '').upper()

    # Zapisovatelná vyjádření → kdo smí psát. Vyjádření Unibrands jen pro jeho roli
    # (server odmítne i podvržený zápis z klienta).
    _SMI = {'vyjadreni': _smi_psat, **({_VYJ_UB: _smi_ub} if ma_ub else {})}
    _NAZEV_VYJ = {'vyjadreni': 'Vyjádření', _VYJ_UB: _VYJ_UB_NAZEV}
    # Sloupec, který uživatel sám vyplňuje („Jen bez vyjádření", počet bez vyjádření).
    vlastni_vyj = _VYJ_UB if jen_unibrands else 'vyjadreni'

    def _ub(defs: list, kt: bool = False) -> list:
        return _s_vyj_ub(defs, kt, psat=ma_ub)

    def _zobrazene():
        data = vsechny
        if stav['obdobi']:
            data = [r for r in data if r.get('obdobi') == stav['obdobi']]
        if stav['nak']:
            data = [r for r in data if (r.get('nak') or '').strip() == stav['nak']]
        if stav['jen_bez']:
            data = [r for r in data if not (r.get(vlastni_vyj) or '').strip()]
        if stav['ico']:
            data = [r for r in data if str(r.get('ico') or '') == stav['ico']]
        return data

    def _celkem_row(data):
        radek = {p: sum(_f(r.get(p)) or 0 for r in data) for p in _SOUCET_NEDODAVKY}
        radek['obdobi'] = 'CELKEM'
        radek['jmeno_dodavatele'] = f'{len(data)} pol.'
        return radek

    def _souhrn_data(data=None):
        """Agregace po dodavatelích (IČO). Vyjádření: společné jen tehdy, když ho
        mají všechny podkladové řádky stejné — jinak „— různé —"."""
        data = _zobrazene() if data is None else data
        skup = OrderedDict()
        for r in data:
            k = str(r.get('ico') or '')
            g = skup.get(k)
            if g is None:
                g = skup[k] = {'id': k, 'ico': k,
                               'jmeno_dodavatele': (r.get('jmeno_dodavatele') or '').strip(),
                               'dodavatel_popis': (r.get('dodavatel_popis') or '').strip(),
                               'pocet': 0, 'odmitnuto_mj': 0.0, 'rozdil_dodano_kc': 0.0,
                               '_nak': set(), '_vyj': set(), '_vyj_ub': set()}
            g['pocet'] += 1
            g['odmitnuto_mj'] += _f(r.get('odmitnuto_mj')) or 0.0
            g['rozdil_dodano_kc'] += _f(r.get('rozdil_dodano_kc')) or 0.0
            if r.get('nak'):
                g['_nak'].add(r['nak'])
            g['_vyj'].add((r.get('vyjadreni') or '').strip())
            g['_vyj_ub'].add((r.get(_VYJ_UB) or '').strip())
        out = []
        for g in skup.values():
            g['nak'] = ', '.join(sorted(g.pop('_nak')))
            vyj = g.pop('_vyj')
            g['vyjadreni'] = next(iter(vyj)) if len(vyj) == 1 else _MIX_LABEL
            vyj = g.pop('_vyj_ub')
            g[_VYJ_UB] = next(iter(vyj)) if len(vyj) == 1 else _MIX_LABEL
            out.append(g)
        # Podle IČO jako text — 1:1 s Excelem (řazení podle Rozdílu Kč jde hlavičkou).
        out.sort(key=lambda x: str(x['ico']).casefold())
        return out

    def _souhrn_celkem(rows):
        radek = {p: sum(_f(g.get(p)) or 0 for g in rows)
                 for p in ('pocet', 'odmitnuto_mj', 'rozdil_dodano_kc')}
        radek['ico'] = 'CELKEM'
        radek['jmeno_dodavatele'] = f'{len(rows)} dod.'
        return radek

    def _info_text(data=None):
        data = _zobrazene() if data is None else data
        bez = sum(1 for r in data if not (r.get(vlastni_vyj) or '').strip())
        return (f'Zobrazeno řádků: {len(data)} • dodavatelů: '
                f'{len({r.get("ico") for r in data})} • bez vyjádření: {bez}')

    async def _export():
        """Export do .xlsx podle právě zvoleného pohledu — detailní řádky, nebo
        souhrn po dodavatelích. Respektuje filtry v hlavičkách i řazení."""
        if pohled['v'] == 'kt':   # kontingenční tabulka tak, jak je zobrazená
            d = kt['data']
            if not d or not d['radky']:
                ui.notify('Kontingenční tabulka je prázdná — není co exportovat.',
                          type='warning', position='top', timeout=6000)
                return
            radky, dle_gridu = _serad_dle_ids(d['radky'], await _viditelne_ids(kt_grid))
            celkem = d['celkem']
            if dle_gridu and len(radky) != len(d['radky']):   # filtr v hlavičce
                # jako v gridu: mezisoučty s detailem jsou skryté, sčítá se, co je vidět
                radky = [r for r in radky if not (r.get('_sub') and r.get('_det'))]
                celkem = {'ico': 'Celkový součet',
                          **{p: sum(_f(r.get(p)) or 0 for r in radky) for p in _KT_HODNOTY}}
            if not radky:
                ui.notify('Aktuální filtr nevrací žádné řádky — není co exportovat.',
                          type='warning', position='top', timeout=6000)
                return
            await _export_xlsx(_exp_s_vyj_ub(_EXP_NEDOD_KT), radky, celkem,
                               'nedodavky_kontingencni', 'Souhrn')
            return
        je_souhrn = pohled['v'] == 'souhrn'
        data = _souhrn_data() if je_souhrn else _zobrazene()
        ids = await _viditelne_ids(souhrn if je_souhrn else grid)
        data, dle_gridu = _serad_dle_ids(data, ids)
        if not dle_gridu:
            ui.notify('Filtry v hlavičkách sloupců se nepodařilo přečíst — '
                      'exportuji vše podle filtrů nahoře.',
                      type='warning', position='top', timeout=6000, multi_line=True)
        if not data:
            ui.notify('Aktuální filtr nevrací žádné řádky — není co exportovat.',
                      type='warning', position='top', timeout=6000)
            return
        if je_souhrn:
            await _export_xlsx(_exp_s_vyj_ub(_EXP_NEDODAVKY_SOUHRN), data, _souhrn_celkem(data),
                               'nedodavky_dodavatele', 'Dodavatelé')
        else:
            await _export_xlsx(_exp_s_vyj_ub(_EXP_NEDODAVKY), data, _celkem_row(data),
                               'nedodavky', 'Nedodávky')

    # Data jen přes _nastav_grid (setGridOption) — filtry v hlavičkách, řazení
    # i posun zůstanou; přestavba gridu by je zahodila.
    def _aplikuj_souhrn(data=None):
        s = _souhrn_data(data)
        _nastav_grid(souhrn, rowData=s, pinnedBottomRowData=[_souhrn_celkem(s)])
        souhrn.run_grid_method('onFilterChanged')
        return s

    def _aplikuj():
        data = _zobrazene()
        _nastav_grid(grid, rowData=data, pinnedBottomRowData=[_celkem_row(data)])
        grid.run_grid_method('onFilterChanged')
        _aplikuj_souhrn(data)
        info.set_text(_info_text(data))
        lbl_dod.set_text(f'Dodavatel: {stav["ico"]}' if stav['ico'] else '')
        btn_zrus_dod.set_visibility(bool(stav['ico']))

    # ── Ovládací lišta ──
    with ui.row().classes('w-full items-center gap-3 mb-2 flex-wrap'):
        prep = ui.toggle({'kt': '📊 Kontingenční tabulka',
                          'souhrn': '📇 Dodavatelé (souhrn)', 'radky': '📋 Řádky (detail)'},
                         value=pohled['v']).props('no-caps dense unelevated')

        sel_obd = ui.select([VSE_OBD] + obdobi_list,
                            value=stav['obdobi'] or VSE_OBD, label='Období') \
            .props('outlined dense options-dense').classes('w-60')

        def _on_obd(e):
            stav['obdobi'] = None if e.value == VSE_OBD else e.value
            _aplikuj()
        sel_obd.on_value_change(_on_obd)

        if len(nak_list) > 1:
            sel_nak = ui.select([VSE_NAK] + nak_list, value=stav['nak'] or VSE_NAK,
                                label='Nákupčí (NAK)') \
                .props('outlined dense options-dense').classes('w-48') \
                .tooltip('Filtr zůstane nastavený i po přepnutí na detail a zpět na souhrn')

            def _on_nak(e):
                stav['nak'] = None if e.value == VSE_NAK else e.value
                app.storage.user['sankce_nedodavky_nak'] = stav['nak']
                _aplikuj()
            sel_nak.on_value_change(_on_nak)

        sw_bez = ui.switch('Jen bez vyjádření', value=False) \
            .tooltip(f'Zobrazí pouze řádky bez „{_VYJ_UB_NAZEV}"' if jen_unibrands
                     else 'Zobrazí pouze řádky, ke kterým nákupčí zatím nic nenapsal')

        def _on_bez(e):
            stav['jen_bez'] = bool(e.value)
            _aplikuj()
        sw_bez.on_value_change(_on_bez)

        lbl_dod = ui.label('').classes('text-sm font-semibold text-blue-700')
        btn_zrus_dod = ui.button(icon='close', on_click=lambda: _zrus_dodavatele()) \
            .props('flat round dense color=grey-7').tooltip('Zrušit filtr na dodavatele')
        btn_zrus_dod.set_visibility(False)

        # ── Ukotvení sloupců — vlastní volba pro každý pohled (viz _kotva_tlacitko);
        # vidět je vždy jen tlačítko aktuálního pohledu (_prepni). ──
        kotva_defs = {
            'radky': lambda k: _s_kotvou(_ub(_col_defs_nedodavky(edit_js)), k),
            'souhrn': lambda k: _s_kotvou(_ub(_col_defs_nedod_souhrn(edit_js)), k),
            'kt': lambda k: _s_kotvou(_ub(_col_defs_nedod_kt(), kt=True), k),
        }
        kotva_grid = {'radky': lambda: grid, 'souhrn': lambda: souhrn, 'kt': lambda: kt_grid}
        kotva_btn, kotva = {}, {}
        for _p in kotva_defs:
            kotva_btn[_p], kotva[_p] = _kotva_tlacitko(
                _NEDOD_KOTVA_KLIC[_p], kotva_defs[_p], kotva_grid[_p], _NEDOD_KOTVA_VYCHOZI[_p])
            kotva_btn[_p].set_visibility(False)

        ui.space()
        info = ui.label('').classes('text-sm text-gray-500')
        # Druhé okno pod stejným přihlášením (sdílí cookie → žádné „vykopnutí"
        # single-session) — např. dvě období vedle sebe. Otevírá se přímo v JS,
        # ať ho prohlížeč nebere jako vyskakovací okno.
        ui.button(icon='open_in_new').props('flat dense round color=grey-8') \
            .on('click', lambda: None, js_handler="() => window.open('/sankce', '_blank')") \
            .tooltip('Otevřít Nedodávky v novém okně — např. dvě období vedle sebe '
                     '(stejné přihlášení, nic se neodhlásí)')
        # Filtry sestavy — v kontingenční tabulce se schovají (ta má vlastní lištu).
        jen_sestava = [sel_obd, sw_bez, lbl_dod, info] + ([sel_nak] if len(nak_list) > 1 else [])
        ui.button(icon='download', text='Export', on_click=_export) \
            .props('color=secondary outline dense no-caps') \
            .tooltip('Stáhne .xlsx podle zvoleného pohledu (detail / dodavatelé / '
                     'kontingenční tabulka) včetně filtrů v hlavičkách i řazení.')
        if je_analytik:
            # Obnova přepíše celou sestavu — jen analytik / 'vse'.
            _obnova_button(user_name, _vykresli_nedodavky.refresh, je_hlavni_admin=ma_vse,
                           tabulka=_NEDOD_TABULKA, nazev=_NEDOD_NAZEV)
            _import_button(_NEDOD_TABULKA, _MAPA_NEDODAVKY, _CISLA_NEDODAVKY,
                           user_name, _vykresli_nedodavky.refresh)
            _smazat_button(_NEDOD_TABULKA, _NEDOD_NAZEV,
                           user_name, _vykresli_nedodavky.refresh)

    if jen_unibrands and not moje_kody:
        ui.label(f'✍ Vyplňujete sloupec „{_VYJ_UB_NAZEV}" u dodavatele UNIBRANDS; '
                 '„Vyjádření nákupčího" vidíte jen pro čtení. V souhrnu se zápis propíše '
                 'do všech zobrazených řádků dodavatele.') \
            .classes('text-xs text-gray-500 mb-1')
    elif not psat_vse and moje_kody:
        ui.label(f'✍ Vidíte a vyplňujete nedodávky svého nákupu ({", ".join(sorted(moje_kody))}). '
                 'V souhrnu se zápis propíše do všech zobrazených řádků dodavatele.') \
            .classes('text-xs text-gray-500 mb-1')
    elif not psat_vse:
        ui.label('👁 Sestavu vidíte jen pro čtení — filtrovat, řadit a exportovat můžete, '
                 'vyjádření píší nákupčí podle kódu NAK.').classes('text-xs text-gray-500 mb-1')
    if psat_vse or moje_kody or ma_ub:
        ui.label('⌨ Vyjádření jako v Excelu: psát začnete dvojklikem nebo rovnou psaním. '
                 'Ctrl+C zkopíruje buňku, Ctrl+V ji vloží — do všech označených řádků '
                 '(Shift+klik = rozsah, Ctrl+klik = přidat řádek). Vložit jde i sloupec '
                 'zkopírovaný z Excelu.').classes('text-xs text-gray-500 mb-1')

    _opts = {
        'columnDefs': kotva_defs['radky'](kotva['radky']),
        'rowData': _zobrazene(),
        'pinnedBottomRowData': [_celkem_row(_zobrazene())],
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        # Jako Excel: klik buňku vybere (Ctrl+C / Ctrl+V, Shift/Ctrl+klik = víc
        # řádků), psát se začne dvojklikem, Enterem, F2 nebo rovnou psaním.
        'rowSelection': 'multiple',
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        ':getRowStyle': _PINNED_TOTAL_STYLE,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':onFilterChanged': _FILTER_RECALC_NEDODAVKY,
        ':getRowId': _GET_ROW_ID,
        **_GRID_KOPIE_OPTS,
    }
    if je_analytik:
        _opts.update(_grid_mazani_js(_NEDOD_TABULKA))
    grid = _grid_bez_prestavby(ui.aggrid(_opts).classes(f'w-full {_GRID_KOPIE_CLASS}').style(_GRID_STYLE))
    _kopirovani_bunek_skript()

    _s0 = _souhrn_data()
    souhrn = ui.aggrid({
        'columnDefs': kotva_defs['souhrn'](kotva['souhrn']),
        'rowData': _s0,
        'pinnedBottomRowData': [_souhrn_celkem(_s0)],
        'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
        'rowHeight': 32,
        'stopEditingWhenCellsLoseFocus': True,
        'suppressMovableColumns': True,
        'rowSelection': 'multiple',
        'suppressRowClickSelection': True,
        ':getRowStyle': _PINNED_TOTAL_STYLE,
        ':onFirstDataRendered': _AUTOSIZE_FIT,
        ':onGridSizeChanged': _AUTOSIZE_FIT,
        ':onFilterChanged': _FILTER_RECALC_NEDOD_SOUHRN,
        ':getRowId': _GET_ROW_ID,
        **_GRID_KOPIE_OPTS,
    }).classes(f'w-full {_GRID_KOPIE_CLASS}').style(_GRID_STYLE)
    _grid_bez_prestavby(souhrn)

    # ── Kontingenční tabulka: list „Souhrn" nad celým nahraným listem „data" ──
    # Výchozí filtry = pevný filtr sestavy (Příjemka, DCERA=NE, STATUS=Nedodáno), jako v Excelu.
    kt_vychozi = {_MAPA_NEDOD_KT[k]: v for k, v in _SESTAVA_IMPORT[_NEDOD_TABULKA]['filtr'].items()}
    kt_omez = {'jen_nak': None if vidi_vse else sorted(moje_kody), 'jen_unibrands': jen_unibrands}
    kt = {'obdobi': obdobi_list[0] if obdobi_list else None, 'data': None,
          'nacteno': False, 'ticho': False, 'seq': 0, 'prazdne': False,
          'hashe': {},   # id řádku tabulky → otisky jeho řádků sestavy (jen na serveru)
          # Zamýšlený výběr filtrů {pole: [hodnoty]}; None = výchozí jako v Excelu.
          # Mění ho jen uživatel — přepnutí na období bez těch hodnot ho nesmaže.
          'vyber': None}

    with ui.column().classes('w-full gap-2') as kt_box:
        with ui.row().classes('w-full items-center gap-3 flex-wrap'):
            kt_obd = ui.select(obdobi_list, value=kt['obdobi'], label='Období') \
                .props('outlined dense options-dense').classes('w-60')
            kt_sel = {pole: ui.select({}, multiple=True, value=[], label=nazev)
                      .props('outlined dense options-dense display-value="(Vše)"').classes('w-44')
                      for pole, nazev in _KT_FILTRY}
            kt_sbal = ui.switch('Jen součty dodavatelů', value=False)
            kt_serad = ui.switch('Seřadit dle rozdílu Kč', value=False).tooltip(
                'Jako makro v Excelu: dodavatelé i jejich řádky podle Rozdíl dodáno Kč, '
                'největší propad nahoře')
            ui.space()
            kt_info = ui.label('').classes('text-sm text-gray-500')
        kt_grid = ui.aggrid({
            'columnDefs': kotva_defs['kt'](kotva['kt']),
            'rowData': [],
            # Filtry v hlavičkách jako v ostatních sestavách (řazení ne — pořadí
            # drží strukturu Excelu: detail dodavatele, pod ním jeho „Celkem").
            'defaultColDef': {'resizable': True, 'sortable': False, 'filter': True},
            'rowHeight': 32,
            'suppressMovableColumns': True,
            ':getRowStyle': _KT_ROW_STYLE,
            ':getRowId': 'function(p){return String(p.data.id);}',
            'rowSelection': 'multiple',
            'stopEditingWhenCellsLoseFocus': True,
            ':onFirstDataRendered': _AUTOSIZE_FIT,
            ':onGridSizeChanged': _AUTOSIZE_FIT,
            ':onFilterChanged': _FILTER_RECALC_KT,
            **_KT_EXT_FILTR,
            **_GRID_KOPIE_OPTS,
        }).classes(f'w-full {_GRID_KOPIE_CLASS}').style(_GRID_STYLE)
        _grid_bez_prestavby(kt_grid)

    def _kt_zdroj(rid) -> list:
        """Řádky sestavy, ze kterých vznikl řádek kontingenční tabulky `rid`."""
        hs = set(kt['hashe'].get(rid, ()))
        return [s for s in vsechny if s.get('row_hash') in hs] if hs else []

    def _kt_vyjadreni():
        """Doplní řádkům tabulky vyjádření z jejich řádků sestavy (stejně jako souhrn:
        různá vyjádření → _MIX_LABEL) a `_smi` = uživatel do nich smí psát."""
        podle_hash = {}
        for s in vsechny:
            podle_hash.setdefault(s.get('row_hash'), []).append(s)
        for r in (kt['data'] or {}).get('radky', []):
            zdroj = [s for h in kt['hashe'].get(r['id'], ()) for s in podle_hash.get(h, ())]
            for pole in ('vyjadreni', _VYJ_UB):
                vyj = {(s.get(pole) or '').strip() for s in zdroj}
                r[pole] = (next(iter(vyj)) if len(vyj) == 1 else _MIX_LABEL) if vyj else ''
            r['_smi'] = any(_smi_psat(s) for s in zdroj)
            r['_smi_ub'] = any(_smi_ub(s) for s in zdroj)

    async def _kt_obnov(moznosti: bool = False):
        """Načte kontingenční tabulku podle filtrů (moznosti=True: i nabídky filtrů)."""
        if not kt['obdobi']:
            return
        kt['seq'] += 1
        moje = kt['seq']
        kt_info.set_text('Načítám…')
        if moznosti:
            mo = await asyncio.to_thread(_kt_moznosti, kt['obdobi'], **kt_omez)
            if moje != kt['seq']:
                return
            kt['prazdne'] = not any(mo.values())
            kt['ticho'] = True     # nastavení hodnot nesmí spustit další načtení
            try:
                for pole, sel in kt_sel.items():
                    hodn = mo.get(pole, [])
                    if kt['vyber'] is None:   # výchozí filtry jako v Excelu
                        vyber = [h for h in hodn if _norm(h) == kt_vychozi.get(pole)]
                    else:                     # výběr uživatele, co v období existuje
                        vyber = [h for h in kt['vyber'].get(pole, []) if h in hodn]
                    sel.set_options({h: h or '(prázdné)' for h in hodn}, value=vyber)
                    _kt_popisek(sel)
            finally:
                kt['ticho'] = False
            kt['nacteno'] = True
        filtry = {p: list(s.value or []) for p, s in kt_sel.items()}
        d = await asyncio.to_thread(_kt_souhrn, kt['obdobi'], filtry, kt_sbal.value, **kt_omez)
        if moje != kt['seq']:
            return    # mezitím přišla novější změna filtru
        if d is None:
            kt_info.set_text('')
            ui.notify('Není spojení s databází.', type='negative')
            return
        for i, r in enumerate(d['radky']):
            r['id'] = i
        d['celkem']['id'] = 'C'
        kt['hashe'] = {r['id']: r.pop('_hashe') for r in d['radky'] if '_hashe' in r}
        if kt_serad.value:
            d['radky'] = _kt_serad(d['radky'])
        kt['data'] = d
        _kt_vyjadreni()
        _nastav_grid(kt_grid, rowData=d['radky'],
                     pinnedBottomRowData=[d['celkem']] if d['pocet'] else [])
        kt_grid.run_grid_method('onFilterChanged')   # filtr v hlavičce → mezisoučty, součet
        if kt['prazdne']:
            kt_info.set_text('Pro toto období chybí data kontingenční tabulky — '
                             'nahrajte soubor období znovu.')
        else:
            kt_info.set_text(f"Dodavatelů: {d['dodavatelu']} · řádků dat: {d['pocet']}"
                             + (f" · přes {_KT_MAX_RADKU} řádků, zobrazeny jen součty "
                                f"dodavatelů — zužte filtr" if d['orezano'] else ''))

    def _kt_popisek(sel):
        # prázdný výběr = (Vše), jako v Excelu
        if sel.value:
            sel.props(remove='display-value')
        else:
            sel.props('display-value="(Vše)"')

    def _kt_zmena(_e=None):
        # Synchronně: `ticho` se musí zkontrolovat hned při set_options, ne až v tasku.
        if kt['ticho']:
            return None
        for s in kt_sel.values():
            _kt_popisek(s)
        return _kt_obnov()

    async def _kt_zmena_obd(e):
        kt['obdobi'] = e.value
        await _kt_obnov(moznosti=True)

    def _kt_zmena_filtru(pole, sel):
        """Změna filtru uživatelem → zapamatovat zamýšlený výběr. Hodnoty, které
        v aktuálním období nejsou (nejdou ani odznačit), ve výběru zůstanou."""
        def _on(e):
            if not kt['ticho']:
                if kt['vyber'] is None:
                    kt['vyber'] = {p: list(s.value or []) for p, s in kt_sel.items()}
                else:
                    mimo = [h for h in kt['vyber'].get(pole, []) if h not in sel.options]
                    kt['vyber'][pole] = list(sel.value or []) + mimo
            return _kt_zmena(e)
        return _on

    for pole, s in kt_sel.items():
        s.on_value_change(_kt_zmena_filtru(pole, s))
    kt_sbal.on_value_change(_kt_zmena)
    kt_obd.on_value_change(_kt_zmena_obd)

    def _kt_serad_zmena(e):
        """Přeřadí načtená data bez dotazu do DB; vypnutí vrátí pořadí z Excelu
        (`id` = pořadí, v jakém řádky přišly)."""
        if not kt['data']:
            return
        r = kt['data']['radky']
        kt['data']['radky'] = _kt_serad(r) if e.value else sorted(r, key=lambda x: x['id'])
        _nastav_grid(kt_grid, rowData=kt['data']['radky'])
        kt_grid.run_grid_method('onFilterChanged')   # filtr v hlavičce → mezisoučty

    kt_serad.on_value_change(_kt_serad_zmena)

    async def _prepni(v: str):
        pohled['v'] = v
        app.storage.user['sankce_nedodavky_pohled'] = v
        je_kt = v == 'kt'
        souhrn.set_visibility(v == 'souhrn')
        grid.set_visibility(v == 'radky')
        kt_box.set_visibility(je_kt)
        for w in jen_sestava:
            w.set_visibility(not je_kt)
        btn_zrus_dod.set_visibility(not je_kt and bool(stav['ico']))
        for _p, _b in kotva_btn.items():
            _b.set_visibility(_p == v)
        if je_kt:
            if not kt['nacteno']:
                await _kt_obnov(moznosti=True)
            elif kt['data']:   # vyjádření mohlo přibýt v detailu / souhrnu
                _kt_vyjadreni()
                # znovu přiřadit: options drží KOPII řádků (NiceGUI observable)
                _nastav_grid(kt_grid, rowData=kt['data']['radky'])
                kt_grid.run_grid_method('onFilterChanged')
        else:
            (souhrn if v == 'souhrn' else grid).run_grid_method('sizeColumnsToFit')

    # ── Historie kroků pro šipku Zpět v hlavičce ──
    # Krok = (pohled, dodavatel). Zpět vrací poslední krok (např. z detailu
    # dodavatele na souhrn); teprve když žádný není, jde na přehled Sankcí.
    kroky: list = []
    obnova = {'bezi': False}

    def _uloz_krok():
        if not obnova['bezi']:
            kroky.append((pohled['v'], stav['ico']))

    def _on_prep(e):
        v = e.value or 'radky'
        if v != pohled['v']:
            _uloz_krok()   # synchronně — _prepni doběhne až v tasku
        return _prepni(v)
    prep.on_value_change(_on_prep)

    def _zpet_o_krok() -> bool:
        if not kroky:
            return False
        v, ico = kroky.pop()
        obnova['bezi'] = True
        try:
            stav['ico'] = ico
            if v != pohled['v']:
                prep.set_value(v)
        finally:
            obnova['bezi'] = False
        _aplikuj()
        return True
    app.storage.client['sankce_zpet_krok'] = _zpet_o_krok

    await _prepni(pohled['v'])

    def _zrus_dodavatele():
        _uloz_krok()
        stav['ico'] = None
        _aplikuj()

    info.set_text(_info_text())

    # ── Zápis vyjádření ──
    def _uloz_vyjadreni(radky: list, text: str, pole: str = 'vyjadreni') -> int:
        """Zapíše vyjádření do daných řádků (DB + audit + paměť). Vrací počet."""
        return _uloz_vyjadreni_dvojice([(r, text) for r in radky], pole)

    def _uloz_vyjadreni_dvojice(dvojice: list, pole: str = 'vyjadreni') -> int:
        """Zapíše [(řádek, text)] do sloupce `pole` (klíč _SMI) jedním spojením
        a commitem. Řádky bez práva a beze změny přeskočí; je-li řádek víckrát,
        platí poslední text."""
        smi = _SMI.get(pole)
        if smi is None:
            return 0
        cile = {}
        for r, text in dvojice:
            cile[id(r)] = (r, text or '')
        cile = [(r, t) for r, t in cile.values()
                if smi(r) and (r.get(pole) or '') != t]
        if not cile:
            return 0
        kdy = datetime.datetime.now().strftime('%d.%m.%Y %H:%M')
        conn = intranet_data.get_db_connection()
        if not conn:
            ui.notify('Není spojení s databází — vyjádření se neuložilo.', type='negative')
            return 0
        try:
            cur = conn.cursor()
            # `pole` je jen klíč z _SMI (whitelist) — do SQL nejde nic od klienta.
            cur.executemany(
                f'UPDATE {_NEDOD_TABULKA} SET {pole}=%s, {pole}_by=%s, '
                f'{pole}_at=NOW() WHERE id=%s',
                [(t, user_name, r.get('id')) for r, t in cile])
            conn.commit(); cur.close()
        finally:
            conn.close()
        zapis_audit_hromadne(
            _NEDOD_TABULKA,
            [(r.get('row_hash'), r.get('id'), pole, r.get(pole), t)
             for r, t in cile],
            user_id, user_name)
        for r, t in cile:
            r[pole] = t
            r[f'{pole}_by'] = user_name
            r[f'{pole}_at'] = kdy
        return len(cile)

    def _polozky_vlozeni(e) -> tuple:
        """Ctrl+V z gridu (event 'vlozeni', viz _kopirovani_bunek_skript) →
        ([(id, text, kontrola)], počet cílových řádků, kam psát nejde, pole)."""
        a = e.args
        if isinstance(a, (list, tuple)):
            a = a[0] if a else None
        if not isinstance(a, dict) or a.get('pole') not in _SMI:
            return [], 0, None
        polozky = []
        for p in a.get('polozky') or []:
            if not isinstance(p, dict) or p.get('id') is None:
                continue
            text = str(p.get('text') or '')
            if text == _MIX_LABEL:   # zkopírovaný štítek „různé" není vyjádření
                continue
            kontrola = p.get('kontrola')
            polozky.append((p['id'], text, kontrola if isinstance(kontrola, dict) else {}))
        try:
            mimo = int(a.get('mimo') or 0)
        except (TypeError, ValueError):
            mimo = 0
        return polozky, mimo, a['pole']

    def _hlas_vlozeni(pocet: int, cilu: int, mimo: int) -> None:
        if pocet:
            zprava = f'Vyjádření vloženo do {pocet} řádků.'
            if cilu - pocet:
                zprava += f' Beze změny {cilu - pocet} (už tam bylo).'
            if mimo:
                zprava += f' Přeskočeno {mimo} (bez práva psát).'
            ui.notify(zprava, type='positive', position='top', timeout=4000)
        else:
            ui.notify('Nic se nezměnilo — text už tam je, nebo k těmto řádkům '
                      'nemáte právo psát.', type='warning', position='top', timeout=5000)

    def _hlaska_bez_prava(pole: str) -> str:
        return (f'„{_VYJ_UB_NAZEV}" jde psát jen u dodavatele UNIBRANDS.' if pole == _VYJ_UB
                else 'Vyjádření smí psát jen nákupčí s odpovídajícím kódem NAK.')

    def _on_change(e):
        a = e.args or {}
        pole = a.get('colId')
        if pole not in _SMI:
            return
        d = a.get('data') or {}
        rid = d.get('id')
        nova = a.get('newValue')
        radek = next((r for r in vsechny if r.get('id') == rid), None)
        if radek is None:
            return
        if not _SMI[pole](radek):
            ui.notify(_hlaska_bez_prava(pole), type='warning')
            _aplikuj()
            return
        if _uloz_vyjadreni([radek], nova or '', pole):
            intranet_logger.log_activity(user_name, 'Sankce',
                                         f'{_NAZEV_VYJ[pole]} (Nedodávky) #{rid}')
            grid.run_grid_method('applyTransaction', {'update': [radek]})
            _aplikuj_souhrn()
            info.set_text(_info_text())
    grid.on('cellValueChanged', _on_change)

    def _vloz_dvojice(dvojice: list, mimo: int, popis: str, pole: str) -> int:
        """Společný konec Ctrl+V: zápis, hlášení, log. Vrací počet změněných."""
        prava = [(r, t) for r, t in dvojice if _SMI[pole](r)]
        mimo += len({id(r) for r, _t in dvojice} - {id(r) for r, _t in prava})
        pocet = _uloz_vyjadreni_dvojice(prava, pole)
        _hlas_vlozeni(pocet, len({id(r) for r, _t in prava}), mimo)
        if pocet:
            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'{_NAZEV_VYJ[pole]} vloženo (Nedodávky, {popis}): {pocet} řádků')
        return pocet

    def _on_vlozeni(e):
        """Ctrl+V v detailu: text do zaměřeného / označených řádků (nebo výřez z Excelu)."""
        polozky, mimo, pole = _polozky_vlozeni(e)
        if not polozky:
            return
        podle_id = {r.get('id'): r for r in vsechny}
        dvojice = [(podle_id[rid], text) for rid, text, _k in polozky if rid in podle_id]
        if _vloz_dvojice(dvojice, mimo, 'detail', pole):
            grid.run_grid_method('applyTransaction', {'update': [r for r, _t in dvojice]})
            _aplikuj_souhrn()
            info.set_text(_info_text())
    grid.on('vlozeni', _on_vlozeni)

    def _on_change_kt(e):
        """Zápis v kontingenční tabulce → do řádků sestavy, ze kterých řádek vznikl."""
        a = e.args or {}
        pole = a.get('colId')
        if pole not in _SMI:
            return
        d = a.get('data') or {}
        rid = d.get('id')
        nova = a.get('newValue')
        radek = next((r for r in (kt['data'] or {}).get('radky', [])
                      if r.get('id') == rid), None)
        # Pojistka: mezitím se tabulka mohla přenačíst → id by patřilo jinému řádku.
        if radek is None or any(d.get(p) != radek.get(p) for p in _KT_RADKY):
            ui.notify('Tabulka se mezitím změnila — vyjádření se neuložilo, zkuste znovu.',
                      type='warning')
            return
        zdroj = _kt_zdroj(rid)
        chyba = ('Řádek není v sestavě Nedodávek (jiný Stav příjemky / DCERA / STATUS) '
                 '— vyjádření k němu nejde zapsat.' if not zdroj else
                 _hlaska_bez_prava(pole)
                 if not any(_SMI[pole](s) for s in zdroj) else None)
        pocet = 0 if chyba or nova == _MIX_LABEL else _uloz_vyjadreni(zdroj, nova or '', pole)
        if chyba:
            ui.notify(chyba, type='warning')
        _kt_vyjadreni()   # vrátí / potvrdí hodnotu v buňce
        kt_grid.run_grid_method('applyTransaction', {'update': [radek]})
        if pocet:
            intranet_logger.log_activity(
                user_name, 'Sankce',
                f'{_NAZEV_VYJ[pole]} (Nedodávky, kontingenční) {pocet} řádků')
            _aplikuj()
    kt_grid.on('cellValueChanged', _on_change_kt)

    def _on_vlozeni_kt(e):
        """Ctrl+V v kontingenční tabulce → do řádků sestavy, ze kterých řádky vznikly."""
        polozky, mimo, pole = _polozky_vlozeni(e)
        if not polozky:
            return
        radky_kt = (kt['data'] or {}).get('radky', [])
        podle_id = {r.get('id'): r for r in radky_kt}
        # Pojistka jako u ruční editace: tabulka se mohla mezitím přenačíst.
        if any(rid not in podle_id
               or any(k.get(p) != podle_id[rid].get(p) for p in _KT_RADKY)
               for rid, _t, k in polozky):
            ui.notify('Tabulka se mezitím změnila — nic se nevložilo, zkuste znovu.',
                      type='warning')
            return
        dvojice = []
        for rid, text, _k in polozky:
            zdroj = _kt_zdroj(rid)
            if zdroj:
                dvojice += [(s, text) for s in zdroj]
            else:
                mimo += 1   # řádek mimo sestavu Nedodávek — není kam psát
        if not _vloz_dvojice(dvojice, mimo, 'kontingenční', pole):
            return
        pred = {r.get('id'): r.get(pole) for r in radky_kt}
        _kt_vyjadreni()
        zmenene = [r for r in radky_kt if r.get(pole) != pred.get(r.get('id'))]
        if zmenene:
            kt_grid.run_grid_method('applyTransaction', {'update': zmenene})
        _aplikuj()
    kt_grid.on('vlozeni', _on_vlozeni_kt)

    async def _on_change_souhrn(e):
        """Zápis v souhrnu = vyjádření na VŠECH zobrazených řádcích dodavatele
        (a všech označených dodavatelů, je-li jich zaškrtnuto víc)."""
        a = e.args or {}
        pole = a.get('colId')
        if pole not in _SMI:
            return
        gid = (a.get('data') or {}).get('id')
        nova = a.get('newValue')
        if not gid or nova == _MIX_LABEL:
            _aplikuj_souhrn()
            return
        try:
            sel_ids = await ui.run_javascript(
                f'const c=getElement({souhrn.id});'
                "return (c&&c.run_grid_method)?"
                "c.run_grid_method('getSelectedRows').map(r=>r.id):[];",
                timeout=5,
            )
        except Exception:
            sel_ids = []
        cile = {str(x) for x in (sel_ids or []) if x is not None}
        cile = cile if (str(gid) in cile and len(cile) > 1) else {str(gid)}

        data = _zobrazene()
        radky = [r for r in data if str(r.get('ico') or '') in cile]
        pocet = _uloz_vyjadreni(radky, nova or '', pole)
        if not pocet:
            ui.notify('Nic se nezměnilo — buď je text stejný, nebo k těmto řádkům '
                      'nemáte právo psát.', type='warning', position='top', timeout=5000)
            _aplikuj_souhrn(data)
            return
        intranet_logger.log_activity(
            user_name, 'Sankce',
            f'{_NAZEV_VYJ[pole]} (Nedodávky) hromadně: {len(cile)} dod. / {pocet} řádků')
        ui.notify(f'{_NAZEV_VYJ[pole]} zapsáno u {pocet} řádků ({len(cile)} dodavatel(ů)).',
                  type='positive', position='top', timeout=4000)
        grid.run_grid_method('applyTransaction', {'update': radky})
        grid.run_grid_method('onFilterChanged')
        _aplikuj_souhrn(data)
        info.set_text(_info_text(data))
    souhrn.on('cellValueChanged', _on_change_souhrn)

    def _on_vlozeni_souhrn(e):
        """Ctrl+V v souhrnu = vyjádření na všech zobrazených řádcích dodavatele
        (zaměřeného, nebo všech zaškrtnutých)."""
        polozky, mimo, pole = _polozky_vlozeni(e)
        if not polozky:
            return
        data = _zobrazene()
        podle_ico = {}
        for r in data:
            podle_ico.setdefault(str(r.get('ico') or ''), []).append(r)
        dvojice = [(r, text) for gid, text, _k in polozky
                   for r in podle_ico.get(str(gid), ())]
        if _vloz_dvojice(dvojice, mimo, f'dodavatelé {len(polozky)}', pole):
            grid.run_grid_method('applyTransaction', {'update': [r for r, _t in dvojice]})
            grid.run_grid_method('onFilterChanged')
            info.set_text(_info_text(data))
        _aplikuj_souhrn(data)
    souhrn.on('vlozeni', _on_vlozeni_souhrn)

    # ── Kliknutí: očičko (historie) v detailu, jméno dodavatele v souhrnu ──
    def _on_click(e):
        a = e.args or {}
        d = a.get('data') or {}
        if a.get('colId') != '_eye' or not d.get('row_hash'):
            return
        _zobraz_historii(_NEDOD_TABULKA, d['row_hash'],
                         f"{d.get('jmeno_dodavatele','')} – {d.get('nazev_zbozi','')}")
    grid.on('cellClicked', _on_click)

    def _on_click_souhrn(e):
        a = e.args or {}
        if a.get('colId') != 'jmeno_dodavatele':
            return
        ico = (a.get('data') or {}).get('ico')
        if not ico or ico == 'CELKEM':
            return
        _uloz_krok()   # návrat na souhrn bez filtru dodavatele
        obnova['bezi'] = True   # přepnutí níž je součást téhož kroku
        try:
            stav['ico'] = str(ico)
            prep.set_value('radky')
        finally:
            obnova['bezi'] = False
        _aplikuj()
    souhrn.on('cellClicked', _on_click_souhrn)


# =========================================================
# VSTUPNÍ OBRAZOVKA — DLAŽDICE SESTAV
# =========================================================
def _dlazdice(emoji, nadpis, barva_border, barva_btn, on_click=None):
    """Klasická čtvercová dlaždice (stejný styl jako na hlavní nástěnce).
    Bez on_click = neaktivní: šedá, bez hover efektu, nekliká se."""
    if on_click is None:
        with ui.card().classes('w-80 h-72 items-center justify-center shadow-xl '
                               'bg-gray-100 rounded-2xl border border-gray-300'):
            ui.label(emoji).classes('text-7xl mb-6').style('filter: grayscale(1); opacity: .5')
            ui.label(nadpis).classes('text-2xl font-bold text-gray-400 mb-4 text-center')
            ui.button('Otevřít').props('disable').classes(
                'bg-gray-400 text-white font-bold py-3 px-8 rounded-lg')
        return
    with ui.card().classes(
        'w-80 h-72 items-center justify-center shadow-xl hover:scale-105 '
        'transition-transform duration-300 cursor-pointer bg-white rounded-2xl '
        f'border {barva_border}'
    ).on('click', on_click):
        ui.label(emoji).classes('text-7xl mb-6')
        ui.label(nadpis).classes('text-2xl font-bold text-gray-800 mb-4 text-center')
        ui.button('Otevřít', on_click=on_click).classes(
            f'{barva_btn} text-white font-bold py-3 px-8 rounded-lg shadow-md')


@refreshable_na_klienta
async def vykresli_sankce(user_id, user_name, vsechna_prava):
    # „Všichni nákupčí" se rozvine jen pro tikety; Nedodávky ho neznají.
    prava_tikety = _rozvin_prava(vsechna_prava)
    # DB dotazy běží ve vlákně — nedrží event loop celého serveru
    await asyncio.to_thread(inicializace_sankce_db)
    # Pozn.: globální handler 'sankce_radek_del' se registruje JIŽ při stavbě
    # stránky (intranet.py, před flushem), NE zde — jinak by ui.on() při každém
    # líném renderu / refresh navěsil nový listener na persistentní layout a
    # klient by hlásil „Event listeners changed after initial definition".

    ma_vse = 'vse' in vsechna_prava
    je_ctenar = 'sankce_ctenar' in vsechna_prava
    vidi_vystaveni = ma_vse or je_ctenar or 'sankce_ucetni' in vsechna_prava or 'sankce_analytik' in vsechna_prava
    vidi_zamitnute = ma_vse or je_ctenar or 'sankce_nakup' in vsechna_prava or 'sankce_analytik' in vsechna_prava
    vidi_tikety = vidi_vystaveni or bool(
        {'sankce_tiket_provoz', 'sankce_tiket_kontrola', *KOD_PRAVO.values()} & set(prava_tikety))
    # Nedodávky: čtou všechny role modulu, píší do nich nákupčí podle kódu NAK.
    vidi_nedodavky = vidi_zamitnute or vidi_vystaveni or bool(
        {PRAVO_UNIBRANDS, PRAVO_VEDOUCI_POBOCKY, *KOD_PRAVO.values()} & set(vsechna_prava))

    pohled = app.storage.user.get('sankce_pohled')
    if pohled == 'vystaveni' and not vidi_vystaveni:
        pohled = None
    if pohled == 'zamitnute':   # sekce zatím neaktivní (i uložený pohled z dřívějška)
        pohled = None
    if pohled == 'tikety' and not vidi_tikety:
        pohled = None
    if pohled == 'nedodavky' and not vidi_nedodavky:
        pohled = None

    # ── Hlavička ──
    with ui.row().classes('w-full items-center gap-3 mb-6'):
        if pohled:
            def _zpet():
                # V Nedodávkách nejdřív o krok zpět (detail → souhrn …).
                krok = app.storage.client.get('sankce_zpet_krok')
                if pohled == 'nedodavky' and krok and krok():
                    return
                app.storage.user['sankce_pohled'] = None
                vykresli_sankce.refresh()
            ui.button(icon='arrow_back', on_click=_zpet).props('flat round color=grey-7') \
                .tooltip('Zpět o krok (nakonec na přehled Sankcí)' if pohled == 'nedodavky'
                         else 'Zpět na přehled Sankcí')
        ui.icon('gavel', size='2.2rem').classes('text-rose-600')
        with ui.column().classes('gap-0'):
            ui.label('Sankce').classes('text-3xl font-extrabold text-gray-800')
            nadpis = {'zamitnute': 'Zamítnuté dodávky dodavatelem',
                      'vystaveni': 'Sankce k vystavení',
                      'tikety': 'Tikety — rozhodnutí o sankcích',
                      'nedodavky': _NEDOD_NAZEV}.get(pohled,
                      'Přehled sankcí vůči dodavatelům')
            ui.label(nadpis).classes('text-sm text-gray-500')
        if pohled == 'nedodavky':
            # Popis reportu — v hlavičce vedle nadpisu, pro všechny role.
            ui.label('Report nedodávek VO dodavatelů. Vytváří ho analytické oddělení '
                     'každou středu za předchozí týden (po – ne). Nákupní oddělení '
                     'od středy vyplňuje informace o nedodávkách — termín je čtvrtek '
                     'do 17:00 téhož týdne, kdy musí být stavy vyplněné. V nedodávkách '
                     'se zohledňují částečně nedodané objednávky, nikoliv kompletně '
                     'nedodané.') \
                .classes('text-sm text-sky-900 px-4 py-2 ml-8 rounded-lg bg-sky-50 '
                         'border border-sky-200') \
                .style('max-width: 820px')

    # ── Obsah ──
    if pohled == 'zamitnute':
        await _vykresli_zamitnute(user_id, user_name, vsechna_prava)
        return
    if pohled == 'vystaveni':
        await _vykresli_vystaveni(user_id, user_name, vsechna_prava)
        return
    if pohled == 'tikety':
        await _vykresli_tikety(user_id, user_name, prava_tikety)
        return
    if pohled == 'nedodavky':
        await _vykresli_nedodavky(user_id, user_name, vsechna_prava)
        return

    if not (vidi_vystaveni or vidi_zamitnute or vidi_tikety or vidi_nedodavky):
        with ui.column().classes('items-center py-20 gap-3 w-full'):
            ui.icon('lock', size='4rem', color='grey-4')
            ui.label('Nemáte přístup k žádné sestavě modulu Sankce.').classes('text-lg text-gray-400')
        return

    with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
        if vidi_zamitnute:   # sekce zatím neaktivní
            _dlazdice('🚫', 'Zamítnuté dodávky dodavatelem', None, None)
        if vidi_vystaveni:
            def _otevri_v():
                app.storage.user['sankce_pohled'] = 'vystaveni'
                vykresli_sankce.refresh()
            _dlazdice('🧾', 'Sankce k vystavení',
                      'border-rose-200', 'bg-rose-600 hover:bg-rose-700', _otevri_v)
        if vidi_tikety:
            def _otevri_t():
                app.storage.user['sankce_pohled'] = 'tikety'
                vykresli_sankce.refresh()
            _dlazdice('🎫', 'Tikety (nákup / provoz)',
                      'border-emerald-200', 'bg-emerald-600 hover:bg-emerald-700', _otevri_t)
        if vidi_nedodavky:
            def _otevri_n():
                app.storage.user['sankce_pohled'] = 'nedodavky'
                app.storage.user['sankce_nedodavky_pohled'] = 'kt'   # proklik dlaždice → vždy kontingenční tabulka
                vykresli_sankce.refresh()
            _dlazdice('📦', 'Nedodávky dod. k vyjádření',
                      'border-sky-200', 'bg-sky-600 hover:bg-sky-700', _otevri_n)

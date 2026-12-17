"""Nový dodavatel: rámcové smlouvy (jednoduchá / základní), mimořádné smlouvy („ostatní"),
formulář k založení dodavatele a knihovna všech případů (jen ke čtení, jen správce a čtenář).

Proces: nákupčí vyplní smlouvu → ke schválení správci → správce opraví / vrátí /
schválí → nákupčí stáhne Word/PDF, nechá podepsat a nahraje podepsanou smlouvu.
Pak založí formulář: vybere svou schválenou smlouvu, údaje ze smlouvy se převezmou
(jen ke čtení) → stejné schvalování → správce schválením odešle formulář (a podepsanou
smlouvu, pokud už je) e-mailem všem s právem „Příjemce – nastavení dodavatele".
Na podepsanou smlouvu se nečeká: nahraje-li se později, odejde příjemcům dodatečně.

Mimořádná smlouva nemá šablonu: nákupčí zadá údaje dodavatele, důvod a nahraje PDF návrhu.

Rámcové smlouvy = originální Wordy z `sablony_dodavatel/`; vyplňují se jejich textová
formulářová pole (FORMTEXT) v pořadí výskytu, zbytek dokumentu zůstane beze změny.
"""
from __future__ import annotations

import asyncio
import copy
import functools
import html
import io
import json
import os
import re
import unicodedata
import tempfile
import uuid
import zipfile

from lxml import etree
from nicegui import app, ui

import intranet_data
import intranet_emaily
import intranet_logger

TABULKA = 'dodavatel_pripady'
TABULKA_HISTORIE = 'dodavatel_historie'
PRILOHY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dodavatel_prilohy')
SABLONY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sablony_dodavatel')
MAX_PRILOHA = 10 * 1024 * 1024   # jde i jako příloha e-mailu (base64 +33 %)
PRIPONY_PODPIS = ('.pdf', '.docx', '.doc', '.jpg', '.jpeg', '.png')
PRIPONY_PDF = ('.pdf',)   # mimořádná smlouva: návrh i podepsaná jen PDF

PRAVO_CTENAR, PRAVO_NAKUPCI, PRAVO_SPRAVCE, PRAVO_PRIJEMCE, PRAVO_PODPISY = (
    'dodavatel_ctenar', 'dodavatel_nakupci', 'dodavatel_spravce', 'dodavatel_prijemce', 'dodavatel_podpisy')

DRUHY = {
    'jednoducha': 'Rámcová smlouva o dodávkách zboží – jednoduchá',
    'zakladni':   'Rámcová smlouva o dodávkách zboží – základní',
    'ostatni':    'Mimořádná smlouva (jen k uložení)',
    'formular':   'Založit dodavatele',
}
DLAZDICE = {'jednoducha': ('📄', 'Rámcová smlouva – jednoduchá'), 'zakladni': ('📑', 'Rámcová smlouva – základní'),
            'ostatni': ('📎', 'Smlouvy dodavatel – ostatní'), 'formular': ('🏢', 'Založit dodavatele')}
KNIHOVNA = 'knihovna'   # sekce: všechny případy jen ke čtení
STAVY = {'rozpracovano': 'Rozpracováno', 'ke_schvaleni': 'Ke schválení',
         'vraceno': 'Vráceno k opravě', 'schvaleno': 'Schváleno'}
STAV_BARVA = {'rozpracovano': 'grey', 'ke_schvaleni': 'orange', 'vraceno': 'red', 'schvaleno': 'green'}

# ─── Pole smluv ────────────────────────────────────────────────────────────────
# (klíč, popisek, nápověda / výchozí hodnota)
_STRANA = [
    ('firma', 'Obchodní firma prodávajícího', ''),
    ('ulice', 'Sídlo – ulice a č. p.', ''),
    ('psc', 'Sídlo – PSČ', ''),
    ('mesto', 'Sídlo – město', ''),
    ('ico', 'IČO', ''),
    ('dic', 'DIČ', ''),
    ('soud', 'Obchodní rejstřík vedený … soudem', 'např. Krajským / Městským'),
    ('soud_mesto', '… soudem v', 'např. Hradci Králové'),
    ('oddil', 'Oddíl', ''),
    ('vlozka', 'Vložka', ''),
    ('zastoupena', 'Zastoupená', 'jméno, funkce'),
]
_PODPIS = [
    ('domena', 'Firemní doména prodávajícího', 'např. @dodavatel.cz'),
    ('funkce_opravnenych', 'Funkce oprávněných osob prodávajícího', ''),
    ('podpis_jmeno', 'Podpis prodávajícího – jméno a příjmení', ''),
    ('podpis_funkce', 'Podpis prodávajícího – funkce', ''),
]
POLE_SMLOUVY = {
    'jednoducha': _STRANA + [
        ('zdrazeni', 'Oznámení zdražení (kalendářních dnů předem)', ''),
        ('splatnost', 'Splatnost faktur (kalendářních dnů)', ''),
        ('dodani', 'Dodání do (pracovních dnů od uzavření kupní smlouvy)', ''),
        ('sleva_cenik', 'Sleva ze základního ceníku (procent)', ''),
        ('min_zavoz', 'Minimální závoz na odběrní místo (výše / množství)', ''),
        ('spotreba', 'Min. zbývající doba spotřeby (procent)', ''),
    ] + _PODPIS,
    'zakladni': _STRANA + [
        ('dodani', 'Dodání do (pracovních dnů od uzavření kupní smlouvy)', 'dvou (2)'),
        ('sleva_doprava', 'Sleva z ceny při dopravě kupujícím', '% (procent)'),
        ('min_zavoz', 'Minimální objednávka na pobočku', 'počet balení / počet palet / obrat v Kč'),
        ('spotreba', 'Min. zbývající doba spotřeby', '80% (osmdesát procent)'),
        ('splatnost', 'Splatnost faktur (dnů)', 'třicet (30)'),
        ('zdrazeni', 'Oznámení zdražení (kalendářních dnů předem)', '90'),
        ('zlevneni', 'Oznámení zlevnění (kalendářních dnů předem)', '3'),
    ] + _PODPIS,
    'ostatni': _STRANA + [('duvod', 'Důvod smlouvy', '')],
}
# Výchozí hodnoty polí základní smlouvy = text, který je v šabloně předvyplněný.
VYCHOZI_ZAKLADNI = {'dodani': 'dvou (2)', 'spotreba': '80% (osmdesát procent)',
                    'splatnost': 'třicet (30)', 'zdrazeni': '90', 'zlevneni': '3'}

# Pořadí formulářových polí ve Wordu → klíč (None = nechat šablonu, vyplní se ručně
# při podpisu: místo a data podpisu).
_SIDLO = lambda d: ', '.join(x for x in (d.get('ulice', ''), ' '.join(  # noqa: E731
    x for x in (d.get('psc', ''), d.get('mesto', '')) if x)) if x)
_HLAVA = ['firma', 'sidlo', 'ico', 'dic', 'soud', 'soud_mesto', 'oddil', 'vlozka', 'zastoupena']
_PATA = ['domena', 'funkce_opravnenych']
_POD = ['firma', 'podpis_jmeno', 'podpis_funkce']
MAPA_WORD = {
    'jednoducha': _HLAVA + ['zdrazeni', 'splatnost', 'dodani', 'sleva_cenik', 'min_zavoz',
                            'spotreba'] + _PATA + [None] * 3 + _POD,
    'zakladni': _HLAVA + ['dodani', 'sleva_doprava', 'min_zavoz', 'spotreba', 'splatnost',
                          'zdrazeni', 'zlevneni'] + _PATA + [None] * 4 + _POD,
}

# Pole složená z údajů smlouvy: klíč → (hodnota, popisek, z čeho se skládá).
_ODVOZENE = {
    'sidlo': (_SIDLO, 'Sídlo – ulice, PSČ, město', ('ulice', 'psc', 'mesto')),
    # smlouvy mají „vedeném Krajským soudem", přílohy „vedeném u Krajského soudu"
    'soud_2p': (lambda d: re.sub(r'ým\b', 'ého', d.get('soud') or ''), 'Obchodní rejstřík vedený u … soudu',
                ('soud',)),
    'rejstrik': (lambda d: f'{d["soud"]} soudem v {d["soud_mesto"]}' if d.get('soud') and d.get('soud_mesto') else '',
                 'Obchodní rejstřík vedený … soudem v …', ('soud', 'soud_mesto')),
    'spisovka': (lambda d: ' '.join(x for x in (d.get('oddil'), d.get('vlozka')) if x), 'Oddíl a vložka',
                 ('oddil', 'vlozka')),
}

# Další přílohy základní smlouvy (tlačítko +); klíč = soubor šablony v sablony_dodavatel/.
# Ukládají se do data['prilohy'] jako [{'typ', 'data'}], schvalují se tedy společně se smlouvou.
_VERZE = {'zvts_3mkt': 'se ZVTS, s 3 MKT', 'zvts': 'se ZVTS, bez 3 MKT',
          '3mkt': 'bez ZVTS, s 3 MKT', 'bez': 'bez ZVTS, bez 3 MKT'}
PRILOHY = {'priloha4': 'Příloha č. 4 – množstevní slevy a bonusy'} | {
    f'priloha{c}_{v}': f'Příloha č. {c} – marketingové služby, {popis}' for c in '5A' for v, popis in _VERZE.items()}
_LETAKY = ['VO měsíční leták (gastro)', 'VO měsíční leták (retail)', 'VO 14denní leták (FR-retail)',
           'VO měsíční leták (čerpací stanice)', 'VO měsíční leták (Wine Life)', 'CC 7denní leták', 'MO 14denní leták']
_POLE_4 = [(f'sleva{i}_{k}', f'{i}. sleva – {popis}', napoveda) for i in range(1, 8) for k, popis, napoveda in (
    ('procent', 'procent', ''), ('obrat', 'obrat nad (Kč)', ''), ('zavorka', 'text v závorce', 'např. obrat slovy'))] + [
    (f'sortiment{i}', f'Určení sortimentu a výjimek – {i}. řádek', '') for i in range(1, 5)] + [
    ('slevy_rok', 'Množstevní slevy za rok', ''),
    ('nezapocitava_a', 'Do slev se nezapočítává – a)', ''), ('nezapocitava_b', 'Do slev se nezapočítává – b)', ''),
    ('predpoklad_rok', 'Předpokládaný obrat – rok', ''), ('predpoklad_obrat', 'Předpokládaný obrat potravin (Kč bez DPH)', ''),
    ('bonus_a', 'Bonusy – a)', ''), ('bonus_b', 'Bonusy – b)', ''), ('bonus_c', 'Bonusy – c)', '')]
_POLE_5 = [('smlouva_dne', 'Rámcová smlouva ze dne', ''), ('priloha4_dne', 'Příloha č. 4 ze dne', '')] + [
    (f'letak{i}_{k}', f'{nazev} – {popis}', '') for i, nazev in enumerate(_LETAKY, 1)
    for k, popis in (('oken', 'počet oken'), ('celkem', 'celkem Kč'))] + [
    ('mkt_procent', 'Marketingové služby celkem (% z obratu)', ''), ('mkt_rok', 'Kalendářní rok obratu', '')]
POLE_PRILOH = {t: _POLE_4 if t == 'priloha4' else _POLE_5 + [('dodatek', 'K dodatku č.', '')] * t.startswith('prilohaA')
               for t in PRILOHY}
for _t, _pole_t in POLE_PRILOH.items():     # hlavička a podpis se berou ze smlouvy
    _k = [k for k, _, _ in _pole_t]
    POLE_SMLOUVY[_t] = _STRANA + _pole_t + _PODPIS
    _hlava = ['soud_2p' if k == 'soud' else k for k in _HLAVA]
    MAPA_WORD[_t] = (_hlava + _k + [None] * 3 + _POD if _t == 'priloha4' else
                     ['dodatek'] * ('dodatek' in _k) + ['smlouva_dne'] + _hlava + _k[1:18] + [None] * 4 + _POD)

# Dokumenty sekce „ostatní" = samostatné druhy smluv se šablonou jako základní smlouva. Položky jdou v pořadí polí ve Wordu: text = údaj smlouvy
# nebo už uvedené pole, None = ručně při podpisu, trojice = vlastní pole dokumentu (klíč, popisek, nápověda).
_FIRMA = ['firma', 'ico', 'dic', 'sidlo']
_EKOKOM = ('ekokom', 'Identifikační číslo EKO-KOM (bez EK-)', '')
_BANKA = [('banka', 'Bankovní spojení', ''), ('ucet', 'Číslo účtu', '')]
_OBALY = _FIRMA + ['firma', _EKOKOM, 'firma', 'firma']
_ESO = ['firma', 'ico', 'sidlo', 'soud', 'soud_mesto', 'oddil', 'vlozka', 'zastoupena',
        ('email', 'E-mail pro komunikaci a reklamace', ''), *_BANKA,
        ('okna_letaky', 'Reklamní letáky – oken ročně', ''), ('okna_katalogy', 'Katalogy zboží – oken ročně', ''),
        ('okna_dny', 'Nákupní dny – oken ročně', ''), ('cerpano_letaky', 'Už čerpáno v letácích (oken)', ''),
        ('cerpano_katalogy', 'Už čerpáno v katalozích (oken)', ''), ('cerpano_dny', 'Už čerpáno v nákupních dnech (oken)', ''),
        None, None] + _POD
_MSC = ['firma', 'sidlo', ('stat', 'Země (Country)', 'anglicky'), 'ico', 'dic', 'zastoupena', *_BANKA,
        ('iban', 'IBAN', ''), ('swift', 'SWIFT', ''), ('objednavky_email', 'E-mail pro objednávky', '')]
_MSC_SPLATNOST = [('splatnost', 'Splatnost (kalendářních dnů)', ''), ('splatnost_slovy', 'Splatnost – slovy anglicky', '')]
_MSC_ZDRAZENI = [('zdrazeni', 'Oznámení zdražení (dnů předem)', ''), ('zdrazeni_slovy', 'Oznámení zdražení – slovy anglicky', ''),
                 ('garance', 'Garance původní ceny (dnů)', ''), ('garance_slovy', 'Garance původní ceny – slovy anglicky', '')]
_MSC_OBJEDNAVKA = [('min_obj', 'Minimální objednávka', ''), ('mista', 'Místa dodání', '')]
_MSC_VYPOVED = [('vypoved', 'Výpovědní lhůta (měsíců)', ''), ('vypoved_slovy', 'Výpovědní lhůta – slovy anglicky', '')]
DOKUMENTY = {
    'obaly_potraviny': ('Dohoda o přenesení zpoplatnění obalů, potraviny', _OBALY + ['firma', 'ekokom'] + [None] * 4 + ['firma']),
    'obaly_nepotraviny': ('Dohoda o přenesení zpoplatnění obalů, nepotraviny',
                          _OBALY + ['firma'] * 3 + ['ekokom'] + [None] * 4 + ['firma']),
    'ekokom': ('Prohlášení o zpoplatnění obalů EKO-KOM', _FIRMA + [_EKOKOM] + [None] * 3),
    'ppwr_obecne': ('Prohlášení PPWR, obecné', _FIRMA + [None] * 3),
    'ppwr_privatky': ('Prohlášení PPWR, privátní značky', _FIRMA + [None] * 3),
    'eso_zvts': ('Smlouva o marketingové spolupráci ESO Market, se ZVTS', _ESO),
    'eso_bez': ('Smlouva o marketingové spolupráci ESO Market, bez ZVTS', _ESO),
    'msc_jednoducha': ('Master Sales Contract (anglicky), jednoduchá', _MSC + _MSC_SPLATNOST + [
        ('prevzeti', 'Připraveno k převzetí (kalendářních dnů od objednávky)', ''),
        ('dodani', 'Dodání kupujícímu do (kalendářních dnů)', ''),
        ('spotreba', 'Min. zbývající doba spotřeby', 'např. 80%')] + _MSC_OBJEDNAVKA + _MSC_ZDRAZENI + _MSC_VYPOVED + _POD),
    'msc_unibrands': ('Master Sales Contract (anglicky), Unibrands', _MSC + [
        ('prevzeti_misto', 'Adresa převzetí zboží', ''), ('priprava', 'Příprava k převzetí max. (kalendářních dnů)', ''),
        ('priprava_slovy', 'Příprava k převzetí – slovy anglicky', ''),
        ('hodina_od', 'Převzetí od (hodin)', ''), ('hodina_do', 'Převzetí do (hodin)', '')] + _MSC_SPLATNOST + _MSC_ZDRAZENI + [
        ('prevzeti', 'Připraveno k převzetí od objednávky', 'včetně jednotky, např. 5 days'),
        ('dodani', 'Dodání kupujícímu do', 'včetně jednotky, např. 10 days'),
        ('prevzeti_zaloha', 'Platba předem – připraveno do', 'včetně jednotky'),
        ('dodani_zaloha', 'Platba předem – dodání do', 'včetně jednotky')] + _MSC_OBJEDNAVKA + [
        ('exw', 'Místo dodání EX WORKS (adresa)', '')] + _MSC_VYPOVED + ['firma', 'sidlo', 'stat',
        ('telefon', 'Telefon pro oznámení', 'bez +'), ('fax', 'Fax pro oznámení', 'bez +'),
        ('kontakt', 'Kontaktní osoba pro oznámení', ''), ('kontakt_email', 'E-mail pro oznámení', '')] + _POD),
    'edi': ('Smlouva EDI', ['firma', 'sidlo', 'ico', 'dic', 'soud_2p', 'soud_mesto', 'zastoupena', ('gln', 'GLN', ''),
        ('smlouva_dne', 'Rámcová smlouva ze dne', ''), ('kontakt_pozice', 'Kontaktní osoba – pozice', ''),
        ('kontakt', 'Kontaktní osoba – jméno', ''), ('telefon', 'Kontaktní osoba – telefon', ''),
        ('kontakt_email', 'Kontaktní osoba – e-mail', ''), 'smlouva_dne'] + _POD),
    'plus_jip': ('Smlouva o spolupráci PLUS JIP', ['firma', 'ico', 'dic', 'sidlo', 'rejstrik', 'spisovka', 'zastoupena',
        ('ucet', 'Číslo účtu', ''), ('banka', 'Účet vedený u (banka)', ''),
        ('seznam_email', 'E-mail pro změny seznamu maloobchodníků', ''),
        ('zdrazeni', 'Oznámení zdražení (kalendářních dnů předem)', ''),
        ('zlevneni', 'Oznámení zlevnění do (kalendářních dnů)', ''), ('splatnost', 'Splatnost (kalendářních dnů)', ''),
        ('objednavky_email', 'E-mail pro objednávky', ''), ('odmitnuti', 'Odmítnutí objednávky do (hodin)', ''),
        ('dodani', 'Dodání od uzavření kupní smlouvy (pracovních dnů)', ''),
        ('dodani_list', 'Dodání od objednávky při akceptaci dodacím listem (pracovních dnů)', ''),
        ('min_obj', 'Minimální množství / hodnota objednávky', ''), ('spotreba', 'Max. vyčerpaná doba spotřeby (%)', ''),
        ('vady', 'Oznámení skrytých vad do (hodin)', ''), ('inspekce', 'Oznámení inspekce zboží předem (hodin)', ''),
        ('reklamace', 'Vyjádření k reklamaci do (kalendářních dnů)', ''), ('sleva', 'Fakturační sleva ze základního ceníku (%)', ''),
        ('provize', 'Zprostředkovatelská smluvní provize (%)', ''), ('provize_rust', 'Zprostředkovatelská růstová provize (%)', ''),
        ('rust', 'Růst odběru pro růstovou provizi (%)', ''), ('okno_kc', 'Odměna za 1 reklamní okno (Kč)', ''),
        ('okna', 'Předpokládaný počet reklamních oken za rok', ''), ('okna_vyrobku', 'Počet výrobků v reklamních oknech (kusů)', ''),
        ('podpora_okna', 'Reklamní podpora – počet oken', ''), ('podpora_procent', 'Reklamní podpora (% z obratu)', ''),
        ('pokuta_cena', 'Pokuta – chybná nákupní cena (Kč/položka)', ''),
        ('pokuta_naprava', 'Pokuta – nesjednání nápravy cen (Kč/položka)', ''), ('ceny_email', 'E-mail pro hlášení nesprávných cen', ''),
        ('naprava', 'Náprava nesprávných cen do (pracovních dnů)', ''),
        ('pokuta_letak', 'Pokuta – nedodání letákového zboží (Kč/položka)', ''),
        ('pokuta_neletak', 'Pokuta – nedodání neletákového zboží (Kč/položka)', ''),
        ('neletak_dnu', 'Nedodání neletákového zboží – lhůta (pracovních dnů)', ''),
        ('pokuta_rozsah', 'Pokuta – neúplné dodání (% z nedodaného zboží)', ''),
        ('pokuta_rozsah_dalsi', 'Pokuta – neúplné dodání za dalších 7 dnů (%)', ''), ('pokuta_ean', 'Pokuta – chybný EAN (Kč/položka)', ''),
        None, 'firma', None, None, 'podpis_jmeno', 'podpis_funkce']),
}
# Hodnoty předvyplněné v původním Wordu; vymazané pole zůstane v dokumentu prázdné.
VYCHOZI = {'zakladni': VYCHOZI_ZAKLADNI, 'plus_jip': {
    'odmitnuti': '24', 'vady': '24', 'inspekce': '24', 'reklamace': '14', 'pokuta_cena': '200', 'pokuta_naprava': '200',
    'naprava': '2', 'pokuta_letak': '5.000', 'pokuta_neletak': '200', 'neletak_dnu': '2', 'pokuta_rozsah': '5',
    'pokuta_rozsah_dalsi': '5', 'pokuta_ean': '500'}}
# Dokumenty s tabulkou sortimentu na konci → počet řádků v šabloně (delší seznam si řádky přidá).
RADKU_SORTIMENTU = {'ppwr_privatky': 23, 'obaly_nepotraviny': 18}
NABIDKA = list(PRILOHY)      # co nabízí tlačítko + u základní smlouvy
DRUHY_OSTATNI = ['ostatni', *DOKUMENTY]      # co jde založit v sekci „ostatní"
NAZVY = {d: nazev for d, (_, nazev) in DLAZDICE.items()} | {'ostatni': 'Mimořádná (jen k uložení)'}     # sloupec Druh
for _t, (_nazev_t, _polozky) in DOKUMENTY.items():
    DRUHY[_t] = NAZVY[_t] = PRILOHY[_t] = _nazev_t      # PRILOHY: dřív šly dokumenty přidat k mimořádné smlouvě
    POLE_PRILOH[_t] = [x for x in _polozky if isinstance(x, tuple)] + [
        ('sortiment', 'Sortiment privátní značky', 'Řádek na výrobek: zákaznický kód, kód dodavatele, název, styk '
         's potravinami ano/ne. Jde vložit z Excelu, jinak oddělte středníkem.')] * (_t in RADKU_SORTIMENTU)
    MAPA_WORD[_t] = [x[0] if isinstance(x, tuple) else x for x in _polozky]
    _vstupy = {v for k in MAPA_WORD[_t] for v in (_ODVOZENE[k][2] if k in _ODVOZENE else (k,))}
    POLE_SMLOUVY[_t] = ([x for x in _STRANA if x[0] in _vstupy] + POLE_PRILOH[_t]      # jen pole, která v dokumentu jsou
                        + [x for x in _PODPIS if x[0] in _vstupy])


def _sortiment(data: dict) -> list[list[str]]:
    """Řádky sortimentu z textového pole (z Excelu oddělené tabulátorem, ručně středníkem)."""
    return [[b.strip() for b in r.split('\t' if '\t' in r else ';')]
            for r in (data.get('sortiment') or '').splitlines() if r.strip()]


def _mapa(druh: str, data: dict) -> tuple[list, int]:
    """Klíče polí v pořadí ve Wordu a kolik řádků sortimentu je potřeba do tabulky přidat."""
    if druh not in RADKU_SORTIMENTU:
        return MAPA_WORD[druh], 0
    radku = max(RADKU_SORTIMENTU[druh], len(_sortiment(data)))
    return (MAPA_WORD[druh] + [f'sortiment_{r}_{b}' for r in range(radku) for b in range(4)],
            radku - RADKU_SORTIMENTU[druh])

# ─── Pole formuláře (předloha „Formulář – nový dodavatel.xls") ───────────────
_KONTAKTY = [('komunikace', 'Kontaktní osoba pro komunikaci'), ('gr', 'Generální ředitel / jednatel'),
             ('or', 'Obchodní ředitel'), ('skam', 'SKAM'), ('kam', 'KAM / OZ')]
POLE_FORMULARE = [  # (sekce, klíč, popisek, nápověda z legendy)
    ('Dodavatel', 'firma', 'Firma', ''),
    ('Dodavatel', 'ulice', 'Ulice', ''),
    ('Dodavatel', 'psc', 'PSČ', ''),
    ('Dodavatel', 'mesto', 'Město', ''),
    ('Dodavatel', 'ico', 'IČO', ''),
    ('Dodavatel', 'dic', 'DIČ', ''),
    ('Dodavatel', 'banka', 'Banka', ''),
    ('Dodavatel', 'ucet', 'Číslo účtu', ''),
    ('Dodavatel', 'kod_banky', 'Kód banky', ''),
    ('Dodavatel', 'telefon1', 'Telefon 1', ''),
    ('Dodavatel', 'telefon2', 'Telefon 2', ''),
    ('Dodavatel', 'mobil', 'Mobil', ''),
] + [
    ('Kontaktní osoby', f'{k}_{c}', f'{n} – {cn}',
     'pokud funkce ve firmě není, napište „není"')
    for k, n in _KONTAKTY
    for c, cn in (('email', 'e-mail'), ('jmeno', 'jméno'), ('telefon', 'telefon'))
] + [
    ('Ostatní údaje', 'sankce_email', 'Sankce – e-mail', ''),
    ('Ostatní údaje', 'ucetarna_email', 'Účtárna – e-mail', ''),
    ('Ostatní údaje', 'objednavky_email', 'E-mail pro objednávky', ''),
    ('Ostatní údaje', 'id_firmy', 'Id. č. firmy (adresa Sklad6)',
     'iniciály nákupčí; pak _; pak P nebo N (potravina/nepotravina); pak bez či s § (§ = dodavatel bez OP)'),
    ('Ostatní údaje', 'edi', 'EDI', 'ano / ne'),
    ('Ostatní údaje', 'edi_gln', 'EDI GLN kód', ''),
    ('Ostatní údaje', 'ekokom', 'EKO-KOM', ''),
    ('Ostatní údaje', 'ekokom_kod', 'EKO-KOM kód', ''),
    ('Obchodní podmínky', 'obrat', 'Předpokládaný obrat', 'viz příloha č. 5'),
    ('Obchodní podmínky', 'poznamka_op', 'Poznámka k OP', 'např. zpětné kompenzace, síťoví zákazníci…'),
    ('Obchodní podmínky', 'smlouva', 'Smlouva', 'základní / jednoduchá / mimořádná'),
    ('Obchodní podmínky', 'platnost_do', 'Platnost smlouvy do', 'určitá (do kdy) / neurčitá'),
    ('Obchodní podmínky', 'zavoz', 'Závoz do (počet prac. dnů)', ''),
    ('Obchodní podmínky', 'sleva_odvoz', 'Sleva vlastní odvoz', 'ano (případně kolik % či Kč) / ne'),
    ('Obchodní podmínky', 'min_objednavka', 'Minimální objednávka Kč / palet / balení / kg', ''),
    ('Obchodní podmínky', 'sleva_cenik', 'Sleva ze základního ceníku', 'smluvní ceny / či určit % nebo Kč'),
    ('Obchodní podmínky', 'spotreba', 'Datum spotřeby v %', ''),
    ('Obchodní podmínky', 'splatnost', 'Splatnost', 'splatnost faktur'),
    ('Obchodní podmínky', 'zdrazeni', 'Oznámení zdražení', ''),
    ('Obchodní podmínky', 'zlevneni', 'Oznámení zlevnění', ''),
    ('Obchodní podmínky', 'sankce_pct', 'Sankce v %', ''),
    ('Obchodní podmínky', 'opakovany_zavoz', 'Opakovaný závoz', ''),
    ('Obchodní podmínky', 'ms', 'MS', '% OP množstevních slev nad určitou hranicí (Kč)'),
    ('Obchodní podmínky', 'mkt', 'MKT', '% OP marketing či částka (Kč)'),
    ('Obchodní podmínky', 'koef', 'Koef', 'ano (případně kolik %) nebo ne'),
    ('Založení', 'nakupci', 'Nákupčí JIP', ''),
    ('Založení', 'sortiment', 'Sortiment dodavatele', ''),
    ('Založení', 'koncese', 'Koncese lihoviny', 'ano / ne'),
    ('Založení', 'provozovny', 'Dodavatele založit na provozovny',
     'kam všude, s přihlédnutím k min. závozu a zalistování zboží'),
    ('Založení', 'prevozy', 'Povolit převozy pro které pobočky',
     'záleží kam dodavatel vozí – pokud jen Praha a Ostrava, musíte dát ano'),
    ('Založení', 'crossdock', 'Nastavit režim cross dock', 'ano / ne'),
]

# Buňky listu „data" předlohy (řádek, sloupec od 0) → pole formuláře. Ostatní modré
# buňky („nevyplňujete" dle listu legenda) zůstanou v náhledu prázdné.
FORMULAR_SABLONA = 'formular.xls'
BUNKY_FORMULARE = {
    (1, 4): 'firma', (3, 4): 'ulice', (4, 1): 'psc', (4, 4): 'mesto', (6, 4): 'ico', (7, 4): 'dic',
    (8, 4): 'banka', (9, 4): 'ucet', (9, 6): 'kod_banky', (10, 4): 'telefon1', (11, 4): 'telefon2',
    (12, 4): 'mobil',
    **{(radek, 4 + i): f'{k}_{c}' for radek, (k, _) in zip(range(14, 19), _KONTAKTY)
       for i, c in enumerate(('email', 'jmeno', 'telefon'))},
    (19, 4): 'sankce_email', (20, 4): 'ucetarna_email', (23, 4): 'objednavky_email', (24, 4): 'id_firmy',
    (25, 4): 'edi', (26, 4): 'edi_gln', (27, 4): 'ekokom', (28, 4): 'ekokom_kod', (30, 4): 'obrat',
    (31, 4): 'poznamka_op', (32, 4): 'smlouva', (32, 6): 'platnost_do', (33, 4): 'zavoz',
    (34, 4): 'sleva_odvoz', (35, 4): 'min_objednavka', (36, 4): 'sleva_cenik', (37, 4): 'spotreba',
    (38, 4): 'splatnost', (39, 4): 'zdrazeni', (39, 6): 'zlevneni', (40, 4): 'sankce_pct',
    (40, 6): 'opakovany_zavoz', (41, 4): 'ms', (42, 4): 'mkt', (43, 4): 'koef', (45, 4): 'nakupci',
    (46, 4): 'sortiment', (47, 4): 'koncese', (50, 4): 'provozovny', (54, 4): 'prevozy', (56, 4): 'crossdock',
}
VSTUPNI_BARVY = ((204, 255, 255), (255, 0, 0))   # světle modrá = vyplňte, červená = pozor


_CISLO = re.compile(r'\d+(?:[.,]\d+)?')


def _jen_cislo(text: str) -> str:
    """Smluvní tvar „dvou (2)", „80% (osmdesát procent)", „třicet (30)" → číslo pro formulář;
    přednost má číslo v závorce, jinak první číslo, jinak text beze změny."""
    text = text or ''
    m = re.search(rf'\(({_CISLO.pattern})\)', text)
    if m:
        return m[1]
    m = _CISLO.search(text)
    return m[0] if m else text


def prevzate_ze_smlouvy(druh: str, s: dict, p3: dict | None = None) -> dict:
    """Pole formuláře, která jdou vyčíst ze smlouvy a její přílohy č. 3 (ve formuláři jen ke čtení)."""
    v = {k: s.get(k, '') for k in ('firma', 'ulice', 'psc', 'mesto', 'ico', 'dic')}
    # z přílohy č. 3 jen vyplněné hodnoty – prázdné zůstanou ve formuláři k vyplnění
    v.update({k: p3[k] for k in ('ucet', 'objednavky_email') if (p3 or {}).get(k)})
    if druh in DRUHY_OSTATNI:    # mimořádná smlouva nemá obchodní podmínky → ve formuláři se vyplní
        return v | {'smlouva': 'mimořádná'}
    # smlouva má počty slovy i číslem, do formuláře jde jen číslo
    v.update({k: _jen_cislo(s.get(k, '')) for k in ('spotreba', 'splatnost', 'zdrazeni')})
    v.update(smlouva='základní' if druh == 'zakladni' else 'jednoduchá',
             zavoz=_jen_cislo(s.get('dodani', '')), min_objednavka=s.get('min_zavoz', ''),
             zlevneni=_jen_cislo(s.get('zlevneni', '')) if druh == 'zakladni' else '3')
    if druh == 'zakladni':
        v['sleva_odvoz'] = s.get('sleva_doprava', '')
    else:
        v['sleva_cenik'] = s.get('sleva_cenik', '')
    return v


# ─── Word ──────────────────────────────────────────────────────────────────────
_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_XML_SPACE = '{http://www.w3.org/XML/1998/namespace}space'
_NE_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')   # lxml je odmítne


def _vypln_pole(root, hodnoty: list) -> None:
    """Vyplní textová formulářová pole (FORMTEXT) stromu document.xml v pořadí
    výskytu. Prázdná / None hodnota nechá text šablony."""
    i, stav, instr, texty = 0, None, '', []
    for el in root.iter(_W + 'fldChar', _W + 'instrText', _W + 't'):
        if el.tag == _W + 'fldChar':
            typ = el.get(_W + 'fldCharType')
            if typ == 'begin':
                stav, instr = 'instr', ''
            elif typ == 'separate':
                stav, texty = ('vysledek' if 'FORMTEXT' in instr else None), []
            elif typ == 'end' and stav == 'vysledek':
                h = hodnoty[i] if i < len(hodnoty) else None
                if h and texty:
                    texty[0].text = _NE_XML.sub('', str(h))
                    texty[0].set(_XML_SPACE, 'preserve')
                    for t in texty[1:]:
                        t.text = ''
                i, stav = i + 1, None
        elif el.tag == _W + 'instrText':
            if stav == 'instr':
                instr += el.text or ''
        elif stav == 'vysledek':
            texty.append(el)


def _pridej_radky(root, navic: int) -> None:
    """Zopakuje poslední řádek poslední tabulky (sortiment) – i s formulářovými poli, bez záložek."""
    for _ in range(navic):
        radek = list(root.iter(_W + 'tr'))[-1]
        novy = copy.deepcopy(radek)
        for z in list(novy.iter(_W + 'bookmarkStart', _W + 'bookmarkEnd')):
            z.getparent().remove(z)
        radek.addnext(novy)


def vypln_word(sablona: bytes, hodnoty: list, navic: int = 0) -> bytes:
    """Vrací bajty nového .docx s vyplněnými formulářovými poli."""
    zin = zipfile.ZipFile(io.BytesIO(sablona))
    root = etree.fromstring(zin.read('word/document.xml'))
    _pridej_radky(root, navic)
    _vypln_pole(root, hodnoty)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True) \
                if item.filename == 'word/document.xml' else zin.read(item.filename)
            zout.writestr(item, data)
    return out.getvalue()


def smlouva_docx(druh: str, data: dict) -> bytes:
    with open(os.path.join(SABLONY_DIR, f'{druh}.docx'), 'rb') as f:
        sablona = f.read()
    mapa, navic = _mapa(druh, data)
    return vypln_word(sablona, [hodnota_nahledu(k, data) if k else None for k in mapa], navic)


def _docx_na_pdf(docx: bytes) -> bytes:
    from intranet_podklady_vr import _word_na_pdf  # stejný LibreOffice převod jako podklady VR
    with tempfile.TemporaryDirectory() as tmp:
        cesta = os.path.join(tmp, 'dokument.docx')
        with open(cesta, 'wb') as f:
            f.write(docx)
        with open(_word_na_pdf(cesta, tmp), 'rb') as f:
            return f.read()


def smlouva_pdf(druh: str, data: dict) -> bytes:
    return _docx_na_pdf(smlouva_docx(druh, data))


def smlouva_vse_zip(druh: str, data: dict, p3: dict | None = None) -> bytes:
    """ZIP, co dokument, to samostatné PDF: smlouva, vyplněná příloha č. 3 a další přílohy."""
    soubory = [(DLAZDICE[druh][1], smlouva_pdf(druh, data))]
    if p3_vyplnena(p3):
        soubory.append(('Příloha č. 3 – kontaktní údaje prodávajícího', priloha3_pdf(data.get('firma', ''), p3)))
    for pr in sorted(data.get('prilohy') or [], key=lambda x: x['typ']):
        soubory.append((PRILOHY[pr['typ']], smlouva_pdf(pr['typ'], data | pr['data'])))
    out, pouzite = io.BytesIO(), []
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for nazev, pdf in soubory:
            pouzite.append(nazev)
            n = pouzite.count(nazev)        # stejná příloha přidaná dvakrát
            z.writestr(f'{nazev} ({n}).pdf' if n > 1 else f'{nazev}.pdf', pdf)
    return out.getvalue()


# ─── Příloha č. 3 – kontaktní údaje prodávajícího ─────────────────────────────
# Nepovinná u všech tří smluv; ukládá se hned (bez schvalování) do sloupce `priloha3`,
# přikládá se ke smlouvě a vyplněné údaje se propíší do formuláře dodavatele.
POLE_PRILOHY3 = [   # (klíč, popis, nápověda); obchodní firma se bere ze smlouvy
    ('ucet', 'Číslo účtu', 'např. 123456789/0100'),
    ('adresa_doruceni', 'Adresa pro doručování', 'ulice a č. p., PSČ, město'),
    ('objednavky_email', 'Elektronická adresa pro objednávky', 'např. objednavky@dodavatel.cz'),
]
JIP_HLAVICKA = ('JIP východočeská, a.s.',
                'Hradišťská 407, Polabiny, 533 52 Pardubice  ·  IČO: 27464822  ·  DIČ: CZ27464822',
                'zapsaná v obchodním rejstříku vedeném Krajským soudem v Hradci Králové, oddíl B, vložka 2413')
_JIP_MODRA = '193060'
_LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logo.png')   # 1000 × 475 px
_LOGO_RID, _LOGO_CX, _LOGO_CY = 'rIdJipPriloha3Logo', 1260000, 598500         # 3,5 cm (EMU)
_NS_DOCX = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
_XML_HLAVA = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_RELS_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'
_TYPY_NS = '{http://schemas.openxmlformats.org/package/2006/content-types}'
_DOCX_KOSTRA = {   # nejmenší .docx pro samostatnou přílohu: A4, okraje 2 cm
    '[Content_Types].xml': _XML_HLAVA + (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
    '_rels/.rels': _XML_HLAVA + (
        f'<Relationships xmlns="{_RELS_NS}"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'),
    'word/_rels/document.xml.rels': _XML_HLAVA + f'<Relationships xmlns="{_RELS_NS}"/>',
    'word/document.xml': _XML_HLAVA + (
        f'<w:document {_NS_DOCX}><w:body><w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" w:header="567" '
        'w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>'),
}


def p3_vyplnena(p3: dict | None) -> bool:
    return any((p3 or {}).get(k) for k, _, _ in POLE_PRILOHY3)


def radky_prilohy3(firma: str, p3: dict | None) -> list[tuple[str, str]]:
    return [('Obchodní firma', firma or '')] + [(popis, (p3 or {}).get(k, '')) for k, popis, _ in POLE_PRILOHY3]


def _w_run(text: str, sz: float = 10, tucne: bool = False, barva: str = '000000') -> str:
    return (f'<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>{"<w:b/>" if tucne else ""}'
            f'<w:color w:val="{barva}"/><w:sz w:val="{round(sz * 2)}"/></w:rPr>'
            f'<w:t xml:space="preserve">{html.escape(_NE_XML.sub("", text), quote=False)}</w:t></w:r>')


def _w_p(obsah: str = '', jc: str = 'left', pred: int = 0, po: int = 0, navic: str = '') -> str:
    # pořadí v pPr je dané schématem: pageBreakBefore, pBdr, spacing, jc
    return f'<w:p><w:pPr>{navic}<w:spacing w:before="{pred}" w:after="{po}"/><w:jc w:val="{jc}"/></w:pPr>{obsah}</w:p>'


def _w_tc(obsah: str, sirka_pct: int, pozadi: str = '') -> str:
    shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{pozadi}"/>' if pozadi else ''
    return (f'<w:tc><w:tcPr><w:tcW w:w="{sirka_pct * 50}" w:type="pct"/>{shd}<w:vAlign w:val="center"/>'
            f'</w:tcPr>{obsah}</w:tc>')


def _w_tbl(radky: str, sloupce: tuple, ramecek: bool) -> str:
    cary = ('<w:tblBorders>' + ''.join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="B7C0D0"/>'
                                       for s in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
            + '</w:tblBorders>') if ramecek else ''
    okraje = '<w:tblCellMar><w:top w:w="90" w:type="dxa"/><w:left w:w="140" w:type="dxa"/>' \
             '<w:bottom w:w="90" w:type="dxa"/><w:right w:w="140" w:type="dxa"/></w:tblCellMar>' if ramecek else ''
    mrizka = ''.join(f'<w:gridCol w:w="{s * 96}"/>' for s in sloupce)   # ~9600 twips = šířka A4 bez okrajů
    return f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>{cary}{okraje}</w:tblPr>' \
           f'<w:tblGrid>{mrizka}</w:tblGrid>{radky}</w:tbl>'


def _priloha3_xml(firma: str, p3: dict) -> str:
    """Příloha jako WordprocessingML: hlavička JIP (logo, firma, adresa), nadpis, tabulka údajů."""
    logo = (f'<w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            f'<wp:extent cx="{_LOGO_CX}" cy="{_LOGO_CY}"/><wp:docPr id="7301" name="Logo JIP"/>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<pic:pic><pic:nvPicPr><pic:cNvPr id="7301" name="logo.png"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{_LOGO_RID}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{_LOGO_CX}" cy="{_LOGO_CY}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            '</wp:inline></w:drawing></w:r>')
    nazev, adresa, rejstrik = JIP_HLAVICKA
    hlavicka = _w_tbl('<w:tr>' + _w_tc(_w_p(logo), 28) + _w_tc(
        _w_p(_w_run(nazev, 12, True, _JIP_MODRA), 'right', po=40)
        + _w_p(_w_run(adresa, 8, barva='555555'), 'right', po=20)
        + _w_p(_w_run(rejstrik, 7, barva='777777'), 'right'), 72) + '</w:tr>', (28, 72), False)
    udaje = _w_tbl(''.join('<w:tr>' + _w_tc(_w_p(_w_run(popis, 10, True, _JIP_MODRA)), 38, 'EEF2F8')
                           + _w_tc(_w_p(_w_run(hodnota or '', 10)), 62) + '</w:tr>'
                           for popis, hodnota in radky_prilohy3(firma, p3)), (38, 62), True)
    return (f'<w:body {_NS_DOCX}>'
            + hlavicka
            + _w_p(navic=f'<w:pBdr><w:bottom w:val="single" w:sz="12" w:space="1" w:color="{_JIP_MODRA}"/></w:pBdr>',
                   po=480)
            + _w_p(_w_run('PŘÍLOHA č. 3', 16, True, _JIP_MODRA), po=60)
            + _w_p(_w_run('Kontaktní údaje prodávajícího', 12, True, '333333'), po=360)
            + udaje + _w_p() + '</w:body>')


def _pridej_prilohu3(docx: bytes, firma: str, p3: dict) -> bytes:
    """Přidá přílohu č. 3 (i s logem JIP) na konec .docx."""
    zin = zipfile.ZipFile(io.BytesIO(docx))
    root = etree.fromstring(zin.read('word/document.xml'))
    body = root.find(_W + 'body')
    konec = body.find(_W + 'sectPr')                # vlastnosti stránky musí zůstat poslední
    for el in list(etree.fromstring(_priloha3_xml(firma, p3))):
        if konec is not None:
            konec.addprevious(el)
        else:
            body.append(el)
    rels = etree.fromstring(zin.read('word/_rels/document.xml.rels'))
    if not any(r.get('Id') == _LOGO_RID for r in rels):
        etree.SubElement(rels, f'{{{_RELS_NS}}}Relationship', Id=_LOGO_RID, Target='media/jip_priloha3_logo.png',
                         Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image')
    typy = etree.fromstring(zin.read('[Content_Types].xml'))
    if not any(d.get('Extension', '').lower() == 'png' for d in typy.iter(_TYPY_NS + 'Default')):
        typy.insert(0, etree.Element(_TYPY_NS + 'Default', Extension='png', ContentType='image/png'))
    zmeny = {'word/document.xml': root, 'word/_rels/document.xml.rels': rels, '[Content_Types].xml': typy}
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            if item.filename == 'word/media/jip_priloha3_logo.png':
                continue                            # zapíše se níže, jednou
            zout.writestr(item, etree.tostring(zmeny[item.filename], xml_declaration=True, encoding='UTF-8',
                                               standalone=True) if item.filename in zmeny
                          else zin.read(item.filename))
        zout.write(_LOGO, 'word/media/jip_priloha3_logo.png')
    return out.getvalue()


def priloha3_docx(firma: str, p3: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for jmeno, obsah in _DOCX_KOSTRA.items():
            z.writestr(jmeno, obsah)
    return _pridej_prilohu3(out.getvalue(), firma, p3)


def priloha3_pdf(firma: str, p3: dict) -> bytes:
    return _docx_na_pdf(priloha3_docx(firma, p3))


def priloha3_html(firma: str, p3: dict) -> str:
    """Náhled přílohy ve stejné úpravě jako export."""
    import intranet_static
    nazev, adresa, rejstrik = JIP_HLAVICKA
    radky = ''.join(
        f'<tr><th style="background:#EEF2F8;color:#{_JIP_MODRA};text-align:left;padding:6px 10px;'
        f'border:1px solid #B7C0D0;width:38%">{html.escape(popis)}</th>'
        f'<td style="padding:6px 10px;border:1px solid #B7C0D0">{html.escape(hodnota) or "—"}</td></tr>'
        for popis, hodnota in radky_prilohy3(firma, p3))
    return (
        '<div style="font-family:Arial,sans-serif;color:#000;background:#fff;padding:24px">'
        f'<div style="display:flex;justify-content:space-between;align-items:center;gap:16px;'
        f'border-bottom:2px solid #{_JIP_MODRA};padding-bottom:8px;margin-bottom:24px">'
        f'<img src="{intranet_static.verze_url("logo.png")}" alt="JIP" style="width:120px">'
        f'<div style="text-align:right"><div style="font-weight:bold;font-size:16px;color:#{_JIP_MODRA}">'
        f'{nazev}</div><div style="font-size:11px;color:#555">{adresa}</div>'
        f'<div style="font-size:10px;color:#777">{rejstrik}</div></div></div>'
        f'<div style="font-weight:bold;font-size:20px;color:#{_JIP_MODRA}">PŘÍLOHA č. 3</div>'
        '<div style="font-weight:bold;font-size:15px;color:#333;margin-bottom:16px">Kontaktní údaje prodávajícího</div>'
        f'<table style="border-collapse:collapse;width:100%;font-size:14px">{radky}</table></div>')


# ─── Náhled smlouvy (HTML) ────────────────────────────────────────────────────
# Celý text šablony s vyznačenými poli; číslování článků a formát odstavců se
# počítá ze stylů a numbering.xml jako ve Wordu (bez stránkování, záhlaví, zápatí).
_ZNACKA = re.compile(r'⟦(\w+)⟧')
_ZNAK_BEHU = {_W + 'tab': ' ', _W + 'br': '\n', _W + 'cr': '\n'}
_RIMSKE = ((1000, 'm'), (900, 'cm'), (500, 'd'), (400, 'cd'), (100, 'c'), (90, 'xc'),
           (50, 'l'), (40, 'xl'), (10, 'x'), (9, 'ix'), (5, 'v'), (4, 'iv'), (1, 'i'))
NAHLED_CSS = """<style>
.dod-nahled{font-family:'Times New Roman',serif;font-size:14px;line-height:1.45;color:#222}
.dod-nahled p{margin:0 0 .45em}
.dod-nahled .dod-c{display:inline-block;min-width:2.4em;padding-right:.3em}
.dod-nahled table{border-collapse:collapse;width:100%;margin:.4em 0 .8em}
.dod-nahled td{border:1px solid #d1d5db;padding:.2em .4em;vertical-align:top}
.dod-pole{background:#fef3c7;border-bottom:2px solid #f59e0b;padding:0 .2em;border-radius:2px;cursor:pointer}
.dod-pole.prazdne{color:#b45309;font-style:italic}
.dod-pole.aktivni{background:#fcd34d;outline:2px solid #d97706}
.dod-rucne{color:#9ca3af}
.dod-pole.prevzato{background:#dbeafe;border-bottom-color:#3b82f6;color:#1e3a8a}
.dod-xls{font-family:Arial,sans-serif;font-size:12px;line-height:1.3}
.dod-xls table{table-layout:fixed;margin:0}
.dod-xls td{border:1px solid #eef0f2;padding:2px 4px;overflow-wrap:anywhere}
</style>"""


def _val(el, cesta=None):
    if el is not None and cesta:
        el = el.find(cesta)
    return el.get(_W + 'val') if el is not None else None


def _zapnuto(el) -> bool:
    return el is not None and el.get(_W + 'val') not in ('0', 'false', 'off')


def _format_cisla(fmt, n: int) -> str:
    if fmt in ('lowerLetter', 'upperLetter'):
        t = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
    elif fmt in ('lowerRoman', 'upperRoman'):
        t = ''
        for hodnota, znak in _RIMSKE:
            k, n = divmod(n, hodnota)
            t += znak * k
    elif fmt == 'none':
        return ''
    else:
        return str(n)
    return t.upper() if fmt.startswith('upper') else t


def _cislovac(numbering, ze_stylu):
    """Funkce odstavec → (číslo jako ve Wordu, úroveň). Volat v pořadí dokumentu."""
    abstrakt = {a.get(_W + 'abstractNumId'): {int(lv.get(_W + 'ilvl')): lv for lv in a.iter(_W + 'lvl')}
                for a in numbering.iter(_W + 'abstractNum')} if numbering is not None else {}
    instance = {n.get(_W + 'numId'): abstrakt.get(_val(n, _W + 'abstractNumId'), {})
                for n in numbering.iter(_W + 'num')} if numbering is not None else {}
    citace = {}

    def start(urovne, i):
        return int(_val(urovne.get(i), _W + 'start') or 1)

    def cislo(p):
        sid = _val(p, f'{_W}pPr/{_W}pStyle')
        num_id = ilvl = None
        for n in (ze_stylu(sid, f'{_W}pPr/{_W}numPr'), p.find(f'{_W}pPr/{_W}numPr')):
            if n is not None:
                num_id = _val(n, _W + 'numId') or num_id
                ilvl = _val(n, _W + 'ilvl') or ilvl
        urovne = instance.get(num_id)       # numId 0 / neznámé = bez čísla
        if not urovne:
            return '', 0
        if ilvl is None:                    # úroveň podle stylu navázaného na úroveň seznamu
            ilvl = next((i for i, lv in urovne.items() if _val(lv, _W + 'pStyle') == sid), 0)
        ilvl = int(ilvl)
        if ilvl not in urovne:
            return '', ilvl
        c = citace.setdefault(num_id, {})
        c[ilvl] = c.get(ilvl, start(urovne, ilvl) - 1) + 1
        for hlubsi in [k for k in c if k > ilvl]:
            del c[hlubsi]
        if _val(urovne[ilvl], _W + 'numFmt') == 'bullet':
            return '•', ilvl
        return re.sub(r'%(\d)', lambda m: _format_cisla(
            _val(urovne.get(int(m[1]) - 1), _W + 'numFmt'),
            c.get(int(m[1]) - 1, start(urovne, int(m[1]) - 1))), _val(urovne[ilvl], _W + 'lvlText') or ''), ilvl

    return cislo


@functools.lru_cache(maxsize=None)
def _kostra_nahledu(druh: str, poli: int, navic: int = 0) -> str:
    """HTML celé šablony; místo formulářových polí značky ⟦i⟧ (i = pořadí v _mapa).
    shortcut: šablona se načte jednou za běh; po výměně souboru v sablony_dodavatel/ restartovat server."""
    with open(os.path.join(SABLONY_DIR, f'{druh}.docx'), 'rb') as f:
        z = zipfile.ZipFile(io.BytesIO(f.read()))
    root = etree.fromstring(z.read('word/document.xml'))
    _pridej_radky(root, navic)
    _vypln_pole(root, [f'⟦{i}⟧' for i in range(poli)])
    styly = {st.get(_W + 'styleId'): st for st in etree.fromstring(z.read('word/styles.xml')).iter(_W + 'style')}

    def ze_stylu(sid, cesta):
        for _ in range(20):                 # dědičnost basedOn
            st = styly.get(sid)
            if st is None:
                return None
            el = st.find(cesta)
            if el is not None:
                return el
            sid = _val(st, _W + 'basedOn')
        return None

    cislo = _cislovac(etree.fromstring(z.read('word/numbering.xml'))
                      if 'word/numbering.xml' in z.namelist() else None, ze_stylu)

    def odstavec(p):
        sid = _val(p, f'{_W}pPr/{_W}pStyle')
        c, uroven = cislo(p)
        casti = []
        for run in p.iter(_W + 'r'):
            rpr = run.find(_W + 'rPr')

            def vlastnost(tag):         # formát běhu, jinak ze stylu odstavce
                el = rpr.find(_W + tag) if rpr is not None else None
                return el if el is not None else ze_stylu(sid, f'{_W}rPr/{_W}{tag}')

            if _zapnuto(vlastnost('vanish')):
                continue
            text = ''.join((el.text or '') if el.tag == _W + 't' else _ZNAK_BEHU[el.tag]
                           for el in run if el.tag == _W + 't' or el.tag in _ZNAK_BEHU)
            if not text:
                continue
            t = html.escape(text).replace('\n', '<br>')
            if _zapnuto(vlastnost('caps')):
                t = f'<span style="text-transform:uppercase">{t}</span>'
            casti.append(f'<b>{t}</b>' if _zapnuto(vlastnost('b')) else t)
        if not casti and not c:
            return ''
        jc = _val(p, f'{_W}pPr/{_W}jc') or _val(ze_stylu(sid, f'{_W}pPr/{_W}jc'))
        styl = f'margin-left:{uroven * 1.6}em' + (';text-align:center' if jc == 'center' else '')
        cis = f'<span class="dod-c">{html.escape(c)}</span>' if c else ''
        return f'<p style="{styl}">{cis}{"".join(casti)}</p>'

    def bloky(el):
        for ch in el:
            if ch.tag == _W + 'p':
                yield odstavec(ch)
            elif ch.tag == _W + 'tbl':
                yield '<table>' + ''.join(
                    '<tr>' + ''.join(f'<td colspan="{_val(tc, f"{_W}tcPr/{_W}gridSpan") or 1}">'
                                     f'{"".join(bloky(tc))}</td>' for tc in tr.iter(_W + 'tc')) + '</tr>'
                    for tr in ch.iter(_W + 'tr')) + '</table>'
            elif ch.tag == _W + 'sdt':
                yield from bloky(ch.find(_W + 'sdtContent'))

    return ''.join(bloky(root.find(_W + 'body')))


def klic_nahledu(druh: str, vstup: str) -> str:
    """Pole náhledu, do kterého se vstup propisuje (sídlo nebo rejstřík se skládá z víc vstupů)."""
    mapa = MAPA_WORD[druh]
    return vstup if vstup in mapa else next(
        (k for k, (_, _, vstupy) in _ODVOZENE.items() if vstup in vstupy and k in mapa), vstup)


def popisy_nahledu(druh: str) -> dict:
    return {k: popis for k, popis, _ in POLE_SMLOUVY[druh]} | {k: popis for k, (_, popis, _) in _ODVOZENE.items()}


def hodnota_nahledu(klic: str, data: dict) -> str:
    if klic in _ODVOZENE:
        return _ODVOZENE[klic][0](data)
    if klic.startswith('sortiment_'):
        r, b = (int(x) for x in klic.split('_')[1:])
        return ''.join(''.join(radek[b:b + 1]) for radek in _sortiment(data)[r:r + 1])
    return data.get(klic) or ''


def _span(klic: str, hodnota: str, zastupny: str, trida: str = '') -> str:
    """Pole v náhledu; prázdné ukazuje zástupný text."""
    tridy = ' '.join(x for x in ('dod-pole', trida, '' if hodnota else 'prazdne') if x)
    return f'<span class="{tridy}" data-k="{klic}">{html.escape(hodnota or zastupny)}</span>'


def nahled_html(druh: str, data: dict) -> str:
    """Celá smlouva jako HTML; pole jsou <span class="dod-pole" data-k=…> (prázdné = popisek)."""
    popisy = popisy_nahledu(druh)
    mapa, navic = _mapa(druh, data)

    def pole(m):
        klic = mapa[int(m[1])]
        if klic is None:
            return '<span class="dod-rucne" title="Doplní se ručně při podpisu">…………</span>'
        return _span(klic, hodnota_nahledu(klic, data), f'[{popisy[klic]}]' if klic in popisy else '…')

    return f'{NAHLED_CSS}<div class="dod-nahled">{_ZNACKA.sub(pole, _kostra_nahledu(druh, len(mapa), navic))}</div>'


ZASTUPNY_XLS = '…'


@functools.lru_cache(maxsize=None)
def _predloha_formulare():
    """Předloha formuláře (xlrd, jen ke čtení) pro náhled i export.
    shortcut: načte se jednou za běh — po výměně předlohy restartovat server."""
    import xlrd
    return xlrd.open_workbook(os.path.join(SABLONY_DIR, FORMULAR_SABLONA), formatting_info=True)


def _hodnota_bunky(text, hodnota: str) -> str:
    """Předvyplněný text buňky (např. „GŘ/JED") zůstává před vyplněnou hodnotou."""
    return f'{text} {hodnota}' if text and hodnota else str(text or hodnota)


@functools.lru_cache(maxsize=None)
def _bez_cervene(kniha):
    """Převod xf indexu: červená („pozor") vstupní pole dostanou formát světle modrého pole
    ze šablony – v náhledu i exportu mají vypadat jako ostatní."""
    def pozadi(xi):
        bg = kniha.xf_list[xi].background
        return kniha.colour_map.get(bg.pattern_colour_index) if bg.fill_pattern else None

    ls = kniha.sheet_by_name('data')
    vzor = next((xi for xi in (ls.cell_xf_index(r, c) for r, c in BUNKY_FORMULARE
                               if r < ls.nrows and c < ls.ncols)
                 if pozadi(xi) == VSTUPNI_BARVY[0]), None)
    return lambda xi: vzor if vzor is not None and pozadi(xi) == VSTUPNI_BARVY[1] else xi


def _kostra_formulare() -> str:
    """List „data" předlohy formuláře jako HTML tabulka (barvy, tučné, rámečky, sloučené
    buňky); v buňkách polí značky ⟦klíč⟧. Text přetéká do prázdných sousedních buněk
    jako v Excelu."""
    kniha = _predloha_formulare()
    ls = kniha.sheet_by_name('data')
    xf_index = _bez_cervene(kniha)

    def xf(r, c):
        return kniha.xf_list[xf_index(ls.cell_xf_index(r, c))]

    def barva(r, c):
        pozadi = xf(r, c).background
        return kniha.colour_map.get(pozadi.pattern_colour_index) if pozadi.fill_pattern else None

    zacatky = {(r1, c1): (r2 - r1, c2 - c1) for r1, r2, c1, c2 in ls.merged_cells}
    skryte = {(r, c) for r1, r2, c1, c2 in ls.merged_cells
              for r in range(r1, r2) for c in range(c1, c2)} - set(zacatky)

    def volna(r, c):                        # prázdná buňka, do které smí přetéct text
        return (0 <= c < ls.ncols and (r, c) not in skryte and (r, c) not in zacatky
                and (r, c) not in BUNKY_FORMULARE and barva(r, c) not in VSTUPNI_BARVY
                and ls.cell_value(r, c) == '')

    pretok = {}                             # první sloupec → (zdrojový sloupec, colspan)
    for r in range(ls.nrows):
        for c in range(ls.ncols):
            if ls.cell_value(r, c) == '' or (r, c) in zacatky or (r, c) in BUNKY_FORMULARE:
                continue
            zarovnani = xf(r, c).alignment.hor_align   # 3 = vpravo → přetéká doleva
            for smer in ((-1, 1) if zarovnani == 3 else (1, -1) if zarovnani in (0, 1) else ()):
                k = c
                while volna(r, k + smer):
                    k += smer
                if k != c:
                    od, do = min(c, k), max(c, k)
                    pretok[(r, od)] = (c, do - od + 1)
                    skryte.update((r, x) for x in range(od, do + 1) if x != od)
                    break

    sirky = [ls.colinfo_map[c].width if c in ls.colinfo_map else 2340 for c in range(ls.ncols)]
    radky = []
    for r in range(ls.nrows):
        bunky = []
        for c in range(ls.ncols):
            if (r, c) in skryte:
                continue
            zdroj, span = pretok.get((r, c), (c, 1))
            vyska, sirka = zacatky.get((r, c), (1, span))
            x = xf(r, zdroj)
            rgb = barva(r, zdroj)
            styl = [f'background:#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}' if rgb else '',
                    'font-weight:bold' if kniha.font_list[x.font_index].bold else '',
                    {2: 'text-align:center', 3: 'text-align:right'}.get(x.alignment.hor_align, ''),
                    'border:1px solid #6b7280' if x.border.top_line_style or x.border.bottom_line_style
                    or x.border.left_line_style or x.border.right_line_style else '']
            text = html.escape(str(ls.cell_value(r, zdroj)))
            klic = BUNKY_FORMULARE.get((r, zdroj))
            if klic:
                text = _hodnota_bunky(text, f'⟦{klic}⟧')
            titulek = ' title="Nevyplňuje se"' if not klic and rgb in VSTUPNI_BARVY else ''
            bunky.append(f'<td rowspan="{vyska}" colspan="{sirka}" style="{";".join(x for x in styl if x)}"'
                         f'{titulek}>{text}</td>')
        vyska_radku = ls.rowinfo_map[r].height / 20 if r in ls.rowinfo_map else 12
        radky.append(f'<tr style="height:{vyska_radku:.0f}pt">{"".join(bunky)}</tr>')
    sloupce = ''.join(f'<col style="width:{100 * w / sum(sirky):.1f}%">' for w in sirky)
    return f'<table><colgroup>{sloupce}</colgroup>{"".join(radky)}</table>'


def nahled_formulare_html(data: dict, prevzate=()) -> str:
    """Formulář v rozložení předlohy; pole převzatá ze smlouvy jsou odlišená barvou."""
    def pole(m):
        k = m[1]
        return _span(k, data.get(k) or '', ZASTUPNY_XLS, 'prevzato' if k in prevzate else '')
    return f'{NAHLED_CSS}<div class="dod-nahled dod-xls">{_ZNACKA.sub(pole, _kostra_formulare())}</div>'


_ZAROVNANI_H = {1: 'left', 2: 'center', 3: 'right', 4: 'fill', 5: 'justify', 6: 'center_across', 7: 'distributed'}
_ZAROVNANI_V = {0: 'top', 1: 'vcenter', 2: 'bottom', 3: 'vjustify', 4: 'vdistributed'}


def formular_xlsx(data: dict) -> bytes:
    """Excel ve stejném rozložení jako předloha: všechny listy, formát buněk, sloučené
    buňky, šířky a výšky. Hodnoty polí jdou do buněk dle BUNKY_FORMULARE (list „data"),
    vždy jako text (write() by z „=…" udělal vzorec)."""
    import xlsxwriter
    kniha = _predloha_formulare()
    out = io.BytesIO()
    wb = xlsxwriter.Workbook(out, {'in_memory': True})
    formaty = {}

    def hex_(index):
        rgb = kniha.colour_map.get(index)
        return '#%02X%02X%02X' % rgb if rgb else None

    bez_cervene = _bez_cervene(kniha)

    def format_(xf_index):
        xf_index = bez_cervene(xf_index)
        if xf_index not in formaty:
            xf = kniha.xf_list[xf_index]
            font, al, bd = kniha.font_list[xf.font_index], xf.alignment, xf.border
            pismo = hex_(font.colour_index)
            pozadi = hex_(xf.background.pattern_colour_index) if xf.background.fill_pattern else None
            vlastnosti = {   # styly čar xlrd (BIFF) a xlsxwriter mají stejná čísla
                'font_name': font.name, 'font_size': font.height / 20, 'bold': font.bold,
                'italic': font.italic, 'font_color': pismo if pismo != '#000000' else None,
                'align': _ZAROVNANI_H.get(al.hor_align), 'valign': _ZAROVNANI_V.get(al.vert_align),
                'text_wrap': al.text_wrapped, 'top': bd.top_line_style, 'bottom': bd.bottom_line_style,
                'left': bd.left_line_style, 'right': bd.right_line_style,
                'pattern': 1 if pozadi else 0, 'bg_color': pozadi}
            formaty[xf_index] = wb.add_format({k: v for k, v in vlastnosti.items() if v})
        return formaty[xf_index]

    for ls in kniha.sheets():
        ws = wb.add_worksheet(ls.name)
        hodnoty = {rc: data.get(k) or '' for rc, k in BUNKY_FORMULARE.items()} if ls.name == 'data' else {}
        for c, info in ls.colinfo_map.items():
            ws.set_column(c, c, info.width / 256)
        for r, info in ls.rowinfo_map.items():
            ws.set_row(r, info.height / 20)

        def zapis(r, c):
            v, fmt = ls.cell_value(r, c), format_(ls.cell_xf_index(r, c))
            if (r, c) in hodnoty:
                v = _hodnota_bunky(v, hodnoty[(r, c)])
            if isinstance(v, float):
                ws.write_number(r, c, v, fmt)
            elif v:
                ws.write_string(r, c, str(v), fmt)
            else:
                ws.write_blank(r, c, None, fmt)

        sloucene = set()
        for r1, r2, c1, c2 in ls.merged_cells:
            ws.merge_range(r1, c1, r2 - 1, c2 - 1, '', format_(ls.cell_xf_index(r1, c1)))
            zapis(r1, c1)                    # obsah sloučené buňky = levá horní (přepíše prázdný)
            sloucene.update((r, c) for r in range(r1, r2) for c in range(c1, c2))
        for r in range(ls.nrows):
            for c in range(ls.ncols):
                if (r, c) not in sloucene:
                    zapis(r, c)
    wb.close()
    return out.getvalue()


# ─── Práva ─────────────────────────────────────────────────────────────────────

def ma_pristup(prava) -> bool:
    prava = prava or ()
    return 'vse' in prava or any(p in prava for p in (PRAVO_CTENAR, PRAVO_NAKUPCI, PRAVO_SPRAVCE, PRAVO_PODPISY))


def je_spravce(prava) -> bool:
    return 'vse' in (prava or ()) or PRAVO_SPRAVCE in (prava or ())


def muze_upravit(p: dict, user_id: int, spravce: bool) -> bool:
    """Autor v rozpracovaném / vráceném, správce ve všem kromě schváleného."""
    if p['stav'] == 'schvaleno':
        return False
    return spravce or (p['autor_id'] == user_id and p['stav'] in ('rozpracovano', 'vraceno'))


# ─── DB ────────────────────────────────────────────────────────────────────────
_DB_INIT_HOTOVO = False


def _spojeni():
    conn = intranet_data.get_db_connection()
    if not conn:
        raise RuntimeError('databáze není dostupná')
    return conn


def inicializace_db():
    global _DB_INIT_HOTOVO
    if _DB_INIT_HOTOVO:
        return
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA} (
                id            INT AUTO_INCREMENT PRIMARY KEY,
                druh          VARCHAR(20) NOT NULL,
                smlouva_id    INT NULL,
                autor_id      INT NOT NULL,
                autor         VARCHAR(100) NOT NULL DEFAULT '',
                stav          VARCHAR(20) NOT NULL DEFAULT 'rozpracovano',
                data          MEDIUMTEXT NOT NULL,
                vraceni_duvod TEXT NULL,
                podepsano     VARCHAR(255) NULL,
                podepsano_nazev VARCHAR(255) NULL,
                navrh         VARCHAR(255) NULL,
                navrh_nazev   VARCHAR(255) NULL,
                vytvoreno     DATETIME NOT NULL,
                upraveno      DATETIME NULL,
                upravil       VARCHAR(100) NULL,
                KEY ix_druh (druh, autor_id)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABULKA_HISTORIE} (
                id            INT AUTO_INCREMENT PRIMARY KEY,
                pripad_id     INT NOT NULL,
                kdy           DATETIME DEFAULT CURRENT_TIMESTAMP,
                kdo           VARCHAR(100),
                pole          VARCHAR(255),
                stara_hodnota TEXT NULL,
                nova_hodnota  TEXT NULL,
                KEY ix_pripad (pripad_id, id)
            ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
        """)
        # migrace: PDF návrhu mimořádné smlouvy, příloha č. 3 (JSON)
        for sloupec, typ in (('navrh', 'VARCHAR(255)'), ('navrh_nazev', 'VARCHAR(255)'), ('priloha3', 'TEXT')):
            cur.execute('SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() '
                        'AND TABLE_NAME=%s AND COLUMN_NAME=%s', (TABULKA, sloupec))
            if cur.fetchone()[0] == 0:
                cur.execute(f'ALTER TABLE {TABULKA} ADD COLUMN {sloupec} {typ} NULL')
        conn.commit()
        cur.close()
        _DB_INIT_HOTOVO = True
    finally:
        conn.close()


# Formulář nemá vlastní podepsaný soubor – ukazuje ten od své smlouvy.
_VYBER = (f'SELECT t.*, (SELECT s.podepsano FROM {TABULKA} s WHERE s.id=t.smlouva_id) AS smlouva_podepsano '
          f'FROM {TABULKA} t')


def _radek(r: dict) -> dict:
    r['podepsano'] = r.get('smlouva_podepsano') or r['podepsano']
    r['data'] = json.loads(r['data'] or '{}')
    r['priloha3'] = json.loads(r.get('priloha3') or '{}')
    return r


def nacti_seznam(druh: str | None, autor_id: int | None) -> list[dict]:
    """druh=None → všechny druhy (knihovna), 'ostatni' → i dokumenty ze šablon; autor_id=None → všech autorů, jinak jen vlastní."""
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        args = list(DRUHY if druh is None else DRUHY_OSTATNI if druh == 'ostatni' else [druh])
        sql = f'{_VYBER} WHERE druh IN ({", ".join(["%s"] * len(args))})'
        if autor_id is not None:
            sql += ' AND autor_id=%s'
            args.append(autor_id)
        cur.execute(sql + ' ORDER BY id DESC', args)
        return [_radek(r) for r in cur.fetchall()]
    finally:
        conn.close()


def nacti(pid: int) -> dict | None:
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'{_VYBER} WHERE id=%s', (pid,))
        r = cur.fetchone()
        return _radek(r) if r else None
    finally:
        conn.close()


def zaloz(druh: str, autor_id: int, autor: str, data: dict, smlouva_id=None) -> int:
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f'INSERT INTO {TABULKA} (druh, smlouva_id, autor_id, autor, data, vytvoreno) '
                    f'VALUES (%s, %s, %s, %s, %s, NOW())',
                    (druh, smlouva_id, autor_id, autor[:100], json.dumps(data, ensure_ascii=False)))
        pid = cur.lastrowid
        _zapis_historii(cur, pid, autor, [('Založeno', None, f'ze smlouvy č. {smlouva_id}' if smlouva_id else None)])
        conn.commit()
        return pid
    finally:
        conn.close()


def _zapis_historii(cur, pid: int, kdo: str, zaznamy: list[tuple]) -> None:
    for pole, stara, nova in zaznamy:
        cur.execute(f'INSERT INTO {TABULKA_HISTORIE} (pripad_id, kdo, pole, stara_hodnota, nova_hodnota) '
                    f'VALUES (%s, %s, %s, %s, %s)', (pid, kdo[:100], pole, stara, nova))


def prilohy_text(prilohy: list | None) -> str:
    """Další přílohy smlouvy jako text do historie – jen vyplněná pole."""
    return '\n'.join(PRILOHY[x['typ']] + ': ' + '; '.join(
        f'{popis} = {x["data"][k]}' for k, popis, _ in POLE_PRILOH[x['typ']] if x['data'].get(k)) for x in prilohy or [])


def _zmeny_pro_historii(p: dict, zmeny: dict) -> list[tuple]:
    """(pole, původní, nová) — jen to, co se opravdu mění."""
    popisky = ({k: popis for _, k, popis, _ in POLE_FORMULARE} if p['druh'] == 'formular'
               else {k: popis for k, popis, _ in POLE_SMLOUVY[p['druh']]} | {'prilohy': 'Další přílohy'})
    vysledek = []
    if 'data' in zmeny:
        stara, nova = (d | {'prilohy': prilohy_text(d.get('prilohy'))} for d in (p['data'], zmeny['data']))
        for k in dict.fromkeys([*popisky, *stara, *nova]):
            if (stara.get(k) or '') != (nova.get(k) or ''):
                vysledek.append((popisky.get(k, k), stara.get(k) or None, nova.get(k) or None))
    if zmeny.get('navrh_nazev') and zmeny['navrh_nazev'] != p.get('navrh_nazev'):
        vysledek.append(('Návrh smlouvy (PDF)', p.get('navrh_nazev'), zmeny['navrh_nazev']))
    if zmeny.get('podepsano_nazev') and zmeny['podepsano_nazev'] != p['podepsano_nazev']:
        vysledek.append(('Podepsaná smlouva', p['podepsano_nazev'], zmeny['podepsano_nazev']))
    if zmeny.get('vraceni_duvod'):
        vysledek.append(('Důvod vrácení', None, zmeny['vraceni_duvod']))
    if zmeny.get('stav', p['stav']) != p['stav']:
        vysledek.append(('Stav', _popis_stavu(p), _popis_stavu(p | {'stav': zmeny['stav']})))
    return vysledek


def uloz(pid: int, kdo: str, ocekavany_stav: str, pred_commit=None, **zmeny) -> None:
    """Změna jen pokud se stav mezitím nezměnil (jinak by se přepsalo cizí schválení);
    každá změna jde do historie. `pred_commit` běží se zamčeným řádkem; vrátí-li nepravdu,
    nezmění se nic (ani historie)."""
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT * FROM {TABULKA} WHERE id=%s FOR UPDATE', (pid,))
        puvodni = cur.fetchone()
        if not puvodni or puvodni['stav'] != ocekavany_stav:
            raise RuntimeError('záznam mezitím změnil někdo jiný – obnovte stránku')
        historie = _zmeny_pro_historii(_radek(puvodni), zmeny)
        if 'data' in zmeny:
            zmeny['data'] = json.dumps(zmeny['data'], ensure_ascii=False)
        sety = ', '.join(f'`{k}`=%s' for k in zmeny)
        cur.execute(f'UPDATE {TABULKA} SET {sety}, upraveno=NOW(), upravil=%s WHERE id=%s',
                    (*zmeny.values(), kdo[:100], pid))
        _zapis_historii(cur, pid, kdo, historie)
        if pred_commit and not pred_commit():
            conn.rollback()
            raise RuntimeError('akce se nepodařila, nic se nezměnilo')
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def uloz_prilohu3(pid: int, kdo: str, p3: dict) -> None:
    """Příloha č. 3 v jakémkoli stavu a bez schvalování; vlastní sloupec, takže ji uložení
    smlouvy nepřepíše. Změny jdou do historie."""
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT priloha3 FROM {TABULKA} WHERE id=%s FOR UPDATE', (pid,))
        r = cur.fetchone()
        if not r:
            raise RuntimeError('případ mezitím někdo smazal – obnovte stránku')
        stara = json.loads(r['priloha3'] or '{}')
        historie = [(f'Příloha č. 3 – {popis}', stara.get(k) or None, p3.get(k) or None)
                    for k, popis, _ in POLE_PRILOHY3 if (stara.get(k) or '') != (p3.get(k) or '')]
        if historie:
            cur.execute(f'UPDATE {TABULKA} SET priloha3=%s, upraveno=NOW(), upravil=%s WHERE id=%s',
                        (json.dumps(p3, ensure_ascii=False), kdo[:100], pid))
            _zapis_historii(cur, pid, kdo, historie)
        conn.commit()
    finally:
        conn.close()


def nacti_historii(pid: int) -> list[dict]:
    conn = _spojeni()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(f'SELECT * FROM {TABULKA_HISTORIE} WHERE pripad_id=%s ORDER BY id DESC LIMIT 300', (pid,))
        return cur.fetchall()
    finally:
        conn.close()


def smaz(pid: int) -> None:
    """Jen rozpracované / vrácené (ty nikdy nemají podepsaný soubor ani formulář)."""
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {TABULKA} WHERE id=%s AND stav IN ('rozpracovano', 'vraceno')", (pid,))
        if cur.rowcount == 0:
            raise RuntimeError('záznam mezitím změnil někdo jiný – obnovte stránku')
        cur.execute(f'DELETE FROM {TABULKA_HISTORIE} WHERE pripad_id=%s', (pid,))
        conn.commit()
    finally:
        conn.close()


def email_uzivatele(user_id: int) -> str | None:
    conn = _spojeni()
    try:
        cur = conn.cursor()
        cur.execute('SELECT email FROM user WHERE iduser=%s AND is_active=1', (user_id,))
        r = cur.fetchone()
        return r[0] if r and r[0] else None
    finally:
        conn.close()


def _posli(prijemci, predmet, text, prilohy=None) -> tuple[list, list]:
    """Vrací (odesláno, neodesláno) — seznamy adres."""
    ok, chyba = [], []
    for e in sorted({x for x in prijemci if x}):
        (ok if intranet_emaily.odesli_upozorneni_email(e, predmet, text, prilohy) else chyba).append(e)
    return ok, chyba


# ─── UI ────────────────────────────────────────────────────────────────────────

def _pole(popis: str, hodnota: str, napoveda: str = '', jen_cist: bool = False, radky: bool = False):
    vstup = (ui.textarea if radky else ui.input)(popis, value=hodnota).props('outlined dense hide-hint hide-bottom-space')   # nápověda jen u pole s kurzorem
    if napoveda:
        vstup.props['hint'] = napoveda   # ne přes .props('…'): nápověda obsahuje uvozovky
    if jen_cist:
        vstup.props['readonly'] = True
    return vstup


def _hodnota(vstup) -> str:
    """Text pole bez okrajových mezer; tabulátor na začátku nechává = prázdná první buňka řádku z Excelu."""
    return (vstup.value or '').strip(' \r\n')


def _napoj_na_nahled(vstup, klic: str, hodnota=None, zastupny: str = '', oblast: str = ''):
    """Klik do pole zvýrazní jeho místo v náhledu a najede na něj (jen uvnitř rámečku —
    scrollIntoView by posouval i stránku); s `hodnota` se psaní hned propisuje do náhledu.
    Bez `oblast` (CSS výběr) platí pro všechny náhledy stránky: hlavička smlouvy je i v přílohách."""
    vyber = json.dumps(f'{oblast} .dod-pole[data-k="{klic}"]')
    vstup.classes(f'dod-in-{klic}')
    vstup.on('focus', js_handler=(
        '() => { document.querySelectorAll(".dod-pole.aktivni").forEach(e => e.classList.remove("aktivni"));'
        f' const s = document.querySelectorAll({vyber}); s.forEach(e => e.classList.add("aktivni"));'
        ' const box = s.length && s[0].closest(".dod-nahled-box");'
        ' if (box) box.scrollTo({top: s[0].getBoundingClientRect().top - box.getBoundingClientRect().top'
        ' + box.scrollTop - box.clientHeight / 3, behavior: "smooth"}); }'))
    if hodnota:
        def _propis(_e):
            v = hodnota()
            ui.run_javascript(f'document.querySelectorAll({vyber}).forEach(e => {{'
                              f'e.textContent = {json.dumps(v or zastupny)};'
                              f'e.classList.toggle("prazdne", {json.dumps(not v)});}})')
        vstup.on_value_change(_propis)


def _s_nahledem(vykresli_pole, vyrob_nahled, poznamka: str, pod_poli=None):
    """Pole vlevo, náhled dokumentu vpravo; klik na pole v náhledu skočí do vstupu. Vrací prvek náhledu.
    `pod_poli` = další obsah levého sloupce pod poznámkou (příloha č. 3)."""
    with ui.element('div').classes('w-full grid grid-cols-1 lg:grid-cols-2 gap-6 items-start'):
        with ui.column().classes('w-full gap-1'):
            vykresli_pole()
            ui.label(poznamka).classes('text-sm text-gray-500 mt-2')
            if pod_poli:
                pod_poli()
        try:
            obsah = vyrob_nahled()
        except Exception as exc:             # chybějící / vadná šablona nesmí shodit celý formulář
            ui.label(f'Náhled nejde zobrazit: {exc}').classes('text-red-600')
            return
        return ui.html(obsah, sanitize=False) \
            .classes('dod-nahled-box w-full overflow-auto bg-white border rounded-lg p-6 lg:sticky lg:top-4') \
            .style('max-height: 80vh') \
            .on('click', js_handler=(
                '(e) => { const s = e.target.closest(".dod-pole")'
                ' || e.target.closest("td")?.querySelector(".dod-pole");'
                ' if (!s) return;'
                ' const k = ".dod-in-" + s.dataset.k.replace(/^sortiment_.*/, "sortiment_0_0") + " :is(input, textarea)";'
                ' (s.closest(".dod-oblast")?.querySelector(k) || document.querySelector(k))?.focus(); }'))


def _popis_stavu(p: dict) -> str:
    if p['druh'] == 'formular' and p['stav'] == 'schvaleno':
        return 'Odesláno k nastavení'
    return STAVY[p['stav']]


def stav_podpisu(p: dict) -> str:
    if p['druh'] == 'formular':
        return 'Formulář se smlouvou' if p['podepsano'] else 'Formulář bez smlouvy'
    if p['stav'] != 'schvaleno':
        return ''
    return 'Smlouva je kompletní' if p['podepsano'] else 'Chybí podepsaná smlouva'


def _hledatelne(*hodnoty) -> str:
    """Malá písmena bez diakritiky: „cerna" najde „Černá"."""
    s = ' '.join(str(h) for h in hodnoty if h).lower()
    return ''.join(c for c in unicodedata.normalize('NFKD', s) if not unicodedata.combining(c))


def vyfiltruj(zaznamy: list[dict], f: dict) -> list[dict]:
    """Filtry seznamu: hledat (všechna slova ve všech údajích případu), druh, stav, nákupčí,
    podpis (seznamy povolených hodnot) a založeno od–do (RRRR-MM-DD)."""
    slova = _hledatelne(f.get('hledat')).split()
    vysledek = []
    for p in zaznamy:
        den = p['vytvoreno'].strftime('%Y-%m-%d')
        if ((f.get('druh') and p['druh'] not in f['druh'])
                or (f.get('stav') and _popis_stavu(p) not in f['stav'])
                or (f.get('autor') and p['autor'] not in f['autor'])
                or (f.get('podpis') and stav_podpisu(p) not in f['podpis'])
                or (f.get('od') and den < f['od']) or (f.get('do') and den > f['do'])):
            continue
        if slova:
            text = _hledatelne(p['id'], DRUHY[p['druh']], p['autor'], p['upravil'], _popis_stavu(p),
                               stav_podpisu(p), p['vraceni_duvod'], p['podepsano_nazev'], p.get('navrh_nazev'),
                               *p['data'].values())
            if not all(s in text for s in slova):
                continue
        vysledek.append(p)
    return vysledek


def _nazev(p: dict) -> str:
    return f'{DRUHY[p["druh"]]} č. {p["id"]} – {p["data"].get("firma") or "bez názvu"}'


def _dialog_historie(pid: int, nazev: str):
    """Stejně jako historie změn v modulu NOS (oko u řádku)."""
    try:
        zaznamy = nacti_historii(pid)
    except Exception as exc:
        ui.notify(f'Historii nejde načíst: {exc}', type='negative')
        return
    with ui.dialog() as d, ui.card().classes('w-[56rem] max-w-full'):
        ui.label('Historie změn').classes('text-lg font-bold')
        ui.label(nazev).classes('text-gray-500 -mt-2')
        if not zaznamy:
            ui.label('Zatím žádná změna.').classes('text-gray-400 py-6')
        else:
            ui.table(
                columns=[{'name': k, 'label': p, 'field': k, 'align': 'left',
                          'style': 'white-space:nowrap' if k == 'kdy' else ''} for k, p in (
                    ('kdy', 'Kdy'), ('kdo', 'Kdo'), ('pole', 'Pole'), ('stara', 'Původní'), ('nova', 'Nová'))],
                rows=[{'id': z['id'], 'kdy': z['kdy'].strftime('%d.%m.%Y %H:%M'), 'kdo': z['kdo'],
                       'pole': z['pole'], 'stara': z['stara_hodnota'] or '—', 'nova': z['nova_hodnota'] or '—'}
                      for z in zaznamy],
                row_key='id', pagination=20).classes('w-full').props('dense flat wrap-cells')
        with ui.row().classes('w-full justify-end'):
            ui.button('Zavřít', on_click=d.close).props('flat')
    d.open()


def vykresli(user_id: int, user_name: str, vsechna_prava: list):
    if not ma_pristup(vsechna_prava):
        ui.label('K modulu Nový dodavatel nemáte přístup.').classes('text-gray-400 text-lg')
        return
    import intranet_bonusy_ao as ao   # dlaždice a hlavička ve stylu ostatních modulů
    try:
        inicializace_db()
    except Exception as exc:
        ui.label(f'Modul nejde načíst: {exc}').classes('text-red-600')
        return
    spravce = je_spravce(vsechna_prava)
    nakupci = spravce or PRAVO_NAKUPCI in vsechna_prava
    podpisy = spravce or PRAVO_PODPISY in vsechna_prava      # nahrává podepsané verze i k cizím smlouvám
    vidi_vse = podpisy or PRAVO_CTENAR in vsechna_prava
    k_sekce, k_detail = f'dodavatel_sekce_{user_id}', f'dodavatel_detail_{user_id}'

    def _jdi(sekce=None, detail=None):
        app.storage.user[k_sekce] = 'ostatni' if sekce in DOKUMENTY else sekce
        app.storage.user[k_detail] = detail
        _panel.refresh()

    def _log(text):
        intranet_logger.log_activity(user_name, 'Nový dodavatel', text)

    @ui.refreshable
    def _panel():
        sekce, detail = app.storage.user.get(k_sekce), app.storage.user.get(k_detail)
        if sekce not in DRUHY and not (sekce == KNIHOVNA and vidi_vse):
            ui.label('Nový dodavatel').classes('text-3xl font-bold text-gray-800 mb-6')
            with ui.row().classes('w-full gap-8 flex-wrap pt-4'):
                for d, (ikona, nazev) in DLAZDICE.items():
                    ao._dlazdice(ikona, nazev, lambda d=d: _jdi(d))
                if vidi_vse:      # knihovna = všechny případy → ne pro nákupčí
                    ao._dlazdice('📚', 'Knihovna smluv', lambda: _jdi(KNIHOVNA))
            return
        if detail:
            p = nacti(detail)
            if p and (vidi_vse or p['autor_id'] == user_id):
                _detail(p, knihovna=sekce == KNIHOVNA)
                return
        _seznam(sekce)

    # ── seznam ──
    def _seznam(sekce):
        knihovna = sekce == KNIHOVNA
        s_druhem = knihovna or sekce == 'ostatni'      # seznam s víc druhy smluv
        ao._hlavicka('Knihovna smluv' if knihovna else DLAZDICE[sekce][1] if s_druhem else DRUHY[sekce],
                     lambda: _jdi(), 'Zpět na Nový dodavatel')
        try:
            zaznamy = nacti_seznam(None if knihovna else sekce, None if knihovna or vidi_vse else user_id)
        except Exception as exc:
            ui.label(f'Seznam nejde načíst: {exc}').classes('text-red-600')
            return
        if knihovna:
            ui.label('Všechny smlouvy a formuláře dodavatelů – jen ke čtení.').classes('text-gray-600 mb-3')
        elif nakupci and sekce == 'ostatni':
            ui.label('Co chcete založit?').classes('text-lg font-bold text-gray-700')
            with ui.element('div').classes('w-full grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2 mb-4'):
                for d in DRUHY_OSTATNI:
                    ui.button(NAZVY[d], icon='upload_file' if d == 'ostatni' else 'description',
                              on_click=lambda d=d: _novy(d)).props('no-caps outline align=left').classes('w-full')
            ui.label('Založené smlouvy').classes('text-lg font-bold text-gray-700')
        elif nakupci:
            ui.button('Nový formulář' if sekce == 'formular' else 'Nová smlouva', icon='add',
                      on_click=lambda: _novy(sekce)).props('no-caps').classes('mb-3')

        k_filtr = f'dodavatel_filtr_{user_id}_{sekce}'   # filtry vydrží i návrat z detailu
        f = dict(app.storage.user.get(k_filtr) or {})

        def _radky(vyber):
            return [{'id': p['id'], 'druh': NAZVY[p['druh']], 'firma': p['data'].get('firma', ''),
                     'autor': p['autor'], 'stav': _popis_stavu(p), 'barva': STAV_BARVA[p['stav']],
                     'podepsano': bool(p['podepsano']), 'podpis': stav_podpisu(p),
                     'vytvoreno': p['vytvoreno'].strftime('%d.%m.%Y'),
                     'upraveno': (p['upraveno'] or p['vytvoreno']).strftime('%d.%m.%Y %H:%M')} for p in vyber]

        def _filtruj(klic, hodnota):
            f[klic] = hodnota
            app.storage.user[k_filtr] = dict(f)
            vyber = vyfiltruj(zaznamy, f)
            t.update_rows(_radky(vyber))
            pocet.set_text(f'Zobrazeno {len(vyber)} z {len(zaznamy)}')

        def _vyber(klic, popis, moznosti):
            f[klic] = [v for v in f.get(klic) or [] if v in moznosti]   # uložená hodnota, která už v seznamu není
            ui.select(moznosti, multiple=True, label=popis, value=f[klic],
                      on_change=lambda e: _filtruj(klic, e.value)) \
                .props('outlined dense clearable use-chips').classes('min-w-40')

        with ui.row().classes('w-full items-center gap-2 mb-2 flex-wrap'):
            ui.input(placeholder='Hledat – dodavatel, IČO, jméno, cokoli…', value=f.get('hledat') or '',
                     on_change=lambda e: _filtruj('hledat', e.value)) \
                .props('outlined dense clearable debounce=300').classes('w-72')
            if s_druhem:
                _vyber('druh', 'Druh', {d: NAZVY[d] for d in (NAZVY if knihovna else DRUHY_OSTATNI)})
            _vyber('stav', 'Stav', list(dict.fromkeys(_popis_stavu({'druh': d, 'stav': st}) for st in STAVY
                                                      for d in (DRUHY if knihovna else [sekce]))))
            _vyber('autor', 'Nákupčí', sorted({p['autor'] for p in zaznamy}))
            _vyber('podpis', 'Podepsaná smlouva',
                   ['Smlouva je kompletní', 'Chybí podepsaná smlouva'] * (sekce != 'formular')
                   + ['Formulář se smlouvou', 'Formulář bez smlouvy'] * (knihovna or sekce == 'formular'))
            for klic, popis in (('od', 'Založeno od'), ('do', 'Založeno do')):
                ui.input(popis, value=f.get(klic) or '', on_change=lambda e, klic=klic: _filtruj(klic, e.value)) \
                    .props('outlined dense clearable stack-label type=date').classes('w-40')
            ui.button('Zrušit filtry', icon='filter_alt_off',
                      on_click=lambda: (app.storage.user.pop(k_filtr, None), _panel.refresh())) \
                .props('flat no-caps dense')
            pocet = ui.label().classes('text-gray-500 ml-auto')

        vyber = vyfiltruj(zaznamy, f)
        pocet.set_text(f'Zobrazeno {len(vyber)} z {len(zaznamy)}')
        sloupce = [{'name': 'id', 'label': 'Č.', 'field': 'id', 'align': 'left', 'sortable': True}]
        if s_druhem:
            sloupce.append({'name': 'druh', 'label': 'Druh', 'field': 'druh', 'align': 'left', 'sortable': True})
        sloupce += [{'name': 'firma', 'label': 'Dodavatel', 'field': 'firma', 'align': 'left', 'sortable': True},
                    {'name': 'autor', 'label': 'Nákupčí', 'field': 'autor', 'align': 'left', 'sortable': True},
                    {'name': 'stav', 'label': 'Stav', 'field': 'stav', 'align': 'left', 'sortable': True}]
        sloupce += [{'name': 'podpis', 'label': 'Podepsaná smlouva', 'field': 'podpis', 'align': 'left'},
                    {'name': 'vytvoreno', 'label': 'Založeno', 'field': 'vytvoreno', 'align': 'left'},
                    {'name': 'upraveno', 'label': 'Změněno', 'field': 'upraveno', 'align': 'left'},
                    {'name': 'otevrit', 'label': '', 'field': 'id'}]
        t = ui.table(columns=sloupce, rows=_radky(vyber), row_key='id', pagination=25) \
            .classes('w-full cursor-pointer').props('flat bordered no-data-label="Žádné záznamy"')
        t.add_slot('body-cell-stav', '<q-td :props="props"><q-badge rounded class="px-2 py-1" '
                   ':color="props.row.barva" :label="props.value" /></q-td>')
        t.add_slot('body-cell-podpis', '<q-td :props="props"><q-badge v-if="props.value" rounded class="px-2 py-1" '
                   ':color="props.row.podepsano ? \'green\' : \'red\'" :label="props.value" /></q-td>')
        t.add_slot('body-cell-otevrit', '<q-td :props="props" auto-width><q-btn flat round dense icon="visibility" '
                   'color="grey-7" @click.stop="$parent.$emit(\'historie\', props.row)">'
                   '<q-tooltip>Historie změn</q-tooltip></q-btn></q-td>')
        t.on('historie', lambda e: _dialog_historie(
            e.args['id'], f'{e.args["druh"]} č. {e.args["id"]} – {e.args["firma"] or "bez názvu"}'))
        t.on('rowClick', lambda e: _jdi(sekce, e.args[1]['id']))

    async def _novy(druh):
        if druh != 'formular':
            pid = zaloz(druh, user_id, user_name, dict(VYCHOZI.get(druh, {})))
            _log(f'Nová smlouva ({druh}) č. {pid}')
            _jdi(druh, pid)
            return
        # Formulář: první krok = výběr vlastní schválené smlouvy; podepsaná se může nahrát později.
        pouzite = {f['smlouva_id'] for f in nacti_seznam('formular', None)}
        smlouvy = [s for d in ('jednoducha', 'zakladni', 'ostatni') for s in nacti_seznam(d, user_id)
                   if s['stav'] == 'schvaleno' and s['id'] not in pouzite]
        if not smlouvy:
            ui.notify('Nemáte žádnou schválenou smlouvu, ke které ještě není formulář.',
                      type='warning')
            return
        with ui.dialog() as dlg, ui.card().classes('w-[36rem]'):
            ui.label('Vyberte smlouvu, které se formulář týká').classes('text-lg font-bold')
            sel = ui.select({s['id']: _nazev(s) for s in smlouvy}, label='Smlouva (pište pro hledání)',
                            with_input=True).classes('w-full')
            with ui.row().classes('w-full justify-end'):
                ui.button('Zrušit', on_click=lambda: dlg.submit(None)).props('flat no-caps')
                ui.button('Pokračovat', on_click=lambda: dlg.submit(sel.value)).props('no-caps')
        sid = await dlg
        if not sid:
            return
        s = next(x for x in smlouvy if x['id'] == sid)
        data = prevzate_ze_smlouvy(s['druh'], s['data'], s['priloha3']) | {'nakupci': user_name}
        pid = zaloz('formular', user_id, user_name, data, smlouva_id=sid)
        _log(f'Nový formulář dodavatele č. {pid} ke smlouvě č. {sid}')
        _jdi('formular', pid)

    # ── detail ──
    def _detail(p, knihovna=False):
        druh = p['druh']
        ao._hlavicka(_nazev(p), lambda: _jdi(KNIHOVNA if knihovna else druh), 'Zpět na seznam')
        lze = not knihovna and muze_upravit(p, user_id, spravce)
        muze_p3 = not knihovna and (spravce or p['autor_id'] == user_id)   # příloha č. 3 i po schválení
        with ui.row().classes('items-center gap-3 mb-2'):
            ui.badge(_popis_stavu(p), color=STAV_BARVA[p['stav']]).classes('text-base px-3 py-1')
            ui.label(f'Nákupčí: {p["autor"]}').classes('text-gray-600')
            if knihovna:
                ui.label('Knihovna smluv – jen ke čtení').classes('text-gray-500 italic')
            if stav_podpisu(p):
                ui.badge(stav_podpisu(p), color='green' if p['podepsano'] else 'red').classes('text-base px-3 py-1')
        if p['stav'] == 'vraceno' and p['vraceni_duvod']:
            ui.label(f'Vráceno k opravě: {p["vraceni_duvod"]}') \
                .classes('w-full p-3 rounded bg-red-50 text-red-800 mb-2')

        vstupy = {}
        if druh == 'formular':
            smlouva = nacti(p['smlouva_id']) if p['smlouva_id'] else None
            prevzate = prevzate_ze_smlouvy(smlouva['druh'], smlouva['data'], smlouva['priloha3']) \
                if smlouva else {}

            def _pole_formulare():
                if prevzate:   # jednou nahoře, ne rozházené mezi poli k vyplnění
                    with ui.element('div').classes('w-full rounded-lg border border-blue-200 bg-blue-50 p-3'):
                        with ui.row().classes('w-full items-center gap-2 mb-1'):
                            ui.label(f'Převzato ze smlouvy: {_nazev(smlouva)}') \
                                .classes('font-semibold text-blue-900 mr-auto')
                            ui.button('Náhled na smlouvu', icon='visibility',
                                      on_click=lambda: _nahled_smlouvy(smlouva)).props('no-caps dense flat')
                            ui.button('Náhled na přílohu č. 3', icon='contact_mail',
                                      on_click=lambda: _nahled_prilohy3(smlouva)).props('no-caps dense flat')
                        if smlouva['data'].get('prilohy'):
                            with ui.row().classes('w-full items-center gap-2 mb-1'):
                                ui.label('Další přílohy:').classes('text-gray-600')
                                for pr in smlouva['data']['prilohy']:
                                    ui.button(PRILOHY[pr['typ']], icon='visibility', on_click=lambda pr=pr:
                                              _nahled_dokumentu(pr, smlouva['data'])).props('no-caps dense flat')
                        with ui.element('div').classes(
                                'grid grid-cols-[auto_1fr] xl:grid-cols-[auto_1fr_auto_1fr] gap-x-3 text-sm'):
                            for _, k, popis, _ in POLE_FORMULARE:
                                if k in prevzate:
                                    ui.label(popis).classes('text-gray-600')
                                    ui.label(prevzate[k] or '—').classes('font-medium text-gray-900')
                sekce = None
                for s, k, popis, napoveda in POLE_FORMULARE:
                    if k in prevzate:
                        continue
                    kontakt = s == 'Kontaktní osoby'     # řádek na osobu: e-mail, jméno, telefon
                    if s != sekce:
                        sekce = s
                        ui.label(s).classes('text-lg font-bold text-gray-700 mt-4')
                        if kontakt:
                            ui.label(f'{napoveda[0].upper()}{napoveda[1:]}.').classes('text-sm text-gray-500')
                        mrizka = ui.element('div').classes(
                            'w-full grid gap-x-4 gap-y-2 ' + ('grid-cols-3' if kontakt else 'grid-cols-1 xl:grid-cols-2'))
                    if kontakt:
                        osoba, _, popis = popis.partition(' – ')
                        napoveda = ''
                        if k.endswith('_email'):
                            with mrizka:
                                ui.label(osoba).classes('col-span-3 text-sm font-semibold text-gray-600 mt-2')
                    with mrizka:
                        vstupy[k] = _pole(popis, p['data'].get(k, ''), napoveda, not lze)
                        _napoj_na_nahled(vstupy[k], k, lambda k=k: (vstupy[k].value or '').strip(), ZASTUPNY_XLS)

            _s_nahledem(_pole_formulare, lambda: nahled_formulare_html(p['data'] | prevzate, prevzate),
                        'Vpravo je formulář tak, jak vypadá v Excelu: žlutě jsou vyplňovaná pole, modře '
                        'údaje převzaté ze smlouvy. Prázdné modré buňky se nevyplňují.')
        elif druh == 'ostatni':   # mimořádná smlouva: bez šablony a náhledu, smlouva jde jako PDF
            with ui.column().classes('w-full max-w-5xl gap-1'):
                ui.label('Dodavatel').classes('text-lg font-bold text-gray-700 mt-4')
                with ui.element('div').classes('w-full grid grid-cols-1 lg:grid-cols-2 gap-x-4 gap-y-2'):
                    for k, popis, napoveda in _STRANA:
                        vstupy[k] = _pole(popis, p['data'].get(k, ''), napoveda, not lze)
                ui.label('Důvod smlouvy').classes('text-lg font-bold text-gray-700 mt-4')
                vstupy['duvod'] = ui.textarea(placeholder='Proč je potřeba mimořádná smlouva',
                                              value=p['data'].get('duvod', '')).props('outlined autogrow') \
                    .classes('w-full')
                if not lze:
                    vstupy['duvod'].props['readonly'] = True
                _priloha3_sekce(p, muze_p3, vstupy.get('firma'))
        else:
            popisy = popisy_nahledu(druh)

            def _hodnoty():
                return {k: _hodnota(x) for k, x in vstupy.items()}

            def _pole_smlouvy():
                sekce = None
                for pole in POLE_SMLOUVY[druh]:
                    s = 'Prodávající' if pole in _STRANA else 'Podpis za prodávajícího' if pole in _PODPIS \
                        else 'Údaje dokumentu' if druh in DOKUMENTY else 'Obchodní podmínky'
                    if s != sekce:
                        sekce = s
                        ui.label(s).classes('text-lg font-bold text-gray-700 mt-4')
                        sloupce = '2xl:grid-cols-2' if pole not in _STRANA + _PODPIS else 'xl:grid-cols-2'   # dlouhé popisky
                        mrizka = ui.element('div').classes(f'w-full grid grid-cols-1 {sloupce} gap-x-4 gap-y-2')
                    k, popis, napoveda = pole
                    klic = klic_nahledu(druh, k)
                    with mrizka:
                        vstupy[k] = _pole(popis, p['data'].get(k, ''), napoveda, not lze, k == 'sortiment')
                    if k == 'sortiment':      # tabulka: mění se i počet řádků → náhled se překreslí celý (níže)
                        vstupy[k].props('debounce=400').classes('col-span-full')
                        _napoj_na_nahled(vstupy[k], 'sortiment_0_0')
                        continue
                    # i složená pole, která má jen hlavička příloh („vedeném u Krajského soudu")
                    for kl in [o for o, (_, _, z) in _ODVOZENE.items() if k in z and o != klic] + [klic]:
                        _napoj_na_nahled(vstupy[k], kl, lambda kl=kl: hodnota_nahledu(kl, _hodnoty()),
                                         f'[{popisy[kl]}]')

            nahled = _s_nahledem(_pole_smlouvy, lambda: nahled_html(druh, p['data']),
                                 'Žlutě jsou ve smlouvě vyznačena vyplňovaná pole. Místo a data podpisu '
                                 '(šedé tečky) se doplní ručně při podpisu.',
                                 lambda: _priloha3_sekce(p, muze_p3, vstupy.get('firma')))
            if nahled and 'sortiment' in vstupy:
                vstupy['sortiment'].on_value_change(lambda _e: nahled.set_content(nahled_html(druh, _hodnoty())))

        def _data():
            d = dict(p['data'])
            d.update({k: _hodnota(v) for k, v in vstupy.items()})
            if druh == 'formular' and smlouva:
                d.update(prevzate)
            return d

        if druh == 'zakladni' or p['data'].get('prilohy'):      # u ostatních jen dokumenty přidané dřív, než dostaly vlastní druh
            _prilohy_sekce(p, lze, _data)
        if druh == 'ostatni':
            _soubor(p, 'navrh', 'Návrh smlouvy (PDF)', PRIPONY_PDF, lze, 'Návrh smlouvy uložen.', _data)

        async def _akce(text, oznameni=None, **zmeny):
            try:
                await asyncio.to_thread(uloz, p['id'], user_name, p['stav'], **zmeny)
            except Exception as exc:
                ui.notify(f'Neuloženo: {exc}', type='negative')
                return False
            _log(f'{text}: {_nazev(p)}')
            if oznameni:
                ok, chyba = await asyncio.to_thread(_posli, *oznameni)
                if chyba or not ok:
                    ui.notify('Uloženo, ale e-mail neodešel: ' + (', '.join(chyba) or 'není komu poslat'),
                              type='warning')
            ui.notify(text, type='positive')
            _panel.refresh()
            return True

        odkaz = f'{DRUHY[druh]} č. {p["id"]} ({p["data"].get("firma", "")})'
        with ui.row().classes('w-full gap-2 mt-6 flex-wrap'):
            if lze:
                ui.button('Uložit', icon='save',
                          on_click=lambda: _akce('Uloženo', data=_data())).props('no-caps')
            if lze and p['stav'] in ('rozpracovano', 'vraceno') and p['autor_id'] == user_id:
                async def _ke_schvaleni():
                    if druh == 'ostatni' and not p['navrh'] and not p['data'].get('prilohy'):
                        ui.notify('Nejdřív nahrajte návrh smlouvy (PDF).', type='warning')
                        return
                    spravci = await asyncio.to_thread(intranet_data.ziskej_emaily_s_pravem, PRAVO_SPRAVCE)
                    await _akce('Odesláno ke schválení', (
                        spravci, f'Ke schválení: {odkaz}',
                        f'Ke schválení: {odkaz}\nOdeslal(a): {user_name}\n\nNajdete v intranetu v modulu Nový dodavatel.'),
                        data=_data(), stav='ke_schvaleni', vraceni_duvod=None)
                ui.button('Odeslat ke schválení', icon='send', on_click=_ke_schvaleni).props('no-caps color=orange')
            if spravce and not knihovna and p['stav'] == 'ke_schvaleni':
                async def _vrat():
                    with ui.dialog() as dlg, ui.card().classes('w-[32rem]'):
                        ui.label('Vrátit k opravě').classes('text-lg font-bold')
                        duvod = ui.textarea('Co opravit').classes('w-full')
                        with ui.row().classes('w-full justify-end'):
                            ui.button('Zrušit', on_click=lambda: dlg.submit(None)).props('flat no-caps')
                            ui.button('Vrátit', on_click=lambda: dlg.submit(duvod.value.strip())
                                      if (duvod.value or '').strip()
                                      else ui.notify('Napište, co opravit.', type='warning')
                                      ).props('no-caps color=red')
                    d = await dlg
                    if d is None:
                        return
                    email = await asyncio.to_thread(email_uzivatele, p['autor_id'])
                    await _akce('Vráceno k opravě', (
                        [email], f'Vráceno k opravě: {odkaz}', f'Vráceno k opravě: {odkaz}\nVrátil(a): {user_name}\n\nCo opravit:\n{d}'),
                        data=_data(), stav='vraceno', vraceni_duvod=d[:2000])
                ui.button('Vrátit k opravě', icon='undo', on_click=_vrat).props('no-caps color=red')
                if druh != 'formular':
                    async def _schval():
                        email = await asyncio.to_thread(email_uzivatele, p['autor_id'])
                        await _akce('Schváleno', (
                            [email], f'Schváleno: {odkaz}',
                            f'Schváleno: {odkaz}\nSchválil(a): {user_name}\n\nSmlouvu si stáhněte, '
                            f'nechte podepsat a podepsanou nahrajte zpět do intranetu.'),
                            data=_data(), stav='schvaleno')
                    ui.button('Schválit', icon='check', on_click=_schval).props('no-caps color=green')
                else:
                    ui.button('Schválit a odeslat k nastavení', icon='forward_to_inbox',
                              on_click=lambda: _k_nastaveni(p, _data)).props('no-caps color=green')
            if druh in MAPA_WORD and (p['stav'] == 'schvaleno' or spravce):
                ui.button('Stáhnout Word', icon='description',
                          on_click=lambda: _stahni(p, _data(), 'docx')).props('no-caps outline')
                ui.button('Stáhnout PDF', icon='picture_as_pdf',
                          on_click=lambda: _stahni(p, _data(), 'pdf')).props('no-caps outline')
                if druh == 'zakladni':
                    async def _vse():
                        btn_vse.props('loading')     # každá příloha se převádí zvlášť, trvá to
                        try:
                            await _stahni(p, _data(), 'zip')
                        finally:
                            btn_vse.props(remove='loading')

                    btn_vse = ui.button('Stáhnout vše včetně příloh (ZIP)', icon='folder_zip',
                                        on_click=_vse).props('no-caps outline')
            if druh == 'formular':
                ui.button('Stáhnout formulář (Excel)', icon='table_view', on_click=lambda: ui.download.content(
                    formular_xlsx(_data()), f'formular_dodavatel_{p["id"]}.xlsx')).props('no-caps outline')
            if not knihovna and p['stav'] in ('rozpracovano', 'vraceno') and (spravce or p['autor_id'] == user_id):
                ui.button('Smazat', icon='delete', on_click=lambda: _smaz(p)).props('no-caps flat color=red')

        if druh != 'formular' and p['stav'] == 'schvaleno':
            _soubor(p, 'podepsano', 'Podepsaná smlouva', PRIPONY_PDF if druh == 'ostatni' else PRIPONY_PODPIS,
                    not knihovna and (podpisy or p['autor_id'] == user_id),
                    'Podepsaná smlouva uložena – smlouva je kompletní.', po_prvnim=_dopln_smlouvu)

    async def _stahni(p, data, typ):
        jmeno = re.sub(r'[^\w.-]+', '_', f'smlouva_{p["druh"]}_{p["id"]}_{(data.get("firma") or "")[:40]}'
                                         f'{"_vse" if typ == "zip" else ""}.{typ}')
        try:
            if typ == 'zip':
                obsah = await asyncio.to_thread(smlouva_vse_zip, p['druh'], data, p['priloha3'])
            else:
                obsah = await asyncio.to_thread(smlouva_docx if typ == 'docx' else smlouva_pdf, p['druh'], data)
        except Exception as exc:
            ui.notify(f'Export selhal: {exc}', type='negative')
            return
        ui.download.content(obsah, jmeno)

    async def _stahni_prilohu3(p, firma, typ, p3=None):
        p3 = p['priloha3'] if p3 is None else p3
        jmeno = re.sub(r'[^\w.-]+', '_', f'priloha3_{p["id"]}_{(firma or "")[:40]}.{typ}')
        try:
            obsah = await asyncio.to_thread(priloha3_docx if typ == 'docx' else priloha3_pdf, firma, p3)
        except Exception as exc:
            ui.notify(f'Export selhal: {exc}', type='negative')
            return
        ui.download.content(obsah, jmeno)

    def _stahni_ulozeny(p, sloupec):
        try:
            with open(os.path.join(PRILOHY_DIR, p[sloupec]), 'rb') as f:
                ui.download.content(f.read(), p[f'{sloupec}_nazev'] or p[sloupec])
        except OSError:
            ui.notify('Soubor na serveru chybí.', type='negative')

    def _nahled_smlouvy(s):
        """Náhled schválené smlouvy z formuláře (jen ke čtení)."""
        with ui.dialog() as dlg, ui.card().classes('w-[60rem] max-w-full'):
            with ui.row().classes('w-full items-center'):
                ui.label(_nazev(s)).classes('text-lg font-bold mr-auto')
                if s['podepsano']:
                    ui.button('Podepsaná smlouva', icon='download',
                              on_click=lambda: _stahni_ulozeny(s, 'podepsano')).props('no-caps flat')
                ui.button(icon='close', on_click=dlg.close).props('flat round dense')
            if s['druh'] in MAPA_WORD:
                try:
                    obsah = nahled_html(s['druh'], s['data'])
                except Exception as exc:
                    ui.label(f'Náhled nejde zobrazit: {exc}').classes('text-red-600')
                else:
                    ui.html(obsah, sanitize=False).classes('dod-nahled-box w-full overflow-auto bg-white border '
                                                           'rounded-lg p-6').style('max-height: 75vh')
            elif s['navrh']:      # mimořádná smlouva: vlastní PDF
                ui.button('Návrh smlouvy (PDF)', icon='download',
                          on_click=lambda: _stahni_ulozeny(s, 'navrh')).props('no-caps outline')
        dlg.open()

    def _nahled_prilohy3(s, firma=None, p3=None):
        """Náhled přílohy č. 3 se stažením; bez `firma`/`p3` ukazuje uložený stav smlouvy `s`."""
        firma = s['data'].get('firma', '') if firma is None else firma
        p3 = s['priloha3'] if p3 is None else p3
        with ui.dialog() as dlg, ui.card().classes('w-[48rem] max-w-full'):
            with ui.row().classes('w-full items-center'):
                ui.label(f'Příloha č. 3 – {_nazev(s)}').classes('text-lg font-bold mr-auto')
                if p3_vyplnena(p3):
                    ui.button('Word', icon='description',
                              on_click=lambda: _stahni_prilohu3(s, firma, 'docx', p3)).props('no-caps flat')
                    ui.button('PDF', icon='picture_as_pdf',
                              on_click=lambda: _stahni_prilohu3(s, firma, 'pdf', p3)).props('no-caps flat')
                ui.button(icon='close', on_click=dlg.close).props('flat round dense')
            if p3_vyplnena(p3):
                ui.html(priloha3_html(firma, p3), sanitize=False).classes('w-full border rounded-lg')
            else:
                ui.label('Ke smlouvě nebyla příloha č. 3 vyplněna.').classes('text-gray-600')
        dlg.open()

    def _priloha3_sekce(p, muze, firma_vstup=None):
        """Nepovinná příloha č. 3 jako další sekce pod poli smlouvy; ukládá se hned, bez schvalování
        a nezávisle na tlačítku Uložit smlouvy. Obchodní firmu přebírá živě z pole smlouvy `firma_vstup`."""
        def _firma():
            return ((firma_vstup.value if firma_vstup else None) or p['data'].get('firma') or '').strip()

        with ui.row().classes('w-full items-center gap-2 mt-4'):
            ui.label('Příloha č. 3 – kontaktní údaje prodávajícího').classes('text-lg font-bold text-gray-700')
            ui.badge('Vyplněna' if p3_vyplnena(p['priloha3']) else 'Nepovinná',
                     color='green' if p3_vyplnena(p['priloha3']) else 'grey')
        ui.label('Ukládá se zvlášť, bez schvalování; údaje se propíší do formuláře „Založit dodavatele". '
                 'Word i PDF přílohy jdou stáhnout i samostatně.').classes('text-sm text-gray-500')
        vstupy = {}
        with ui.element('div').classes('w-full grid grid-cols-1 xl:grid-cols-2 gap-x-4 gap-y-2'):
            firma_pole = _pole('Obchodní firma', _firma(), 'Přebírá se ze smlouvy – pole Obchodní firma '
                               'prodávajícího.', True).props('stack-label')
            firma_pole.props['placeholder'] = 'doplní se ze smlouvy (Obchodní firma prodávajícího)'
            for k, popis, napoveda in POLE_PRILOHY3:
                vstupy[k] = _pole(popis, p['priloha3'].get(k, ''), napoveda, not muze)
        if firma_vstup:
            firma_vstup.on_value_change(lambda _e: firma_pole.set_value(_firma()))

        def _p3():
            return {k: (v.value or '').strip() for k, v in vstupy.items()}

        async def _uloz():
            p3 = _p3()
            try:
                await asyncio.to_thread(uloz_prilohu3, p['id'], user_name, p3)
            except Exception as exc:
                ui.notify(f'Neuloženo: {exc}', type='negative')
                return
            _log(f'Příloha č. 3 uložena: {_nazev(p)}')
            ui.notify('Příloha č. 3 uložena.', type='positive')
            _panel.refresh()

        with ui.row().classes('w-full gap-2 mt-1'):
            if muze:
                ui.button('Uložit přílohu č. 3', icon='save', on_click=_uloz).props('no-caps outline')
            # vždy dostupné, s aktuálními hodnotami polí (i neuložené / prázdné – prázdný tiskopis pro dodavatele)
            ui.button('Náhled', icon='visibility',
                      on_click=lambda: _nahled_prilohy3(p, _firma(), _p3())).props('no-caps flat')
            ui.button('Stáhnout Word', icon='description',
                      on_click=lambda: _stahni_prilohu3(p, _firma(), 'docx', _p3())).props('no-caps flat')
            ui.button('Stáhnout PDF', icon='picture_as_pdf',
                      on_click=lambda: _stahni_prilohu3(p, _firma(), 'pdf', _p3())).props('no-caps flat')

    def _nahled_dokumentu(pr, data):
        with ui.dialog() as dlg, ui.card().classes('w-[60rem] max-w-full'):
            with ui.row().classes('w-full items-center no-wrap'):
                ui.label(PRILOHY[pr['typ']]).classes('text-lg font-bold mr-auto')
                ui.button(icon='close', on_click=dlg.close).props('flat round dense')
            try:
                obsah = nahled_html(pr['typ'], data | pr['data'])
            except Exception as exc:        # chybějící / vadná šablona
                ui.label(f'Náhled nejde zobrazit: {exc}').classes('text-red-600')
            else:
                ui.html(obsah, sanitize=False).classes('w-full overflow-auto bg-white border rounded-lg p-6') \
                    .style('max-height: 75vh')
        dlg.open()

    def _prilohy_sekce(p, muze, data_smlouvy):
        """Další přílohy základní smlouvy (tlačítko +). Mění přímo p['data']['prilohy'], takže se uloží
        a schválí s ostatními poli smlouvy; hlavičku a podpis přebírají z `data_smlouvy()`."""
        prilohy = p['data'].setdefault('prilohy', [])

        def _zmen(zmena):
            zmena()
            _karty.refresh()

        def _pole_prilohy(pr, oblast):
            typ = pr['typ']
            verze = {t: n for t, n in PRILOHY.items()      # jiná verze téhož dokumentu (název do čárky)
                     if n.split(',')[0] == PRILOHY[typ].split(',')[0]}
            if muze and len(verze) > 1:
                ui.select(verze, value=typ, label='Verze', on_change=lambda e: _zmen(
                    lambda: pr.update(typ=e.value))).props('outlined dense').classes('w-full')
            else:
                ui.label(PRILOHY[typ]).classes('font-bold')
            with ui.element('div').classes('w-full grid grid-cols-1 gap-x-4 gap-y-2 '
                                           + ('xl:grid-cols-3' if typ == 'priloha4' else 'xl:grid-cols-2')):
                for k, popis, napoveda in POLE_PRILOH[typ]:
                    vstup = _pole(popis, pr['data'].get(k, ''), napoveda, not muze, k == 'sortiment')
                    vstup.on_value_change(lambda e, k=k: pr['data'].update({k: _hodnota(e.sender)}))
                    if k == 'sortiment':
                        vstup.classes('col-span-full')
                        _napoj_na_nahled(vstup, 'sortiment_0_0', oblast=oblast)
                    else:
                        _napoj_na_nahled(vstup, k, lambda vstup=vstup: _hodnota(vstup), f'[{popis}]', oblast)

        def _tlacitka_prilohy(pr):
            with ui.row().classes('w-full gap-2'):
                ui.button('Náhled', icon='visibility',
                          on_click=lambda: _nahled_dokumentu(pr, data_smlouvy())).props('no-caps flat')
                if p['stav'] == 'schvaleno' or spravce:
                    for popis, ikona, fmt in (('Stáhnout Word', 'description', 'docx'),
                                              ('Stáhnout PDF', 'picture_as_pdf', 'pdf')):
                        ui.button(popis, icon=ikona, on_click=lambda fmt=fmt: _stahni(
                            p | {'druh': pr['typ']}, data_smlouvy() | pr['data'], fmt)).props('no-caps flat')
                if muze:
                    ui.button('Odebrat', icon='delete',
                              on_click=lambda: _zmen(lambda: prilohy.remove(pr))).props('no-caps flat color=red')

        @ui.refreshable
        def _karty():
            if not prilohy:
                ui.label('Zatím nic přidáno.').classes('text-gray-400')
            for pr in prilohy:
                with ui.card().classes('w-full dod-oblast') as karta:
                    _s_nahledem(lambda: _pole_prilohy(pr, f'#{karta.html_id}'),
                                lambda: nahled_html(pr['typ'], data_smlouvy() | pr['data']),
                                'Místo a data podpisu (šedé tečky) se doplní ručně při podpisu.',
                                lambda: _tlacitka_prilohy(pr))
            if muze and p['druh'] == 'zakladni':
                with ui.button('Přidat přílohu', icon='add').props('no-caps outline'), ui.menu():
                    for typ in NABIDKA:
                        ui.menu_item(PRILOHY[typ], on_click=lambda typ=typ: _zmen(
                            lambda: prilohy.append({'typ': typ, 'data': {}})))

        ui.label('Další přílohy smlouvy').classes('text-lg font-bold text-gray-700 mt-4')
        ui.label('Údaje prodávajícího a podpis se přebírají z polí nahoře. Ukládá se tlačítkem Uložit '
                 'a schvaluje se společně se smlouvou.').classes('text-sm text-gray-500')
        _karty()

    def _soubor(p, sloupec, nadpis, pripony, muze, hotovo, data_fn=None, po_prvnim=None):
        """Soubor případu ve sloupci `sloupec` (+ `{sloupec}_nazev`): návrh mimořádné smlouvy
        nebo podepsaná smlouva. S `data_fn` se při nahrání uloží i rozepsaná pole (refresh by je zahodil).
        `po_prvnim(p, obsah, ext)` se zavolá po prvním nahrání, při výměně souboru už ne."""
        with ui.card().classes('w-full max-w-2xl mt-6 p-4'):
            ui.label(nadpis).classes('text-lg font-bold')
            if p[sloupec]:
                def _stahni_soubor():
                    try:
                        with open(os.path.join(PRILOHY_DIR, p[sloupec]), 'rb') as f:
                            ui.download.content(f.read(), p[f'{sloupec}_nazev'] or p[sloupec])
                    except OSError:
                        ui.notify('Soubor na serveru chybí – nahrajte ho znovu.', type='negative')
                ui.button(p[f'{sloupec}_nazev'] or 'Stáhnout', icon='download',
                          on_click=_stahni_soubor).props('no-caps flat')
            elif not muze:
                ui.label('Zatím nenahráno.').classes('text-gray-400')
            if muze:
                popis = ', '.join(x[1:].upper() for x in pripony)

                async def _nahraj(e):
                    jmeno = e.file.name or ''
                    ext = os.path.splitext(jmeno)[1].lower()
                    if ext not in pripony:
                        ui.notify(f'Povolené soubory: {popis}.', type='warning')
                        return
                    obsah = await e.file.read()
                    if len(obsah) > MAX_PRILOHA:
                        ui.notify('Soubor je větší než 10 MB.', type='warning')
                        return
                    os.makedirs(PRILOHY_DIR, exist_ok=True)
                    novy = f'{uuid.uuid4()}{ext}'
                    with open(os.path.join(PRILOHY_DIR, novy), 'wb') as f:
                        f.write(obsah)
                    zmeny = {sloupec: novy, f'{sloupec}_nazev': jmeno[:255]}
                    if data_fn:
                        zmeny['data'] = data_fn()
                    try:
                        await asyncio.to_thread(uloz, p['id'], user_name, p['stav'], **zmeny)
                    except Exception as exc:
                        os.remove(os.path.join(PRILOHY_DIR, novy))
                        ui.notify(f'Neuloženo: {exc}', type='negative')
                        return
                    if p[sloupec]:
                        try:
                            os.remove(os.path.join(PRILOHY_DIR, p[sloupec]))
                        except OSError:
                            pass
                    _log(f'Nahrán soubor ({nadpis}): {_nazev(p)}')
                    ui.notify(hotovo, type='positive')
                    if po_prvnim and not p[sloupec]:
                        await po_prvnim(p, obsah, ext)
                    _panel.refresh()
                ui.upload(label=f'Nahrát – {popis}, max 10 MB',
                          on_upload=_nahraj, auto_upload=True, max_file_size=MAX_PRILOHA) \
                    .props(f'accept="{",".join(pripony)}"').classes('w-full')

    async def _dopln_smlouvu(p, obsah, ext):
        """Podepsaná smlouva nahraná až po odeslání formuláře k nastavení → poslat ji příjemcům dodatečně."""
        f = next((f for f in nacti_seznam('formular', None)
                  if f['smlouva_id'] == p['id'] and f['stav'] == 'schvaleno'), None)
        if not f:
            return
        firma = f['data'].get('firma', '')
        prijemci = await asyncio.to_thread(intranet_data.ziskej_emaily_s_pravem, PRAVO_PRIJEMCE)
        ok, chyba = await asyncio.to_thread(
            _posli, prijemci, f'Podepsaná smlouva dodavatele: {firma}',
            f'K formuláři dodavatele {firma} (IČO {f["data"].get("ico", "")}) byla nahrána podepsaná smlouva, '
            f'najdete ji v příloze.\nNahrál(a): {user_name}.', [(f'smlouva_{p["id"]}_podepsana{ext}', obsah)])
        if chyba or not ok:
            ui.notify('Smlouva je uložená, ale e-mail k nastavení nedošel: '
                      f'{", ".join(chyba) or "nikdo nemá právo Příjemce"} – přepošlete ji ručně.',
                      type='warning', timeout=0, close_button='OK')

    async def _k_nastaveni(p, _data):
        smlouva = nacti(p['smlouva_id']) if p['smlouva_id'] else None
        prijemci = await asyncio.to_thread(intranet_data.ziskej_emaily_s_pravem, PRAVO_PRIJEMCE)
        if not prijemci:
            ui.notify('Nikdo nemá právo „Příjemce – nastavení dodavatele" – není komu poslat.', type='warning')
            return
        data = _data()
        firma = data.get('firma', '')
        prilohy = [(f'formular_dodavatel_{p["id"]}.xlsx', formular_xlsx(data))]
        v_priloze = ('V příloze je formulář nového dodavatele. Podepsaná smlouva zatím chybí, '
                     'přijde dalším e-mailem, jakmile bude nahraná.')
        if smlouva and smlouva['podepsano']:
            try:
                with open(os.path.join(PRILOHY_DIR, smlouva['podepsano']), 'rb') as f:
                    podpis = f.read()
            except OSError:
                ui.notify('Soubor podepsané smlouvy na serveru chybí – nahrajte ho ke smlouvě znovu.',
                          type='negative')
                return
            prilohy.append((f'smlouva_{smlouva["id"]}_podepsana{os.path.splitext(smlouva["podepsano"])[1]}', podpis))
            v_priloze = 'V příloze je formulář nového dodavatele a podepsaná smlouva.'
        vysledek = {}

        def _odesli():
            vysledek['ok'], vysledek['chyba'] = _posli(prijemci, f'Založení dodavatele: {firma}',
                          f'Prosím o založení dodavatele {firma} (IČO {data.get("ico", "")}).\n'
                          f'Nákupčí: {p["autor"]}, schválil(a): {user_name}.\n\n'
                          f'{v_priloze}', prilohy)
            return vysledek['ok']
        # Stav se mění se zamčeným řádkem a potvrdí se, až když e-mail odešel: když neodejde,
        # formulář zůstane ke schválení; druhý klik / druhý správce mezitím čeká a pak dostane konflikt.
        try:
            await asyncio.to_thread(uloz, p['id'], user_name, 'ke_schvaleni', pred_commit=_odesli,
                                    data=data, stav='schvaleno')
        except Exception as exc:
            ui.notify(f'Neodesláno – formulář zůstává ke schválení: {exc}', type='negative')
            return
        _log(f'Schváleno a odesláno k nastavení: {_nazev(p)}')
        ui.notify('Schváleno a odesláno k nastavení', type='positive')
        if vysledek['chyba']:
            ui.notify(f'E-mail nedošel na: {", ".join(vysledek["chyba"])} – přepošlete ho ručně.',
                      type='warning', timeout=0, close_button='OK')
        _panel.refresh()
        email_autora = await asyncio.to_thread(email_uzivatele, p['autor_id'])
        if email_autora:
            await asyncio.to_thread(_posli, [email_autora], f'Odesláno k nastavení: {firma}',
                                    f'Formulář dodavatele {firma} schválil(a) {user_name} a byl odeslán k nastavení.')

    async def _smaz(p):
        with ui.dialog() as dlg, ui.card():
            ui.label(f'Smazat {_nazev(p)}?').classes('font-bold')
            with ui.row().classes('w-full justify-end'):
                ui.button('Zrušit', on_click=lambda: dlg.submit(False)).props('flat no-caps')
                ui.button('Smazat', on_click=lambda: dlg.submit(True)).props('no-caps color=red')
        if await dlg:
            try:
                await asyncio.to_thread(smaz, p['id'])
            except Exception as exc:
                ui.notify(f'Nesmazáno: {exc}', type='negative')
                return
            if p.get('navrh'):
                try:
                    os.remove(os.path.join(PRILOHY_DIR, p['navrh']))
                except OSError:
                    pass
            _log(f'Smazáno: {_nazev(p)}')
            _jdi(p['druh'])

    _panel()

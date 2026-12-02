"""Lupopřípad → dlaždice „Export dat zákazníkům“.

ASM zadá zákazníka (IČ provozovny), dodavatele, frekvenci a e-mail. Zákazník pak
dostává Excel s odběry — za každého dodavatele zvlášť (soubor „IČ_dodavatel.xlsx“),
po kalendářních obdobích (měsíc / kvartál / pololetí / rok, ne „posledních N měsíců“).
Rozesílání spouští vkladatel Lupy kliknutím měsíce na zeleno (nahráno a uzavřeno):
odejdou exporty, jejichž období tím má uzavřené všechny měsíce (po_uzavreni).

Data = lupa_obrat (GIST pro Lupou na obchod) bez nadřazené skupiny A „obaly,
finanční účty, reklamní materiál“ a bez řádků „Drobný prodej = Ano“.

Práva (vlastní, ne Lupy na obchod) — klíče musí sedět s intranet_prava:
  Správce  — vše včetně mazání
  Čtenář   — top vedení, vidí vše, jen čte
  Vedoucí  — vidí (jen čte) své ASM: podřízené (user_manager) a lidi z oddělení,
             která vede (hlavni_vedouci_*)
  ASM      — zadává, vidí a upravuje jen své
"""

import asyncio
import datetime
import io
import json
import re
import threading
import time

from nicegui import ui, app

import intranet_data
import intranet_logger
import intranet_lupa

PRAVO_ADMIN = 'lupa_export_admin'
PRAVO_CTENAR = 'lupa_export_ctenar'
PRAVO_VEDOUCI = 'lupa_export_vedouci'
PRAVO_ASM = 'lupa_export_asm'

POHLED = '#export'          # pohled v app.storage — slug ASM „#“ nemá

FREKVENCE = {               # klíč → (popis, délka období v měsících)
    'mesic': ('Měsíčně', 1),
    'kvartal': ('Kvartálně', 3),
    'pololeti': ('Pololetně', 6),
    'rok': ('Ročně', 12),
}
FIRMA = 'JIP východočeská, a.s.'
_MESICE = ['', 'leden', 'únor', 'březen', 'duben', 'květen', 'červen', 'červenec',
           'srpen', 'září', 'říjen', 'listopad', 'prosinec']
# Nadřazená skupina A, která zákazníkovi nechodí. Porovnává se bez diakritiky,
# protože přesné znění v GISTu se může lišit („Obaly“, „Obalový materiál“…).
_VYNECHANE_RE = re.compile(r'\bobal|\bfinancni uc|\breklamni mat')
_EMAIL_RE = re.compile(r'^[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+$')


# ============================================================================
# Práva
# ============================================================================

def je_admin(prava):
    return 'vse' in prava or PRAVO_ADMIN in prava


def ma_pristup(prava):
    return je_admin(prava) or any(p in prava for p in (PRAVO_CTENAR, PRAVO_VEDOUCI, PRAVO_ASM))


def muze_zadavat(prava):
    return je_admin(prava) or PRAVO_ASM in prava


def _podrizeni(user_id):
    rows = intranet_lupa._dotaz('SELECT user_id FROM user_manager WHERE manager_id = %s',
                                (user_id,))
    return {r[0] for r in rows}


def viditelni_vlastnici(user_id, prava):
    """None = všechny řádky, jinak množina user_id ASM, jejichž řádky uživatel vidí."""
    if je_admin(prava) or PRAVO_CTENAR in prava:
        return None
    vidi = set()
    if PRAVO_ASM in prava:
        vidi.add(user_id)
    if PRAVO_VEDOUCI in prava:
        vidi |= _podrizeni(user_id)
        _, _, odd_users = intranet_lupa._mapy()
        for p in prava:
            if p.startswith('hlavni_vedouci_'):
                vidi |= odd_users.get(p[len('hlavni_vedouci_'):], set())
    return vidi


def _muze_upravit(radek, user_id, prava):
    return je_admin(prava) or (PRAVO_ASM in prava and radek['user_id'] == user_id)


# ============================================================================
# DB
# ============================================================================

_DB_HOTOVO = False
_DB_ZAMEK = threading.Lock()


def inicializace_db():
    global _DB_HOTOVO
    if _DB_HOTOVO:
        return
    with _DB_ZAMEK:
        if _DB_HOTOVO:
            return
        conn = intranet_data.get_db_connection()
        if not conn:
            return
        try:
            cur = conn.cursor()
            # Řádek = zadání ASM. dodavatele = JSON seznam (posílá se po jednom).
            cur.execute("""
                CREATE TABLE IF NOT EXISTS lupa_export (
                    id            INT AUTO_INCREMENT PRIMARY KEY,
                    ico           VARCHAR(40)  NOT NULL,
                    k_jmeno       VARCHAR(255) NOT NULL DEFAULT '',
                    dodavatele    TEXT         NOT NULL,
                    frekvence     VARCHAR(10)  NOT NULL,
                    email         VARCHAR(500) NOT NULL,
                    user_id       INT          NOT NULL,
                    aktivni       TINYINT      NOT NULL DEFAULT 1,
                    vytvoreno     DATETIME     DEFAULT CURRENT_TIMESTAMP,
                    INDEX idx_user (user_id),
                    INDEX idx_ico (ico)
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci ENGINE=InnoDB
            """)
            # Migrace: období od–do zrušeno, rozesílání řídí uzavírání měsíců v Lupě.
            for sloupec in ('platnost_od', 'platnost_do', 'upozorneno_do'):
                cur.execute("SELECT 1 FROM information_schema.COLUMNS WHERE "
                            "TABLE_SCHEMA=DATABASE() AND TABLE_NAME='lupa_export' "
                            "AND COLUMN_NAME=%s", (sloupec,))
                if cur.fetchall():
                    cur.execute(f'ALTER TABLE lupa_export DROP COLUMN {sloupec}')
            # Historie řádku (očičko): kdo, kdy, co změnil + co automat poslal.
            cur.execute("""
                CREATE TABLE IF NOT EXISTS lupa_export_log (
                    id        BIGINT AUTO_INCREMENT PRIMARY KEY,
                    export_id INT          NOT NULL,
                    kdy       DATETIME     DEFAULT CURRENT_TIMESTAMP,
                    kdo       VARCHAR(200) NOT NULL DEFAULT '',
                    akce      VARCHAR(40)  NOT NULL,
                    detail    TEXT,
                    INDEX idx_export (export_id, kdy)
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci ENGINE=InnoDB
            """)
            # Co odešlo: zámluva (stav NULL) před odesláním, aby restart ani druhá
            # instance nic neposlaly dvakrát. Stav = příjemci nebo „(bez odběrů)“.
            cur.execute("""
                CREATE TABLE IF NOT EXISTS lupa_export_odeslano (
                    export_id INT          NOT NULL,
                    obdobi    VARCHAR(16)  NOT NULL,
                    dodavatel VARCHAR(255) NOT NULL,
                    zamluveno DATETIME     DEFAULT CURRENT_TIMESTAMP,
                    stav      VARCHAR(500) NULL,
                    PRIMARY KEY (export_id, obdobi, dodavatel)
                ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci ENGINE=InnoDB
            """)
            conn.commit()
            cur.close()
            _DB_HOTOVO = True
        except Exception as e:
            print(f'[lupa export] inicializace_db: {e}')
        finally:
            conn.close()


def _zapis(sql, params=()):
    """Vrací (rowcount, lastrowid); při chybě vyhodí výjimku."""
    conn = intranet_data.get_db_connection()
    if not conn:
        raise RuntimeError('Není spojení s databází.')
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        conn.commit()
        return cur.rowcount, cur.lastrowid
    finally:
        conn.close()


def _log(export_id, kdo, akce, detail=''):
    try:
        _zapis('INSERT INTO lupa_export_log (export_id, kdo, akce, detail) VALUES (%s, %s, %s, %s)',
               (export_id, str(kdo or '')[:200], akce[:40], detail))
    except Exception as e:
        print(f'[lupa export] log: {e}')


def _dodavatele(radek):
    try:
        return [d for d in json.loads(radek.get('dodavatele') or '[]') if d]
    except (TypeError, ValueError):
        return []


def _emaily(text):
    return [e for e in re.split(r'[;,\s]+', str(text or '').strip()) if e]


def _nacti_radek(export_id):
    r = intranet_lupa._dotaz('SELECT * FROM lupa_export WHERE id = %s', (export_id,), slovnik=True)
    return r[0] if r else None


def normalizuj_ico(text):
    t = re.sub(r'\s+', '', str(text or '')).upper()
    if t.isdigit() and len(t) < 8:
        t = t.zfill(8)
    return t


def dohledej_zakaznika(ico):
    """K. jméno a adresa z kontaktních údajů (asm_kontakty_oz), záložně z Lupy.
    None = IČ provozovny nikde není."""
    if not ico:
        return None
    for tabulka in ('asm_kontakty_oz', 'lupa_zakaznik'):
        r = intranet_lupa._dotaz(
            f'SELECT jmeno, k_jmeno, k_ulice, k_mesto FROM {tabulka} WHERE ico = %s LIMIT 1',
            (ico,), slovnik=True)
        if r:
            r = r[0]
            return {
                'k_jmeno': (r.get('k_jmeno') or r.get('jmeno') or '').strip(),
                'adresa': ', '.join(x.strip() for x in (r.get('k_ulice'), r.get('k_mesto'))
                                    if x and x.strip()),
            }
    return None


_CACHE_DOD = {'cas': 0.0, 'data': []}


def seznam_dodavatelu():
    """Dodavatel - popis z karet zboží Lupy (našeptávač). 10min cache."""
    if time.time() - _CACHE_DOD['cas'] < 600 and _CACHE_DOD['data']:
        return _CACHE_DOD['data']
    rows = intranet_lupa._dotaz(
        "SELECT DISTINCT dodavatel FROM lupa_produkt WHERE dodavatel IS NOT NULL "
        "AND dodavatel <> '' ORDER BY dodavatel")
    _CACHE_DOD.update(cas=time.time(), data=[r[0] for r in rows])
    return _CACHE_DOD['data']


def _je_vynechana(skupina):
    return bool(_VYNECHANE_RE.search(intranet_lupa._bez_diakritiky(skupina).lower()))


def _vynechane_skupiny():
    rows = intranet_lupa._dotaz(
        'SELECT DISTINCT skupina_a FROM lupa_produkt WHERE skupina_a IS NOT NULL')
    return [r[0] for r in rows if _je_vynechana(r[0])]


def _jmena_uzivatelu(ids):
    ids = [i for i in set(ids) if i]
    if not ids:
        return {}
    rows = intranet_lupa._dotaz(
        f"SELECT iduser, CONCAT(name, ' ', surname) FROM user WHERE iduser IN "
        f"({','.join(['%s'] * len(ids))})", tuple(ids))
    return {r[0]: r[1] for r in rows}


# ============================================================================
# Období
# ============================================================================

def _mesic_int(d):
    return d.year * 100 + d.month


def _posun(obd, n):
    rok, mesic = divmod(obd, 100)
    i = rok * 12 + mesic - 1 + n
    return (i // 12) * 100 + i % 12 + 1


def _mesice(prvni, posledni):
    m = prvni
    while m <= posledni:
        yield m
        m = _posun(m, 1)


def _klic_obdobi(zacatek, frekvence):
    rok, m = divmod(zacatek, 100)
    if frekvence == 'mesic':
        return f'{rok}-{m:02d}'
    if frekvence == 'kvartal':
        return f'{rok}-Q{(m - 1) // 3 + 1}'
    if frekvence == 'pololeti':
        return f'{rok}-H{(m - 1) // 6 + 1}'
    return str(rok)


def obdobi_mesice(obd, frekvence):
    """(klíč, první, poslední měsíc) kalendářního období, do kterého měsíc obd patří.
    Kvartál = Q1–Q4 kalendářního roku, ne posledních 3 měsíců."""
    delka = FREKVENCE[frekvence][1]
    rok, mesic = divmod(obd, 100)
    zacatek = rok * 100 + (mesic - 1) // delka * delka + 1
    return _klic_obdobi(zacatek, frekvence), zacatek, _posun(zacatek, delka - 1)


def popis_obdobi(prvni, posledni):
    r1, m1 = divmod(prvni, 100)
    r2, m2 = divmod(posledni, 100)
    if prvni == posledni:
        return f'{_MESICE[m1]} {r1}'
    if r1 != r2:
        return f'{_MESICE[m1]} {r1} – {_MESICE[m2]} {r2}'
    if (m1, m2) == (1, 12):
        return f'rok {r1}'
    if (m1, m2) in ((1, 6), (7, 12)):
        return f'{(m1 - 1) // 6 + 1}. pololetí {r1}'
    if m2 - m1 == 2 and m1 % 3 == 1:
        return f'{(m1 - 1) // 3 + 1}. čtvrtletí {r1}'
    return f'{_MESICE[m1]} – {_MESICE[m2]} {r1}'


def _pripravenost():
    """Funkce obd → je měsíc v Lupě nahraný a uzavřený? Čte app.storage, takže
    volat v hlavním vlákně. Rok, ke kterému panel nic neeviduje, bere jako hotovou
    historii jen když už skončil — rozjetý rok musí vkladatel měsíc výslovně uzavřít."""
    prefix = intranet_lupa._UZAVRENE_PREFIX
    zaznamy = {}
    for klic, uzavrene in list(app.storage.general.items()):
        if klic.startswith(prefix) and klic[len(prefix):].isdigit():
            zaznamy[int(klic[len(prefix):])] = set(uzavrene or [])
    letos = datetime.date.today().year

    def pripraven(obd):
        rok, m = divmod(obd, 100)
        if rok in zaznamy:
            return m in zaznamy[rok]
        return rok < letos
    return pripraven


# ============================================================================
# Report
# ============================================================================

def _nazev_souboru(ico, dodavatel):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', '-', f'{ico}_{dodavatel}').strip(' .') + '.xlsx'


def _odbery(ico, dodavatel, prvni, posledni, vynechane):
    kde = ['o.ico = %s', 'p.dodavatel = %s',
           'o.rok BETWEEN %s AND %s', 'o.rok*100+o.mesic BETWEEN %s AND %s',
           'COALESCE(o.drobny, 0) = 0']
    par = [ico, dodavatel, prvni // 100, posledni // 100, prvni, posledni]
    if vynechane:
        kde.append('(p.skupina_a IS NULL OR p.skupina_a NOT IN (%s))'
                   % ','.join(['%s'] * len(vynechane)))
        par += vynechane
    return intranet_lupa._dotaz(f"""
        SELECT p.skupina_a, o.kod, p.nazev, SUM(o.obrat_mj) AS mj
        FROM lupa_obrat o
        JOIN lupa_produkt p ON p.kod = o.kod
        WHERE {' AND '.join(kde)}
        GROUP BY p.skupina_a, o.kod, p.nazev
        ORDER BY p.skupina_a, o.kod
    """, tuple(par), slovnik=True)


def sestav_xlsx(radek, dodavatel, prvni, posledni, vynechane):
    """Bajty sešitu ve tvaru GIST „Výjezd prodejů“ (součet MJ za celé období),
    nebo None, když zákazník od dodavatele v období nic neodebral."""
    rows = _odbery(radek['ico'], dodavatel, prvni, posledni, vynechane)
    if not rows:
        return None
    import calendar
    from openpyxl import Workbook
    from openpyxl.styles import Border, Font, PatternFill, Side

    (r1, m1), (r2, m2) = divmod(prvni, 100), divmod(posledni, 100)
    zelena = PatternFill('solid', fgColor='70AD47')
    tucne = Font(bold=True)
    wb = Workbook()
    ws = wb.active
    ws.title = 'Odběry'
    ws.append([FIRMA])
    ws['A1'].font = Font(bold=True, size=14, color='375623')
    ws.append(['Výjezd prodejů', None, None, None, None, 'Rok'])
    ws.append([f'Období: 1.{m1}.{r1} - {calendar.monthrange(r2, m2)[1]}.{m2}.{r2}',
               None, None, None, None, r1])   # období jsou kalendářní → vždy jeden rok
    ws.append(['IČO', 'K jméno', 'Nadřazená skupina A - název', 'Produkt - Kód',
               'Produkt - název', 'Obrat v MJ'])
    for radek_xl in ws.iter_rows(min_row=2, max_row=4):
        for bunka in radek_xl:
            bunka.fill, bunka.font = zelena, Font(bold=True, color='FFFFFF')
    for sloupec, sirka in zip('ABCDEF', (14, 26, 42, 15, 36, 13)):
        ws.column_dimensions[sloupec].width = sirka

    linka = Border(bottom=Side(style='thin', color='A9D08E'))
    celkem, minula_skupina = 0.0, None
    for i, r in enumerate(rows):
        skupina = r['skupina_a'] or ''
        mj = float(r['mj'] or 0)
        celkem += mj
        # Jako kontingenční tabulka GIST: IČO/jméno a skupina jen u prvního řádku bloku.
        ws.append([radek['ico'] if i == 0 else None, radek['k_jmeno'] if i == 0 else None,
                   skupina if i == 0 or skupina != minula_skupina else None,
                   r['kod'], r['nazev'] or '', mj])
        minula_skupina = skupina
        for bunka in ws[ws.max_row]:
            bunka.border = linka
        for sloupec in (1, 2, 4):
            ws.cell(row=ws.max_row, column=sloupec).font = tucne
        ws.cell(row=ws.max_row, column=6).number_format = '#,##0.00'
    ws.append(['Celkový součet', None, None, None, None, celkem])
    for bunka in ws[ws.max_row]:
        bunka.font = tucne
        bunka.border = Border(top=Side(style='thin', color='70AD47'))
    ws.cell(row=ws.max_row, column=6).number_format = '#,##0.00'
    ws.freeze_panes = 'A5'

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _email_text(dodavatel, prvni, posledni):
    obdobi = popis_obdobi(prvni, posledni)
    predmet = f'Odběry od {FIRMA} za {obdobi} – {dodavatel}'
    text = (
        'Dobrý den,\n\n'
        f'zasíláme Vám přehled Vašich odběrů od společnosti {FIRMA} za {obdobi} '
        f'(dodavatel {dodavatel}).\n'
        'Podrobnosti najdete v přiloženém souboru.\n\n'
        'S pozdravem\n'
        'tým JIP'
    )
    return predmet, text


def _odesli_jedno(radek, dodavatel, klic, prvni, posledni, vynechane):
    """Jeden soubor = jeden dodavatel za jedno období. Záznam si zamluví dřív, než
    cokoli pošle; když e-mail neodejde nikomu, zámluvu uvolní — znovu to pošle až
    další označení měsíce v Lupě."""
    import intranet_emaily
    n, _ = _zapis('INSERT IGNORE INTO lupa_export_odeslano (export_id, obdobi, dodavatel) '
                  'VALUES (%s, %s, %s)', (radek['id'], klic, dodavatel))
    if n != 1:
        return
    popis = popis_obdobi(prvni, posledni)
    stav = None         # None = uvolnit zámluvu, jinak co zapsat do `stav`
    try:
        data = sestav_xlsx(radek, dodavatel, prvni, posledni, vynechane)
        if data is None:
            stav = '(bez odběrů)'
            _log(radek['id'], 'Automat', 'Bez odběrů',
                 f'{dodavatel} za {popis}: zákazník nic neodebral, e-mail neodešel.')
            return
        predmet, text = _email_text(dodavatel, prvni, posledni)
        priloha = [(_nazev_souboru(radek['ico'], dodavatel), data)]
        ok = [e for e in _emaily(radek['email'])
              if intranet_emaily.odesli_upozorneni_email(e, predmet, text, prilohy=priloha)]
        if ok:
            stav = ', '.join(ok)[:500]
            _log(radek['id'], 'Automat', 'Odesláno', f'{dodavatel} za {popis} → {stav}')
            intranet_logger.log_activity(
                'Systém', 'Lupopřípad',
                f"Export dat zákazníkovi {radek['ico']}: {dodavatel} za {popis} → {stav}")
        else:
            _log(radek['id'], 'Automat', 'Chyba',
                 f'{dodavatel} za {popis}: e-mail se nepodařilo odeslat. Znovu se pošle '
                 f'po novém označení měsíce v Lupě.')
    finally:
        if stav is None:
            _zapis('DELETE FROM lupa_export_odeslano WHERE export_id = %s AND obdobi = %s '
                   'AND dodavatel = %s', (radek['id'], klic, dodavatel))
        else:
            _zapis('UPDATE lupa_export_odeslano SET stav = %s WHERE export_id = %s '
                   'AND obdobi = %s AND dodavatel = %s', (stav, radek['id'], klic, dodavatel))


async def po_uzavreni(obd):
    """Vkladatel v Lupě označil měsíc obd (RRRRMM) zeleně = data nahraná a uzavřená.
    Rozešle aktivní exporty, jejichž období (měsíc / kvartál / pololetí / rok) tím má
    uzavřené všechny měsíce. Co už odešlo, druhé označení znovu neposílá."""
    try:
        if not (await asyncio.to_thread(intranet_data.nacti_smtp)).get('enabled'):
            print(f'[lupa export] {obd}: SMTP vypnuté, nic neodešlo')
            return
        await asyncio.to_thread(inicializace_db)
        # Prázdný měsíc = zelená omylem před nahráním; jinak by všem odešlo „bez odběrů“.
        if not await asyncio.to_thread(
                intranet_lupa._dotaz,
                'SELECT 1 FROM lupa_obrat WHERE rok = %s AND mesic = %s LIMIT 1',
                divmod(obd, 100)):
            print(f'[lupa export] {obd}: v Lupě nejsou data, nic neodešlo')
            return
        # Zámluvu, kterou nedokončil pád / restart uprostřed odesílání, po hodině uvolní.
        await asyncio.to_thread(
            _zapis, 'DELETE FROM lupa_export_odeslano WHERE stav IS NULL '
                    'AND zamluveno < NOW() - INTERVAL 1 HOUR')
        radky = await asyncio.to_thread(
            intranet_lupa._dotaz, 'SELECT * FROM lupa_export WHERE aktivni = 1', (), True)
        hotovo = {(e, o, d.lower()) for e, o, d in await asyncio.to_thread(
            intranet_lupa._dotaz, 'SELECT export_id, obdobi, dodavatel FROM lupa_export_odeslano')}
        pripraven = _pripravenost()
        vynechane = None
        for r in radky:
            if r['frekvence'] not in FREKVENCE:
                continue
            klic, prvni, posledni = obdobi_mesice(obd, r['frekvence'])
            if not all(pripraven(m) for m in _mesice(prvni, posledni)):
                continue
            zbyva = [d for d in _dodavatele(r) if (r['id'], klic, d.lower()) not in hotovo]
            if not zbyva:
                continue
            # Řádek mohl být mezitím deaktivovaný / smazaný (odesílání trvá).
            aktualni = await asyncio.to_thread(_nacti_radek, r['id'])
            if not aktualni or not aktualni['aktivni']:
                continue
            if vynechane is None:
                vynechane = await asyncio.to_thread(_vynechane_skupiny)
            for dodavatel in zbyva:
                try:
                    await asyncio.to_thread(_odesli_jedno, aktualni, dodavatel, klic,
                                            prvni, posledni, vynechane)
                except Exception as e:
                    print(f"[lupa export] {r['ico']} {dodavatel} {klic}: {e}")
    except Exception as e:
        print(f'[lupa export] po_uzavreni {obd}: {e}')


# ============================================================================
# Uložení / akce
# ============================================================================

_POLE = [('ico', 'IČ'), ('k_jmeno', 'K. jméno'), ('dodavatele', 'Dodavatelé'),
         ('frekvence', 'Frekvence'), ('email', 'E-mail'), ('user_id', 'ASM')]


def _hodnota_txt(pole, hodnota, jmena):
    if pole == 'dodavatele':
        try:
            return ', '.join(json.loads(hodnota or '[]'))
        except ValueError:
            return str(hodnota)
    if pole == 'frekvence':
        return FREKVENCE.get(hodnota, (hodnota,))[0]
    if pole == 'user_id':
        return jmena.get(hodnota, str(hodnota))
    return str(hodnota or '')


def _prekryv(data, vyjma_id=None):
    """Jiný aktivní řádek se stejným IČ, společným dodavatelem a e-mailem = zákazník
    by dostal stejný soubor dvakrát. Vrací popis nebo None."""
    rows = intranet_lupa._dotaz(
        'SELECT * FROM lupa_export WHERE ico = %s AND aktivni = 1 AND id <> %s',
        (data['ico'], vyjma_id or 0), slovnik=True)
    moje_dod = {d.lower() for d in json.loads(data['dodavatele'])}
    moje_em = {e.lower() for e in _emaily(data['email'])}
    for r in rows:
        spolecne = [d for d in _dodavatele(r) if d.lower() in moje_dod]
        if spolecne and moje_em & {e.lower() for e in _emaily(r['email'])}:
            return f"Zákazník už má aktivní export dodavatele {spolecne[0]} na stejný e-mail."
    return None


def uloz(export_id, data, kdo):
    """Založí (export_id None) nebo upraví řádek, zapíše historii. Vrací (id, chyba)."""
    inicializace_db()
    chyba = _prekryv(data, export_id)
    if chyba:
        return None, chyba
    hodnoty = tuple(data[p] for p, _ in _POLE)
    if export_id is None:
        _, nove_id = _zapis(
            'INSERT INTO lupa_export (ico, k_jmeno, dodavatele, frekvence, email, user_id) '
            'VALUES (%s, %s, %s, %s, %s, %s)', hodnoty)
        jmena = _jmena_uzivatelu([data['user_id']])
        _log(nove_id, kdo, 'Vytvořeno', '; '.join(
            f'{nazev}: {_hodnota_txt(p, data[p], jmena)}' for p, nazev in _POLE))
        return nove_id, None
    stary = _nacti_radek(export_id)
    if not stary:
        return None, 'Řádek mezitím někdo smazal.'
    _zapis('UPDATE lupa_export SET ico = %s, k_jmeno = %s, dodavatele = %s, frekvence = %s, '
           'email = %s, user_id = %s WHERE id = %s',
           hodnoty + (export_id,))
    jmena = _jmena_uzivatelu([stary['user_id'], data['user_id']])
    zmeny = [f'{nazev}: {_hodnota_txt(p, stary[p], jmena)} → {_hodnota_txt(p, data[p], jmena)}'
             for p, nazev in _POLE
             if _hodnota_txt(p, stary[p], jmena) != _hodnota_txt(p, data[p], jmena)]
    if zmeny:
        _log(export_id, kdo, 'Upraveno', '; '.join(zmeny))
    return export_id, None


def prepni_aktivni(export_id, kdo):
    r = _nacti_radek(export_id)
    if not r:
        return None
    nove = 0 if r['aktivni'] else 1
    _zapis('UPDATE lupa_export SET aktivni = %s WHERE id = %s', (nove, export_id))
    _log(export_id, kdo, 'Aktivováno' if nove else 'Deaktivováno')
    return nove


def smaz(export_id, kdo):
    r = _nacti_radek(export_id)
    if not r:
        return
    for tabulka in ('lupa_export_odeslano', 'lupa_export_log'):
        _zapis(f'DELETE FROM {tabulka} WHERE export_id = %s', (export_id,))
    _zapis('DELETE FROM lupa_export WHERE id = %s', (export_id,))
    intranet_logger.log_activity(
        kdo, 'Lupopřípad',
        f"Smazán export dat zákazníkovi {r['ico']} {r['k_jmeno']} "
        f"({', '.join(_dodavatele(r))}; {r['email']})")


# ============================================================================
# UI
# ============================================================================

_SLOUPCE = [
    {'name': 'ico', 'label': 'IČ provozovny', 'field': 'ico', 'sortable': True, 'align': 'left'},
    {'name': 'k_jmeno', 'label': 'K. jméno', 'field': 'k_jmeno', 'sortable': True, 'align': 'left'},
    {'name': 'dodavatele', 'label': 'Dodavatelé', 'field': 'dodavatele_txt', 'align': 'left'},
    {'name': 'frekvence', 'label': 'Frekvence', 'field': 'frekvence_txt', 'sortable': True,
     'align': 'left'},
    {'name': 'email', 'label': 'E-mail zákazníka', 'field': 'email', 'align': 'left'},
    {'name': 'asm', 'label': 'ASM', 'field': 'asm', 'sortable': True, 'align': 'left'},
    {'name': 'stav', 'label': 'Stav', 'field': 'stav', 'sortable': True, 'align': 'left'},
    {'name': 'akce', 'label': '', 'field': 'id', 'align': 'right'},
]

_SLOT_RADEK = r'''
<q-tr :props="props" :class="props.row._barva">
  <q-td v-for="col in props.cols.filter(c => c.name !== 'akce')" :key="col.name" :props="props"
        style="white-space: normal">{{ col.value }}</q-td>
  <q-td key="akce" :props="props" style="white-space: nowrap">
    <q-btn flat round dense size="sm" icon="visibility" color="grey-8"
           @click="EMIT('akce', {a: 'log', id: props.row.id})"><q-tooltip>Historie změn</q-tooltip></q-btn>
    <q-btn v-if="props.row._upravit" flat round dense size="sm" icon="edit" color="primary"
           @click="EMIT('akce', {a: 'upravit', id: props.row.id})"><q-tooltip>Upravit</q-tooltip></q-btn>
    <q-btn v-if="props.row._upravit" flat round dense size="sm"
           :icon="props.row.aktivni ? 'pause_circle' : 'play_circle'"
           :color="props.row.aktivni ? 'orange-8' : 'green-7'"
           @click="EMIT('akce', {a: 'prepni', id: props.row.id})">
      <q-tooltip>{{ props.row.aktivni ? 'Deaktivovat' : 'Znovu aktivovat' }}</q-tooltip></q-btn>
    <q-btn v-if="props.row._smazat" flat round dense size="sm" icon="delete" color="negative"
           @click="EMIT('akce', {a: 'smazat', id: props.row.id})"><q-tooltip>Smazat</q-tooltip></q-btn>
  </q-td>
</q-tr>
'''


def nacti_radky(user_id, prava):
    inicializace_db()
    vidi = viditelni_vlastnici(user_id, prava)
    if vidi is not None and not vidi:
        return []
    kde, par = '', ()
    if vidi is not None:
        kde, par = f"WHERE user_id IN ({','.join(['%s'] * len(vidi))})", tuple(vidi)
    rows = intranet_lupa._dotaz(f'SELECT * FROM lupa_export {kde}', par, slovnik=True)
    jmena = _jmena_uzivatelu([r['user_id'] for r in rows])
    admin = je_admin(prava)
    ven = []
    for r in rows:
        ven.append({
            'id': r['id'], 'ico': r['ico'], 'k_jmeno': r['k_jmeno'],
            'dodavatele_txt': ', '.join(_dodavatele(r)),
            'frekvence_txt': FREKVENCE.get(r['frekvence'], (r['frekvence'],))[0],
            'email': r['email'], 'asm': jmena.get(r['user_id'], f"#{r['user_id']}"),
            'stav': 'Aktivní' if r['aktivni'] else 'Deaktivováno',
            'aktivni': bool(r['aktivni']),
            '_barva': '' if r['aktivni'] else 'bg-grey-3 text-grey-7',
            '_upravit': _muze_upravit(r, user_id, prava), '_smazat': admin,
        })
    ven.sort(key=lambda x: (not x['aktivni'], x['k_jmeno'].lower()))
    return ven


def vykresli(user_id, user_name, prava):
    user_id = int(user_id)
    admin = je_admin(prava)
    zadava = muze_zadavat(prava)

    if zadava:
        ui.button('Nový export', icon='add', on_click=lambda: formular(None)) \
            .props('color=primary unelevated').classes('mb-2')

    tabulka = ui.table(columns=_SLOUPCE, rows=[], row_key='id',
                       pagination={'rowsPerPage': 25}) \
        .props('flat bordered').classes('w-full')
    tabulka.add_slot('body', _SLOT_RADEK.replace('EMIT', f'$root.$refs.r{tabulka.id}.$emit'))
    with tabulka.add_slot('no-data'):
        prazdno = ui.label('Načítám…').classes('text-gray-400 p-4')

    async def nacti():
        tabulka.rows = await asyncio.to_thread(nacti_radky, user_id, prava)
        prazdno.text = 'Zatím žádné exporty.' if zadava else 'Nemáte k dispozici žádné exporty.'
        tabulka.update()

    async def formular(export_id):
        radek = await asyncio.to_thread(_nacti_radek, export_id) if export_id else None
        if export_id and (not radek or not _muze_upravit(radek, user_id, prava)):
            ui.notify('Řádek nelze upravit.', type='warning')
            return
        dodavatele = list(await asyncio.to_thread(seznam_dodavatelu))
        vybrani = _dodavatele(radek) if radek else []
        dodavatele = sorted(set(dodavatele) | set(vybrani), key=str.lower)

        with ui.dialog() as dlg, ui.card().classes('w-full max-w-2xl p-5 gap-3'):
            dlg.on('hide', dlg.delete)
            ui.label('Úprava exportu' if radek else 'Nový export dat zákazníkovi') \
                .classes('text-xl font-bold text-gray-800')
            with ui.row().classes('w-full gap-3 items-start no-wrap'):
                ico_in = ui.input('IČ provozovny', value=radek['ico'] if radek else '') \
                    .props('outlined dense autofocus').classes('w-48')
                kj_in = ui.input('K. jméno',
                                 value=radek['k_jmeno'] if radek else '') \
                    .props('outlined dense readonly').classes('grow')
            info = ui.label('').classes('text-xs text-gray-500 -mt-2')
            dod_sel = ui.select(dodavatele, multiple=True, with_input=True, value=vybrani,
                                label='Dodavatelé') \
                .props('outlined dense use-chips').classes('w-full')
            with ui.row().classes('items-center gap-3'):
                ui.label('Frekvence:').classes('text-sm text-gray-600')
                frek = ui.toggle({k: v[0] for k, v in FREKVENCE.items()},
                                 value=radek['frekvence'] if radek else 'mesic')
            email_in = ui.input('E-mail zákazníka', value=radek['email'] if radek else '') \
                .props('outlined dense').classes('w-full')
            ui.label('Více adres oddělte středníkem.').classes('text-xs text-gray-400 -mt-2')

            stav = {'n': 0, 'nalezeno': bool(radek)}

            async def dohledat():
                stav['n'] += 1
                n = stav['n']
                ico = normalizuj_ico(ico_in.value)
                if not ico:
                    kj_in.value, info.text, stav['nalezeno'] = '', '', False
                    return
                z = await asyncio.to_thread(dohledej_zakaznika, ico)
                if n != stav['n']:
                    return          # mezitím přišlo novější hledání
                stav['nalezeno'] = bool(z)
                if z:
                    kj_in.value = z['k_jmeno']
                    info.text = z['adresa']
                    info.classes(replace='text-xs text-gray-500 -mt-2')
                else:
                    kj_in.value = ''
                    info.text = f'IČ provozovny {ico} není v kontaktních údajích.'
                    info.classes(replace='text-xs text-red-600 -mt-2')

            ico_in.on('blur', dohledat)
            ico_in.on('keydown.enter', dohledat)
            ico_in.on_value_change(
                lambda e: dohledat() if len(normalizuj_ico(e.value)) >= 8 else None)

            async def potvrdit():
                ico = normalizuj_ico(ico_in.value)
                z = await asyncio.to_thread(dohledej_zakaznika, ico) if ico else None
                emaily = _emaily(email_in.value)
                chyba = None
                if not z:
                    chyba = 'Zadejte IČ provozovny, které je v kontaktních údajích.'
                elif not dod_sel.value:
                    chyba = 'Vyberte aspoň jednoho dodavatele.'
                elif not emaily or not all(_EMAIL_RE.match(e) for e in emaily):
                    chyba = 'Zadejte platný e-mail zákazníka.'
                if chyba:
                    ui.notify(chyba, type='warning')
                    return
                vlastnik = radek['user_id'] if radek else user_id
                data = {
                    'ico': ico, 'k_jmeno': z['k_jmeno'][:255],
                    'dodavatele': json.dumps(sorted(dod_sel.value, key=str.lower),
                                             ensure_ascii=False),
                    'frekvence': frek.value if frek.value in FREKVENCE else 'mesic',
                    'email': '; '.join(emaily)[:500], 'user_id': int(vlastnik),
                }
                try:
                    _, chyba = await asyncio.to_thread(
                        uloz, radek['id'] if radek else None, data, user_name)
                except Exception as e:
                    print(f'[lupa export] uloz: {e}')
                    chyba = 'Uložení se nepovedlo.'
                if chyba:
                    ui.notify(chyba, type='negative', multi_line=True)
                    return
                dlg.close()
                ui.notify('Uloženo.', type='positive')
                await nacti()

            with ui.row().classes('w-full justify-end gap-2 mt-2'):
                ui.button('Zrušit', on_click=dlg.close).props('flat')
                ui.button('Uložit' if radek else 'Potvrdit', icon='check',
                          on_click=potvrdit).props('color=primary unelevated')
        dlg.open()

    async def historie(export_id):
        radek = await asyncio.to_thread(_nacti_radek, export_id)
        vidi = await asyncio.to_thread(viditelni_vlastnici, user_id, prava)
        if not radek or (vidi is not None and radek['user_id'] not in vidi):
            return
        log = await asyncio.to_thread(
            intranet_lupa._dotaz,
            'SELECT kdy, kdo, akce, detail FROM lupa_export_log WHERE export_id = %s '
            'ORDER BY kdy DESC, id DESC', (export_id,), True)
        with ui.dialog() as dlg, ui.card().classes('w-full max-w-4xl p-5 gap-2'):
            dlg.on('hide', dlg.delete)
            ui.label(f"Historie – {radek['ico']} {radek['k_jmeno']}") \
                .classes('text-xl font-bold text-gray-800')
            ui.table(columns=[
                {'name': 'kdy', 'label': 'Kdy', 'field': 'kdy', 'align': 'left'},
                {'name': 'kdo', 'label': 'Kdo', 'field': 'kdo', 'align': 'left'},
                {'name': 'akce', 'label': 'Akce', 'field': 'akce', 'align': 'left'},
                {'name': 'detail', 'label': 'Detail', 'field': 'detail', 'align': 'left'},
            ], rows=[{'kdy': r['kdy'].strftime('%d.%m.%Y %H:%M') if r['kdy'] else '',
                      'kdo': r['kdo'], 'akce': r['akce'], 'detail': r['detail'] or ''}
                     for r in log], pagination={'rowsPerPage': 15}) \
                .props('flat dense wrap-cells').classes('w-full')
            with ui.row().classes('w-full justify-end'):
                ui.button('Zavřít', on_click=dlg.close).props('flat')
        dlg.open()

    async def potvrd_smazani(export_id):
        radek = await asyncio.to_thread(_nacti_radek, export_id)
        if not radek:
            return
        with ui.dialog() as dlg, ui.card().classes('p-5 gap-3'):
            dlg.on('hide', dlg.delete)
            ui.label(f"Smazat export pro {radek['ico']} {radek['k_jmeno']}?") \
                .classes('text-lg font-semibold')
            ui.label('Smaže se i historie řádku. Nejde vrátit — pro pozastavení '
                     'stačí deaktivace.').classes('text-sm text-gray-500')

            async def ano():
                await asyncio.to_thread(smaz, export_id, user_name)
                dlg.close()
                ui.notify('Smazáno.', type='positive')
                await nacti()

            with ui.row().classes('w-full justify-end gap-2'):
                ui.button('Zrušit', on_click=dlg.close).props('flat')
                ui.button('Smazat', icon='delete', on_click=ano).props('color=negative unelevated')
        dlg.open()

    async def akce(e):
        args = e.args if isinstance(e.args, dict) else {}
        a, export_id = args.get('a'), args.get('id')
        if not isinstance(export_id, int):
            return
        if a == 'log':
            await historie(export_id)
        elif a == 'upravit':
            await formular(export_id)
        elif a == 'prepni':
            radek = await asyncio.to_thread(_nacti_radek, export_id)
            if not radek or not _muze_upravit(radek, user_id, prava):
                return
            nove = await asyncio.to_thread(prepni_aktivni, export_id, user_name)
            ui.notify('Export znovu aktivován.' if nove else 'Export deaktivován.',
                      type='positive')
            await nacti()
        elif a == 'smazat' and admin:
            await potvrd_smazani(export_id)

    tabulka.on('akce', akce)
    ui.timer(0.05, nacti, once=True)

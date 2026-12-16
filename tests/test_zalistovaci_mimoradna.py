"""Samokontrola Mimořádného Listingu bez DB/SMTP (rozbor vstupu, práva, e-mail s kopií).
Spuštění z kořene repa: .venv/bin/python tests/test_zalistovaci_mimoradna.py"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_emaily  # noqa: E402
import intranet_notifikace  # noqa: E402
import intranet_prava  # noqa: E402
import intranet_zalistovaci as zk  # noqa: E402

# Okénka: ořez mezer, prázdný řádek se přeskočí, chyba patří ke svému okénku
assert zk._mim_polozka(' 174265 ', ' Žufánek  45% ', ' R35 ') == ('174265', 'Žufánek 45%', 'R35', None, None)
assert zk._mim_polozka(' ', None, '') is None
assert all(zk._mim_polozka('', '', 'R35')[3:])   # samotné K2 nestačí
for kod in ('40205293S', '49652408/A', '52017569/', 'VN12'):   # tvary kódů z karet
    assert zk._mim_polozka(kod, 'Ústřice', None) == (kod, 'Ústřice', '', None, None), kod
for kod, nazev, chyby in (('', 'Ústřice', (True, False)), ('Rum', 'Ústřice', (True, False)), ('174 138', 'Ústřice', (True, False)),
                          ('174138', '', (False, True)), ('174138', 'x' * 256, (False, True))):
    assert tuple(map(bool, zk._mim_polozka(kod, nazev, '')[3:])) == chyby, (kod, nazev[:9])

for pravo, ocekavano in {'zalistovaci_mim_office': (True, False, True),
                         'zalistovaci_mim_zadavatel': (True, True, False),
                         'zalistovaci_mim_ctenar': (True, False, False),
                         'zalistovaci_ctenar': (False, False, False),
                         'zalistovaci_admin': (True, True, True)}.items():
    pr = zk.prava({pravo})
    assert (pr['mim_vidi'], pr['mim_zadava'], pr['mim_zpracuje']) == ocekavano, pravo
    assert pravo in intranet_prava.ZAKLADNI_PRAVA and intranet_prava.ma_pristup_zalistovaci({pravo})
assert not any(zk.prava({'zalistovaci_mim_office'})['vidi'].values())

odeslano, zvonecek = [], []


class _Smtp:
    def sendmail(self, od, komu, zprava):
        odeslano.append((komu, zprava))

    def quit(self):
        pass


intranet_emaily._spoj_smtp = lambda smtp: _Smtp()
intranet_emaily._uloz_do_odeslanych = lambda *a: True
intranet_emaily.intranet_logger.log_activity = lambda *a, **k: None
intranet_notifikace.pridej = lambda uid, *a: zvonecek.append(uid)
zk.intranet_data.nacti_smtp = lambda: {'enabled': True, 'smtp_user': 'jipka@x.cz'}
zk.intranet_data.ziskej_emaily_s_pravem = lambda pravo: {
    'zalistovaci_mim_office': ['o1@x.cz', 'o2@x.cz'], 'zalistovaci_mim_ctenar': ['c@x.cz', 'o1@x.cz']}[pravo]
zk.intranet_data.ziskej_uzivatele_s_pravem = lambda *p: {1: 'O1', 2: 'O2', 3: 'C'}
telo = []
_mail = intranet_emaily.odesli_email_z_uctu
intranet_emaily.odesli_email_z_uctu = lambda *a, **k: telo.append(a[3]) or _mail(*a, **k)
zk._mim_oznam([('173989', 'Ústřice', 'R35'), ('174138', 'Koleno', '')], 'Zadavatel')
assert '173989 Ústřice – K2: R35\n174138 Koleno\n' in telo[0]
(komu, zprava), = odeslano   # jedna zpráva, čtenář v kopii, nikdo dvakrát
assert komu == ['o1@x.cz', 'o2@x.cz', 'c@x.cz']
assert 'To: o1@x.cz, o2@x.cz\n' in zprava and 'Cc: c@x.cz\n' in zprava
assert zvonecek == [1, 2, 3]

# Založení a smazání nad SQLite: smaže se jen zvolená komise i s položkami
db = sqlite3.connect(':memory:')
db.executescript("""CREATE TABLE zalist_mimoradna (id INTEGER PRIMARY KEY, vytvoreno, vytvoril);
CREATE TABLE zalist_mimoradna_polozka (id INTEGER PRIMARY KEY, komise_id INTEGER, kod, nazev, k2, zpracovano INTEGER DEFAULT 0);""")


class _Cur:
    def __init__(self):
        self.c = db.cursor()

    def execute(self, sql, par):
        self.c.execute(sql.replace('%s', '?'), [str(p) for p in par])

    def executemany(self, sql, par):
        self.c.executemany(sql.replace('%s', '?'), par)

    lastrowid = property(lambda self: self.c.lastrowid)

    def close(self):
        pass


class _Conn:
    cursor = staticmethod(lambda **k: _Cur())
    commit = staticmethod(db.commit)
    close = staticmethod(db.rollback)   # pool při vrácení spojení zahodí nepotvrzené změny


zk.intranet_data.get_db_connection = _Conn
assert zk._mim_vytvor([('1', 'a', ''), ('2', 'b', '5')], 'X') and zk._mim_vytvor([('3', 'c', 'R35')], 'X')
assert zk._mim_zpracuj(3, True) and zk._mim_smaz(1)
assert db.execute('SELECT id FROM zalist_mimoradna').fetchall() == [(2,)]
assert db.execute('SELECT komise_id, kod, nazev, k2, zpracovano FROM zalist_mimoradna_polozka').fetchall() == [(2, '3', 'c', 'R35', 1)]
print('OK')

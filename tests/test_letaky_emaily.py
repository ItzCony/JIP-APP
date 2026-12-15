"""Samokontrola e-mailů Kontrolní data letáků bez DB/SMTP (příjemci, příloha, odkaz).
Spuštění z kořene repa: .venv/bin/python tests/test_letaky_emaily.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_cenopripad as cp  # noqa: E402

# Efektivní práva příjemců. Žadatel vidí jen své sestavy → o cizích mail nedostane;
# žadatel se čtenářem vidí vše → dostane. Čistý čtenář mail nedostává.
PRAVA = {
    "autor@x.cz": {"cenopripad_zadatel_letaky"},             # uid 1 — nahrává
    "Office@X.cz": {"cenopripad_office_letaky"},             # uid 2
    "zadatel@x.cz": {"cenopripad_zadatel_letaky"},           # uid 3 — cizí žadatel
    "spravce@x.cz": {"cenopripad_spravce"},
    "vse@x.cz": {"vse"},
    "zad_ctenar@x.cz": {"cenopripad_zadatel_letaky", "cenopripad_ctenar_letaky"},
    "ctenar@x.cz": {"cenopripad_ctenar_letaky"},
    "bez_emailu@x.cz": {"cenopripad_spravce_bez_emailu"},
    "fin_office@x.cz": {"cenopripad_office_letaky_final"},
}
# user.email může mít jinou velikost písmen než e-mail z práv → porovnávat bez ní.
EMAIL_UID = {1: "autor@x.cz", 2: "office@x.cz", 3: "zadatel@x.cz"}
odeslane = {}   # příjemce → (předmět, text, přílohy)
stav = {"export": (b"PK" + b"x" * 1000, "Oznacena_sestava_L00042.xlsx"), "limit": None}


def _emaily_s_pravy(*klice):
    klice = set(klice) | {"vse"}
    return [e for e, r in PRAVA.items() if r & klice]


def _odesli(p, predmet, text, prilohy=None):
    assert p not in odeslane, f"{p}: dva maily"
    odeslane[p] = (predmet, text, prilohy)


def _export(pid):
    if isinstance(stav["export"], Exception):
        raise stav["export"]
    return stav["export"]


cp.intranet_data.APP_URL = "https://portal.test"
# Zvoneček: uid podle pořadí v PRAVA (autor 1, Office 2, zadatel 3, …) — sedí s EMAIL_UID.
UID = {e: i for i, e in enumerate(PRAVA, 1)}
zvonek = {}     # uid → text


def _pridej(uid, text, typ="info"):
    assert uid not in zvonek, f"uid {uid}: dvě notifikace"
    zvonek[uid] = text


cp.intranet_data.ziskej_uzivatele_s_pravem = (
    lambda *prava: {UID[e]: e for e, r in PRAVA.items() if r & set(prava)})
cp.intranet_notifikace.pridej = _pridej
cp.intranet_emaily.odesli_upozorneni_email = _odesli
cp.intranet_emaily.max_velikost_zpravy = lambda: stav["limit"]
cp._emaily_s_pravy = _emaily_s_pravy
cp._email_uzivatele = lambda uid: EMAIL_UID.get(int(uid)) if uid else None
cp._letaky_export_xlsx = _export


def nova(pid=42, autor=1, druh="kontrolni"):
    odeslane.clear()
    zvonek.clear()
    cp._letaky_notifikuj("L00042", "MO", 3, 350, "Jan Novák", autor, druh, pid=pid)
    _zvonek_jako_mail()
    return odeslane


def _zvonek_jako_mail():
    """Zvoneček dostanou přesně ti, kdo dostali mail (stejné pravidlo příjemců)."""
    e = {i: m for m, i in UID.items()}
    assert {e[u] for u in zvonek} == set(odeslane), (sorted(zvonek), sorted(odeslane))


def komentar(druh, zadavatel, autor):
    odeslane.clear()
    zvonek.clear()
    cp._letaky_notifikuj_komentar({"cislo": "X1", "druh": druh, "zadavatel_id": zadavatel,
                                   "id": 43}, autor, "Petr Svoboda", "Cena nesedí.")
    _zvonek_jako_mail()
    return odeslane


VIDI_VSE = {"Office@X.cz", "spravce@x.cz", "vse@x.cz", "zad_ctenar@x.cz"}

# 1) Nová sestava od žadatele: jen kdo vidí vše, vše s přílohou; autor, cizí žadatel,
#    čistý čtenář, správce bez e-mailů a Finální nic.
m = nova()
assert set(m) == VIDI_VSE, sorted(m)
for p, (predmet, text, prilohy) in m.items():
    assert prilohy == [("Oznacena_sestava_L00042.xlsx", stav["export"][0])], p
    assert "V příloze je Označená sestava" in text, p
    assert text.endswith("Otevřít v portálu: https://portal.test/cenopripad?letaky=42"), text
assert predmet == "Kontrolní data letáků — nová sestava L00042 (Kontrolní sestava)"
# Nahrává Office (jiná velikost písmen v user.email) → sám mail nedostane.
assert set(nova(autor=2)) == VIDI_VSE - {"Office@X.cz"}
# Finální: jen práva Finální + správce/admin.
assert set(nova(druh="finalni")) == {"fin_office@x.cz", "spravce@x.cz", "vse@x.cz"}

# 2) Nad limit SMTP serveru → bez přílohy, s odkazem na Export.
stav["limit"] = 1000
m = nova()
assert m["Office@X.cz"][2] is None and "příliš velká" in m["Office@X.cz"][1]
stav["limit"] = 10 * 1024 * 1024
assert nova()["Office@X.cz"][2] is not None

# 3) Export selže (výjimka i chyba) → mail přesto odejde, bez přílohy, s poznámkou.
for chyba in (RuntimeError("DB pryč"), (None, "Sestava nemá data.")):
    stav["export"] = chyba
    m = nova()
    assert set(m) == VIDI_VSE
    assert all(v[2] is None and "nepodařilo přiložit" in v[1] for v in m.values())
stav["export"] = (b"PK", "Oznacena_sestava_L00042.xlsx")

# 4) Bez id sestavy → odkaz na hlavní stránku modulu.
assert nova(pid=None)["Office@X.cz"][1].endswith("https://portal.test/cenopripad")

# 5) Komentář: bez přílohy, odkaz na sestavu; zadavatel sestavy ano (i bez práv
#    Finální), autor a cizí žadatelé ne.
m = komentar("kontrolni", zadavatel=3, autor=2)   # Office komentuje sestavu žadatele 3
assert set(m) == {"spravce@x.cz", "vse@x.cz", "zad_ctenar@x.cz", "zadatel@x.cz"}, sorted(m)
for predmet, text, prilohy in m.values():
    assert prilohy is None
    assert text.endswith("Otevřít v portálu: https://portal.test/cenopripad?letaky=43"), text
assert predmet == "Kontrolní data letáků X1 (Kontrolní sestava) — nový komentář"
m = komentar("kontrolni", zadavatel=3, autor=3)   # žadatel komentuje svou
assert set(m) == VIDI_VSE, sorted(m)
m = komentar("finalni", zadavatel=1, autor=2)
assert set(m) == {"fin_office@x.cz", "spravce@x.cz", "vse@x.cz", "autor@x.cz"}, sorted(m)


# 6) V aplikaci (běží event loop): nahrání neblokuje, export přes run.cpu_bound a
#    odeslání ve vlákně proběhnou na pozadí.
async def _v_aplikaci():
    import asyncio
    from nicegui import core

    async def _cpu_bound(fn, *a):
        volano.append(fn)
        return fn(*a)
    volano = []
    core.loop = asyncio.get_running_loop()
    cp.run.cpu_bound = _cpu_bound
    odeslane.clear()
    zvonek.clear()
    cp._letaky_notifikuj("L00042", "MO", 3, 350, "Jan Novák", 1, "kontrolni", pid=42)
    assert not odeslane and zvonek     # zvoneček hned, mail až na pozadí
    for _ in range(250):
        if len(odeslane) == len(VIDI_VSE):
            break
        await asyncio.sleep(0.02)
    assert volano == [cp._letaky_export_xlsx] and set(odeslane) == VIDI_VSE, sorted(odeslane)
    assert all(v[2] for v in odeslane.values())
    _zvonek_jako_mail()


__import__("asyncio").run(_v_aplikaci())

# 7) Detail z odkazu: žadatel jen své sestavy, office/čtenář/správce vše, Finální
#    jen s právy Finální.
cizi = {"druh": "kontrolni", "zadavatel_id": 7}
smi = cp._letaky_smi_detail
assert smi({"cenopripad_zadatel_letaky"}, {**cizi, "zadavatel_id": 5}, 5)
assert not smi({"cenopripad_zadatel_letaky"}, cizi, 5)
assert not smi({"cenopripad_zadatel_letaky"}, {"druh": None, "zadavatel_id": None}, None)
for r in ("cenopripad_office_letaky", "cenopripad_ctenar_letaky", "cenopripad_spravce", "vse"):
    assert smi({r}, cizi, 5), r
assert smi({"cenopripad_zadatel_letaky", "cenopripad_ctenar_letaky"}, cizi, 5)
assert not smi({"cenopripad_office_letaky"}, {**cizi, "druh": "finalni"}, 5)
assert smi({"cenopripad_office_letaky_final"}, {**cizi, "druh": "finalni"}, 5)
assert not smi({"cenopripad_zadatel_letaky_final"}, {**cizi, "druh": "finalni"}, 5)
print("OK")

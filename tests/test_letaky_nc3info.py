"""Samokontrola záložky „Info NC3-ANC k vyjádření" bez DB (práva, výběr řádků, export).
Spuštění z kořene repa: .venv/bin/python tests/test_letaky_nc3info.py"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_cenopripad as cp  # noqa: E402
import intranet_prava  # noqa: E402

# Práva — nákupčí vidí a píše jen své, office finální jen čte, správa vše.
CK = {"cenopripad_nc3info_nakup_ck"}
assert cp._nc3info_pristup(CK) and not cp._nc3info_vidi_vse(CK)
assert cp._nc3info_smi_psat(CK, "ck") and not cp._nc3info_smi_psat(CK, "NP")
assert not cp._nc3info_smi_psat(CK, "")
OFF = {"cenopripad_office_letaky_final"}
assert cp._nc3info_vidi_vse(OFF) and not cp._nc3info_smi_psat(OFF, "CK")
for p in ({"cenopripad_nc3info_sprava"}, {"cenopripad_spravce"}, {"vse"}):
    assert cp._nc3info_vidi_vse(p) and cp._nc3info_smi_psat(p, "XX"), p
assert not cp._nc3info_pristup({"cenopripad_ctenar_letaky"})      # kontrolní čtenář ne
# Nákupčí jen s tímhle právem se dostane do dlaždice i na záložku (a jen na ni).
assert cp._letaky_pristup(CK) and cp._letaky_dostupne_druhy(CK) == []
# Práva musí existovat v intranet_prava (jinak je nejde přidělit).
for k in cp.WP_KODY_NAKUPCI:
    assert f"{cp.NC3INFO_PRAVO_NAKUP_PREFIX}{k.lower()}" in intranet_prava.ZAKLADNI_PRAVA, k
assert cp.NC3INFO_PRAVO_SPRAVA in intranet_prava.ZAKLADNI_PRAVA

# Akce = období akce; bez něj termín.
assert cp._nc3info_akce({"Akce období od": "16.12.26", "Akce období do": "30.12.26"}) \
    == "16.12.26 – 30.12.26"
assert cp._nc3info_akce({"Akce období od": "", "Termín od": "02.12.26",
                         "Termín do": "29.12.26"}) == "02.12.26 – 29.12.26"
assert cp._nc3info_akce({}) == "—"


def _radek(rid, nak, nc3, kanal="VO", **dd):
    d = {"Nákupčí": nak, "Kód2": "4A", "Akční NC": 10, "Akční PC": "0",
         "Akce období od": "16.12.26", "Akce období do": "30.12.26", **dd}
    return {"id": rid, "k2_chyba": 0, "nc3_anc": nc3, "nc_anc": 0.1, "rozdil_korekce": None,
            "akcni_prirazka": -0.05, "data_json": json.dumps(d), "vyjadreni": None,
            "vyjadril": None, "vyjadreno": None, "cislo": "F00001", "nazev": "Test",
            "kanal": kanal, "datum_zadani": None}


# Výběr řádků: DB vrací předfiltr > 0, modrá dle pravidel finální sestavy, nákupčí jen své.
class _Cur:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *a):
        pass

    def fetchall(self):
        return [dict(r) for r in self.rows]

    def close(self):
        pass


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    def cursor(self, dictionary=False):
        return _Cur(self.rows)

    def close(self):
        pass


ROWS = [_radek(1, "CK", 1.5), _radek(2, "np", 0.2, kanal="MO", Extra="x"),
        _radek(3, "CK", 0.0)]
cp.intranet_data.get_db_connection = lambda: _Conn(ROWS)
radky, klice = cp._nc3info_nacti(CK)
assert [r["id"] for r in radky] == [1], radky           # 0,00 Kč není modrá; NP není jeho
radky, klice = cp._nc3info_nacti(OFF)
assert [r["id"] for r in radky] == [1, 2] and radky[1]["nak"] == "NP"
assert klice[-1] == "Extra"                              # sjednocené sloupce sestav

g = cp._nc3info_grid_radek(radky[0], klice)
assert g["vyj"] == "" and g["akce"] == "16.12.26 – 30.12.26" and g["sestava"] == "F00001 · Test"
assert g["_bg"]["nc3_anc"] == cp._LETAKY_BARVA["excel_blue"]
pc = f"d_{klice.index('Akční PC')}"
assert g["_nula"][pc] == [cp._LETAKY_NULA_FILL, cp._LETAKY_NULA_TEXT]   # nulová cena VO

# Export: formát zachovaný (zelené vyjádření, modré NC3-ANC, červená nula).
import openpyxl  # noqa: E402

radky[0]["vyjadreni"] = "Cena dle dohody"
ws = openpyxl.load_workbook(io.BytesIO(cp._nc3info_export_xlsx(radky, klice))).active
hlav = [c.value for c in ws[1]]
assert hlav[:5] == ["Vyjádření nákupčího", "Vyjádřil(a)", "Kdy", "Sestava", "Akce"]
assert ws["A2"].value == "Cena dle dohody" and ws["A2"].fill.fgColor.rgb.endswith("E2EFDA")
nc3 = ws.cell(row=2, column=hlav.index("NC3-ANC (Kč)") + 1)
assert nc3.value == 1.5 and nc3.fill.fgColor.rgb.endswith("9DC3E6")
apc = ws.cell(row=2, column=hlav.index("Akční PC") + 1)
assert apc.value == 0 and apc.fill.fgColor.rgb.endswith("FEE2E2")
assert ws.freeze_panes == "F2" and ws.auto_filter.ref.startswith("A1:")

# NC3-ANC ze sjetiny (sloupec O) se ve finální sestavě barví stejně jako dopočítaný (V).
for v in (1.5, 0.01, 0, -0.01, -0.02, -3, None, ""):
    b = cp._letaky_klasifikuj("nc3_anc", cp.cp.parse_cislo(v), "finalni")
    assert cp._letaky_bunka_styl("VO", "NC3-ANC", v, "finalni") == (
        (cp._LETAKY_BARVA[b], cp._LETAKY_TEXT[b]) if b else None), v
    assert cp._letaky_bunka_styl("VO", "NC3-ANC", v, "kontrolni") is None, v


def _cf_export(druh):
    """{hlavička: [(vzorec bez písmene sloupce, výplň, písmo)]} z exportu sestavy."""
    d = {"K2": "4A", "NC": 11, "NC3": 10, "ANC": 8, "NC3-ANC": 2}
    cp._letaky_pripad = lambda pid: {"id": pid, "druh": druh, "kanal": "VO", "nazev": "T",
                                     "cislo": "F00001"}
    cp._letaky_radky = lambda pid: [{"data_json": json.dumps(d), "nc3_anc": 2, "nc_anc": 0.1,
                                     "rozdil_korekce": None, "akcni_prirazka": None}]
    ws = openpyxl.load_workbook(io.BytesIO(cp._letaky_export_xlsx(1)[0])).active
    h = [c.value for c in ws[1]]
    assert ws.cell(2, h.index("NC3-ANC") + 1).number_format == (
        "0.00" if druh == "finalni" else "General")
    out = {}
    for rozsah in ws.conditional_formatting:
        pis = str(rozsah.sqref).split(":")[0].rstrip("0123456789")
        out.setdefault(ws[f"{pis}1"].value, []).extend(
            (r.formula[0].replace(f"{pis}2", "#"), r.dxf.fill.fgColor.rgb, r.dxf.font.color.rgb)
            for r in rozsah.rules)
    return out


cf = _cf_export("finalni")
assert len(cf["NC3-ANC"]) == 2 and cf["NC3-ANC"] == cf["NC3-ANC (Kč)"]
assert "NC3-ANC" in _cf_export("kontrolni")      # dopočítaný; sloupec ze sjetiny bez formátu

# Formát čísla: 2 místa, v gridu zůstává číslem (řazení); kontrolní sestava beze změny.
assert cp._letaky_bunka_hodnota("NC3-ANC", "1,499999999999", "finalni") == 1.5
assert cp._letaky_bunka_hodnota("NC3-ANC", None, "finalni") == ""
assert cp._letaky_bunka_hodnota("NC3-ANC", 0.0512) == 0.0512
assert ":valueFormatter" in cp._letaky_coldef_typ("NC3-ANC", "d_1", "finalni")
assert ":valueFormatter" not in cp._letaky_coldef_typ("NC3-ANC", "d_1")
print("OK")

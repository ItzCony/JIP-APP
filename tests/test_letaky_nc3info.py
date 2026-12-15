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
print("OK")

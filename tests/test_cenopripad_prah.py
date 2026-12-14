"""Samokontrola hranice marže (porovnani) bez DB. Spuštění z kořene repa: .venv/bin/python tests/test_cenopripad_prah.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cenopripad_vypocet as cp

MASTER = {"00000001": {"op": 0.0, "id": "", "nc": 100.0, "nc2": 0, "nc5": 0, "nc3": 0}}


def radek(pc, **kw):
    return cp.vyhodnot_pripad("porovnani", [{"kod_produktu": "1", "pc_bez_dph": pc}], MASTER, **kw)["radky"][0]


# Výchozí 3 % (ind. ceny i Oprava cen bez práva): 2/102 = 1,96 % → Chyba, 4/104 = 3,85 % → OK.
assert radek(102)["verdikt"] == cp.CHYBA and radek(102)["duvod"].endswith("< 3 %")
assert radek(104)["verdikt"] == cp.OK
# Právo cenopripad_oprava_marze0 (prah 0): 1,96 % i přesně 0 % → OK, záporná marže → Chyba.
assert radek(102, prah=0.0)["verdikt"] == cp.OK
assert radek(100, prah=0.0)["verdikt"] == cp.OK
assert radek(99, prah=0.0)["verdikt"] == cp.CHYBA and radek(99, prah=0.0)["duvod"].endswith("< 0 %")
print("OK")

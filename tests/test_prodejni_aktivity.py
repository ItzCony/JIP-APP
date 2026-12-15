"""Samokontrola auto-stavu aktivit bez DB. Spuštění z kořene repa: .venv/bin/python tests/test_prodejni_aktivity.py"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import prodejni_aktivity as P  # noqa: E402

DNES = datetime.date(2026, 6, 15)
VCERA, ZITRA = DNES - datetime.timedelta(days=1), DNES + datetime.timedelta(days=1)
A, U = '1 - aktivní', '2 - ukončeno-vyhodnotit'


def stav(aktivita, nakup_do=None, prodej_do=None, rucni=0):
    return P._novy_stav({'aktivita': aktivita, 'termin_nakupu_do': nakup_do,
                         'termin_prodeju_do': prodej_do, 'rucni_uzavreni': rucni}, DNES)


# 1 → 2: stačí jeden uplynulý termín; dnešek ještě platí.
assert stav(A, VCERA) == U
assert stav(A, ZITRA, VCERA) == U
assert stav(A, DNES, DNES) is None
assert stav(A) is None

# 2 → 1: jen s platným termínem a bez ručního uzavření.
assert stav(U, ZITRA) == A
assert stav(U, ZITRA, rucni=1) is None
assert stav(U) is None                 # ručně uzavřená bez termínu zůstane zavřená
assert stav(U, ZITRA, VCERA) is None   # jeden termín uplynul → zůstane ukončená

# Ostatní stavy se nikdy samy nemění.
assert stav('3 - vyhodnocená', VCERA) is None
assert stav('0 - budoucí', VCERA) is None

print('OK')

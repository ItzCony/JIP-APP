"""Samokontrola uložení uživatele s více odděleními bez DB.
Spuštění z kořene repa: .venv/bin/python tests/test_oddeleni_uzivatele.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_data  # noqa: E402


class Db:
    """Spojení i kurzor v jednom: drží jen oddělení a členství."""

    def __init__(self):
        self.oddeleni = {"Nákupčí": 1, "Asistentka": 2}
        self.clenstvi = set()
        self.radek = None

    def cursor(self, **_):
        return self

    def execute(self, sql, par=()):
        if sql.startswith("SELECT iduser FROM user"):
            self.radek = (7,)
        elif "INTO department (name)" in sql:
            self.oddeleni.setdefault(par[0], len(self.oddeleni) + 1)
        elif sql.startswith("SELECT iddepartment"):
            self.radek = (self.oddeleni[par[0]],)
        elif "INTO department_To_user" in sql:
            assert "IGNORE" in sql or par not in self.clenstvi, "duplicitní členství"
            self.clenstvi.add(par)

    def fetchone(self):
        return self.radek

    def commit(self):
        pass

    close = commit


def uloz(oddeleni):
    db = Db()
    intranet_data.get_db_connection = lambda: db
    vysledek = intranet_data.pridej_uprav_uzivatele(
        "a@x.cz", "A", "B", None, "Bez role", oddeleni, "", True, 160, 0)
    assert vysledek == (True, "OK"), vysledek
    assert set(db.oddeleni) == {"Nákupčí", "Asistentka"}, f"{oddeleni!r} založilo oddělení: {db.oddeleni}"
    return {odd for odd, _ in db.clenstvi}


assert uloz("Nákupčí,Asistentka") == {1, 2}
assert uloz("Nákupčí") == {1}
assert uloz("Bez oddělení,Nákupčí") == {1}
assert uloz("Nákupčí,Asistentka,Nákupčí") == {1, 2}
for prazdne in ("Bez oddělení", "", None):
    assert uloz(prazdne) == set(), prazdne
print("OK")

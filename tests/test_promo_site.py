"""Samokontrola Prodejní aktivity – sítě bez DB. Spuštění z kořene repa: .venv/bin/python tests/test_promo_site.py"""
import datetime
import io
import os
import sys
from decimal import Decimal

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import intranet_promo_site as M  # noqa: E402

D = Decimal

# --- Práva: office/analytik vidí Přehled, účetní jen Fakturaci, admin vše.
assert M.role(['promo_site_office'])['vidi_akce'] and not M.role(['promo_site_office'])['ucetni']
assert M.role(['promo_site_analytik'])['vidi_akce'] and not M.role(['promo_site_analytik'])['office']
assert not M.role(['promo_site_ucetni'])['vidi_akce'] and M.role(['promo_site_ucetni'])['vidi_fakt']
assert all(M.role(['vse']).values()) and all(M.role(['promo_site_admin']).values())
assert not M.ma_pristup([]) and not M.ma_pristup(['dodavatel_spravce'])

# --- Převody hodnot.
assert M._cislo('1 234,56 Kč') == D('1234.56') and M._cislo('') is None
assert M._mesic(1) == 1 and M._mesic(datetime.datetime(2026, 3, 1)) == 3 and M._mesic(12) == 12
assert M._kod_klic('02215101') == M._kod_klic(2215101)   # Excel zahodí úvodní nulu
for spatne in (('mesic', '13'), ('mesic', '1,5'), ('kc_mj', 'abc'), ('termin_od', '31.2.2026')):
    try:
        M.preved(*spatne)
    except ValueError:
        pass
    else:
        raise AssertionError(spatne)

ZAKLAD = {'mesic': 1, 'cislo_akce': '1/1/2026', 'odberatel': 'MOL', 'dodavatel': 'Kofola', 'kod': '1', 'nazev': 'x',
          'termin_od': '1.1.2026', 'termin_do': '31.1.2026', 'kc_mj': '1,5', 'email': 'a@b.cz'}
assert M.priprav_radek(ZAKLAD, 'akce')[1] == []
assert M.priprav_radek(dict(ZAKLAD, cislo_akce=''), 'ostatni')[1] == []          # list ostatní nemá číslo akce
assert M.priprav_radek(dict(ZAKLAD, cislo_akce=''), 'akce')[1] == ['Číslo akce: chybí']
assert M.priprav_radek(dict(ZAKLAD, email='bez-zavinace'), 'akce')[1] == ['e-mail pro odeslání akce: chybí @']
assert len(M.priprav_radek(dict(ZAKLAD, termin_od='1.2.2026'), 'akce')[1]) == 1    # od po do


# --- Import „vzor formulář akce“: oba listy, chybějící povinné pole = chyba, Vypočtená smí chybět.
def sesit(listy):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nazev, radky in listy.items():
        ws = wb.create_sheet(nazev)
        for r in radky:
            ws.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


H_AKCE = ['Měsíc', 'Číslo akce', 'Název odběratele', 'Dodavatel', 'Poznámka k akci', 'Kód zboží', 'Název zboží',
          'Termín trvání akce od', 'Termín trvání akce do', 'Zpětná kompenzace v Kč/MJ', 'e-mail pro odeslání akce']
H_OST = ['Měsíc', 'Název odběratele', 'Dodavatel', 'Kód zboží', 'Název zboží', 'Termín trvání od',
         'Termín trvání do', 'Zpětná kompenzace v Kč/MJ', 'e-mail pro odeslání akce']
OD, DO = datetime.datetime(2026, 1, 1), datetime.datetime(2026, 1, 31)
vzor = sesit({
    'kompenzace': [H_AKCE,
                   [1, '1/1/2026', 'MOL', 'Kofola', None, '02215101', 'Kofola PET 0,5', OD, DO, 1.2, 'a@b.cz'],
                   [1, '1/1/2026', 'MOL', 'Kofola', None, '02215102', 'Kofola PET 1,5', OD, DO, 2, 'a@b.cz'],
                   [None, '1/1/2026', 'MOL', 'Kofola', None, '02215103', 'Bez měsíce', OD, DO, 2, 'a@b.cz']],
    'kompenzace ostatní': [H_OST,
                           [OD, 'Delirest', 'Ecolab', '62020451', 'Assert 5l', OD, DO, -101.9451, 'x@y.com']],
})
radky, chyby = M.nacti_vzor(vzor)
assert len(radky) == 3, (radky, chyby)
assert radky[0]['cislo_akce'] == '1/1/2026' and radky[0]['kod'] == '02215101'
assert [r['list'] for r in radky].count('ostatni') == 1
assert len(chyby) == 1 and 'Měsíc' in chyby[0], chyby
ost = next(r for r in radky if r['list'] == 'ostatni')
assert ost['cislo_akce'] == '' and ost['kc_mj'] == D('-101.9451') and ost['termin_od'] == datetime.date(2026, 1, 1)

# --- Vkládací pole: řádek = Kód zboží, Název zboží, Kč/MJ (tab z Excelu nebo středník).
polozky = M.nacti_polozky_formulare('02215101\tKofola PET 0,5\t1,2\n\n2215102;Kofola 1,5;2')
assert [p[1]['kod'] for p in polozky] == ['02215101', '2215102']

# --- Párování kompenzace: kód bez úvodní nuly sedí, neznámý / zdvojený kód je chyba.
akce = [{'id': 1, 'kod': '02215101'}, {'id': 2, 'kod': '02215102'}, {'id': 3, 'kod': '777'}, {'id': 4, 'kod': '777'}]
vlozene, ch = M.nacti_kompenzaci('2215101\t1 500,50\n02215102;-20\n999\t5\n777\t1\n2215101\t3')
assert not ch, ch
zmeny, ch = M.sparuj_kompenzaci(akce, vlozene)
assert [(a['id'], c) for a, c in zmeny] == [(1, {'': D('1500.50')}), (2, {'': D('-20')})], zmeny
assert len(ch) == 3 and any('999' in c for c in ch) and any('777' in c for c in ch) and any('vícekrát' in c for c in ch)

# --- Kompenzace po pobočkách: kód, název i obojí je táž pobočka; překlep, duplicita a řádek se součtem jsou chyba.
PA, OL = '010 - Pardubice', '032 - Olomouc'
vlozene, ch = M.nacti_kompenzaci('Kód\tPobočka\tČástka\n2215101\t10\t50\n2215101\tolomouc\t60\n2215102\t010 - Pardubice\t5')
assert not ch and [v[1] for v in vlozene] == [PA, OL, PA], (vlozene, ch)
zmeny, ch = M.sparuj_kompenzaci(akce, vlozene)
assert not ch and [(a['id'], c) for a, c in zmeny] == [(1, {PA: D('50'), OL: D('60')}), (2, {PA: D('5')})], zmeny
assert 'není pobočka' in M.nacti_kompenzaci('2215101\tKofola\t50')[1][0]
for spatne in ('2215101\t10\t50\n2215101\tPardubice\t60', '2215101\t10\t50\n2215101\t50'):
    assert len(M.sparuj_kompenzaci(akce, M.nacti_kompenzaci(spatne)[0])[1]) == 1, spatne
xl = M.kompenzace_z_xlsx(sesit({'List1': [['Kód zboží', 'Název', 'Pobočka', 'Vypočtená částka'],
                                          ['02215101', 'Kofola', 10, 50.5], ['02215102', 'Kofola', None, 7]]}))
assert M.nacti_kompenzaci(xl) == ([('02215101', PA, D('50.50')), ('02215102', '', D('7'))], []), xl

# --- Fakturace: skupiny měsíc + odběratel + dodavatel, ruční kompenzace přebije součet, mimořádné jen z DB.
A = [
    {'id': 1, 'list': 'akce', 'mesic': 1, 'odberatel': 'MOL', 'dodavatel': 'Kofola', 'vypoctena': D('100')},
    {'id': 2, 'list': 'akce', 'mesic': 1, 'odberatel': 'mol', 'dodavatel': 'Kofola', 'vypoctena': D('50')},
    {'id': 3, 'list': 'akce', 'mesic': 2, 'odberatel': 'MOL', 'dodavatel': 'Kofola', 'vypoctena': None},
    {'id': 4, 'list': 'ostatni', 'mesic': 1, 'odberatel': 'Delirest', 'dodavatel': 'Ecolab', 'vypoctena': D('-5')},
]
zapis = M.radky_fakturace(A, [], 2026, 'zapis')
assert [(r['mesic'], r['soucet'], r['ids']) for r in zapis] == [(1, D('150'), [1, 2]), (2, None, [3])], zapis
k_unor = zapis[1]['klic']
F = [{'id': 9, 'klic': k_unor, 'druh': 'zapis', 'mesic': 2, 'odberatel': 'MOL', 'dodavatel': 'Kofola',
      'kompenzace': D('42'), 'cislo_ood': 'OOD-1', 'poznamka': ''},
     {'id': 10, 'klic': 'osirely', 'druh': 'zapis', 'mesic': 3, 'odberatel': 'X', 'dodavatel': 'Y',
      'kompenzace': None, 'cislo_ood': 'OOD-2', 'poznamka': ''},
     {'id': 11, 'klic': 'm1', 'druh': 'mim', 'mesic': 5, 'odberatel': 'Z', 'dodavatel': 'W',
      'kompenzace': D('7'), 'cislo_ood': '', 'poznamka': 'ruční'}]
zapis = M.radky_fakturace(A, F, 2026, 'zapis')
unor = next(r for r in zapis if r['mesic'] == 2)
assert unor['kompenzace'] == D('42') and not unor['auto'] and unor['cislo_ood'] == 'OOD-1'
assert any(r['fid'] == 10 for r in zapis)                       # zápis účetní nezmizí
assert [r['ids'] for r in M.radky_fakturace(A, F, 2026, 'ost')] == [[4]]
assert [r['fid'] for r in M.radky_fakturace(A, F, 2026, 'mim')] == [11]

# --- Rozpad pobočky = kontingence nad Přehledem akcí, částka bez poboček jde do „Bez pobočky“.
def pol(id_, cislo, castka, odb='MOL', list_='akce'):
    return {'id': id_, 'list': list_, 'cislo_akce': cislo, 'odberatel': odb, 'dodavatel': 'Kofola', 'mesic': 1,
            'termin_do': datetime.date(2026, 3, 31), 'vypoctena': castka}


data = M.rozpad_pobocek(
    [pol(1, 'a1', D('300')), pol(2, 'a1', D('10')), pol(3, 'a3', D('9')), pol(4, 'a4', None),
     pol(5, '', D('4'), list_='ostatni'), pol(6, '', D('8'), odb='OMV', list_='ostatni')],
    {1: {PA: D('50'), OL: D('60')}, 2: {PA: D('10')}, 4: {PA: D('5')}, 5: {OL: D('4')}})
pob, kont = M.kontingence(data)
assert pob == [PA, OL, M.BEZ_POBOCKY] and {x['mesic'] for x in kont} == {1}, (pob, kont)
assert {x['akce']: (dict(x['pobocky']), x['celkem']) for x in kont} == {
    'a1': ({PA: D('60'), OL: D('60'), M.BEZ_POBOCKY: D('190')}, D('310')),
    'a3': ({M.BEZ_POBOCKY: D('9')}, D('9')), '': ({OL: D('4')}, D('4'))}, kont

# --- Exporty se dají otevřít a mají správné listy.
wb = openpyxl.load_workbook(io.BytesIO(M.xlsx_vzor()))
assert len(wb.sheetnames) == 2, wb.sheetnames
A2 = [dict(a, cislo_akce='', kod='1', nazev='n', termin_od=datetime.date(2026, 1, 1),
           termin_do=datetime.date(2026, 1, 31), kc_mj=D('1'), email='a@b.cz', rok=2026) for a in A]
wb = openpyxl.load_workbook(io.BytesIO(M.xlsx_fakturace(2026, A2, F, data)))
assert wb.sheetnames == ['zápis_2026', 'zápis_OST._2026', 'zápis_mimořádné_2026', 'Rozpad_pobočky_2026',
                         'data'], wb.sheetnames
z = list(wb['zápis_2026'].iter_rows(values_only=True))
assert list(z[0]) == list(M.POLE_FAKT.values()), z[0]
# hlavička + leden (součet 150) + únor (ruční 42) + osiřelý zápis s Č.OOD (akce zmizela, zápis účetní zůstává)
assert z[1:] == [(1, 'MOL', 'Kofola', 150, None, None), (2, 'MOL', 'Kofola', 42, 'OOD-1', None),
                 (3, 'X', 'Y', None, 'OOD-2', None)], z
r = list(wb['Rozpad_pobočky_2026'].iter_rows(values_only=True))
assert r[0][4:] == (PA, OL, M.BEZ_POBOCKY, 'Celkový součet') and r[-1][-1] == 323, r
wb = openpyxl.load_workbook(io.BytesIO(M.xlsx_prehled(2026, A2)))
assert len(wb.sheetnames) == 2

print('OK')

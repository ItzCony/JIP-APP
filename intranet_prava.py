import re as _re

# ==========================================
# --- ZÁKLADNÍ STATICKÁ PRÁVA (STRUKTUROVANÁ) ---
# ==========================================
ZAKLADNI_PRAVA = {
    'vse': {'kategorie': 'Administrace portálu', 'nazev': 'Plný přístup (SuperAdmin)', 'popis': 'Má neomezená práva na všechno. Ignoruje ostatní omezení.', 'ikona': 'local_police'},
    'uzivatele': {'kategorie': 'Administrace portálu', 'nazev': 'Správa uživatelů', 'popis': 'Může zakládat uživatele, měnit hesla, práva a oddělení.', 'ikona': 'manage_accounts'},
    'mysql': {'kategorie': 'Administrace portálu', 'nazev': 'Nastavení portálu', 'popis': 'Může měnit globální nastavení, zapínat moduly a e-maily.', 'ikona': 'dns'},
    'dlazdice': {'kategorie': 'Administrace portálu', 'nazev': 'Úprava dlaždic', 'popis': 'Může přejmenovávat dlaždice na hlavní nástěnce.', 'ikona': 'dashboard_customize'},
    'admin_logy': {'kategorie': 'Administrace portálu', 'nazev': 'Audit Log', 'popis': 'Vidí historii aktivity a kliknutí všech uživatelů.', 'ikona': 'history'},

    'dlazdice_dochazka_zaklad': {'kategorie': 'Docházka', 'nazev': 'Přístup do Docházky', 'popis': 'Uživatel vidí dlaždici Docházka a může modul otevřít.', 'ikona': 'event'},
    'dochazka_zadosti': {'kategorie': 'Docházka', 'nazev': 'Zadávat žádosti o volno', 'popis': 'Umožňuje uživateli vytvořit si vlastní žádost v kalendáři.', 'ikona': 'edit_calendar'},
    'dochazka_email': {'kategorie': 'Docházka', 'nazev': 'Vypnout maily o schválení', 'popis': 'Může si v profilu vypnout e-mailová upozornění.', 'ikona': 'mark_email_read'},
    'dochazka_mazani': {'kategorie': 'Docházka', 'nazev': 'Smazat jakoukoliv žádost', 'popis': 'Může nevratně odstranit libovolnou žádost v celém systému!', 'ikona': 'delete_forever'},
    'dochazka_schvalovat_sebe': {'kategorie': 'Docházka', 'nazev': 'Schválit sám sebe', 'popis': 'Je-li schvalovatel, může si potvrdit vlastní volno bez asistence nadřízeného.', 'ikona': 'how_to_reg'},
    'dochazka_admin': {'kategorie': 'Docházka', 'nazev': 'Super-Schvalovatel', 'popis': 'Může schválit volno KOMUKOLIV v celé firmě, i napříč odděleními.', 'ikona': 'verified'},

    'slozky_vse': {'kategorie': 'Složky a Evidence', 'nazev': 'Vidí všechny složky oddělení', 'popis': 'Má přístup do záznamů všech oddělení.', 'ikona': 'folder_shared'},
    'kalendar_vse': {'kategorie': 'Složky a Evidence', 'nazev': 'Vidí všechny v kalendáři', 'popis': 'V globálním kalendáři vidí všechny lidi z celé firmy.', 'ikona': 'calendar_month'},

    'tisk_vse': {'kategorie': 'Práva k Exportům', 'nazev': 'Tisk: Všechny typy volna', 'popis': 'Umožňuje exportovat všechny druhy absencí do Excelu.', 'ikona': 'print'},
    'tisk_odd_vse': {'kategorie': 'Práva k Exportům', 'nazev': 'Tisk: Všechna oddělení', 'popis': 'Umožňuje exportovat docházku do Excelu za jakékoliv oddělení.', 'ikona': 'print'},
    'ikos_export': {'kategorie': 'Práva k Exportům', 'nazev': 'IKOS Export', 'popis': 'Může stáhnout IKOS export všech typů volna (os.č. / datum od–do / čas od–do / druh volna) za celou firmu.', 'ikona': 'output'},

    'porovnani_vse': {'kategorie': 'Porovnání dovolené', 'nazev': 'Porovnání: Všechna oddělení', 'popis': 'Může otevřít porovnání CSV zůstatků dovolené pro celou firmu.', 'ikona': 'compare'},

    'kviz': {'kategorie': 'Modul Kvíz', 'nazev': 'Přístup do Kvízu', 'popis': 'Může otevřít modul Zkouškový Kvíz.', 'ikona': 'school'},
    'vystup_osobni': {'kategorie': 'Modul Kvíz', 'nazev': 'Kvíz: Osobní výsledky', 'popis': 'Vidí v exportech jen vlastní absolvované testy.', 'ikona': 'assessment'},
    'vystup_vse': {'kategorie': 'Modul Kvíz', 'nazev': 'Kvíz: Všechny výsledky', 'popis': 'Může exportovat výsledky testů za celou firmu.', 'ikona': 'insights'},
    'kviz_hoste': {'kategorie': 'Modul Kvíz', 'nazev': 'Kvíz: Generování přístupů', 'popis': 'Může vygenerovat časově omezené odkazy do kvízu (včetně volby OZ/ASM) pro zkoušené osoby.', 'ikona': 'key'},

    'veletrh_pristup':    {'kategorie': 'Modul Veletrh', 'nazev': 'Základní přístup (Čtení)',  'popis': 'Vidí mapu, ceník a seznam stánků. Nemůže je upravovat.',                           'ikona': 'visibility'},
    'veletrh_komentator': {'kategorie': 'Modul Veletrh', 'nazev': 'Komentátor zákazníků',      'popis': 'Může přidávat zákazníky do evidence veletrhu. Nemůže upravovat ani mazat.',     'ikona': 'person_add'},
    'veletrh_uzivatel':   {'kategorie': 'Modul Veletrh', 'nazev': 'Rezervace stánků',          'popis': 'Může vyplňovat údaje stánků, měnit velikost a připojení.',                       'ikona': 'edit_note'},
    'veletrh_admin':      {'kategorie': 'Modul Veletrh', 'nazev': 'Plná správa Veletrhu',      'popis': 'Může mazat cizí stánky, podepisovat smlouvy a stahovat Wordy.',                  'ikona': 'gavel'},

    'ucetni_pristup': {'kategorie': 'Účetní pohledy', 'nazev': 'Exporty (Účtárna)', 'popis': 'Speciální přístupy k detailním exportům pro mzdy.', 'ikona': 'account_balance'},
    'import_dovolene': {'kategorie': 'Účetní pohledy', 'nazev': 'Import dovolené', 'popis': 'Může nahrávat Excel s reálnými zůstatky dovolené, které se párují na osobní číslo zaměstnance.', 'ikona': 'upload_file'},

    'znacky_uzivatel': {'kategorie': 'Modul Značky', 'podskupina': 'Produkt', 'nazev': 'Uživatel hlasování', 'popis': 'Může hlasovat, psát poznámky a zobrazovat případy, ke kterým byl přizván.', 'ikona': 'how_to_vote'},
    'znacky_spravce': {'kategorie': 'Modul Značky', 'podskupina': 'Produkt', 'nazev': 'Správce hlasování', 'popis': 'Zadává případy, vybírá hlasující a dědí práva uživatele.', 'ikona': 'manage_accounts'},

    'znacky_provoz_uzivatel': {'kategorie': 'Modul Značky', 'podskupina': 'Provoz', 'nazev': 'Uživatel hlasování', 'popis': 'Může hlasovat, psát poznámky a zobrazovat vše v modulu Značky Provoz.', 'ikona': 'how_to_vote'},
    'znacky_provoz_spravce':  {'kategorie': 'Modul Značky', 'podskupina': 'Provoz', 'nazev': 'Správce hlasování', 'popis': 'Zadává případy ke schválení a dědí práva uživatele v modulu Značky Provoz.', 'ikona': 'manage_accounts'},

    'prodej_akt_ctenar':       {'kategorie': 'Modul Prodejní aktivity', 'nazev': 'Čtenář', 'popis': 'Může otevřít modul a číst všechny záznamy prodejních aktivit. Nemůže nic editovat.', 'ikona': 'visibility'},
    'prodej_akt_zadavatel':    {'kategorie': 'Modul Prodejní aktivity', 'nazev': 'Zadavatel', 'popis': 'Zakládá nové aktivity a zapisuje pole nákupčího: dodavatel, termíny, kompenzace, kódy zboží…', 'ikona': 'edit_note'},
    'prodej_akt_ucetni':       {'kategorie': 'Modul Prodejní aktivity', 'nazev': 'Komentátor účetní', 'popis': 'Zapisuje pouze 3 účetní sloupce: částka bez DPH, číslo dokladu, proúčtoval provozovnám.', 'ikona': 'receipt_long'},
    'prodej_akt_ao':           {'kategorie': 'Modul Prodejní aktivity', 'nazev': 'Komentátor AO', 'popis': 'Zapisuje výhradně sloupec „Stav AO".', 'ikona': 'rate_review'},
    'prodej_akt_schvalovatel': {'kategorie': 'Modul Prodejní aktivity', 'nazev': 'Schvalovatel', 'popis': 'Plná správa: edituje vše včetně stavu aktivity, jako jediný maže záznamy.', 'ikona': 'verified'},

    'narozeniny_zobrazeni': {'kategorie': 'Modul Narozeniny', 'nazev': 'Zobrazení přehledu', 'popis': 'Může otevřít modul Narozeniny a prohlížet přehled nadcházejících narozenin.', 'ikona': 'cake'},
    'narozeniny_sprava': {'kategorie': 'Modul Narozeniny', 'nazev': 'Správa databáze', 'popis': 'Může nahrávat a mazat CSV databázi narozenin. Zahrnuje přístup k přehledu narozenin.', 'ikona': 'manage_accounts'},

    'smeny_zobrazit': {'kategorie': 'Modul Plánování směn', 'nazev': 'Zobrazení vlastních směn', 'popis': 'Může otevřít modul Plánování směn a vidět své přiřazené směny.', 'ikona': 'calendar_month'},
    'smeny_vedouci':  {'kategorie': 'Modul Plánování směn', 'nazev': 'Vedoucí plánování', 'popis': 'Může vytvářet, upravovat a mazat směny v odděleních, jejichž je členem. Vidí všechny zaměstnance daného oddělení a může jim přiřazovat směny.', 'ikona': 'edit_calendar'},
    'smeny_admin': {'kategorie': 'Modul Plánování směn', 'nazev': 'Správce plánování', 'popis': 'Může spravovat skupiny, vytvářet a upravovat směny ve všech skupinách.', 'ikona': 'manage_accounts'},

    'nastenkove_schvalovani': {'kategorie': 'Modul Komunikační portál', 'nazev': 'Schvalovatel místností', 'popis': 'Může schvalovat, zamítat a vracet žádosti o vytvoření nových místností na Komunikačním portálu JIP.', 'ikona': 'approval'},

    'planogram_admin':   {'kategorie': 'Modul Plánogram tabáku', 'nazev': 'Správce plánogramu', 'popis': 'Plná správa plánogramu: vytváření, úpravy a mazání políček, slučování buněk, správa poboček, rozesílání aktualizací. Zahrnuje i právo nahlížení a komentování.', 'ikona': 'grid_on'},
    'planogram_pristup': {'kategorie': 'Modul Plánogram tabáku', 'nazev': 'Nahlížení a komentáře', 'popis': 'Může otevřít plánogram tabákových výrobků, prohlížet rozmístění a přidávat komentáře. Nemůže nic upravovat.', 'ikona': 'visibility'},

    'ochutnavky_admin':   {'kategorie': 'Modul Ochutnávky MO a CC', 'nazev': 'Zápis – Nákup Office', 'popis': 'Pro nákupčí: zadávání, úprava a mazání akcí, výběr provozoven a rozesílání oznámení o aktualizaci. Může také chatovat a přidávat k akcím poznámky a přílohy. Zahrnuje i právo nahlížení.', 'ikona': 'restaurant'},
    'ochutnavky_pristup': {'kategorie': 'Modul Ochutnávky MO a CC', 'nazev': 'Čtenář (supervizoři)', 'popis': 'Může otevřít přehled ochutnávek, filtrovat podle provozoven a období, chatovat a přidávat k akcím poznámky a přílohy (foto, PDF), exportovat seznam do PDF. Nemůže zadávat, upravovat ani mazat akce.', 'ikona': 'visibility'},

    'ukolovnik_admin':      {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Administrátor',              'popis': 'Plný přístup do celého modulu — vidí všechny úkoly, porady a projekty bez ohledu na přiřazení. Zahrnuje všechna práva níže.', 'ikona': 'gavel'},
    'ukolovnik_porady':     {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Porady a zápisy',     'popis': 'Vidí záložku Porady a zápisy a může procházet porady, ke kterým je přiřazen.', 'ikona': 'meeting_room'},
    'ukolovnik_porady_zadat':   {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Porady: Zakládat porady',          'popis': 'Může vytvářet nové porady. Vyžaduje také právo „Sekce: Porady a zápisy".', 'ikona': 'add_circle'},
    'ukolovnik_porady_vsichni': {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Porady: Vidět všechny uživatele', 'popis': 'V polích Moderátor, Zapisovatel a Účastníci vidí všechny uživatele. Bez tohoto práva se zobrazují pouze vedoucí oddělení.', 'ikona': 'groups'},
    'ukolovnik_ukoly':               {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Úkoly',                       'popis': 'Vidí záložku Zadávání úkolů a přehled úkolů a může spravovat přidělené úkoly.', 'ikona': 'task_alt'},
    'ukolovnik_ukoly_zadat_sobe':    {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Úkoly: Zadávat úkoly jen sobě',     'popis': 'Může vytvořit nový úkol — přiřadit jej může pouze sám sobě. Výběr oddělení se nezobrazí.', 'ikona': 'person'},
    'ukolovnik_ukoly_zadat_oddeleni':{'kategorie': 'Modul Porady a úkoly', 'nazev': 'Úkoly: Zadávat úkoly v oddělení',  'popis': 'Může vytvořit nový úkol a přiřadit jej komukoliv ve svém oddělení. Výběr oddělení se nezobrazí.', 'ikona': 'group'},
    'ukolovnik_ukoly_oddeleni_vse':  {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Úkoly: Vidět všechny úkoly v oddělení', 'popis': 'V přehledu a kalendáři vidí úkoly všech členů svého oddělení (jen ke čtení). Měnit stav a přehazovat může i nadále jen své úkoly.', 'ikona': 'visibility'},
    'ukolovnik_kalendar':   {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Kalendář',            'popis': 'Vidí záložku Kalendář s přehledem úkolů a porad v čase.', 'ikona': 'calendar_month'},
    'ukolovnik_kapacita':   {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Kapacita oddělení',  'popis': 'Vidí záložku Kapacita oddělení s přehledem vytížení a Gantt diagramem.', 'ikona': 'groups'},
    'ukolovnik_projekty':   {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Projekty',            'popis': 'Vidí záložku Projekty a může pracovat na přiřazených projektech.', 'ikona': 'rocket_launch'},
    'ukolovnik_statistika': {'kategorie': 'Modul Porady a úkoly', 'nazev': 'Sekce: Statistika',          'popis': 'Vidí záložku Statistika s výkonnostními přehledy.', 'ikona': 'bar_chart'},

    'vysledky_ao':     {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Komentátor AO',      'popis': 'Plný přístup ke všem pobočkám: může číst a zadávat data do všech záložek včetně Podrobných nákladů.', 'ikona': 'gavel'},
    'vysledky_ucetni': {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Účetní hlavní',      'popis': 'Vidí všechny záložky všech poboček (čtení) a může zapisovat a měnit data v záložce Podrobné náklady.', 'ikona': 'receipt_long'},
    'vysledky_ucetni_bezna': {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Účetní běžná',  'popis': 'Vidí dlaždice poboček a stavový panel; v detailu pobočky pouze záložku Podrobné náklady (vč. Porovnání) – jen pro čtení. Nevidí Obraty/Zisk ani Tabulku nákladů.', 'ikona': 'visibility'},
    'vysledky_majitel': {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Majitel – přehled',  'popis': 'Vidí dlaždici „Přehled poboček" se srovnávací tabulkou všech poboček (rok i měsíc přepínatelně) a má přístup do všech poboček – pouze pro čtení.', 'ikona': 'leaderboard'},

    'vysledky_pobocka_pardubice':       {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Pardubice',        'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Pardubice. Pouze pro čtení.',        'ikona': 'store'},
    'vysledky_pobocka_praha':           {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Praha',            'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Praha. Pouze pro čtení.',            'ikona': 'store'},
    'vysledky_pobocka_jilemnice':       {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Jilemnice',        'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Jilemnice. Pouze pro čtení.',        'ikona': 'store'},
    'vysledky_pobocka_most':            {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Most',             'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Most. Pouze pro čtení.',             'ikona': 'store'},
    'vysledky_pobocka_liberec':         {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Liberec',          'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Liberec. Pouze pro čtení.',          'ikona': 'store'},
    'vysledky_pobocka_hodonin':         {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Hodonín',          'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Hodonín. Pouze pro čtení.',          'ikona': 'store'},
    'vysledky_pobocka_winelife':        {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Winelife',         'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Winelife. Pouze pro čtení.',         'ikona': 'store'},
    'vysledky_pobocka_zlin':            {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Zlín',             'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Zlín. Pouze pro čtení.',             'ikona': 'store'},
    'vysledky_pobocka_ostrava':         {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Ostrava',          'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Ostrava. Pouze pro čtení.',          'ikona': 'store'},
    'vysledky_pobocka_olomouc':         {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Olomouc',          'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Olomouc. Pouze pro čtení.',          'ikona': 'store'},
    'vysledky_pobocka_ceske_budejovice':{'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: České Budějovice', 'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky České Budějovice. Pouze pro čtení.', 'ikona': 'store'},
    'vysledky_pobocka_plzen':           {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Plzeň',            'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Plzeň. Pouze pro čtení.',            'ikona': 'store'},
    'vysledky_pobocka_horsovsky_tyn':   {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Horšovský Týn',   'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Horšovský Týn. Pouze pro čtení.',   'ikona': 'store'},
    'vysledky_pobocka_nova_role':       {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Nová Role',        'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Nová Role. Pouze pro čtení.',        'ikona': 'store'},
    'vysledky_pobocka_bourarna':        {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Bourárna',         'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Bourárna (015). Pouze pro čtení.',   'ikona': 'store'},
    'vysledky_pobocka_kamiony':         {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Kamiony',          'popis': 'VO vedoucí – vidí pouze dlaždici a data pobočky Kamiony (090). Pouze pro čtení.',    'ikona': 'store'},
    'vysledky_pobocka_prefakturace':    {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Přefakturace',     'popis': 'VO vedoucí – vidí pouze dlaždici a data Přefakturace. Pouze pro čtení.',             'ikona': 'store'},
    'vysledky_pobocka_ostatni_provozy': {'kategorie': 'Modul Výsledky poboček', 'nazev': 'Čtenář: Ostatní provozy',  'popis': 'VO vedoucí – vidí pouze dlaždici a data Ostatních provozů (Praha-Becher, Lípa, restaurace, gastro, Supervizor, Údržba…). Pouze pro čtení.', 'ikona': 'store'},

    'sankce_analytik': {'kategorie': 'Modul Sankce', 'nazev': 'Analytik (import)', 'popis': 'Importuje list DATA do obou sestav (Zamítnuté dodávky i Sankce k vystavení) a nastavuje/zamyká výchozí filtr období pro všechny.', 'ikona': 'upload_file'},
    'sankce_ucetni':   {'kategorie': 'Modul Sankce', 'nazev': 'Účtárna (Sankce k vystavení)', 'popis': 'Vidí sestavu „Sankce k vystavení", mění stav řádků (nevyfakturováno / rozpracováno / vyfakturováno) a píše poznámky. Každá změna se zaznamenává (očičko).', 'ikona': 'receipt_long'},
    'sankce_nakup':    {'kategorie': 'Modul Sankce', 'nazev': 'Nákup (Zamítnuté dodávky)', 'popis': 'Vidí sestavu „Zamítnuté dodávky dodavatelem" a může u řádků psát poznámky. Každá změna se zaznamenává (očičko).', 'ikona': 'shopping_cart'},
    'sankce_ctenar':   {'kategorie': 'Modul Sankce', 'nazev': 'Čtenář (všechny sestavy)', 'popis': 'Vidí sestavy Zamítnuté dodávky, Sankce k vystavení i Nedodávky pouze pro čtení – může filtrovat, řadit, exportovat a psát do diskuze (bublina 💬). Nemůže editovat buňky, importovat ani mazat data.', 'ikona': 'visibility'},
    'sankce_vedouci_pobocky': {'kategorie': 'Modul Sankce', 'nazev': 'Vedoucí pobočky (Nedodávky)', 'popis': 'Vidí pouze dlaždici „Nedodávky dod. k vyjádření" – všechny řádky, souhrn i kontingenční tabulku včetně vyjádření nákupčích a Unibrands, jen pro čtení. Může filtrovat, řadit a exportovat, nemůže nic zapisovat.', 'ikona': 'storefront'},

    # Tikety (workflow „předáno na nákup / provoz") — podskupiny, ať se seznam práv nezaplevelí.
    'sankce_tiket_provoz':    {'kategorie': 'Modul Sankce', 'podskupina': 'Tikety', 'nazev': 'Tiket: Provoz', 'popis': 'Dostává tikety předané na provoz a rozhoduje u nich Fakturovat / Stornovat.', 'ikona': 'engineering'},
    'sankce_tiket_kontrola':  {'kategorie': 'Modul Sankce', 'podskupina': 'Tikety', 'nazev': 'Tiket: Druhotná kontrola storna', 'popis': 'Schvaluje (palec nahoru) nebo vrací (palec dolů) požadavky na STORNOVÁNÍ sankce. Bez tohoto schválení se řádky nestornují.', 'ikona': 'thumbs_up_down'},
    'sankce_tiket_tvrde_storno': {'kategorie': 'Modul Sankce', 'podskupina': 'Tikety', 'nazev': 'Tiket: Tvrdé storno', 'popis': 'Storno bez druhotné kontroly: řádky přejdou rovnou na „Nevyfakturovat" a nikomu se neposílá e-mail.', 'ikona': 'gavel'},
    'sankce_tiket_unibrands': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tikety – Unibrands', 'popis': 'Vidí pouze dlaždici „Nedodávky dod. k vyjádření" a smí tam zapisovat do sloupce „Vyjádření Unibrands" u dodavatele UNIBRANDS („Vyjádření nákupčího" jen čte). Žádné jiné sestavy ani tikety.', 'ikona': 'edit_note'},
    'sankce_tiket_dr': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí DR', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího DR.', 'ikona': 'assignment_ind'},
    'sankce_tiket_sk': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí SK', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího SK.', 'ikona': 'assignment_ind'},
    'sankce_tiket_ck': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí CK', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího CK.', 'ikona': 'assignment_ind'},
    'sankce_tiket_vi': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí VI', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího VI.', 'ikona': 'assignment_ind'},
    'sankce_tiket_lt': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí LT', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího LT.', 'ikona': 'assignment_ind'},
    'sankce_tiket_np': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí NP', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího NP.', 'ikona': 'assignment_ind'},
    'sankce_tiket_rd': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí RD', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího RD.', 'ikona': 'assignment_ind'},
    'sankce_tiket_hv': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí HV', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího HV.', 'ikona': 'assignment_ind'},
    'sankce_tiket_up': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí UP', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího UP.', 'ikona': 'assignment_ind'},
    'sankce_tiket_ko': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí KO', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího KO.', 'ikona': 'assignment_ind'},
    'sankce_tiket_ml': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí ML', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího ML.', 'ikona': 'assignment_ind'},
    'sankce_tiket_mr': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí MR', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího MR.', 'ikona': 'assignment_ind'},
    'sankce_tiket_oz': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí OZ', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího OZ.', 'ikona': 'assignment_ind'},
    'sankce_tiket_vn': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: nákupčí VN (vedoucí nákupu)', 'popis': 'Vidí a řeší tikety sankcí s kódem nákupčího VN.', 'ikona': 'assignment_ind'},
    'sankce_tiket_vsichni_nakupci': {'kategorie': 'Modul Sankce', 'podskupina': 'Nákupčí (tikety)', 'nazev': 'Tiket: všichni nákupčí', 'popis': 'Vidí a řeší tikety sankcí všech nákupčích (DR … OZ) — jako by měl všechny kódy kromě VN. Týká se jen tiketů (Nedodávky ne). Upozornění na nové tikety nedostává.', 'ikona': 'groups'},

    # -- Modul Monitor - každý monitor je samostatná podsekce (viz MONITORY v intranet_monitory.py) --
    'monitor_kupi_ctenar':   {'kategorie': 'Modul Monitor', 'podskupina': 'KUPI', 'nazev': 'Čtenář - KUPI', 'popis': 'Vidí sestavu monitoru KUPI, může filtrovat, řadit a exportovat. NEsmí psát vyjádření ani nahrávat data.', 'ikona': 'visibility'},
    'monitor_kupi_zadatel':  {'kategorie': 'Modul Monitor', 'podskupina': 'KUPI', 'nazev': 'Vyjádření - KUPI', 'popis': 'Vše co čtenář + píše vyjádření k řádkům monitoru KUPI (zápis se propíše do všech označených řádků).', 'ikona': 'edit_note'},
    'monitor_kupi_admin':    {'kategorie': 'Modul Monitor', 'podskupina': 'KUPI', 'nazev': 'Správce - KUPI', 'popis': 'Vše co Vyjádření + nahrává týdenní sestavu KUPI a smí mazat data (nevratné, včetně vyjádření).', 'ikona': 'local_police'},
    'monitor_kupi_vkladatel': {'kategorie': 'Modul Monitor', 'podskupina': 'KUPI', 'nazev': 'Vkladatel dat - KUPI', 'popis': 'Smí POUZE nahrát sestavu KUPI. NEVIDÍ žádná data — nefiltruje, neexportuje, nepíše vyjádření a nemaže.', 'ikona': 'upload_file'},

    'monitor_makro_ctenar':  {'kategorie': 'Modul Monitor', 'podskupina': 'MAKRO', 'nazev': 'Čtenář - MAKRO', 'popis': 'Vidí sestavy monitoru MAKRO (listy makro-akce i makro-ceny), může filtrovat, řadit a exportovat. NEsmí psát vyjádření ani nahrávat data.', 'ikona': 'visibility'},
    'monitor_makro_zadatel': {'kategorie': 'Modul Monitor', 'podskupina': 'MAKRO', 'nazev': 'Vyjádření - MAKRO', 'popis': 'Vše co čtenář + píše vyjádření k řádkům monitoru MAKRO.', 'ikona': 'edit_note'},
    'monitor_makro_admin':   {'kategorie': 'Modul Monitor', 'podskupina': 'MAKRO', 'nazev': 'Správce - MAKRO', 'popis': 'Vše co Vyjádření + nahrává sestavu MAKRO a smí mazat data (nevratné, včetně vyjádření).', 'ikona': 'local_police'},
    'monitor_makro_vkladatel': {'kategorie': 'Modul Monitor', 'podskupina': 'MAKRO', 'nazev': 'Vkladatel dat - MAKRO', 'popis': 'Smí POUZE nahrát sestavu MAKRO. NEVIDÍ žádná data — nefiltruje, neexportuje, nepíše vyjádření a nemaže.', 'ikona': 'upload_file'},

    'monitor_vo_ctenar':     {'kategorie': 'Modul Monitor', 'podskupina': 'VO letáky', 'nazev': 'Čtenář - VO letáky', 'popis': 'Vidí sestavu monitoru VO letáky, může filtrovat, řadit a exportovat. NEsmí psát vyjádření ani nahrávat data.', 'ikona': 'visibility'},
    'monitor_vo_zadatel':    {'kategorie': 'Modul Monitor', 'podskupina': 'VO letáky', 'nazev': 'Vyjádření - VO letáky', 'popis': 'Vše co čtenář + píše vyjádření k řádkům monitoru VO letáky.', 'ikona': 'edit_note'},
    'monitor_vo_admin':      {'kategorie': 'Modul Monitor', 'podskupina': 'VO letáky', 'nazev': 'Správce - VO letáky', 'popis': 'Vše co Vyjádření + nahrává sestavu VO letáky a smí mazat data (nevratné, včetně vyjádření).', 'ikona': 'local_police'},
    'monitor_vo_vkladatel': {'kategorie': 'Modul Monitor', 'podskupina': 'VO letáky', 'nazev': 'Vkladatel dat - VO letáky', 'popis': 'Smí POUZE nahrát sestavu VO letáky. NEVIDÍ žádná data — nefiltruje, neexportuje, nepíše vyjádření a nemaže.', 'ikona': 'upload_file'},

    'monitor_tamda_ctenar':  {'kategorie': 'Modul Monitor', 'podskupina': 'TAMDA', 'nazev': 'Čtenář - TAMDA', 'popis': 'Vidí sestavu monitoru TAMDA, může filtrovat, řadit a exportovat. NEsmí psát vyjádření ani nahrávat data.', 'ikona': 'visibility'},
    'monitor_tamda_zadatel': {'kategorie': 'Modul Monitor', 'podskupina': 'TAMDA', 'nazev': 'Vyjádření - TAMDA', 'popis': 'Vše co čtenář + píše vyjádření k řádkům monitoru TAMDA.', 'ikona': 'edit_note'},
    'monitor_tamda_admin':   {'kategorie': 'Modul Monitor', 'podskupina': 'TAMDA', 'nazev': 'Správce - TAMDA', 'popis': 'Vše co Vyjádření + nahrává sestavu TAMDA a smí mazat data (nevratné, včetně vyjádření).', 'ikona': 'local_police'},
    'monitor_tamda_vkladatel': {'kategorie': 'Modul Monitor', 'podskupina': 'TAMDA', 'nazev': 'Vkladatel dat - TAMDA', 'popis': 'Smí POUZE nahrát sestavu TAMDA. NEVIDÍ žádná data — nefiltruje, neexportuje, nepíše vyjádření a nemaže.', 'ikona': 'upload_file'},
    # iTesco je jen archiv (import + export za období) — vyjádření ani mazání nemá.
    'monitor_itesco_ctenar':  {'kategorie': 'Modul Monitor', 'podskupina': 'iTesco', 'nazev': 'Čtenář - iTesco', 'popis': 'Exportuje archiv iTesco za zvolené období. NEsmí nahrávat data.', 'ikona': 'visibility'},
    'monitor_itesco_admin':   {'kategorie': 'Modul Monitor', 'podskupina': 'iTesco', 'nazev': 'Správce - iTesco', 'popis': 'Nahrává soubory iTesco do archivu a exportuje je za zvolené období.', 'ikona': 'local_police'},
    'monitor_itesco_vkladatel': {'kategorie': 'Modul Monitor', 'podskupina': 'iTesco', 'nazev': 'Vkladatel dat - iTesco', 'popis': 'Smí POUZE nahrát soubor iTesco. NEVIDÍ žádná data — neexportuje.', 'ikona': 'upload_file'},

    # -- Modul Zalistovací komise - listy Sumarizace / Změna K2 / Delist, zápis jen do zelených sloupců --
    'zalistovaci_offnakup':   {'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Role komise', 'nazev': 'Komise – OffNákup', 'popis': 'Vidí list „Sumarizace“ a zapisuje do zeleného sloupce F (ID listing). Může filtrovat a exportovat.', 'ikona': 'edit_note'},
    'zalistovaci_offobchod':  {'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Role komise', 'nazev': 'Komise – OffObchod', 'popis': 'Vidí listy „Změna K2“ a „Delist“ a zapisuje do zeleného sloupce P (ID změny). Může filtrovat a exportovat.', 'ikona': 'edit_note'},
    'zalistovaci_ctenar':     {'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Role komise', 'nazev': 'Komise – Čtenář', 'popis': 'Vidí všechny listy, může filtrovat a exportovat, nic nezapisuje. Na listu „Sumarizace“ vidí jen řádky svých zkratek nákupčího (sloupec A) — přiřazují se v podsekci „Rozdělení nákupčích“.', 'ikona': 'visibility'},
    'zalistovaci_vkladatel':  {'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Role komise', 'nazev': 'Komise – Import', 'popis': 'Smí POUZE nahrát soubor zápisu komise. NEVIDÍ žádná data a nechodí mu e-mail o nahrání.', 'ikona': 'upload_file'},
    'zalistovaci_admin':      {'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Role komise', 'nazev': 'Komise – Správce', 'popis': 'Veškerá práva k modulu: vidí a zapisuje všechny listy, nahrává zápisy a smí mazat celé období i Mimořádný Listing (nevratné).', 'ikona': 'local_police'},

    # -- Modul Manuály - online čtečka firemních manuálů --
    'manualy_ctenar': {'kategorie': 'Modul Manuály', 'nazev': 'Čtenář', 'popis': 'Čte manuál online — listuje kapitolami, hledá v textu. Nesmí nahrávat novou verzi.', 'ikona': 'menu_book'},
    'manualy_admin':  {'kategorie': 'Modul Manuály', 'nazev': 'Správce', 'popis': 'Vše co čtenář + edituje kapitoly přímo v aplikaci, vrací starší verze a nahrává nový DOCX. Každý zásah jde do logu.', 'ikona': 'upload_file'},

    'gastrokurzy_spravce':     {'kategorie': 'Modul Gastrokurzy', 'nazev': 'Správce kurzů', 'popis': 'Zakládá a edituje kurzy, jejich termíny a lektory, zapisuje prezenci a manipuluje s přihlášenými lidmi.', 'ikona': 'manage_accounts'},
    'gastrokurzy_zapisovatel': {'kategorie': 'Modul Gastrokurzy', 'nazev': 'Zapisovatel (ASM / vedoucí pobočky)', 'popis': 'Zapisuje pozvané zákazníky na kurzy. Upravovat a rušit smí jen zápisy, které sám zadal. Nemůže měnit termíny kurzů.', 'ikona': 'person_add'},
    'gastrokurzy_ctenar':      {'kategorie': 'Modul Gastrokurzy', 'nazev': 'Čtenář', 'popis': 'Vidí termíny kurzů i prezenční listiny pouze pro čtení. Nemůže zapisovat ani rušit zápisy.', 'ikona': 'visibility'},

    'datuloziste_spravce':     {'kategorie': 'Modul Datové úložiště', 'nazev': 'Administrátor', 'popis': 'Vidí a spravuje všechny sekce a složky Datového úložiště, zakládá sekce a přiděluje uživatelům ke složkám roli správce (nahrává, upravuje, maže, přesouvá, zamyká) nebo čtenáře (prohlíží a stahuje). Vidí historii změn a může odpojit uživatele od otevřeného souboru. Ostatní vidí jen složky, ke kterým mají přidělenou roli.', 'ikona': 'folder_shared'},

    'naklady_veletrh_zadavatel':    {'kategorie': 'Modul Náklady veletrh', 'nazev': 'Zadavatel nákladu', 'popis': 'Zapisuje do tabulky nákladů veletrhu (název, domluvený náklad, Náklad - Final, poznámka), přidává a maže řádky. U každého řádku vidí log, kdo co kam zapsal.', 'ikona': 'post_add'},
    'naklady_veletrh_schvalovatel': {'kategorie': 'Modul Náklady veletrh', 'nazev': 'Správce rozpočtu', 'popis': 'Stejná práva jako Zadavatel nákladu: zapisuje do tabulky nákladů, přidává a maže řádky, vidí log změn.', 'ikona': 'verified'},
    'naklady_veletrh_spravce':      {'kategorie': 'Modul Náklady veletrh', 'nazev': 'Částečný Správce', 'popis': 'Stejná práva jako Zadavatel nákladu: zapisuje do tabulky nákladů, přidává a maže řádky, vidí log změn.', 'ikona': 'manage_accounts'},
    'naklady_veletrh_ctenar':       {'kategorie': 'Modul Náklady veletrh', 'nazev': 'Čtenář', 'popis': 'Vidí tabulku nákladů, součty a log změn. Nic nezadává ani nemění.', 'ikona': 'visibility'},

    'spolvecer_schvalovatel': {'kategorie': 'Modul Společenský večer', 'nazev': 'Schvalovatel', 'popis': 'Vidí všechny pobočky, komunikuje v chatu a schvaluje náklady (mění stav na Schváleno).', 'ikona': 'verified'},
    'spolvecer_ctenar':       {'kategorie': 'Modul Společenský večer', 'nazev': 'Čtenář', 'popis': 'Vidí všechny pobočky pouze pro čtení a může psát do chatu. Nemůže editovat tabulku ani schvalovat.', 'ikona': 'visibility'},
    'spolvecer_ucetni':       {'kategorie': 'Modul Společenský večer', 'nazev': 'Účetní', 'popis': 'Vidí všechny pobočky pro čtení a u nákladů eviduje faktury (číslo, částka, poznámka, fajfka „náklad v účtu“). Faktury nevidí nikdo jiný než účetní a superadmin.', 'ikona': 'receipt_long'},

    'spolvecer_organizator_pardubice': {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 010 Pardubice', 'popis': 'Vedoucí/ASM VO Pardubice – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_praha':     {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 011 Praha', 'popis': 'Vedoucí/ASM VO Praha – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_jilemnice': {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 012 Jilemnice', 'popis': 'Vedoucí/ASM VO Jilemnice – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_liberec':   {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 014 Liberec', 'popis': 'Vedoucí/ASM VO Liberec – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_zlin':      {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 020 Zlín', 'popis': 'Vedoucí/ASM VO Zlín – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_ostrava':   {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 026 Ostrava', 'popis': 'Vedoucí/ASM VO Ostrava – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_olomouc':   {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 032 Olomouc', 'popis': 'Vedoucí/ASM VO Olomouc – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_plzen':     {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 034 Plzeň', 'popis': 'Vedoucí/ASM VO Plzeň – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},
    'spolvecer_organizator_nova_role': {'kategorie': 'Modul Společenský večer', 'nazev': 'Organizátor: 037 Nová Role', 'popis': 'Vedoucí/ASM VO Nová Role – vyplňuje a edituje tabulku své pobočky a odesílá náklady ke schválení.', 'ikona': 'edit_note'},

    'vizitky_zadatel':    {'kategorie': 'Modul Vizitky a podpisy', 'nazev': 'Žadatel (automaticky všem)', 'popis': 'Žadatelem je automaticky KAŽDÝ přihlášený uživatel – může vytvářet žádosti o vizitky a e-mailové podpisy, vidí jen své a může u vyřízených žádat o změnu. Toto právo proto není nutné přiřazovat.', 'ikona': 'badge'},
    'vizitky_realizator': {'kategorie': 'Modul Vizitky a podpisy', 'nazev': 'Realizátor (grafik)', 'popis': 'Vidí všechny žádosti, realizuje je (vkládá podklady ke stažení) a spravuje číselníky oddělení, poboček a adres. Dědí i práva žadatele.', 'ikona': 'design_services'},

    'cenopripad_zadatel_nakup':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Případy (nákup/obchod)', 'nazev': 'Žadatel nákup',  'popis': 'Podává žádosti o kontrolu letákových cen (dlaždice leták/sklad6/mimoleták/paima) a vidí jen své tikety a jejich stavy. Nevidí OP ani marže v %. KONTROLA CEN OVOZEL: vkládá soubory „OZ změny PC“ ke kontrole a vidí jen své kontroly; nenahrává sestavu Sklad 6, neexportuje ani nemaže. NC OVOZEL: zakládá žádosti o změnu nákupní ceny (import cen / delist), vidí jen své a opravuje ty vrácené.', 'ikona': 'sell'},
    'cenopripad_zadatel_obchod': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Případy (nákup/obchod)', 'nazev': 'Žadatel obchod', 'popis': 'Podává žádosti o kontrolu individuálních cen (dlaždice porovnání) a vidí jen své tikety a jejich stavy. Nevidí OP ani marže v %.', 'ikona': 'sell'},
    'cenopripad_office_nakup':   {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Případy (nákup/obchod)', 'nazev': 'Office nákup',   'popis': 'Uzavírá a dotahuje schválené nákupní případy do nastavení a může je stornovat s uvedením důvodu. Rozhoduje se pouze podle verdiktu aplikace — NEvidí OP ani marže v %. KONTROLA CEN OVOZEL: nahrává týdenní sestavu Sklad 6, zadává kontroly, vidí všechny a exportuje kontrolní sestavu; chodí mu e-mail s výsledkem každé kontroly (mazat případy smí až Správce). NC OVOZEL: vidí všechny žádosti o změnu nákupní ceny, označuje je jako zpracované, vrací k opravě s důvodem a exportuje soubor pro import do skladu 6 (mazat smí až Správce).', 'ikona': 'task_alt'},
    'cenopripad_office_obchod':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Případy (nákup/obchod)', 'nazev': 'Office obchod',  'popis': 'Uzavírá a dotahuje schválené obchodní případy (porovnání) do nastavení a může je stornovat s uvedením důvodu. Rozhoduje se pouze podle verdiktu — NEvidí OP ani marže v %.', 'ikona': 'task_alt'},
    'cenopripad_office_obchod_ovozel': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrola cen OVOZEL', 'nazev': 'Office obchod – OVOZEL', 'popis': 'MIMOŘÁDNÉ PRÁVO pro Office obchod: vstup do obou dlaždic OVOZEL (Kontrola cen OVOZEL i NC OVOZEL) se stejným rozsahem jako Office nákup — nahrává sestavu Sklad 6, zadává kontroly, vidí všechny případy, exportuje, zpracovává žádosti o změnu NC a vrací je k opravě; chodí mu stejné e-maily a notifikace (mazat smí až Správce). Ostatní nákupní dlaždice modulu NEodemyká — držitel dál vidí jen IND ceny a OVOZEL.', 'ikona': 'task_alt'},
    # Kontrolní data letáků: příjemci musí sedět s LETAKY_PRAVO_PRIJEMCE v intranet_cenopripad.py.
    'cenopripad_zadatel_letaky': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Žadatel – Letáková kontrola', 'popis': 'LETÁKOVÁ KONTROLA — Nahrává kontrolní a označené sestavy letáků (dlaždice „Kontrolní data letáků“, kanály VO/MO/SP), vidí jen své nahrané sestavy a jejich stav a komunikuje v komentářích.', 'ikona': 'sell'},
    'cenopripad_office_letaky':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Office – Letáková kontrola', 'popis': 'LETÁKOVÁ KONTROLA — Vidí všechny nahrané kontrolní a označené sestavy letáků, komunikuje v komentářích a označuje sestavy jako „Zpracováno“.', 'ikona': 'task_alt'},
    'cenopripad_ctenar_letaky':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Čtenář – Letáková kontrola', 'popis': 'LETÁKOVÁ KONTROLA — Pouze pro čtení: prohlíží všechny nahrané kontrolní a označené sestavy letáků a smí stahovat exporty. NEMŮŽE nahrávat sestavy, psát komentáře ani měnit stav.', 'ikona': 'visibility'},
    'cenopripad_zadatel_letaky_final': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Žadatel – Letáková kontrola (Finální)', 'popis': 'LETÁKOVÁ KONTROLA — FINÁLNÍ SESTAVY. Kopie práva „Žadatel – Letáková kontrola“, ale pro finální sestavy: nahrává je, vidí jen své a komunikuje v komentářích. Bez tohoto práva uživatel finální sestavy vůbec nevidí (má jen kontrolní).', 'ikona': 'sell'},
    'cenopripad_office_letaky_final':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Office – Letáková kontrola (Finální)', 'popis': 'LETÁKOVÁ KONTROLA — FINÁLNÍ SESTAVY. Kopie práva „Office – Letáková kontrola“ pro finální sestavy: vidí všechny, komentuje, označuje „Zpracováno“ a maže. Bez tohoto práva uživatel finální sestavy vůbec nevidí.', 'ikona': 'task_alt'},
    'cenopripad_ctenar_letaky_final':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Čtenář – Letáková kontrola (Finální)', 'popis': 'LETÁKOVÁ KONTROLA — FINÁLNÍ SESTAVY. Kopie práva „Čtenář – Letáková kontrola“ pro finální sestavy: pouze čtení a stahování exportů. NEMŮŽE nahrávat, komentovat ani měnit stav.', 'ikona': 'visibility'},
    'cenopripad_prijemce_letaky': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Příjemce – Kontrolní sestava', 'popis': 'LETÁKOVÁ KONTROLA — Chodí mu e-mail (se sestavou v příloze) a zvoneček o každé nové kontrolní sestavě a komentáři k ní; tyto sestavy vidí jen ke čtení a smí je stahovat. E-maily chodí POUZE držitelům tohoto práva, ne automaticky Office ani správcům. Vlastní sestavy a komentáře se autorovi neposílají.', 'ikona': 'mail'},
    'cenopripad_prijemce_letaky_oznacena': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Příjemce – Označená sestava', 'popis': 'LETÁKOVÁ KONTROLA — Chodí mu e-mail (se sestavou v příloze) a zvoneček o každé nové označené sestavě a komentáři k ní; tyto sestavy vidí jen ke čtení a smí je stahovat. E-maily chodí POUZE držitelům tohoto práva, ne automaticky Office ani správcům. Vlastní sestavy a komentáře se autorovi neposílají. Kontrolní sestavy s tímto právem nevidí.', 'ikona': 'mail'},
    'cenopripad_prijemce_letaky_final': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Kontrolní data letáků', 'nazev': 'Příjemce – Finální sestava', 'popis': 'LETÁKOVÁ KONTROLA — Chodí mu e-mail (se sestavou v příloze) a zvoneček o každé nové finální sestavě a komentáři k ní; tyto sestavy vidí jen ke čtení a smí je stahovat. E-maily chodí POUZE držitelům tohoto práva, ne automaticky Office ani správcům. Vlastní sestavy a komentáře se autorovi neposílají. Vidí i záložku „Info NC3-ANC k vyjádření“ (jen ke čtení).', 'ikona': 'mail'},
    'cenopripad_zadatel_oprava': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Oprava cen', 'nazev': 'Žadatel – Oprava cen', 'popis': 'OPRAVA CEN – podává žádosti o opravu ceny (vzorový formulář Oprava_ceny_2026.xlsx), vidí jen své žádosti a jejich stavy, opravuje a znovu odesílá vrácené žádosti nebo trvá na svém a vrací je zpět na Office. Může vlastní nevyřízenou žádost stornovat.', 'ikona': 'sell'},
    'cenopripad_oprava_bez_pcstd': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Oprava cen', 'nazev': 'Žadatel – Oprava cen bez standardní PC', 'popis': 'MIMOŘÁDNÉ PRÁVO k Oprava cen: ve formuláři nemusí vyplnit sloupec G „Standartní prodejní cena“ — žádost projde i s prázdným sloupcem. V detailu případu se pak u takových řádků zobrazí „—“ místo ceny a nedopočítá se % ani absolutní odchylka.', 'ikona': 'money_off'},
    'cenopripad_oprava_marze0': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Oprava cen', 'nazev': 'Žadatel – Oprava cen s hranicí marže 0 %', 'popis': 'MIMOŘÁDNÉ PRÁVO k Oprava cen: Kontrola požadované PC u žádostí tohoto žadatele hlásí „Chyba“ až při % marže netto pod 0 % (místo běžných 3 %). Ostatní žadatelé ani individuální ceny se nemění. Platí pro nově podané a opravené žádosti, už podané se nepřepočítávají.', 'ikona': 'trending_down'},
    'cenopripad_office_oprava':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Oprava cen', 'nazev': 'Office – Oprava cen', 'popis': 'OPRAVA CEN – vidí všechny žádosti, zpracuje je, vrací žadateli k opravě, uzavírá je nebo postupuje správci k odsouhlasení; může je stornovat s uvedením důvodu. Dostává e-maily a notifikace o nových žádostech.', 'ikona': 'task_alt'},
    'cenopripad_spravce_oprava': {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Oprava cen', 'nazev': 'Správce – Oprava cen', 'popis': 'OPRAVA CEN – plná správa JEN této dlaždice: vše jako Office, navíc odsouhlasuje žádosti postoupené správci a smí žádosti mazat. Dostává notifikace a e-maily o žádostech ke schválení. NEDÁVÁ žádná práva ke zbytku modulu Cenopřípad (případy, OP a marže, import dat…).', 'ikona': 'admin_panel_settings'},
    'cenopripad_ctenar_nc':      {'kategorie': 'Modul Cenopřípad', 'podskupina': 'NC OVOZEL', 'nazev': 'Čtenář – NC OVOZEL', 'popis': 'NC OVOZEL — Pouze pro čtení: vidí všechny žádosti o změnu nákupní ceny (import cen i delist), jejich tabulky a průběh. NEMŮŽE zakládat žádosti, vracet je k opravě, měnit stav, exportovat do skladu ani mazat.', 'ikona': 'visibility'},
    'cenopripad_spravce_nakup':  {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Případy (nákup/obchod)', 'nazev': 'Správce nákup',  'popis': 'Plná správa nákupních (letákových) dlaždic — vidí vše včetně OP a marží v %, schvaluje druhou kontrolu. Vidí jen dlaždice leták/sklad6/mimoleták/paima.', 'ikona': 'admin_panel_settings'},
    'cenopripad_spravce':        {'kategorie': 'Modul Cenopřípad', 'nazev': 'Správce (vše)',  'popis': 'Plná správa celého modulu vč. importu dat — vidí vše včetně OP a marží v % ve všech dlaždicích. OP a procenta vidí pouze správci (tato role + Správce nákup u letákových dlaždic), NIKDY žadatel ani office.', 'ikona': 'local_police'},
    'cenopripad_vkladatel':      {'kategorie': 'Modul Cenopřípad', 'podskupina': 'Import dat', 'nazev': 'Vkladatel dat', 'popis': 'Smí pouze nahrávat data (dlaždice „Import dat“ — OP + DATA_POROVNANI). Nevidí žádné případy, OP ani marže v %.', 'ikona': 'upload'},
    'cenopripad_zobrazeni_oddeleni': {'kategorie': 'Modul Cenopřípad', 'nazev': 'Zobrazení oddělení', 'popis': 'Přiřaďte k ODDĚLENÍ: členové tohoto oddělení uvidí případy (tikety) ostatních členů téhož oddělení navzájem, ne jen své. Nepřidává práva žadatele/správce ani zobrazení OP a marží v %.', 'ikona': 'groups'},
    'cenopripad_spravce_bez_emailu': {'kategorie': 'Modul Cenopřípad', 'nazev': 'Správce (Vše) - Bez emailu', 'popis': 'Stejná práva jako Správce (vše) — plná správa celého modulu vč. importu dat, vidí vše včetně OP a marží v %. Rozdíl: NECHODÍ mu žádné e-mailové notifikace z modulu Cenopřípad.', 'ikona': 'local_police'},

    'asm_zadatel':            {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Žadatel',            'popis': 'ASM / vedoucí poboček. Zakládá a vyplňuje formulář „Změna zákazníků na OZ/ASM“, vidí jen své případy a jejich stavy.', 'ikona': 'edit_note'},
    'asm_office':             {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Office obchod',       'popis': 'Vidí celou frontu, případy zpracovává, vrací k opravě nebo postupuje správci, uzavírá.', 'ikona': 'task_alt'},
    'asm_spravce':            {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Správce obchod',      'popis': 'Finální arbitr při sporech. Vidí celou frontu, postoupené případy schvaluje nebo zamítá.', 'ikona': 'local_police'},
    'asm_spravce_bez_emailu': {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Správce obchod - Bez emailu', 'popis': 'Stejná práva jako Správce obchod, ale NECHODÍ mu e-mailové notifikace z modulu Formuláře ASM.', 'ikona': 'local_police'},
    'asm_vkladatel':          {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Vkladatel dat',       'popis': 'AO. Smí pouze nahrávat číselníky ASM (Dealer, Kontaktní údaje VO a Změna OZ, GIST obrat) v Analytickém oddělení → Import. Nevidí žádné případy.', 'ikona': 'upload'},
    'asm_oz_zadatel':         {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Nový OZ - Žadatel',   'popis': 'Zakládá formulář „Nový OZ / Změna OZ". Vidí a doplňuje jen záznamy svých poboček.', 'ikona': 'person_add'},
    'asm_oz_prijemce':        {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Nový OZ - Příjemce',  'popis': 'Chodí mu e-mail o novém formuláři OZ. Vidí celý přehled včetně příloh a exportu, needituje.', 'ikona': 'mark_email_read'},
    'asm_oz_analytik':        {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Nový OZ - Analytik',  'popis': 'Import XLSX, kontrola proti kartám (Dealer), editace všech záznamů a doplňování údajů.', 'ikona': 'analytics'},
    'asm_navyseni_office':    {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Navýšení položek - Office obchod', 'popis': 'Vidí celou frontu formuláře „Navýšení položek v cenotvorbě“, případy zpracovává, vrací k opravě nebo postupuje správci, uzavírá. Chodí mu e-mail o novém případu. Žádosti zakládá běžný Žadatel, schvaluje je Správce obchod — právo Office obchod na tuto frontu NEVIDÍ.', 'ikona': 'task_alt'},
    'podklady_vr_ctenar':     {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Podklady VŘ - Čtenář', 'popis': 'Vidí dlaždici „Podklady VŘ“: platné i archivní PDF podklady, jejich náhled, tisk a stažení. Nemůže nahrávat, upravovat, archivovat ani mazat; šablony nevidí.', 'ikona': 'visibility'},
    'podklady_vr_spravce':    {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Podklady VŘ - Správce', 'popis': 'Veškerá práva k dlaždici „Podklady VŘ“: nahrává PDF s platností od–do, upravuje, archivuje a maže podklady, spravuje šablony opakovaně podepisovaných dokumentů a vytváří z nich PDF k tisku.', 'ikona': 'manage_accounts'},

    # Lupou na obchod — přístup ASM a vedoucích se NEUDĚLUJE právem. Odvozuje se:
    # ASM se páruje s uživatelem podle příjmení, vedoucí vidí ASM svého oddělení
    # (právo hlavni_vedouci_{oddělení}). Zde jsou jen role nad rámec toho.
    'lupa_extra':     {'kategorie': 'Modul Lupopřípad', 'nazev': 'Extra čtenář',  'popis': 'Vidí data všech ASM a smí vkládat komentáře k jejich poznámkám. Nemůže nahrávat data.', 'ikona': 'visibility'},
    'lupa_vkladatel': {'kategorie': 'Modul Lupopřípad', 'nazev': 'Vkladatel dat', 'popis': 'Smí nahrávat soubory GIST prodejů (dávkově) i data GIST pro Lupou na nákup; karty zboží v Analytickém oddělení → Import. Nevidí data ASM, ke kterým nemá přístup jinou cestou.', 'ikona': 'upload'},
    'lupa_admin':     {'kategorie': 'Modul Lupopřípad', 'nazev': 'Správce',       'popis': 'Plná práva k modulu: všechna ASM, import, komentáře, audit výjezdů.', 'ikona': 'local_police'},

    # NOS — které OZ vidí ASM a vedoucí pobočky, určuje přiřazení ASM v dlaždici
    # „Přístupy" (tabulka nos_pristup), právo samo nestačí.
    'nos_vkladatel': {'kategorie': 'Modul NOS', 'nazev': 'Vkladatel dat (analytik)', 'popis': 'Vkládá data NOS a doklady, vidí podrobný podklad. Vidí všechny OZ, hodnoty za OZ nezadává.', 'ikona': 'upload'},
    'nos_ctenar':    {'kategorie': 'Modul NOS', 'nazev': 'Čtenář',          'popis': 'Vidí všechny OZ, nic nezadává.', 'ikona': 'visibility'},
    'nos_spravce':   {'kategorie': 'Modul NOS', 'nazev': 'Správce',         'popis': 'Vidí a zadává vše, přiřazuje ASM uživatelům v dlaždici „Přístupy".', 'ikona': 'local_police'},
    'nos_asm':       {'kategorie': 'Modul NOS', 'nazev': 'ASM',             'popis': 'Vidí a zadává jen OZ svého ASM (přiřazuje správce modulu).', 'ikona': 'badge'},
    'nos_vedouci':   {'kategorie': 'Modul NOS', 'nazev': 'Vedoucí pobočky', 'popis': 'Vidí a zadává OZ všech ASM, která mu správce modulu přiřadil.', 'ikona': 'supervisor_account'},

    # ASM Plantour — ASM žádné právo nepotřebuje, svá data vidí díky párování ASM
    # s uživatelem podle příjmení. Vedoucí pobočky: práva plantour_pobocka_<kód> níže.
    'plantour_analytik': {'kategorie': 'Modul ASM Plantour', 'nazev': 'Analytik', 'popis': 'Vidí data všech ASM a každý měsíc nahrává export z Plantouru.', 'ikona': 'upload'},
    'plantour_ctenar':   {'kategorie': 'Modul ASM Plantour', 'nazev': 'Čtenář',   'popis': 'Vidí data všech ASM, nic nenahrává.', 'ikona': 'visibility'},

    'analyticke_oddeleni': {'kategorie': 'Modul Analytické oddělení', 'nazev': 'Analytické Oddělení', 'popis': 'Vidí dlaždici Analytické oddělení na přehledu a má v ní plný přístup: Pobočkové bonusy všech poboček — podkladová tabulka, import, zpracování dat, výpočet a stahování bonusů.', 'ikona': 'analytics'},
    'analyticke_ucetarna': {'kategorie': 'Modul Analytické oddělení', 'nazev': 'Účtárna', 'popis': 'V Analytickém oddělení vidí dlaždici Účtárna (měsíční evidence dokumentů předaných na účetní oddělení) a může ji upravovat. Do Analytického oddělení potřebuje i právo Analytické Oddělení.', 'ikona': 'receipt_long'},

    # Rezervace ind. schůzky s vedoucími — schůzka je vždy společná, kdo má právo
    # `schuzky_vedouci`, tomu žádost přijde a odklikne si účast (nic se nehardcoduje).
    'schuzky_zadatel': {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Žadatel o schůzku', 'popis': 'ASM. Zakládá žádosti o schůzku (jedna žádost pro všechny vedoucí), vidí jen své žádosti a jejich stav. V kalendáři vidí obsazenost anonymně (šedé bloky).', 'ikona': 'event_available'},
    'schuzky_vedouci': {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Vedoucí schůzky',  'popis': 'Dostane každou žádost o schůzku a odklikne, zda se účastní. První ANO schůzku potvrdí, NE od všech ji zamítne. V kalendáři vidí jména žadatelů. Vypisuje a uzavírá termíny.', 'ikona': 'how_to_reg'},
    'schuzky_spravce': {'kategorie': 'Modul Formuláře ASM', 'nazev': 'Správce schůzek',  'popis': 'Vidí a může vše, včetně vypisování a uzavírání termínů pro hlášení individuálních schůzek.', 'ikona': 'local_police'},

    # Nový dodavatel — klíče musí sedět s PRAVO_* v intranet_dodavatel.py.
    'dodavatel_nakupci':  {'kategorie': 'Modul Nový dodavatel', 'nazev': 'Nákupčí',  'popis': 'Vyplňuje smlouvy a formuláře k založení dodavatele a odesílá je ke schválení. Vidí jen své případy.', 'ikona': 'edit_note'},
    'dodavatel_ctenar':   {'kategorie': 'Modul Nový dodavatel', 'nazev': 'Čtenář',   'popis': 'Vidí všechny případy včetně knihovny, nic nezadává.', 'ikona': 'visibility'},
    'dodavatel_spravce':  {'kategorie': 'Modul Nový dodavatel', 'nazev': 'Správce',  'popis': 'Vidí a může vše: opravuje, vrací k opravě a schvaluje smlouvy. Chodí mu e-mail o každé smlouvě ke schválení.', 'ikona': 'local_police'},
    'dodavatel_podpisy':  {'kategorie': 'Modul Nový dodavatel', 'nazev': 'Podepsané smlouvy', 'popis': 'Ke schváleným smlouvám všech nákupčích nahrává podepsané verze. Vidí všechny případy, nic dalšího nemění.', 'ikona': 'draw'},
    'dodavatel_prijemce': {'kategorie': 'Modul Nový dodavatel', 'nazev': 'Příjemce – nastavení dodavatele', 'popis': 'Dostává e-mailem schválené podklady k nastavení dodavatele. Samo o sobě přístup do modulu nedává.', 'ikona': 'mark_email_read'},

    # Prodejní aktivity – sítě — klíče musí sedět s PRAVO_* v intranet_promo_site.py.
    'promo_site_office':   {'kategorie': 'Modul Prodejní aktivity – sítě', 'nazev': 'Office', 'popis': 'Vkládá (formulář i import „vzor formulář akce“) a upravuje akce v Přehledu akcí. Fakturaci jen čte.', 'ikona': 'edit_note'},
    'promo_site_analytik': {'kategorie': 'Modul Prodejní aktivity – sítě', 'nazev': 'Analytik', 'popis': 'Čte vše. Zapisuje jen vypočtenou kompenzaci po pobočkách importem v Přehledu akcí.', 'ikona': 'analytics'},
    'promo_site_ucetni':   {'kategorie': 'Modul Prodejní aktivity – sítě', 'nazev': 'Účetní oddělení', 'popis': 'Ve Fakturaci zapisuje Č.OOD a poznámku ve všech třech zápisech (2026, OST., mimořádné). Rozpad poboček jen čte.', 'ikona': 'receipt_long'},
    'promo_site_admin':    {'kategorie': 'Modul Prodejní aktivity – sítě', 'nazev': 'Admin', 'popis': 'Může vše včetně mazání akcí a řádků fakturace.', 'ikona': 'admin_panel_settings'},

}

# Leták – WebPortál (Cenopřípad): vlastní sada práv, zcela vyňatá z ostatních práv modulu.
# Nákup je po kódech nákupčího (sloupec S „Nak" v DATA_POROVNANI) — musí sedět
# s WP_KODY_NAKUPCI / WP_PRAVO_* v intranet_cenopripad.py.
_WP_POD = 'Leták – WebPortál'
ZAKLADNI_PRAVA.update({
    'cenopripad_wp_zadatel': {'kategorie': 'Modul Cenopřípad', 'podskupina': _WP_POD, 'nazev': 'Zadavatel', 'popis': 'Nahrává letákové případy WebPortál ke kontrole. Vidí jen své případy a jejich stav, NEVIDÍ OP a marže %. Případ „V pořádku“ sám označí jako zpracovaný.', 'ikona': 'upload_file'},
    'cenopripad_wp_sprava':   {'kategorie': 'Modul Cenopřípad', 'podskupina': _WP_POD, 'nazev': 'Správa', 'popis': 'Vidí všechny případy Leták – WebPortál vč. celé fronty (všechny kódy nákupčích), OP a marže %. Může se vyjádřit za kohokoli.', 'ikona': 'admin_panel_settings'},
})
for _k in ('CK', 'DR', 'HV', 'KO', 'LT', 'ML', 'MR', 'NP', 'OZ', 'RD', 'SK', 'UP', 'VI'):
    ZAKLADNI_PRAVA[f'cenopripad_wp_nakup_{_k.lower()}'] = {
        'kategorie': 'Modul Cenopřípad', 'podskupina': _WP_POD, 'nazev': f'Nákup: {_k}',
        'popis': f'Vidí sekci „Fronta“ — jen nesouhlasící položky s kódem nákupčího {_k} '
                 f'(sloupec S v DATA_POROVNANI) — a vyjadřuje se k nim. NEVIDÍ OP a marže %.',
        'ikona': 'assignment_ind'}

# Info NC3-ANC k vyjádření (záložka v „Kontrolní data letáků“): řádky finálních sestav
# s modrým NC3-ANC. Musí sedět s NC3INFO_PRAVO_* v intranet_cenopripad.py. Office / Čtenář
# finální sestavy záložku vidí celou jen ke čtení a exportu.
_NC3INFO_POD = 'Info NC3-ANC k vyjádření'
ZAKLADNI_PRAVA['cenopripad_nc3info_sprava'] = {
    'kategorie': 'Modul Cenopřípad', 'podskupina': _NC3INFO_POD, 'nazev': 'Správa',
    'popis': 'Vidí řádky všech nákupčích a může psát vyjádření za kohokoli.',
    'ikona': 'admin_panel_settings'}
for _k in ('CK', 'DR', 'HV', 'KO', 'LT', 'ML', 'MR', 'NP', 'OZ', 'RD', 'SK', 'UP', 'VI'):
    ZAKLADNI_PRAVA[f'cenopripad_nc3info_nakup_{_k.lower()}'] = {
        'kategorie': 'Modul Cenopřípad', 'podskupina': _NC3INFO_POD, 'nazev': f'Nákup: {_k}',
        'popis': f'Vidí jen řádky nákupčího {_k} (sloupec „Nákupčí“ finální sestavy) '
                 f's modrým NC3-ANC a píše k nim vyjádření.',
        'ikona': 'assignment_ind'}

# ASM Plantour — vedoucí pobočky. Kód = asm_oz.pobocka (jako _POBOCKY_NAZVY_OZ ve Formulářích ASM).
for _kod, _pob in (('010', 'Pardubice'), ('011', 'Praha'), ('012', 'Jilemnice'), ('013', 'Most'),
                   ('014', 'Liberec'), ('017', 'Horšovský Týn'), ('019', 'Hodonín'), ('020', 'Zlín'),
                   ('026', 'Ostrava'), ('028', 'Brno – Wine Life'), ('032', 'Olomouc'),
                   ('033', 'České Budějovice'), ('034', 'Plzeň'), ('037', 'Nová Role')):
    ZAKLADNI_PRAVA[f'plantour_pobocka_{_kod}'] = {
        'kategorie': 'Modul ASM Plantour', 'nazev': f'Vedoucí: {_pob}',
        'popis': f'Vidí data všech ASM pobočky {_pob} (pobočka ASM podle Formulářů ASM).',
        'ikona': 'store'}

# Zalistovací komise: zkratky nákupčích (sloupec A „Nákupčí“ listu Sumarizace).
# Nejsou to role — jen zúží Čtenáři list Sumarizace na řádky jeho zkratek.
# Přiřazují se jako běžná práva — editor práv je ukáže v podsekci „Rozdělení nákupčích“.
ZALISTOVACI_ROLE = ('zalistovaci_offnakup', 'zalistovaci_offobchod', 'zalistovaci_ctenar',
                    'zalistovaci_vkladatel', 'zalistovaci_admin', 'zalistovaci_mim_office',
                    'zalistovaci_mim_zadavatel', 'zalistovaci_mim_ctenar')
for _k, _nazev, _popis, _ikona in (
        ('office', 'Office', 'Vidí Mimořádné Listingy a u položek nastavuje Zpracováno Ano/Ne. Chodí mu oznámení o založení.', 'task_alt'),
        ('zadavatel', 'Zadavatel', 'Zakládá Mimořádné Listingy (kód a název položek) a vidí je. Zpracováno nemění.', 'add_circle'),
        ('ctenar', 'Čtenář', 'Mimořádné Listingy pouze vidí. Oznámení o založení dostává v kopii.', 'visibility')):
    ZAKLADNI_PRAVA[f'zalistovaci_mim_{_k}'] = {
        'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Mimořádný Listing',
        'nazev': f'Mimořádný Listing – {_nazev}', 'popis': _popis, 'ikona': _ikona}
ZALISTOVACI_KOD_PREFIX = 'zalistovaci_kod_'
ZALISTOVACI_KODY = ('CK', 'DR', 'HV', 'KO', 'LT', 'ML', 'MR', 'NP', 'OZ', 'RD', 'SK', 'UP', 'VI')
ZALISTOVACI_VEDOUCI_NAKUPU = 'zalistovaci_vedouci_nakupu'
ZAKLADNI_PRAVA[ZALISTOVACI_VEDOUCI_NAKUPU] = {
    'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Rozdělení nákupčích', 'nazev': 'Vedoucí nákupu',
    'popis': 'Čtenář uvidí na listu „Sumarizace“ řádky všech zkratek nákupčích. Samo o sobě přístup do modulu nedává.',
    'ikona': 'supervisor_account'}
for _k in ZALISTOVACI_KODY:
    ZAKLADNI_PRAVA[f'{ZALISTOVACI_KOD_PREFIX}{_k.lower()}'] = {
        'kategorie': 'Modul Zalistovací komise', 'podskupina': 'Rozdělení nákupčích', 'nazev': f'Nákupčí: {_k}',
        'popis': f'Čtenář uvidí na listu „Sumarizace“ řádky se zkratkou {_k} ve sloupci A. Samo o sobě přístup do modulu nedává.',
        'ikona': 'assignment_ind'}

# Vstupenky Veletrh — dlaždice ve Formulářích ASM, ve správě uživatelů vlastní podsekce.
_VSTUPENKY_POD = 'Vstupenky Veletrh'
ZAKLADNI_PRAVA.update({
    'vstupenky_zadatel':  {'kategorie': 'Modul Formuláře ASM', 'podskupina': _VSTUPENKY_POD, 'nazev': 'Žadatel Vstupenek', 'popis': 'Může žádat o vstupenky na veletrh JIP pro zákazníky své pobočky (IČO mimo pobočku nelze zadat). Vidí jen své žádosti a jejich stav.', 'ikona': 'confirmation_number'},
    'vstupenky_kontrola': {'kategorie': 'Modul Formuláře ASM', 'podskupina': _VSTUPENKY_POD, 'nazev': 'Kontrola Vstupenek', 'popis': 'Vidí sekci „Žádosti o vstupenky“ — všechny žádosti, schvaluje je nebo zamítá, označuje zpracované a exportuje je do Excelu. Chodí mu e-mail o každé nové žádosti.', 'ikona': 'fact_check'},
})
# Přepínač podsekcí se ve správě uživatelů ukáže až od dvou podskupin a práva bez
# podskupiny se zobrazují v každé — ostatní práva ASM proto patří do „Formuláře".
for _v in ZAKLADNI_PRAVA.values():
    if _v.get('kategorie') == 'Modul Formuláře ASM':
        _v.setdefault('podskupina', 'Formuláře')

# Lupou na nákup — dlaždice v modulu Lupa, ve správě uživatelů podsekce
# „Oprávnění zobrazení“. Zkratka nákupčího = sloupec S „Nak“ z DATA_POROVNANI,
# dopárovaná k odběrům GIST podle kódu produktu: nákupčí vidí jen dodavatele
# a zboží svých zkratek, Správce vše. Prefix a správce musí sedět s
# intranet_lupa.NAKUP_PREFIX / NAKUP_SPRAVCE. Zkratka, která v datech přibude
# bez práva tady, zůstane vidět jen Správci (Lupa na to v Importu upozorní).
LUPA_NAKUP_POD = 'Oprávnění zobrazení'
LUPA_NAKUP_KODY = ('CK', 'DR', 'HV', 'KO', 'LT', 'ML', 'MR', 'NP', 'OZ', 'RD', 'SK',
                   'UP', 'VI', 'VN', 'XX')
ZAKLADNI_PRAVA['lupa_nakup_spravce'] = {
    'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_NAKUP_POD, 'nazev': 'Správce',
    'popis': 'Lupou na nákup: vidí odběry všech dodavatelů všech nákupčích, včetně zboží, '
             'které se s DATA_POROVNANI nespárovalo. Zapíná měsíční e-mail nákupčím '
             'a volí, co obsahuje.',
    'ikona': 'local_police'}
for _k in LUPA_NAKUP_KODY:
    ZAKLADNI_PRAVA[f'lupa_nakup_{_k.lower()}'] = {
        'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_NAKUP_POD,
        'nazev': f'Nákupčí {_k}',
        'popis': f'Lupou na nákup: vidí jen dodavatele a zboží se zkratkou nákupčího {_k} '
                 '(sloupec S „Nak“ v DATA_POROVNANI). Dodavatele ostatních nákupčích nevidí.',
        'ikona': 'assignment_ind'}
# Dvě podskupiny = ve správě uživatelů přepínač; dosavadní práva Lupy patří do první.
for _v in ZAKLADNI_PRAVA.values():
    if _v.get('kategorie') == 'Modul Lupopřípad':
        _v.setdefault('podskupina', 'Lupou na obchod')
# Export dat zákazníkům — vlastní práva dlaždice, klíče musí sedět s intranet_lupa_export.
LUPA_EXPORT_POD = 'Export dat zákazníkům'
ZAKLADNI_PRAVA.update({
    'lupa_export_admin': {
        'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_EXPORT_POD, 'nazev': 'Správce',
        'popis': 'Export dat zákazníkům: vidí a upravuje všechny řádky, může je přeřadit '
                 'jinému ASM a mazat.',
        'ikona': 'local_police'},
    'lupa_export_ctenar': {
        'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_EXPORT_POD, 'nazev': 'Čtenář (top vedení)',
        'popis': 'Export dat zákazníkům: vidí všechny řádky všech ASM včetně historie, '
                 'nic nezadává ani neupravuje; nastavení může nevratně zamítnout. '
                 'Poslední den v měsíci dostává e-mailem přehled nastavených exportů.',
        'ikona': 'visibility'},
    'lupa_export_vedouci': {
        'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_EXPORT_POD, 'nazev': 'Vedoucí pobočky',
        'popis': 'Export dat zákazníkům: čte řádky svých ASM — přímých podřízených a členů '
                 'oddělení, kterých je hlavním vedoucím.',
        'ikona': 'supervisor_account'},
    'lupa_export_asm': {
        'kategorie': 'Modul Lupopřípad', 'podskupina': LUPA_EXPORT_POD, 'nazev': 'ASM',
        'popis': 'Export dat zákazníkům: zadává nové exporty, vidí, upravuje, deaktivuje '
                 'a znovu aktivuje jen své.',
        'ikona': 'assignment_ind'},
})


def ma_pristup_zalistovaci(prava) -> bool:
    """Vstup do modulu dává jen role (ne samotná zkratka nákupčího)."""
    prava = prava or ()
    return 'vse' in prava or any(p in prava for p in ZALISTOVACI_ROLE)


ANALYTICKE_PRAVO = 'analyticke_oddeleni'


def ma_pristup_analyticke(prava) -> bool:
    """Analytické oddělení: superadmin nebo právo „Analytické Oddělení" (plný přístup)."""
    prava = prava or ()
    return 'vse' in prava or ANALYTICKE_PRAVO in prava


UCETARNA_PRAVO = 'analyticke_ucetarna'


def ma_pristup_ucetarna(prava) -> bool:
    """Dlaždice Účtárna v Analytickém oddělení: superadmin nebo právo „Účtárna"."""
    prava = prava or ()
    return 'vse' in prava or UCETARNA_PRAVO in prava


def ma_pristup_import(prava) -> bool:
    """Dlaždice Import v Analytickém oddělení: AO + vkladatelé (jinak do AO nesmí)."""
    prava = prava or ()
    return (ma_pristup_analyticke(prava)
            or 'asm_vkladatel' in prava or 'lupa_vkladatel' in prava)


# Práva kategorie „Administrace portálu" — nikdy se nepřidělují přes UI ani
# se neukládají komukoliv jinému než skrytému hlavnímu adminovi (iduser=1).
# Katalog si je ponechává kvůli popiskům a kontrolám v kódu; z nabídky
# (ziskej_kompletni_seznam_prav) i z DB (intranet_data._vycisti_admin_prava)
# jsou odstraněna.
# Kód sortimentu smí do názvu práva jen takhle — privileges.name je
# VARCHAR(45), „monitor_sort_" sežere 13 znaků.
_SORT_KOD_OK = _re.compile(r'^[a-z0-9_-]{1,30}$')

ADMIN_ONLY_PRAVA = {k for k, v in ZAKLADNI_PRAVA.items()
                    if v.get('kategorie') == 'Administrace portálu'}

# Které právo patří kterému přepínači modulu (klíč v nastavení intranetu).
# Práva vypnutého modulu jsou ve správě uživatelů šedá a nejdou přiřadit ani
# odebrat — v DB zůstávají, po zapnutí modulu platí dál.
_MODUL_KATEGORIE = {
    'Modul Kvíz':                'kviz_zapnuty',
    'Modul Veletrh':             'veletrh_zapnuty',
    'Modul Prodejní aktivity':   'prod_akt_zapnuty',
    'Modul Narozeniny':          'narozeniny_zapnuty',
    'Modul Plánování směn':      'smeny_zapnuty',
    'Modul Komunikační portál':  'komunikace_zapnuty',
    'Modul Plánogram tabáku':    'planogram_zapnuty',
    'Modul Ochutnávky MO a CC':  'ochutnavky_zapnuty',
    'Modul Porady a úkoly':      'ukolovnik_zapnuty',
    'Modul Výsledky poboček':    'vysledky_zapnuty',
    'Modul Sankce':              'sankce_zapnuty',
    'Modul Monitor':             'monitor_zapnuty',
    'Modul Zalistovací komise':  'zalistovaci_zapnuty',
    'Modul Manuály':             'manualy_zapnuty',
    'Modul Gastrokurzy':         'gastrokurzy_zapnuty',
    'Modul Datové úložiště':     'datuloziste_zapnuty',
    'Modul Náklady veletrh':     'naklady_veletrh_zapnuty',
    'Modul Společenský večer':   'spolvecer_zapnuty',
    'Modul Vizitky a podpisy':   'vizitky_zapnuty',
    'Modul Cenopřípad':          'cenopripad_zapnuty',
    'Modul Formuláře ASM':       'asm_zapnuty',
    'Modul Lupopřípad':          'lupa_zapnuty',
    'Modul NOS':                 'nos_zapnuty',
    'Modul ASM Plantour':        'plantour_zapnuty',
    'Modul Analytické oddělení': 'analyticke_zapnuty',
    'Modul Nový dodavatel':      'dodavatel_zapnuty',
    'Modul Prodejní aktivity – sítě': 'promo_site_zapnuty',
}
# Značky mají v jedné kategorii dva moduly (podskupiny).
_MODUL_PODSKUPINA = {
    ('Modul Značky', 'Produkt'): 'znacky_zapnuty',
    ('Modul Značky', 'Provoz'):  'znacky_provoz_zapnuty',
}
# Schůzky sdílí kategorii s ASM, ale mají vlastní přepínač.
_MODUL_PREFIX = (('schuzky_', 'schuzky_zapnuty'),)

# Podskupiny s vlastním správcem: globální práva kategorie (bez 'podskupina',
# např. „Správce (vše)") se v nich v editoru práv nezobrazují — zaškrtnutí tam
# nesmí omylem dát práva celému modulu.
SAMOSTATNE_PODSKUPINY = frozenset({('Modul Cenopřípad', 'Oprava cen')})


def modul_prava(klic, meta):
    """Klíč přepínače modulu, pod který právo patří (None = mimo moduly)."""
    for prefix, modul in _MODUL_PREFIX:
        if klic.startswith(prefix):
            return modul
    meta = meta or {}
    kat = meta.get('kategorie')
    return _MODUL_PODSKUPINA.get((kat, meta.get('podskupina'))) or _MODUL_KATEGORIE.get(kat)


def prava_vypnutych_modulu(zakladni_prava, nastaveni):
    """Množina klíčů práv z katalogu, jejichž modul je v nastavení vypnutý."""
    vysledek = set()
    for k, v in zakladni_prava.items():
        modul = modul_prava(k, v)
        if modul and not nastaveni.get(modul, True):
            vysledek.add(k)
    return vysledek

def ziskej_kompletni_seznam_prav(oddeleni, typy_volna, sortimenty=None):
    prava = {k: v for k, v in ZAKLADNI_PRAVA.items() if k not in ADMIN_ONLY_PRAVA}

    # Nákupní sortimenty modulu Monitor — číselník plní import, ne kód.
    # Prefix „monitor_sort_" se kontroluje v intranet_monitory.povolene_sorty.
    for kod, popis in sorted((sortimenty or {}).items()):
        kod = str(kod).strip().lower()
        if not kod or not _SORT_KOD_OK.match(kod):
            continue
        titulek = f'{kod.upper()} – {popis}' if popis else kod.upper()
        prava[f'monitor_sort_{kod}'] = {
            'kategorie': 'Modul Monitor', 'podskupina': 'Nákupní sortiment',
            'nazev': f'Sortiment: {titulek}',
            'popis': f'V monitorech (KUPI, MAKRO, VO letáky, TAMDA) vidí jen řádky '
                     f'se sortimentem {kod.upper()}. Sortimenty se sčítají — komu '
                     f'nepřiřadíte žádný, ten neuvidí nic. Správce monitoru vidí vše '
                     f'včetně nezařazeného zboží (#N/A).',
            'ikona': 'category'}

    for odd in oddeleni.keys():
        prava[f'slozka_{odd.lower()}'] = {'kategorie': 'Složky a Evidence', 'nazev': f'Složka: {odd}', 'popis': f'Přístup do záznamů oddělení {odd}.', 'ikona': 'folder'}
        prava[f'kalendar_{odd.lower()}'] = {'kategorie': 'Složky a Evidence', 'nazev': f'Kalendář: {odd}', 'popis': f'Vidí v kalendáři lidi z oddělení {odd}.', 'ikona': 'event_note'}
        prava[f'tisk_odd_{odd.lower()}'] = {'kategorie': 'Práva k Exportům', 'nazev': f'Export oddělení: {odd}', 'popis': f'Může stáhnout do Excelu docházku {odd}.', 'ikona': 'print'}
        prava[f'hlavni_vedouci_{odd.lower()}'] = {'kategorie': 'Manažer oddělení', 'nazev': f'Hlavní vedoucí: {odd}', 'popis': f'Oficiální šéf (oranžová hvězda) oddělení {odd}. Umožňuje mu schvalovat.', 'ikona': 'star'}
        prava[f'porovnani_odd_{odd.lower()}'] = {'kategorie': 'Porovnání dovolené', 'nazev': f'Porovnání: {odd}', 'popis': f'Může porovnávat CSV zůstatky dovolené zaměstnanců oddělení {odd}.', 'ikona': 'compare'}
        # Prefix „cp_schval_odd_" je krátký záměrně (privileges.name = VARCHAR(45)),
        # aby se vešel i delší název oddělení. Stejný řetězec se kontroluje v
        # intranet_cenopripad._schval_odd_slugs a v bráně modulu v intranet.py.
        prava[f'cp_schval_odd_{odd.lower()}'] = {'kategorie': 'Modul Cenopřípad', 'nazev': f'Schvalovatel – oddělení: {odd}', 'popis': f'Smí schvalovat/zamítat žádosti (cenopřípady) všech uživatelů z oddělení {odd}. Nepřidává práva žadatele ani zobrazení OP a marží v %.', 'ikona': 'how_to_reg'}

    for t_id, t_nazev in typy_volna.items():
        prava[f'tisk_{t_id}'] = {'kategorie': 'Práva k Exportům', 'nazev': f'Tisk: {t_nazev}', 'popis': f'Umožňuje exportovat absence typu {t_nazev}.', 'ikona': 'print'}

    return prava


# Práva pojmenovaná podle oddělení (prefix + název.lower()). První řada odpovídá
# ziskej_kompletni_seznam_prav, druhá jsou staré formáty, které katalog už
# negeneruje — ale intranet.py na „schvalovat_" pořád otevírá záložku Docházka.
PREFIXY_PRAV_ODDELENI = (
    'slozka_', 'kalendar_', 'tisk_odd_', 'hlavni_vedouci_', 'porovnani_odd_', 'cp_schval_odd_',
    'schvalovat_', 'ucetni_odd_',
)

# Práva mimo katalog, která kód pořád čte — úklid je nesmí smazat.
#   dochazka_export            — brána záložky Docházka a exportu (intranet.py, intranet_obsah.py)
PRAVA_MIMO_KATALOG = frozenset({'dochazka_export'})

# Prefixy mimo katalog, podle kterých kód pořád filtruje data — úklid je vynechá.
#   tisk_typ_, ucetni_typ_ — typy absencí v exportu (intranet_exporty.py, f'…{t_nazev.lower()}')
#   monitor_sort_          — sortimenty Monitoru; číselník plní import, ne kód
PREFIXY_CTENE_KODEM = ('tisk_typ_', 'ucetni_typ_', 'monitor_sort_')


def prava_oddeleni(nazev_oddeleni):
    """Názvy práv odvozené z oddělení — při jeho smazání musí zmizet taky.

    Jinak by nově založené oddělení se stejným názvem vrátilo přístup původním
    držitelům. Klíče statického katalogu (např. „kalendar_vse") se vynechají,
    kdyby se oddělení jmenovalo stejně.
    """
    nazev = (nazev_oddeleni or '').strip().lower()
    if not nazev:
        return []
    return [p + nazev for p in PREFIXY_PRAV_ODDELENI if p + nazev not in ZAKLADNI_PRAVA]


def najdi_osirela_prava(nazvy_v_db, oddeleni, typy_volna, sortimenty=None):
    """Práva z DB, která katalog nezná a kód nečte (kandidáti na úklid).

    Vrací None, když se katalog nedá sestavit spolehlivě: prázdný seznam
    oddělení nebo typů volna znamená spíš výpadek DB než skutečný stav, a úklid
    by pak smazal i platná práva. Práva s prefixem z PREFIXY_CTENE_KODEM se
    neuklízí nikdy — kód je čte, i když je katalog negeneruje.
    """
    if not oddeleni or not typy_volna:
        return None
    znama = set(ziskej_kompletni_seznam_prav(oddeleni, typy_volna, sortimenty))
    znama |= ADMIN_ONLY_PRAVA | PRAVA_MIMO_KATALOG | {'vse'}
    znama = {k.lower() for k in znama}
    # privileges.name je VARCHAR(45): dlouhý klíč (oddělení s dlouhým názvem)
    # mohl DB uložit oříznutý — takový řádek není osiřelý.
    znama |= {k[:45] for k in znama if len(k) > 45}
    # Kód práva porovnává malými písmeny (intranet.py: p.lower()) — stejně i tady.
    return sorted(
        n for n in nazvy_v_db
        if n and n.lower() not in znama and not n.lower().startswith(PREFIXY_CTENE_KODEM)
    )
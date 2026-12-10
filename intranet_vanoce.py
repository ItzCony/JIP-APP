"""Vánoční vzhled přihlašovací obrazovky — slavnostní noc „jako z filmu“. Nad formulářem
Betlémská hvězda s otáčejícími se paprsky a anamorfním odleskem, za formulářem teplé
protisvětlo. Vpravo nazdobený strom s teplými světýlky, skleněnými koulemi a fasetovanou
hvězdou na špičce, pod ním dárky. Vlevo adventní věnec, na kterém hoří tolik svíček,
kolik adventních nedělí už bylo (dřív zapálené jsou víc ohořelé). V krajině zasněžené
hory s hradem, vesnice s kostelem, náves se stromem a stánky a osvětlený betlém. Ve vzduchu
bokeh světla, sněžení ve třech hloubkách ostrosti a občas padající hvězda; nahoře
světelný řetěz s visícími ozdobami a jedlové větve v rozích (generátor větví a sníh
s rampouchy na polích formuláře jsou převzaté z intranet_mikulas).

Světlo jde za kurzorem a vrstvy se jemně posouvají (paralaxa) — malý skript `SKRIPT`
jen posouvá pár vrstev, při `prefers-reduced-motion` se nespustí. Kdo jezdí myší:
dárek pootevře víko a zevnitř zazáří, strom rozbliká světýlka a na věnec jde „foukat“.

Zapíná se sám 7. prosince – 6. ledna (`je_vanoce()`), mimo ně se nepošle ani řádek.
Audit konzole ho přepíná ručně: /vanoce on|off vynutí stav bez ohledu na datum,
/vanoce auto vrátí řízení datu (`nastav_rezim()`). Halloween i Mikuláš mají přednost
(rozhoduje intranet.py). Styly jsou scoped na `body.vanoce`, kterou nasazuje až
`vykresli_dekorace()` na přihlašovací stránce — bránu změny hesla ani hostovský vstup
do kvízu to nezasáhne.
"""
import base64
import functools
import itertools
import math
import random
from datetime import date, timedelta
from pathlib import Path

from nicegui import ui

import intranet_data
import intranet_mikulas

# Klíč v nastavení portálu (nastaveni_intranetu.json): True/False = ruční
# přepínač z audit konzole, klíč chybí = automatika podle data.
_KLIC_NASTAVENI = 'vanoce'


def je_vanoce(dnes: date | None = None) -> bool:
    """Ruční přepínač z konzole má přednost; jinak běží od 7. prosince (den po Mikuláši)
    do 6. ledna (Tři králové)."""
    rucne = intranet_data.nacti_nastaveni_intranetu().get(_KLIC_NASTAVENI)
    if isinstance(rucne, bool):
        return rucne
    dnes = dnes or date.today()
    return (dnes.month == 12 and dnes.day >= 7) or (dnes.month == 1 and dnes.day <= 6)


def nastav_rezim(zapnout: bool | None) -> None:
    """/vanoce on|off|auto — True/False vynutí stav, None vrátí automatiku."""
    n = intranet_data.nacti_nastaveni_intranetu()
    if zapnout is None:
        n.pop(_KLIC_NASTAVENI, None)
    else:
        n[_KLIC_NASTAVENI] = bool(zapnout)
    intranet_data.uloz_nastaveni_intranetu(n)


# ===== Kalendář: advent =====

def _adventni_nedele(rok: int) -> list[date]:
    """Čtyři adventní neděle — čtvrtá je poslední neděle před Štědrým dnem (nebo na něj)."""
    stedry = date(rok, 12, 24)
    ctvrta = stedry - timedelta(days=(stedry.weekday() + 1) % 7)
    return [ctvrta - timedelta(weeks=3 - i) for i in range(4)]


def zapalene_svicky(dnes: date) -> int:
    """Kolik svíček na věnci hoří: tolik, kolik adventních nedělí už bylo. Od Štědrého
    dne do Tří králů (a při ručním zapnutí mimo prosinec) hoří všechny čtyři."""
    if dnes.month != 12 or dnes.day >= 24:
        return 4
    return sum(1 for d in _adventni_nedele(dnes.year) if d <= dnes)


# ===== Přechody a vzorky (sdílené <defs>) =====

def _stopy(stopy) -> str:
    return ''.join(f'<stop offset="{o}" stop-color="{c}"' + (f' stop-opacity="{a}"' if a != 1 else '') + '/>'
                   for o, c, a in stopy)


def _rg(id_: str, stopy, cx='50%', cy='50%', r='50%', navic='') -> str:
    return f'<radialGradient id="{id_}" cx="{cx}" cy="{cy}" r="{r}"{navic}>{_stopy(stopy)}</radialGradient>'


def _lg(id_: str, stopy, x2=0, y2=1) -> str:
    return f'<linearGradient id="{id_}" x1="0" y1="0" x2="{x2}" y2="{y2}">{_stopy(stopy)}</linearGradient>'


# Skleněné koule: (lesk, tělo, stín, okraj). Varianta „P“ má lesk vpravo (světlo zprava).
_KOULE = {
    'Cervena': ('#ff9aa0', '#e0263b', '#8e0a1c', '#3a0209'),
    'Zlata': ('#fff6d2', '#f0c55e', '#9e6a18', '#4a2c06'),
    'Sampan': ('#ffffff', '#eee2cb', '#a89676', '#4c3f2a'),
    'Nocni': ('#dbe6ff', '#4b6fd0', '#1a2f78', '#08123a'),
}
_DARY = {'Cerv': ('#e3394d', '#8a0e21'), 'Samp': ('#fbf3e2', '#c9b48b'), 'Smar': ('#2b8c63', '#0c3a28'),
         'Noc': ('#31509a', '#101e48'), 'Zlat': ('#f6da8f', '#b2832e')}


def _defs() -> str:
    d = [intranet_mikulas._jehlici(), _snitky_defs()]   # <g id="mkVetev"> — jedlová větev do rohů
    for jmeno, (a, b, c, e) in _KOULE.items():
        stopy = ((0, a, 1), (.28, b, 1), (.72, c, 1), (1, e, 1))
        d.append(_rg(f'vcKoule{jmeno}', stopy, cx='34%', cy='30%', r='75%'))
        d.append(_rg(f'vcKoule{jmeno}P', stopy, cx='66%', cy='30%', r='75%'))
    for jmeno, (a, b) in _DARY.items():
        d.append(_lg(f'vcDar{jmeno}', ((0, a, 1), (1, b, 1))))
    d += [
        _rg('vcLesk', ((0, '#fff', .95), (1, '#fff', 0))),
        _lg('vcZlato', ((0, '#fff3c4', 1), (.45, '#e2b04a', 1), (1, '#8a5a14', 1))),
        _lg('vcZlatoH', ((0, '#a8761e', 1), (.5, '#f6dc8e', 1), (1, '#a8761e', 1)), x2=1, y2=0),
        _lg('vcSamet', ((0, '#ec4058', 1), (.5, '#a8132a', 1), (1, '#5e0614', 1))),
        _lg('vcStuhaCerv', ((0, '#8f0b1f', 1), (.5, '#e5405a', 1), (1, '#8f0b1f', 1)), x2=1, y2=0),
        _lg('vcStuhaStrib', ((0, '#8d99ad', 1), (.5, '#f6f8fc', 1), (1, '#8d99ad', 1)), x2=1, y2=0),
        _lg('vcJehl', ((0, '#3f8c61', 1), (.42, '#1f5e40', 1), (1, '#0b2b1d', 1)), x2=1, y2=0),
        _lg('vcStin', ((0, '#000c06', .7), (.42, '#000c06', .6), (.72, '#000c06', 0))),
        _lg('vcSnih', ((0, '#ffffff', 1), (1, '#bccbe6', 1))),
        _rg('vcZar', ((0, '#fff6dc', 1), (.18, '#ffd68a', .75), (.5, '#ffb455', .22), (1, '#ffa040', 0))),
        _lg('vcKmen', ((0, '#6b4629', 1), (.5, '#3d2715', 1), (1, '#1c1109', 1)), x2=1, y2=0),
        _rg('vcPlamen', ((0, '#fffbe6', 1), (.35, '#ffe28a', 1), (.72, '#ff9f2e', 1), (1, '#ff6a1a', .6)),
            cy='78%', r='80%'),
        _rg('vcPlamZare', ((0, '#ffcf7a', .6), (.4, '#ffb04a', .2), (1, '#ffa040', 0))),
        _lg('vcSvicka', ((0, '#fff9ee', 1), (.45, '#f3e4c6', 1), (1, '#a88f6a', 1)), x2=1, y2=0),
        _lg('vcSvitSvicky', ((0, '#ffe2a8', .75), (1, '#ffe2a8', 0))),
        _rg('vcOkno', ((0, '#ffd98a', .9), (.3, '#ffb84d', .35), (1, '#ffb84d', 0))),
        _lg('vcKopecDal', ((0, '#62769f', 1), (.3, '#3c4c72', 1), (1, '#1d2742', 1))),
        _lg('vcKopecStred', ((0, '#b4c3df', 1), (.35, '#8193b8', 1), (1, '#3c4b70', 1))),
        _lg('vcKopecPred', ((0, '#f4f7fd', 1), (.4, '#d3ddef', 1), (1, '#93a5c6', 1))),
        _rg('vcStaj', ((0, '#ffe7b0', 1), (.5, '#f2a94e', 1), (1, '#7a3a12', 1)), cy='85%', r='85%'),
        _rg('vcSvitZem', ((0, '#ffc977', .55), (1, '#ffc977', 0))),
        _lg('vcHory', ((0, '#3e4a74', 1), (.5, '#2a3459', 1), (1, '#1d2542', 1))),
        _lg('vcJedleNaves', ((0, '#3a8160', 1), (.5, '#215a40', 1), (1, '#0f3022', 1)), x2=1, y2=0),
        _lg('vcMlha', ((0, '#a9bbe0', 0), (.6, '#a9bbe0', .2), (1, '#a9bbe0', 0))),
        _lg('vcMlhaVes', ((0, '#c3d0ea', 0), (1, '#c3d0ea', .4))),
        _lg('vcKopecVes', ((0, '#a7b7d8', 1), (.35, '#7787ad', 1), (1, '#3a486c', 1))),
        _rg('vcOpar', ((0, '#ffb35c', .34), (.45, '#ff9c4a', .13), (1, '#ff9c4a', 0))),
        _rg('vcOknoZare', ((0, '#ffcf73', .6), (.35, '#ffb04a', .22), (1, '#ffb04a', 0))),
        _lg('vcSklo', ((0, '#fff1c4', 1), (.55, '#ffcd6b', 1), (1, '#f59a3a', 1))),
        _lg('vcStrechaSnih', ((0, '#f7faff', 1), (1, '#c2cfe8', 1))),
        _rg('vcLampa', ((0, '#fff4d6', .95), (.12, '#ffe09a', .55), (.45, '#ffb455', .14), (1, '#ffb455', 0))),
        _lg('vcStanek', ((0, '#ffd88f', 1), (1, '#e8893a', 1))),
        _lg('vcVyloha', ((0, '#fff6d8', 1), (.55, '#ffd98a', 1), (1, '#f2a24a', 1))),
        _lg('vcJipAtika', ((0, '#2a4486', 1), (1, '#15245a', 1))),
        _rg('vcJipZare', ((0, '#fff7b0', .9), (.32, '#ffe14a', .42), (1, '#ffd000', 0))),
        _lg('vcCibule', ((0, '#6fb3a5', 1), (.45, '#3f857a', 1), (1, '#1c4a44', 1)), x2=1, y2=0),
        _lg('vcKostelZed', ((0, '#7b7a98', 1), (1, '#c4b08e', 1))),
        _rg('vcSnehulak', ((0, '#ffffff', 1), (1, '#b7c6e2', 1)), cx='35%', cy='30%', r='75%'),
        _lg('vcLed', ((0, '#a3b6da', 1), (.3, '#7891c1', 1), (1, '#4a6296', 1))),
        _rg('vcLedLesk', ((0, '#ffffff', .22), (1, '#ffffff', 0))),
        _rg('vcOdraz', ((0, '#ffcf7a', .55), (.5, '#ffb455', .18), (1, '#ffb455', 0))),
        _lg('vcKapr', ((0, '#f2d27a', 1), (.5, '#c99a3e', 1), (1, '#6e4c1a', 1)), x2=1, y2=0),
        _lg('vcKyblik', ((0, '#6f7889', 1), (.4, '#c3cad8', 1), (1, '#5b6476', 1)), x2=1, y2=0),
        _rg('vcDira', ((0, '#0a2433', 1), (.7, '#123a4c', 1), (1, '#2b6378', 1))),
        _rg('vcHvPaprsek', ((0, '#ffffff', 1), (.22, '#fff6e0', .85), (1, '#dfe8ff', 0)),
            cx='0', cy='0', r='60', navic=' gradientUnits="userSpaceOnUse"'),
        '<pattern id="vcVzorHvezdy" width="16" height="16" patternUnits="userSpaceOnUse">'
        '<path d="M8 4.5L9 7 11.5 8 9 9 8 11.5 7 9 4.5 8 7 7Z" fill="#f3d27c" fill-opacity=".85"/></pattern>',
        '<pattern id="vcVzorTecky" width="10" height="10" patternUnits="userSpaceOnUse">'
        '<circle cx="5" cy="5" r="1.4" fill="#b98a34" fill-opacity=".55"/></pattern>',
    ]
    return ''.join(d)


# ===== Drobné tvary =====

def _koule(x: float, y: float, r: float, barva: str, nit: float = 0, svetlo: int = -1, pruh: bool = False) -> str:
    """Skleněná koule se středem (x, y): zlatá korunka, lesk na straně světla (svetlo -1 =
    zleva, 1 = zprava), teplý odraz na protější straně; `nit` = délka nitě nad korunkou."""
    s = svetlo
    out = []
    if nit:
        out.append(f'<path d="M{x:.1f} {y - r - r * .2 - nit:.1f}V{y - r:.1f}" stroke="#e7c878" '
                   'stroke-width=".7" stroke-opacity=".8"/>')
    out.append(f'<rect x="{x - r * .26:.1f}" y="{y - r * 1.2:.1f}" width="{r * .52:.1f}" height="{r * .32:.1f}" '
               f'rx="{r * .06:.1f}" fill="url(#vcZlato)"/>')
    out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="url(#vcKoule{barva}{"P" if s > 0 else ""})"/>')
    if pruh:
        out.append(f'<path d="M{x - r * .98:.1f} {y + r * .1:.1f}Q{x:.1f} {y + r * .55:.1f} {x + r * .98:.1f} {y + r * .1:.1f}" '
                   f'stroke="url(#vcZlatoH)" stroke-width="{r * .17:.1f}" fill="none"/>')
    lx, ly = x + s * r * .36, y - r * .4
    out.append(f'<ellipse cx="{lx:.1f}" cy="{ly:.1f}" rx="{r * .32:.1f}" ry="{r * .19:.1f}" '
               f'transform="rotate({s * 35} {lx:.1f} {ly:.1f})" fill="url(#vcLesk)"/>')
    out.append(f'<path d="M{x - s * r * .62:.1f} {y + r * .38:.1f}A{r * .74:.1f} {r * .74:.1f} 0 0 {0 if s > 0 else 1} '
               f'{x - s * r * .1:.1f} {y + r * .72:.1f}" stroke="#ffe2a8" stroke-opacity=".5" '
               f'stroke-width="{max(.6, r * .08):.1f}" fill="none" stroke-linecap="round"/>')
    return ''.join(out)


def _hvezda_fasety(x: float, y: float, r: float, svetla: str = '#fbe7a6', tmava: str = '#c4902c') -> str:
    """Pěticípá hvězda s fasetami (každý cíp půl světlý, půl tmavý) — vypadá vybroušeně."""
    vrcholy = [(x + r * math.cos(math.radians(-90 + 72 * k)), y + r * math.sin(math.radians(-90 + 72 * k)))
               for k in range(5)]
    vnitrni = [(x + r * .42 * math.cos(math.radians(-54 + 72 * k)), y + r * .42 * math.sin(math.radians(-54 + 72 * k)))
               for k in range(5)]
    out = []
    for k in range(5):
        (px, py), (lx, ly), (qx, qy) = vrcholy[k], vnitrni[k - 1], vnitrni[k]
        out.append(f'<path d="M{x:.1f} {y:.1f}L{lx:.1f} {ly:.1f} {px:.1f} {py:.1f}Z" fill="{svetla}"/>')
        out.append(f'<path d="M{x:.1f} {y:.1f}L{px:.1f} {py:.1f} {qx:.1f} {qy:.1f}Z" fill="{tmava}"/>')
    obrys = ' '.join(f'{a:.1f} {b:.1f}' for p in zip(vrcholy, vnitrni) for a, b in p)
    out.append(f'<path d="M{obrys}Z" fill="none" stroke="#fff3c8" stroke-width="{r * .05:.2f}" stroke-linejoin="round"/>')
    return ''.join(out)


def _masle(x: float, y: float, s: float = 1.0, barva: str = 'url(#vcSamet)') -> str:
    """Mašle se dvěma smyčkami a cípy, střed v (x, y)."""
    return (f'<g transform="translate({x:.1f} {y:.1f}) scale({s})">'
            f'<path d="M-2 2C-7 12-12 22-9 31L-3 26 2 33C4 21 3 10 1 2Z" fill="{barva}"/>'
            f'<path d="M2 2C8 12 13 21 11 30L5 26 1 32C0 20 0 10 0 2Z" fill="{barva}"/>'
            '<path d="M-2 2C-7 12-12 22-9 31L-3 26 2 33C4 21 3 10 1 2Z" fill="#000" fill-opacity=".18"/>'
            f'<path d="M0 0C-8-13-29-15-30-3C-31 7-13 7 0 0Z" fill="{barva}"/>'
            f'<path d="M0 0C8-13 29-15 30-3C31 7 13 7 0 0Z" fill="{barva}"/>'
            '<path d="M-3-2C-9-9-22-11-25-4M3-2C9-9 22-11 25-4" stroke="#fff" stroke-opacity=".28" '
            'stroke-width="1.6" fill="none" stroke-linecap="round"/>'
            '<path d="M0 0C-8-13-29-15-30-3C-31 7-13 7 0 0ZM0 0C8-13 29-15 30-3C31 7 13 7 0 0Z" fill="none" '
            'stroke="#e9c46a" stroke-opacity=".7" stroke-width=".9"/>'
            f'<ellipse rx="5.5" ry="5" fill="{barva}"/><ellipse cx="-1.4" cy="-1.6" rx="2.2" ry="1.4" fill="#fff" '
            'fill-opacity=".35"/></g>')


def _jiskra(x: float, y: float, s: float, zpozdeni: float, trvani: float, barva: str = '#fff') -> str:
    """Čtyřcípá jiskřička (třpyt na sněhu a skle) — bliká přes CSS třídu vc-jiskra."""
    return (f'<path class="vc-jiskra" style="animation-delay:-{zpozdeni:.1f}s;animation-duration:{trvani:.1f}s" '
            f'd="M{x:.1f} {y - 4 * s:.1f}L{x + s:.1f} {y - s:.1f} {x + 4 * s:.1f} {y:.1f} {x + s:.1f} {y + s:.1f} '
            f'{x:.1f} {y + 4 * s:.1f} {x - s:.1f} {y + s:.1f} {x - 4 * s:.1f} {y:.1f} {x - s:.1f} {y - s:.1f}Z" '
            f'fill="{barva}"/>')


# ===== Nebe: hvězdy, Betlémská hvězda, padající hvězdy, bokeh, sníh =====

def _hvezdy(pocet: int = 120) -> str:
    """Hvězdné nebe v horní části — pod formulářem (střed obrazovky) se nekreslí."""
    rnd = random.Random(2412)
    out = []
    while len(out) < pocet:
        x, y = rnd.uniform(1, 99), rnd.uniform(1, 97)
        if 30 < x < 70 and y > 22:
            continue
        r = rnd.choice((1, 1, 1, 1.5, 1.5, 2, 2.5))
        out.append(f'<i style="left:{x:.1f}%;top:{y:.1f}%;width:{r}px;height:{r}px;'
                   f'--t:{rnd.uniform(2, 6):.1f}s;--zp:-{rnd.uniform(0, 6):.1f}s"></i>')
    return '<div class="vc-hvezdy vc-par1">' + ''.join(out) + '</div>'


def _paprsek(uhel: float, delka: float, sirka: float) -> str:
    u = math.radians(uhel)
    px, py = -math.sin(u) * sirka, math.cos(u) * sirka
    return f'M{px:.2f} {py:.2f}L{math.cos(u) * delka:.1f} {math.sin(u) * delka:.1f}L{-px:.2f} {-py:.2f}Z'


def _betlemska_hvezda() -> str:
    """Hvězda nad formulářem: pomalu se otáčející paprsky (dvě vrstvy proti sobě), záře,
    modravý anamorfní odlesk jako z filmové kamery a ostrá hvězda s dlouhým cípem dolů."""
    cipy = ''.join(_paprsek(u, l, s) for u, l, s in (
        (-90, 40, 3.2), (90, 58, 3.2), (0, 34, 2.8), (180, 34, 2.8),
        (-45, 15, 2), (45, 15, 2), (135, 15, 2), (-135, 15, 2)))
    return ('<div class="vc-hvezda vc-par1">'
            '<div class="vc-paprsky"></div><div class="vc-paprsky vc-paprsky-2"></div>'
            '<div class="vc-h-zare"></div><div class="vc-h-flare"></div>'
            '<svg class="vc-h-svg" viewBox="-60 -60 120 120">'
            f'<path d="{cipy}" fill="url(#vcHvPaprsek)"/>'
            '<circle r="9" fill="#fff6e0" fill-opacity=".45"/><circle r="5.2" fill="#fff"/></svg>'
            '</div>')


def _bokeh(pocet: int = 24) -> str:
    """Rozostřená světla v popředí (jako z objektivu) — plné kotouče i kroužky se světlejším okrajem."""
    rnd = random.Random(1225)
    barvy = ((255, 200, 110), (255, 200, 110), (255, 214, 150), (255, 214, 150), (255, 120, 90), (190, 210, 255))
    out = []
    while len(out) < pocet:
        x, y = rnd.uniform(0, 100), rnd.uniform(4, 92)
        if 27 < x < 73:
            continue
        r, g, b = rnd.choice(barvy)
        vel = rnd.uniform(1.4, 5)
        a = rnd.uniform(.2, .4)
        if vel < 3 and rnd.random() < .3:   # malý kroužek se světlejším okrajem (větší by vypadal jako bublina)
            bg = (f'radial-gradient(circle,rgba({r},{g},{b},{a * .3:.2f}) 0 50%,rgba({r},{g},{b},{a * .8:.2f}) 62%,'
                  f'rgba({r},{g},{b},0) 70%)')
        else:
            bg = (f'radial-gradient(circle,rgba({r},{g},{b},{a:.2f}) 0,rgba({r},{g},{b},{a * .45:.2f}) 40%,'
                  f'rgba({r},{g},{b},0) 70%)')
        out.append(f'<i style="left:{x:.1f}%;top:{y:.1f}%;width:{vel:.1f}em;height:{vel:.1f}em;background:{bg};'
                   f'--dx:{rnd.uniform(-3, 3):.1f}em;--dy:{rnd.uniform(-2.5, 1):.1f}em;'
                   f'--t:{rnd.uniform(9, 18):.0f}s;--zp:-{rnd.uniform(0, 18):.1f}s"></i>')
    return '<div class="vc-bokeh vc-par2">' + ''.join(out) + '</div>'


def _snih(trida: str, pocet: int, vel: tuple, trvani: tuple, kyv: float, semeno: int) -> str:
    """Jedna vrstva sněžení: vločka padá (vc-pad) a vnitřek se kolébá do stran (vc-vlnit)."""
    rnd = random.Random(semeno)
    out = []
    for _ in range(pocet):
        v = rnd.uniform(*vel)
        out.append(f'<i style="left:{rnd.uniform(0, 100):.1f}%;width:{v:.1f}px;height:{v:.1f}px;'
                   f'--t:{rnd.uniform(*trvani):.1f}s;--zp:-{rnd.uniform(0, trvani[1]):.1f}s;'
                   f'--s:{rnd.uniform(2.5, 5):.1f}s;--k:{rnd.uniform(kyv * .4, kyv):.0f}px"></i>')
    return f'<div class="vc-snih {trida}">' + ''.join(out) + '</div>'


# ===== Krajina: hory s hradem, vesnice s kostelem a návsí, betlém =====
# viewBox 1920×380 se „slice“ — při šířce okna 941–1882 px (1em = .85vw) se celá scéna škáluje
# rovnoměrně s oknem, takže stavení sedí vůči stromu a věnci pořád stejně. Kopce drží spodních
# 280 jednotek, horních _NAD je místo pro hory, hrad a kostelní věž.
_ZW, _ZH = 1920, 380
_NAD = 100
_HRAD_X = 590      # hrad na vršku vzdáleného kopce mezi betlémem a vesnicí
_JX, _JY, _JRX, _JRY = 990, 348, 410, 30    # zamrzlé jezero pod návsí
_KX, _KY, _KRX, _KRY = 985, 344, 260, 12    # dráha bruslařů
_PIR_X, _PIR_Y = 1031, 345                  # krasobruslařka v piruetě
_RYBAR_X, _RYBAR_Y = 1290, 352
_BR_S = 1.25                                # postavy na ledu jsou blíž než vesnice, tedy větší


def _y_dal(x: float) -> float:
    return (_NAD + 132 + 15 * math.sin(x / 260 + .6) + 8 * math.sin(x / 97 + 2.1) + 4 * math.sin(x / 41)
            - 30 * math.exp(-((x - _HRAD_X) / 75) ** 2))


def _y_ves(x: float) -> float:
    """Pás mezi vzdáleným a středním kopcem — stojí na něm zadní řada vesnice."""
    return _NAD + 166 + 8 * math.sin(x / 210 + .3) + 4 * math.sin(x / 70 + 1)


def _y_stred(x: float) -> float:
    return _NAD + 190 + 13 * math.sin(x / 310 + 2.4) + 6 * math.sin(x / 120 + .4)


def _y_pred(x: float) -> float:
    """Přední kopec; nad jezerem se propadá, jeho hrana tvoří blízký břeh."""
    return (_NAD + 240 + 7 * math.sin(x / 180 + 1.1) + 3 * math.sin(x / 63 + 3)
            + 31 * math.exp(-((x - _JX) / 360) ** 6))


def _kopec(fn, vypln: str, hrana: str) -> str:
    body = ' '.join(f'{x} {fn(x):.1f}' for x in range(0, _ZW + 1, 16))
    return (f'<path d="M0 {_ZH}L{body} {_ZW} {_ZH}Z" fill="{vypln}"/>'
            f'<path d="M{body}" fill="none" stroke="{hrana}" stroke-width="1.6"/>')


def _jedle(x: float, y: float, h: float, svetla: str, tmava: str, snih: bool = False) -> str:
    """Silueta jedle o třech patrech s patou v (x, y): levá půlka nasvícená, pravá ve stínu."""
    w = h * .36
    levy = ((0, -h), (-.5 * w, -.62 * h), (-.22 * w, -.6 * h), (-.78 * w, -.3 * h), (-.36 * w, -.3 * h), (-w, 0))
    lp = ' '.join(f'{x + dx:.1f} {y + dy:.1f}' for dx, dy in levy)
    pp = ' '.join(f'{x - dx:.1f} {y + dy:.1f}' for dx, dy in levy)
    out = f'<path d="M{lp} {x:.1f} {y:.1f}Z" fill="{svetla}"/><path d="M{pp} {x:.1f} {y:.1f}Z" fill="{tmava}"/>'
    if snih:
        for zn, barva in ((1, '#eef3fc'), (-1, '#9fb0d0')):
            d = ''.join(f'M{x + zn * levy[i][0]:.1f} {y + levy[i][1]:.1f}'
                        f'L{x + zn * levy[i + 1][0]:.1f} {y + levy[i + 1][1]:.1f}' for i in (0, 2, 4))
            out += (f'<path d="{d}" stroke="{barva}" stroke-width="{max(1.2, h * .045):.1f}" '
                    'stroke-linecap="round" fill="none"/>')
    return out


def _bod(pts) -> str:
    return ' '.join(f'{x:.1f} {y:.1f}' for x, y in pts)


def _tmav(barva: str, k: float, do: str = '#0a1024') -> str:
    """Barva smíchaná s nočním odstínem — boky stavení ve stínu."""
    a = [int(barva[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(do[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(p + (q - p) * k):02x}' for p, q in zip(a, b))


def _zuby(p0, p1, rnd: random.Random, n: int = 4) -> list:
    """Body mezi p0 a p1 se střídavě vybočujícími zuby — spodní okraj sněhové čepice."""
    return [(p0[0] + (p1[0] - p0[0]) * k / n,
             p0[1] + (p1[1] - p0[1]) * k / n + (rnd.uniform(2, 6) if k % 2 else -rnd.uniform(0, 2)))
            for k in range(1, n)]


def _hreben(p, q, rnd: random.Random, hloubka: int = 4) -> list:
    """Zubatý hřeben mezi body p a q (posun středu): vrací body za p až po q včetně."""
    if hloubka == 0:
        return [q]
    m = ((p[0] + q[0]) / 2 + rnd.uniform(-.1, .1) * (q[0] - p[0]),
         (p[1] + q[1]) / 2 + rnd.uniform(-.16, .16) * abs(q[0] - p[0]))
    return _hreben(p, m, rnd, hloubka - 1) + _hreben(m, q, rnd, hloubka - 1)


def _hory() -> str:
    """Pásmo zasněžených hor za vesnicí: zubaté hřebeny, nasvícené levé svahy, stinné pravé,
    sněhová pole s roztřepeným okrajem. Barvy tlumené do noční oblohy — jsou daleko."""
    rnd = random.Random(2412)
    uzly = [(-60.0, _NAD + 100.0)]
    while uzly[-1][0] < _ZW + 60:
        vrch = len(uzly) % 2 == 1
        if vrch:
            uzly.append((uzly[-1][0] + rnd.uniform(70, 150), _NAD + rnd.choice((rnd.uniform(4, 30), rnd.uniform(36, 62)))))
        else:
            uzly.append((uzly[-1][0] + rnd.uniform(60, 130), _NAD + rnd.uniform(76, 104)))
    svahy = [_hreben(p, q, rnd) for p, q in zip(uzly, uzly[1:])]
    obrys = [uzly[0]] + [b for sv in svahy for b in sv]
    out = [f'<path d="M{_bod(obrys)}L{_ZW + 60} {_ZH}H-60Z" fill="url(#vcHory)"/>']
    for i in range(1, len(uzly) - 1, 2):
        (px, py), levy, pravy = uzly[i], svahy[i - 1], svahy[i]
        dno_y = max(levy[0][1], pravy[-1][1])
        # stinný pravý svah
        out.append(f'<path d="M{px:.1f} {py:.1f}L{_bod(pravy)}L{px + 6:.1f} {dno_y + 20:.1f}Z" '
                   'fill="#0c1330" fill-opacity=".32"/>')
        # sněhová pole: horní část svahů po roztřepenou hranici
        hranice = py + (dno_y - py) * rnd.uniform(.32, .5)
        l = [b for b in levy if b[1] < hranice] or [levy[-1]]
        r = [(px, py)] + [b for b in pravy if b[1] < hranice]
        dno = (px + rnd.uniform(-4, 4), hranice + rnd.uniform(4, 10))
        out.append(f'<path d="M{_bod(l)}L{_bod(_zuby(l[0], dno, rnd, 6) + [dno])}Z" fill="#dfe7f6" fill-opacity=".5"/>')
        out.append(f'<path d="M{_bod(r)}L{_bod(_zuby(r[-1], dno, rnd, 6) + [dno])}Z" fill="#8a9bc2" fill-opacity=".34"/>')
    return ''.join(out)


def _hrad(x: float) -> str:
    """Hrad na kopci: hradby s cimbuřím, palác, hláska s praporem, menší věž a pár rozsvícených oken."""
    y = _y_dal(x) + 6
    zed, stin, snih, sedy = '#2b3660', '#1c2547', '#d3dcef', '#8796bb'
    out = [f'<ellipse cx="{x:.0f}" cy="{y - 34:.0f}" rx="95" ry="50" fill="url(#vcOpar)" opacity=".5"/>',
           f'<path d="M{x - 52:.1f} {y:.1f}V{y - 14:.1f}' + 'h3v-3h3v3' * 17 + f'V{y:.1f}Z" fill="{stin}"/>',
           # palác
           f'<rect x="{x - 36:.1f}" y="{y - 36:.1f}" width="40" height="24" fill="{zed}"/>',
           f'<path d="M{x - 39:.1f} {y - 35:.1f}L{x - 32:.1f} {y - 47:.1f}H{x:.1f}L{x + 7:.1f} {y - 35:.1f}Z" fill="{snih}"/>',
           f'<path d="M{x - 39:.1f} {y - 35:.1f}H{x + 7:.1f}" stroke="{sedy}" stroke-width="1.2"/>',
           # hláska
           f'<rect x="{x + 8:.1f}" y="{y - 66:.1f}" width="17" height="54" fill="{zed}"/>',
           f'<rect x="{x + 17:.1f}" y="{y - 66:.1f}" width="8" height="54" fill="{stin}"/>',
           f'<path d="M{x + 5:.1f} {y - 65:.1f}L{x + 16.5:.1f} {y - 88:.1f}L{x + 28:.1f} {y - 65:.1f}Z" fill="{sedy}"/>',
           f'<path d="M{x + 5:.1f} {y - 65:.1f}L{x + 16.5:.1f} {y - 88:.1f}V{y - 65:.1f}Z" fill="{snih}"/>',
           f'<path d="M{x + 16.5:.1f} {y - 88:.1f}v-8" stroke="{stin}" stroke-width="1"/>',
           f'<path d="M{x + 17:.1f} {y - 96:.1f}l7 2-7 2Z" fill="#b51f2a"/>',
           # menší věž
           f'<rect x="{x - 50:.1f}" y="{y - 40:.1f}" width="11" height="28" fill="{zed}"/>',
           f'<path d="M{x - 52:.1f} {y - 39:.1f}L{x - 44.5:.1f} {y - 54:.1f}L{x - 37:.1f} {y - 39:.1f}Z" fill="{sedy}"/>',
           f'<path d="M{x - 52:.1f} {y - 39:.1f}L{x - 44.5:.1f} {y - 54:.1f}V{y - 39:.1f}Z" fill="{snih}"/>']
    for ox, oy in ((-31, -30), (-24, -30), (-10, -30), (-31, -21), (-17, -21), (-3, -21),
                   (13, -55), (13, -40), (-46, -31)):
        out.append(f'<circle cx="{x + ox + 1:.1f}" cy="{y + oy + 1.5:.1f}" r="5" fill="url(#vcOknoZare)"/>'
                   f'<rect x="{x + ox:.1f}" y="{y + oy:.1f}" width="2.2" height="3.2" fill="#ffd27a"/>')
    return ''.join(out)


def _tvar_okna(x: float, y: float, w: float, h: float, oblouk: bool, vypln: str) -> str:
    if oblouk:
        return (f'<path d="M{x:.1f} {y + h:.1f}V{y + w / 2:.1f}A{w / 2:.2f} {w / 2:.2f} 0 0 1 {x + w:.1f} '
                f'{y + w / 2:.1f}V{y + h:.1f}Z" fill="{vypln}"/>')
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{vypln}"/>'


def _okenko(x: float, y: float, w: float, h: float, rnd: random.Random, sviti: bool | None = None,
            oblouk: bool = False, ram: str = '#d6cfc3') -> str:
    """Okno s křížem a sněhem na parapetu, (x, y) = levý horní roh. Rozsvícené má teplou záři, která
    přesahuje na zeď; některá občas zhasnou (vc-okno), aby vesnice žila."""
    if sviti is None:
        sviti = rnd.random() < .8
    obal = (f'<g class="vc-okno" style="animation-delay:-{rnd.uniform(0, 17):.1f}s">'
            if sviti and rnd.random() < .12 else '<g>')
    out = []
    if sviti:
        out.append(f'{obal}<ellipse cx="{x + w / 2:.1f}" cy="{y + h / 2:.1f}" rx="{w * 1.9:.1f}" ry="{h * 1.5:.1f}" '
                   'fill="url(#vcOknoZare)"/></g>')
    out.append(_tvar_okna(x - .8, y - .8, w + 1.6, h + 1.6, oblouk, ram))
    out.append(_tvar_okna(x, y, w, h, oblouk, '#141d34'))
    if sviti:
        out.append(obal + _tvar_okna(x, y, w, h, oblouk, 'url(#vcSklo)') + '</g>')
    out.append(f'<path d="M{x + w / 2:.1f} {y + (w / 2 if oblouk else 0):.1f}V{y + h:.1f}M{x:.1f} {y + h * .48:.1f}'
               f'H{x + w:.1f}" stroke="#3b2a1c" stroke-width=".7"/>'
               f'<rect x="{x - 1.4:.1f}" y="{y + h + .5:.1f}" width="{w + 2.8:.1f}" height="1.5" rx=".75" fill="#f2f6fd"/>')
    return ''.join(out)


def _dvere(x: float, y: float, w: float = 7.0, h: float = 12.0, barva: str = '#3a2416') -> str:
    """Dveře s adventním věnečkem a lampičkou nad nimi; (x, y) = levý dolní roh."""
    s = x + w / 2
    return (f'<circle cx="{s:.1f}" cy="{y - h - 3:.1f}" r="9" fill="url(#vcOknoZare)"/>'
            f'<rect x="{x - .9:.1f}" y="{y - h - .9:.1f}" width="{w + 1.8:.1f}" height="{h + .9:.1f}" fill="#cfc6b8"/>'
            f'<rect x="{x:.1f}" y="{y - h:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{barva}"/>'
            f'<path d="M{s:.1f} {y - h:.1f}V{y:.1f}" stroke="#1f130a" stroke-width=".6"/>'
            f'<circle cx="{s:.1f}" cy="{y - h * .64:.1f}" r="1.9" fill="none" stroke="#2f7347" stroke-width="1.3"/>'
            f'<circle cx="{s:.1f}" cy="{y - h * .64 + 1.9:.1f}" r=".75" fill="#e0263b"/>'
            f'<circle cx="{s:.1f}" cy="{y - h - 3:.1f}" r="1" fill="#fff1c9"/>')


_BARVY_ZAROVEK = ('#ffe08a', '#fff4d6', '#ff7468', '#ffe08a', '#a6ecb6')


def _zarovky(body, rnd: random.Random, krok: float = 5.0, prohyb: float = 1.4, r: float = 1.1) -> str:
    """Řetěz žárovek po lomené čáře (body); mezi úchyty se drát mírně prověšuje."""
    useky = list(zip(body, body[1:]))
    delky = [math.dist(p, q) for p, q in useky]
    n = max(2, round(sum(delky) / krok))
    pts = []
    for i in range(n + 1):
        s = sum(delky) * i / n
        for k, ((p, q), d) in enumerate(zip(useky, delky)):
            if s <= d or k == len(useky) - 1:
                t = min(1, s / d) if d else 0
                pts.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t + prohyb * (i % 2)))
                break
            s -= d
    out = [f'<path d="M{_bod(pts)}" stroke="#151820" stroke-width=".45" fill="none"/>']
    for i, (x, y) in enumerate(pts):
        c = _BARVY_ZAROVEK[i % len(_BARVY_ZAROVEK)]
        out.append(f'<g class="vc-zt" style="--t:{rnd.uniform(1.6, 3.8):.1f}s;--zp:-{rnd.uniform(0, 4):.1f}s">'
                   f'<circle cx="{x:.1f}" cy="{y + .9:.1f}" r="{r * 3.2:.1f}" fill="{c}" fill-opacity=".26"/>'
                   f'<circle cx="{x:.1f}" cy="{y + .9:.1f}" r="{r:.2f}" fill="{c}"/></g>')
    return ''.join(out)


def _okap(x0: float, x1: float, y: float, rnd: random.Random, tl: float = 3.0) -> str:
    """Sněhový převis na okapu s nepravidelným spodkem a rampouchy (x0–x1 ve výšce y)."""
    d = f'M{x0 - 1:.1f} {y - tl:.1f}H{x1 + 1:.1f}'
    x = x1 + 1
    while x > x0 - 1:
        dx = min(rnd.uniform(5, 9), x - x0 + 1)
        d += f'Q{x - dx / 2:.1f} {y + rnd.uniform(1, 3):.1f} {x - dx:.1f} {y:.1f}'
        x -= dx
    led = ''.join(f'M{xi - .8:.1f} {y + .5:.1f}L{xi:.1f} {y + rnd.uniform(2.5, 7):.1f}L{xi + .8:.1f} {y + .5:.1f}Z'
                  for xi in sorted(rnd.uniform(x0 + 2, x1 - 2) for _ in range(max(1, int((x1 - x0) / 9)))))
    return f'<path d="{d}Z" fill="#f3f7fd"/><path d="{led}" fill="#d2e3f7" fill-opacity=".85"/>'


def _stit_prkna(l: float, p: float, y: float, r: float, barva: str) -> str:
    """Prkenný štít roubenky: trojúhelník nad zdí se svislými prkny."""
    s, pul = (l + p) / 2, (p - l) / 2
    cary = ''.join(f'M{xi:.1f} {y:.1f}V{y - r * (1 - abs(xi - s) / pul):.1f}'
                   for xi in (l + k * 3.2 for k in range(1, int((p - l) / 3.2))))
    return (f'<path d="M{l:.1f} {y:.1f}L{s:.1f} {y - r:.1f}L{p:.1f} {y:.1f}Z" fill="{barva}"/>'
            f'<path d="{cary}" stroke="#1d130c" stroke-width=".6"/>')


def _dum(x: float, y: float, a: float, b: float, h: float, r: float, rnd: random.Random, *,
         typ: str = 'omitka', barva: str = '#4a5680', bok: str | None = None, stit: bool = False,
         strana: int = 1, okna: int = 2, dvere: bool = True, komin: float | None = None,
         svetla: bool = False, ow: float = 6.5, oh: float = 8.5, oblouk: bool = False,
         okno_y: float | None = None, sviti: float = .8) -> str:
    """Stavení „zepředu a trochu z boku“: (x, y) = levý dolní roh průčelí a × h, b = hloubka boku,
    r = výška střechy. stit=True — štítem do návsi, jinak okapem. Bok je vidět na straně `strana`
    (+1 vpravo, -1 vlevo — vždy ke středu obrazovky, odkud se díváme)."""
    o = 3.0                                   # přesah střechy
    zed_bok = bok or _tmav(barva, .38)
    oy = -h * .66 if okno_y is None else okno_y
    out = []
    if stit:
        F = [(0, 0), (a, 0), (a, -h), (a / 2, -h - r), (0, -h)]
        S = [(a, 0), (a + b, 0), (a + b, -h), (a, -h)]
        strecha = [(a / 2, -h - r), (a / 2 + b, -h - r), (a + b + o, -h + 1.5), (a + o, -h + 1.5)]
        hrana = [(-o, -h + 1.5), (a / 2, -h - r), (a + o, -h + 1.5)]
        okap, hreben = (a + o, a + b + o), [(a / 2, -h - r), (a / 2 + b, -h - r)]
    else:
        F = [(0, 0), (a, 0), (a, -h), (0, -h)]
        S = [(a, 0), (a + b, 0), (a + b, -h), (a + b / 2, -h - r), (a, -h)]
        strecha = [(-o, -h + 1.5), (a + 1, -h + 1.5), (a + b / 2 + 1, -h - r), (b / 2 - o, -h - r)]
        hrana = [(a + 1, -h + 1.5), (a + b / 2 + 1, -h - r), (a + b + o, -h + 1.5)]
        okap, hreben = (-o, a + 1), [(b / 2 - o, -h - r), (a + b / 2 + 1, -h - r)]
    out.append(f'<path d="M{_bod(S)}Z" fill="{zed_bok}"/><path d="M{_bod(F)}Z" fill="{barva}"/>')

    # Povrch zdí
    if typ == 'roubenka':
        spary = ''.join(f'M0 {yy:.1f}H{a:.1f}' for yy in (-3 - 4.2 * k for k in range(int((h - 2) / 4.2))))
        spary_bok = ''.join(f'M{a:.1f} {yy:.1f}H{a + b:.1f}' for yy in (-3 - 4.2 * k for k in range(int((h - 2) / 4.2))))
        out.append(f'<path d="{spary}" stroke="#ddd6d4" stroke-opacity=".55" stroke-width="1.1"/>'
                   f'<path d="{spary_bok}" stroke="#ddd6d4" stroke-opacity=".28" stroke-width="1.1"/>')
        zhlavi = ''.join(f'M-1.6 {yy:.1f}h2.4v3h-2.4ZM{a - .8:.1f} {yy:.1f}h2.4v3h-2.4Z'
                         for yy in (-4.6 - 8.4 * k for k in range(int((h - 3) / 8.4))))
        out.append(f'<path d="{zhlavi}" fill="#5e4433"/>')
        if stit:
            out.append(_stit_prkna(0, a, -h, r, '#4a3526'))
        else:
            out.append(_stit_prkna(a, a + b, -h, r, '#33241a'))
    elif typ == 'hrazdeni':
        tram = '#2a1d17'
        d = (f'M0 0V{-h:.1f}H{a:.1f}V0M0 {-h / 2:.1f}H{a:.1f}M{a / 3:.1f} 0V{-h:.1f}M{2 * a / 3:.1f} 0V{-h:.1f}'
             f'M0 {-h / 2:.1f}L{a / 3:.1f} {-h:.1f}M{a:.1f} {-h / 2:.1f}L{2 * a / 3:.1f} {-h:.1f}')
        if stit:
            d += f'M{a / 2:.1f} {-h:.1f}V{-h - r:.1f}M{a * .22:.1f} {-h - r * .44:.1f}H{a * .78:.1f}'
        out.append(f'<path d="{d}" stroke="{tram}" stroke-width="1.5" fill="none"/>')
        out.append(f'<path d="M{a:.1f} 0V{-h:.1f}H{a + b:.1f}V0M{a:.1f} {-h / 2:.1f}H{a + b:.1f}M{a + b / 2:.1f} 0V{-h:.1f}" '
                   f'stroke="{tram}" stroke-opacity=".8" stroke-width="1.3" fill="none"/>')
    if typ in ('omitka', 'hrazdeni'):
        out.append(f'<path d="M0 0V-3.4H{a + b:.1f}V0Z" fill="#0a1024" fill-opacity=".3"/>')

    # Okna a dveře
    if stit:
        for k in range(okna):
            out.append(_okenko(a * (k + 1) / (okna + 1) - ow / 2, oy, ow, oh, rnd, rnd.random() < sviti, oblouk))
        out.append(_okenko(a / 2 - 2.4, -h - r * .58, 4.8, 6, rnd, rnd.random() < sviti * .6))
        if dvere:
            out.append(_dvere(a + b * .58 - 3.5, 0))
        out.append(_okenko(a + b * .14, oy, ow * .8, oh, rnd, rnd.random() < sviti))
    else:
        sloty = okna + (1 if dvere else 0)
        for k in range(sloty):
            cx = a * (k + .5) / sloty
            if dvere and k == sloty // 2:
                out.append(_dvere(cx - 3.5, 0))
            else:
                out.append(_okenko(cx - ow / 2, oy, ow, oh, rnd, rnd.random() < sviti, oblouk))
        out.append(_okenko(a + b / 2 - 2.4, -h - r * .52, 4.8, 6, rnd, rnd.random() < sviti * .6, oblouk))

    # Střecha se sněhem, hrana se sněhovým lemem, převis s rampouchy
    out.append(f'<path d="M{_bod(strecha)}Z" fill="url(#vcStrechaSnih)"/>'
               f'<path d="M{_bod(hreben)}" stroke="#fff" stroke-width="2.4" stroke-linecap="round"/>'
               f'<path d="M{_bod(hrana)}" stroke="#1b2236" stroke-width="3.2" fill="none" stroke-linejoin="round"/>'
               f'<path d="M{_bod([(px, py - 1.3) for px, py in hrana])}" stroke="#eef3fb" stroke-width="2.4" '
               'fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    out.append(_okap(okap[0], okap[1], -h + 1.5, rnd))

    if komin is not None:
        v = .72
        kx = (a / 2 + komin * b + (a / 2 + o) * (1 - v)) if stit else (-o + komin * (a + o) + b / 2 * v)
        ky = -h + 1.5 - (r + 1.5) * v
        out.append(f'<rect x="{kx - 2.8:.1f}" y="{ky - 11:.1f}" width="5.6" height="12.5" fill="#4a4252"/>'
                   f'<rect x="{kx + .6:.1f}" y="{ky - 11:.1f}" width="2.2" height="12.5" fill="#2e2836"/>'
                   f'<rect x="{kx - 3.6:.1f}" y="{ky - 12.8:.1f}" width="7.2" height="2.6" rx="1.3" fill="#f3f7fd"/>'
                   f'<ellipse cx="{kx:.1f}" cy="{ky + 1.4:.1f}" rx="4.4" ry="1.5" fill="#f3f7fd"/>')
        zp = rnd.uniform(0, 4)
        out += [f'<circle class="vc-dym" cx="{kx:.1f}" cy="{ky - 15:.1f}" r="2.8" fill="#c3cde2" '
                f'style="animation-delay:-{zp + i * 1.4:.1f}s"/>' for i in range(3)]

    if svetla:
        body = ([(1, -h + 3.5), (a / 2, -h - r + 4.2), (a - 1, -h + 3.5)] if stit
                else [(-o + 2, -h + 4), (a - 1, -h + 4)])
        out.append(_zarovky(body, rnd))

    # Závěj u zdi a teplé světlo z oken na sněhu
    x0, x1 = -o - 2, a + b + o + 2
    d, xx = f'M{x0:.1f} 1', x0
    while xx < x1:
        dx = min(rnd.uniform(6, 12), x1 - xx)
        d += f'Q{xx + dx / 2:.1f} {-rnd.uniform(2, 5):.1f} {xx + dx:.1f} 1'
        xx += dx
    out.append(f'<path d="{d}V5H{x0:.1f}Z" fill="#e4ebf8"/>'
               f'<ellipse cx="{a / 2:.1f}" cy="4" rx="{a * .75:.1f}" ry="5.5" fill="url(#vcSvitZem)"/>')

    t = f'translate({x:.1f} {y:.1f})' if strana > 0 else f'translate({x + a:.1f} {y:.1f}) scale(-1 1)'
    return f'<g transform="{t}">' + ''.join(out) + '</g>'


def _logo_jip(cx: float, cy: float, w: float) -> str:
    """Ovál loga JIP (poměr 2 : 1) se středem v (cx, cy). Bere se skutečné logo jip-logo.png
    vedle modulu; když soubor chybí, nakreslí se zjednodušená vektorová náhrada."""
    h = w / 2
    try:
        data = base64.b64encode(Path(__file__).with_name('jip-logo.png').read_bytes()).decode('ascii')
    except OSError:
        return (f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{w / 2:.1f}" ry="{h / 2:.1f}" fill="#ffe600"/>'
                f'<text x="{cx + w * .08:.1f}" y="{cy + h * .27:.1f}" font-family="Arial Black, Arial, sans-serif" '
                f'font-weight="900" font-size="{h * .62:.1f}" text-anchor="middle" fill="#1d3263">JIP</text>'
                + ''.join(f'<circle cx="{cx + dx * w:.1f}" cy="{cy + dy * h:.1f}" r="{h * .09:.2f}" fill="#d40a24"/>'
                          for dx, dy in ((-.33, -.08), (-.26, -.24), (-.26, .1))))
    return (f'<image x="{cx - w / 2:.1f}" y="{cy - h / 2:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'href="data:image/png;base64,{data}"/>')


def _obchod_jip(x: float, y: float) -> str:
    """Obchůdek JIP v zadní řadě vesnice: rozsvícená výloha s regály a stromečkem, skleněné dveře
    s věncem, modrá atika se světelným řetězem a na střeše podsvícený ovál s logem. Před dveřmi
    zákaznice se žlutou taškou. (x, y) = levý dolní roh průčelí, bok je vidět vlevo (ke středu
    obrazovky) — kreslí se rovnou takhle, ne zrcadlením, aby logo nebylo obráceně."""
    rnd = random.Random(1990)
    a, b, h = 52.0, 13.0, 25.0
    at = h + 3                                   # horní hrana atiky (plochá střecha)
    out = [f'<ellipse cx="{a / 2:.1f}" cy="5" rx="{a * .9:.1f}" ry="7.5" fill="url(#vcSvitZem)"/>',
           # bok, průčelí, sokl
           f'<rect x="{-b:.1f}" y="{-h:.1f}" width="{b:.1f}" height="{h:.1f}" fill="#353c5c"/>'
           f'<rect x="0" y="{-h:.1f}" width="{a:.1f}" height="{h:.1f}" fill="#626a8a"/>'
           f'<path d="M{-b:.1f} 0V-3.2H{a:.1f}V0Z" fill="#0a1024" fill-opacity=".32"/>',
           _okenko(-b * .72, -h * .64, 5, 7, rnd, True),
           # atika v barvách JIP se žlutou linkou
           f'<rect x="{-b:.1f}" y="{-at:.1f}" width="{b:.1f}" height="8.5" fill="#121c40"/>'
           f'<rect x="0" y="{-at:.1f}" width="{a:.1f}" height="8.5" fill="url(#vcJipAtika)"/>'
           f'<rect x="{-b:.1f}" y="{-at + 8.5:.1f}" width="{a + b:.1f}" height="1" fill="#ffe600"/>']

    # Výloha: teplé světlo zevnitř, tři police se zbožím, v rohu rozsvícený stromeček
    vx0, vx1, vy0, vy1 = 3.0, 32.0, -h + 8.5, -3.6
    out.append(f'<rect x="{vx0}" y="{vy0}" width="{vx1 - vx0}" height="{vy1 - vy0:.1f}" fill="url(#vcVyloha)"/>')
    barvy = ('#d4213a', '#ffd23a', '#2f8a5f', '#3a6fd0', '#f08a24', '#f4e7cc', '#8a3fb0')
    for py in (vy0 + 4.6, vy0 + 9.2, vy1 - .6):
        xx = vx0 + .8
        while xx < vx1 - 1.5:
            sw, sh = rnd.uniform(1.1, 2.2), rnd.uniform(1.6, 3.2)
            out.append(f'<rect x="{xx:.1f}" y="{py - sh:.1f}" width="{sw:.1f}" height="{sh:.1f}" '
                       f'fill="{rnd.choice(barvy)}" fill-opacity=".85"/>')
            xx += sw + rnd.uniform(.25, .9)
        out.append(f'<rect x="{vx0}" y="{py:.1f}" width="{vx1 - vx0}" height=".7" fill="#7a4a24" fill-opacity=".8"/>')
    out.append(_jedle(vx1 - 4, vy1, 9, '#3d8a5c', '#1d4a33'))
    out += [f'<circle cx="{vx1 - 4 + dx:.1f}" cy="{vy1 + dy:.1f}" r=".55" fill="{c}"/>'
            for dx, dy, c in ((-1.6, -2.4, '#ffe48a'), (1.4, -3.6, '#ff6b6b'), (-.8, -5.2, '#ffe48a'), (.6, -1.4, '#8fd0ff'))]
    out.append(f'<path d="M{vx0 + 4} {vy0}l-4 6v-6ZM{vx0 + 12} {vy0}l-9 {vy1 - vy0:.1f}h-3.5l9-{vy1 - vy0:.1f}Z" '
               'fill="#fff" fill-opacity=".16"/>'                                       # odlesk na skle
               f'<path d="M{(vx0 + vx1) / 2:.1f} {vy0}V{vy1}" stroke="#1b2236" stroke-width="1"/>'
               f'<rect x="{vx0}" y="{vy0}" width="{vx1 - vx0}" height="{vy1 - vy0:.1f}" fill="none" '
               'stroke="#1b2236" stroke-width="1.3"/>')
    # namrzlé rohy výlohy a vystřižené vločky na skle
    out.append(f'<path d="M{vx0} {vy1}q3-3.4 7-.2q4-2.6 6 .2ZM{vx1} {vy1}q-3-2.8-6-.1q-2-1.6-3.6.1Z" fill="#eef3fb" fill-opacity=".85"/>')
    for fx, fy in ((vx0 + 5, vy0 + 2.4), (vx0 + 20, vy0 + 2.2), (vx0 + 11, vy0 + 6.6)):
        out.append(f'<path d="M{fx - 1.3:.1f} {fy:.1f}h2.6M{fx - .65:.1f} {fy - 1.1:.1f}l1.3 2.2M{fx + .65:.1f} {fy - 1.1:.1f}l-1.3 2.2" '
                   'stroke="#fff" stroke-width=".45" stroke-opacity=".9"/>')

    # Skleněné dveře s věncem a lampou nad vchodem
    dx0, dw, dh = 36.5, 10.0, 15.5
    out.append(f'<ellipse cx="{dx0 + dw / 2}" cy="{-dh - 2:.1f}" rx="9" ry="7" fill="url(#vcLampa)"/>'
               f'<rect x="{dx0}" y="{-dh}" width="{dw}" height="{dh}" fill="url(#vcVyloha)" fill-opacity=".92"/>'
               f'<path d="M{dx0 + dw / 2} {-dh}V0M{dx0 + 1} -6.5h{dw / 2 - 2}M{dx0 + dw / 2 + 1} -6.5h{dw / 2 - 2}" '
               'stroke="#1b2236" stroke-width=".8"/>'
               f'<rect x="{dx0}" y="{-dh}" width="{dw}" height="{dh}" fill="none" stroke="#1b2236" stroke-width="1.3"/>'
               f'<circle cx="{dx0 + dw / 2}" cy="-11" r="2.3" fill="none" stroke="#2f7347" stroke-width="1.3"/>'
               f'<path d="M{dx0 + dw / 2 - 1.3} -8.4l1.3-.9 1.3.9-1.3.7Z" fill="#d4213a"/>'
               f'<rect x="{dx0 + dw / 2 - 2.6}" y="{-dh - 2.8:.1f}" width="5.2" height="1.8" rx=".6" fill="#1b2236"/>'
               f'<rect x="{dx0 + dw / 2 - 1.8}" y="{-dh - 1.7:.1f}" width="3.6" height=".8" fill="#fff4d6"/>')
    # Stromek v květináči vpravo od dveří a rohožka
    out.append(f'<rect x="{a - 4.6:.1f}" y="-3" width="3.6" height="3" fill="#8a4a2a"/>'
               + _jedle(a - 2.8, -3, 10, '#2f6a4c', '#123321', snih=True)
               + f'<rect x="{dx0 + .5}" y="-.8" width="{dw - 1}" height="1.4" fill="#7a2030"/>')
    out.append(_zarovky([(.8, -h + 6.4), (a - .8, -h + 6.4)], rnd, krok=4.2, prohyb=1.1, r=.9))

    # Plochá střecha se sněhovou čepicí a převisem s rampouchy přes atiku
    sx0, sx1 = -b - 1.5, a + 1.5
    d, xx = f'M{sx0:.1f} {-at + .5:.1f}', sx0
    while xx < sx1:
        dxs = min(rnd.uniform(5, 9), sx1 - xx)
        d += f'Q{xx + dxs / 2:.1f} {-at - rnd.uniform(2.2, 4):.1f} {xx + dxs:.1f} {-at - .4:.1f}'
        xx += dxs
    out.append(f'<path d="{d}V{-at + 1.5:.1f}H{sx0:.1f}Z" fill="#eef3fb"/>')
    out.append(_okap(sx0 + 1, sx1 - 1, -at + 1.6, rnd, tl=2.2))

    # Podsvícený ovál s logem na dvou sloupcích; záře pulzuje, na horní hraně leží sníh
    lcx, lw = a / 2 - 2, 30.0
    lcy = -at - 8 - lw / 4
    ry = lw / 4 + 1
    out.append(f'<ellipse class="vc-jip-zare" cx="{lcx:.1f}" cy="{lcy:.1f}" rx="{lw * .95:.1f}" ry="{lw * .62:.1f}" '
               'fill="url(#vcJipZare)"/>'
               f'<path d="M{lcx - 8:.1f} {-at - 1:.1f}V{lcy:.1f}M{lcx + 8:.1f} {-at - 1:.1f}V{lcy:.1f}" '
               'stroke="#1b2236" stroke-width="1.5"/>'
               f'<ellipse cx="{lcx:.1f}" cy="{lcy:.1f}" rx="{lw / 2 + 1:.1f}" ry="{ry:.1f}" fill="#121a3a"/>'
               + _logo_jip(lcx, lcy, lw)
               + f'<path d="M{lcx - 11:.1f} {lcy - ry * .66:.1f}Q{lcx:.1f} {lcy - ry - 4.6:.1f} {lcx + 11:.1f} {lcy - ry * .66:.1f}'
               f'Q{lcx:.1f} {lcy - ry - .8:.1f} {lcx - 11:.1f} {lcy - ry * .66:.1f}Z" fill="#f3f7fd"/>')

    # Závěj u zdi, světlo z výlohy na sněhu, zákaznice s nákupem
    d, xx = f'M{-b - 2:.1f} 1', -b - 2
    while xx < a + 2:
        dxs = min(rnd.uniform(6, 11), a + 2 - xx)
        d += f'Q{xx + dxs / 2:.1f} {-rnd.uniform(1.5, 3.5):.1f} {xx + dxs:.1f} 1'
        xx += dxs
    d += f'Q{a + 6:.1f} 2.6 {a - 1:.1f} 3.6'
    while xx > -b + 2:
        dxs = min(rnd.uniform(9, 15), xx + b + 2)
        d += f'Q{xx - dxs / 2:.1f} {rnd.uniform(4.2, 5.4):.1f} {xx - dxs:.1f} {rnd.uniform(3.4, 4.2):.1f}'
        xx -= dxs
    out.append(f'<path d="{d}Q{-b - 7:.1f} 2.6 {-b - 2:.1f} 1Z" fill="#e4ebf8"/>'
               f'<ellipse cx="{(vx0 + vx1) / 2:.1f}" cy="4" rx="20" ry="4.5" fill="url(#vcOknoZare)"/>')
    out.append(_postava(dx0 - 3, 6, .82, '#5a2a3a', '#2f7347', '#e6dccb')
               + f'<g transform="translate({dx0 - 3} 6) scale(.82)">'
                 '<path d="M2.6-6.4q1.3-1.8 2.6 0" stroke="#c9a400" stroke-width=".6" fill="none"/>'
                 '<rect x="2.2" y="-6.6" width="3.4" height="4" rx=".4" fill="#ffe600"/>'
                 '<circle cx="3.9" cy="-4.6" r=".7" fill="#d40a24"/></g>')
    return f'<g transform="translate({x:.1f} {y:.1f})">' + ''.join(out) + '</g>'


def _cibule(cx: float, y0: float) -> str:
    """Cibulová báň s lucernou, makovicí a křížem; y0 = pata báně nad římsou věže."""
    return (f'<rect x="{cx - 10:.1f}" y="{y0 - 6:.1f}" width="20" height="6.5" fill="#3c4466"/>'
            f'<path d="M{cx - 11:.1f} {y0 - 6:.1f}C{cx - 19:.1f} {y0 - 13:.1f} {cx - 15:.1f} {y0 - 24:.1f} {cx - 4:.1f} {y0 - 30:.1f}'
            f'L{cx - 2:.1f} {y0 - 35:.1f}H{cx + 2:.1f}L{cx + 4:.1f} {y0 - 30:.1f}'
            f'C{cx + 15:.1f} {y0 - 24:.1f} {cx + 19:.1f} {y0 - 13:.1f} {cx + 11:.1f} {y0 - 6:.1f}Z" fill="url(#vcCibule)"/>'
            f'<path d="M{cx - 15.6:.1f} {y0 - 16:.1f}C{cx - 14:.1f} {y0 - 22:.1f} {cx - 9:.1f} {y0 - 26:.1f} {cx - 4:.1f} {y0 - 30:.1f}'
            f'L{cx - 2:.1f} {y0 - 34:.1f}H{cx + 2:.1f}L{cx + 4:.1f} {y0 - 30:.1f}'
            f'C{cx + 9:.1f} {y0 - 26:.1f} {cx + 14:.1f} {y0 - 22:.1f} {cx + 15.6:.1f} {y0 - 16:.1f}'
            f'Q{cx + 9:.1f} {y0 - 19.5:.1f} {cx + 3:.1f} {y0 - 17:.1f}Q{cx:.1f} {y0 - 19:.1f} {cx - 4:.1f} {y0 - 17:.1f}'
            f'Q{cx - 10:.1f} {y0 - 20:.1f} {cx - 15.6:.1f} {y0 - 16:.1f}Z" fill="#eef3fb"/>'
            f'<circle cx="{cx:.1f}" cy="{y0 - 40:.1f}" r="8" fill="url(#vcOknoZare)"/>'
            f'<rect x="{cx - 3.4:.1f}" y="{y0 - 44:.1f}" width="6.8" height="9.5" fill="#3c4466"/>'
            f'<rect x="{cx - 1.8:.1f}" y="{y0 - 42.5:.1f}" width="3.6" height="5.5" fill="#ffd27a"/>'
            f'<path d="M{cx - 4.6:.1f} {y0 - 44:.1f}Q{cx - 5:.1f} {y0 - 49:.1f} {cx - .8:.1f} {y0 - 52:.1f}H{cx + .8:.1f}'
            f'Q{cx + 5:.1f} {y0 - 49:.1f} {cx + 4.6:.1f} {y0 - 44:.1f}Z" fill="url(#vcCibule)"/>'
            f'<path d="M{cx - 4.4:.1f} {y0 - 46:.1f}Q{cx:.1f} {y0 - 53:.1f} {cx + 4.4:.1f} {y0 - 46:.1f}'
            f'Q{cx:.1f} {y0 - 47.5:.1f} {cx - 4.4:.1f} {y0 - 46:.1f}Z" fill="#eef3fb"/>'
            f'<circle cx="{cx:.1f}" cy="{y0 - 54:.1f}" r="1.8" fill="url(#vcZlato)"/>'
            f'<path d="M{cx:.1f} {y0 - 55:.1f}V{y0 - 66:.1f}M{cx - 3:.1f} {y0 - 62.5:.1f}H{cx + 3:.1f}" '
            'stroke="url(#vcZlato)" stroke-width="1.3"/>')


def _kostel(x: float, y: float, rnd: random.Random) -> str:
    """Barokní kostel: nasvícená loď s vysokými okny (svítí na půlnoční), věž s hodinami,
    otevřeným portálem a cibulovou bání. (x, y) = levý dolní roh lodi; bok lodi je vidět vlevo."""
    L, H = 88, 42
    tx, tw, th = x + L - 8, 28, 92
    cx = tx + tw / 2
    out = [f'<ellipse cx="{x + L * .7:.0f}" cy="{y - 70:.0f}" rx="150" ry="100" fill="url(#vcOpar)"/>',
           _dum(x, y, L, 30, H, 26, rnd, typ='kostel', barva='url(#vcKostelZed)', bok='#5d5b78', strana=-1,
                okna=4, dvere=False, ow=7.5, oh=18, oblouk=True, okno_y=-34, sviti=1.0),
           f'<rect x="{tx:.1f}" y="{y - th:.1f}" width="{tw}" height="{th + 1}" fill="url(#vcKostelZed)"/>',
           f'<path d="M{tx + 2:.1f} {y:.1f}V{y - th:.1f}M{tx + tw - 2:.1f} {y:.1f}V{y - th:.1f}" stroke="#e2d6bd" '
           'stroke-opacity=".35" stroke-width="2.6"/>']
    for ry in (34, 64):
        out.append(f'<rect x="{tx - 1.5:.1f}" y="{y - ry:.1f}" width="{tw + 3}" height="2.6" fill="#cdbfa3"/>'
                   f'<rect x="{tx - 1.5:.1f}" y="{y - ry - 1.4:.1f}" width="{tw + 3}" height="1.6" rx=".8" fill="#f3f7fd"/>')
    out.append(f'<rect x="{tx - 3:.1f}" y="{y - th - 3:.1f}" width="{tw + 6}" height="3.4" fill="#cdbfa3"/>'
               f'<rect x="{tx - 3:.1f}" y="{y - th - 4.6:.1f}" width="{tw + 6}" height="2" rx="1" fill="#f3f7fd"/>')
    # portál s otevřenými dveřmi — světlo se rozlévá na sníh
    out.append(f'<ellipse cx="{cx:.1f}" cy="{y + 5:.1f}" rx="30" ry="7" fill="url(#vcSvitZem)"/>'
               f'<ellipse cx="{cx:.1f}" cy="{y - 9:.1f}" rx="15" ry="15" fill="url(#vcOknoZare)"/>'
               + _tvar_okna(cx - 6.2, y - 18, 12.4, 18, True, '#d9cdb4')
               + _tvar_okna(cx - 4.6, y - 16.4, 9.2, 16.4, True, 'url(#vcSklo)')
               + f'<path d="M{cx - 8:.1f} {y + 1:.1f}h16v2h-16Z" fill="#b9b2a6"/>')
    out.append(_okenko(cx - 3.6, y - 56, 7.2, 14, rnd, True, True))
    hy = y - 78
    out.append(f'<circle cx="{cx:.1f}" cy="{hy:.1f}" r="14" fill="url(#vcOknoZare)"/>'
               f'<circle cx="{cx:.1f}" cy="{hy:.1f}" r="6.6" fill="url(#vcZlato)"/>'
               f'<circle cx="{cx:.1f}" cy="{hy:.1f}" r="5.4" fill="#fff4dc"/>'
               f'<path d="M{cx:.1f} {hy:.1f}V{hy - 4:.1f}M{cx:.1f} {hy:.1f}L{cx + 2.8:.1f} {hy + 1.2:.1f}" '
               'stroke="#2a1d12" stroke-width=".8" stroke-linecap="round"/>')
    out.append(_cibule(cx, y - th - 4))
    return ''.join(out)


def _strom_naves(x: float, y: float, h: float, rnd: random.Random) -> str:
    """Rozsvícený strom na návsi: patra s převislými větvemi, sníh na jejich okrajích, spirála
    světýlek přes celý strom, pár koulí a hvězda se září. (x, y) = pata kmene."""
    out = [f'<ellipse cx="{x:.1f}" cy="{y - h * .5:.1f}" rx="{h * .8:.1f}" ry="{h * .75:.1f}" fill="url(#vcOpar)"/>',
           f'<ellipse cx="{x:.1f}" cy="{y + 3:.1f}" rx="{h * .6:.1f}" ry="8" fill="url(#vcSvitZem)"/>',
           f'<rect x="{x - 3:.1f}" y="{y - 12:.1f}" width="6" height="13" fill="#3a2416"/>']
    n, vrch = 6, y - h
    patra = []
    for i in range(n):
        top = vrch + (h - 12) * i / n * .78
        dno = vrch + (h - 12) * (i + 1) / n + 1
        pul = h * (.1 + .3 * (i + 1) / n)
        patra.append((top, dno, pul))
    for i, (top, dno, pul) in enumerate(patra):
        m = 4 + i
        sp = [(x - pul + 2 * pul * k / m, dno) for k in range(m + 1)]
        okraj = ''.join(f'Q{(a[0] + b[0]) / 2:.1f} {dno - 5 - i * .4:.1f} {b[0]:.1f} {b[1]:.1f}' for a, b in zip(sp, sp[1:]))
        obrys = (f'M{x:.1f} {top:.1f}Q{x - pul * .45:.1f} {dno - (dno - top) * .35:.1f} {x - pul:.1f} {dno:.1f}'
                 f'{okraj}Q{x + pul * .45:.1f} {dno - (dno - top) * .35:.1f} {x:.1f} {top:.1f}Z')
        out.append(f'<path d="{obrys}" fill="url(#vcJedleNaves)"/>')
        out.append(f'<path d="M{x - pul:.1f} {dno - 1.2:.1f}{okraj.replace(f" {dno:.1f}Q", f" {dno - 1.2:.1f}Q")}" '
                   f'stroke="#f3f7fd" stroke-width="2.2" fill="none" stroke-linecap="round" '
                   f'transform="translate(0 -1.2)" stroke-opacity=".92"/>')
    # Spirála světýlek: řetěz klesá zleva doprava a zpět, vždy z okraje na okraj patra
    body = []
    for i, (top, dno, pul) in enumerate(patra[1:], 1):
        k = .82
        a, b = (x - pul * k, dno - 3), (x + pul * k, dno - (dno - top) * .5)
        if i % 2 == 0:
            a, b = (x + pul * k, dno - 3), (x - pul * k, dno - (dno - top) * .5)
        body += [a, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2 + 3), b]
    out.append(_zarovky(body, rnd, krok=5, prohyb=0, r=1.15))
    for _ in range(14):
        i = rnd.randrange(1, n)
        top, dno, pul = patra[i]
        yy = rnd.uniform(top + (dno - top) * .45, dno - 4)
        sirka = pul * (yy - top) / (dno - top) * .8
        out.append(f'<circle cx="{x + rnd.uniform(-sirka, sirka):.1f}" cy="{yy:.1f}" r="1.9" '
                   f'fill="url(#vcKoule{rnd.choice(("Cervena", "Zlata", "Sampan", "Nocni"))})"/>')
    out.append(f'<circle class="vc-betlem-zare" cx="{x:.1f}" cy="{vrch - 3:.1f}" r="20" fill="url(#vcZar)"/>')
    out.append(_hvezda_fasety(x, vrch - 3, 6.5))
    for dx, w, hh, c in ((-15, 9, 6, 'Cerv'), (-6, 7, 8, 'Zlat'), (6, 10, 5.5, 'Noc'), (14, 7, 7, 'Smar')):
        out.append(f'<rect x="{x + dx - w / 2:.1f}" y="{y - hh:.1f}" width="{w}" height="{hh}" fill="url(#vcDar{c})"/>'
                   f'<path d="M{x + dx:.1f} {y - hh:.1f}V{y:.1f}" stroke="#f6dc8e" stroke-width="1"/>')
    return ''.join(out)


def _stanek(x: float, y: float, w: float, pruh: str, rnd: random.Random) -> str:
    """Stánek vánočního trhu: rozsvícený pult s perníčky a ozdobami, pruhovaná markýza, stříška se sněhem."""
    h = 24
    out = [f'<ellipse cx="{x + w / 2:.1f}" cy="{y + 3:.1f}" rx="{w * .9:.1f}" ry="6.5" fill="url(#vcSvitZem)"/>',
           f'<rect x="{x + 1:.1f}" y="{y - h:.1f}" width="{w - 2:.1f}" height="{h:.1f}" fill="url(#vcStanek)"/>']
    for yy in (y - h + 10, y - h + 15.5):
        out.append(f'<rect x="{x + 2:.1f}" y="{yy + 1.6:.1f}" width="{w - 4:.1f}" height=".9" fill="#7a4a24"/>')
        xx = x + 4.5
        while xx < x + w - 4:
            druh = rnd.random()
            if druh < .4:
                out.append(f'<path d="M{xx:.1f} {yy + 1.4:.1f}C{xx - 2.4:.1f} {yy - .4:.1f} {xx - 1.2:.1f} {yy - 2.4:.1f} '
                           f'{xx:.1f} {yy - 1:.1f}C{xx + 1.2:.1f} {yy - 2.4:.1f} {xx + 2.4:.1f} {yy - .4:.1f} {xx:.1f} {yy + 1.4:.1f}Z" '
                           'fill="#a8642d" stroke="#fff3e0" stroke-width=".35"/>')
            elif druh < .78:
                out.append(f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="1.3" fill="{rnd.choice(("#d4213a", "#e6b84a", "#2f8a5f"))}"/>')
            else:
                out.append(f'<rect x="{xx - .7:.1f}" y="{yy - 2.2:.1f}" width="1.4" height="3.6" fill="#f4e7cc"/>')
            xx += rnd.uniform(3.2, 4.6)
    out.append(f'<rect x="{x:.1f}" y="{y - 9:.1f}" width="{w:.1f}" height="9.5" fill="#4a2f1c"/>'
               f'<path d="M{x + w / 3:.1f} {y - 9:.1f}V{y:.1f}M{x + 2 * w / 3:.1f} {y - 9:.1f}V{y:.1f}" stroke="#2c1a0e" stroke-width=".7"/>'
               f'<rect x="{x - 1:.1f}" y="{y - 10.6:.1f}" width="{w + 2:.1f}" height="2" fill="#6b4629"/>'
               f'<path d="M{x - .5:.1f} {y - h:.1f}V{y:.1f}M{x + w + .5:.1f} {y - h:.1f}V{y:.1f}" stroke="#2c1a0e" stroke-width="2"/>')
    pruhy = int(w // 4)
    for k in range(pruhy):
        c = pruh if k % 2 == 0 else '#f1e6d2'
        px = x + w * k / pruhy
        out.append(f'<rect x="{px:.1f}" y="{y - h:.1f}" width="{w / pruhy + .1:.2f}" height="5" fill="{c}"/>'
                   f'<circle cx="{px + w / pruhy / 2:.1f}" cy="{y - h + 5:.1f}" r="{w / pruhy / 2:.2f}" fill="{c}"/>')
    out.append(f'<path d="M{x - 4:.1f} {y - h:.1f}L{x + w / 2:.1f} {y - h - 12:.1f}L{x + w + 4:.1f} {y - h:.1f}Z" fill="#3b2a1e"/>'
               f'<path d="M{x - 4.5:.1f} {y - h - .8:.1f}L{x + w / 2:.1f} {y - h - 13.4:.1f}L{x + w + 4.5:.1f} {y - h - .8:.1f}" '
               'stroke="#f1f5fc" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
    out.append(_zarovky([(x, y - h + 8.5), (x + w, y - h + 8.5)], rnd, krok=4.2, prohyb=1, r=.9))
    return ''.join(out)


def _lampa(x: float, y: float, h: float = 42) -> str:
    """Pouliční lucerna se sněhovou čepičkou, září a kruhem světla na sněhu; (x, y) = pata sloupu."""
    ly = y - h
    return (f'<ellipse cx="{x:.1f}" cy="{y + 1:.1f}" rx="24" ry="5.5" fill="url(#vcSvitZem)"/>'
            f'<circle cx="{x:.1f}" cy="{ly + 4:.1f}" r="22" fill="url(#vcLampa)"/>'
            f'<rect x="{x - .9:.1f}" y="{ly + 8:.1f}" width="1.8" height="{h - 8:.1f}" fill="#1b2133"/>'
            f'<path d="M{x - 2.6:.1f} {y:.1f}h5.2l-1-5h-3.2ZM{x - 3:.1f} {ly + 8:.1f}h6l-1-1.4h-4Z" fill="#1b2133"/>'
            f'<path d="M{x - 3.6:.1f} {ly:.1f}H{x + 3.6:.1f}L{x + 2.6:.1f} {ly + 7:.1f}H{x - 2.6:.1f}Z" fill="#ffe4a6" '
            'stroke="#1b2133" stroke-width=".8"/>'
            f'<path d="M{x - 5:.1f} {ly:.1f}L{x:.1f} {ly - 4.5:.1f}L{x + 5:.1f} {ly:.1f}Z" fill="#1b2133"/>'
            f'<path d="M{x - 5.4:.1f} {ly - .2:.1f}Q{x - 3:.1f} {ly - 4:.1f} {x:.1f} {ly - 5.6:.1f}Q{x + 3:.1f} {ly - 4:.1f} '
            f'{x + 5.4:.1f} {ly - .2:.1f}Q{x:.1f} {ly - 2.4:.1f} {x - 5.4:.1f} {ly - .2:.1f}Z" fill="#f3f7fd"/>'
            f'<circle cx="{x:.1f}" cy="{ly + 3.5:.1f}" r="1.6" fill="#fffaf0"/>')


def _postava(x: float, y: float, s: float = 1.0, kabat: str = '#1c2238', cepice: str = '#c8202b',
             sala: str = '#c8202b', sane: bool = False) -> str:
    """Chodec v zimním kabátě s čepicí a šálou (případně dítě se sáňkami); (x, y) = mezi chodidly."""
    return (f'<g transform="translate({x:.1f} {y:.1f}) scale({s})">'
            '<ellipse cx="0" cy=".4" rx="4.6" ry="1.1" fill="#0b1226" fill-opacity=".25"/>'
            + ('<path d="M3-4.6L9-1.2M7 0h10q1.6 0 1.6-1.6M8.5-1.6h8.5" stroke="#6b4629" stroke-width="1.1" fill="none" '
               'stroke-linecap="round"/>' if sane else '')
            + '<path d="M-2 0V-4M1.2 0V-4" stroke="#141826" stroke-width="1.5" stroke-linecap="round"/>'
            f'<path d="M-3.4-2.6L-2.6-10.6Q0-12.6 2.6-10.6L3.4-2.6Q0-1.8-3.4-2.6Z" fill="{kabat}"/>'
            f'<path d="M-2.4-10.8H2.4V-9.3H-2.4ZM1-9.5L1.8-6.4H.4Z" fill="{sala}"/>'
            '<circle cx="0" cy="-13.4" r="2.25" fill="#d9ad90"/>'
            f'<path d="M-2.4-13.7Q-2.2-17.4 0-17.6Q2.2-17.4 2.4-13.7Z" fill="{cepice}"/>'
            '<circle cx="0" cy="-18" r=".95" fill="#f3f7fd"/>'
            '<path d="M-2.4-13.7H2.4" stroke="#f3f7fd" stroke-width=".9"/></g>')


def _snehulak(x: float, y: float) -> str:
    """Sněhulák s cylindrem, mrkví a šálou; (x, y) = pata."""
    return (f'<g transform="translate({x:.1f} {y:.1f})">'
            '<ellipse cx="0" cy=".6" rx="9" ry="2" fill="#0b1226" fill-opacity=".2"/>'
            '<path d="M-4.5-16L-11-21.5M-9-19.8L-10.5-23M4.5-16L10.5-22M9-20.5L11.5-23" stroke="#5a3a22" '
            'stroke-width="1" stroke-linecap="round"/>'
            '<circle cx="0" cy="-6.5" r="7" fill="url(#vcSnehulak)"/>'
            '<circle cx="0" cy="-16" r="5.2" fill="url(#vcSnehulak)"/>'
            '<circle cx="0" cy="-23.6" r="3.8" fill="url(#vcSnehulak)"/>'
            '<path d="M-3.8-20.2Q0-18.6 3.8-20.2V-19Q0-17.4-3.8-19ZM2-19.4L3.4-14.6H1.2Z" fill="#c8202b"/>'
            '<rect x="-4.4" y="-27.5" width="8.8" height="1.3" fill="#16161e"/>'
            '<rect x="-3" y="-32" width="6" height="4.8" fill="#16161e"/>'
            '<rect x="-3" y="-28.6" width="6" height="1" fill="#c8202b"/>'
            '<circle cx="-1.3" cy="-24.4" r=".55" fill="#16161e"/><circle cx="1.3" cy="-24.4" r=".55" fill="#16161e"/>'
            '<path d="M.3-23.3L5.2-22.6.3-22Z" fill="#f08a24"/>'
            '<circle cx="0" cy="-14.5" r=".6" fill="#16161e"/><circle cx="0" cy="-11.8" r=".6" fill="#16161e"/></g>')


def _plot(x0: float, x1: float, y: float) -> str:
    """Laťkový plot se sněhem na latích a na horním břevnu."""
    laty = ''.join(f'M{xi:.1f} {y:.1f}V{y - 8.5:.1f}l1-1.2 1 1.2V{y:.1f}Z'
                   for xi in (x0 + k * 4 for k in range(int((x1 - x0) / 4) + 1)))
    cepicky = ''.join(f'<ellipse cx="{xi + 1:.1f}" cy="{y - 9.4:.1f}" rx="1.5" ry=".8" fill="#f3f7fd"/>'
                      for xi in (x0 + k * 4 for k in range(int((x1 - x0) / 4) + 1)))
    return (f'<rect x="{x0 - 1:.1f}" y="{y - 6.4:.1f}" width="{x1 - x0 + 4:.1f}" height="1.2" fill="#2e2016"/>'
            f'<rect x="{x0 - 1:.1f}" y="{y - 3:.1f}" width="{x1 - x0 + 4:.1f}" height="1.2" fill="#2e2016"/>'
            f'<path d="{laty}" fill="#4a3424"/>' + cepicky
            + f'<rect x="{x0 - 1:.1f}" y="{y - 7.4:.1f}" width="{x1 - x0 + 4:.1f}" height="1.2" rx=".6" fill="#f3f7fd"/>')


def _betlem(x: float) -> str:
    """Osvětlený betlém na kopci: chlév se zasněženou střechou, svatý Josef s holí,
    klečící Panna Marie a jesličky, ze kterých se line světlo."""
    y = _y_stred(x) + 5
    return (f'<g transform="translate({x:.1f} {y:.1f}) scale(1.25)">'
            '<ellipse class="vc-betlem-zare" cx="0" cy="-26" rx="95" ry="62" fill="url(#vcZar)" opacity=".5"/>'
            '<ellipse cx="0" cy="2" rx="80" ry="9" fill="url(#vcSvitZem)"/>'
            '<path d="M-38 0V-40H38V0Z" fill="url(#vcStaj)"/>'
            '<path d="M-30 0h60" stroke="#e0b25a" stroke-width="2.2" stroke-dasharray="3 2" opacity=".75"/>'
            '<path d="M-41 0V-37h5V0ZM36 0V-37h5V0Z" fill="#3a2312"/>'
            # sv. Josef s holí
            '<path d="M-27 0C-27-10-25-20-21-24C-19-25-17-25-15-24C-12-20-11-10-11 0Z" fill="#2b160a"/>'
            '<circle cx="-18" cy="-28" r="4.2" fill="#2b160a"/>'
            '<path d="M-29.5-37V0" stroke="#2b160a" stroke-width="1.8" stroke-linecap="round"/>'
            # Panna Marie (klečí, závoj)
            '<path d="M9 0C9-6 11-13 14-16C16-18 20-18 22-16C25-12 27-5 28 0Z" fill="#1f2a52"/>'
            '<path d="M13-15C12-21 14-26 18.5-26C23-26 24.5-21 23-15Z" fill="#1f2a52"/>'
            # jesličky a Ježíšek
            '<circle class="vc-dite" cx="0" cy="-8" r="13" fill="url(#vcZar)"/>'
            '<path d="M-9-6H9L6 0H-6Z" fill="#5a3517"/><path d="M-8-6L-4 0M8-6L4 0" stroke="#3a2312" stroke-width="1.2"/>'
            '<ellipse cx="0" cy="-7.4" rx="5.5" ry="2.3" fill="#fff4d6"/>'
            # střecha se sněhem
            '<path d="M-52-35L0-62 52-35 47-32 0-56-47-32Z" fill="#4e331c"/>'
            '<path d="M-53-36L0-63.5 53-36" stroke="url(#vcSnih)" stroke-width="5" fill="none" stroke-linejoin="round" '
            'stroke-linecap="round"/>'
            '<path d="M-40-41.5v4M-27-48v3.4M24-49.5v3M38-42.5v4.4" stroke="#e8eef9" stroke-width="1.4" stroke-linecap="round"/>'
            '</g>')


# ===== Zamrzlé jezero: bruslaři a rybář u díry v ledu =====
# Bruslaři krouží po elipse proti směru hodin: na bližší půlce jedou doprava, na vzdálenější
# doleva. Každý je nakreslený dvakrát — kopie „vpředu“ (otočená doprava) a „vzadu“ (doleva)
# leží v různých vrstvách a skokem se střídají přes opacity, takže pořadí vrstev vůči piruetě
# uprostřed sedí po celé kolo. Pohyb a střídání jsou CSS keyframes generované tady (_JEZERO_CSS);
# bez animací (prefers-reduced-motion) zůstane každý stát na svém startovním místě.

def _kf(nazev: str, snimky) -> str:
    return f'@keyframes {nazev} {{ ' + ' '.join(f'{p:.2f}% {{ {v} }}' for p, v in snimky) + ' }\n'


def _breh_jezera() -> str:
    """Obrys jezera: elipsa s nepravidelným břehem, hladká uzavřená křivka."""
    rnd = random.Random(77)
    body = []
    for k in range(40):
        t = 2 * math.pi * k / 40
        r = 1 + .035 * math.sin(3 * t + .7) + .02 * math.sin(7 * t + 2) + rnd.uniform(-.01, .01)
        body.append((_JX + _JRX * r * math.cos(t), _JY + _JRY * r * math.sin(t)))
    stredy = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(body, body[1:] + body[:1])]
    return (f'M{stredy[-1][0]:.1f} {stredy[-1][1]:.1f}'
            + ''.join(f'Q{p[0]:.1f} {p[1]:.1f} {m[0]:.1f} {m[1]:.1f}' for p, m in zip(body, stredy)) + 'Z')


def _rakosi(x: float, y: float, rnd: random.Random, n: int = 7) -> str:
    """Trs zasněženého rákosí a orobince na břehu."""
    out = [f'<ellipse cx="{x:.1f}" cy="{y + .6:.1f}" rx="9" ry="2.2" fill="#eef3fb"/>']
    for _ in range(n):
        x0, y0 = x + rnd.uniform(-6, 6), y + rnd.uniform(-.6, .8)
        h, ohyb = rnd.uniform(7, 15), rnd.uniform(-2.5, 2.5)
        out.append(f'<path d="M{x0:.1f} {y0:.1f}Q{x0 + ohyb * .2:.1f} {y0 - h * .6:.1f} {x0 + ohyb:.1f} {y0 - h:.1f}" '
                   'stroke="#3d3627" stroke-width=".8" fill="none" stroke-linecap="round"/>')
        if rnd.random() < .45:
            cx, cy = x0 + ohyb * .8, y0 - h * .82
            out.append(f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx=".95" ry="2.3" fill="#5a3a22" '
                       f'transform="rotate({ohyb * 5:.0f} {cx:.1f} {cy:.1f})"/>'
                       f'<ellipse cx="{cx:.1f}" cy="{cy - 1.9:.1f}" rx="1" ry=".55" fill="#f3f7fd"/>')
    return ''.join(out)


def _led() -> str:
    """Hladina: led s odleskem oblohy, teplé odrazy světel vesnice, stopy bruslí, navátý sníh, praskliny."""
    d = _breh_jezera()
    rnd = random.Random(31)
    out = [f'<clipPath id="vcJezeroClip"><path d="{d}"/></clipPath>',
           f'<path d="{d}" fill="none" stroke="#f3f7fd" stroke-width="3.5"/>',
           f'<path d="{d}" fill="url(#vcLed)"/>',
           '<g clip-path="url(#vcJezeroClip)">',
           f'<ellipse cx="{_JX - 120}" cy="{_JY - 4}" rx="320" ry="18" fill="url(#vcLedLesk)"/>']
    for x, sila in ((966, 1), (1190, .9), (874, .6), (1040, .6), (1280, .55), (664, .5), (792, .5),
                    (1064, .5), (720, .45), (1340, .4), (600, .35)):
        out.append(f'<ellipse cx="{x}" cy="{_JY - 16}" rx="{8 + 8 * sila:.0f}" ry="{16 + 12 * sila:.0f}" '
                   f'fill="url(#vcOdraz)" opacity="{.3 + .5 * sila:.2f}"/>')
    for _ in range(16):   # stopy bruslí po dráze
        rx, ry = _KRX + rnd.uniform(-45, 30), _KRY + rnd.uniform(-3, 4)
        carky = ' '.join(f'{rnd.uniform(30, 200):.0f}' for _ in range(4))
        out.append(f'<ellipse cx="{_KX + rnd.uniform(-15, 15):.0f}" cy="{_KY + rnd.uniform(-2, 2):.1f}" rx="{rx:.0f}" '
                   f'ry="{ry:.1f}" fill="none" stroke="#fff" stroke-opacity="{rnd.uniform(.1, .24):.2f}" '
                   f'stroke-width=".5" stroke-dasharray="{carky}" stroke-dashoffset="{rnd.uniform(0, 900):.0f}"/>')
    for r in (5, 7, 9.5):   # kroužky po piruetě
        out.append(f'<ellipse cx="{_PIR_X}" cy="{_PIR_Y + .4}" rx="{r}" ry="{r * .26:.1f}" fill="none" '
                   'stroke="#fff" stroke-opacity=".22" stroke-width=".5"/>')
    for _ in range(5):    # praskliny
        x, y = rnd.uniform(_JX - 330, _JX + 330), rnd.uniform(_JY - 14, _JY + 14)
        body = [(x, y)]
        for _ in range(4):
            body.append((body[-1][0] + rnd.uniform(6, 16), body[-1][1] + rnd.uniform(-2.2, 2.2)))
        out.append(f'<path d="M{_bod(body)}" stroke="#e8f2ff" stroke-opacity=".3" stroke-width=".45" fill="none"/>')
    out.append(f'<path d="{d}" fill="none" stroke="#e6edf8" stroke-opacity=".8" stroke-width="7"/>')
    for _ in range(14):   # navátý sníh podél vzdáleného břehu a v zátokách
        t = rnd.uniform(math.pi * 1.05, math.pi * 1.95) if rnd.random() < .7 else rnd.choice((rnd.uniform(-.3, .3), rnd.uniform(2.8, 3.5)))
        x, y = _JX + _JRX * .97 * math.cos(t), _JY + _JRY * .9 * math.sin(t)
        out.append(f'<ellipse cx="{x:.1f}" cy="{y + 1.5:.1f}" rx="{rnd.uniform(10, 34):.0f}" ry="{rnd.uniform(1.5, 3.2):.1f}" '
                   f'fill="#eef3fb" fill-opacity="{rnd.uniform(.5, .85):.2f}"/>')
    out.append('</g>')
    out += [_rakosi(_JX - _JRX + 18, _JY - 3, rnd), _rakosi(_JX + _JRX - 14, _JY - 6, rnd, 6),
            _rakosi(760, _JY - 25, rnd, 5)]
    return ''.join(out)


def _bruslar(kabat: str, cepice: str, sala: str, *, boty: str = '#f1f3f8', sukne: bool = False,
             ruka_p=(6.0, -10.8), ruka_z=(-2.0, -11.4), hyb_p: bool = True, hyb_z: bool = True,
             sala_vlaje: bool = False, bambule: bool = True, zpozdeni: float = 0, odraz: bool = False) -> str:
    """Bruslař z boku jedoucí doprava, brusle v (0, 0), výška ~21. Zadní noha se odráží, ruce se
    pohupují (pokud nedrží za ruku někoho jiného). `odraz` — kopie pro odraz v ledu, bez animací."""
    kalhoty, rameno = '#1d2233', (2.8, -14.6)
    styl = f' style="animation-delay:-{zpozdeni:.2f}s"' if zpozdeni else ''

    def trida(nazev: str, hybe: bool = True) -> str:
        return '' if odraz or not hybe else f' class="{nazev}"{styl}'

    def ruka(cil) -> str:
        lx, ly = (rameno[0] + cil[0]) / 2 + .5, (rameno[1] + cil[1]) / 2 + .9
        return (f'<path d="M{rameno[0]} {rameno[1]}L{lx:.1f} {ly:.1f}L{cil[0]:.1f} {cil[1]:.1f}" stroke="{kabat}" '
                'stroke-width="1.7" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<circle cx="{cil[0]:.1f}" cy="{cil[1]:.1f}" r=".85" fill="{cepice}"/>')
    trup = 'M-3 -5.8L2.6 -6.2L4.4 -14.2Q3.4 -16.6 1.2 -15.9Z' if sukne else 'M-2 -8.2L2 -8.4L4.4 -14.2Q3.4 -16.6 1.2 -15.9Z'
    stin = 'M-3 -5.8L-1.5 -5.9L2.3 -15.5Q1.7 -16 1.2 -15.9Z' if sukne else 'M-2 -8.2L-.7 -8.3L2.3 -15.5Q1.7 -16 1.2 -15.9Z'
    out = [] if odraz else ['<ellipse cx="-.8" cy=".4" rx="5.6" ry="1" fill="#0b1a3a" fill-opacity=".25"/>']
    out += [
        f'<g{trida("vc-br-rz", hyb_z)}>{ruka(ruka_z)}</g>',
        f'<g{trida("vc-br-noha")}>'
        f'<path d="M0 -9.4L-3.2 -5.9L-6.4 -3.8" stroke="{kalhoty}" stroke-width="2" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="M-7.1 -4.2L-5.4 -2.9" stroke="{boty}" stroke-width="2.2" stroke-linecap="round"/>'
        '<path d="M-8.4 -3.2L-4.6 -1.3" stroke="#c9d3e6" stroke-width=".55" stroke-linecap="round"/></g>',
        f'<path d="M0 -9.4L1.7 -5.2L.6 -1.7" stroke="{kalhoty}" stroke-width="2.1" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>',
        f'<path d="M.1 -1.4H2.7" stroke="{boty}" stroke-width="2.4" stroke-linecap="round"/>',
        '<path d="M-1.8 .1H3.9" stroke="#c9d3e6" stroke-width=".6" stroke-linecap="round"/>',
        f'<path d="{trup}" fill="{kabat}"/><path d="{stin}" fill="#000" fill-opacity=".2"/>',
        (f'<g{trida("vc-br-sala")}><path d="M2.2 -15.2Q.4 -16 -1.4 -15.1Q-3.2 -14.3 -5 -15.3" stroke="{sala}" '
         'stroke-width="1.2" fill="none" stroke-linecap="round"/></g>') if sala_vlaje else
        f'<path d="M2.4 -15.1L1.8 -12.9" stroke="{sala}" stroke-width="1.1" stroke-linecap="round"/>',
        '<circle cx="4" cy="-17.6" r="2.05" fill="#e2b597"/>',
        f'<path d="M1.9 -17.9Q2 -20.8 4.2 -20.7Q6.2 -20.5 6.1 -18Z" fill="{cepice}"/>',
        '<path d="M1.9 -17.9H6.1" stroke="#fff" stroke-opacity=".85" stroke-width=".9" stroke-linecap="round"/>',
        '<circle cx="3.3" cy="-21" r="1" fill="#fff"/>' if bambule else '',
        f'<path d="M2.1 -15.5Q3.6 -14.7 5 -15.6" stroke="{sala}" stroke-width="1.4" fill="none" stroke-linecap="round"/>',
        f'<g{trida("vc-br-rp", hyb_p)}>{ruka(ruka_p)}</g>',
    ]
    return ''.join(out)


def _par(odraz: bool) -> str:
    """Pár držící se za ruce — on kousek za ní."""
    return (f'<g transform="translate(-6.4 -1.6)">'
            + _bruslar('#22304f', '#2f7347', '#2f7347', boty='#1b1b22', ruka_p=(5.2, -9.8), hyb_p=False,
                       zpozdeni=.35, odraz=odraz) + '</g>'
            + _bruslar('#b8202e', '#f3f0ea', '#f3f0ea', sukne=True, ruka_z=(-1.2, -11.4), hyb_z=False, odraz=odraz))


def _solo(odraz: bool) -> str:
    return _bruslar('#24365f', '#c8202b', '#f0e6d2', boty='#1b1b22', sala_vlaje=True, zpozdeni=.7, odraz=odraz)


def _maminka_s_ditetem(odraz: bool) -> str:
    """Maminka vede za ruku malé dítě, které jede za ní."""
    return ('<g transform="translate(-6.2 .4) scale(.66)">'
            + _bruslar('#e6a524', '#2f7347', '#c8202b', ruka_p=(6.97, -16.36), hyb_p=False, zpozdeni=.5, odraz=odraz)
            + '</g>'
            + _bruslar('#2f6b4f', '#e0b04a', '#c8202b', sukne=True, ruka_z=(-1.6, -10.4), hyb_z=False,
                       zpozdeni=.15, odraz=odraz))


def _deda(odraz: bool) -> str:
    """Starší pán s rukama za zády."""
    return _bruslar('#5a3d2a', '#3a2a20', '#7a2040', boty='#1b1b22', ruka_p=(-1.2, -9.8), ruka_z=(-1.8, -10),
                    hyb_p=False, hyb_z=False, bambule=False, zpozdeni=.9, odraz=odraz)


def _krasobruslarka(odraz: bool = False) -> str:
    """Krasobruslařka v piruetě: ruce v oblouku nad hlavou, zvednutá noha. Neviditelný obdélník
    dělá bbox souměrný kolem chodidla, aby se točila kolem vlastní osy (fill-box 50 % 100 %)."""
    saty, kuze = '#c2185b', '#f1d2c2'
    out = [] if odraz else ['<ellipse cx="0" cy=".4" rx="4" ry=".9" fill="#0b1a3a" fill-opacity=".25"/>']
    out += ['<rect x="-7" y="-22" width="14" height="22" fill="none"/>',
            f'<path d="M-.3 -8.8L-3.6 -10.2L-5.8 -8.4" stroke="{kuze}" stroke-width="1.5" fill="none" '
            'stroke-linecap="round" stroke-linejoin="round"/>',
            '<path d="M-6.4 -8.9L-5.6 -7.3" stroke="#f1f3f8" stroke-width="2" stroke-linecap="round"/>',
            '<path d="M-7.4 -7.6L-5.4 -6.3" stroke="#c9d3e6" stroke-width=".5" stroke-linecap="round"/>',
            f'<path d="M0 -8.8L.2 -1.8" stroke="{kuze}" stroke-width="1.6" stroke-linecap="round"/>',
            '<path d="M-.4 -1.5H1.8" stroke="#f1f3f8" stroke-width="2.2" stroke-linecap="round"/>',
            '<path d="M-1.6 .1H3" stroke="#c9d3e6" stroke-width=".6" stroke-linecap="round"/>',
            f'<path d="M-3.6 -8Q0 -6.6 3.6 -8.2L1.4 -11.6H-1.2Z" fill="{saty}"/>',
            f'<path d="M-1.2 -11.6H1.4L1.3 -15.6Q.1 -16.3 -1.1 -15.6Z" fill="{saty}"/>',
            f'<circle cx=".2" cy="-17.4" r="1.9" fill="{kuze}"/>',
            '<path d="M-1.7 -17.3Q-1.6 -19.4 .3 -19.4Q2 -19.3 2 -17.9Q.6 -18.6 -1.7 -17.3Z" fill="#4a2a18"/>'
            '<circle cx="-.7" cy="-19.6" r=".9" fill="#4a2a18"/>',
            f'<path d="M-.8 -15.2Q-3.4 -18.4 -.6 -21.2M1 -15.2Q3.6 -18.4 .9 -21.2" stroke="{kuze}" stroke-width="1.1" '
            'fill="none" stroke-linecap="round"/>',
            '<g fill="#fff">' + ''.join(f'<circle cx="{x}" cy="{y}" r=".28"/>'
                                         for x, y in ((-2, -8.4), (0, -9.6), (1.8, -8.6), (.2, -13), (-.4, -14.6))) + '</g>']
    return ''.join(out)


def _drahy_bod(u: float):
    """Bod dráhy bruslařů v podílu kola u: (x, y, perspektivní měřítko). u=0 levý konec, 0–0,5 bližší půlka."""
    t = 2 * math.pi * u
    return _KX - _KRX * math.cos(t), _KY + _KRY * math.sin(t), 1 + .07 * math.sin(t)


def _bruslari() -> tuple[str, str, str]:
    """Vrací (vzadu, vpředu, css) — kopie na vzdálené půlce dráhy, na bližší půlce a jejich keyframes."""
    jednotky = ((0.0, _par), (.25, _solo), (.5, _maminka_s_ditetem), (.75, _deda))
    n = 36
    vzadu, vpredu, css = [], [], []
    for i, (faze, postava) in enumerate(jednotky):
        x0, y0, _ = _drahy_bod(faze)
        snimky = []
        for k in range(n + 1):
            x, y, s = _drahy_bod(faze + k / n)
            snimky.append((100 * k / n, f'transform: translate({x - x0:.1f}px, {y - y0:.1f}px) scale({s:.3f})'))
        css.append(_kf(f'vc-br{i}', snimky))
        for kopie, seznam in (('n', vpredu), ('z', vzadu)):
            def vidi(u: float, kopie=kopie) -> int:
                return int(((u % 1) < .5) == (kopie == 'n'))
            zlomy = sorted({0.0, (.5 - faze) % 1, (1 - faze) % 1})
            css.append(_kf(f'vc-br{i}{kopie}', [(100 * p, f'opacity: {vidi(faze + p + 1e-6)}') for p in zlomy]
                           + [(100, f'opacity: {vidi(faze + 1e-6)}')]))
            sx = _BR_S if kopie == 'n' else -_BR_S
            seznam.append(
                f'<g class="vc-br-pohyb" style="transform-origin:{x0:.1f}px {y0:.1f}px;animation-name:vc-br{i}">'
                f'<g class="vc-br-vid" style="animation-name:vc-br{i}{kopie}" opacity="{vidi(faze + 1e-6)}">'
                f'<g transform="translate({x0:.1f} {y0:.1f}) scale({sx} {-_BR_S * .8})" opacity=".13">{postava(True)}</g>'
                f'<g transform="translate({x0:.1f} {y0:.1f}) scale({sx} {_BR_S})">{postava(False)}</g></g></g>')
    return ''.join(vzadu), ''.join(vpredu), ''.join(css)


def _pirueta() -> str:
    return (f'<g transform="translate({_PIR_X} {_PIR_Y}) scale({_BR_S} {-_BR_S * .8})" opacity=".13">'
            f'<g class="vc-pirueta">{_krasobruslarka(True)}</g></g>'
            f'<g transform="translate({_PIR_X} {_PIR_Y}) scale({_BR_S})"><g class="vc-pirueta">{_krasobruslarka()}</g></g>')


# Rybář — lokální souřadnice (před měřítkem _BR_S), počátek pod stoličkou na ledu.
_RB_RUCE = (5.6, -10.4)      # úchop prutu = osa otáčení prutu
_RB_PRUT = (12.0, -3.4)      # špička prutu vůči rukám
_RB_DIRA = (17.6, .6)
_RB_KYBL = (10.4, 3.4)       # střed dna kbelíku; okraj je o 5,4 výš
_RB_OKRAJ = -2.0


def _otoc(v, a: float):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return v[0] * c - v[1] * s, v[0] * s + v[1] * c


def _rybar_stav(p: float):
    """Stav v procentech cyklu: (úhel prutu °, ústa kapra lokálně, natočení kapra °, viditelnost)."""
    def spicka(a):
        r = _otoc(_RB_PRUT, a)
        return _RB_RUCE[0] + r[0], _RB_RUCE[1] + r[1]

    def visi(a):
        x, y = spicka(a)
        return x, y + 2.5

    def mezi(t, a, b):
        return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t

    hluboko, zabrany = (_RB_DIRA[0], _RB_DIRA[1] + 5), (_RB_DIRA[0], _RB_DIRA[1] + 4)
    nahore = (_RB_DIRA[0], visi(-26)[1])
    v_kyblu = (visi(-48)[0], _RB_OKRAJ + .8)
    if 30 <= p < 36:   # ťukání — ryba ochutnává
        body = ((30, 0), (31, 5), (32, 0), (34, 6), (35.5, 0), (36, 0))
        for (p0, a0), (p1, a1) in zip(body, body[1:]):
            if p0 <= p <= p1:
                return a0 + (a1 - a0) * (p - p0) / (p1 - p0), hluboko, 0, 1
    if 50 <= p < 51:   # záběr
        return -12 * (p - 50), mezi(p - 50, hluboko, zabrany), 0, 1
    if 51 <= p < 57:   # vytahuje kapra svisle z díry, kapr se zmítá
        t = (p - 51) / 6
        return -12 - 14 * t, mezi(t, zabrany, nahore), 9 * (1 if round((p - 51) / .5) % 2 else -1), 1
    if 57 <= p < 59:
        return -26, mezi((p - 57) / 2, nahore, visi(-26)), 6 * (1 if round((p - 57) / .5) % 2 else -1), 1
    if 59 <= p < 75:   # visí na vlasci a mrská sebou
        return -26, visi(-26), 15 * (1 if round((p - 59) / .8) % 2 else -1) * (1 - .5 * (p - 59) / 16), 1
    if 75 <= p < 79:   # přenese ho nad kbelík
        a = -26 - 22 * (p - 75) / 4
        return a, visi(a), 0, 1
    if 79 <= p < 85.5:  # spustí do kbelíku
        return -48, mezi(min(1, (p - 79) / 6), visi(-48), v_kyblu), 0, 1
    if 85.5 <= p < 93:  # vrací návnadu do díry
        t = (p - 85.5) / 7.5
        return -48 + 48 * t, mezi(t, v_kyblu, hluboko), 0, 0
    if 93 <= p < 99.5:
        return 0, hluboko, 0, 0
    return 0, hluboko, 0, 1


def _rybar() -> tuple[str, str]:
    """Rybář na stoličce u vysekané díry: čeká, ryba ťukne, záběr, vytáhne kapra, ten se mrská
    na vlasci, pak ho spustí do kbelíku (vedle už jeden kapr čouhá) a návnadu vrátí do díry."""
    fx, fy, S = _RYBAR_X, _RYBAR_Y, _BR_S

    def A(p):
        return fx + S * p[0], fy + S * p[1]

    ruce = A(_RB_RUCE)
    dira = A(_RB_DIRA)

    def transformace(p: float):
        a, usta, f, o = _rybar_stav(p)
        r = _otoc(_RB_PRUT, a)
        spicka = ruce[0] + S * r[0], ruce[1] + S * r[1]
        m = A(usta)
        vx, vy = m[0] - spicka[0], m[1] - spicka[1]
        delka, uhel = math.hypot(vx, vy), math.degrees(math.atan2(-vx, vy))
        return ((f'translate({ruce[0]:.2f}px, {ruce[1]:.2f}px) rotate({a:.1f}deg) scale({S})',
                 f'translate({spicka[0]:.2f}px, {spicka[1]:.2f}px) rotate({uhel:.2f}deg) scale(1, {delka:.2f})',
                 f'translate({m[0]:.2f}px, {m[1]:.2f}px) rotate({f:.1f}deg) scale({S})'), o)

    casy = sorted({0, 30, 31, 32, 34, 35.5, 36, 50, 100, 85.5, 93, 99.5, 99.9}
                  | {50 + .5 * k for k in range(1, 18)} | {59 + .8 * k for k in range(1, 20)}
                  | {75 + k for k in range(5)} | {79 + 1.3 * k for k in range(1, 5)} | {86.5, 88, 89.5, 91})
    kf_prut, kf_vlasec, kf_kapr = [], [], []
    for p in casy:
        (t_prut, t_vlasec, t_kapr), o = transformace(p)
        kf_prut.append((p, f'transform: {t_prut}'))
        kf_vlasec.append((p, f'transform: {t_vlasec}'))
        kf_kapr.append((p, f'transform: {t_kapr}; opacity: {o}'))
    css = [_kf('vc-rb-prut', kf_prut), _kf('vc-rb-vlasec', kf_vlasec), _kf('vc-rb-kapr', kf_kapr)]

    # Šplouchnutí: kapky z díry, když kapr opouští vodu, a z kbelíku, když do něj dopadne
    rnd = random.Random(808)
    kapky = []
    for i in range(11):
        z_diry = i < 7
        start = (52.4 if z_diry else 81.6) + rnd.uniform(0, 1.6)
        x0, y0 = dira if z_diry else A((_RB_KYBL[0], _RB_OKRAJ))
        vx, vy = rnd.uniform(-5, 5), rnd.uniform(5, 10)
        css.append(_kf(f'vc-rb-k{i}', (
            (0, f'transform: translate({x0:.1f}px, {y0:.1f}px); opacity: 0'),
            (start, f'transform: translate({x0:.1f}px, {y0:.1f}px); opacity: 1'),
            (start + 1.1, f'transform: translate({x0 + vx:.1f}px, {y0 - vy:.1f}px); opacity: 1'),
            (start + 2.2, f'transform: translate({x0 + vx * 1.7:.1f}px, {y0 - vy * .4 + 2:.1f}px); opacity: 0'),
            (100, f'transform: translate({x0:.1f}px, {y0:.1f}px); opacity: 0'))))
        kapky.append(f'<circle class="vc-rb" style="animation-name:vc-rb-k{i}" r="{rnd.uniform(.4, .7):.2f}" '
                     f'fill="#e3f3ff" opacity="0" transform="translate({x0:.1f} {y0:.1f})"/>')

    (t_prut, t_vlasec, t_kapr), _ = transformace(0)
    svg = lambda t: t.replace('px', '').replace('deg', '').replace(',', '')

    # Oblast, kde je kapr vidět: nad hladinou v díře, v díře samé a nad okrajem kbelíku
    kx_prava = fx + S * (_RB_KYBL[0] + 3.4)
    orez = (f'<clipPath id="vcRybarClip">'
            f'<rect x="{kx_prava:.1f}" y="{fy - 80}" width="60" height="{dira[1] - fy + 80:.1f}"/>'
            f'<ellipse cx="{dira[0]:.1f}" cy="{dira[1]:.1f}" rx="{4.2 * S:.2f}" ry="{1.5 * S:.2f}"/>'
            f'<rect x="{fx - 40}" y="{fy - 80}" width="{kx_prava - fx + 40:.1f}" height="{80 + S * _RB_OKRAJ:.1f}"/>'
            '</clipPath>')
    kapr = ('<path d="M0 0C2.4 .9 2.7 4 2.3 6.2C2 7.4 1 8 0 8.1C-1 8 -2 7.4 -2.3 6.2C-2.7 4 -2.4 .9 0 0Z" fill="url(#vcKapr)"/>'
            '<path d="M2.2 2.6Q3.6 3.8 3.2 6.4L2.3 6.1Z" fill="#7a5520"/>'
            '<path d="M-.5 7.8L-2.6 10.6L0 9.6L2.6 10.6L.5 7.8Z" fill="#a8782c"/>'
            '<path d="M-1.6 3.4L-3 4.6L-1.8 4.8Z" fill="#c99a3e"/>'
            '<path d="M-1.3 3.4Q0 3 1.4 3.6M-1.2 4.8Q-.6 4.4 0 4.8Q.6 4.4 1.2 4.8M-1.1 6Q-.5 5.6 0 6Q.6 5.6 1.1 6" '
            'stroke="#6e4c1a" stroke-opacity=".45" stroke-width=".3" fill="none"/>'
            '<path d="M-1.6 2.6Q0 3.2 1.6 2.6" stroke="#6e4c1a" stroke-width=".35" fill="none"/>'
            '<circle cx=".9" cy="1.6" r=".5" fill="#1b130a"/><circle cx="1" cy="1.45" r=".17" fill="#fff"/>'
            '<path d="M.3 .3L1.5 -.5M-.3 .3L-1.3 -.4" stroke="#8a6428" stroke-width=".25"/>'
            '<ellipse cx="-.9" cy="4" rx=".5" ry="1.8" fill="#fff" fill-opacity=".35"/>')
    sceny = [
        # světlo lucerny a ledová tříšť kolem díry
        f'<ellipse cx="{A((-8.5, .8))[0]:.1f}" cy="{A((-8.5, .8))[1]:.1f}" rx="{20 * S:.1f}" ry="{4 * S:.1f}" fill="url(#vcSvitZem)"/>',
        f'<g transform="translate({fx} {fy}) scale({S})">'
        '<ellipse cx="17.6" cy=".9" rx="6.4" ry="2.3" fill="#dfe9f6"/>'
        '<path d="M11.6 .4l1.4-.8 1 .9-1.2.6ZM22.4 1.4l1.2-.7.8.8-1.3.4ZM15 2.6l1.3-.2.3.7-1.4.1ZM21 -.6l.9-.5.6.6-.9.3Z" fill="#f4f8ff"/>'
        '<ellipse cx="17.6" cy=".6" rx="4.2" ry="1.5" fill="url(#vcDira)"/>'
        '<path d="M13.5 .3Q17.6 -1.3 21.7 .3" stroke="#a9c4dc" stroke-width=".55" fill="none"/>'
        # vrták zabodnutý v ledu
        '<ellipse cx="23.4" cy=".4" rx="2" ry=".6" fill="#eef3fb"/>'
        '<path d="M23.2 .2L24 -10" stroke="#8b929e" stroke-width=".7"/>'
        '<path d="M22.9 -1.4l1 .4M23 -2.6l1 .4M23.1 -3.8l1 .4" stroke="#c3cad8" stroke-width=".45"/>'
        '<path d="M21.8 -10.2L26.2 -9.8" stroke="#3a2a1e" stroke-width="1" stroke-linecap="round"/>'
        # kbelík: vnitřek s vodou a ocasem ulovené ryby
        '<ellipse cx="10.4" cy="-2" rx="3.1" ry=".9" fill="#2c3a52"/>'
        '<ellipse cx="10.4" cy="-1.8" rx="2.7" ry=".65" fill="#3d6a85"/>'
        '<path d="M8.9 -1.9L8 -4.4L9.1 -3.7L9.9 -4.9L9.6 -1.9Z" fill="url(#vcKapr)"/></g>',
        orez + '<g clip-path="url(#vcRybarClip)">'
        f'<path class="vc-rb" style="animation-name:vc-rb-vlasec" d="M0 0V1" stroke="#dfe6f2" stroke-opacity=".85" '
        f'stroke-width=".3" transform="{svg(t_vlasec)}"/>'
        f'<g class="vc-rb" style="animation-name:vc-rb-kapr" transform="{svg(t_kapr)}">{kapr}</g>'
        + ''.join(kapky) + '</g>',
        # rybář na stoličce, termoska, lucerna
        f'<g transform="translate({fx} {fy}) scale({S})">'
        '<ellipse cx="1" cy=".5" rx="6" ry="1.1" fill="#0b1a3a" fill-opacity=".25"/>'
        '<path d="M-2.2 -5.6L2 0M2 -5.6L-2.2 0" stroke="#5a3a22" stroke-width=".7"/>'
        '<rect x="-2.8" y="-6.6" width="5.6" height="1.1" rx=".4" fill="#7a4a24"/>'
        '<rect x="-5.4" y="-3.6" width="1.8" height="3.6" rx=".5" fill="#b51f2a"/>'
        '<rect x="-5.5" y="-4.3" width="2" height=".9" rx=".3" fill="#d9d4cc"/>'
        '<path d="M-.4 -6.8H4.4" stroke="#2a2f3a" stroke-width="2.6" stroke-linecap="round"/>'
        '<path d="M4.4 -6.6L4.9 -1.4" stroke="#2a2f3a" stroke-width="2.3" stroke-linecap="round"/>'
        '<path d="M4 -1.1H7.1" stroke="#5b5348" stroke-width="2.4" stroke-linecap="round"/>'
        '<path d="M-2.8 -5.8Q-3.2 -10.6 -2 -13.6Q-.6 -15.6 1.4 -15.2Q3.4 -14.6 3.6 -11.4L3.8 -6Q.6 -5 -2.8 -5.8Z" fill="#4d5a36"/>'
        '<path d="M-2.8 -5.8Q-3.2 -10.6 -2 -13.6Q-1 -14.6 -.2 -14.6Q-1.6 -10 -1 -5.6Z" fill="#000" fill-opacity=".22"/>'
        '<path d="M-1.8 -14.2Q.2 -15.6 2.6 -14.6" stroke="#f3f7fd" stroke-width=".8" fill="none" stroke-linecap="round"/>'
        '<circle cx="2" cy="-16.9" r="2.1" fill="#dcae8e"/>'
        '<path d="M2.4 -15.6Q3.6 -14.4 4.2 -15.9Q4 -16.6 3.4 -16.2Q2.8 -15.8 2.4 -15.6Z" fill="#c9c3b8"/>'
        '<path d="M-.4 -17.2Q-.4 -20.6 2.2 -20.8Q4.6 -20.8 4.6 -17.6Z" fill="#5a3d26"/>'
        '<ellipse cx="2.1" cy="-20.6" rx="1.6" ry=".5" fill="#f3f7fd"/>'
        '<path d="M-.6 -17.6Q2 -18.6 4.8 -17.7" stroke="#8a6a48" stroke-width="1.3" fill="none" stroke-linecap="round"/>'
        '<path d="M-.5 -17.4V-15.2" stroke="#8a6a48" stroke-width="1.4" stroke-linecap="round"/>'
        '<path d="M1.6 -13.6L3.6 -10.2L5.6 -10.4" stroke="#4d5a36" stroke-width="1.8" fill="none" '
        'stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="5.6" cy="-10.4" r=".9" fill="#2a2420"/>'
        # lucerna
        '<circle cx="-8.5" cy="-3" r="9" fill="url(#vcLampa)"/>'
        '<path d="M-10 -.1h3l-.4-.8h-2.2ZM-10.2 -5.3h3.4l-1.7-1.6Z" fill="#1b2133"/>'
        '<rect x="-9.7" y="-5.2" width="2.4" height="4.4" fill="#ffd98a" stroke="#1b2133" stroke-width=".45"/>'
        '<path d="M-9.9 -6.6Q-8.5 -8.6 -7.1 -6.6" stroke="#1b2133" stroke-width=".35" fill="none"/>'
        '<circle cx="-8.5" cy="-3" r=".9" fill="#fffaf0"/></g>',
        # prut
        f'<g class="vc-rb" style="animation-name:vc-rb-prut" transform="{svg(t_prut)}">'
        '<path d="M-1.4 .5L.9 -.3" stroke="#c9a26b" stroke-width="1.3" stroke-linecap="round"/>'
        '<path d="M.9 -.3L12 -3.4" stroke="#1d1d1d" stroke-width=".55" stroke-linecap="round"/>'
        '<circle cx="-.2" cy="1" r=".8" fill="#8b929e"/><circle cx="12" cy="-3.4" r=".45" fill="#e0263b"/></g>',
        # přední stěna kbelíku (kapr do něj zajede za ni)
        f'<g transform="translate({fx} {fy}) scale({S})">'
        '<path d="M7.3 -2L8 3.4Q10.4 4.2 12.8 3.4L13.5 -2Q10.4 -1.1 7.3 -2Z" fill="url(#vcKyblik)"/>'
        '<path d="M7.6 .2Q10.4 1 13.2 .2M7.9 2.4Q10.4 3.2 12.9 2.4" stroke="#5b6476" stroke-width=".3" fill="none"/>'
        '<path d="M7.3 -2Q10.4 -1.1 13.5 -2" stroke="#e3e8f0" stroke-width=".55" fill="none"/>'
        '<path d="M7.4 -2Q10.4 -6.4 13.4 -2" stroke="#8b929e" stroke-width=".35" fill="none"/></g>',
    ]
    return ''.join(sceny), ''.join(css)


def _jezero() -> tuple[str, str]:
    vzadu, vpredu, css_br = _bruslari()
    rybar, css_rb = _rybar()
    css = (css_br + css_rb
           + _kf('vc-pirueta', [(0, 'transform: scaleX(1)'), (52, 'transform: scaleX(1)')]
                 + [(52 + 2.6 * k, f'transform: scaleX({-1 if k % 2 else 1})') for k in range(1, 11)]
                 + [(100, 'transform: scaleX(1)')]))
    return _led() + vzadu + _pirueta() + vpredu + rybar, css


_JEZERO, _JEZERO_CSS = _jezero()


def _zeme() -> str:
    rnd = random.Random(1906)
    casti = [_hory(), f'<rect x="0" y="{_NAD + 40}" width="{_ZW}" height="150" fill="url(#vcMlha)"/>',
             _kopec(_y_dal, 'url(#vcKopecDal)', 'rgba(205,218,245,.12)')]
    for x0, x1 in ((0, 500), (680, 820), (1440, 1920)):   # vzdálené lesy
        x = x0 + rnd.uniform(0, 8)
        while x < x1:
            casti.append(_jedle(x, _y_dal(x) + 5, rnd.uniform(13, 30), '#34476d', '#1b2744'))
            x += rnd.uniform(6, 15)
    casti.append(_hrad(_HRAD_X))
    # Teplá záře nad vesnicí — světla odrážená od sněhu a nízké oblačnosti
    casti.append(f'<ellipse cx="1060" cy="{_NAD + 150}" rx="560" ry="125" fill="url(#vcOpar)"/>')
    casti.append(_kopec(_y_ves, 'url(#vcKopecVes)', 'rgba(225,234,250,.45)'))
    for x, h in ((470, 30), (492, 24), (515, 34), (538, 26), (562, 31), (1104, 46), (1276, 40)):
        casti.append(_jedle(x, _y_ves(x) + 5, h, '#2a5247', '#10291f', snih=True))

    # Zadní řada vesnice: menší, chladnější, bez řetězů světel. Vlevo od středu je bok vidět vpravo
    # a kreslí se zleva, vpravo naopak — vzdálenější bok tak vždy zajede za souseda.
    def zadni(x, a, b, h, r, **kw):
        return _dum(x, _y_ves(x + a / 2) + 5, a, b, h, r, rnd, sviti=.65, ow=5, oh=6.5, **kw)
    casti += [
        zadni(640, 34, 24, 24, 22, stit=True, barva='#46507a', komin=.5),
        zadni(704, 52, 22, 22, 22, typ='roubenka', barva='#33241b'),
        zadni(786, 30, 24, 26, 24, stit=True, barva='#504a70', komin=.4),
        zadni(846, 48, 22, 22, 20, barva='#3f5670', komin=.3),
        zadni(920, 32, 24, 26, 22, stit=True, typ='hrazdeni', barva='#6f6b80'),
        _obchod_jip(1416, _y_ves(1442) + 5),
        zadni(1370, 32, 24, 26, 22, stit=True, typ='roubenka', barva='#33241b', strana=-1, komin=.6),
        zadni(1300, 48, 22, 22, 20, barva='#4c4566', strana=-1),
        zadni(1076, 32, 24, 26, 24, stit=True, barva='#4c4566', strana=-1, komin=.5),
        zadni(1000, 50, 22, 22, 20, typ='roubenka', barva='#33241b', strana=-1),
    ]
    casti.append(f'<rect x="0" y="{_NAD + 135}" width="{_ZW}" height="50" fill="url(#vcMlhaVes)"/>')

    casti.append(_kopec(_y_stred, 'url(#vcKopecStred)', 'rgba(235,242,255,.6)'))
    for x in (392, 420, 450, 604, 632):
        casti.append(_jedle(x, _y_stred(x) + 6, rnd.uniform(38, 64), '#2f5f4d', '#11301f', snih=True))
    casti.append(_betlem(522))

    # Přední řada: roubenky, štítové domy, hrázděný dům, kostel; uprostřed náves se stromem a stánky
    def predni(x, a, b, h, r, **kw):
        return _dum(x, _y_stred(x + a / 2) + 5, a, b, h, r, rnd, **kw)
    casti += [
        predni(684, 74, 30, 28, 28, typ='roubenka', barva='#3b291e', okna=3, komin=.25, svetla=True),
        predni(796, 40, 30, 34, 30, stit=True, barva='#5b5080', komin=.6),
        predni(1352, 58, 26, 30, 26, barva='#6b5d55', strana=-1, okna=3, komin=.7, svetla=True),
        predni(1290, 42, 32, 36, 30, stit=True, barva='#4b6380', strana=-1, komin=.4, svetla=True),
        _kostel(1150, _y_stred(1194) + 5, rnd),
        predni(1076, 44, 30, 38, 32, stit=True, typ='hrazdeni', barva='#837f8f', strana=-1, komin=.5),
    ]
    yn = _y_stred(966) + 6
    casti += [_strom_naves(966, yn, 128, rnd),
              _stanek(874, _y_stred(892) + 8, 36, '#c8202b', rnd),
              _stanek(1022, _y_stred(1040) + 8, 36, '#2f7347', rnd)]
    casti += [_plot(800, 862, _y_stred(830) + 13), _plot(1340, 1428, _y_stred(1384) + 13)]
    casti += [_lampa(x, _y_stred(x) + 16) for x in (664, 792, 1064, 1280)]
    casti += [_snehulak(766, _y_stred(766) + 16),
              _postava(934, yn + 9, 1, '#1c2238', '#c8202b', '#e0b04a'),
              _postava(943, yn + 9.5, .94, '#2a2140', '#2f7347', '#c8202b'),
              _postava(996, yn + 10, .72, '#24304f', '#e0b04a', '#c8202b', sane=True),
              _postava(1112, _y_stred(1112) + 14, 1, '#2a2238', '#7a2040', '#e6dccb')]

    casti.append(_JEZERO)
    casti.append(_kopec(_y_pred, 'url(#vcKopecPred)', 'rgba(255,255,255,.9)'))
    for _ in range(48):   # třpyt na sněhu
        x = rnd.uniform(0, _ZW)
        casti.append(_jiskra(x, _y_pred(x) + rnd.uniform(4, 34), rnd.uniform(.6, 1.4),
                             rnd.uniform(0, 5), rnd.uniform(2.6, 5)))
    return (f'<svg class="vc-zeme" viewBox="0 0 {_ZW} {_ZH}" preserveAspectRatio="xMidYMax slice">'
            + ''.join(casti) + '</svg>')


# ===== Vánoční strom =====
_SX = 170   # osa stromu ve viewBoxu 0 0 340 450
# Patra shora dolů: (vrchol, spodní okraj, poloviční šířka)
_PATRA = ((34, 104, 44), (62, 150, 68), (96, 200, 92), (134, 252, 114),
          (174, 304, 134), (216, 356, 152), (258, 408, 168))


def _svetylko(x: float, y: float, rnd: random.Random) -> str:
    return (f'<g class="vc-zt" style="--t:{rnd.uniform(1.6, 4.2):.1f}s;--zp:-{rnd.uniform(0, 4):.1f}s">'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{rnd.uniform(8, 11):.1f}" fill="url(#vcZar)"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="#fff8e4"/></g>')


def _patro(yt: float, yb: float, w: float, rnd: random.Random, barvy) -> str:
    """Jedno patro jehličí: obrys s převislými špičkami (spodní okraj je kužel zepředu — uprostřed
    níž), stín pod vyšším patrem, jehličky, sníh na nasvícené straně, řetěz světýlek a koule."""
    cx, h = _SX, yb - yt
    n = max(4, round(2 * w / 24))
    spicky = []
    for i in range(n + 1):
        x = cx - w + 2 * w * i / n
        spicky.append((x, yb + 11 * (1 - ((x - cx) / w) ** 2) + rnd.uniform(-2, 3)))
    d = f'M{cx} {yt}Q{cx - w * .3:.1f} {yt + h * .62:.1f} {spicky[0][0]:.1f} {spicky[0][1]:.1f}'
    for (x0, y0), (x1, y1) in zip(spicky, spicky[1:]):
        z = rnd.uniform(7, 11)
        d += f'C{x0 + (x1 - x0) * .25:.1f} {y0 - z:.1f} {x0 + (x1 - x0) * .75:.1f} {y1 - z:.1f} {x1:.1f} {y1:.1f}'
    d += f'Q{cx + w * .3:.1f} {yt + h * .62:.1f} {cx} {yt}Z'
    out = [f'<path class="vc-patro" d="{d}" fill="url(#vcJehl)"/>', f'<path d="{d}" fill="url(#vcStin)"/>']

    # Jehličky — u špiček míří ven a dolů, světlejší na nasvícené (levé) straně
    tahy = {'#4f9f70': [], '#2e7550': [], '#1a4d35': []}
    def tah(sx, sy, u, l):
        strana = (sx - cx) / w
        barva = '#4f9f70' if strana < -.15 else '#2e7550' if strana < .35 else '#1a4d35'
        tahy[barva].append(f'M{sx:.1f} {sy:.1f}l{l * math.cos(u):.1f} {l * math.sin(u):.1f}')
    for tx, ty in spicky:
        for _ in range(6):
            tah(tx + rnd.uniform(-9, 9), ty - rnd.uniform(3, 15),
                math.radians(90 - (tx - cx) / w * 35 + rnd.uniform(-22, 22)), rnd.uniform(5, 10))
    for _ in range(int(w * .4)):
        rel = rnd.uniform(.45, .95)
        pul = w * rel ** 1.25 * .85
        tah(cx + rnd.uniform(-pul, pul), yt + h * rel, math.radians(rnd.uniform(40, 140)), rnd.uniform(4, 8))
    out += [f'<path d="{"".join(t)}" stroke="{b}" stroke-width="1.3" stroke-linecap="round" stroke-opacity=".6"/>'
            for b, t in tahy.items() if t]

    # Studené světlo z nebe na levé hraně a sníh na špičkách nasvícené strany
    out.append(f'<path d="M{cx} {yt}Q{cx - w * .3:.1f} {yt + h * .62:.1f} {spicky[0][0]:.1f} {spicky[0][1]:.1f}" '
               'stroke="#bcd6ff" stroke-opacity=".25" stroke-width="1.6" fill="none"/>')
    for tx, ty in spicky[:-1]:
        if (tx - cx) / w < .35 and rnd.random() < .75:
            sx, sy, l = tx + rnd.uniform(2, 8), ty - rnd.uniform(5, 9), rnd.uniform(8, 13)
            out.append(f'<path d="M{sx - l / 2:.1f} {sy + 1.5:.1f}q{l * .25:.1f} -4 {l / 2:.1f} -3.5'
                       f'q{l * .3:.1f} .5 {l / 2:.1f} 4q{-l / 2:.1f} 1.6 {-l:.1f} -.5z" fill="url(#vcSnih)"/>')

    # Řetěz světýlek šikmo přes patro (dohromady působí jako spirála kolem stromu)
    x0, y0 = cx - w * .46, yt + h * .56
    x1, y1 = cx + w * .66, yt + h * .94
    kx, ky = (x0 + x1) / 2, (y0 + y1) / 2 + 14
    out.append(f'<path d="M{x0:.1f} {y0:.1f}Q{kx:.1f} {ky:.1f} {x1:.1f} {y1:.1f}" stroke="#0a1f14" '
               'stroke-opacity=".8" stroke-width="1" fill="none"/>')
    pocet = max(3, round(math.hypot(x1 - x0, y1 - y0) / 15))
    for k in range(pocet + 1):
        t = k / pocet
        out.append(_svetylko((1 - t) ** 2 * x0 + 2 * t * (1 - t) * kx + t * t * x1,
                             (1 - t) ** 2 * y0 + 2 * t * (1 - t) * ky + t * t * y1, rnd))

    # Koule visí ze špiček
    vnitrni = spicky[1:-1]
    for tx, ty in rnd.sample(vnitrni, min(len(vnitrni), 2 + (w > 100))):
        r = rnd.uniform(6.5, 9) * (.8 + w / 420)
        out.append(_koule(tx, ty + 3 + r * 1.2, r, next(barvy), nit=3, svetlo=-1, pruh=rnd.random() < .35))
    return '<g>' + ''.join(out) + '</g>'


def _strom() -> str:
    rnd = random.Random(2412)
    barvy = itertools.cycle(('Cervena', 'Zlata', 'Sampan', 'Cervena', 'Zlata', 'Nocni'))
    patra = [_patro(yt, yb, w, rnd, barvy) for yt, yb, w in reversed(_PATRA)]   # odspodu, vyšší překrývá nižší
    jiskry = ''.join(_jiskra(rnd.uniform(90, 250), rnd.uniform(80, 400), rnd.uniform(.8, 1.4),
                             rnd.uniform(0, 6), rnd.uniform(3, 6), '#fff6dc') for _ in range(9))
    return ('<div class="vc-strom">'
            '<div class="vc-strom-paprsky"></div>'
            '<svg class="vc-strom-svg" viewBox="0 0 340 450">'
            '<ellipse cx="170" cy="440" rx="150" ry="12" fill="#081026" fill-opacity=".5"/>'
            '<path d="M158 396h24v44h-24z" fill="url(#vcKmen)"/>'
            + ''.join(patra) + jiskry
            + '<circle class="vc-spicka-zare" cx="170" cy="26" r="46" fill="url(#vcZar)"/>'
            + _hvezda_fasety(170, 26, 22)
            + '<circle cx="170" cy="26" r="2.6" fill="#fff"/>'
            '</svg></div>')


# ===== Dárky pod stromem =====

def _dar(x: float, z: float, w: float, h: float, barva: str, stuha: str, masle: str, vzor: str = '') -> str:
    """Krabice ve 2,5D (čelo, bok, víko) se stuhou a mašlí. Víko se při najetí myší nadzvedne
    a zevnitř se rozsvítí."""
    dx, dy, vicko_h = 14, 9, 9
    t = z - h
    cx = x + w / 2
    sw = max(6, w * .13)
    bok = f'M{x + w:.1f} {t:.1f}l{dx} {-dy}v{h}l{-dx} {dy}z'
    vrch = f'M{x:.1f} {t:.1f}l{dx} {-dy}h{w}l{-dx} {dy}z'
    bok_v = f'M{x + w + 1.5:.1f} {t - .5:.1f}l{dx} {-dy}v{vicko_h}l{-dx} {dy}z'
    out = [f'<g class="vc-dar"><ellipse cx="{cx + dx / 2:.1f}" cy="{z + 1:.1f}" rx="{w * .62:.1f}" ry="5" '
           'fill="#081026" fill-opacity=".45"/>',
           f'<path d="{bok}" fill="url(#vcDar{barva})"/><path d="{bok}" fill="#000" fill-opacity=".34"/>',
           f'<rect x="{x}" y="{t}" width="{w}" height="{h}" fill="url(#vcDar{barva})"/>']
    if vzor:
        out.append(f'<rect x="{x}" y="{t}" width="{w}" height="{h}" fill="url(#{vzor})"/>')
    stuha_bok = f'M{x + w + dx * .5 - sw * .3:.1f} {t - dy * .5:.1f}h{sw * .6:.1f}v{h}h{-sw * .6:.1f}z'
    out += [f'<rect x="{cx - sw / 2:.1f}" y="{t}" width="{sw:.1f}" height="{h}" fill="{stuha}"/>',
            f'<path d="{stuha_bok}" fill="{stuha}"/><path d="{stuha_bok}" fill="#000" fill-opacity=".3"/>',
            f'<path d="M{x + .7:.1f} {t:.1f}v{h}" stroke="#ffd79a" stroke-opacity=".35" stroke-width="1.4"/>',
            f'<ellipse class="vc-dar-svit" cx="{cx + dx / 2:.1f}" cy="{t - dy / 2:.1f}" rx="{w * .55:.1f}" ry="{dy * 2:.1f}" '
            'fill="url(#vcZar)"/>',
            '<g class="vc-vicko">',
            f'<path d="{bok_v}" fill="url(#vcDar{barva})"/><path d="{bok_v}" fill="#000" fill-opacity=".42"/>',
            f'<path d="{vrch}" fill="url(#vcDar{barva})"/><path d="{vrch}" fill="#fff" fill-opacity=".18"/>',
            f'<rect x="{x - 1.5:.1f}" y="{t - .5:.1f}" width="{w + 3}" height="{vicko_h}" fill="url(#vcDar{barva})"/>',
            f'<rect x="{x - 1.5:.1f}" y="{t - .5:.1f}" width="{w + 3}" height="{vicko_h}" fill="#000" fill-opacity=".08"/>',
            f'<path d="M{x - 1.5:.1f} {t + vicko_h - .5:.1f}h{w + 3}" stroke="#000" stroke-opacity=".25" stroke-width="1"/>',
            f'<rect x="{cx - sw / 2:.1f}" y="{t - .5:.1f}" width="{sw:.1f}" height="{vicko_h}" fill="{stuha}"/>',
            # stuha přes víko: podél hloubky a napříč
            f'<path d="M{cx - sw / 2:.1f} {t:.1f}l{dx} {-dy}h{sw:.1f}l{-dx} {dy}z" fill="{stuha}"/>',
            f'<path d="M{x + dx * .5:.1f} {t - dy * .5 - sw * .3:.1f}h{w}v{sw * .6:.1f}h{-w}z" fill="{stuha}"/>',
            _masle(cx + dx / 2, t - dy / 2, .42 + w / 420, masle),
            '</g></g>']
    return ''.join(out)


def _darky() -> str:
    return ('<svg class="vc-darky" viewBox="0 0 380 140">'
            + _dar(120, 122, 62, 92, 'Samp', 'url(#vcStuhaCerv)', 'url(#vcSamet)', 'vcVzorTecky')
            + _dar(232, 122, 78, 58, 'Noc', 'url(#vcStuhaStrib)', '#e9edf4', 'vcVzorHvezdy')
            + _dar(30, 136, 104, 64, 'Cerv', 'url(#vcZlatoH)', 'url(#vcZlato)')
            + _dar(180, 136, 60, 42, 'Smar', 'url(#vcZlatoH)', 'url(#vcZlato)')
            + _dar(290, 136, 52, 34, 'Zlat', 'url(#vcStuhaCerv)', 'url(#vcSamet)')
            + '</svg>')


# ===== Adventní věnec =====
_VX, _VY, _VA, _VB = 130, 112, 92, 29   # střed a poloosy prstence (věnec leží, díváme se shora šikmo)
# Úhly svíček v pořadí zapalování (po směru hodin od levé) — pootočené tak, aby žádná
# nestála přesně za jinou a všechny čtyři byly vidět.
_SVICKY = (200, 290, 20, 110)
_SNITKY_BARVY = ('#163d2a', '#1d5a3c', '#24694a', '#2f7d56', '#3c8f62')


def _snitky_defs() -> str:
    """Symboly větviček věnce (5 odstínů × 2 tvary) — věnec je pak jen řada <use>."""
    rnd = random.Random(2511)
    out = []
    for tvar in range(2):
        d = ''
        for _ in range(9):
            u, l = rnd.uniform(0, math.tau), rnd.uniform(6, 13)
            d += f'M0 0l{l * math.cos(u):.1f} {l * .55 * math.sin(u) - 1:.1f}'
        out += [f'<path id="vcSn{i}{tvar}" d="{d}" stroke="{b}" stroke-width="1.9" stroke-linecap="round"/>'
                for i, b in enumerate(_SNITKY_BARVY)]
    return ''.join(out)


def _siska(x: float, y: float, u: float) -> str:
    return (f'<g transform="translate({x:.1f} {y:.1f}) rotate({u:.0f})"><ellipse rx="5.4" ry="8" fill="#5c3416"/>'
            '<path d="M-4-3h8M-4.6 1h9.2M-3.6 5h7.2M-2-6.4h4" stroke="#8a5a2c" stroke-width="1.3"/></g>')


def _venec_kusy() -> list:
    """Větvičky a ozdoby věnce jako (y, svg) — kreslí se odzadu dopředu spolu se svíčkami."""
    rnd = random.Random(2512)
    kusy = []
    for _ in range(380):
        a = rnd.uniform(0, math.tau)
        rr = rnd.triangular(.74, 1.24, 1)
        x = _VX + _VA * rr * math.cos(a)
        y = _VY + _VB * rr * math.sin(a) - rnd.uniform(0, 9) * (1.25 - abs(rr - 1) * 2)   # hřbet věnce je výš
        idx = min(4, max(0, int((math.sin(a) + 1) * 2 + rnd.uniform(-1, 1.2))))   # vzadu tmavší
        kusy.append((y, f'<use href="#vcSn{idx}{rnd.randint(0, 1)}" x="{x:.0f}" y="{y:.0f}"/>'))
    for _ in range(12):   # trsy červených bobulí
        a = rnd.uniform(0, math.tau)
        x, y = _VX + _VA * 1.05 * math.cos(a), _VY + _VB * 1.05 * math.sin(a) - 5
        trs = ''.join(f'<circle cx="{x + ox:.1f}" cy="{y + oy:.1f}" r="2.5" fill="#c8102e"/>'
                      f'<circle cx="{x + ox - .8:.1f}" cy="{y + oy - .8:.1f}" r=".8" fill="#fff" fill-opacity=".6"/>'
                      for ox, oy in ((0, 0), (3.6, 1.4), (1.2, 3.4)))
        kusy.append((y + .1, trs))
    for a in (.3, 1.45, 2.5, 3.7, 4.75, 5.85):   # zlaté kuličky
        a += rnd.uniform(-.15, .15)
        x, y = _VX + _VA * .98 * math.cos(a), _VY + _VB * .98 * math.sin(a) - 4
        kusy.append((y + .2, _koule(x, y, 4.6, 'Zlata', svetlo=1)))
    for a in (.95, 2.05, 4.15, 5.3):   # šišky
        x, y = _VX + _VA * 1.08 * math.cos(a), _VY + _VB * 1.08 * math.sin(a) - 3
        kusy.append((y, _siska(x, y, rnd.uniform(-60, 60))))
    return kusy


_VENEC_KUSY = _venec_kusy()


def _svicka(x: float, y: float, vyska: float, hori: bool, k: int) -> tuple[str, str]:
    """(tělo svíčky, plamen) — plamen se kreslí až nakonec, aby ho žádná větvička nepřekryla."""
    r, e = 8.5, 2.8
    top = y - vyska
    s = [f'<path d="M{x - r:.1f} {y:.1f}V{top:.1f}A{r} {e} 0 0 1 {x + r:.1f} {top:.1f}V{y:.1f}'
         f'A{r} {e} 0 0 1 {x - r:.1f} {y:.1f}Z" fill="url(#vcSvicka)"/>']
    if hori:
        s.append(f'<path d="M{x - r:.1f} {top:.1f}V{top + vyska * .45:.1f}A{r} {e} 0 0 0 {x + r:.1f} '
                 f'{top + vyska * .45:.1f}V{top:.1f}Z" fill="url(#vcSvitSvicky)"/>')
    s.append(f'<path d="M{x - r:.1f} {y - 14:.1f}A{r} {e} 0 0 0 {x + r:.1f} {y - 14:.1f}" stroke="url(#vcZlatoH)" '
             'stroke-width="2.4" fill="none"/>')
    s.append(f'<ellipse cx="{x:.1f}" cy="{top:.1f}" rx="{r}" ry="{e}" fill="{"#ffe6b0" if hori else "#f6ead3"}"/>')
    if hori:
        s.append(f'<ellipse cx="{x:.1f}" cy="{top + .3:.1f}" rx="{r * .55:.1f}" ry="{e * .5:.1f}" fill="#ffd48a"/>')
        s.append(f'<path d="M{x + r * .35:.1f} {top + 1:.1f}q.8 5 -.2 {6 + k:.0f}q-1.3 2.4 -2.6 0q-.4 -3.5 .3 '
                 f'-{6 + k:.0f}z" fill="#fbefd8"/>')
    s.append(f'<path d="M{x:.1f} {top:.1f}v-4.5" stroke="#2b1a0f" stroke-width="1.2" stroke-linecap="round"/>')
    if not hori:
        return ''.join(s), ''
    plamen = (f'<circle class="vc-plamen-zare" cx="{x:.1f}" cy="{top - 10:.1f}" r="30" fill="url(#vcPlamZare)" '
              f'style="animation-delay:-{k * .53:.2f}s"/>'
              f'<g class="vc-plamen" style="transform-origin:{x:.1f}px {top - 3:.1f}px;animation-delay:-{k * .41:.2f}s">'
              f'<path d="M{x:.1f} {top - 2:.1f}C{x - 5.2:.1f} {top - 6:.1f} {x - 4.4:.1f} {top - 14:.1f} {x:.1f} {top - 23:.1f}'
              f'C{x + 4.4:.1f} {top - 14:.1f} {x + 5.2:.1f} {top - 6:.1f} {x:.1f} {top - 2:.1f}Z" fill="url(#vcPlamen)"/>'
              f'<path d="M{x:.1f} {top - 3.5:.1f}C{x - 2.4:.1f} {top - 6:.1f} {x - 2:.1f} {top - 10:.1f} {x:.1f} {top - 14:.1f}'
              f'C{x + 2:.1f} {top - 10:.1f} {x + 2.4:.1f} {top - 6:.1f} {x:.1f} {top - 3.5:.1f}Z" fill="#fffdf3"/>'
              f'<ellipse cx="{x:.1f}" cy="{top - 3.6:.1f}" rx="1.7" ry="1.1" fill="#7fb2ff" fill-opacity=".75"/></g>')
    return ''.join(s), plamen


def _venec(zapaleno: int) -> str:
    """Adventní věnec: hoří `zapaleno` svíček; čím dřív byla svíčka zapálená, tím je kratší."""
    kusy = list(_VENEC_KUSY)
    plameny = []
    for k, uhel in enumerate(_SVICKY, start=1):
        a = math.radians(uhel)
        bx, by = _VX + _VA * math.cos(a), _VY + _VB * math.sin(a) + 2
        hori = k <= zapaleno
        telo, plamen = _svicka(bx, by, 70 - 7 * (zapaleno - k + 1 if hori else 0), hori, k)
        kusy.append((by - 1, telo))
        plameny.append(plamen)
    kusy.sort(key=lambda kus: kus[0])
    prsten = (f'M{_VX - 112} {_VY - 3}a112 40 0 1 0 224 0a112 40 0 1 0 -224 0Z'
              f'M{_VX - 64} {_VY - 5}a64 16 0 1 0 128 0a64 16 0 1 0 -128 0Z')
    zare = (f'<ellipse class="vc-venec-svit" cx="{_VX}" cy="{_VY - 24}" rx="125" ry="78" fill="url(#vcPlamZare)" '
            f'opacity="{.16 * zapaleno:.2f}"/>' if zapaleno else '')
    a = math.radians(65)
    return ('<svg class="vc-venec" viewBox="0 0 260 170">'
            '<ellipse cx="130" cy="146" rx="118" ry="16" fill="#081026" fill-opacity=".45"/>'
            f'<path d="{prsten}" fill="#123522" fill-rule="evenodd"/>'
            + ''.join(s for _, s in kusy) + zare + _masle(_VX + _VA * math.cos(a), _VY + _VB * math.sin(a) + 2, .62)
            + ''.join(plameny) + '</svg>')


# ===== Horní okraj: jedlové větve v rozích, světelný řetěz s visícími ozdobami =====

def _roh() -> str:
    """Levý roh (pravý je zrcadlo): větev s mašlí se stínem zvlášť a koule bez filtru zvlášť —
    houpající se koule by jinak nutily prohlížeč přepočítávat stín celé větve každý snímek."""
    ozdoby = []
    for i, t, nit, r, barva, pruh in ((0, .36, 16, 11, 'Cervena', False), (0, .63, 30, 9.5, 'Zlata', True),
                                      (0, .9, 14, 8, 'Sampan', False), (1, .58, 20, 12, 'Sampan', True),
                                      (1, .9, 12, 9, 'Cervena', False), (2, .7, 14, 10, 'Zlata', False)):
        x, y = intranet_mikulas._bod_vetve(i, t)
        ozdoby.append(f'<g class="vc-houp" style="transform-origin:{x:.0f}px {y:.0f}px;'
                      f'animation-delay:-{(t * 7 + i) % 4:.1f}s">'
                      + _koule(x, y + nit + r * 1.2, r, barva, nit=nit, svetlo=1, pruh=pruh) + '</g>')
    vetev = '<use href="#mkVetev"/>' + _masle(34, 22, 1.05)
    return (f'<svg class="vc-vetev vc-l" viewBox="0 0 360 260">{vetev}</svg>'
            f'<svg class="vc-vetev vc-p" viewBox="0 0 360 260">{vetev}</svg>'
            f'<svg class="vc-vetev vc-vetev-ozdoby vc-l" viewBox="0 0 360 260"><g id="vcRohOzdoby">{"".join(ozdoby)}</g></svg>'
            '<svg class="vc-vetev vc-vetev-ozdoby vc-p" viewBox="0 0 360 260"><use href="#vcRohOzdoby"/></svg>')


# Řetěz: oblouky (x od, x do v promile šířky, prověšení v em). Uprostřed mělčí, ať nelezou na logo.
_OBLOUKY = ((0, 170, 3.6), (170, 330, 2.6), (330, 500, 1.6), (500, 670, 1.6), (670, 830, 2.6), (830, 1000, 3.6))


def _girlanda_y(xp: float) -> float:
    """Výška drátu řetězu (em) v místě xp (promile šířky)."""
    for x0, x1, sag in _OBLOUKY:
        if x0 <= xp <= x1:
            t = (xp - x0) / (x1 - x0)
            return .3 + 4 * sag * t * (1 - t)
    return .3


def _visici(xp: float, nit_em: float, r_em: float, druh: str) -> str:
    """Ozdoba visící z řetězu (koule nebo zlatá hvězda) — jednotka SVG = 0,1 em."""
    r, nit = r_em * 10, nit_em * 10
    w, h = 2 * r + 6, nit + 2.4 * r + 6
    svetlo = 1 if xp < 500 else -1
    if druh == 'hvezda':
        obsah = (f'<path d="M0 0V{nit + 2:.1f}" stroke="#e7c878" stroke-width=".8" stroke-opacity=".8"/>'
                 + _hvezda_fasety(0, nit + r, r))
    else:
        obsah = _koule(0, nit + r * 1.2, r, druh, nit=nit, svetlo=svetlo, pruh=True)
    return (f'<div class="vc-visi" style="left:{xp / 10:.1f}%;top:{_girlanda_y(xp):.2f}em;width:{w / 10:.2f}em;'
            f'margin-left:-{w / 20:.2f}em;animation-delay:-{xp % 7 / 2:.1f}s">'
            f'<svg viewBox="{-w / 2:.1f} 0 {w:.1f} {h:.1f}">{obsah}</svg></div>')


def _girlanda() -> str:
    rnd = random.Random(1912)
    drat = ''.join(f'M{x0} 3Q{(x0 + x1) / 2} {3 + 20 * sag:.0f} {x1} 3' for x0, x1, sag in _OBLOUKY)
    zarovky = []
    for x0, x1, sag in _OBLOUKY:
        n = round((x1 - x0) / 17)
        for k in range(n):
            t = (k + .5) / n
            zarovky.append(f'<i style="left:{(x0 + (x1 - x0) * t) / 10:.2f}%;top:{.3 + 4 * sag * t * (1 - t):.2f}em;'
                           f'--t:{rnd.uniform(1.4, 3.6):.1f}s;--zp:-{rnd.uniform(0, 3.6):.1f}s"></i>')
    visici = ''.join(_visici(*v) for v in ((230, 7.2, 1.45, 'Cervena'), (305, 3.4, 1.1, 'hvezda'),
                                           (695, 3.4, 1.1, 'hvezda'), (770, 7.2, 1.45, 'Sampan')))
    return ('<div class="vc-girlanda">'
            f'<svg viewBox="0 0 1000 60" preserveAspectRatio="none"><path d="{drat}" stroke="#0c1a14" '
            'stroke-width="1.6" fill="none" vector-effect="non-scaling-stroke"/></svg>'
            + visici + ''.join(zarovky) + '</div>')


# Neměnná část scény se poskládá jednou při importu; podle data se mění jen věnec.
_DEFS = _defs()
_NEBE = (_hvezdy() + '<div class="vc-meteor"></div><div class="vc-meteor vc-meteor-2"></div>'
         + _betlemska_hvezda() + '<div class="vc-zare-form"></div>' + _bokeh())
_SNIH_ZADNI = _snih('vc-snih-zadni', 70, (1.5, 3), (14, 24), 18, 3)
_SNIH_STREDNI = _snih('vc-snih-stredni', 36, (3, 5), (9, 15), 30, 5)
_SNIH_PREDNI = _snih('vc-snih-predni', 12, (9, 15), (6, 9), 45, 7)
_ZEME = _zeme()
_STROM = '<div class="vc-svit vc-svit-strom"></div>' + _strom() + _darky()
_HORE = _roh() + _girlanda()


@functools.cache   # ~443 kB; podle počtu svíček nejvýš 5 sdílených verzí místo kopie na klienta
def _html(zapaleno: int) -> str:
    svit_venec = f'{.3 + .17 * zapaleno:.2f}' if zapaleno else '0'
    return (f'<svg class="vc-defs" width="0" height="0"><defs>{_DEFS}</defs></svg>'
            + _NEBE + _SNIH_ZADNI + _ZEME + '<div class="vc-vinyeta"></div>'
            + _STROM
            + f'<div class="vc-svit vc-svit-venec" style="opacity:{svit_venec}"></div>' + _venec(zapaleno)
            + _SNIH_STREDNI + _HORE + _SNIH_PREDNI + '<div class="vc-kurzor"></div>')


# Světlo za kurzorem a paralaxa: skript posouvá jen tři vrstvy oblohy a světlo (nic nepřidává ani
# neodebírá z DOM). Nastavuje přímo `translate`, ne CSS proměnné — ty by se dědily a prohlížeč by
# při každém pohybu myši přepočítal styly tisícům prvků scény. Pouští ho `vykresli_dekorace()`
# jen na přihlašovací stránce; dokud .vc neexistuje, nedělá nic. Dotyk ignoruje (prst by „táhl“ světlo).
SKRIPT = '''
(function () {
    if (window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    var x = 0, y = 0, ceka = false;
    function nastav() {
        ceka = false;
        var vc = document.querySelector('.vc');
        if (!vc) return;
        var nx = x / (window.innerWidth || 1) * 2 - 1, ny = y / (window.innerHeight || 1) * 2 - 1;
        function posun(sel, kx, ky) {
            vc.querySelectorAll(sel).forEach(function (el) {
                el.style.translate = (nx * kx).toFixed(3) + 'em ' + (ny * ky).toFixed(3) + 'em';
            });
        }
        posun('.vc-par1', -.3, -.2);
        posun('.vc-par2', -.6, -.3);
        var k = vc.querySelector('.vc-kurzor');
        if (k) { k.style.translate = x + 'px ' + y + 'px'; k.style.opacity = '1'; }
    }
    window.addEventListener('pointermove', function (e) {
        if (e.pointerType === 'touch') return;
        x = e.clientX; y = e.clientY;
        if (!ceka) { ceka = true; requestAnimationFrame(nastav); }
    }, { passive: true });
})();
'''


CSS = '''
/* ===== Vánoce na přihlašovací obrazovce (7. 12. – 6. 1., viz intranet_vanoce.py) ===== */
/* Fotka do noční modři, nahoře světlo od hvězdy, zespodu teplá záře od stromu a svíček */
body.vanoce {
    --vc-foto: grayscale(.5) sepia(.2) hue-rotate(185deg) saturate(1.2) contrast(.9) brightness(.3);
    --vc-noc: radial-gradient(ellipse 50% 38% at 50% 6%, rgba(255,228,175,.16), rgba(255,228,175,0) 70%),
              radial-gradient(ellipse 70% 40% at 50% 112%, rgba(255,176,96,.2), rgba(255,176,96,0) 70%),
              linear-gradient(180deg, rgba(3,7,24,.95) 0%, rgba(7,17,44,.86) 42%, rgba(12,22,48,.84) 72%, rgba(5,9,22,.95) 100%);
}
body.prihlaseni-pozadi.vanoce::before { filter: var(--vc-foto) !important; }
body.prihlaseni-pozadi.vanoce::after { background: var(--vc-noc) !important; }
/* Mezistránka „Přihlašuji se…" kreslí pozadí sama (je v dialogu nad body) — stejně ztmavit */
body.vanoce .login-loading::before { filter: var(--vc-foto); }
body.vanoce .login-loading::after { background: var(--vc-noc); }
/* Dekorace leží pod formulářem a klikání propouští (myš chytají jen dárky, strom a věnec) */
body.vanoce .login-wrap { position: relative; z-index: 1; }
body.vanoce .vc {
    position: fixed; inset: 0; z-index: 0; pointer-events: none; overflow: hidden;
    font-size: clamp(8px, .85vw, 16px);   /* 1em = měřítko všech dekorací */
}
.vc svg { display: block; overflow: visible; }
.vc-defs { position: absolute; width: 0; height: 0; }

/* Formulář: zlaté akcenty, karmínové tlačítko se zlatým lemem a přejíždějícím leskem.
   Quasar .bg-primary / .text-primary mají !important v CSS vrstvě — barví se proto přes
   proměnnou --q-primary, kterou ty třídy čtou. */
body.vanoce .login-wrap { --q-primary: #f2cf7d; }
body.vanoce .login-logo { filter: drop-shadow(0 6px 18px rgba(0,0,0,.7)) drop-shadow(0 0 26px rgba(255,214,140,.22)); }
body.vanoce .login-title {
    background: linear-gradient(100deg, #f7e7c1 0%, #e6bd62 28%, #fff8e6 44%, #e6bd62 58%, #b8862e 100%);
    background-size: 240% 100%; -webkit-background-clip: text; background-clip: text;
    color: transparent !important; -webkit-text-fill-color: transparent; text-shadow: none !important;
    filter: drop-shadow(0 2px 10px rgba(0,0,0,.55)) drop-shadow(0 0 16px rgba(255,210,130,.22));
    animation: vc-lesk-text 8s ease-in-out infinite;
}
body.vanoce .login-sub { color: rgba(240,228,205,.78); }
body.vanoce .login-btn {
    --q-primary: linear-gradient(135deg, #db2640 0%, #a3112a 55%, #6f0819 100%);
    position: relative; overflow: hidden;
    box-shadow: inset 0 0 0 1.5px rgba(242,207,125,.7), 0 10px 28px rgba(140,8,24,.5);
}
body.vanoce .login-btn::after {
    content: ''; position: absolute; top: 0; bottom: 0; left: 0; width: 38%; pointer-events: none;
    background: linear-gradient(90deg, rgba(255,240,210,0), rgba(255,240,210,.42), rgba(255,240,210,0));
    transform: translateX(-160%) skewX(-18deg); animation: vc-lesk-btn 6s ease-in-out 1.2s infinite;
}
body.vanoce .login-btn .q-btn__content { color: #fff8ea; position: relative; z-index: 1; }
body.vanoce .login-btn:hover { box-shadow: inset 0 0 0 1.5px rgba(242,207,125,.95), 0 12px 34px rgba(255,170,80,.38); }
body.vanoce .login-link:hover { background: rgba(242,207,125,.12) !important; }
/* Pole a checkbox jen ve formuláři — světlé dialogy (zapomenuté heslo, 2FA) se nemění */
body.vanoce .login-wrap .q-field--outlined.q-field--highlighted .q-field__control:after { border-color: #f2cf7d; }
body.vanoce .login-wrap .q-field--focused .q-field__control { box-shadow: 0 0 0 4px rgba(242,207,125,.18), 0 0 26px rgba(255,200,120,.16); }
body.vanoce .login-wrap .q-field--focused .q-field__label { color: #ffe2a6 !important; }
body.vanoce .login-chk .q-checkbox__inner--truthy .q-checkbox__bg { background: #c8102e; border-color: #c8102e; }

/* Paralaxa jen u oblohy (hvězdy, bokeh) — posouvá se proti kurzoru o kousek. Krajina, strom
   a věnec stojí. Posun nastavuje SKRIPT. */
.vc-par1, .vc-par2 { transition: translate 1.6s cubic-bezier(.2,.7,.2,1); }
/* Měkké světlo za kurzorem (polohu a zapnutí nastavuje SKRIPT) */
.vc-kurzor { position: absolute; left: 0; top: 0; width: 56em; height: 56em; margin: -28em 0 0 -28em; border-radius: 50%;
             background: radial-gradient(circle, rgba(255,222,165,.11) 0, rgba(255,222,165,.045) 30%, rgba(255,222,165,0) 62%);
             translate: 50vw 45vh; opacity: 0; transition: opacity 1.2s; }

/* Nebe */
.vc-hvezdy { position: absolute; left: 0; right: 0; top: 0; height: 62vh; }
.vc-hvezdy i { position: absolute; border-radius: 50%; background: #fff; box-shadow: 0 0 5px rgba(210,225,255,.9);
               animation: vc-trpyt var(--t) ease-in-out var(--zp) infinite; }
.vc-meteor { position: absolute; top: 9vh; right: 14vw; width: 10em; height: 2px; border-radius: 2px; opacity: 0;
             background: linear-gradient(90deg, #fff, rgba(200,220,255,.5) 30%, rgba(200,220,255,0));
             transform-origin: 0 50%; animation: vc-meteor 14s ease-in 5s infinite; }
.vc-meteor-2 { top: 22vh; right: auto; left: 12vw; animation-duration: 19s; animation-delay: 12s; }

/* Betlémská hvězda nad formulářem a teplé protisvětlo za ním */
.vc-hvezda { position: absolute; left: 50%; top: max(3.4em, 7.5vh); width: 0; height: 0; }
.vc-hvezda > * { position: absolute; left: 0; top: 0; }
.vc-paprsky { width: 110em; height: 110em; margin: -55em; border-radius: 50%;
              background: repeating-conic-gradient(rgba(255,236,196,0) 0deg, rgba(255,236,196,.085) 2deg, rgba(255,236,196,0) 4.5deg, rgba(255,236,196,0) 11deg);
              -webkit-mask-image: radial-gradient(circle, #000 2%, rgba(0,0,0,.5) 18%, rgba(0,0,0,0) 50%);
              mask-image: radial-gradient(circle, #000 2%, rgba(0,0,0,.5) 18%, rgba(0,0,0,0) 50%);
              animation: vc-otacej 240s linear infinite; }
.vc-paprsky-2 { background: repeating-conic-gradient(from 4deg, rgba(200,220,255,0) 0deg, rgba(200,220,255,.05) 1.5deg, rgba(200,220,255,0) 3deg, rgba(200,220,255,0) 17deg);
                animation: vc-otacej 330s linear infinite reverse; }
.vc-h-zare { width: 22em; height: 22em; margin: -11em; border-radius: 50%;
             background: radial-gradient(circle, rgba(255,250,235,.95) 0, rgba(255,226,160,.5) 5%, rgba(255,200,120,.14) 22%, rgba(255,190,110,0) 60%);
             animation: vc-pulz 4.5s ease-in-out infinite; }
.vc-h-flare { width: 66em; height: .45em; margin: -.225em 0 0 -33em; border-radius: 50%;
              background: linear-gradient(90deg, rgba(150,190,255,0), rgba(150,190,255,.3) 30%, rgba(235,242,255,.95) 50%, rgba(150,190,255,.3) 70%, rgba(150,190,255,0));
              animation: vc-flare 4.5s ease-in-out infinite; }
.vc-h-svg { width: 10em; margin: -5em; animation: vc-hvezda 4.5s ease-in-out infinite; }
.vc-zare-form { position: absolute; left: 50%; top: 52%; width: 76em; height: 62em; margin: -31em 0 0 -38em;
                background: radial-gradient(ellipse at center, rgba(255,214,150,.1) 0%, rgba(255,214,150,.04) 38%, rgba(255,214,150,0) 66%); }

/* Bokeh světla */
.vc-bokeh { position: absolute; inset: 0; }
.vc-bokeh i { position: absolute; border-radius: 50%; animation: vc-bokeh var(--t) ease-in-out var(--zp) infinite alternate; }

/* Sněžení ve třech hloubkách ostrosti */
.vc-snih { position: absolute; inset: 0; }
.vc-snih i { position: absolute; top: -16px; animation: vc-pad var(--t) linear var(--zp) infinite; }
.vc-snih i::before { content: ''; position: absolute; inset: 0; border-radius: 50%; background: #fff;
                     animation: vc-vlnit var(--s) ease-in-out var(--zp) infinite alternate; }
.vc-snih-zadni i::before { opacity: .5; }
.vc-snih-stredni i::before { opacity: .85; box-shadow: 0 0 4px rgba(255,255,255,.6); }
.vc-snih-predni i::before { background: radial-gradient(circle, rgba(255,255,255,.75), rgba(255,255,255,.3) 45%, rgba(255,255,255,0) 70%); }

/* Krajina */
.vc-zeme { position: absolute; left: 0; bottom: 0; width: 100%; height: 23.75em; }
.vc-okno { animation: vc-okno 17s steps(1) infinite; }
.vc-dym { transform-box: fill-box; transform-origin: center; animation: vc-dym 4.2s ease-out infinite; }
.vc-jip-zare { animation: vc-svit 2.8s ease-in-out infinite alternate; }
.vc-betlem-zare, .vc-dite { animation: vc-svit 3.6s ease-in-out infinite alternate; }
.vc-jiskra { transform-box: fill-box; transform-origin: center; animation: vc-jiskra 4s ease-in-out infinite; }
/* Jezero: bruslaři kroužící po dráze (keyframes v _JEZERO_CSS), krasobruslařka a rybář */
.vc-br-pohyb { transform-box: view-box; animation: none 34s linear infinite; }
.vc-br-vid { animation: none 34s step-end infinite; }
.vc-br-noha { transform-box: fill-box; transform-origin: 100% 0; animation: vc-br-noha 1.15s ease-in-out infinite alternate; }
.vc-br-rp { transform-box: fill-box; transform-origin: 0 0; animation: vc-br-rp 1.15s ease-in-out infinite alternate; }
.vc-br-rz { transform-box: fill-box; transform-origin: 100% 0; animation: vc-br-rz 1.15s ease-in-out infinite alternate; }
.vc-br-sala { transform-box: fill-box; transform-origin: 100% 50%; animation: vc-br-sala .8s ease-in-out infinite alternate; }
.vc-pirueta { transform-box: fill-box; transform-origin: 50% 100%; animation: vc-pirueta 9s linear infinite; }
.vc-rb { transform-box: view-box; transform-origin: 0 0; animation: none 16s linear infinite; }
@keyframes vc-br-noha { from { transform: rotate(-6deg); } to { transform: rotate(12deg); } }
@keyframes vc-br-rp { from { transform: rotate(-16deg); } to { transform: rotate(10deg); } }
@keyframes vc-br-rz { from { transform: rotate(12deg); } to { transform: rotate(-14deg); } }
@keyframes vc-br-sala { from { transform: skewY(-10deg); } to { transform: skewY(8deg); } }
.vc-vinyeta { position: absolute; inset: 0;
              background: radial-gradient(ellipse 120% 95% at 50% 42%, rgba(2,5,15,0) 58%, rgba(2,5,15,.5) 100%); }

/* Strom, dárky a jejich světlo na sněhu */
.vc-svit { position: absolute; border-radius: 50%; }
.vc-svit-strom { right: calc(5vw - 7em); bottom: -3.5em; width: 36em; height: 11em;
                 background: radial-gradient(ellipse at center, rgba(255,196,110,.32), rgba(255,196,110,.1) 45%, rgba(255,196,110,0) 70%);
                 animation: vc-svit 5s ease-in-out infinite alternate; }
.vc-strom { position: absolute; right: 5vw; bottom: .8em; width: 22em; }
.vc-strom-svg { width: 100%; height: auto; }
.vc-strom-paprsky { position: absolute; left: 50%; top: 5.8%; width: 30em; height: 30em; margin: -15em; border-radius: 50%;
                    background: repeating-conic-gradient(rgba(255,226,160,0) 0deg, rgba(255,226,160,.16) 3deg, rgba(255,226,160,0) 7deg, rgba(255,226,160,0) 20deg);
                    -webkit-mask-image: radial-gradient(circle, #000 4%, rgba(0,0,0,0) 48%);
                    mask-image: radial-gradient(circle, #000 4%, rgba(0,0,0,0) 48%);
                    animation: vc-otacej 70s linear infinite; }
.vc-patro { pointer-events: visiblePainted; }
.vc-zt { animation: vc-zhav var(--t) ease-in-out var(--zp) infinite alternate; }
.vc-strom:hover .vc-zt { animation-duration: .45s; }
.vc-spicka-zare { transform-box: fill-box; transform-origin: center; animation: vc-pulz 3.2s ease-in-out infinite; }
.vc-darky { position: absolute; right: calc(5vw - .5em); bottom: .1em; width: 23em; }
.vc-dar { pointer-events: visiblePainted; }
.vc-vicko { transform-box: fill-box; transform-origin: 0 100%; transition: transform .35s cubic-bezier(.3,1.6,.5,1); }
.vc-dar:hover .vc-vicko { transform: translate(-2px, -10px) rotate(-6deg); }
.vc-dar-svit { opacity: 0; transition: opacity .35s; }
.vc-dar:hover .vc-dar-svit { opacity: 1; }

/* Adventní věnec */
.vc-svit-venec { left: calc(4vw - 5em); bottom: -3.5em; width: 29em; height: 11em;
                 background: radial-gradient(ellipse at center, rgba(255,190,100,.34), rgba(255,190,100,.1) 45%, rgba(255,190,100,0) 70%); }
.vc-venec { position: absolute; left: 4vw; bottom: .2em; width: 19em; pointer-events: visiblePainted; }
.vc-plamen { transform-box: view-box; animation: vc-plamen 1.7s ease-in-out infinite; }
.vc-plamen-zare { transform-box: fill-box; transform-origin: center; animation: vc-plamen-zare 2.3s ease-in-out infinite; }
.vc-venec:hover .vc-plamen { animation: vc-fouk .9s ease-in-out infinite; }
.vc-venec-svit { animation: vc-svit 2.6s ease-in-out infinite alternate; }

/* Větve v rozích a světelný řetěz s visícími ozdobami */
.vc-vetev { position: absolute; top: -.4em; width: 26em; }
.vc-vetev:not(.vc-vetev-ozdoby) { filter: drop-shadow(0 .45em .6em rgba(0,0,0,.55)); }
.vc-vetev.vc-l { left: -.8em; }
.vc-vetev.vc-p { right: -.8em; transform: scaleX(-1); }
.vc-houp { transform-box: view-box; animation: vc-houp 6s ease-in-out infinite alternate; }
.vc-girlanda { position: absolute; left: 0; right: 0; top: 0; height: 7em; }
.vc-girlanda > svg { position: absolute; left: 0; top: 0; width: 100%; height: 6em; }
.vc-girlanda i { position: absolute; width: .46em; height: .46em; margin: .06em 0 0 -.23em; border-radius: 50%;
                 background: radial-gradient(circle at 45% 40%, #fffdf4 0, #ffe7ad 45%, #f3b85a 100%);
                 box-shadow: 0 0 .45em .12em rgba(255,214,140,.9), 0 0 1.4em .35em rgba(255,190,100,.32);
                 animation: vc-zhav var(--t) ease-in-out var(--zp) infinite alternate; }
.vc-visi { position: absolute; transform-origin: 50% 0; animation: vc-houp 7s ease-in-out infinite alternate; }
.vc-visi svg { width: 100%; height: auto; }

@keyframes vc-trpyt { 0%, 100% { opacity: .2; } 50% { opacity: 1; } }
@keyframes vc-pulz { 0%, 100% { opacity: .82; transform: scale(.96); } 50% { opacity: 1; transform: scale(1.04); } }
@keyframes vc-flare { 0%, 100% { opacity: .5; transform: scaleX(.82); } 50% { opacity: .95; transform: scaleX(1.06); } }
@keyframes vc-hvezda { 0%, 100% { transform: scale(.93) rotate(-2deg); } 50% { transform: scale(1.06) rotate(2deg); } }
@keyframes vc-otacej { to { transform: rotate(360deg); } }
@keyframes vc-meteor { 0%, 90% { opacity: 0; transform: rotate(-24deg) translateX(0); }
                       91% { opacity: 1; } 97%, 100% { opacity: 0; transform: rotate(-24deg) translateX(-30em); } }
@keyframes vc-bokeh { from { transform: translate(0, 0) scale(.9); opacity: .35; }
                      to { transform: translate(var(--dx), var(--dy)) scale(1.12); opacity: 1; } }
@keyframes vc-pad { to { transform: translateY(calc(100vh + 40px)); } }
@keyframes vc-vlnit { from { transform: translateX(calc(var(--k) * -1)); } to { transform: translateX(var(--k)); } }
@keyframes vc-okno { 0%, 64% { opacity: 1; } 65%, 100% { opacity: .1; } }
@keyframes vc-dym { from { transform: translate(0, 0) scale(.6); opacity: .55; } to { transform: translate(7px, -26px) scale(1.9); opacity: 0; } }
@keyframes vc-svit { from { opacity: .72; } to { opacity: 1; } }
@keyframes vc-jiskra { 0%, 100% { opacity: 0; transform: scale(.2) rotate(0); } 50% { opacity: 1; transform: scale(1) rotate(45deg); } }
@keyframes vc-zhav { from { opacity: .42; } to { opacity: 1; } }
@keyframes vc-houp { from { transform: rotate(-1.5deg); } to { transform: rotate(1.5deg); } }
@keyframes vc-plamen { 0%, 100% { transform: scale(1, 1) skewX(0); } 20% { transform: scale(.94, 1.08) skewX(2deg); }
                       40% { transform: scale(1.03, .94) skewX(-2.5deg); } 60% { transform: scale(.97, 1.05) skewX(1.5deg); }
                       80% { transform: scale(1.02, .97) skewX(-1deg); } }
@keyframes vc-plamen-zare { 0%, 100% { opacity: .75; } 30% { opacity: 1; } 55% { opacity: .82; } 80% { opacity: .95; } }
@keyframes vc-fouk { 0%, 100% { transform: skewX(-6deg) scale(.95, .9); } 50% { transform: skewX(-22deg) scale(.85, .7); } }
@keyframes vc-lesk-text { 0%, 100% { background-position: 100% 0; } 50% { background-position: 0 0; } }
@keyframes vc-lesk-btn { 0% { transform: translateX(-160%) skewX(-18deg); } 28%, 100% { transform: translateX(330%) skewX(-18deg); } }

@media (prefers-reduced-motion: reduce) {
    .vc *, .vc *::before, body.vanoce .login-title, body.vanoce .login-btn::after { animation: none !important; transition: none !important; }
    .vc-snih, .vc-meteor, .vc-kurzor { display: none; }
}
/* Na mobilu zůstane jen nebe, hvězda, krajina a sníh */
@media (max-width: 760px) {
    .vc .vc-strom, .vc .vc-darky, .vc .vc-venec, .vc .vc-svit, .vc .vc-bokeh, .vc .vc-kurzor, .vc .vc-visi { display: none; }
    .vc-hvezdy { height: 30vh; }
}
''' + intranet_mikulas._SNIH_CSS.replace('body.mikulas', 'body.vanoce') + _JEZERO_CSS


def vykresli_dekorace() -> None:
    """Nasadí na body třídu `vanoce`, vykreslí dekorace (fixní vrstva pod formulářem) a pustí
    `SKRIPT`. CSS (`CSS`) musí být v hlavičce stránky už předem — po připojení klienta
    ji NiceGUI nemění. Volá se až po připojení klienta (jinak run_javascript nejde)."""
    ui.query('body').classes(add='vanoce')
    ui.html(_html(zapalene_svicky(date.today())), sanitize=False).classes('vc').props('aria-hidden=true')
    ui.run_javascript(SKRIPT)

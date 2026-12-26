#!/usr/bin/env python3
"""
Bouwt de statische pagina's uit één databron en één sjabloon.

    python seizoen/bouw_paginas.py

Uit `seizoensdata.json` en `_sjabloon.html` komen deze bestanden:

    seizoen/index.html            overzicht met twaalf maandkaarten
    seizoen/<maand>/index.html    twaalf maandpagina's
    seizoen/<soort>/index.html    één pagina per soort (wanneer van het seizoen)
    over/index.html               over de site, de bronnen en het contact

Waarom gegenereerd en niet met de hand: twaalf pagina's die dezelfde kop, CSS
en voettekst delen lopen anders binnen een maand uit elkaar. En waarom niet
door de Pi: deze data verandert hooguit één keer per jaar, dus dagelijks
opnieuw bouwen zou alleen ruis in de git-geschiedenis geven. Draai dit met de
hand na een wijziging in de data en commit het resultaat.

Twee dingen die bewust niet op de pagina's staan:

- De richtprijzen. Die staan nog wél in de JSON, maar zijn een eigen
  inschatting: zeventien unieke bedragen over honderddertig vermeldingen. Op
  één pagina achter een knop was dat verdedigbaar; op twaalf pagina's die
  bedoeld zijn om gevonden te worden is het dat niet.
- Een volledige productlijst op /seizoen zelf. Die zou woordelijk gelijk zijn
  aan de maandpagina van dat moment, en dan concurreren twee adressen van
  dezelfde site met elkaar op dezelfde inhoud.
"""

import html
import json
import re
import sys
from pathlib import Path

HIER = Path(__file__).parent
DATA = HIER / "seizoensdata.json"
SJABLOON = HIER / "_sjabloon.html"
BASIS_URL = "https://hetbiolijstje.nl/seizoen"


def esc(tekst):
    return html.escape(str(tekst), quote=True)


def jsonld(blok):
    """Eén JSON-LD-script uit een dict.

    Bewust geen Product- of Offer-markup: die zegt tegen een zoekmachine dat er
    hier iets te koop is, en dat is nergens op deze site zo. Wat deze pagina's
    wél zijn: een verzameling (CollectionPage), een lijst producten (ItemList),
    een verantwoordingspagina (AboutPage), en overal een kruimelpad zodat de
    plek in de site machineleesbaar is."""
    return ('<script type="application/ld+json">'
            + json.dumps(blok, ensure_ascii=False, separators=(",", ":"))
            + "</script>")


def kruimels(*paden):
    """Kruimelpad van (naam, url)-paren. Zonder dit staat elke maandpagina in de
    ogen van een crawler los van /seizoen/ en van de voorpagina."""
    return {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": naam, "item": url}
            for i, (naam, url) in enumerate(paden)
        ],
    }


HOOFD = ("Aanbiedingen", "https://hetbiolijstje.nl/")
SEIZOEN = ("Seizoenswijzer", f"{BASIS_URL}/")


def nav(actief):
    """De sectierij bovenaan. Alleen de twee inhoudelijke delen staan hier;
    "Over" hoort in de voettekst, want dat is geen inhoud maar verantwoording."""
    items = [("/", "Aanbiedingen", "aanbiedingen"), ("/seizoen/", "Seizoen", "seizoen")]
    regels = ['    <nav class="secties" aria-label="Secties">']
    for href, label, sleutel in items:
        if sleutel == actief:
            regels.append(f'      <a href="{href}" class="huidig" aria-current="page">{label}</a>')
        else:
            regels.append(f'      <a href="{href}">{label}</a>')
    regels.append("    </nav>")
    return "\n".join(regels)


# De lange bronvermeldingen stonden in de voettekst van elke pagina. Die staan
# nu voluit op /over/; hier blijft een korte regel met de verwijzing.
def voetnoot_seizoen(regel):
    """Korte bronregel plus de definitie van "van het seizoen".

    Die definitie stond eerst in de lange voettekst. Toen die naar /over/ ging
    verdween hij van alle twaalf maandpagina's, en dat is precies het woord
    waarover een bezoeker op zo'n pagina struikelt. Hij hoort dus hier te staan,
    niet een klik verderop.
    """
    return (
        f"{regel}<br>"
        "Residucijfers uit de "
        '<a href="https://www.pan-netherlands.org/eetwijzer/" rel="noopener">'
        "PesticidenEetwijzer</a> van PAN-NL. Geen live databron.<br>"
        '<a href="/cijfers/">Cijfers</a> &middot; '
        '<a href="/over/">Over deze site en de bronnen</a>'
    )


# Op /over/ zou die link naar zichzelf wijzen. Na 600 woorden tekst staat daar
# liever de weg terug naar waar de bezoeker vandaan kwam.
VOETNOOT_OVER = ('Terug naar <a href="/">de aanbiedingen</a>.'
                 ' &middot; <a href="/seizoen/">Seizoenswijzer</a>'
                 ' &middot; <a href="/cijfers/">Cijfers</a>')


# Grens waarboven en waaronder een product afwijkt van het gemiddelde van zijn
# categorie. Een kwart eronder of erboven, want kleinere verschillen zeggen bij
# gemiddelden over ~74 monsters per soort weinig.
AFWIJKING = 0.25

OORDEEL = {
    "meer": "meer bestrijdingsmiddelen dan gemiddeld",
    "rond": "gemiddeld aantal bestrijdingsmiddelen",
    "minder": "minder bestrijdingsmiddelen dan gemiddeld",
}


def oordeel(residuen, gemiddelde):
    if residuen > gemiddelde * (1 + AFWIJKING):
        return "meer"
    if residuen < gemiddelde * (1 - AFWIJKING):
        return "minder"
    return "rond"


def residutabel():
    """Zet de handmatige koppeltabel om in wat de kaarten nodig hebben.

    Op de kaart staat geen kaal getal meer. "gem. 3,8 bestrijdingsmiddelen"
    klinkt precies maar zegt niets: de lezer weet niet of dat veel is, en de
    vraag die hij heeft is of hij hier beter biologisch kan kopen. Daarom een
    vergelijking met het gemiddelde van de eigen categorie — de enige maatstaf
    die in dezelfde bron staat. Het exacte cijfer blijft in het uitklapje.

    Vergelijken binnen de categorie en niet over alles heen: groente scoort
    structureel lager dan fruit (gemiddeld 1,3 tegen 2,6), dus tegen één
    gezamenlijk gemiddelde zou vrijwel alle groente er gunstig uitkomen en
    vrijwel al het fruit ongunstig."""
    eet = json.loads((HIER / "eetwijzer-2026.json").read_text(encoding="utf-8"))
    kop = json.loads((HIER / "koppeling_eetwijzer.json").read_text(encoding="utf-8"))

    bron = {}
    for categorie, sleutel, gemiddelde in (
        ("fruit", "fruit", eet["gemiddelde_fruit"]),
        ("groente", "groente", eet["gemiddelde_groente"]),
    ):
        for p in eet[sleutel]:
            bron[p["naam"]] = {
                "residuen": p["residuen"],
                "gemiddelde": gemiddelde,
                "soort": categorie,
                "oordeel": oordeel(p["residuen"], gemiddelde),
            }
    # Aardappel hoort bij geen van beide lijsten maar wordt met groente
    # vergeleken; het is de enige in die categorie.
    for p in eet["overig"]:
        bron[p["naam"]] = {
            "residuen": p["residuen"],
            "gemiddelde": eet["gemiddelde_groente"],
            "soort": "groente",
            "oordeel": oordeel(p["residuen"], eet["gemiddelde_groente"]),
        }

    tabel = {}
    for seizoensnaam, eetnaam in kop["gekoppeld"].items():
        if eetnaam not in bron:
            sys.exit(f"koppeling wijst naar een naam die niet in de Eetwijzer staat: {eetnaam}")
        tabel[seizoensnaam] = {**bron[eetnaam], "eetwijzer_naam": eetnaam}
    return tabel


def kaart(product, residu):
    """Eén product. Het uitklapje zit in de HTML en niet in JavaScript, zodat een
    crawler en een bezoeker zonder JavaScript het ook zien.

    Op de kaart staat een vergelijking, geen kaal getal — zie residutabel().
    Het 🧴 hoort bij dezelfde regel: het staat bij wat boven het gemiddelde
    uitkomt, zodat de markering en de tekst hetzelfde zeggen. Producten die de
    NVWA niet apart meet krijgen niets: geen oordeel is beter dan het oordeel
    van een ander gewas."""
    r = residu.get(product["naam"])
    vlag = regel = uitleg = ""
    if r:
        getal = f'{r["residuen"]:.1f}'.replace(".", ",")
        vergelijk = f'{r["gemiddelde"]:.1f}'.replace(".", ",")
        hoog = r["oordeel"] == "meer"
        if hoog:
            vlag = ('<button class="bio-flag" type="button" '
                    'aria-expanded="false" '
                    'aria-label="Toelichting op de bestrijdingsmiddelen">\U0001F9F4</button>')
        regel = (f'\n        <button class="residu {r["oordeel"]}" '
                 f'type="button" aria-expanded="false">'
                 f'{OORDEEL[r["oordeel"]]}</button>')
        uitleg = (
            f'\n        <p class="bio-note">In monsters van '
            f'{esc(r["eetwijzer_naam"].lower())} vond de NVWA gemiddeld {getal} '
            f'verschillende bestrijdingsmiddelen. Voor {r["soort"]} als geheel is '
            f'dat {vergelijk}. Bron: PesticidenEetwijzer van PAN-NL, '
            f'NVWA-data 2023–2025.</p>'
        )
    # De naam linkt naar de eigen pagina van de soort. Zo verwijzen de twaalf
    # maandpagina's samen naar alle soortpagina's, en die andersom terug.
    if product["naam"] in GEEN_EIGEN_PAGINA:
        naamregel = f'<span class="name-text">{esc(product["naam"])}</span>'
    else:
        naamregel = (f'<a class="name-text" href="/seizoen/{slug(product["naam"])}/">'
                     f'{esc(product["naam"])}</a>')
    return (
        '      <div class="card">\n'
        f'        <p class="item-name">{naamregel}{vlag}</p>\n'
        f'        <p class="item-tip">{esc(product["tip"])}</p>'
        f'{regel}{uitleg}\n'
        '      </div>'
    )


def groep(titel, producten, residu):
    """Een lege groep wordt weggelaten in plaats van als leeg kopje getoond:
    april en mei hebben geen Nederlands fruit, en 'Fruit — 0 soorten' leest als
    een storing in plaats van als een feit."""
    if not producten:
        return ""
    woord = "soort" if len(producten) == 1 else "soorten"
    kaarten = "\n".join(kaart(p, residu) for p in producten)
    return (
        f'  <section class="group">\n'
        f'    <div class="group-title"><h2>{titel}</h2>'
        f'<span class="count">{len(producten)} {woord}</span></div>\n'
        f'    <div class="grid">\n{kaarten}\n    </div>\n'
        f'  </section>\n'
    )


def stippen(maanden, huidige_index):
    """De twaalf stippen uit het oorspronkelijke ontwerp, nu als links. Dat is
    meteen de onderlinge verwijzing tussen de twaalf pagina's."""
    uit = ['  <nav class="dots" aria-label="Kies een maand">']
    for i, m in enumerate(maanden):
        actief = ' class="dot actief"' if i == huidige_index else ' class="dot"'
        uit.append(
            f'    <a href="/seizoen/{m["maand"]}/"{actief} data-maand="{m["nummer"]}" '
            f'title="{esc(m["maand"].capitalize())}"><span class="sr">{esc(m["maand"])}</span></a>'
        )
    uit.append("  </nav>")
    return "\n".join(uit)


def maandpagina(data, index, residu):
    m = data["maanden"][index]
    maanden = data["maanden"]
    vorige = maanden[(index - 1) % 12]
    volgende = maanden[(index + 1) % 12]
    naam = m["maand"].capitalize()
    totaal = len(m["groente"]) + len(m["fruit"])

    inhoud = f"""{stippen(maanden, index)}

  <div class="hero">
    <a class="nav-btn" href="/seizoen/{vorige['maand']}/" aria-label="{esc(vorige['maand'].capitalize())}">&#8592;</a>
    <div class="month-stamp" data-maand="{m['nummer']}">
      <h1 class="name">{esc(naam)}</h1>
    </div>
    <a class="nav-btn" href="/seizoen/{volgende['maand']}/" aria-label="{esc(volgende['maand'].capitalize())}">&#8594;</a>
  </div>

  <p class="intro">{esc(m['intro'])}</p>

{groep("Groente", m["groente"], residu)}
{groep("Fruit", m["fruit"], residu)}
  <p class="verder">
    Vorige maand: <a href="/seizoen/{vorige['maand']}/">{esc(vorige['maand'])}</a> &middot;
    Volgende maand: <a href="/seizoen/{volgende['maand']}/">{esc(volgende['maand'])}</a> &middot;
    <a href="/seizoen/">alle maanden</a>
  </p>
"""
    return {
        "pad": HIER / m["maand"] / "index.html",
        "titel": f"{naam}: seizoensgroente en -fruit uit Nederland",
        "og_titel": f"Wat is er in {m['maand']} van het seizoen?",
        "beschrijving": (
            f"{totaal} soorten groente en fruit die in {m['maand']} in Nederland "
            f"van het seizoen zijn, met bewaartip per product. {m['intro'][:110].rsplit(' ', 1)[0]}…"
        ),
        "canonical": f"{BASIS_URL}/{m['maand']}/",
        # Op een maandpagina is de maand de kop en zegt "Seizoenswijzer" alleen
        # in welk deel van de site je bent.
        "eyebrow": '<p class="eyebrow">Seizoenswijzer</p>',
        "sectie": "seizoen",
        "voetnoot": voetnoot_seizoen(data["seizoensregel"]),
        "inhoud": inhoud,
        "jsonld": jsonld({
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": f"{naam}: seizoensgroente en -fruit uit Nederland",
            "url": f"{BASIS_URL}/{m['maand']}/",
            "inLanguage": "nl-NL",
            "isPartOf": {"@type": "WebSite", "name": "Het Bio Lijstje",
                         "url": "https://hetbiolijstje.nl/"},
            "breadcrumb": kruimels(HOOFD, SEIZOEN, (naam, f"{BASIS_URL}/{m['maand']}/")),
            "mainEntity": {
                "@type": "ItemList",
                "name": f"Van het seizoen in {m['maand']}",
                "numberOfItems": totaal,
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1, "name": p["naam"]}
                    for i, p in enumerate(m["groente"] + m["fruit"])
                ],
            },
        }),
    }


def overzichtspagina(data, alle):
    maanden = data["maanden"]
    kaarten = []
    for i, m in enumerate(maanden):
        totaal = len(m["groente"]) + len(m["fruit"])
        voorbeelden = [p["naam"] for p in (m["groente"] + m["fruit"])[:3]]
        kaarten.append(
            f'      <a class="card maandkaart" href="/seizoen/{m["maand"]}/" data-maand="{m["nummer"]}">\n'
            f'        <p class="item-name"><span class="name-text">{esc(m["maand"].capitalize())}</span></p>\n'
            f'        <p class="item-tip">{esc(", ".join(voorbeelden))} en meer</p>\n'
            f'        <span class="count">{totaal} soorten</span>\n'
            f'      </a>'
        )
    # Geen hero met "Seizoenswijzer" erin: dat woord staat al als bovenschrift
    # in de kop, en twee keer dezelfde naam onder elkaar leest als een fout.
    # Het bovenschrift is hier dus de h1.
    inhoud = (
        '  <p class="intro">Welke groente en welk fruit in Nederland van het seizoen zijn, '
        'maand voor maand. Kies een maand voor de volledige lijst, met een tip per soort.</p>\n\n'
        '  <section class="group">\n'
        '    <div class="grid grid-maanden">\n' + "\n".join(kaarten) + "\n    </div>\n"
        '  </section>\n\n'
        + soortenlijst(alle)
    )
    return {
        "pad": HIER / "index.html",
        "titel": "Seizoenswijzer — welke groente en fruit zijn nu van het seizoen?",
        "og_titel": "Seizoenswijzer — per maand wat er van het seizoen is",
        "beschrijving": (
            "Per maand welke groente en welk fruit in Nederland van het seizoen zijn: "
            "vers geoogst of uit de bewaring van een Nederlandse oogst, met bewaartip per product."
        ),
        "canonical": f"{BASIS_URL}/",
        "eyebrow": '<h1 class="eyebrow">Seizoenswijzer</h1>',
        "sectie": "seizoen",
        "jsonld": jsonld({
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": "Seizoenswijzer",
            "url": f"{BASIS_URL}/",
            "inLanguage": "nl-NL",
            "isPartOf": {"@type": "WebSite", "name": "Het Bio Lijstje",
                         "url": "https://hetbiolijstje.nl/"},
            "breadcrumb": kruimels(HOOFD, SEIZOEN),
            "mainEntity": {
                "@type": "ItemList",
                "name": "De twaalf maanden",
                "numberOfItems": len(maanden),
                "itemListElement": [
                    {"@type": "ListItem", "position": i + 1,
                     "name": m["maand"].capitalize(),
                     "item": f"{BASIS_URL}/{m['maand']}/"}
                    for i, m in enumerate(maanden)
                ],
            },
        }),
        "voetnoot": voetnoot_seizoen(data["seizoensregel"]),
        "inhoud": inhoud,
    }


# ---------------------------------------------------------------------------
# Eén pagina per soort
# ---------------------------------------------------------------------------
# Waarom: de bezoekers die via een zoekmachine of een AI-assistent binnenkomen,
# vragen niet "wat is er in oktober" maar "wanneer is pompoen van het seizoen".
# Op die vraag had de site geen pagina; het antwoord stond verspreid over acht
# maandpagina's. Nieuwe data is er niet voor nodig: alles hieronder komt uit
# dezelfde seizoensdata.json, alleen per soort gelezen in plaats van per maand.

MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli",
           "augustus", "september", "oktober", "november", "december"]


# Soorten zonder eigen pagina.
#
# Een pagina verdient zijn bestaan als hij iets te melden heeft: meerdere
# maandtips, een residucijfer, of hoe vaak de soort in de aanbieding stond.
# Deze twee hebben niets van dat alles — één maand, één tip van vier woorden,
# geen NVWA-cijfer, en in 88 gemeten dagen nooit in een aanbieding. Wat erover
# te zeggen valt staat al op de maandpagina, in context.
#
# Bewust een korte lijst met namen en geen drempelwaarde. Een regel als "minder
# dan drie maanden" meet hoeveel tekst de generator kan maken, niet of de
# pagina ergens over gaat: die zou tomaat wegsnijden (drie maanden, maar 33
# dagen in de aanbieding) en savooiekool houden (acht maanden, nooit gezien).
GEEN_EIGEN_PAGINA = {"Lente-ui", "Bosui"}

AANBOD = HIER / "aanbod_per_soort.json"


def leesbare_dag(iso):
    """'2026-07-22' wordt '22 juli 2026'."""
    try:
        jaar, maand, dag = iso.split("-")
        return f"{int(dag)} {MAANDEN[int(maand) - 1]} {jaar}"
    except (ValueError, IndexError):
        return iso


def aanbod_lezen():
    """Hoe vaak elke soort in de gemeten dagen in de aanbieding stond.

    Afgeleid uit de dagtellingen op de Pi en met de hand ververst bij een
    herbouw. Ontbreekt het bestand, dan blijft het blok weg — liever niets dan
    een getal dat niet klopt."""
    try:
        return json.loads(AANBOD.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def aanbodblok(soort, aanbod):
    """Het blok 'Hoe vaak in de aanbieding', met per soort een echt getal.

    Hier stond op alle 54 pagina's dezelfde zin: dat de voorpagina elke ochtend
    de aanbiedingen toont en dat je er maar moet kijken of deze soort ertussen
    staat. Dat is geen inhoud, dat is een stramien. Dit is het enige cijfer dat
    deze site over een soort heeft en dat nergens anders bestaat.

    Let op het meetvenster. De telling begon op 22 juli 2026, dus een soort
    waarvan het seizoen daarbuiten valt staat niet op nul omdat hij nooit in de
    aanbieding is, maar omdat we nog niet gekeken hebben. Dat verschil moet de
    pagina maken, anders staat er iets onwaars over asperges.

    En het venster heeft een gat: van 18 november tot en met 4 december 2026
    zat de seizoenskalender niet in de container en telde de engine niets mee.
    Daarom noemt de bronregel het aantal gemeten dagen en niet een periode van
    dag tot dag — dat laatste zou achttien dagen suggereren die er niet zijn."""
    if not aanbod:
        return ""
    naam = soort["naam"]
    dagen, totaal = aanbod["per_soort"].get(naam, 0), aanbod["dagen"]
    gemeten = set(aanbod["gemeten_maanden"])
    overlap = gemeten & set(soort["maanden"])
    van, tot = leesbare_dag(aanbod["van"]), leesbare_dag(aanbod["tot"])

    if dagen:
        deel = (f"<strong>{naam} stond op {dagen} van de {totaal} gemeten dagen</strong> "
                f"ergens in de aanbieding, bij welke supermarkt dan ook.")
    elif overlap:
        deel = (f"In {totaal} gemeten dagen stond er <strong>geen enkele keer</strong> "
                f"biologische {esc(naam.lower())} in de aanbieding, ook niet in "
                f"{'zijn' if not meervoud(naam) else 'hun'} eigen seizoen.")
    else:
        # Niets gemeten in dit seizoen. Een kop met daaronder de mededeling
        # dat er niets te melden valt is erger dan geen kop: het neemt de
        # ruimte van inhoud zonder inhoud te zijn.
        return ""

    return f"""
  <section class="group">
    <div class="group-title"><h2>Hoe vaak in de aanbieding</h2></div>
    <div class="prose">
      <p>{deel}</p>
      <p class="bronregel">Gemeten op {totaal} dagen tussen {van} en {tot}. Op
      <a href="/">de voorpagina</a> staan de aanbiedingen van vandaag, op
      <a href="/cijfers/">de cijferpagina</a> de tellingen over alle soorten.</p>
    </div>
  </section>
"""


def slug(naam):
    """'Nieuwe aardappelen' -> 'nieuwe-aardappelen'. Geen soort heet als een
    maand, en main() controleert dat ook, want dan zouden twee pagina's
    hetzelfde adres krijgen."""
    s = naam.lower().replace("ë", "e").replace("é", "e")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def soorten(data):
    """Draait de kalender om: per soort de maanden en de tip van elke maand."""
    uit = {}
    for m in data["maanden"]:
        for categorie in ("groente", "fruit"):
            for p in m[categorie]:
                s = uit.setdefault(p["naam"], {"naam": p["naam"], "categorie": categorie,
                                                "maanden": [], "tips": {}})
                s["maanden"].append(m["nummer"])
                s["tips"][m["nummer"]] = p["tip"]
    return uit


def reeksen(maanden):
    """Aaneengesloten reeksen over de jaargrens heen: [1,2,3,10,11,12] is één
    reeks oktober–maart, niet twee. Elke reeks is een lijst maandnummers in
    volgorde."""
    rest = set(maanden)
    if len(rest) == 12:
        return [list(range(1, 13))]
    uit = []
    while rest:
        # Begin bij een maand waarvan de vorige maand er niet bij hoort.
        start = min(n for n in rest if ((n - 2) % 12) + 1 not in rest)
        reeks, n = [], start
        while n in rest:
            reeks.append(n)
            rest.discard(n)
            n = n % 12 + 1
        uit.append(reeks)
    return uit


def periode(maanden):
    """De zin die de zoekvraag beantwoordt, met het voorzetsel erbij:
    "van augustus tot en met maart", "in juni", "van maart tot en met mei en
    in september"."""
    if len(set(maanden)) == 12:
        return "het hele jaar"
    stukken = []
    for r in reeksen(maanden):
        namen = [MAANDEN[n - 1] for n in r]
        if len(r) >= 3:
            stukken.append(f"van {namen[0]} tot en met {namen[-1]}")
        elif len(r) == 2:
            stukken.append(f"in {namen[0]} en {namen[1]}")
        else:
            stukken.append(f"in {namen[0]}")
    if len(stukken) == 1:
        return stukken[0]
    # "in oktober en in december" leest stroef; dan één keer "in".
    if all(s.startswith("in ") and " en " not in s for s in stukken):
        namen = [s[3:] for s in stukken]
        return "in " + ", ".join(namen[:-1]) + " en " + namen[-1]
    return ", ".join(stukken[:-1]) + " en " + stukken[-1]


def verwanten(soort, alle, aantal=6):
    """Soorten die het meest in dezelfde maanden vallen. Eerst uit dezelfde
    categorie: wie pompoen zoekt, heeft meer aan pastinaak dan aan peren."""
    eigen = set(soort["maanden"])
    scores = []
    for s in alle.values():
        if s["naam"] == soort["naam"] or s["naam"] in GEEN_EIGEN_PAGINA:
            continue
        ander = set(s["maanden"])
        overlap = len(eigen & ander) / len(eigen | ander)
        if overlap == 0:
            continue
        scores.append((s["categorie"] != soort["categorie"], -overlap, s["naam"]))
    return [alle[n] for _, _, n in sorted(scores)[:aantal]]


# Kersen ZIJN van het seizoen, pompoen IS het. Met de hand, want een regel op
# de uitgang gaat mis: pompoen eindigt ook op -en. Een nieuwe meervoudige soort
# in de data hoort hier dus bij; controleer_seizoen.py mag dat niet afdwingen,
# want dat kan het niet weten.
MEERVOUD = {"Asperges", "Blauwe bessen", "Doperwten", "Kersen",
            "Nieuwe aardappelen", "Raapstelen", "Spruitjes", "Tuinbonen"}


def meervoud(naam):
    return naam in MEERVOUD


def jaarbalk(maanden):
    """Twaalf vakjes, elk een link naar die maandpagina. data-maand laat het
    bestaande scriptje de huidige maand markeren."""
    vakjes = []
    for i, naam in enumerate(MAANDEN, start=1):
        aan = i in maanden
        klasse = "vak aan" if aan else "vak"
        staat = "van het seizoen" if aan else "niet van het seizoen"
        vakjes.append(
            f'    <a class="{klasse}" href="/seizoen/{naam}/" data-maand="{i}" '
            f'title="{esc(naam.capitalize())}: {staat}">'
            f'<span aria-hidden="true">{naam[:3]}</span>'
            f'<span class="sr">{esc(naam)}: {staat}</span></a>'
        )
    return ('  <nav class="jaarbalk" aria-label="Seizoen per maand">\n'
            + "\n".join(vakjes) + "\n  </nav>")


def productpagina(soort, alle, data, residu, aanbod=None):
    naam = soort["naam"]
    s = slug(naam)
    url = f"{BASIS_URL}/{s}/"
    wanneer = periode(soort["maanden"])
    is_ = "zijn" if meervoud(naam) else "is"
    antwoord = f"{naam} {is_} in Nederland van het seizoen {wanneer}."

    # Maand voor maand, in de volgorde van het seizoen zelf: bij pompoen
    # begint dat in augustus, niet in januari.
    volgorde = [n for r in reeksen(soort["maanden"]) for n in r]
    regels = "\n".join(
        f'      <li><a href="/seizoen/{MAANDEN[n - 1]}/">{MAANDEN[n - 1].capitalize()}</a>'
        f' <span>{esc(soort["tips"][n])}</span></li>'
        for n in volgorde
    )

    r = residu.get(naam)
    residublok = ""
    if r:
        getal = f'{r["residuen"]:.1f}'.replace(".", ",")
        vergelijk = f'{r["gemiddelde"]:.1f}'.replace(".", ",")
        residublok = f"""
  <section class="group">
    <div class="group-title"><h2>Bestrijdingsmiddelen</h2></div>
    <div class="prose">
      <p>In monsters van {esc(r["eetwijzer_naam"].lower())} vond de NVWA gemiddeld
      {getal} verschillende bestrijdingsmiddelen. Voor {r["soort"]} als geheel is
      dat {vergelijk}: <strong>{OORDEEL[r["oordeel"]]}</strong>.</p>
      <p class="let-op">Dat gaat over {esc(r["eetwijzer_naam"].lower())} in het
      algemeen, niet over de biologische variant. Het is een reden om bij deze
      soort eens naar bio te kijken, geen uitspraak over bio zelf.</p>
      <p class="bronregel">Bron: <a href="https://www.pan-netherlands.org/eetwijzer/"
      rel="noopener">PesticidenEetwijzer</a> van PAN-NL, NVWA-data 2023–2025.</p>
    </div>
  </section>
"""

    buren = verwanten(soort, alle)
    burenkaarten = "\n".join(
        f'      <a class="card maandkaart" href="/seizoen/{slug(b["naam"])}/">\n'
        f'        <p class="item-name"><span class="name-text">{esc(b["naam"])}</span></p>\n'
        f'        <p class="item-tip">{esc(periode(b["maanden"]).capitalize())}</p>\n'
        f'      </a>'
        for b in buren
    )

    inhoud = f"""  <div class="hero">
    <div class="month-stamp soort-stempel" data-seizoen="{' '.join(map(str, soort['maanden']))}">
      <h1 class="name">{esc(naam)}</h1>
    </div>
  </div>

  <p class="intro antwoord">{esc(antwoord)}</p>

{jaarbalk(soort["maanden"])}

  <section class="group">
    <div class="group-title"><h2>Maand voor maand</h2></div>
    <ul class="tijdlijn">
{regels}
    </ul>
  </section>
{residublok}
{aanbodblok(soort, aanbod)}
  <section class="group">
    <div class="group-title"><h2>Ook in dezelfde maanden</h2></div>
    <div class="grid grid-maanden">
{burenkaarten}
    </div>
  </section>

  <p class="verder">
    <a href="/seizoen/">Seizoenswijzer</a> &middot;
    <a href="/seizoen/#soorten">alle soorten van a tot z</a>
  </p>
"""
    return {
        "pad": HIER / s / "index.html",
        "titel": f"Wanneer {is_} {naam.lower()} van het seizoen? — Seizoenswijzer",
        "og_titel": f"{naam}: wanneer van het seizoen?",
        "beschrijving": (
            f"{antwoord} Per maand een tip, en of er biologisch {naam.lower()} "
            f"in de aanbieding is."
        ),
        "canonical": url,
        "eyebrow": '<p class="eyebrow">Seizoenswijzer</p>',
        "sectie": "seizoen",
        "voetnoot": voetnoot_seizoen(data["seizoensregel"]),
        "inhoud": inhoud,
        # Een WebPage met de vraag en het antwoord erin. Geen Product (zie
        # jsonld()), en geen FAQPage: die rich result is sinds 2023 voorbehouden
        # aan overheids- en zorgsites, en één vraag is geen FAQ.
        "jsonld": jsonld({
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": f"Wanneer {is_} {naam.lower()} van het seizoen?",
            "description": antwoord,
            "url": url,
            "inLanguage": "nl-NL",
            "isPartOf": {"@type": "WebSite", "name": "Het Bio Lijstje",
                         "url": "https://hetbiolijstje.nl/"},
            "breadcrumb": kruimels(HOOFD, SEIZOEN, (naam, url)),
            "about": {"@type": "Thing", "name": naam},
        }),
    }


def soortenlijst(alle):
    """A tot z op /seizoen/. Hier staat alleen de naam met een link, dus het
    concurreert niet met de maandpagina's (zie de kop van dit bestand)."""
    def regel(s):
        # Zonder eigen pagina blijft de soort staan, met zijn maanden
        # erachter; er is alleen niets om naartoe te klikken.
        if s["naam"] in GEEN_EIGEN_PAGINA:
            return (f'      <li>{esc(s["naam"])} '
                    f'<span class="soort-mnd">{esc(periode(s["maanden"]))}</span></li>')
        return f'      <li><a href="/seizoen/{slug(s["naam"])}/">{esc(s["naam"])}</a></li>'

    items = "\n".join(
        regel(s) for s in sorted(alle.values(), key=lambda s: s["naam"].lower())
    )
    return (
        '  <section class="group" id="soorten">\n'
        '    <div class="group-title"><h2>Per soort</h2>'
        f'<span class="count">{len(alle)} soorten</span></div>\n'
        f'    <ul class="soortenlijst">\n{items}\n    </ul>\n'
        '  </section>\n'
    )


def cijferpagina():
    """De schil van /cijfers/: prose, methode en voorbehoud.

    De getallen staan hier bewust niet in. Die rekent fetch_bio_prices.py elke
    ronde opnieuw uit de dagtellingen en vult ze tussen de merktekens, net als
    bij index.html. Een met de hand geschreven getal klopt over een maand niet
    meer, en dan staat er een verouderde bewering op een pagina waar mensen
    naartoe verwezen zijn.

    Dit bestand is dus niet de pagina maar het sjabloon ervoor; de Pi schrijft
    cijfers/index.html."""
    inhoud = """  <p class="intro">Hoe vaak staat biologische groente of fruit eigenlijk in
  de aanbieding? Deze site telt het sinds augustus 2026 elke dag.</p>

  <section class="group">
    <div class="group-title"><h2>Wat de telling laat zien</h2></div>
    <div class="prose">
<!--CIJFERS-->
      <p>Nog niet berekend.</p>
<!--/CIJFERS-->

      <p class="let-op"><strong>Dit gaat over aanbiedingen, niet over wat er in
      het schap ligt.</strong> Dat Aldi wekenlang geen biologische aanbieding
      had, betekent niet dat Aldi geen biologische groente verkoopt.</p>

      <p class="bronregel">Geteld uit de dagelijkse acties van de
      <a href="https://www.prijsprofeet.nl/" rel="noopener">PrijsProfeet-API</a>;
      dagen waarop een winkel niet opgehaald kon worden tellen niet mee.
      <a href="/over/">Meer over de bronnen</a>.</p>
    </div>
  </section>
"""
    return {
        "pad": HIER.parent / "cijfers-sjabloon.html",
        "titel": "Hoe vaak is biologische groente en fruit in de aanbieding?",
        "og_titel": "Cijfers: bio in de aanbieding",
        "beschrijving": (
            "Hoe vaak biologische groente en fruit bij zes Nederlandse supermarkten "
            "in de aanbieding staat, dagelijks geteld sinds augustus 2026."
        ),
        "canonical": "https://hetbiolijstje.nl/cijfers/",
        "eyebrow": '<h1 class="eyebrow">Cijfers</h1>',
        "sectie": "cijfers",
        "voetnoot": VOETNOOT_OVER,
        "inhoud": inhoud,
        "jsonld": jsonld({
            "@context": "https://schema.org",
            "@type": "WebPage",
            "name": "Hoe vaak is biologische groente en fruit in de aanbieding?",
            "url": "https://hetbiolijstje.nl/cijfers/",
            "inLanguage": "nl-NL",
            "isPartOf": {"@type": "WebSite", "name": "Het Bio Lijstje",
                         "url": "https://hetbiolijstje.nl/"},
            "breadcrumb": kruimels(HOOFD, ("Cijfers", "https://hetbiolijstje.nl/cijfers/")),
        }),
    }


def overpagina(data):
    """Over deze site: wat het is, waar de cijfers vandaan komen, wat de site
    níét doet, en hoe je een fout meldt.

    Dit is de pagina die het langst ontbrak. Er was geen enkele manier om Jan te
    bereiken, terwijl de audit van 2 september zeven producten vond met een
    prijs die pas bij twee stuks gold — precies het soort fout dat een bezoeker
    in de winkel als eerste ziet en niemand kon doorgeven. Daarnaast staan hier
    de dingen die op elke pagina hoorden maar nergens pasten: de verplichte
    bronvermelding, wat de site niet belooft, en wat er met je gegevens gebeurt.
    """
    inhoud = """  <p class="intro">Elke ochtend de lopende biologische groente- en
  fruitaanbiedingen van tien supermarkten op één pagina, plus een
  seizoenskalender. Gemaakt omdat ik ze zelf wilde kunnen vergelijken zonder
  tien apps te openen.</p>

  <section class="group">
    <div class="group-title"><h2>Waar de cijfers vandaan komen</h2></div>
    <div class="prose">
      <p><strong>De aanbiedingen</strong> komen van de
      <a href="https://www.prijsprofeet.nl/" rel="noopener">PrijsProfeet-API</a>,
      die de actiecatalogus van twintig Nederlandse ketens ontsluit. Daar filter ik
      zelf de biologische groente en het fruit uit. Dat is de enige bron voor de
      prijzen; er wordt geen enkele winkelsite door mij uitgelezen.</p>

      <p><strong>De seizoenskalender</strong> is met de hand samengesteld op
      basis van de klassieke Nederlandse seizoenslogica — volle grond, plastic
      tunnel, onverwarmde kas — zoals Milieu Centraal en het Voedingscentrum die
      hanteren. Van het seizoen betekent hier: nu in Nederland geoogst, of uit
      de bewaring van een eerdere Nederlandse oogst. Een enkele soort komt in de
      piekmaanden uit Zuid-Europa; dat staat dan bij het product.</p>

      <p><strong>Het aantal bestrijdingsmiddelen</strong> komt uit de
      <a href="https://www.pan-netherlands.org/eetwijzer/" rel="noopener">PesticidenEetwijzer</a>
      van PAN-Nederland, gebaseerd op NVWA-metingen over 2023 tot 2025. Het
      🧴 staat bij de soorten die ruim boven het gemiddelde van hun categorie
      uitkomen. Bij soorten die de NVWA niet apart meet staat geen cijfer.</p>

      <p class="let-op"><strong>Belangrijk bij dat laatste:</strong> die
      metingen gaan over het hele handelskanaal, niet specifiek over biologisch.
      Als hier bij een peer staat dat er meer bestrijdingsmiddelen op zitten dan
      gemiddeld, gaat dat dus over peren in het algemeen — niet over de
      biologische peer die je hiernaast in de aanbieding ziet. Het cijfer is een
      reden om bij dat product eens naar bio te kijken, geen uitspraak over de
      bio-variant zelf.</p>

      <p>Wat er uit al dat tellen komt staat op
      <a href="/cijfers/">de cijferpagina</a>: hoe vaak biologische groente en
      fruit eigenlijk in de aanbieding is, per supermarkt.</p>
    </div>
  </section>

  <section class="group">
    <div class="group-title"><h2>Wat deze site niet doet</h2></div>
    <div class="prose">
      <p><strong>Prijzen zijn indicatief.</strong> Ze worden een keer per dag
      opgehaald en kunnen in de winkel anders zijn. Controleer altijd in het
      schap; ik ben niet de winkel en niet de bron.</p>

      <p><strong>Geen prijsvergelijking tussen winkels.</strong> Er zijn te
      weinig biologische acties om zinnige overlap te vinden — vaak een handvol
      per winkel per week — en de productcodes die daarvoor nodig zijn ontbreken
      bij een deel van de ketens.</p>

      <p><strong>Bij een stapelkorting weet ik niet wat één stuk kost.</strong>
      Staat er "vanaf 2 stuks", dan geldt de genoemde prijs pas bij dat aantal.
      Wat je voor één stuk betaalt zit niet in de brondata, en dat verzin ik er
      niet bij.</p>

      <p><strong>Geen advertenties, geen affiliate links.</strong> Er staat geen
      enkele verdienlink naar de winkels die hier vergeleken worden, en de site
      is onafhankelijk van alle genoemde ketens. Merknamen en huisstijlkleuren
      worden alleen gebruikt om de winkels te herkennen.</p>
    </div>
  </section>

  <section class="group">
    <div class="group-title"><h2>Een fout gezien?</h2></div>
    <div class="prose">
      <p>Graag. Staat er een prijs die in de winkel niet klopt, of een product
      dat geen groente of fruit is? Dat gebeurt: de filters werken op
      productnamen en die zijn niet altijd eenduidig. Een mailtje met de naam
      van het product en de winkel is genoeg.</p>
      <p class="contact"><a href="mailto:jan@styrinth.nl?subject=Het%20Bio%20Lijstje">jan@styrinth.nl</a></p>
    </div>
  </section>

  <section class="group">
    <div class="group-title"><h2>Wie en wat</h2></div>
    <div class="prose">
      <p>Gemaakt en onderhouden door Jan van den Engel. Het draait op een
      Raspberry Pi bij mij thuis, die elke ochtend de data ophaalt en
      naar GitHub publiceert. De broncode is openbaar onder de MIT-licentie:
      <a href="https://github.com/JanvdEngel/Bio-lijstje" rel="noopener">github.com/JanvdEngel/Bio-lijstje</a>.
      Die licentie geldt voor de code, niet voor de prijs- en residudata — die
      is van de bronnen hierboven.</p>
    </div>
  </section>

  <section class="group">
    <div class="group-title"><h2>Privacy</h2></div>
    <div class="prose">
      <p>Ik verzamel zelf niets: geen account, geen formulier, geen
      advertentienetwerk. Wie het lijstje elke ochtend wil zien, kan de
      <a href="/feed.xml">RSS-feed</a> volgen in een feedlezer; ook daarvoor
      hoef je mij niets te geven. Wat je hier instelt — het lichte of donkere thema,
      welke winkels je uitzet — blijft in je eigen browser en komt nooit bij
      mij.</p>

      <p>Twee dingen gebeuren wel, en die noem ik liever dan dat je ze zelf
      ontdekt. Bezoekaantallen worden geteld met
      <a href="https://www.goatcounter.com/help/privacy" rel="noopener">GoatCounter</a>,
      dat geen cookies plaatst en geen persoonsgegevens bewaart. En de lettertypen
      komen van Google Fonts, waardoor je IP-adres bij Google terechtkomt. Dat
      laatste wil ik nog wegnemen door de lettertypen zelf te hosten.</p>
    </div>
  </section>
"""
    return {
        "pad": HIER.parent / "over" / "index.html",
        "titel": "Over Het Bio Lijstje — bronnen, contact en privacy",
        "og_titel": "Over Het Bio Lijstje",
        "beschrijving": (
            "Waar de biologische aanbiedingen en de seizoensdata vandaan komen, "
            "wat deze site niet belooft, hoe je een fout meldt, en wat er met je "
            "gegevens gebeurt."
        ),
        "canonical": "https://hetbiolijstje.nl/over/",
        "eyebrow": '<h1 class="eyebrow">Over deze site</h1>',
        "sectie": "over",
        "voetnoot": VOETNOOT_OVER,
        "jsonld": jsonld({
            "@context": "https://schema.org",
            "@type": "AboutPage",
            "name": "Over Het Bio Lijstje",
            "url": "https://hetbiolijstje.nl/over/",
            "inLanguage": "nl-NL",
            "isPartOf": {"@type": "WebSite", "name": "Het Bio Lijstje",
                         "url": "https://hetbiolijstje.nl/"},
            "breadcrumb": kruimels(HOOFD, ("Over deze site",
                                           "https://hetbiolijstje.nl/over/")),
            "publisher": {
                "@type": "Person",
                "name": "Jan van den Engel",
                "email": "jan@styrinth.nl",
            },
        }),
        "inhoud": inhoud,
    }


def schrijf(pagina, sjabloon):
    tekst = sjabloon
    for sleutel, waarde in (
        ("{{TITEL}}", esc(pagina["titel"])),
        ("{{OG_TITEL}}", esc(pagina["og_titel"])),
        ("{{BESCHRIJVING}}", esc(pagina["beschrijving"])),
        ("{{CANONICAL}}", pagina["canonical"]),
        ("{{EYEBROW}}", pagina["eyebrow"]),
        ("{{NAV}}", nav(pagina["sectie"])),
        ("{{VOETNOOT}}", pagina["voetnoot"]),
        ("{{INHOUD}}", pagina["inhoud"]),
        ("{{JSONLD}}", pagina.get("jsonld", "")),
    ):
        tekst = tekst.replace(sleutel, waarde)
    resterend = re.findall(r"\{\{[A-Z_]+\}\}", tekst)
    if resterend:
        sys.exit(f"plaatshouder niet ingevuld in {pagina['pad'].name}: {resterend}")
    pagina["pad"].parent.mkdir(parents=True, exist_ok=True)
    pagina["pad"].write_text(tekst, encoding="utf-8", newline="\n")
    return len(tekst)


def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    sjabloon = SJABLOON.read_text(encoding="utf-8")
    residu = residutabel()

    alle = soorten(data)
    botsing = {slug(n) for n in alle} & (set(MAANDEN) | {"index"})
    if botsing:
        sys.exit(f"soortnaam valt samen met een maandpagina: {botsing}")
    if len({slug(n) for n in alle}) != len(alle):
        sys.exit("twee soorten krijgen hetzelfde adres")

    paginas = [overzichtspagina(data, alle), overpagina(data), cijferpagina()]
    paginas += [maandpagina(data, i, residu) for i in range(12)]
    aanbod = aanbod_lezen()
    if aanbod:
        print(f"aanbod_per_soort.json: {aanbod['dagen']} gemeten dagen "
              f"t/m {aanbod['tot']}")
    else:
        print("aanbod_per_soort.json ontbreekt; het aanbodblok blijft weg")
    paginas += [productpagina(s, alle, data, residu, aanbod)
                for s in alle.values() if s["naam"] not in GEEN_EIGEN_PAGINA]

    for p in paginas:
        n = schrijf(p, sjabloon)
        rel = p["pad"].relative_to(HIER.parent)
        print(f"  {str(rel).replace(chr(92), '/'):34} {n:6} bytes   {p['titel'][:52]}")
    print(f"\n{len(paginas)} pagina's gebouwd uit {DATA.name}")
    schrijf_kalender_voor_de_engine(data)


def schrijf_kalender_voor_de_engine(data):
    """Zet een uitgeklede kalender naast de engine: alleen maandnummer en
    soortnamen.

    /cijfers/ vergelijkt de aanbiedingen van vandaag met de kalender van deze
    maand, en die berekening draait op de Pi. Daar staat seizoensdata.json niet
    — en het hoeft er ook niet te staan: de engine heeft de tips, richtprijzen
    en residucijfers niet nodig. Eén bron blijft seizoensdata.json; dit is een
    afgeleide die meeverhuist met fetch_bio_prices.py."""
    per_maand = {
        str(m["nummer"]): [p["naam"] for p in m["groente"] + m["fruit"]]
        for m in data["maanden"]
    }
    pad = HIER.parent / "seizoen_per_maand.json"
    pad.write_text(json.dumps(per_maand, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8", newline="\n")
    soorten = len({n for v in per_maand.values() for n in v})
    print(f"{pad.name} geschreven: {soorten} soorten over twaalf maanden")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Bio Groente & Fruit — AH / Jumbo / Lidl / Aldi / Dirk / Plus
=====================================================================
Standalone script (GEEN Home Assistant nodig). Draait via cron, 1x per week,
en schrijft een JSON-bestand dat de telefoon-app (www/index.html) uitleest.

Eén feature (zie README voor de achtergrond van deze opzet): "aanbiedingen"
— lopende bio AGF-acties per winkel, via twee gecombineerde bronnen:

1. De publieke PrijsProfeet-API. We halen per winkel de volledige
   actiecatalogus op via /products (gepagineerd) en filteren die zelf. Dat is
   bewust géén /search meer: zoeken vereist dat je het juiste woord raadt, en
   dat bleek producten stil te missen — "Jumbo Biologisch Voorgekookte
   Maïskolven" kwam bij geen enkele zoekterm terug maar staat wel in
   /products. Bulk geeft ~3,5x meer bio-treffers per winkel.
2. Folderz.nl (scraping) als aanvulling, alléén voor Lidl: PrijsProfeet heeft
   voor Lidl maar ~180 producten tegen ~2400 voor AH, en vrijwel al het verse
   groente/fruit op de pagina komt uit deze bron.

Resultaten worden samengevoegd en op naam gededupliceerd. Geen cross-store
matching — acties zijn te schaars om een zinnig prijsverschil-overzicht op te
bouwen (soms enkele bio-items per winkel per week), en de EAN-dekking die
daarvoor nodig is ontbreekt bij Aldi en Lidl.

Gebruik:
    python3 fetch_bio_prices.py

Installatie & cron: zie README.md.
"""

import os
import re
import json
import unicodedata
import time
import logging
from datetime import datetime
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("bio_prices")

# ---------------------------------------------------------------------------
# Configuratie
# ---------------------------------------------------------------------------

AGF_KEYWORDS = [
    "appel", "banaan", "bananen", "tomaat", "tomaten", "komkommer", "paprika",
    "ui", "uien", "bosui", "aardappel", "wortel", "peen", "sla", "spinazie",
    "avocado", "citroen", "courgette", "champignon", "oesterzwam", "shiitake",
    "portobello", "kastanjechampignon", "druif", "druiven", "sinaasappel",
    "peer", "peren", "broccoli", "bloemkool", "prei", "aardbei", "framboos",
    "frambozen", "blauwe bes", "bosbes", "bessen", "kruisbes", "braam",
    "bramen", "kiwi", "mandarijn", "radijs", "witlof", "boon", "bonen",
    "snijboon", "knoflook", "venkel", "asperge", "mango", "meloen",
    "sperzieboon", "rucola", "andijvie", "koolraap", "pompoen", "biet",
    "selderij", "gember", "limoen", "kool", "mais", "maïs",
    # Onze eigen seizoenskalender noemt 51 producten; 24 daarvan herkende dit
    # filter niet. Als /seizoen/ zegt dat rabarber nu van het seizoen is, moet
    # "Bio rabarber" in een aanbieding hier ook binnenkomen.
    "pruim", "pruimen", "nectarine", "perzik", "kersen", "rabarber",
    "doperwt", "spruit", "pastinaak", "koolrabi", "postelein", "raapstelen",
    "walnoot", "knolselderij",
    # Gemeten tegen de catalogus: kwamen langs als echte AGF-aanbiedingen maar
    # stonden in geen enkel trefwoord.
    "ananas", "vijg", "dadel", "kaki", "grapefruit", "bimi", "romaine",
    "paksoi", "tauge", "granaatappel", "sugar snap",
    # "Bio flespompoen of hokkaido" bij Lidl kwam nergens door: hokkaido stond
    # in geen trefwoord, en pompoen mocht alleen aan het begin van een woord
    # matchen. Gemeld door Jan op 7 september, EUR 1,69 van EUR 2,49.
    "hokkaido",
    # Aubergine ontbrak hier terwijl hij in de seizoenskalender kwam te staan.
    # Hij glipte er tot nu toe alleen door bij Ekoplaza, en dan niet op zijn
    # naam maar omdat hij op hun AGF-schap ligt. Gemeten op 3 november 2026
    # tegen 11.920 producten van alle negen ketens: zes treffers, waarvan drie
    # gewone aubergines in groente-fruit en drie bereidingen die hun categorie
    # al tegenhoudt ("Klilah Aubergine babaganush" staat in vega, "AH Terra
    # miso aubergine" in maaltijden). Geen enkele valse treffer dus.
    "aubergine",
]

# Matcht "bio", maar ook "biologisch"/"biologische" — AH, Jumbo en Plus noemen
# hun bio-huismerk namelijk "Biologisch" ("AH Biologisch Blauwe bessen"), en met
# een kale \bbio\b vielen die allemaal buiten de boot. De optionele staart is
# bewust smal: "biobrandstof" of "bioscoop" matcht nog steeds niet, want daar
# ontbreekt de woordgrens na "bio" én de "logisch"-tussenstap.
BIO_PATTERN = re.compile(r"\bbio(?:logisch\w*)?\b", re.IGNORECASE)

# Categorieën van PrijsProfeet (slugs uit /api/v1/categories) waar een
# AGF-trefwoord vrijwel altijd een valse treffer is: "Lavazza Bio Bonen" is
# koffie, "Bonbebe pompoen aardappel kip" is babyvoeding, en wijn heet nu eenmaal
# vaak naar fruit. Uitbreidbaar — "frisdrank" (vruchtensap) en "huishouden"
# (diervoer met groente erin) zijn logische volgende kandidaten.
EXCLUDED_CATEGORIES = {
    # PrijsProfeet heeft "drogisterij" eind september gesplitst: die telde in
    # augustus honderden producten en nu nog 146, terwijl er zeven nieuwe
    # categorieen naast staan. Wij sloten alleen de oude naam uit, dus kwamen
    # er opeens een douchegel met sinaasappel en een gezichtsolie met
    # granaatappel op een pagina over groente en fruit.
    "baby-kind",
    "huidverzorging",
    "haarverzorging",
    "deodorant",
    "mondverzorging",
    "gezondheid",
    "huisdier",
    # Toegevoegd toen het filter samenstellingen ging herkennen: "ananas" haalt
    # dan ook "DubbelDrank Ananas & guave" binnen en "granaatappel" de kombucha.
    # Het commentaar hieronder noemde beide al als logische kandidaat.
    "frisdrank",
    "huishouden",
    "koffie-thee",
    "drogisterij",
    "bier-wijn-sterke-drank",
    # Op 19 oktober 2026 splitste PrijsProfeet de drank op in "bier", "wijn" en
    # "sterke-drank". De oude naam bleef bestaan voor wat niet in te delen is,
    # dus hij bleef hier werken en het viel niet op — terwijl 938 rijen stilletjes
    # naar de drie nieuwe namen verhuisden en daarmee langs dit filter konden.
    # Zelfde valkuil als bij "drogisterij" hierboven, nu voor de tweede keer.
    "bier",
    "wijn",
    "sterke-drank",
    # En op 26 oktober kwam "maaltijden" erbij: verse en kant-en-klare
    # maaltijden, bowls en maaltijdsalades. Dat is precies wat hier via een
    # ingredient in de naam binnenkomt — "Edamame green curry" bij Ekoplaza.
    "maaltijden",
    # Vlees, vis en kaas/vleeswaren horen per definitie niet in een
    # groente&fruit-lijst; hier kwamen bij het testen o.a. biologische
    # hamburgers, olijven en tomatentapenade uit.
    "vlees",
    "vis",
    "kaas",
    # Snoep/koek/chips: hier zaten "Zonnatura Maiswafel chocolade" (via "mais")
    # en "Leev Linzenwafels paprika" (via "paprika"). Dit is ook de reden dat
    # "mais" wél een voorvoegsel mag blijven, anders dan "sla": "Maïskolven"
    # heeft die voorvoegselregel nodig, en de wafels vangen we hier op.
    "snoep-koek-chips",
    # Pasta en wereldkeuken: hier zaten gevulde pasta's die via een
    # ingrediëntwoord binnenkwamen ("Tortelloni ricotta spinazie"). Gemeten wat
    # dit kost: de enige andere bio-treffer in deze categorie was een
    # gembershot. Blikken tomaten en Hak-bieten zitten in
    # soepen-conserven-sauzen en blijven dus staan.
    "pasta-rijst-wereldkeuken",
    # Toegevoegd bij het opnemen van Ekoplaza (augustus 2026). Zelfde redenering
    # als vlees/vis/kaas hierboven: een bereiding met groente erin is geen
    # groente. Brood-bakkerij gaf "Bruschetta tomaat", zuivel-eieren gaf de
    # roomkefirs, vega gaf "Hummus zongedroogde tomaat". Gemeten over alle zeven
    # ketens: samen 53 treffers weg, geen enkele bij de zes winkels die er al
    # stonden.
    "brood-bakkerij",
    "zuivel-eieren",
    "vega",
    # "Siroop aardbei" van €14,35 stond op 1 september live als vers fruit: het
    # matchte op "aardbei", Ekoplaza is een volledig-bio winkel dus het label
    # volstond, en de categorie stond niet in deze lijst. Ontbijtproducten zijn
    # net als vlees en zuivel per definitie geen groente of fruit.
    "ontbijt",
}

# Nederlandse samenstellingen plakken vast (bv. "tomatenpulp", "appelmoes"), dus de
# meeste keywords mogen als voorvoegsel matchen (alleen een woordgrens vóór het
# keyword, geen grens erna). Een paar korte keywords zijn dat te riskant voor —
# "ui" zou dan ook "uitverkoop" matchen, "kool" ook "koolzuurhoudend" — die
# blijven hele-woord-only.
#
# "sla" hoort hier ook bij (augustus 2026): als voorvoegsel matchte het
# "Slavinken" en "Slagershamburgers" — allebei vlees. En het kostte niets, want
# de echte samenstellingen ("kropsla", "veldsla") eindigen op "sla" en werden
# door een voorvoegselregel toch al niet gevonden.
# Drie klassen, want Nederlands plakt zelfstandige naamwoorden aan elkaar en
# verkort daarbij de klinker. "banaan" zit niet in "bananen" (aa -> a), en
# "sla" staat niet los in "veldsla". Tot nu toe matchte elk trefwoord alleen
# aan het begin van een woord, waardoor "Bio Fairtrade bananen" (€1,49, was
# €2,19), "Jumbo Biologisch Snoeptomaten" en "Jumbo Biologisch Veldsla" niet op
# de site kwamen terwijl ze wél in de API stonden.
#
# Welk trefwoord in welke klasse hoort is gemeten tegen de hele catalogus van
# 9.165 producten, niet beredeneerd:
#
# - SUBSTRING: lang genoeg om overal in een woord te mogen staan. "tomaten"
#   pakt zo "Snoeptomaten" én "tomatenpulp"; nul valse treffers gemeten.
# - TAIL: mag een woord vóór zich hebben maar moet op een woordgrens eindigen.
#   Een kale substring-match op "sla" vindt "Vakslager" en "hagelslag" (62
#   valse treffers), met de woordgrens erachter nul.
# - WHOLE: alleen als los woord. "ui" als substring vindt "kruidnoten",
#   "quinoa" en "Grapefruits" — 615 valse treffers, nul echte winst.
_AGF_WHOLE_WORD_ONLY = {"ui", "uien"}
# "wortel" en "postelein" horen in SUBSTRING en niet hier: de staart-klasse
# eist een woordgrens ná het trefwoord, en daardoor viel "Wortelen" eraf.
_AGF_TAIL = {"sla", "kool", "peen", "bonen", "boon", "bes", "bessen",
             "pompoen"}
_AGF_SUBSTRING = {
    "tomaat", "tomaten", "komkommer", "paprika", "spinazie", "sinaasappel",
    "peren", "meloen", "selderij", "wortel", "bananen", "granaatappel",
    "postelein",
}

# Producten die een AGF-trefwoord in de naam hebben maar toch geen groente of
# fruit zijn. Nodig omdat de categorie van PrijsProfeet hier niet helpt: AH zet
# ook thee en vruchtensap onder "groente-fruit", vermoedelijk omdat het in het
# AGF-schap ligt. Zo kwamen "Groene thee citroengras" (via "citroen") en "Vers
# geperst sap appel aardbei" (via "appel") in de lijst.
#
# Gedroogd fruit en notenmixen blijven bewust wél staan: dat ís fruit.
#
# Let op de woordgrenzen. "sap" mag alleen als achtervoegsel of los woord
# matchen — als kale substring sneuvelt "sinaaSAPpel" ook, en dat is precies
# wél groente/fruit.
_NIET_AGF_PATRONEN = (
    re.compile(r"sap\b", re.IGNORECASE),          # "appelsap", "vers geperst sap"
    re.compile(r"\bthee|thee\b", re.IGNORECASE),  # "groene thee", "kruidenthee"
    # Samengestelde gerechten waar een groente in zit, in plaats van de groente
    # zelf. Deze staan in categorie soepen-conserven-sauzen, en die kan niet
    # uitgesloten worden: daar zitten Hak rode bieten, Bonduelle maïs en Heinz
    # tomatenblokjes ook in, en dat zijn wél gewoon groenten uit blik.
    re.compile(r"soep\b", re.IGNORECASE),         # "Unox Biologische pompoensoep"
    re.compile(r"saus\b|\bsauzen\b", re.IGNORECASE),  # "pastasaus", "tomatensaus"
    re.compile(r"ketchup", re.IGNORECASE),
    re.compile(r"\bpesto\b", re.IGNORECASE),
    re.compile(r"azijn\b", re.IGNORECASE),        # "appelciderazijn"
    re.compile(r"tapenade|dressing|\bfrito\b", re.IGNORECASE),
    # Achtervoegsel, niet los woord: in "gembershot" staat geen woordgrens vóór
    # "shot". Zelfde valkuil als bij "sap" in "appelsap".
    re.compile(r"shot\b", re.IGNORECASE),         # "Bio gembershot" — een drankje
    # Onderstaande kwamen bij Ekoplaza binnen, waar de categorie niet redt:
    # die keten zet quiche, chips en kaasbolletjes zélf onder "groente-fruit".
    # Elk patroon hieronder is gemeten en verwijdert daadwerkelijk iets; wat
    # niets deed ("salade", "taart", "wafel", "burger") staat er bewust niet in.
    # "salade" is er ook uit gelaten omdat een zak slamix wél verse groente is.
    re.compile(r"quiche", re.IGNORECASE),
    re.compile(r"chips\b", re.IGNORECASE),        # "Aardappelchips truffel"
    re.compile(r"dip\b", re.IGNORECASE),          # "Tomaten- basilicumdip"
    re.compile(r"hummus", re.IGNORECASE),
    re.compile(r"kefir", re.IGNORECASE),
    re.compile(r"yog(?:h)?urt", re.IGNORECASE),
    re.compile(r"olij(?:f|ven)", re.IGNORECASE),  # olijven staan al niet in de lijst
    re.compile(r"biscuit", re.IGNORECASE),
    re.compile(r"bruschetta", re.IGNORECASE),
    re.compile(r"kaas", re.IGNORECASE),           # "Goudse kaasbolletjes ui"
    # "Siroop aardbei" van €14,35 stond op 1 september een dag lang als vers
    # fruit op de site. Eerst geprobeerd met een bredere regel — alles met een
    # hoeveelheid in milliliters weren — maar gemeten bleek die precies één
    # product te raken dat we wél willen: "Bio appelmoes" (370 ml). Appelmoes is
    # één product van appels, net als de Hak-bieten die we bewust houden. Dus op
    # naam, en dat vangt beide siropen in de catalogi ongeacht hun categorie.
    re.compile(r"siroop", re.IGNORECASE),
    # "stroop" naast "siroop": dadelstroop en appelstroop kwamen binnen via de
    # trefwoorden "dadel" en "appel".
    re.compile(r"stroop", re.IGNORECASE),
    # Bonen die geen boon zijn. Nodig sinds "bonen" ook aan het eind van een
    # samenstelling mag matchen: dat haalt "sperziebonen" binnen, maar ook
    # "cacaobonen" en "koffiebonen". Kidney-, zwarte en sojabonen blijven er
    # bewust wél in: dat zijn bonen, en ze horen onder Voorraad net als de Hak
    # bio bieten die al op de site staan. Sojamelk is weer geen boon.
    # Bij Ekoplaza is de naam de enige verdediging, want daar volstaat het
    # bio-label; en Folderz levert helemaal geen categorie.
    re.compile(r"cacaobo|koffiebo|sojabo\w*\s*(?:melk|drink)", re.IGNORECASE),
    # Kool die geen kool is. "kool" mag nu ook een samenstelling afsluiten, dus
    # houtskool matcht. Zuurkool blijft er bewust wél in: dat is bewaarde
    # groente, net als de Hak bio bieten die al op de site staan.
    re.compile(r"houtskool", re.IGNORECASE),
    # Babyvoeding. De categorie alleen is niet genoeg: van de vier potjes die
    # Jan op 30 september op de site zag stonden er twee in "baby-kind", een in
    # "overig" en een — "Olvarit Bio 12+ mnd champignons prei pasta kalf", met
    # kalfsvlees erin — gewoon in "groente-fruit".
    #
    # De leeftijdsmarkering is het betrouwbaarste signaal: "6m+", "12+ mnd",
    # "6+" aan het eind. Gemeten tegen 10.099 namen raakt dat uitsluitend
    # babyvoeding, inclusief "Maispuff sterretjes framboos appel 10+ mnd" die
    # ook in groente-fruit stond.
    re.compile(r"\b\d{1,2}\s*m(?:nd)?\s*\+|\b\d{1,2}\s*\+\s*mnd\b|\b\d{1,2}\+\s*$",
               re.IGNORECASE),
    re.compile(r"\bolvarit\b|knijpfruit|knijpmix|\bbonbebe\b|\bnutrilon\b|\bhipp\b",
               re.IGNORECASE),
    # Snoep dat in "overig" belandde: Kersenlollie en Kersenkabels kwamen door
    # op "kers". Vastgeplakt, dus een woordgrens ervoor helpt niet.
    re.compile(r"lolli|kabels\b|veters\b", re.IGNORECASE),
    # Vleesvervanger, geen groente.
    re.compile(r"eiwitbrok", re.IGNORECASE),
    # Derde ronde Ekoplaza-lekken (2 september). Die keten zet honing, crackers
    # en knäckebröd onder "groente-fruit", en kombucha onder "frisdrank" — de
    # categorie zegt daar dus vrijwel niets, en dat is de reden dat deze lijst
    # blijft groeien. Gemeten over alle zeven verse catalogi: samen halen deze
    # zeven regels 11 van de 32 doorgekomen producten weg, en de 21 die
    # overblijven zijn allemaal echt groente of fruit, vers of uit blik.
    re.compile(r"honing", re.IGNORECASE),         # "Spaanse sinaasappelhoning"
    re.compile(r"cracker", re.IGNORECASE),        # "Groentecracker rode biet"
    re.compile(r"kn[aä]ckebr|knekkebr", re.IGNORECASE),
    re.compile(r"kombucha", re.IGNORECASE),
    re.compile(r"\breep\b", re.IGNORECASE),       # "Zonnatura Reep noten appel"
    re.compile(r"pittenpasta|notenpasta", re.IGNORECASE),
    # Let op de \w+ ervoor. Vastgeplakt is het een snack ("Bonensticks"), los is
    # het een vorm van de groente zelf ("Hak Rode Bieten Sticks"). Een kaal
    # \bsticks\b zou dat tweede product ten onrechte weggooien.
    re.compile(r"\w+sticks\b", re.IGNORECASE),
)

def _agf_klasse(k):
    if k in _AGF_WHOLE_WORD_ONLY:
        return "whole"
    if k in _AGF_TAIL:
        return "tail"
    if k in _AGF_SUBSTRING:
        return "substring"
    return "prefix"


_agf_groepen = {"whole": [], "tail": [], "substring": [], "prefix": []}
for _k in AGF_KEYWORDS:
    _agf_groepen[_agf_klasse(_k)].append(_k)


def _agf_deel(sleutels, voor, na):
    if not sleutels:
        return None
    return voor + r"(?:" + "|".join(re.escape(k) for k in sleutels) + r")" + na


AGF_PATTERN = re.compile(
    "|".join(
        deel for deel in (
            # los woord: \bui\b
            _agf_deel(_agf_groepen["whole"], r"\b", r"\b"),
            # eind van een samenstelling: veldsla, spitskool, sperziebonen
            _agf_deel(_agf_groepen["tail"], r"(?:\b|\w)", r"\b"),
            # overal in het woord: Snoeptomaten, tomatenpulp
            _agf_deel(_agf_groepen["substring"], r"", r""),
            # begin van een woord: appel -> appels, appelmoes
            _agf_deel(_agf_groepen["prefix"], r"\b", r""),
        ) if deel
    ),
    re.IGNORECASE,
)

# Welke winkels meedoen: store_label -> (prijsprofeet_retailer_slug,
# folderz_winkel_slug of None om Folderz voor die winkel over te slaan).
#
# Folderz staat alleen aan voor Lidl. Bij AH en Jumbo leverde de volledige
# paginering vrijwel nooit iets op dat PrijsProfeet niet al had — puur tijd
# kosten zonder toegevoegde waarde. Hertest augustus 2026 bevestigt dat: 2040
# AH-producten over 60 pagina's gaven 7 bio-treffers, allemaal wijn, thee en
# crackers.
#
# Bij Lidl was de redenering dat Folderz een structurele blinde vlek vult: daar
# heeft PrijsProfeet maar ~200 producten en zou vrijwel al het verse
# groente/fruit uit Folderz komen. Nagemeten op 2 september 2026 klopt dat niet
# meer. PrijsProfeet leest dezelfde Lidl-folders (folder_id "lidl_2026-09-02",
# vier folders naast elkaar) en had er 3 van de 4, waaronder de bananen die
# Folderz óók had. Folderz droeg er precies één bij die PrijsProfeet niet had:
# "Alesto Bio Mango", gedroogd fruit uit hun snacklijn. Andersom had
# PrijsProfeet "Bio appelmoes" die Folderz niet had.
#
# Kosten van die ene: 35 pagina's per dag op andermans site, zonder gevraagde
# toestemming. Zie het werkplan — dit staat open als beslissing.
#
# PrijsProfeet ontsluit 10 ketens; nog niet in gebruik: DekaMarkt, Hoogvliet,
# Vomar.
#
# Ekoplaza stond eerder uit omdat hun items geen echte acties waren (actieprijs
# gelijk aan de normale prijs, valid_from uit 2024). Hertest augustus 2026: die
# oude records staan er nog steeds, maar er staan nu wél lopende acties naast
# met een valid_from van deze week. Daarom weer aan, met twee nieuwe filters die
# hiervoor nodig waren — zie de naampatronen en de kortingscheck. Zonder die
# twee leverde Ekoplaza 23 items op waarvan 21 quiche, chips, kefir en olijven;
# mét die twee blijven de 2 over die er horen.
AANBIEDINGEN_STORES = {
    "AH": ("albert_heijn", None),
    "Jumbo": ("jumbo", None),
    # Folderz staat uit sinds 2 september 2026. Zie de toelichting hieronder:
    # PrijsProfeet leest dezelfde Lidl-folders en had er 3 van de 4, waaronder
    # de bananen die de reden waren om Folderz erbij te houden. Folderz droeg
    # er één bij: gedroogd fruit uit Lidl's snacklijn. Dat is geen 35 pagina's
    # per dag op andermans site waard. De code blijft staan: één slug terug op
    # "lidl" en het werkt weer.
    "Lidl": ("lidl", None),
    "Aldi": ("aldi", None),
    "Dirk": ("dirk", None),
    "Plus": ("plus", None),
    # Terug sinds 29 oktober 2026, nu op retailer_category in plaats van op de
    # productnaam. Zie WINKELSCHAP_AGF hieronder: dat veld is wat er in
    # september ontbrak.
    "Ekoplaza": ("ekoplaza", None),
    # Erbij op 3 november 2026, op aanwijzing van controleer_kandidaten(). Beide
    # stonden maandenlang op nul en sprongen binnen een week omhoog: Poiesz van
    # 1 naar 7, DekaMarkt van 0 naar 2. Het zijn allebei Superunie-ketens, en
    # wat er doorkomt is dan ook de Bio+ lijn — dezelfde huismerkproducten als
    # de Bio+ oesterzwammen die al via Dirk op de lijst stonden.
    #
    # Ze zijn regionaal: Poiesz in Friesland, Groningen en Drenthe, DekaMarkt in
    # Noord-Holland. Dat is een redactionele keuze geweest, geen technische —
    # een lezer buiten die provincies heeft er niets aan. Het alternatief was ze
    # weglaten en daarmee negen echte aanbiedingen per dag niet tonen.
    "Poiesz": ("poiesz", None),
    "DekaMarkt": ("dekamarkt", None),
    # Erbij op 17 november 2026, weer op aanwijzing van de wachter. Vomar stond
    # sinds de meting van 31 augustus op nul dieet-labels; nu levert hij Bio+
    # bietjes en biologische appels. Derde Superunie-keten op rij, en het is
    # steeds dezelfde huismerklijn die binnenkomt.
    #
    # Vomar vult retailer_category niet (0 van 179 acties), net als Aldi. Daar
    # doet het naamfilter dus het werk; de schapregel is hier niet van
    # toepassing.
    "Vomar": ("vomar", None),
}

# Winkels waar we niet de productnaam maar het schap van de winkel zelf geloven.
#
# Ekoplaza lag er in september uit omdat zijn unified_category niets zei: quiche,
# crackers en knackebrod stonden er onder "groente-fruit". Het filter moest dus
# uit de naam opmaken wat groente was, en dat vroeg elke ronde een nieuw
# naampatroon. Vier producten per dag was dat onderhoud niet waard.
#
# Het veld dat dat oplost stond al die tijd in hetzelfde record:
# retailer_category, de indeling van de winkel zelf. Gemeten op 29 oktober 2026
# over de hele Ekoplaza-catalogus (468 acties):
#
#   AGF                        9 producten, alle negen echt groente of fruit
#   VLEES, VLEESWAREN EN VIS   de twee kant-en-klaarmaaltijden die het
#                              naamfilter wel doorliet ("Taco beans", "Edamame
#                              green curry")
#
# Het schap is dus niet alleen schoner dan de naam, het is ook ruimer: Aubergine,
# Paddenstoelenmix, Butternut pompoenblokjes en Soepgroenten horen er wel bij
# maar dragen geen trefwoord uit _AGF_SUBSTRING. Zeven treffers met twee fouten
# worden zo negen treffers zonder.
#
# Alleen voor winkels die dit veld betrouwbaar vullen. Aldi vult het nergens
# (0 van 460), dus daar zou deze regel alles weggooien; de andere vijf hebben het
# wel maar hebben de naamregel niet nodig, want daar doet unified_category zijn
# werk al.
WINKELSCHAP_AGF = {
    "ekoplaza": {"AGF"},
}

# Winkels waar het hele assortiment biologisch is. Daar volstaat het
# dietary_tags-label, want hun productnamen zeggen vaak niet "bio" — bij een
# 100%-bio winkel is dat immers geen onderscheid. Bij alle andere winkels eisen
# we het label én het woord in de naam, omdat het label alleen niet betrouwbaar
# genoeg bleek (zie _als_bio_agf_actie). Sinds Ekoplaza meedoet is dit geen
# lege voorbereiding meer: van hun 23 bio-AGF-treffers had er nul "bio" in de
# naam staan. Zonder deze uitzondering zou de keten dus niets opleveren.
VOLLEDIG_BIO_WINKELS = {"ekoplaza"}

# Ketens die PrijsProfeet wél ontsluit maar die hier niet meedoen, omdat ze
# geen biologische producten in hun data hebben. Gemeten op 31 augustus 2026:
#
#   Hoogvliet   473 producten, 40 met een dieet-label (allemaal "vegetarisch"),
#               nul met een bio-label en nul met "bio" in de naam.
#   DekaMarkt  1118 producten, 2 met een bio-label, geen daarvan groente/fruit.
#   Vomar       167 producten, geen enkel dieet-label.
#
# Bij Hoogvliet is dat dus geen toevallig magere week: de labels wórden gezet,
# alleen nooit "bio". Maar dat kan veranderen zonder dat iemand het meldt, en
# elk kwartaal handmatig opnieuw uitzoeken is zonde. Daarom controleert
# controleer_kandidaten() ze elke ronde en zegt het als er iets verschijnt.
# Tussen 7 en 20 oktober 2026 ging PrijsProfeet van tien naar twintig ketens.
# Gemeten op 29 oktober levert alleen Poiesz iets op (een biologische appel);
# bij de andere negen draagt geen enkele actie een bio-label. Dat kan veranderen
# zonder dat iemand het meldt, en daar is deze wachter voor.
KANDIDAAT_WINKELS = {
    # Ekoplaza deed van 1 tot 2 september mee en is er weer uit. Niet omdat de
    # keten niets levert — vier echte producten per dag — maar omdat hun
    # unified_category niets zegt: honing, crackers, knäckebröd en quiche staan
    # daar onder "groente-fruit" en kombucha onder "frisdrank". In drie rondes
    # kwamen er 21 quiche/chips, 1 siroop en 6 snacks door, en elke ronde vroeg
    # nieuwe naampatronen. Vier producten per dag is dat onderhoud niet waard.
    # Blijft als kandidaat staan, dus de wachter meldt het als hun data verbetert.
    # Zie het werkplan: een andere ingang voor Ekoplaza (Folderz of een eigen
    # bron) staat op de lange baan.
    #
    # Nagekomen bericht, 29 oktober 2026: die andere ingang bleek niet nodig. Het
    # veld retailer_category stond er al en doet wat de naampatronen moesten
    # doen; Ekoplaza staat sindsdien in AANBIEDINGEN_STORES.
    "Hoogvliet": "hoogvliet",
    # Poiesz en DekaMarkt stonden hier tot 3 november 2026. Op 29 oktober had
    # Poiesz één appel en DekaMarkt niets; vijf dagen later zeven en twee. Dat
    # is precies waar deze lijst voor bedoeld is — ketens waarvan de data kan
    # veranderen zonder dat iemand het meldt — en het is de eerste keer dat de
    # wachter een winkel heeft opgeleverd.
    "Coop": "coop",
    "Gewoon Coop": "gewoon_coop",
    "MCD": "mcd",
    "Boon's Markt": "boons_markt",
    "Boni": "boni",
    "SPAR": "spar",
    "Nettorama": "nettorama",
    "Dagwinkel": "dagwinkel",
    "Amazing Oriental": "amazing_oriental",
}

PRIJSPROFEET_PRODUCTS_URL = "https://www.prijsprofeet.nl/api/v1/products"
PRIJSPROFEET_PAGE_SIZE = 100  # harde grens van de API; 200 en 500 geven 0 resultaten
# Veiligheidsgrens tegen een API die blijft doorpagineren. AH is de grootste:
# 28 pagina's op 2 september, 51 op 4 september toen de acties van de week erna
# als "upcoming" verschenen. Raakt een winkel deze grens, dan krijgt hij status
# "onvolledig" en zegt de pagina dat er acties kunnen missen — zie de else-tak
# bij de paginering.
PRIJSPROFEET_MAX_PAGES = 90
# Zonder API-key geldt 30 requests/min op de bulk-endpoints, en dan per IP. 2,5s
# pauze houdt ons op ~24/min, dus met marge — maar niet genoeg marge: over één
# week kregen 18 van 175 verzoeken alsnog een 429, allemaal op het doorpagineren.
#
# Met een gratis key telt de limiet op de key in plaats van het IP en gaat hij
# naar 150/min. 0,5s pauze is dan ~120/min, weer met marge, en de hele ronde gaat
# van ruim vijf minuten naar ongeveer één. De key komt uit de add-on-opties; is
# hij er niet, dan valt alles terug op het trage tempo en werkt het gewoon.
PRIJSPROFEET_PAGE_PAUZE = 2.5
PRIJSPROFEET_PAGE_PAUZE_KEY = 0.5
# Hoe vaak we een snelheidsgrens op dezelfde pagina accepteren voordat we die
# winkel opgeven. Zonder deze grens kon de lus oneindig doordraaien.
PRIJSPROFEET_MAX_429 = 3
# Idem voor een timeout of een 5xx op dezelfde pagina. Twee herpogingen, want
# het gaat om haperingen die vanzelf overgaan; houdt het aan, dan is het een
# storing en krijgt de winkel de status "onvolledig" zoals voorheen.
PRIJSPROFEET_MAX_HERPOGINGEN = 2
FOLDERZ_MAX_PAGES = 120  # veiligheidsgrens; Lidl had er ~34-36 tijdens het bouwen
MAX_ITEMS_PER_STORE = 15  # cap na dedup, grootste korting eerst — houdt winkels in verhouding

OUTPUT_PATH = Path(__file__).parent / "www" / "data" / "bio_prices.json"
HISTORY_PATH = Path(__file__).parent / "www" / "data" / "geschiedenis.json"
# Hoeveel aanbiedingen elke winkel op een dag had. De prijsreeks bewaart alleen
# prijswijzigingen, dus daaruit valt dit niet af te leiden. Deze telling is de
# bron onder /cijfers/. Blijft op de Pi: het zijn aantallen en geen prijzen,
# maar er is geen reden om ook dit publiek te zetten.
DAGTELLINGEN_PATH = Path(__file__).parent / "www" / "data" / "dagtellingen.json"
CIJFERS_SJABLOON = Path(__file__).parent / "www" / "cijfers-sjabloon.html"
CIJFERS_OUTPUT = Path(__file__).parent / "www" / "cijfers" / "index.html"
# 30 prijs*wijzigingen* per product, niet 30 fetches — zie
# enrich_and_record_history(). Bij een actie die per week wisselt is dat jaren.
HISTORY_MAX_PER_PRODUCT = 30

# De prijsgeschiedenis is het enige in dit project dat niet opnieuw op te halen
# is. De code staat in git, de aanbiedingen komen van de API, maar deze reeks
# bestaat maar één keer — hij groeit elke dag met wat we die dag zagen.
#
# Hij leeft in /share (blijft staan, ook als de add-on verwijderd wordt), maar
# /share zit níét in de nachtelijke Home Assistant-back-up: daar staat bij
# folders alleen "ssl". De eigen /data van de add-on zit er wél in, als
# local_bio_bord.tar.gz. Daarom na elke geslaagde ronde een kopie daarheen, plus
# een handvol gedateerde kopieën — die vangen het geval waarin het bestand
# vandaag stuk is geschreven en dat pas over een week opvalt.
#
# Let op wat dit NIET oplost: alles staat nog op dezelfde SD-kaart. Tegen een
# stukke kaart helpt alleen een kopie buiten de Pi.
ADDON_DATA_DIR = Path("/data")
HISTORY_BACKUPS = 7
WWW_DIR = Path(__file__).parent / "www"
# Alleen de data pushen, niet de website-bestanden. Die stonden hier eerst ook
# in (index.html, manifest.json, icon.png, sw.js), en dat heeft in augustus 2026
# drie keer het ontwerp overschreven: een wijziging die naar GitHub was gepusht
# maar nog niet naar de Pi, werd de volgende ochtend teruggedraaid door de kopie
# die de Pi nog had. De data is het enige dat hier daadwerkelijk verandert.
#
# Gevolg: website-wijzigingen zijn nu puur een git-push. Wil je ze ook op de
# lokale pagina (http://<pi-ip>:8099) zien, kopieer ze dan alsnog naar
# /local_apps/bio_bord/www/ en draai een rebuild — maar vergeten kan de publieke
# site niet meer stukmaken.
# feed.xml kwam er in december 2026 bij; zie schrijf_feed().
GITHUB_PUBLISH_FILES = ["index.html", "data/bio_prices.json", "cijfers/index.html", "feed.xml"]

# index.html wordt gegenereerd uit template.html, en template.html wordt door dit
# script nooit aangeraakt. Die scheiding is er met een reden: eerder was
# index.html tegelijk handwerk én machinewerk, en toen overschreef de Pi drie
# keer een ontwerpwijziging die alleen naar GitHub was gepusht. Nu is er per
# bestand precies één eigenaar.
TEMPLATE_PATH = Path(__file__).parent / "www" / "template.html"
HTML_OUTPUT_PATH = Path(__file__).parent / "www" / "index.html"
CIJFERS_START = "<!--CIJFERS-->"
CIJFERS_EINDE = "<!--/CIJFERS-->"
JSONLD_START = "<!--JSONLD-->"
JSONLD_EINDE = "<!--/JSONLD-->"
DATUM_START = "<!--DATUM-->"
DATUM_EINDE = "<!--/DATUM-->"
PRODUCTEN_START = "<!--PRODUCTEN-->"
PRODUCTEN_EINDE = "<!--/PRODUCTEN-->"


# ---------------------------------------------------------------------------
# Feature 1: bio-aanbiedingen per winkel (PrijsProfeet-API + Folderz.nl)
# ---------------------------------------------------------------------------

# Welke van twee gelijke producten je houdt
# ---------------------------------------------------------------------------
# Het dedupliceren hield de eerste die langskwam. Dat was goed genoeg toen het
# alleen ging om hetzelfde product uit twee bronnen met dezelfde prijs — zie
# _naamsleutel over de kastanjechampignons uit PrijsProfeet en Folderz. Maar
# "de eerste" is geen keuze, en bij twee verschillende prijzen onder dezelfde
# naam kon de duurste winnen.
#
# Een voorwaarde weegt zwaarder dan het bedrag. EUR 1,67 bij drie stuks is
# lager dan een losse EUR 1,99, maar een bezoeker die er één koopt betaalt dat
# bedrag niet. Dus eerst zonder voorwaarde, dan pas op prijs.
def _hou_de_beste(items):
    """Houdt per genormaliseerde naam de aanbieding waar een bezoeker het meest
    aan heeft: liefst zonder voorwaarde, en dan de laagste prijs."""
    def rang(item):
        heeft_voorwaarde = bool(item.get("vanaf") or item.get("voorwaarde"))
        return (heeft_voorwaarde, item.get("actieprijs", float("inf")))

    beste = {}
    for item in items:
        sleutel = _naamsleutel(item["naam"])
        huidige = beste.get(sleutel)
        if huidige is None or rang(item) < rang(huidige):
            beste[sleutel] = item
    return list(beste.values())


def fetch_aanbiedingen(store_label, retailer_slug, folderz_slug):
    """Combineert twee bronnen voor de bio-aanbiedingen van één winkel:
    - PrijsProfeet-API: schoon, gratis, sleutelloos JSON.
    - Folderz.nl: trager (scraping, pagineert door alle lopende acties),
      maar vult structurele gaten van PrijsProfeet op. Alleen ingeschakeld
      voor winkels waar dat nodig bleek (folderz_slug niet None) — zie
      AANBIEDINGEN_STORES hierboven.
    Resultaten van beide worden samengevoegd en op (genormaliseerde) naam
    gededupliceerd, zodat een product dat in beide bronnen voorkomt maar
    één keer getoond wordt.

    Geeft (items, status) terug. De status is "ok", "onvolledig" of "mislukt"
    en reist mee tot in de HTML, zodat een storing er op de pagina niet uitziet
    als een week zonder aanbiedingen."""
    resultaten, status = fetch_aanbiedingen_prijsprofeet(store_label, retailer_slug)
    if folderz_slug:
        # Folderz is een aanvulling; als die faalt blijft de winkel bruikbaar.
        # De status wordt er dus niet slechter van dan "onvolledig".
        aanvulling = fetch_aanbiedingen_folderz(store_label, folderz_slug)
        resultaten += aanvulling
        if aanvulling and status == "mislukt":
            status = "onvolledig"

    gededupliceerd = _hou_de_beste(resultaten)

    # Cap per winkel, grootste korting eerst — anders kan een winkel met een
    # grote catalogus (AH en Plus hebben er elk ~2300) de pagina domineren
    # t.o.v. de andere winkels.
    def _korting(item):
        if item.get("normale_prijs"):
            return item["normale_prijs"] - item["actieprijs"]
        return 0
    gededupliceerd.sort(key=_korting, reverse=True)
    gededupliceerd = gededupliceerd[:MAX_ITEMS_PER_STORE]

    log.info(f"{store_label} aanbiedingen totaal: {len(gededupliceerd)} bio AGF-acties (na dedupliceren)")
    return gededupliceerd, status


# Patronen die verraden dat een actieprijs pas geldt bij méér dan één stuk.
# Zonder dit tonen we een halveprijs-actie als gewone stuksprijs: "AH Biologisch
# Blauwe bessen" stond op 2,19 van 4,39, maar de voorwaarde was "4 STAPELEN TOT
# 50%" — één bakje kost dus meer. De velden multi_buy_quantity/multi_buy_price
# van de API zijn bij die actie leeg, dus de voorwaarde staat alléén in de vrije
# tekst van promotional_keywords; daarom kijken we daar zelf naar.
#
# Het moet een aantal-patroon zijn, niet los een cijfer plus een trefwoord: het
# label "voor 1,00" is gewoon een prijs ("nu voor 1,00") en géén voorwaarde,
# terwijl "2 VOOR 2.99" dat wél is. Daar zit een cijfer vóór het woord.
_VOORWAARDE_PATRONEN = (
    re.compile(r"\b\d+\s*x?\s*voor\b", re.IGNORECASE),   # "2 voor 2.99"
    re.compile(r"\b\d+\s*\+\s*\d+", re.IGNORECASE),      # "5 + 1 gratis"
    re.compile(r"\b\d+\s*stapel", re.IGNORECASE),        # "4 stapelen tot 50%"
    re.compile(r"\b\d+\s*e?\s*halve\b", re.IGNORECASE),  # "2e halve prijs"
    re.compile(r"\b\d+\s*hal(?:en|f)\b", re.IGNORECASE), # "3 halen 2 betalen"
)


def _actievoorwaarde(item):
    """Geeft een korte, leesbare voorwaarde terug ("5 + 1 gratis") als de
    actieprijs pas bij meerdere stuks geldt, of None als er niets aan de hand is.
    Zuivere labels als "Actie", "OP=OP" of "20% korting" tellen niet als
    voorwaarde: die zeggen niets over een minimum-aantal."""
    aantal = item.get("multi_buy_quantity")
    prijs = item.get("multi_buy_price")
    if isinstance(aantal, int) and aantal > 1 and isinstance(prijs, (int, float)):
        return f"{aantal} voor {_euro(prijs)}"

    for label in item.get("promotional_keywords") or []:
        if not isinstance(label, str):
            continue
        if any(p.search(label) for p in _VOORWAARDE_PATRONEN):
            return label.strip()
    return None


# Signalen dat een product niet vers is maar uit blik, pot, zak of vriezer komt.
# "Voorraad" dekt die vier bewust samen: zo koopt iemand het ook — vers voor deze
# week, voorraad als het goedkoop is.
_VOORRAAD_PATRONEN = (
    re.compile(r"gedroogd|\bgedr\.", re.IGNORECASE),
    re.compile(r"\bblik\b|\bpot\b|\bglas\b", re.IGNORECASE),
    re.compile(r"diepvries|ingevroren|\bbevroren\b", re.IGNORECASE),
    re.compile(r"zoetzuur|\bconserven\b", re.IGNORECASE),
    re.compile(r"gekookt|voorgekookt", re.IGNORECASE),
    # Gepubliceerd als "vers" terwijl het bewaarde of gedroogde waar is: alle
    # zuurkool (AH, en vijf soorten bij Poiesz), "Bio appelmoes", "Smaakt
    # Dadels", "Mangoreepjes", "Pruimen zonder pit" en "Gojibessen".
    re.compile(r"zuurkool", re.IGNORECASE),
    re.compile(r"moes", re.IGNORECASE),
    re.compile(r"dadel", re.IGNORECASE),
    re.compile(r"reepjes", re.IGNORECASE),
    re.compile(r"zonder pit", re.IGNORECASE),
    re.compile(r"goji", re.IGNORECASE),
)
# Categorieën van PrijsProfeet die de indeling kunnen bepalen als de naam niets
# verraadt. Folderz levert geen categorie, dus daar blijft het bij de naam.
_VOORRAAD_CATEGORIEEN = {"soepen-conserven-sauzen", "diepvries"}

def _soort(naam, categorie=None):
    """Bepaalt of een product bij "Vers" of bij "Voorraad" hoort.

    De naam gaat voor op de categorie: "AH Biologisch Rode bieten gekookt" staat
    bij de bron in groente-fruit, maar is voorgekookt en dus voorraad. Zegt de
    naam niets en is er geen categorie (alle Folderz-items), dan wordt het vers —
    dat is daar vrijwel altijd juist, want de verse Lidl-producten komen uit die
    bron."""
    for patroon in _VOORRAAD_PATRONEN:
        if patroon.search(naam):
            return "voorraad"
    if categorie in _VOORRAAD_CATEGORIEEN:
        return "voorraad"
    # Hier stond nog een controle op _VERS_CATEGORIEEN. Die deed niets: beide
    # takken gaven "vers", net als de terugval eronder. Weg, zodat het hier
    # leest zoals het werkt — alles wat geen voorraadsignaal draagt is vers.
    return "vers"


def _vanaf_aantal(voorwaarde):
    """Haalt het minimum-aantal uit een voorwaarde-label, of None.

    Nodig omdat de API per product maar één prijs levert: de beste. Bij "AH
    Biologisch Witte druiven pitloos" is dat €1,75 van €3,49, met als label
    "2 STAPELEN TOT 50%" — terwijl één doos in de winkel al 25% korting had. Die
    tussentrap zit niet in de data (multi_buy_quantity en promotion zijn leeg),
    dus we kunnen hem niet tonen. Wat we wél kunnen: het aantal naast de prijs
    zetten, zodat die prijs niet als losse stuksprijs gelezen wordt.

    Meestal is het eerste getal in het label dat aantal: "2 STAPELEN",
    "2 VOOR 2.99", "2e halve prijs".

    Behalve bij "X+Y gratis". Daar is het benodigde aantal de SOM, niet het
    eerste getal: bij "1+1 gratis" neem je twee mee en betaal je er één. Dat
    ging fout — het eerste getal was 1, dat viel onder de ondergrens van 2, en
    dus kwam er geen aantal uit. Gevolg: zeven Hak-producten stonden op de site
    met een prijs die pas bij twee stuks geldt en niets erbij. Precies de klacht
    over de witte druiven, in een andere vorm. Gemeten in de live data: €1,50
    tegen een normale prijs van €2,99, dus de bron rekent inderdaad met twee."""
    plus = re.search(r"\b(\d+)\s*\+\s*(\d+)\b", voorwaarde)
    if plus:
        aantal = int(plus.group(1)) + int(plus.group(2))
    else:
        match = re.search(r"\b(\d+)", voorwaarde)
        if not match:
            return None
        aantal = int(match.group(1))
    return aantal if 2 <= aantal <= 12 else None


def _euro(bedrag, entity=False):
    """Nederlandse notatie: 1,75 en niet 1.75. Python's opmaak geeft altijd een
    punt, ongeacht de locale-instelling van de machine, dus dat moet hier.
    De template doet hetzelfde in JavaScript; deze twee horen gelijk te blijven,
    anders leest een bezoeker met JavaScript iets anders dan een crawler."""
    tekst = f"{bedrag:.2f}".replace(".", ",")
    return f"&euro;{tekst}" if entity else f"€{tekst}"


def _als_bio_agf_actie(item):
    """Beoordeelt één PrijsProfeet-record en geeft het terug in ons eigen
    formaat, of None als het niet door de filters komt. Vijf checks:

    1. AGF-trefwoord in de naam (AGF_PATTERN);
    2. categorie niet in EXCLUDED_CATEGORIES — weert koffie, wijn, vlees en
       babyvoeding die toevallig een AGF-woord in de naam hebben;
    3. bio volgens het dietary_tags-label ÉN volgens de naam. Eerder volstond
       één van de twee, met als redenering dat het label betrouwbaarder is dan
       de naam. Dat bleek fout: PrijsProfeet tagt een reeks Jumbo-huismerk-
       producten als "bio" die dat niet zijn, waaronder "Jumbo's Pastasaus
       Tomaat Spekjes". Veertien niet-biologische pasta's en pastasauzen stonden
       daardoor live op een site over biologische groente en fruit. Beide eisen
       haalt precies die veertien eruit en laat alle echte bio-producten staan
       (gemeten tegen de volledige catalogus van alle zes winkels). Bij winkels
       in VOLLEDIG_BIO_WINKELS volstaat het label, want daar zegt geen enkele
       productnaam "bio";
    4. promotion_status niet 'upcoming' of 'historical' — de API levert ook
       nog-niet-geldige en verlopen acties (Aldi's bio-items stonden bij het
       testen allebei op 'upcoming'). Ontbreekt het veld helemaal, dan laten we
       het item door: liever dat dan een lege pagina als de API van vorm
       verandert;
    5. de actieprijs moet lager zijn dan de normale prijs, als die bekend is.
       Anders staat er een gewone schapprijs tussen de aanbiedingen."""
    naam = item.get("name") or ""
    if not naam:
        return None
    schap = WINKELSCHAP_AGF.get((item.get("retailer") or "").lower())
    if schap is None:
        if not _is_agf(naam):
            return None
    else:
        # Bij deze winkels vervangt het schap de trefwoorden — maar niet de
        # tegencheck: zet Ekoplaza morgen een jus d'orange op het AGF-schap, dan
        # houdt _NIET_AGF_PATRONEN hem alsnog tegen.
        if (item.get("retailer_category") or "").strip().upper() not in schap:
            return None
        if any(p.search(naam) for p in _NIET_AGF_PATRONEN):
            return None
    if item.get("unified_category") in EXCLUDED_CATEGORIES:
        return None
    tags = item.get("dietary_tags") or []
    label_zegt_bio = "bio" in tags
    naam_zegt_bio = bool(BIO_PATTERN.search(naam))
    if (item.get("retailer") or "").lower() in VOLLEDIG_BIO_WINKELS:
        # Daar is het label genoeg; zie de toelichting bij die set.
        if not label_zegt_bio:
            return None
    elif not (label_zegt_bio and naam_zegt_bio):
        return None
    status = item.get("promotion_status")
    if status is not None and status != "active":
        return None
    actieprijs = item.get("price")
    if not isinstance(actieprijs, (int, float)) or actieprijs <= 0:
        return None
    normale_prijs = item.get("original_price")

    # Een prijs die alleen met de klantenkaart geldt is wél de aanbieding, maar
    # niet de prijs die aan de kassa staat zonder die kaart. Jan zag op
    # 23 november "BIO Bio courgette" voor EUR 0,99 op de pagina staan en kon
    # hem niet in de folder vinden — terecht: EUR 0,99 was de schapprijs, en de
    # actie was EUR 0,39 met Lidl Plus. Wij publiceerden dus de gewone prijs
    # alsof het de aanbieding was.
    #
    # Nu is de klantenkaartprijs de actieprijs, met de gewone prijs ernaast en
    # de kaart als voorwaarde — net als bij "vanaf 2 stuks". Gemeten over 165
    # Lidl-acties: 68 dragen zo'n prijs, elk lager dan zijn eigen schapprijs,
    # dus het veld is betrouwbaar.
    kaartprijs = item.get("loyalty_price")
    kaartvoorwaarde = None
    if (isinstance(kaartprijs, (int, float)) and 0 < kaartprijs < actieprijs):
        programma = item.get("loyalty_program")
        kaartvoorwaarde = (f"met {programma}" if isinstance(programma, str) and programma
                           else "met de klantenkaart")
        normale_prijs = actieprijs
        actieprijs = kaartprijs

    # Geen korting is geen aanbieding. De API levert ook gewone schapprijzen met
    # promotion_status "active"; bij Ekoplaza stond zo "Gemengde sla" op EUR 2,59
    # van EUR 2,59.
    if isinstance(normale_prijs, (int, float)) and actieprijs >= normale_prijs:
        return None
    if normale_prijs is None and kaartvoorwaarde is None:
        # Zonder normale prijs valt er niets te vergelijken, dus dan moet de API
        # zelf zeggen dat er korting is. Dit gat liet die courgette door: het
        # oude commentaar hier zei dat de test bij een ontbrekende normale prijs
        # werd overgeslagen omdat Folderz die nooit leverde — maar Folderz staat
        # sinds september uit, en PrijsProfeet vult wél een kortingspercentage.
        korting = item.get("discount_percentage")
        bespaard = item.get("savings_percentage")
        if not any(isinstance(x, (int, float)) and x > 0 for x in (korting, bespaard)):
            return None

    actie = {
        "naam": naam,
        "actieprijs": float(actieprijs),
        "normale_prijs": normale_prijs,
        "soort": _soort(naam, item.get("unified_category")),
    }
    if kaartvoorwaarde:
        # Expliciet, en niet af te leiden uit de voorwaardetekst: de
        # prijsgeschiedenis moet een kaartprijs van een gewone prijs kunnen
        # onderscheiden, net als een stapelprijs van een stuksprijs.
        actie["kaart"] = True
    voorwaarde = _actievoorwaarde(item) or kaartvoorwaarde
    if voorwaarde:
        actie["voorwaarde"] = voorwaarde
        vanaf = _vanaf_aantal(voorwaarde)
        if vanaf:
            actie["vanaf"] = vanaf
    return actie


def fetch_aanbiedingen_prijsprofeet(store_label, retailer_slug):
    """Haalt de volledige actiecatalogus van één winkel op via de publieke
    PrijsProfeet-API (prijsprofeet.nl/api) — gratis en sleutelloos, met
    producten al getagd op dietary_tags (o.a. "bio") en op categorie.
    Bronvermelding conform hun gebruiksvoorwaarden staat in index.html.

    We pagineren door /products en filteren zelf, in plaats van /search met
    zoektermen te bevragen. Zoeken vereist namelijk dat je het juiste woord
    raadt: "Jumbo Biologisch Voorgekookte Maïskolven" kwam bij geen enkele
    zoekterm terug, maar staat wel in de bulk-lijst. Bij Jumbo gaf bulk 39
    bio-getagde items tegen 11 via zoeken.

    Let op: PrijsProfeet bevat alleen lopende acties, geen volledige
    prijscatalogus — er is dus geen doorlopende "normale prijs" beschikbaar
    voor producten die deze week niet in de actie staan (zie README)."""
    import requests

    headers = dict(_prijsprofeet_headers())
    pauze = PRIJSPROFEET_PAGE_PAUZE_KEY if _prijsprofeet_key() else PRIJSPROFEET_PAGE_PAUZE
    resultaten = []
    pagina = 1
    pogingen_429 = 0
    pogingen_fout = 0
    onvolledig = False
    stukgelopen = False
    leeg_bij_start = False
    try:
        while pagina <= PRIJSPROFEET_MAX_PAGES:
            # Eén hapering kostte de rest van de winkel. Een 429 werd al
            # opnieuw geprobeerd, maar een timeout of een 5xx sprong meteen naar
            # de except hieronder, en dan stopte de paginering met wat er tot
            # dan toe was — bij AH zijn dat zo zestien pagina's. Netwerkfouten
            # zijn meestal van voorbijgaande aard, dus twee herpogingen met een
            # pauze ertussen voordat we het opgeven.
            try:
                resp = requests.get(
                    PRIJSPROFEET_PRODUCTS_URL,
                    headers=headers,
                    timeout=20,
                    params={
                        "retailer": retailer_slug,
                        "page": pagina,
                        "page_size": PRIJSPROFEET_PAGE_SIZE,
                    },
                )
            except requests.RequestException as e:
                pogingen_fout += 1
                if pogingen_fout > PRIJSPROFEET_MAX_HERPOGINGEN:
                    raise
                log.info(f"{store_label}: pagina {pagina} gaf een netwerkfout "
                         f"({type(e).__name__}), poging {pogingen_fout} van "
                         f"{PRIJSPROFEET_MAX_HERPOGINGEN}")
                time.sleep(pauze * 3)
                continue
            if 500 <= resp.status_code < 600:
                pogingen_fout += 1
                if pogingen_fout > PRIJSPROFEET_MAX_HERPOGINGEN:
                    resp.raise_for_status()
                log.info(f"{store_label}: pagina {pagina} gaf {resp.status_code}, "
                         f"poging {pogingen_fout} van {PRIJSPROFEET_MAX_HERPOGINGEN}")
                time.sleep(pauze * 3)
                continue
            # Een 429 is geen storing maar een snelheidsgrens, en die verdient
            # een adempauze in plaats van het opgeven van de hele winkel. Dat
            # deed dit blok eerder wél: raise_for_status() sprong naar de except
            # eronder, en dan stopte de paginering. Bij AH betekende dat pagina
            # 12 tot en met 28 stilzwijgend weg, met een logregel die er normaal
            # uitzag. PrijsProfeet mailde ons dat 18 van 175 verzoeken in een
            # week een 429 kregen, allemaal op deze paginering.
            if resp.status_code == 429:
                # Zonder bovengrens draaide dit oneindig: `continue` verhoogt de
                # pagina niet, dus bij een API die blijft weigeren bleef de ronde
                # eeuwig wachten en hangen. Nu drie pogingen per pagina, daarna
                # opgeven met wat we hebben — net als bij elke andere fout.
                pogingen_429 += 1
                if pogingen_429 > PRIJSPROFEET_MAX_429:
                    log.warning(
                        f"{store_label}: {PRIJSPROFEET_MAX_429}x een snelheidsgrens op "
                        f"pagina {pagina}; deze winkel is niet compleet opgehaald"
                    )
                    onvolledig = True
                    break
                wacht = _retry_after(resp, standaard=pauze * 4)
                log.info(
                    f"{store_label}: snelheidsgrens op pagina {pagina} "
                    f"(poging {pogingen_429}), {wacht:.0f}s wachten"
                )
                time.sleep(wacht)
                continue
            pogingen_429 = 0
            pogingen_fout = 0
            resp.raise_for_status()
            # /products zet de lijst onder "products", /search onder "results".
            # Beide accepteren, zodat een verkeerde aanname hier niet stil tot
            # een lege pagina leidt (precies wat er bij het bouwen gebeurde).
            body = resp.json()
            producten = body.get("products") or body.get("results") or []
            if not producten:
                # Nul producten op pagina 1 is geen lege week maar een storing.
                # Een keten voert altijd acties; een HTTP 200 met een lege lijst
                # betekent in de praktijk dat de API de winkel niet kent — een
                # hernoemde retailer-slug, of een foutobject in plaats van een
                # lijst. Dat gaf tot 12 november 2026 status "ok", en dan staat
                # er voor altijd "vandaag geen bio-acties bij X" op de pagina
                # terwijl de cijferpagina het als nuldagen meetelt. Niemand die
                # het merkt, want de andere winkels leveren gewoon.
                if pagina == 1:
                    leeg_bij_start = True
                break
            for item in producten:
                actie = _als_bio_agf_actie(item)
                if actie:
                    resultaten.append(actie)
            pagina += 1
            time.sleep(pauze)
        else:
            # De lus liep af zonder break: we hebben de grens geraakt in plaats
            # van het einde van de catalogus. Dat was tot nu toe stil, precies
            # zoals de 429 dat vroeger was. AH stond op 4 september op 51
            # pagina's en groeit met de acties van volgende week mee, dus dit is
            # geen theoretisch geval.
            log.warning(
                f"{store_label}: de paginagrens van {PRIJSPROFEET_MAX_PAGES} is "
                f"geraakt; deze winkel is niet compleet opgehaald"
            )
            onvolledig = True
    except Exception as e:
        # Wat we tot hier hadden houden we: een halve winkel is beter dan geen.
        # Wel als waarschuwing loggen, want een afgebroken winkel is aan het
        # aantal pagina's alleen te zien als je weet hoeveel het er horen te zijn.
        stukgelopen = True
        log.warning(f"Aanbiedingen ophalen mislukt voor {store_label} (PrijsProfeet, pagina {pagina}): {e}")
    log.info(f"{store_label} aanbiedingen: {len(resultaten)} bio AGF-acties (PrijsProfeet, {pagina - 1} pagina's)")

    # Het verschil tussen "niets gevonden" en "niets kunnen ophalen" bestond tot
    # nu toe alleen in het log. Op de pagina zag een bezoeker in beide gevallen
    # "Vandaag geen bio-acties bij Jumbo", en dat is bij een storing gewoon
    # onwaar. Vandaar dat de status meereist tot in de HTML.
    if stukgelopen and pagina == 1:
        status = "mislukt"      # geen enkele pagina gelukt
    elif leeg_bij_start:
        log.warning(
            f"{store_label}: de API gaf nul producten terug. Dat is geen lege "
            f"week maar vrijwel zeker een storing of een hernoemde keten; de "
            f"winkel telt vandaag als niet opgehaald."
        )
        status = "mislukt"
    elif stukgelopen or onvolledig:
        status = "onvolledig"   # halverwege afgebroken of op de snelheidsgrens
    else:
        status = "ok"
    return resultaten, status


def fetch_aanbiedingen_folderz(store_label, folderz_slug):
    """Vult PrijsProfeet aan met een volledige doorzoeking van Folderz.nl,
    een reclamefolder-aggregator. Live geverifieerd: gewone requests werken
    hier prima op de daadwerkelijke aanbiedingen-pagina's (geen headless
    browser nodig) — een AWS-botcheck bleek alleen op /robots.txt te zitten,
    niet op de content zelf. We pagineren tot een lege of 404-pagina.

    Hier is de productnaam de enige beschikbare informatie: Folderz geeft geen
    categorie of dieetlabel, dus de bio-check kan alleen op de naam. Vandaar dat
    _als_bio_agf_actie() hier niet gebruikt wordt."""
    import requests
    from bs4 import BeautifulSoup

    # Hier stond een nagemaakte Mac-browser. Dat is precies hoe je een blokkade
    # op User-Agent omzeilt, en niets aan wat we doen rechtvaardigt dat: we
    # halen één pad op, één keer per etmaal, met een seconde ertussen. Hun
    # robots.txt staat dat pad expliciet toe ("Allow: /winkels/*?page=*"), dus
    # er is niets te verbergen. Dezelfde identiteit als bij PrijsProfeet, zodat
    # Folderz ons kan herkennen, kan vinden wie we zijn, en ons kan blokkeren
    # als ze dat willen.
    headers = {
        "User-Agent": "BioBordPi/1.0 (+https://hetbiolijstje.nl)",
        "Accept-Language": "nl-NL,nl;q=0.9",
    }
    url = f"https://www.folderz.nl/winkels/{folderz_slug}/aanbiedingen"
    resultaten = []
    page = 1
    try:
        while page <= FOLDERZ_MAX_PAGES:
            resp = requests.get(url, headers=headers, timeout=15, params={"page": page})
            if resp.status_code in (202, 429):
                time.sleep(5)
                continue
            if resp.status_code == 404:
                break
            resp.raise_for_status()
            if len(resp.text) < 500:
                break
            soup = BeautifulSoup(resp.text, "html.parser")
            cards = soup.select("div.product")
            if not cards:
                break
            for card in cards:
                name_el = card.select_one(".product__name")
                price_el = card.select_one(".product__price-offer")
                if not name_el or not price_el:
                    continue
                title = name_el.get_text(strip=True)
                if not BIO_PATTERN.search(title) or not _is_agf(title):
                    continue
                actieprijs = _parse_price_string(price_el.get_text(strip=True))
                if actieprijs is None:
                    continue
                normal_el = card.select_one(".product__price-normal")
                normale_prijs = _parse_price_string(normal_el.get_text(strip=True)) if normal_el else None
                resultaten.append({
                    "naam": title,
                    "actieprijs": actieprijs,
                    "normale_prijs": normale_prijs,
                    # Geen categorie beschikbaar bij Folderz; alleen de naam.
                    "soort": _soort(title),
                })
            page += 1
            time.sleep(1)  # niet te hard achter elkaar op andermans site
    except Exception as e:
        log.warning(f"Aanbiedingen ophalen mislukt voor {store_label} (Folderz, pagina {page}): {e}")
    log.info(f"{store_label} aanbiedingen: {len(resultaten)} bio AGF-acties (Folderz, {page - 1} pagina's)")
    return resultaten


def _parse_price_string(text):
    match = re.search(r"(\d+[.,]\d+)", text)
    return float(match.group(1).replace(",", ".")) if match else None


# ---------------------------------------------------------------------------
# Prijsgeschiedenis: "was ik genaaid?" — was deze aanbieding al eens goedkoper?
# ---------------------------------------------------------------------------

def _prijsprofeet_key():
    """De gratis API-key, uit de add-on-opties. Staat bewust niet in deze
    broncode: de repo is publiek. Zonder key werkt alles gewoon, alleen met een
    lagere snelheidsgrens."""
    return (os.environ.get("PRIJSPROFEET_KEY") or "").strip()


def _prijsprofeet_headers():
    """User-Agent volgens hun eigen conventie: naam, versie en een adres waarop
    ze ons kunnen bereiken als er iets aan de data verandert. Zonder key krijgt
    een User-Agent met 'bot', 'crawler', 'spider' of 'slurp' erin een 403 — die
    woorden staan hier dus niet in."""
    headers = {"User-Agent": "BioBordPi/1.0 (+https://hetbiolijstje.nl)"}
    key = _prijsprofeet_key()
    if key:
        headers["X-API-Key"] = key
    return headers


def _retry_after(resp, standaard):
    """Leest de Retry-After-header als die er is. Ontbreekt hij of staat er iets
    onverwachts in, dan de meegegeven standaard. Bovengrens van een minuut,
    zodat een rare waarde de ronde niet laat hangen."""
    waarde = resp.headers.get("Retry-After")
    try:
        return min(float(waarde), 60.0)
    except (TypeError, ValueError):
        return standaard


def _naamsleutel(naam):
    """Brengt een productnaam terug tot iets waarop je twee bronnen kunt
    vergelijken. Wordt op twee plekken gebruikt en moet daar hetzelfde zijn:
    bij het dedupliceren binnen een winkel, en als sleutel in de
    prijsgeschiedenis. Liepen die uiteen, dan zou hetzelfde product twee
    geschiedenissen krijgen.

    Streepjes gaan eruit en worden niet vervangen door een spatie: PrijsProfeet
    en Folderz schreven hetzelfde Lidl-product als "Bio kastanjechampignons" en
    "Bio kastanje-champignons", en die stonden allebei op de pagina, met dezelfde
    prijs. Weglaten maakt ze gelijk; een spatie zou dat juist niet doen."""
    kern = naam.strip().lower()
    kern = re.sub(r"[-‐-―]", "", kern)   # koppelteken en de streepjesfamilie
    # En de accenten eraf, om dezelfde reden als de streepjes: "Bonduelle Crispy
    # mais bio" en "Bonduelle Crispy maïs bio" zijn hetzelfde product met twee
    # prijsreeksen. Tien van de 279 sleutels dragen een diakriet, dus dit gaat
    # vaker spelen dan die ene. _hersleutel voegt de bestaande reeksen samen.
    kern = "".join(teken for teken in unicodedata.normalize("NFKD", kern)
                   if not unicodedata.combining(teken))
    return re.sub(r"\s+", " ", kern).strip()


def _history_key(store, naam):
    return f"{store}:{_naamsleutel(naam)}"


def _hersleutel(history):
    """Brengt bestaande geschiedenis onder de huidige sleutelvorm.

    Toen streepjes uit _naamsleutel gingen, veranderde de sleutel van elk
    product met een streepje in de naam. Zonder deze stap zouden die reeksen
    wees worden en zou de teller opnieuw bij nul beginnen — precies de data die
    dit bestand moet bewaren. Vallen twee oude sleutels op dezelfde nieuwe
    (bijvoorbeeld dezelfde champignons uit twee bronnen), dan worden de reeksen
    samengevoegd op datum.

    Draait elke keer mee en is daarna een no-op: nieuwe sleutels zijn al goed.
    """
    nieuw = {}
    verplaatst = 0
    for sleutel, records in history.items():
        store, _, naam = sleutel.partition(":")
        doel = f"{store}:{_naamsleutel(naam)}"
        if doel != sleutel:
            verplaatst += 1
        if doel in nieuw:
            samen = nieuw[doel] + records
            samen.sort(key=lambda r: r.get("datum") or "")
            # Opeenvolgende dubbele prijzen weer platslaan, zoals bij het
            # wegschrijven: de reeks bewaart prijswijzigingen, geen metingen.
            ontdubbeld = []
            for r in samen:
                vorige = ontdubbeld[-1] if ontdubbeld else None
                if (vorige and vorige.get("actieprijs") == r.get("actieprijs")
                        and vorige.get("normale_prijs") == r.get("normale_prijs")):
                    continue
                ontdubbeld.append(r)
            nieuw[doel] = ontdubbeld[-HISTORY_MAX_PER_PRODUCT:]
        else:
            nieuw[doel] = records
    if verplaatst:
        log.info(f"Geschiedenis: {verplaatst} sleutel(s) genormaliseerd naar de huidige vorm")
    return nieuw


def load_history():
    if HISTORY_PATH.exists():
        try:
            # encoding= stond er niet. Op de Pi gaat dat goed, maar een lokale
            # draai op Windows leest dan cp1252 en struikelt over de eerste
            # accent-e in een productnaam — met een UnicodeDecodeError die deze
            # except niet ving.
            rauw = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
            if not isinstance(rauw, dict) or not rauw:
                # Geldige JSON die geen gevulde map is: een lege {}, een lijst,
                # null. Dat gaf ofwel stil een lege geschiedenis ofwel een
                # AttributeError diep in _hersleutel die de hele ronde brak.
                # Allebei zijn het hetzelfde geval als onleesbaar: ga naar de
                # back-up.
                raise ValueError(f"geen gevulde map maar {type(rauw).__name__}")
            return _hersleutel(rauw)
        except (json.JSONDecodeError, OSError, UnicodeDecodeError, ValueError) as e:
            # Hier stond "begin opnieuw", en dat was het stilste soort dataverlies
            # dat dit project kende: de teller ging naar nul, de site zag er
            # normaal uit, en pas weken later zou opvallen dat er niets meer werd
            # vergeleken. Nu eerst de nieuwste back-up proberen.
            log.error(f"Geschiedenis onleesbaar ({e}) — probeer de back-up")
            hersteld = _herstel_history()
            if hersteld is not None:
                log.warning(
                    f"Geschiedenis hersteld uit de back-up: {len(hersteld)} producten. "
                    f"Het beschadigde bestand staat nog als {HISTORY_PATH}.beschadigd"
                )
                try:
                    os.replace(HISTORY_PATH, Path(str(HISTORY_PATH) + ".beschadigd"))
                except OSError:
                    pass
                return _hersleutel(hersteld)
            log.error("Geen bruikbare back-up gevonden; de geschiedenis begint opnieuw")
    return {}


def _herstel_history():
    """Zoekt de meest recente bruikbare back-up in de add-on-map. Geeft None als
    er niets te herstellen is."""
    if not ADDON_DATA_DIR.is_dir():
        return None
    map_ = ADDON_DATA_DIR / "geschiedenis-backup"
    if not map_.is_dir():
        return None
    # Gedateerde kopieën eerst, van nieuw naar oud, en de vaste kopie als
    # laatste. Die volgorde stond andersom, en dat kon je de nieuwste kopie
    # kosten: de vaste kopie mag niet krimpen (zie _backup_history), maar
    # _hersleutel voegt sleutels samen en verlaagt het aantal producten dus
    # soms terecht. Dan bevriest de vaste kopie op de oude stand terwijl er
    # nieuwere gedateerde kopieën naast liggen — en juist die bevroren versie
    # werd dan teruggezet.
    kandidaten = sorted(map_.glob("geschiedenis-2*.json"), reverse=True) + [
        map_ / "geschiedenis.json"
    ]
    for pad in kandidaten:
        if not pad.exists():
            continue
        try:
            data = json.loads(pad.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if isinstance(data, dict) and data:
            log.info(f"Back-up gebruikt: {pad.name}")
            return data
    return None


def save_history(history):
    """Schrijft de geschiedenis atomair weg: eerst naar een tijdelijk bestand in
    dezelfde map, dan één os.replace(). Dat was het niet — write_text() kapt het
    bestand eerst af en schrijft daarna, dus een stroomstoring of een gedode
    container midden in die schrijfactie liet een half of leeg bestand achter.
    En dat werd bij de volgende ronde stil vervangen door een lege geschiedenis:
    de teller begon opnieuw en niemand zag het. Bij 32 kB is dat één blok, dus in
    de praktijk zeldzaam, maar dit bestand is het enige onvervangbare hier."""
    HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    tekst = json.dumps(history, indent=2, ensure_ascii=False)
    tijdelijk = HISTORY_PATH.with_suffix(".json.nieuw")
    tijdelijk.write_text(tekst, encoding="utf-8")
    os.replace(tijdelijk, HISTORY_PATH)
    _backup_history(tekst, len(history))


def _backup_history(tekst, aantal):
    """Legt een kopie van de geschiedenis in de eigen /data van de add-on, zodat
    hij meegaat in de nachtelijke Home Assistant-back-up. Zie de toelichting bij
    ADDON_DATA_DIR waarom dat nodig is en wat het niet oplost.

    Faalt bewust stil: dit is een vangnet, en een vangnet dat de ronde kan laten
    klappen is erger dan geen vangnet. Buiten de add-on (bij een lokale
    --dry-run) bestaat /data niet en gebeurt er niets.

    Een gedateerde kopie per dag, de laatste zeven bewaard. Bij 32 kB per stuk
    is dat een kwart megabyte, en het geeft een week om te merken dat er iets
    misging voordat de goede versie uit beeld is."""
    if not ADDON_DATA_DIR.is_dir():
        return
    try:
        map_ = ADDON_DATA_DIR / "geschiedenis-backup"
        map_.mkdir(exist_ok=True)

        # De vaste kopie mag nooit krimpen. De geschiedenis groeit alleen —
        # producten komen erbij, oude sleutels blijven staan — dus minder
        # producten dan de vorige keer betekent dat er iets stuk is. Zonder deze
        # grens zou precies de ronde ná een leeggelopen geschiedenis de goede
        # back-up overschrijven met de lege. De gedateerde kopie gaat wel door,
        # zodat het spoor van wat er misging bewaard blijft.
        vast = map_ / "geschiedenis.json"
        vorig = None
        if vast.exists():
            try:
                vorig = len(json.loads(vast.read_text(encoding="utf-8")))
            except (json.JSONDecodeError, OSError):
                vorig = None
        if vorig is not None and aantal < vorig:
            log.warning(
                f"Geschiedenis kromp van {vorig} naar {aantal} producten; de vaste "
                f"back-up blijft staan. Controleer {vast}"
            )
        else:
            vast.write_text(tekst, encoding="utf-8")

        vandaag = datetime.now().date().isoformat()
        (map_ / f"geschiedenis-{vandaag}.json").write_text(tekst, encoding="utf-8")
        oud = sorted(map_.glob("geschiedenis-2*.json"))[:-HISTORY_BACKUPS]
        for pad in oud:
            pad.unlink()
        log.info(
            f"Geschiedenis geback-upt naar {map_} "
            f"({len(sorted(map_.glob('geschiedenis-2*.json')))} gedateerde kopieën)"
        )
    except Exception as e:
        log.warning(f"Back-up van de geschiedenis mislukt ({e}); de ronde gaat gewoon door")


# Twee normale prijzen die meer dan dit schelen horen niet bij hetzelfde
# product. "AH Biologisch Snoepgroente tomaat" ging van EUR 2,29 naar EUR 3,99
# zonder van naam te veranderen: een andere verpakking onder dezelfde noemer.
# Vergelijken met zo'n record zegt niets over de prijs en alles over de maat.
HISTORIE_MAX_PRIJSVERSCHIL = 0.30


def _vergelijkbare_records(eerdere, item):
    """De records waarmee de prijs van vandaag eerlijk te vergelijken is.

    Drie soorten records vallen af.

    **De lopende actie zelf.** De geschiedenis schrijft alleen bij een
    prijswijziging, dus het laatste record is de startdag van deze actie zodra
    het gelijk is aan vandaag. De oude code sloot alleen vandaag uit — "anders
    vergelijk je met jezelf" stond er al — maar vanaf dag twee stond die
    startdag er gewoon in. Zo kreeg "AH Biologisch Mandarijnen" op 12 november
    een trofee voor EUR 2,30, tegen de EUR 2,30 van zijn eigen actie van drie
    dagen eerder.

    **Een andere stapelvoorwaarde.** Een prijs die alleen bij drie stuks gold
    is geen stuksprijs. Dit record is het nieuwe veld; zie hieronder.

    **Een record zonder dat veld.** Alles van voor 12 november 2026 heeft geen
    'vanaf', en dan weten we niet wat voor prijs het was. Zulke records gebruiken
    we alleen als het huidige item ook geen voorwaarde heeft en de normale prijs
    in de buurt ligt. Ze verdwijnen vanzelf naarmate de reeks zich vult."""
    if not eerdere:
        return []
    vorige = eerdere[-1]
    zelfde_actie = (
        vorige.get("actieprijs") == item["actieprijs"]
        and vorige.get("normale_prijs") == item.get("normale_prijs")
        and vorige.get("vanaf") == item.get("vanaf")
        and bool(vorige.get("kaart")) == bool(item.get("kaart"))
    )
    kandidaten = eerdere[:-1] if zelfde_actie else eerdere

    vanaf = item.get("vanaf")
    kaart = bool(item.get("kaart"))
    normaal = item.get("normale_prijs")
    bruikbaar = []
    for r in kandidaten:
        if "vanaf" in r:
            # Een prijs die alleen met de klantenkaart geldt is net zo min een
            # gewone prijs als een stapelprijs dat is. EUR 0,39 met Lidl Plus
            # hoort niet vergeleken te worden met een losse EUR 0,89.
            if r["vanaf"] == vanaf and bool(r.get("kaart")) == kaart:
                bruikbaar.append(r)
            continue
        if vanaf is not None:
            continue
        oude_normaal = r.get("normale_prijs")
        if not isinstance(oude_normaal, (int, float)) or oude_normaal <= 0:
            continue
        if not isinstance(normaal, (int, float)):
            continue
        if abs(oude_normaal - normaal) / oude_normaal > HISTORIE_MAX_PRIJSVERSCHIL:
            continue
        bruikbaar.append(r)
    return bruikbaar


def enrich_and_record_history(store, items, history, vandaag):
    """Zet per product de laagste ooit geziene prijs erbij (voordat we
    vandaag's prijs meetellen, anders vergelijk je met jezelf), en schrijft
    daarna vandaag's prijs bij in de geschiedenis. Zo kun je zien of een
    'aanbieding' eigenlijk duurder is dan wat je hem al eerder zag — de
    normale_prijs die de winkel toont is een claim, dit is de check.

    We schrijven alleen weg als de prijs is veranderd. Sinds de fetch dagelijks
    draait zou anders elke dag hetzelfde record erbij komen: de limiet van
    HISTORY_MAX_PER_PRODUCT zou dan nog maar een maand omvatten in plaats van
    jaren, en "eerder 7x gezien" zou betekenen "7 dagen dezelfde actie". Nu meet
    de geschiedenis prijs*wijzigingen* en is hij onafhankelijk van hoe vaak we
    fetchen. De bewaarde datum is dus de dag dat een prijs voor het eerst op dat
    niveau stond — precies wat je wil weten bij "eerder goedkoper gezien op X"."""
    for item in items:
        key = _history_key(store, item["naam"])
        eerdere = history.get(key, [])
        vergelijkbaar = _vergelijkbare_records(eerdere, item)
        if vergelijkbaar:
            laagste = min(vergelijkbaar, key=lambda r: r["actieprijs"])
            item["laagste_ooit_prijs"] = laagste["actieprijs"]
            item["laagste_ooit_datum"] = laagste["datum"]
            # Het aantal gaat over de records waarmee we werkelijk vergeleken,
            # niet over de hele reeks. De pagina zet dit getal in "laagste van
            # N prijzen die ik zag" en eist er minstens twee; dat moeten er dan
            # ook twee zijn die ergens op slaan.
            item["eerder_gezien"] = len(vergelijkbaar)
        nieuw_record = {
            "datum": vandaag,
            "actieprijs": item["actieprijs"],
            "normale_prijs": item.get("normale_prijs"),
            # Zonder dit veld is een stapelprijs later niet van een stuksprijs
            # te onderscheiden. Ook None schrijven we op: de sleutel is het
            # bewijs dat het record van na deze wijziging komt.
            "vanaf": item.get("vanaf"),
            "kaart": bool(item.get("kaart")),
        }
        vorige = eerdere[-1] if eerdere else None
        onveranderd = (
            vorige is not None
            and vorige.get("actieprijs") == nieuw_record["actieprijs"]
            and vorige.get("normale_prijs") == nieuw_record["normale_prijs"]
            and vorige.get("vanaf") == nieuw_record["vanaf"]
            and bool(vorige.get("kaart")) == nieuw_record["kaart"]
        )
        if not onveranderd:
            history[key] = (eerdere + [nieuw_record])[-HISTORY_MAX_PER_PRODUCT:]
    return items


# ---------------------------------------------------------------------------
# Optioneel: publiceren naar GitHub Pages
# ---------------------------------------------------------------------------

_MAANDEN_NL = ("januari", "februari", "maart", "april", "mei", "juni", "juli",
               "augustus", "september", "oktober", "november", "december")
_DAGEN_NL = ("maandag", "dinsdag", "woensdag", "donderdag", "vrijdag",
             "zaterdag", "zondag")


def _leesbare_datum(iso):
    """"2026-09-03T20:42:11" wordt "woensdag 3 september 2026 om 20:42".

    In de statische lijst stond de ruwe ISO-tijd, en in de voettekst stond
    "nog niets geladen" tot de JavaScript klaar was. Een crawler las dus
    letterlijk dat er niets geladen was op de plek waar de versheid van de
    lijst hoort te staan. Locale-instellingen zijn hier geen optie: de Pi
    draait een kale Alpine-container zonder Nederlandse locale."""
    try:
        stip = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso
    return (f"{_DAGEN_NL[stip.weekday()]} {stip.day} {_MAANDEN_NL[stip.month - 1]} "
            f"{stip.year} om {stip:%H:%M}")


def _jsonld(aanbiedingen, bijgewerkt):
    """De gestructureerde data voor de voorpagina.

    Bewust géén Product/Offer-markup, hoewel dat verleidelijk is: die zegt
    tegen een zoekmachine dat het product hier te koop is, en dat is het niet.
    Wij zijn niet de verkoper, er is niets af te rekenen, en Google's
    richtlijnen voor productdata gaan expliciet over pagina's waar je kunt
    kopen. Wat deze pagina wél is, is een lijst — CollectionPage met een
    ItemList — en de datum waarop die lijst is opgehaald. Dat is machineleesbaar
    en waar."""
    items = []
    for winkel, acties in aanbiedingen.items():
        for actie in acties:
            regel = f"{actie['naam']} — {_euro(actie['actieprijs'])} bij {winkel}"
            items.append({
                "@type": "ListItem",
                "position": len(items) + 1,
                "name": regel,
            })
    blok = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "Het Bio Lijstje",
        # Het aantal uit de data, niet uit het hoofd: "zes" stond hier als woord
        # en werd onwaar op de dag dat Ekoplaza meeging.
        "description": (f"De lopende biologische groente- en fruitaanbiedingen van "
                        f"{_telwoord(len(aanbiedingen))} Nederlandse supermarkten, "
                        f"elke ochtend opnieuw opgehaald."),
        "url": "https://hetbiolijstje.nl/",
        "inLanguage": "nl-NL",
        "dateModified": bijgewerkt,
        "isPartOf": {
            "@type": "WebSite",
            "name": "Het Bio Lijstje",
            "url": "https://hetbiolijstje.nl/",
        },
        "mainEntity": {
            "@type": "ItemList",
            "name": "Biologische groente- en fruitaanbiedingen",
            "numberOfItems": len(items),
            "itemListOrder": "https://schema.org/ItemListUnordered",
            "itemListElement": items,
        },
    }
    # De < uit productnamen omzetten naar <. JSON-LD staat in een
    # <script>-blok, en daar sluit een letterlijke </script> in een naam het
    # blok af — de rest van de gestructureerde data valt dan als tekst op de
    # pagina. De namen komen van een API van derden, dus dit is niet aan ons om
    # te vertrouwen. Een JSON-lezer ziet geen verschil.
    return ('<script type="application/ld+json">'
            + json.dumps(blok, ensure_ascii=False,
                         separators=(",", ":")).replace("<", "\\u003c")
            + "</script>")


def _html_escape(tekst):
    return (
        str(tekst)
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def schrijf_index_html(aanbiedingen, bijgewerkt):
    """Zet de producten als platte HTML in index.html, gegenereerd uit
    template.html.

    Waarom dit nodig is: de pagina haalde de producten uitsluitend met
    JavaScript op, en een crawler zonder JavaScript zag daardoor letterlijk
    "Nog niets geladen" — nul productnamen in de broncode. Deze lijst is
    bewust simpel (geen kaarten, geen knoppen): de JavaScript vervangt het blok
    binnen een oogwenk door de interactieve versie. Het doel is alleen dat de
    inhoud in de HTML staat.

    Faalt dit, dan is dat niet fataal: we loggen het en laten de vorige
    index.html staan."""
    try:
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
    except OSError as e:
        log.warning(f"template.html niet leesbaar ({e}); index.html ongewijzigd gelaten")
        return

    if PRODUCTEN_START not in template or PRODUCTEN_EINDE not in template:
        log.warning("Merktekens ontbreken in template.html; index.html ongewijzigd gelaten")
        return

    def vervang_blok(tekst, start, einde, inhoud, wat):
        """Vervangt alles tussen twee merktekens, of laat het met een
        waarschuwing staan als ze ontbreken. Ontbrekende merktekens mogen de
        productlijst niet tegenhouden — dat is de kern van de pagina."""
        if start not in tekst or einde not in tekst:
            log.warning(f"Merktekens voor {wat} ontbreken in template.html; overgeslagen")
            return tekst
        voor = tekst.index(start)
        na = tekst.index(einde) + len(einde)
        return tekst[:voor] + start + inhoud + einde + tekst[na:]

    regels = []
    for winkel, items in aanbiedingen.items():
        regels.append(f"      <section><h2>{_html_escape(winkel)}</h2>")
        if not items:
            regels.append(f"        <p>Geen bio-acties bij {_html_escape(winkel)} deze week.</p>")
        else:
            regels.append("        <ul>")
            for item in items:
                prijs = _euro(item['actieprijs'], entity=True)
                was = item.get("normale_prijs")
                was_txt = f" (was {_euro(was, entity=True)})" if isinstance(was, (int, float)) else ""
                soort = " &middot; voorraad" if item.get("soort") == "voorraad" else ""
                vw = item.get("voorwaarde")
                vw_txt = f" &middot; alleen bij: {_html_escape(vw.lower())}" if vw else ""
                regels.append(
                    f"          <li>{_html_escape(item['naam'])} — {prijs}{was_txt}{soort}{vw_txt}</li>"
                )
            regels.append("        </ul>")
        regels.append("      </section>")

    blok = (
        f"{PRODUCTEN_START}\n"
        f"    <!-- Automatisch gegenereerd; bewerk template.html, niet dit bestand. -->\n"
        f"    <div class=\"statische-lijst\">\n"
        f"      <p>Biologische groente- en fruitaanbiedingen, bijgewerkt op "
        f"{_html_escape(_leesbare_datum(bijgewerkt))}.</p>\n"
        + "\n".join(regels)
        + f"\n    </div>\n    {PRODUCTEN_EINDE}"
    )

    voor = template.index(PRODUCTEN_START)
    na = template.index(PRODUCTEN_EINDE) + len(PRODUCTEN_EINDE)
    nieuw = template[:voor] + blok + template[na:]

    # De voettekst zei "nog niets geladen" tot de JavaScript klaar was, en het
    # datetime-attribuut was leeg. Dat is precies het veld waaraan een crawler
    # of een AI ziet hoe vers deze lijst is.
    nieuw = vervang_blok(
        nieuw, DATUM_START, DATUM_EINDE,
        f'<time id="updated" datetime="{_html_escape(bijgewerkt)}">'
        f'{_html_escape(_leesbare_datum(bijgewerkt))}</time>',
        "de datum")

    nieuw = vervang_blok(nieuw, JSONLD_START, JSONLD_EINDE,
                         _jsonld(aanbiedingen, bijgewerkt), "de gestructureerde data")

    try:
        HTML_OUTPUT_PATH.write_text(nieuw, encoding="utf-8", newline="\n")
        log.info(f"index.html gegenereerd uit template.html ({len(regels)} regels productdata)")
    except OSError as e:
        log.warning(f"index.html schrijven mislukt ({e})")


# ---------------------------------------------------------------------------
# De feed: een reden om terug te komen zonder dat iemand iets hoeft te onthouden
# ---------------------------------------------------------------------------
# De bezoekcijfers lieten pieken zien na een post en daarna een vlakke lijn:
# mensen vonden de site wel, maar kwamen niet uit zichzelf terug. Een feed is
# het kleinste dat daaraan iets doet zonder dat er een account, een
# mailinglijst of een adressenbestand bij komt — ik verzamel nog steeds niets.
# Wie mail wil, zet hem in een rss-naar-mail-dienst; wie een feedlezer heeft,
# ziet elke ochtend het lijstje van die dag.
#
# Eén item per dag, met de datum in het id. De feed bevat alleen vandaag: een
# lezer bewaart de eerdere items zelf, en zo houdt dit script geen nieuwe
# geschiedenis bij (zie GITHUB_PUBLISH_FILES en .gitignore over waarom dat
# ertoe doet).
FEED_OUTPUT = Path(__file__).parent / "www" / "feed.xml"
SITE_URL = "https://hetbiolijstje.nl/"


def _xml_escape(tekst):
    return (str(tekst).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def feed_xml(aanbiedingen, bijgewerkt):
    """De Atom-feed als tekst. Los van het schrijven, zodat de test hem kan
    lezen zonder bestanden aan te raken."""
    try:
        stip = datetime.fromisoformat(bijgewerkt)
    except (TypeError, ValueError):
        stip = datetime.now()
    # Atom wil een tijdzone. De Pi draait op Nederlandse tijd; astimezone()
    # zonder argument neemt die over, inclusief zomertijd.
    tijd = stip.replace(microsecond=0).astimezone().isoformat()
    dag = stip.date().isoformat()

    met = {w: v for w, v in aanbiedingen.items() if v}
    totaal = sum(len(v) for v in met.values())
    if totaal:
        titel = (f"Bio in de aanbieding op {_leesbare_dag(dag)}: {totaal} "
                 f"{'aanbieding' if totaal == 1 else 'aanbiedingen'} bij "
                 f"{_telwoord(len(met))} {'winkel' if len(met) == 1 else 'winkels'}")
    else:
        titel = f"Bio in de aanbieding op {_leesbare_dag(dag)}: vandaag niets"

    blokken = []
    for winkel, items in met.items():
        regels = []
        for it in items:
            prijs = _euro(it["actieprijs"]) if it.get("actieprijs") is not None else ""
            was = (f" (was {_euro(it['normale_prijs'])})"
                   if it.get("normale_prijs") and it.get("actieprijs") is not None
                   and it["normale_prijs"] > it["actieprijs"] else "")
            # Dezelfde regel als op de pagina: een stapelkorting staat erbij,
            # anders leest de prijs als de prijs van één stuk.
            mits = (f", vanaf {it['vanaf']} stuks" if it.get("vanaf")
                    else (f", {it['voorwaarde']}" if it.get("voorwaarde") else ""))
            regels.append(f"<li>{_html_escape(it['naam'])} — {prijs}{was}{_html_escape(mits)}</li>")
        blokken.append(f"<h3>{_html_escape(winkel)}</h3><ul>{''.join(regels)}</ul>")
    inhoud = ("".join(blokken) if blokken else "<p>Vandaag geen biologische groente- of fruitaanbiedingen gevonden.</p>")
    inhoud += (f'<p><a href="{SITE_URL}?utm_campaign=feed">Bekijk het lijstje op hetbiolijstje.nl</a>. '
               "Prijzen zijn indicatief; controleer in de winkel.</p>")

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="nl">\n'
        "  <title>Het Bio Lijstje</title>\n"
        "  <subtitle>Elke ochtend de biologische groente- en fruitaanbiedingen "
        "van de Nederlandse supermarkten.</subtitle>\n"
        f'  <link href="{SITE_URL}" rel="alternate"/>\n'
        f'  <link href="{SITE_URL}feed.xml" rel="self"/>\n'
        f"  <id>{SITE_URL}</id>\n"
        f"  <updated>{tijd}</updated>\n"
        "  <author><name>Het Bio Lijstje</name></author>\n"
        f"  <icon>{SITE_URL}icon.png</icon>\n"
        "  <entry>\n"
        f"    <title>{_xml_escape(titel)}</title>\n"
        f'    <link href="{SITE_URL}?utm_campaign=feed" rel="alternate"/>\n'
        f"    <id>tag:hetbiolijstje.nl,{dag}:aanbiedingen</id>\n"
        f"    <updated>{tijd}</updated>\n"
        f'    <content type="html">{_xml_escape(inhoud)}</content>\n'
        "  </entry>\n"
        "</feed>\n"
    )


def schrijf_feed(aanbiedingen, bijgewerkt):
    try:
        FEED_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        FEED_OUTPUT.write_text(feed_xml(aanbiedingen, bijgewerkt), encoding="utf-8")
        log.info("feed.xml geschreven")
    except OSError as e:
        log.warning(f"feed.xml schrijven mislukt ({e})")


def meld_aan_home_assistant(bijgewerkt, winkelstatus, aantal):
    """Zet de tijd van de laatst geslaagde publicatie in
    sensor.bio_lijstje_bijgewerkt.

    Dit is de tegenhanger van de verouderingsbalk op de pagina: die vertelt een
    bezoeker dat de lijst oud is, deze sensor vertelt het aan Jan. Een
    automatisering in Home Assistant kijkt of de sensor dertig uur onveranderd
    blijft.

    Let op wat de sensor meet: niet of de ronde draaide, maar of het resultaat
    de site heeft bereikt. Dat onderscheid kostte vier dagen. Op 15 oktober 2026
    verliep het GitHub-token; de rondes bleven daarna gewoon draaien en deze
    functie ververste elke ochtend netjes de sensor, dus de dertig uur werden
    nooit gehaald en er ging geen melding af. De site stond stil en niets zei
    het. Een ronde die nergens aankomt is voor een bezoeker hetzelfde als geen
    ronde, en dus moet de sensor dat ook vinden.

    Werkt alleen binnen de add-on: SUPERVISOR_TOKEN wordt daar meegegeven, en
    config.yaml moet homeassistant_api aan hebben staan. Buiten de add-on (een
    droogdraai op de laptop) is het token er niet en doen we niets.

    Mislukt dit, dan is dat een logregel en geen fout: de lijst is klaar en
    gepubliceerd, en dat is wat telt."""
    token = (os.environ.get("SUPERVISOR_TOKEN") or "").strip()
    if not token:
        return
    import requests

    kapot = sorted(w for w, s in winkelstatus.items() if s != "ok")
    try:
        resp = requests.post(
            "http://supervisor/core/api/states/sensor.bio_lijstje_bijgewerkt",
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
            json={
                # De staat is de tijd zelf: elke geslaagde ronde is dus een
                # toestandswijziging, en daar kan een automatisering op wachten.
                "state": bijgewerkt,
                "attributes": {
                    "friendly_name": "Bio Lijstje bijgewerkt",
                    "device_class": "timestamp",
                    "icon": "mdi:sprout",
                    "aantal_acties": aantal,
                    "winkels_niet_ok": kapot,
                },
            },
        )
        if resp.status_code >= 300:
            log.warning(f"Sensor bijwerken in Home Assistant mislukt: {resp.status_code}")
        else:
            log.info("sensor.bio_lijstje_bijgewerkt bijgewerkt in Home Assistant")
    except Exception as e:
        log.warning(f"Sensor bijwerken in Home Assistant mislukt ({e}); de ronde is wel klaar")


# ---------------------------------------------------------------------------
# Van productnaam naar seizoenssoort
# ---------------------------------------------------------------------------
# Hiermee beantwoordt /cijfers/ twee vragen die de losse aanbiedingen niet
# kunnen: hoeveel van wat er in de aanbieding ligt is ook van het seizoen, en
# welke soort het vaakst terugkomt.
#
# De volgorde in deze tabel is betekenisvol: de eerste die past wint. "Rode
# kool", "Witte kool", "Savooiekool", "Spitskool", "Boerenkool", "Koolraap" en
# "Koolrabi" delen allemaal "kool", en "Peer" zit in "Perzik" — de koppeltabel
# voor de Eetwijzer waarschuwde daar al voor, want een prefix-match zette Perzik
# ooit op Peren. Vandaar specifiek eerst.
#
# Gemeten tegen 1.241 verse waarnemingen uit 88 gepubliceerde dagen: 80% krijgt
# een soort. Wat overblijft is terecht niets — mandarijnen, bananen, citroenen,
# ananas, kiwi en avocado staan in geen Nederlandse seizoenskalender, en dat ze
# niet van het seizoen zijn is precies wat het cijfer moet laten zien.
_SEIZOEN_SOORTEN = (
    ("Boerenkool", r"boerenkool"),
    ("Rode kool", r"rode\s?kool|rodekool"),
    ("Witte kool", r"witte\s?kool|wittekool"),
    ("Savooiekool", r"savooie?kool"),
    ("Spitskool", r"spitskool"),
    ("Koolrabi", r"koolrabi"),
    ("Koolraap", r"koolraap"),
    ("Perzik", r"perzik"),
    ("Nectarine", r"nectarine"),
    ("Peer", r"\bperen\b|\bpeer\b|handperen|stoofperen|bewaarperen"),
    # Niet sinaasappel of granaatappel, wel appeltjes en bewaarappels.
    ("Appel", r"(?<!sinaas)(?<!granaat)\bappel\w*"),
    ("Aardbei", r"aardbei"),
    ("Blauwe bessen", r"blauwe\s?bes|bosbes"),
    ("Braam", r"braam|bramen"),
    ("Framboos", r"frambo"),
    ("Kersen", r"\bkers(en)?\b"),
    ("Pruim", r"pruim"),
    ("Druif", r"druif|druiven"),
    ("Meloen", r"meloen"),
    ("Walnoot", r"walnoot|walnoten"),
    ("Winterwortel", r"wortel|\bpeen\b|winterpeen|bospeen"),
    ("Pastinaak", r"pastinaak"),
    ("Knolselderij", r"knolselderij"),
    ("Bleekselderij", r"bleekselderij"),
    ("Rode biet", r"biet"),
    ("Lente-ui", r"lente-?ui|bosui"),
    ("Ui", r"\bui(en|tjes)?\b"),
    ("Prei", r"\bprei\b"),
    ("Andijvie", r"andijvie"),
    ("Spinazie", r"spinazie"),
    ("Veldsla", r"veldsla"),
    ("Winterpostelein", r"postelein"),
    ("Kropsla", r"kropsla|ijsbergsla|slamix|slaharten|\bsla\b"),
    ("Raapstelen", r"raapstel"),
    ("Paksoi", r"paksoi"),
    ("Tomaat", r"tomaat|tomaten"),
    ("Komkommer", r"komkommer"),
    ("Courgette", r"courgette"),
    ("Paprika", r"paprika"),
    ("Aubergine", r"aubergine"),
    ("Pompoen", r"pompoen|hokkaido"),
    ("Mais", r"\bma[i\u00ef]s\b|maiskolf"),
    ("Bloemkool", r"bloemkool"),
    ("Broccoli", r"broccoli|bimi"),
    ("Spruitjes", r"spruit"),
    ("Venkel", r"venkel"),
    ("Witlof", r"witlof"),
    ("Rabarber", r"rabarber"),
    ("Radijs", r"radijs"),
    ("Asperges", r"asperge"),
    ("Sperzieboon", r"sperzieboon|sperziebonen"),
    ("Snijboon", r"snijboon|snijbonen"),
    ("Doperwten", r"doperwt"),
    ("Tuinbonen", r"tuinboon|tuinbonen"),
)
_SEIZOEN_PATRONEN = tuple(
    (naam, re.compile(patroon, re.IGNORECASE)) for naam, patroon in _SEIZOEN_SOORTEN
)

# Welke soorten in welke maand van het seizoen zijn. Gemaakt door
# seizoen/bouw_paginas.py uit seizoensdata.json, zodat er één bron is en de
# engine niet de hele kalender met tips hoeft mee te dragen.
SEIZOEN_KALENDER_PATH = Path(__file__).parent / "seizoen_per_maand.json"


def _seizoenssoort(naam):
    """Welke soort uit de seizoenskalender is dit product? None als het er geen
    is — import, een bereiding, of iets wat hier niet groeit."""
    for soort, patroon in _SEIZOEN_PATRONEN:
        if patroon.search(naam or ""):
            return soort
    return None


def _seizoen_van_de_maand(maand):
    """De soorten die in deze maand van het seizoen zijn, als set.

    Ontbreekt het kalenderbestand, dan geeft dit een lege set en slaat de
    seizoensvergelijking zichzelf over. De lijst is belangrijker dan de
    statistiek erover. Maar het moet wel in het log staan: het bestand zat niet
    in de Dockerfile en daardoor stond de seizoenstelling achttien dagen stil
    zonder dat er ergens iets van te zien was."""
    try:
        kalender = json.loads(SEIZOEN_KALENDER_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.warning(f"seizoenskalender niet gelezen ({SEIZOEN_KALENDER_PATH}: {e}); "
                    "de seizoenstelling van vandaag wordt overgeslagen")
        return set()
    return set(kalender.get(str(int(maand)), []))


def werk_dagtellingen_bij(aanbiedingen, vandaag, winkelstatus=None):
    """Zet de telling van vandaag in dagtellingen.json en geeft alle dagen terug.

    Draait meerdere keren op een dag? Dan wint de laatste ronde, net als bij de
    gepubliceerde lijst. Faalt dit, dan is dat een logregel en geen fout: de
    lijst is belangrijker dan de statistiek erover.

    Winkels die vandaag niet goed zijn opgehaald blijven uit de telling. Nul
    acties omdat er niets in de folder stond is een meting; nul acties omdat de
    API eruit lag is er geen, en het verschil is op de cijferpagina niet meer te
    zien. cijfers_uit_dagtellingen() laat een dag waarop een winkel ontbreekt
    vanzelf vallen, dus weglaten is genoeg — de docstring daar beloofde dit al
    ("alleen dagen waarop alle winkels zijn opgehaald"), maar niets maakte het
    waar."""
    bestand = {}
    try:
        if DAGTELLINGEN_PATH.exists():
            bestand = json.loads(DAGTELLINGEN_PATH.read_text(encoding="utf-8")) or {}
    except (json.JSONDecodeError, OSError) as e:
        log.warning(f"dagtellingen.json onleesbaar ({e}); begint opnieuw")
        bestand = {}
    dagen = bestand.get("dagen", {})
    seizoen = bestand.get("seizoen", {})
    soorten = bestand.get("soorten", {})

    status = winkelstatus or {}
    geteld = {w: v for w, v in aanbiedingen.items() if status.get(w, "ok") == "ok"}
    dagen[vandaag] = {w: len(v) for w, v in geteld.items()}
    overgeslagen = [w for w in aanbiedingen if status.get(w, "ok") != "ok"]
    if overgeslagen:
        log.info("Niet meegeteld op de cijferpagina (niet opgehaald): "
                 + ", ".join(sorted(overgeslagen)))

    # Wat was er vandaag van het seizoen? Alleen over de verse aanbiedingen: een
    # pot Hak of een zak gedroogde dadels is per definitie niet "nu van
    # Nederlandse bodem", en meetellen zou het aandeel kunstmatig drukken.
    kalender = _seizoen_van_de_maand(vandaag[5:7])
    vers = vandaag_soorten = 0
    gezien = set()
    for items in geteld.values():
        for a in items:
            if not isinstance(a, dict):
                continue
            if a.get("soort", "vers") != "vers":
                continue
            vers += 1
            s = _seizoenssoort(a.get("naam"))
            if s:
                gezien.add(s)
                if s in kalender:
                    vandaag_soorten += 1
    if kalender:
        seizoen[vandaag] = {"vers": vers, "van_het_seizoen": vandaag_soorten}
        soorten[vandaag] = sorted(gezien)

    dagen = dict(sorted(dagen.items()))
    try:
        DAGTELLINGEN_PATH.parent.mkdir(parents=True, exist_ok=True)
        tijdelijk = DAGTELLINGEN_PATH.with_suffix(".json.nieuw")
        tijdelijk.write_text(
            json.dumps({"winkels": list(aanbiedingen), "dagen": dagen,
                        "seizoen": dict(sorted(seizoen.items())),
                        "soorten": dict(sorted(soorten.items()))},
                       indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tijdelijk, DAGTELLINGEN_PATH)
    except OSError as e:
        log.warning(f"dagtellingen wegschrijven mislukt ({e})")
    return {"dagen": dagen, "seizoen": seizoen, "soorten": soorten}


# Onder dit aantal gemeten dagen komt een winkel niet in de tabel: één dag
# "nul dagen op nul" leest als een prestatie terwijl het een meting van niets is.
CIJFERS_MINIMUM_DAGEN = 7


def cijfers_uit_dagtellingen(tellingen):
    """Rekent uit wat er op /cijfers/ komt te staan.

    Neemt de map die werk_dagtellingen_bij teruggeeft, of alleen de dagen — dat
    laatste om oudere bestanden en de tests te laten werken.

    Twee soorten getallen, met verschillende noemers, en dat onderscheid is de
    hele truc van deze pagina.

    **Het kerngetal** gaat over de ploeg van de eerste gemeten dag, en alleen
    over dagen waarop die ploeg compleet was. Een winkel die later aanschuift
    mag die reeks niet korter maken, en hoort geen nuldagen te krijgen over een
    tijd dat niemand hem telde. Toen Ekoplaza op 29 oktober 2026 meeging zou de
    reeks anders van 69 dagen naar één zijn gekrompen.

    **De tabel** geeft elke winkel zijn eigen noemer. Dat kwam ervoor in de
    plaats van wachten: met vier ketens die in drie weken aanschoven zou een
    gezamenlijk venster steeds opnieuw bij nul beginnen, en zou Ekoplaza tot
    ver in het voorjaar een voetnoot blijven. Met de kolom "dagen" erbij is het
    eerlijk — je ziet dat zijn nul over twintig dagen gaat en die van AH over
    achtentachtig."""
    if isinstance(tellingen, dict) and "dagen" in tellingen:
        dagen = tellingen.get("dagen") or {}
        seizoen_per_dag = tellingen.get("seizoen") or {}
        soorten_per_dag = tellingen.get("soorten") or {}
    else:
        dagen, seizoen_per_dag, soorten_per_dag = tellingen or {}, {}, {}
    if not dagen:
        return None

    eerste = min(dagen)
    ploeg = sorted(dagen[eerste])
    volledig = {d: v for d, v in dagen.items() if all(w in v for w in ploeg)}
    if not volledig:
        return None

    totalen = {d: sum(v.get(w, 0) for w in ploeg) for d, v in volledig.items()}
    laagste_dag = min(totalen, key=lambda d: totalen[d])

    # Elke winkel over zijn eigen gemeten dagen.
    per_winkel = []
    for w in sorted({k for v in dagen.values() for k in v}):
        eigen = sorted(d for d in dagen if w in dagen[d])
        nul = langste = lopend = 0
        for d in eigen:
            if dagen[d][w] == 0:
                nul += 1
                lopend += 1
                langste = max(langste, lopend)
            else:
                lopend = 0
        per_winkel.append({
            "winkel": w,
            "dagen": len(eigen),
            "nuldagen": nul,
            "aandeel_nul": nul / len(eigen),
            "langste_reeks": langste,
            "gemiddeld": sum(dagen[d][w] for d in eigen) / len(eigen),
        })
    te_kort = sorted(r["winkel"] for r in per_winkel
                     if r["dagen"] < CIJFERS_MINIMUM_DAGEN)
    per_winkel = [r for r in per_winkel if r["dagen"] >= CIJFERS_MINIMUM_DAGEN]
    per_winkel.sort(key=lambda x: (-x["aandeel_nul"], x["winkel"]))

    # Per maand, over de ploeg, zodat de maanden onderling vergelijkbaar zijn.
    per_maand = {}
    for d, totaal in sorted(totalen.items()):
        per_maand.setdefault(d[:7], []).append(totaal)
    maanden = [{"maand": m, "dagen": len(v), "gemiddeld": sum(v) / len(v)}
               for m, v in sorted(per_maand.items()) if len(v) >= 7]

    # Hoeveel van de verse aanbiedingen was ook van het seizoen?
    vers = sum(r.get("vers", 0) for r in seizoen_per_dag.values())
    vhs = sum(r.get("van_het_seizoen", 0) for r in seizoen_per_dag.values())
    seizoen = ({"dagen": len(seizoen_per_dag), "vers": vers, "van_het_seizoen": vhs,
                "aandeel": vhs / vers} if vers else None)

    # Welke soort stond het vaakst in de aanbieding?
    vaak = {}
    for lijst in soorten_per_dag.values():
        for s in lijst:
            vaak[s] = vaak.get(s, 0) + 1
    vaakst = [{"soort": s, "dagen": n}
              for s, n in sorted(vaak.items(), key=lambda x: (-x[1], x[0]))[:8]]

    return {
        "dagen": len(volledig),
        "van": min(volledig), "tot": max(volledig),
        "gemiddeld": sum(totalen.values()) / len(totalen),
        "laagste": totalen[laagste_dag], "laagste_datum": laagste_dag,
        "hoogste": max(totalen.values()),
        "ploeg": ploeg,
        "per_winkel": per_winkel,
        "te_kort": te_kort,
        "maanden": maanden,
        "seizoen": seizoen,
        "vaakst": vaakst,
        "soorten_dagen": len(soorten_per_dag),
    }

def _staafdiagram(per_winkel):
    """Horizontale staven: het deel van de gemeten dagen zonder bio-aanbieding.

    Dit toonde eerst het kale aantal nuldagen, met de lengte van de reeks als
    schaal. Dat kan niet meer nu elke winkel zijn eigen noemer heeft: acht
    nuldagen van DekaMarkt (van vijftien) zijn iets heel anders dan acht van
    AH (van achtentachtig). De staaf geeft dus het aandeel, en het getal
    ernaast blijft het aantal — met de noemer in de tabel eronder.

    Met de hand getekende SVG en geen bibliotheek, om dezelfde reden als de rest
    van deze site: het moet werken zonder dat er iets van buiten geladen wordt,
    en het moet in beide thema's kloppen."""
    regel_h, top = 30, 8
    hoogte = top + len(per_winkel) * regel_h + 22
    breedte, links, rechts = 480, 78, 52
    baan = breedte - links - rechts
    staven = []
    for i, r in enumerate(per_winkel):
        y = top + i * regel_h
        w = baan * r["aandeel_nul"]
        staven.append(
            f'<text x="{links - 10}" y="{y + 15}" text-anchor="end" class="d-naam">'
            f'{_html_escape(r["winkel"])}</text>'
            f'<rect x="{links}" y="{y + 4}" width="{w:.1f}" height="15" rx="3" class="d-staaf"/>'
            f'<text x="{links + w + 7:.1f}" y="{y + 16}" class="d-getal">'
            f'{r["nuldagen"]} van {r["dagen"]}</text>'
        )
    return (
        f'<svg viewBox="0 0 {breedte} {hoogte}" class="diagram" role="img" '
        f'aria-label="Aandeel gemeten dagen zonder biologische aanbieding, per supermarkt">'
        + "".join(staven)
        + f'<line x1="{links}" y1="{top}" x2="{links}" y2="{hoogte - 20}" class="d-as"/>'
        f'<text x="{links}" y="{hoogte - 5}" class="d-onder">0%</text>'
        f'<text x="{breedte - rechts}" y="{hoogte - 5}" text-anchor="end" class="d-onder">'
        f'100% van de gemeten dagen</text>'
        "</svg>"
    )

def cijferblok_html(c):
    """De inhoud tussen de merktekens op /cijfers/."""
    if not c:
        return "<p>Er is nog niet genoeg gemeten om iets te zeggen.</p>"

    hoeveel = _telwoord(len(c["ploeg"]))
    rijen = "".join(
        f"<tr><td>{_html_escape(r['winkel'])}</td>"
        f"<td class=\"getal\">{r['dagen']}</td>"
        f"<td class=\"getal\">{r['nuldagen']}</td>"
        f"<td class=\"getal\">{r['langste_reeks']}</td>"
        f"<td class=\"getal\">{_komma(r['gemiddeld'])}</td></tr>"
        for r in c["per_winkel"]
    )
    blok = (
        f'<p class="kerngetal"><strong>{_komma(c["gemiddeld"])}</strong> biologische '
        f'groente- en fruitaanbiedingen per dag, bij {hoeveel} supermarkten samen.</p>'
        f'<p>Gemeten van {_leesbare_dag(c["van"])} tot en met {_leesbare_dag(c["tot"])}: '
        f'{c["dagen"]} dagen. Op de magerste dag stonden er {c["laagste"]}, op de rijkste '
        f'{c["hoogste"]}.</p>'
        f'<h3>Dagen zonder ook maar één biologische aanbieding</h3>'
        + _staafdiagram(c["per_winkel"]) +
        f'<table class="cijfertabel"><thead><tr><th>Winkel</th>'
        f'<th class="getal">Dagen gemeten</th>'
        f'<th class="getal">Dagen op nul</th><th class="getal">Langste reeks</th>'
        f'<th class="getal">Gemiddeld per dag</th></tr></thead><tbody>{rijen}</tbody></table>'
        f'<p class="bronregel">Niet elke winkel is even lang gemeten: wie later '
        f'is aangesloten heeft een kortere reeks, en de kolom ernaast zegt hoeveel '
        f'dagen het er zijn.'
        + (f' {_html_escape(", ".join(c["te_kort"]))} staat er nog niet bij: '
           f'minder dan {CIJFERS_MINIMUM_DAGEN} gemeten dagen.'
           if c.get("te_kort") else '')
        + '</p>'
    )

    # Van het seizoen
    s = c.get("seizoen")
    if s:
        blok += (
            f'<h3>Hoeveel ervan is ook van het seizoen?</h3>'
            f'<p class="kerngetal"><strong>{round(100 * s["aandeel"])}%</strong> '
            f'van de verse aanbiedingen staat ook in de seizoenskalender van die '
            f'maand.</p>'
            f'<p>Geteld over {s["vers"]} verse aanbiedingen in {s["dagen"]} dagen. '
            f'De rest is import of groeit hier niet: mandarijnen, bananen, '
            f'citroenen, ananas. Bewerkte waar telt niet mee — een pot of een zak '
            f'gedroogd is per definitie niet van dit seizoen.</p>'
        )

    # Per maand
    if c.get("maanden") and len(c["maanden"]) >= 2:
        mrijen = "".join(
            f'<tr><td>{_leesbare_maand(m["maand"])}</td>'
            f'<td class="getal">{m["dagen"]}</td>'
            f'<td class="getal">{_komma(m["gemiddeld"])}</td></tr>'
            for m in c["maanden"]
        )
        blok += (
            f'<h3>Per maand</h3>'
            f'<table class="cijfertabel"><thead><tr><th>Maand</th>'
            f'<th class="getal">Dagen</th>'
            f'<th class="getal">Gemiddeld per dag</th></tr></thead>'
            f'<tbody>{mrijen}</tbody></table>'
        )

    # Welke soort het vaakst
    if c.get("vaakst"):
        vrijen = "".join(
            f'<tr><td>{_html_escape(v["soort"])}</td>'
            f'<td class="getal">{v["dagen"]}</td></tr>'
            for v in c["vaakst"]
        )
        blok += (
            f'<h3>Wat het vaakst in de aanbieding stond</h3>'
            f'<table class="cijfertabel"><thead><tr><th>Soort</th>'
            f'<th class="getal">Dagen</th></tr></thead><tbody>{vrijen}</tbody></table>'
            f'<p class="bronregel">Op hoeveel van de {c["soorten_dagen"]} gemeten '
            f'dagen deze soort ergens in de aanbieding stond, bij welke winkel dan '
            f'ook.</p>'
        )
    return blok


def _leesbare_maand(jjjjmm):
    """"2026-09" wordt "september 2026"."""
    try:
        jaar, maand = jjjjmm.split("-")
        return f"{_MAANDEN_NL[int(maand) - 1]} {jaar}"
    except (ValueError, IndexError):
        return jjjjmm


# Geschreven getallen tot twintig; daarboven zijn cijfers prettiger te lezen
# en is de kans op een nieuwe keten ook klein.
_TELWOORDEN = ("nul", "een", "twee", "drie", "vier", "vijf", "zes", "zeven",
               "acht", "negen", "tien", "elf", "twaalf", "dertien", "veertien",
               "vijftien", "zestien", "zeventien", "achttien", "negentien",
               "twintig")


def _telwoord(n):
    """"zes supermarkten" stond als woord in de tekst en werd onwaar op de dag
    dat Ekoplaza erbij kwam. Nu komt het uit de telling."""
    return _TELWOORDEN[n] if 0 <= n < len(_TELWOORDEN) else str(n)


def _komma(getal):
    return f"{getal:.1f}".replace(".", ",")


def _leesbare_dag(iso):
    try:
        stip = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso
    return f"{stip.day} {_MAANDEN_NL[stip.month - 1]} {stip.year}"


def schrijf_cijfers_html(dagen):
    """Vult de cijfers in het sjabloon en schrijft /cijfers/index.html.

    De prose, de methode en het voorbehoud staan in cijfers-sjabloon.html, dat
    door seizoen/bouw_paginas.py uit hetzelfde sjabloon komt als de rest van de
    site. Hier worden alleen de getallen ingevuld — net als bij index.html."""
    try:
        sjabloon = CIJFERS_SJABLOON.read_text(encoding="utf-8")
    except OSError as e:
        log.warning(f"cijfers-sjabloon.html niet leesbaar ({e}); /cijfers/ overgeslagen")
        return
    if CIJFERS_START not in sjabloon or CIJFERS_EINDE not in sjabloon:
        log.warning("Merktekens ontbreken in cijfers-sjabloon.html; overgeslagen")
        return
    c = cijfers_uit_dagtellingen(dagen)
    voor = sjabloon.index(CIJFERS_START)
    na = sjabloon.index(CIJFERS_EINDE) + len(CIJFERS_EINDE)
    nieuw = (sjabloon[:voor] + CIJFERS_START + cijferblok_html(c)
             + CIJFERS_EINDE + sjabloon[na:])
    try:
        CIJFERS_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        CIJFERS_OUTPUT.write_text(nieuw, encoding="utf-8", newline="\n")
        log.info(f"cijfers/index.html gegenereerd ({c['dagen'] if c else 0} dagen)")
    except OSError as e:
        log.warning(f"cijfers/index.html schrijven mislukt ({e})")


# Zoveel dagen van tevoren gaan we zeuren over een verlopend token. Twee weken
# is genoeg om er rustig een nieuwe te maken, en kort genoeg om niet elke dag
# een waarschuwing te zien bij een token van een jaar.
TOKEN_WAARSCHUWING_DAGEN = 14


# Vast nummer, zodat elke ronde dezelfde melding bijwerkt in plaats van er een
# nieuwe naast te zetten.
TOKEN_MELDING_ID = "bio_lijstje_github_token"


def _ha_dienst(domein, dienst, data):
    """Roept een Home Assistant-dienst aan vanuit de app.

    Zelfde weg als de sensor: via de Supervisor, met het token dat de app
    meekrijgt. Buiten de app bestaat dat token niet en gebeurt er niets.
    Mislukt het, dan is dat een logregel — een melding die niet aankomt mag de
    ronde niet breken."""
    token = (os.environ.get("SUPERVISOR_TOKEN") or "").strip()
    if not token:
        return False
    import requests

    try:
        resp = requests.post(
            f"http://supervisor/core/api/services/{domein}/{dienst}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=15, json=data,
        )
        if resp.status_code >= 300:
            log.warning(f"Melding in Home Assistant mislukt: {resp.status_code}")
            return False
        return True
    except Exception as e:
        log.warning(f"Melding in Home Assistant mislukt ({e})")
        return False


def _meld_token_in_home_assistant(dagen, vervalt):
    """Zet of haalt de melding over het verlopende token weg.

    Een waarschuwing in het log is geen waarschuwing: daar kijkt niemand uit
    zichzelf. Op 15 oktober stond de site vier dagen stil en stond de oorzaak
    al die tijd netjes in dat log. Dit zet hem in het meldingenpaneel van Home
    Assistant, waar hij blijft staan tot er een nieuw token is.

    Dezelfde melding wordt elke ronde bijgewerkt in plaats van herhaald, en
    zodra het token weer ruim geldig is verdwijnt hij vanzelf."""
    if dagen is None or dagen > TOKEN_WAARSCHUWING_DAGEN:
        _ha_dienst("persistent_notification", "dismiss",
                   {"notification_id": TOKEN_MELDING_ID})
        return
    if dagen < 0:
        titel = "Het Bio Lijstje: GitHub-token verlopen"
        tekst = (f"Het token is op {vervalt:%d-%m-%Y} verlopen. De lijst wordt wel "
                 f"opgehaald maar niet meer gepubliceerd, dus hetbiolijstje.nl "
                 f"staat stil. Maak een nieuw token en zet het in de app-opties.")
    else:
        dag = "dag" if dagen == 1 else "dagen"
        titel = "Het Bio Lijstje: GitHub-token verloopt bijna"
        tekst = (f"Over {dagen} {dag}, op {vervalt:%d-%m-%Y}. Daarna wordt de lijst "
                 f"nog wel opgehaald maar niet meer gepubliceerd. Nieuw token maken "
                 f"en in de app-opties zetten.")
    _ha_dienst("persistent_notification", "create",
               {"notification_id": TOKEN_MELDING_ID, "title": titel, "message": tekst})


def _waarschuw_bij_verlopend_token(resp):
    """GitHub geeft de vervaldatum van een fine-grained token mee in een header.

    Op 15 oktober 2026 verliep het token en stond de site vier dagen stil. Het
    stond gewoon in de voorwaarden van dat token, alleen keek niemand ernaar.
    Deze header kost niets en zegt het van tevoren.

    Niet elk token heeft hem: een classic token zonder einddatum stuurt niets
    mee, en dan gebeurt hier ook niets."""
    rauw = (resp.headers or {}).get("github-authentication-token-expiration")
    if not rauw:
        return
    try:
        # Komt binnen als "2026-11-19 12:00:00 UTC" of als ISO-tijd.
        schoon = rauw.replace(" UTC", "+00:00").replace(" ", "T", 1)
        vervalt = datetime.fromisoformat(schoon)
    except (TypeError, ValueError):
        log.info(f"Vervaldatum van het GitHub-token niet te lezen: {rauw!r}")
        return
    nu = datetime.now(vervalt.tzinfo) if vervalt.tzinfo else datetime.now()
    dagen = (vervalt - nu).days
    _meld_token_in_home_assistant(dagen, vervalt)
    if dagen < 0:
        log.warning(f"Het GitHub-token is op {vervalt:%d-%m-%Y} verlopen")
    elif dagen <= TOKEN_WAARSCHUWING_DAGEN:
        log.warning(
            f"Het GitHub-token verloopt over {dagen} "
            f"{'dag' if dagen == 1 else 'dagen'}, op {vervalt:%d-%m-%Y}. "
            f"Maak een nieuwe aan en zet hem in de app-opties, anders stopt de "
            f"site met bijwerken zonder dat de ronde faalt."
        )
    else:
        log.info(f"GitHub-token geldig tot {vervalt:%d-%m-%Y} ({dagen} dagen)")


# De tak waar de site vandaan wordt geserveerd, en de tak waar de broncode
# staat. Ze zijn bewust verschillend.
#
# Tot 12 november 2026 schreef de Pi elke ochtend drie bestanden naar main via
# de Contents API. Dat gaf drie commits per dag, en daarmee stond er na 133
# ronden een complete prijsreeks in een publieke repo: met `git log` haal je er
# per product uit wat het elke dag kostte. De prijsgeschiedenis zelf wordt
# bewust buiten de repo gehouden — artikel 7 van de API-voorwaarden staat toe
# dat we eigen waarnemingen bewaren en tonen, maar niet dat we de reeks
# doorleveren "in een publieke repository" — en langs deze weg gebeurde dat
# alsnog.
#
# Nu schrijft de Pi één commit zonder voorganger naar GITHUB_PUBLISH_BRANCH en
# overschrijft die elke ronde. Die tak heeft dus altijd precies één commit en
# draagt geen gisteren. main krijgt niets meer van de Pi en houdt alleen de
# broncode.
#
# Gevolg voor het dagelijks werk: een wijziging die je naar main pusht staat
# niet meer binnen tien minuten live, maar bij de eerstvolgende ronde. Wil je
# het meteen zien, herstart dan de app — die haalt bij het opstarten op.
GITHUB_PUBLISH_BRANCH = "site"
GITHUB_SOURCE_BRANCH = "main"


PAGES_MELDING_ID = "bio_lijstje_pages_tak"


def _controleer_pages_tak(sessie, repo):
    """Serveert GitHub Pages wel van de tak waar wij naartoe schrijven?

    Zo niet, dan slaagt het publiceren maar verandert er niets aan de site, en
    dat is de ergste soort storing: de sensor wordt ververst, de dertig uur
    worden nooit gehaald en niemand merkt iets. Precies wat er in oktober vier
    dagen gebeurde, nu met een andere oorzaak.

    Faalt de controle zelf, dan zwijgen we. Het is een extra zekering, geen
    reden om een geslaagde ronde alsnog als mislukt te bestempelen."""
    try:
        resp = sessie.get(f"https://api.github.com/repos/{repo}/pages", timeout=15)
        if resp.status_code != 200:
            return
        tak = ((resp.json() or {}).get("source") or {}).get("branch")
    except Exception:
        return
    if tak == GITHUB_PUBLISH_BRANCH:
        _ha_dienst("persistent_notification", "dismiss",
                   {"notification_id": PAGES_MELDING_ID})
        return
    tekst = (f"De app publiceert naar de tak '{GITHUB_PUBLISH_BRANCH}', maar "
             f"GitHub Pages serveert hetbiolijstje.nl van '{tak}'. Er wordt dus "
             f"wel gepubliceerd en er verandert niets aan de site. Zet in de "
             f"repo-instellingen onder Pages de bron op '{GITHUB_PUBLISH_BRANCH}'.")
    log.warning(tekst)
    _ha_dienst("persistent_notification", "create",
               {"notification_id": PAGES_MELDING_ID,
                "title": "Het Bio Lijstje: publiceert naar de verkeerde tak",
                "message": tekst})


def _gh(sessie, methode, repo, pad, **kw):
    """Eén aanroep naar de Git Data API, met een leesbare fout bij een misser."""
    url = f"https://api.github.com/repos/{repo}/{pad}"
    resp = sessie.request(methode, url, timeout=20, **kw)
    if resp.status_code >= 300:
        raise RuntimeError(f"{methode} {pad}: {resp.status_code} {resp.text[:200]}")
    return resp


def publish_to_github():
    """Zet de gegenereerde pagina's op GitHub Pages, als één commit zonder
    historie.

    Volledig optioneel: doet niets als GITHUB_TOKEN of GITHUB_REPO niet gezet
    zijn (via de app-opties, zie config.yaml — het token staat bewust niet in
    deze broncode).

    De werkwijze, in zes aanroepen: pak de boom van de bronbranch, leg daar de
    gegenereerde bestanden overheen, en hang die boom aan een commit zonder
    ouder die de publicatietak overschrijft. De site krijgt dus de broncode van
    main plus de lijst van vandaag, en de tak zelf onthoudt niets."""
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPO")
    if not token or not repo:
        # Niet ingesteld is iets anders dan mislukt: dan is de lokale pagina
        # het eindproduct en valt er niets te publiceren.
        return 0, 0

    import base64
    import requests

    totaal = len(GITHUB_PUBLISH_FILES)
    sessie = requests.Session()
    sessie.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    })

    try:
        # 1. Waar staat de broncode nu?
        ref = _gh(sessie, "GET", repo, f"git/ref/heads/{GITHUB_SOURCE_BRANCH}")
        _waarschuw_bij_verlopend_token(ref)
        bron_commit = ref.json()["object"]["sha"]
        bron_boom = _gh(sessie, "GET", repo,
                        f"git/commits/{bron_commit}").json()["tree"]["sha"]

        # 2. De gegenereerde bestanden als blobs.
        takken = []
        for rel_path in GITHUB_PUBLISH_FILES:
            lokaal = WWW_DIR / rel_path
            if not lokaal.exists():
                log.warning(f"{rel_path} bestaat niet; niet meegepubliceerd")
                continue
            inhoud = base64.b64encode(lokaal.read_bytes()).decode("ascii")
            blob = _gh(sessie, "POST", repo, "git/blobs",
                       json={"content": inhoud, "encoding": "base64"})
            takken.append({"path": rel_path, "mode": "100644",
                           "type": "blob", "sha": blob.json()["sha"]})
        if not takken:
            log.warning("Niets te publiceren: geen van de bestanden bestaat")
            return 0, totaal

        # 3. De broncodeboom met die bestanden eroverheen.
        boom = _gh(sessie, "POST", repo, "git/trees",
                   json={"base_tree": bron_boom, "tree": takken}).json()["sha"]

        # 4. Een commit zonder ouder. Dit is wat de historie wegneemt: er is
        #    geen vorige versie om naartoe te lopen.
        commit = _gh(sessie, "POST", repo, "git/commits", json={
            "message": f"Site van {datetime.now().isoformat(timespec='minutes')}",
            "tree": boom,
            "parents": [],
        }).json()["sha"]

        # 5. De publicatietak daarheen verplaatsen. Force, want de nieuwe commit
        #    is geen nakomeling van de vorige — dat is het hele punt.
        try:
            _gh(sessie, "PATCH", repo, f"git/refs/heads/{GITHUB_PUBLISH_BRANCH}",
                json={"sha": commit, "force": True})
        except RuntimeError:
            # Bestaat de tak nog niet, dan is dit de eerste keer.
            _gh(sessie, "POST", repo, "git/refs",
                json={"ref": f"refs/heads/{GITHUB_PUBLISH_BRANCH}", "sha": commit})
            log.info(f"Tak {GITHUB_PUBLISH_BRANCH} aangemaakt")
    except Exception as e:
        log.warning(
            f"Publiceren naar github.com/{repo} mislukt: {e}. "
            f"De site blijft staan op de laatst gepubliceerde versie."
        )
        return 0, totaal

    _controleer_pages_tak(sessie, repo)

    gepubliceerd = len(takken)
    if gepubliceerd == totaal:
        log.info(f"Gepubliceerd naar github.com/{repo} ({GITHUB_PUBLISH_BRANCH}): "
                 f"{gepubliceerd}/{totaal} bestanden in één commit")
    else:
        log.warning(
            f"Publiceren naar github.com/{repo} onvolledig: {gepubliceerd}/{totaal} "
            f"bestanden."
        )
    return gepubliceerd, totaal

# ---------------------------------------------------------------------------
# Gedeeld
# ---------------------------------------------------------------------------

def _is_agf(title):
    """Is dit groente of fruit, op basis van de productnaam?

    Woordgrens-check (niet kale substring-check): "ui" als kaal substring
    matchte per ongeluk ook "inlegkruisjes" (kr-UI-sjes) — een echte
    false-positive uit live-testen.

    Daarna nog een tegencheck op _NIET_AGF_PATRONEN, voor namen die wél een
    AGF-trefwoord bevatten maar geen groente/fruit zijn (thee, vruchtensap).
    Deze functie wordt door beide bronnen gebruikt, dus de uitsluiting geldt
    ook voor Folderz — waar de naam trouwens de enige informatie is."""
    if not AGF_PATTERN.search(title):
        return False
    return not any(p.search(title) for p in _NIET_AGF_PATRONEN)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def controleer_kandidaten():
    """Kijkt of een van de ketens uit KANDIDAAT_WINKELS inmiddels biologische
    groente of fruit heeft. Verandert niets aan de site; het enige doel is dat
    zo'n verandering vanzelf opvalt in plaats van dat iemand er over een half
    jaar nog eens handmatig achteraan moet.

    Faalt bewust stil: dit is een terzijde, geen reden om de ronde te laten
    klappen."""
    for store_label, retailer_slug in KANDIDAAT_WINKELS.items():
        try:
            treffers, _ = fetch_aanbiedingen_prijsprofeet(store_label, retailer_slug)
        except Exception as e:
            log.info(f"Kandidaat {store_label}: niet te controleren ({e})")
            continue
        if treffers:
            log.warning(
                f"Kandidaat {store_label} heeft nu {len(treffers)} bio AGF-actie(s) — "
                f"overweeg de keten toe te voegen aan AANBIEDINGEN_STORES: "
                + ", ".join(t["naam"] for t in treffers[:5])
            )
        else:
            log.info(f"Kandidaat {store_label}: nog steeds geen bio AGF")


def _lees_argumenten():
    """--dry-run bestaat omdat dit script lange tijd nergens te draaien was
    behalve op de Pi zelf: er stond geen Python op de laptop, en dus kwam een
    verkeerde aanname over de JSON-envelope van de API pas aan het licht toen de
    site al bijna leeg live stond. Droogdraaien schrijft niets en publiceert
    niets — het haalt op, filtert, en laat zien wat er op de pagina zou komen."""
    import argparse

    p = argparse.ArgumentParser(
        description="Haalt biologische groente- en fruitaanbiedingen op en schrijft ze weg.",
    )
    p.add_argument(
        "--dry-run", action="store_true",
        help="Niets wegschrijven, niets publiceren. Toont per winkel wat er op de site zou komen.",
    )
    p.add_argument(
        "--winkel", action="append", metavar="NAAM",
        help=("Alleen deze winkel ophalen; meerdere keren te gebruiken. Handig omdat "
              "een volledige ronde ruim drie minuten duurt. Keuze: "
              + ", ".join(AANBIEDINGEN_STORES)),
    )
    args = p.parse_args()
    if args.winkel:
        onbekend = [w for w in args.winkel if w not in AANBIEDINGEN_STORES]
        if onbekend:
            p.error(f"onbekende winkel(s): {', '.join(onbekend)}")
        # Zonder deze grens zou een echte ronde met --winkel de andere winkels
        # uit bio_prices.json gooien: het bestand wordt volledig overschreven.
        if not args.dry_run:
            p.error("--winkel kan alleen samen met --dry-run; anders wist de "
                    "gedeeltelijke ronde de andere winkels uit bio_prices.json")
    return args


def _toon_droogdraai(aanbiedingen):
    """Zelfde volgorde en indeling als de pagina, zodat je in de terminal ziet
    wat de bezoeker zou zien."""
    print()
    print("=" * 72)
    print("DROOGDRAAI — er is niets weggeschreven en niets gepubliceerd")
    print("=" * 72)
    totaal = 0
    for store_label, items in aanbiedingen.items():
        print(f"\n{store_label} — {len(items)} {'actie' if len(items) == 1 else 'acties'}")
        if not items:
            continue
        # Vers eerst, dan voorraad: dezelfde indeling als op de pagina.
        for soort in ("vers", "voorraad"):
            groep = [i for i in items if i.get("soort", "vers") == soort]
            if not groep:
                continue
            if soort == "voorraad":
                print("  -- voorraad (blik, pot, zak of vriezer) --")
            for item in groep:
                totaal += 1
                normaal = item.get("normale_prijs")
                van = f" (van {_euro(normaal)})" if normaal else ""
                korting = ""
                if normaal:
                    korting = f"  -{round((1 - item['actieprijs'] / normaal) * 100)}%"
                mits = f"  vanaf {item['vanaf']} stuks" if item.get("vanaf") else ""
                prijs = _euro(item['actieprijs'])
                print(f"  {prijs:>8}{van}{korting}{mits}  {item['naam']}")
    print(f"\nTotaal: {totaal} acties over {len(aanbiedingen)} winkels.")
    print("=" * 72)


def main():
    args = _lees_argumenten()
    if args.dry_run:
        log.info("Start bio-update (droogdraai: er wordt niets weggeschreven)...")
    else:
        log.info("Start bio-update...")

    vandaag = datetime.now().date().isoformat()
    history = load_history()

    winkels = {k: v for k, v in AANBIEDINGEN_STORES.items()
               if not args.winkel or k in args.winkel}

    aanbiedingen = {}
    winkelstatus = {}
    for store_label, (retailer_slug, folderz_slug) in winkels.items():
        items, status = fetch_aanbiedingen(store_label, retailer_slug, folderz_slug)
        aanbiedingen[store_label] = enrich_and_record_history(store_label, items, history, vandaag)
        winkelstatus[store_label] = status

    # Eén regel die zegt of deze ronde compleet was. Tot nu toe stond het
    # verschil tussen een lege winkel en een onbereikbare winkel verspreid over
    # losse waarschuwingen halverwege het log.
    kapot = {w: s for w, s in winkelstatus.items() if s != "ok"}
    if kapot:
        log.warning("Ronde niet compleet: "
                    + ", ".join(f"{w} {s}" for w, s in sorted(kapot.items())))
    else:
        log.info(f"Ronde compleet: alle {len(winkelstatus)} winkels opgehaald")

    if args.dry_run:
        # enrich_and_record_history heeft history in het geheugen bijgewerkt;
        # door hem niet op te slaan blijft de echte geschiedenis onaangeroerd.
        _toon_droogdraai(aanbiedingen)
        return

    save_history(history)

    if not any(aanbiedingen.values()):
        log.warning("Niets opgehaald bij geen enkele bron — bestaand JSON-bestand blijft staan")
        return

    resultaat = {
        "laatst_bijgewerkt": datetime.now().isoformat(),
        "aanbiedingen": aanbiedingen,
        # Per winkel "ok", "onvolledig" of "mislukt". De pagina leest dit om
        # niet "vandaag geen bio-acties bij Jumbo" te zeggen als Jumbo
        # onbereikbaar was.
        "winkelstatus": winkelstatus,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(resultaat, indent=2, ensure_ascii=False),
                           encoding="utf-8")
    log.info(f"Klaar. Geschreven naar {OUTPUT_PATH}")

    # Losstaand afgeschermd: de HTML is een extraatje bovenop de data, dus een
    # fout hierin mag het publiceren van bio_prices.json niet tegenhouden.
    try:
        schrijf_index_html(aanbiedingen, resultaat["laatst_bijgewerkt"])
    except Exception as e:
        log.warning(f"index.html genereren mislukt ({e}); vorige versie blijft staan")

    # De feed is ook een extraatje en mag de lijst evenmin tegenhouden.
    try:
        schrijf_feed(aanbiedingen, resultaat["laatst_bijgewerkt"])
    except Exception as e:
        log.warning(f"feed.xml genereren mislukt ({e}); vorige versie blijft staan")

    # Losstaand afgeschermd, net als hierboven: de cijferpagina is een extraatje
    # bovenop de lijst en mag hem niet tegenhouden.
    try:
        tellingen = werk_dagtellingen_bij(aanbiedingen, vandaag, winkelstatus)
        schrijf_cijfers_html(tellingen)
    except Exception as e:
        log.warning(f"/cijfers/ genereren mislukt ({e}); vorige versie blijft staan")

    gepubliceerd, te_publiceren = publish_to_github()

    # Alleen melden als het resultaat ook echt op de site staat. Publiceren dat
    # niet is ingesteld (0 van 0) telt als klaar: dan is de lokale pagina het
    # eindproduct. Mislukt het wel, dan blijft de sensor op de vorige tijd
    # staan, loopt de teller van dertig uur door en gaat de melding alsnog af.
    if gepubliceerd == te_publiceren:
        meld_aan_home_assistant(
            resultaat["laatst_bijgewerkt"], winkelstatus,
            sum(len(v) for v in aanbiedingen.values()),
        )
    else:
        log.warning(
            "sensor.bio_lijstje_bijgewerkt niet ververst: de nieuwe lijst staat "
            "nog niet op de site. Zo gaat de melding in Home Assistant alsnog af."
        )

    # Helemaal achteraan, want dit is een terzijde. Het stond vóór save_history
    # en publish_to_github, met het commentaar dat het de lijst niet mocht
    # vertragen — maar daar deed het precies dat: elf extra ketens ophalen
    # voordat er iets bewaard of gepubliceerd was. Bij een trage API kost dat
    # minuten, en wordt de app in die tijd herstart dan is de ronde weg.
    controleer_kandidaten()


if __name__ == "__main__":
    main()

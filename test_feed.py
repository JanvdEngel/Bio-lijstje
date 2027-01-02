#!/usr/bin/env python3
"""Controleert de RSS/Atom-feed.

    python test_feed.py

De feed is er om bezoekers een reden te geven terug te komen. Een kapotte feed
merkt niemand op tijd: een feedlezer slaat hem stil over. Dus hier.
"""

import importlib.util
import logging
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

logging.basicConfig(level=logging.WARNING)
HIER = Path(__file__).parent
spec = importlib.util.spec_from_file_location("bio", HIER / "fetch_bio_prices.py")
bio = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bio)

A = "{http://www.w3.org/2005/Atom}"
fouten = 0


def keur(wat, ok, extra=""):
    global fouten
    if ok:
        print(f"  ok    {wat}")
    else:
        fouten += 1
        print(f"  FOUT  {wat}" + (f" — {extra}" if extra else ""))


aanbiedingen = {
    "AH": [
        {"naam": "AH Biologisch Pompoen & <stukjes>", "actieprijs": 2.77, "normale_prijs": 3.69},
        {"naam": "AH Biologisch Komkommer", "actieprijs": 1.25, "normale_prijs": 1.55, "vanaf": 2},
    ],
    "Jumbo": [],
    "Lidl": [{"naam": "Bio bananen", "actieprijs": 1.49, "normale_prijs": 1.49,
              "voorwaarde": "met Lidl Plus"}],
}

print("feed")
tekst = bio.feed_xml(aanbiedingen, "2026-12-01T06:01:20.174988")
try:
    wortel = ET.fromstring(tekst)
    keur("geldige XML, ook met & en < in een productnaam", True)
except ET.ParseError as e:
    keur("geldige XML, ook met & en < in een productnaam", False, str(e))
    sys.exit(1)

entry = wortel.find(f"{A}entry")
keur("precies één item, voor vandaag", len(wortel.findall(f"{A}entry")) == 1)
keur("het id hangt aan de datum, zodat een lezer elke dag één nieuw item ziet",
     entry.find(f"{A}id").text == "tag:hetbiolijstje.nl,2026-12-01:aanbiedingen")
keur("updated heeft een tijdzone (Atom eist dat)",
     entry.find(f"{A}updated").text[-6] in "+-")
titel = entry.find(f"{A}title").text
keur("de titel telt alleen winkels mét aanbiedingen", "3 aanbiedingen bij twee winkels" in titel, titel)
inhoud = entry.find(f"{A}content").text
keur("een stapelkorting staat erbij", "vanaf 2 stuks" in inhoud)
keur("een voorwaarde staat erbij", "met Lidl Plus" in inhoud)
keur("geen 'was'-prijs als die niet hoger is", "(was €1,49)" not in inhoud)
keur("een lege winkel krijgt geen kopje", "<h3>Jumbo</h3>" not in inhoud)
keur("de link draagt een campagne, zodat GoatCounter de feed apart ziet",
     "utm_campaign=feed" in entry.find(f"{A}link").get("href"))

leeg = ET.fromstring(bio.feed_xml({"AH": []}, "2026-12-01T06:00"))
keur("een dag zonder aanbiedingen geeft een eerlijke titel",
     "vandaag niets" in leeg.find(f"{A}entry/{A}title").text)

keur("de feed wordt gepubliceerd", "feed.xml" in bio.GITHUB_PUBLISH_FILES)
voor = (HIER / "template.html").read_text(encoding="utf-8")
keur("de voorpagina verwijst ernaar voor feedlezers",
     'type="application/atom+xml"' in voor and 'href="/feed.xml"' in voor)

print()
if fouten:
    sys.exit(f"{fouten} controle(s) niet in orde")
print("de feed is in orde")

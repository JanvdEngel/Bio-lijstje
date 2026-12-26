#!/usr/bin/env python3
"""Controleert dat alles wat de engine naast zich verwacht ook in de image zit.

    python test_dockerfile.py

De Dockerfile van de app kopieert een handvol dingen naar /app. Staat er iets
niet bij, dan draait de engine gewoon door: hij leest het bestand niet, vangt
de OSError en gaat verder. Dat is met opzet — de lijst is belangrijker dan de
statistiek erover — maar het betekent ook dat zo'n gat zich niet meldt.

Dat gebeurde met seizoen_per_maand.json. De kalender stond wel in
/local_apps/bio_bord/, maar niet in de Dockerfile, dus in de container bestond
hij niet. _seizoen_van_de_maand() gaf achttien dagen lang een lege set terug en
de seizoenstelling op /cijfers/ bleef staan op 17 november terwijl de
dagtelling ernaast gewoon doorliep. Niemand die het zag, want niets klaagde.

Deze test loopt de bestanden na die de engine als buur van zichzelf opent, en
eist dat elk daarvan door een COPY-regel wordt meegenomen. Wat onder www/ valt
is gedekt door de map-COPY.
"""

import re
import sys
from pathlib import Path

HIER = Path(__file__).parent
ENGINE = HIER / "fetch_bio_prices.py"
DOCKERFILE = HIER / "hass_addon" / "Dockerfile"

fouten = 0


def keur(wat, ok, toelichting=""):
    global fouten
    if ok:
        print(f"  ok    {wat}")
    else:
        fouten += 1
        print(f"  FOUT  {wat}" + (f" — {toelichting}" if toelichting else ""))


bron = ENGINE.read_text(encoding="utf-8")
docker = DOCKERFILE.read_text(encoding="utf-8")

gekopieerd = set()
for regel in docker.splitlines():
    m = re.match(r"\s*COPY\s+(\S+)\s", regel)
    if m:
        gekopieerd.add(m.group(1))

keur("de Dockerfile heeft COPY-regels", bool(gekopieerd))

# Path(__file__).parent / "x" / "y" — pak alle literalen van zo'n keten.
buren = set()
for keten in re.findall(r'Path\(__file__\)\.parent((?:\s*/\s*"[^"]+")+)', bron):
    delen = re.findall(r'"([^"]+)"', keten)
    buren.add(delen[0])

keur("er zijn buurbestanden gevonden om na te lopen", bool(buren),
     "als dit faalt is de zoekterm verouderd, niet de Dockerfile")

for naam in sorted(buren):
    keur(f"{naam} wordt naar de image gekopieerd", naam in gekopieerd,
         f"COPY-regels: {', '.join(sorted(gekopieerd))}")

print(f"\n{fouten} fout" if fouten else "\nalles goed")
sys.exit(1 if fouten else 0)

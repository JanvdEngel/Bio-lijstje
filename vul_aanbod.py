#!/usr/bin/env python3
"""Ververst seizoen/aanbod_per_soort.json uit de dagtellingen van de Pi.

    python vul_aanbod.py                 # haalt het bestand zelf van de Pi
    python vul_aanbod.py <dagtellingen.json>
    python vul_aanbod.py ... --schrijf   # pas dan gaat het bestand om

Op elke soortpagina staat een regel die zegt op hoeveel van de gemeten dagen
die soort ergens in de aanbieding stond. Dat is het enige cijfer dat deze site
over een soort heeft en dat nergens anders bestaat, en het komt uit
dagtellingen.json op de Pi — het bestand dat fetch_bio_prices.py elke ochtend
bijwerkt.

Dat stond eerst in een losse opdracht die met de hand werd nagespeeld, en toen
die een keer niet werd nagespeeld bleef het cijfer achttien dagen hangen. Dit
script is dezelfde opdracht, maar dan opschrijfbaar.

Let op de dagen, niet op de periode. De meting heeft een gat (18 november tot
en met 4 december, toen de seizoenskalender niet in de container zat), dus
"van 22 juli tot en met vandaag" is geen 136 dagen. Het aantal gemeten dagen
is wat telt en wat de pagina's noemen.
"""

import json
import subprocess
import sys
from pathlib import Path

HIER = Path(__file__).parent
DOEL = HIER / "seizoen" / "aanbod_per_soort.json"
PI = "root@192.168.1.20"
PI_PAD = "/share/bio_bord/data/dagtellingen.json"
SLEUTEL = Path.home() / ".ssh" / "bio_bord_pi"

TOELICHTING = ("Hoe vaak elke soort in de gemeten dagen ergens in de aanbieding "
               "stond. Afgeleid uit dagtellingen.json op de Pi; ververs met "
               "vul_aanbod.py en bouw daarna de soortpagina's opnieuw.")


def van_de_pi():
    r = subprocess.run(
        ["ssh", "-i", str(SLEUTEL), "-o", "StrictHostKeyChecking=no", PI,
         f"cat {PI_PAD}"], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.exit(f"dagtellingen ophalen van de Pi mislukt: {r.stderr.strip()}")
    return json.loads(r.stdout)


def main():
    argumenten = [a for a in sys.argv[1:] if not a.startswith("--")]
    schrijven = "--schrijf" in sys.argv

    bron = (json.loads(Path(argumenten[0]).read_text(encoding="utf-8"))
            if argumenten else van_de_pi())
    soorten = bron.get("soorten") or {}
    if not soorten:
        sys.exit("geen 'soorten' in de dagtellingen; niets te verversen")

    dagen = sorted(soorten)
    per_soort = {}
    for dag in dagen:
        for s in soorten[dag]:
            per_soort[s] = per_soort.get(s, 0) + 1

    nieuw = {
        "toelichting": TOELICHTING,
        "van": dagen[0],
        "tot": dagen[-1],
        "dagen": len(dagen),
        "gemeten_maanden": sorted({int(d[5:7]) for d in dagen}),
        "per_soort": dict(sorted(per_soort.items())),
    }

    oud = {}
    if DOEL.exists():
        oud = json.loads(DOEL.read_text(encoding="utf-8"))
    print(f"  gemeten dagen  : {oud.get('dagen', 0)} -> {nieuw['dagen']}")
    print(f"  periode        : {nieuw['van']} t/m {nieuw['tot']}")
    print(f"  soorten gezien : {len(per_soort)}")
    gewijzigd = [s for s, n in nieuw["per_soort"].items()
                 if n != (oud.get("per_soort") or {}).get(s)]
    print(f"  veranderd      : {len(gewijzigd)} soorten"
          + (f" ({', '.join(gewijzigd[:8])}" +
             (", ..." if len(gewijzigd) > 8 else "") + ")" if gewijzigd else ""))

    if not schrijven:
        print("\n  niets weggeschreven; geef --schrijf om het door te voeren")
        return
    DOEL.write_text(json.dumps(nieuw, indent=1, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    print(f"\n  weggeschreven naar {DOEL}")
    print("  nu nog: python seizoen/bouw_paginas.py")


if __name__ == "__main__":
    main()

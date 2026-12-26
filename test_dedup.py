#!/usr/bin/env python3
"""Controleert welke van twee gelijke producten overblijft.

    python test_dedup.py

Eén winkel kan hetzelfde product twee keer aanleveren. Dat begon met twee
bronnen naast elkaar: PrijsProfeet schreef "Bio kastanjechampignons" en Folderz
"Bio kastanje-champignons", en die stonden allebei op de pagina. _naamsleutel
maakt ze gelijk; dit bestand gaat over wat er daarna gebeurt.

Het dedupliceren hield jarenlang de eerste die langskwam. Zolang beide bronnen
dezelfde prijs noemden viel dat niet op, maar "de eerste" is geen keuze: bij
twee bedragen onder dezelfde naam kon de duurste winnen.

En de prijs is niet het enige dat telt. EUR 1,67 bij drie stuks is lager dan
een losse EUR 1,99, maar wie er één koopt betaalt dat bedrag niet. Een
aanbieding zonder voorwaarde is dus altijd beter dan een goedkopere mét.
"""

import importlib.util
import sys
from pathlib import Path

HIER = Path(__file__).parent
spec = importlib.util.spec_from_file_location("bio", HIER / "fetch_bio_prices.py")
bio = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bio)

fouten = 0


def keur(wat, ok, toelichting=""):
    global fouten
    if ok:
        print(f"  ok    {wat}")
    else:
        fouten += 1
        print(f"  FOUT  {wat}" + (f" — {toelichting}" if toelichting else ""))


def aanb(naam, prijs, **extra):
    return dict(naam=naam, actieprijs=prijs, **extra)


print("De laagste prijs wint:")
r = bio._hou_de_beste([aanb("Bio pompoen", 1.99), aanb("Bio pompoen", 1.49)])
keur("van twee prijzen blijft de laagste over",
     len(r) == 1 and r[0]["actieprijs"] == 1.49,
     f"kreeg {[x['actieprijs'] for x in r]}")

r = bio._hou_de_beste([aanb("Bio pompoen", 1.49), aanb("Bio pompoen", 1.99)])
keur("ook als de duurste als eerste langskomt", r[0]["actieprijs"] == 1.49,
     "dit was precies de fout: de eerste won, ongeacht de prijs")


print("\nMaar een voorwaarde weegt zwaarder dan het bedrag:")
r = bio._hou_de_beste([aanb("Bio tomaat", 1.67, vanaf=3), aanb("Bio tomaat", 1.99)])
keur("een losse prijs wint van een lagere stapelprijs",
     r[0]["actieprijs"] == 1.99, f"kreeg {r[0]['actieprijs']}")

r = bio._hou_de_beste([aanb("Bio tomaat", 1.99, voorwaarde="met Lidl Plus"),
                       aanb("Bio tomaat", 2.19)])
keur("en ook van een lagere klantenkaartprijs", r[0]["actieprijs"] == 2.19,
     "zonder pas betaal je die 1,99 niet")

r = bio._hou_de_beste([aanb("Bio tomaat", 1.99, vanaf=2),
                       aanb("Bio tomaat", 1.67, vanaf=3)])
keur("met twee voorwaarden telt de prijs weer", r[0]["actieprijs"] == 1.67)


print("\nWat wel en niet hetzelfde product is:")
r = bio._hou_de_beste([aanb("Bio kastanjechampignons", 1.50),
                       aanb("Bio kastanje-champignons", 1.50)])
keur("streepje of niet is hetzelfde product", len(r) == 1,
     "het geval waarvoor _naamsleutel is gemaakt")

r = bio._hou_de_beste([aanb("Bonduelle Crispy mais bio", 1.00),
                       aanb("Bonduelle Crispy maïs bio", 1.20)])
keur("accent of niet ook", len(r) == 1 and r[0]["actieprijs"] == 1.00)

r = bio._hou_de_beste([aanb("Bio pompoen", 1.00), aanb("Bio appel", 2.00)])
keur("twee verschillende producten blijven allebei staan", len(r) == 2)

r = bio._hou_de_beste([aanb("Hak Gesneden Bonen Bio 340 g", 1.00),
                       aanb("Hak Gesneden Bonen Bio 670 g", 1.50)])
keur("twee maten onder bijna dezelfde naam blijven apart", len(r) == 2,
     "de maat staat in de naam, dus de sleutels verschillen")

keur("een lege lijst geeft een lege lijst", bio._hou_de_beste([]) == [])


print(f"\n{fouten} fout" if fouten else "\nalles goed")
sys.exit(1 if fouten else 0)

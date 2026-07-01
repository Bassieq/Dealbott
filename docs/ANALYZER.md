# Analyzer

## Overzicht

De DealBot analyzer is volledig regel- en data-gedreven. Er wordt geen AI, LLM of dealscore gebruikt in deze stap. De analyzer leest advertentietekst, herkent scooter- en setuptermen en trekt daarna technische conclusies uit JSON-bestanden.

De analyzer werkt in drie lagen:

1. Catalogusmatching
2. Knowledge-base interpretatie
3. Presentatie naar Telegram

De implementatie zit in src/dealbot/services/ad_analyzer.py.

## Architectuur

### 1. Catalogus

Het bestand src/dealbot/data/parts_catalog.json bevat de ruwe zoektermen voor:

- scooters
- motorblokken
- cilinderinhouden
- onderdelen per categorie
- onderhoudstermen
- revisietermen
- schadecategorieen
- ontbrekende onderdelen

De catalogus bepaalt vooral wat er letterlijk herkend kan worden in advertentietekst.

### 2. Knowledge base

Het bestand src/dealbot/data/knowledge_base.json bevat de technische kennislaag.

Daarin staan:

- onderdelen met metadata
- presets voor herbruikbare kennis
- complete buildregels
- setup-profielen
- revisiestatusregels
- standaard controlepunten per onderdeeltype
- inconsistentieregels

Hier wordt bepaald wat een onderdeel betekent, niet alleen of het is genoemd.

### 3. Analyzerlogica

De analyzer:

- bouwt een tekst-haystack uit titel, omschrijving en extra velden
- matcht termen uit de catalogus met woordgrenzen
- groepeert gevonden onderdelen per categorie en merk
- verrijkt gevonden onderdelen met knowledge-base metadata
- bepaalt setupklasse, revisiestatus, technische beoordeling, ontbrekende informatie en conclusie

## Matching

### Woordgrenzen

De analyzer gebruikt token-gedreven regexpatronen. Daardoor worden losse termen zoals Runner niet gematcht in niet-relevante woorden zoals runner-up of zipper.

### Specifieke termen winnen

Lange en specifieke termen worden eerder gematcht dan generieke termen. Daardoor wint Malossi Sport van Malossi.

### Matchconfidence

Onderdelen krijgen hoge confidence. Merknamen zonder specifiek onderdeel krijgen lagere confidence.

## Catalogus uitbreiden

Gebruik src/dealbot/data/parts_catalog.json als je nieuwe termen herkenbaar wilt maken.

Voorbeelden:

- nieuwe scooternaam toevoegen aan sections.scooters.terms
- nieuw bloktype toevoegen aan sections.engine_blocks.terms
- nieuwe uitlaat toevoegen aan sections.parts.groups.Uitlaten
- nieuwe schade-indicatie toevoegen aan sections.damage.groups.Elektrisch

Zonder catalogusentry kan een onderdeel niet direct uit advertentietekst worden herkend.

## Knowledge base uitbreiden

Gebruik src/dealbot/data/knowledge_base.json als je wilt bepalen wat een gevonden onderdeel technisch betekent.

Per onderdeel kun je onder meer vastleggen:

- brand
- type
- class of klasse
- quality
- tier
- recommended_exhausts
- recommended_carbs
- recommended_variators
- carb_range
- expected_top_speed
- expected_use
- maintenance_checks
- conclusion

### Presets

Voor veel onderdelen wordt een preset gebruikt. Dat voorkomt herhaling.

Voorbeeld:

- meerdere sportcilinders kunnen dezelfde preset delen
- meerdere race-uitlaten kunnen dezelfde controlepunten delen
- meerdere carburateurs kunnen dezelfde toepassingsklasse delen

Als je een nieuw onderdeel toevoegt dat op een bestaand patroon lijkt, voeg dan meestal alleen een nieuwe part-entry met brand en preset toe.

## Merken uitbreiden

Voeg nieuwe merken op twee plekken toe:

1. src/dealbot/data/parts_catalog.json in brands
2. src/dealbot/data/knowledge_base.json als brand op de relevante parts

De merkweergave in Telegram gebruikt daarna automatisch de analyzer-groepering.

## Scooters uitbreiden

Voeg nieuwe modellen toe aan sections.scooters.terms in src/dealbot/data/parts_catalog.json.

Voor deze codebase blijven Piaggio Zip SP en Piaggio/Gilera-scooters de primaire voorbeelden en testdata.

## Setupregels uitbreiden

Gebruik in src/dealbot/data/knowledge_base.json:

- builds voor herkenning van complete combinaties
- setup_profiles voor buildclassificatie

Een setup_profile bevat typisch:

- name
- label
- priority
- required_parts_any
- requirements per onderdeelcategorie
- min_categories
- summary
- conclusion

De analyzer pakt het profiel met de hoogste prioriteit dat matcht.

## Revisieregels uitbreiden

Gebruik revision_statuses in de knowledge base.

Elke regel bevat:

- name
- priority
- required_count
- phrases

Zo kan Complete revisie zwaarder wegen dan Deelrevisie.

## Controlepunten uitbreiden

Controlepunten kunnen uit twee bronnen komen:

1. specifiek onderdeel via maintenance_checks of checks
2. standaard per onderdeeltype via defaults.checks_by_type

Gebruik onderdeel-specifieke checks als een onderdeel eigen risico's heeft.

Voorbeelden:

- Malossi Sport: vraag naar zuiger en compressie
- BGM krukas: controleer krukasspeling
- Yasuni R: controleer deuken en scheuren
- PWK21: vraag naar sproeier en afstelling

## Voorbeelden

### Sportsetup

Advertentie noemt:

- Malossi Sport
- PWK21
- Yasuni R
- Malossi Multivar

Resultaat:

- buildclass Sportsetup
- complete build Complete sportsetup
- positieve technische beoordeling
- straatgerichte conclusie

### Race setup

Advertentie noemt:

- Malossi MHR
- PWK28
- Yasuni C21
- Overrange

Resultaat:

- buildclass Race
- racegerichte conclusie
- extra controle op krukas of afstelling als informatie ontbreekt

### Incomplete advertentie

Advertentie noemt:

- PWK21
- Yasuni R

Resultaat:

- ontbrekende informatie: cilinder ontbreekt
- technische conclusie blijft terughoudend
- Telegram toont dit onder opmerkingen en technische conclusie

## Data-driven ontwerp

Het doel is dat toekomstige uitbreiding vooral in JSON gebeurt.

In de meeste gevallen hoef je alleen dit te doen:

1. term toevoegen aan parts_catalog.json
2. kennis toevoegen aan knowledge_base.json

Pas Python alleen aan als er echt een nieuw analysetype nodig is.

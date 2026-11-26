# Lezen: al je kranten op één plek

**Lezen** (menu *Persoonlijk*) voegt de artikelen van je kranten, nieuwssites en
nieuwsbrieven samen in één lijst en zet de interessantste artikelen bovenaan. Open een
artikel om het in BONK te lezen. Als de krant geen toegang geeft, zie je de intro, de
reden en een link naar het artikel.

## Kranten kiezen

Ga naar **Instellingen › Lezen** (of *Meer › Kranten en interesses beheren* op de pagina
Lezen).

- **Kranten toevoegen**: de vaste lijst van de eigenaar, per krant met openbare feed (op
  23-11-2026 opgehaald en gecontroleerd; AI Report op 24-11-2026):
  - *Betaalde abonnementen* (“Ik heb een abonnement” staat standaard aan): Financial Times,
    Het Financieele Dagblad (FD), Follow the Money, de Volkskrant (ook Nieuws & achtergrond,
    Opinie en Economie) en AD.
  - *Gratis*: AT5, NOS (ook Binnenland, Buitenland, Economie en Politiek), NOS Teletekst,
    RTV Utrecht, NU.nl en AI Report.
- **NOS Teletekst** heeft geen RSS. BONK gebruikt de openbare paginagegevens die nos.nl zelf
  voor Teletekst gebruikt (`teletekst-data.nos.nl/json/<pagina>`): de koppen van pagina 101
  met hun nieuwspagina, de volledige kop en de eerste regels als intro. *Openen* gaat naar
  nos.nl/teletekst. Een paginanummer krijgt later een ander verhaal; daarom telt de kop mee
  in de identiteit van een Teletekst-artikel.
- **Eigen feed of site**: plak het adres van een RSS- of Atom-feed, of van de website. BONK
  zoekt dan de feed die de site aankondigt (`<link rel="alternate">`).
- **Nieuwsbrieven uit je mail**: krijg je de ochtendbrief van je krant per mail, geef dan de
  afzender (`ochtend@krant.nl`) of het domein (`@krant.nl`) op en kies de mailbox. BONK haalt
  de links naar artikelen op de site van de krant uit de nieuwsbrief. Koppel je mailbox eerst
  in Communicatie.
- Per bron: **naam**, **aan/uit**, een **sectie** (anders uit de feed) en
  **Ik heb een abonnement**. Artikelen uit je abonnementen tellen zwaarder mee en openen
  standaard bij die krant als meerdere kranten hetzelfde verhaal brengen.

## Inloggen bij een krant

- Vouw een betaalde krant uit in **Instellingen › Lezen**. Kies **Login instellen** en
  vul het e-mailadres en wachtwoord van je eigen abonnement in. De Volkskrant en AD
  gebruiken dezelfde DPG-login. Gratis bronnen hebben geen login nodig.
- Met **Inloggen testen** zie je of de krant de login accepteert. Bij een captcha of
  tweestapsverificatie zie je **Extra controle nodig** en open je het artikel op de
  krantensite. DPG kan geautomatiseerd inloggen blokkeren. Financial Times kan
  hCaptcha vragen en artikelpagina’s achter een botcontrole plaatsen. Bij deze controles
  blijven de intro en link beschikbaar.
- BONK bewaart inloggegevens, sessiecookies en artikeltekst eigenaargebonden en
  versleuteld. Een verlopen sessie wordt zo nodig vernieuwd. **Login verwijderen**
  wist de login en cookies. De privacy-export vermeldt per uitgever alleen dat een
  login is ingesteld.

## Nieuwsbrieven en afbeeldingen

- Mail blijft **alleen-lezen**: niets wordt gemarkeerd, verplaatst of verwijderd. BONK volgt
  geen kliklinks in nieuwsbrieven (dan zou de krant een klik registreren); een link telt
  alleen als hij naar de site van de krant wijst of dat adres zichtbaar meedraagt. Persoonlijke
  parameters in nieuwsbrieflinks worden weggelaten.
- Afbeeldingen in de leesweergave lopen via BONK. Daarvoor worden geen krantenlogins of
  sessiecookies gebruikt.

## Ophalen

- De geplande taak (`python -m app.cli run-jobs`) haalt elke bron op die langer dan 25
  minuten niet is opgehaald. Laat de taak elk half uur draaien voor verse koppen.
- **Nu verversen** op de pagina haalt alle bronnen direct op (niet vaker dan eens per 20
  seconden).
- De geplande taak probeert de top 30 van **Voor jou** en bewaarde artikelen aan te
  vullen. Een run probeert hooguit 60 artikelen en maximaal zes per domein. Open een
  artikel, kies **Later lezen** of gebruik **Volledige tekst ophalen** om tussendoor
  tekst op te halen. Na een dag met mislukte inlogpogingen krijg je een melding.
- BONK gebruikt ETag/Last-Modified, wacht maximaal 10 seconden per site, haalt hooguit 3 MB
  per feed op en stuurt hooguit 4 keer door. Alleen `http`/`https` naar openbare adressen
  op poort 80/443: interne en lokale netwerken (zoals `127.0.0.1`, `10.x`, `192.168.x`,
  `localhost`) worden geweigerd, ook na een doorverwijzing of een wisselend DNS-antwoord.
- **Dubbel**: hetzelfde adres (zonder `utm_`- en andere trackingparameters, met of zonder
  `www.`) wordt één artikel. Verhalen over hetzelfde nieuws bij verschillende kranten worden
  op titel herkend en als één verhaal met meerdere bronnen getoond.
- Artikelen en hun tekst worden na **30 dagen** opgeruimd. Artikelen bij **Later lezen**
  blijven staan, ook als je de bron verwijdert.
- De status per bron staat in Instellingen › Lezen en samengevat in Instellingen ›
  Integraties.

## Voor jou: waarom staat iets bovenaan?

Er draait geen taalmodel op de server; de volgorde is een uitlegbare optelsom die met de tijd
afneemt (halveert na ongeveer 18 uur, bij achtergrondstukken na 36 uur). Elk artikel toont
kort waarom het hoog staat:

| Reden | Wanneer |
| --- | --- |
| *Bij 4 kranten* | Meerdere bronnen brengen hetzelfde verhaal |
| *Past bij: AI, economie* | Je eigen interesses komen voor in titel, intro, sectie of onderwerpen |
| *Van een bron die je vaak leest* / *Je leest vaak over …* | Geleerd uit wat je opent en bewaart |
| *Bovenaan bij NRC* | Bij de eerste drie artikelen van een feed |
| *Achtergrond of analyse* | Opinie, analyse, interview, verdieping en dergelijke secties |
| *Uit je abonnement* | De bron heeft *Ik heb een abonnement* |
| *Net verschenen* | Minder dan twee uur oud |

**Leren**: openen, *Later lezen* en *Markeer gelezen* tellen positief mee voor de bron, de
sectie en de onderwerpen van het artikel; verbergen licht negatief. **Minder hiervan** kiest
de krant, de sectie of het onderwerp, verlaagt dat flink en verbergt het verhaal. Onder
**Wat BONK heeft geleerd** in Instellingen › Lezen zie je de sterkste voorkeuren en kun je ze
één voor één of allemaal vergeten.

**Interesses en Liever niet**: in Instellingen › Lezen vul je onderwerpen in die hoger moeten
(bijvoorbeeld *AI*, *klimaat*) en onderwerpen die uit Voor jou moeten verdwijnen
(bijvoorbeeld *voetbal*). Korte woorden matchen als heel woord, langere ook als begin van een
woord (*econom* vindt *economische*).

## Weergaven en bediening

- **Voor jou** (gerangschikt, ongelezen, laatste drie dagen), **Nieuwste**, **Per krant**,
  **Later lezen** en **Gelezen**. Tabblad, zoekterm en gekozen krant staan in het adres.
- Elke kaart: titel, bron(nen), tijd, sectie, intro, een kleine afbeelding, de redenen en de
  knoppen **Lezen** of **Kies krant**, **Later lezen**, **Markeer gelezen** en
  **Minder hiervan**. Gelezen en Later lezen gelden voor het hele verhaal (alle kranten),
  met *Ongedaan maken* in de melding.
- De titel opent de leesweergave voor de standaardkrant. Met **Kies krant** kies je
  een andere bron voor hetzelfde verhaal. Met **Openen op de site** ga je naar de
  krant. Sluit de leesweergave met **Escape**. BONK leert van de bron die je bij de
  eerste keer openen kiest.
- **Minder hiervan** biedt de beschikbare krant, sectie en het onderwerp in een venster
  dat je ook op smalle schermen kunt bedienen.
- **Zoeken** gebruikt slim zoeken: woorden in titel, intro, krant, sectie of auteur, en een
  datum of periode (`23-11-2026`, `nov 2026`) op de publicatiedatum.

## Nog niet gebouwd

- Een knop *Samenvatten met AI-assistent* (top 5 van vandaag via het lokale model in de
  browser). De score op de server werkt zonder.
- Een KPI-blok op het Overzicht. De API (`GET /api/reading/summary`) geeft het aantal
  aanbevolen artikelen van de afgelopen dag en de top drie al terug.

## Voor ontwikkelaars

- Backend: [`backend/app/reading`](../backend/app/reading) — `net.py` (veilige download),
  `feeds.py` (RSS/Atom en ontdekken), `newsletters.py` (links uit mail), `store.py` (opslaan,
  verhalen, opruimen), `score.py` (rangorde en leren), `job.py` (ophalen), `router.py` (API
  onder `/api/reading`), `catalog.py` (vooraf ingevulde feeds), `teletext.py` (NOS
  Teletekst).
- Tabellen: `reading_sources`, `reading_articles`, `reading_profiles` (migratie
  `0074_reading`) en `reading_logins` plus de versleutelde artikeltekst (migratie
  `0079_reading_fulltext`). Stel `READING_ENCRYPTION_KEY` in op 32 willekeurige bytes in
  URL-veilige base64. Zonder die sleutel gebruikt BONK HKDF met `SECRET_KEY` of het
  databasewachtwoord als dat minimaal 32 tekens telt. Bewaar de sleutelbron ook bij
  het terugzetten van een back-up.
- Frontend: [`reading-workspace.tsx`](../frontend/src/components/reading-workspace.tsx),
  [`reading-settings.tsx`](../frontend/src/components/reading-settings.tsx),
  [`lib/reading.ts`](../frontend/src/lib/reading.ts), stijl in `app/reading.css`.
- Voeg alleen feeds aan de catalogus toe die de uitgever openbaar aanbiedt en die je zelf
  hebt opgehaald.

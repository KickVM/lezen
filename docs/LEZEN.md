# Lezen: al je kranten op één plek

**Lezen** voegt de artikelen van je kranten, nieuwssites (inclusief NOS Teletekst) en
nieuwsbrieven samen in één lijst en zet de interessantste artikelen bovenaan. Open een
artikel om het in Lezen te lezen. Als de krant geen toegang geeft, zie je de intro, de
reden en een link naar het artikel.

## Account en toegang

Lezen heeft geen openbare registratie. Accounts worden beheerd via de backend-CLI:

```bash
python -m app.cli create-user --email lezer@voorbeeld.nl --name "Voorbeeld"
python -m app.cli reset-password --email lezer@voorbeeld.nl
python -m app.cli list-users
python -m app.cli delete-user --email lezer@voorbeeld.nl
```

`create-user` en `reset-password` vragen het wachtwoord twee keer zonder het te tonen. Voor
scripts leest `--password-stdin` de eerste regel van stdin. `--password` werkt nog, maar zet het
wachtwoord in de shellgeschiedenis en de proceslijst. Wachtwoorden zijn 10 tot 500 tekens, net als
in de app; e-mailadres (hooguit 254 tekens) en naam (hooguit 120) worden vooraf gecontroleerd.

Authenticatie werkt met Argon2id-wachtwoordhashes, een `HttpOnly`-sessiecookie,
`Origin`-controle op mutaties en rate limiting op inloggen en wijzigingen. Via
**Instellingen › Account** kun je je wachtwoord wijzigen (dat trekt ook widgetcodes in), een privacy-export in JSON
downloaden of uitloggen.

Je kunt hoofdletterongevoelig inloggen met je e-mailadres of met een korte gebruikersnaam
die de beheerder aan een bestaand account koppelt. Stel voor die koppeling de optionele
backendvariabele `LOGIN_ALIASES=lezer=lezer@voorbeeld.nl` in via `.env` voor lokale Compose,
`.env.nas` op de NAS of de backendvariabelen op Railway. Meerdere koppelingen kunnen
komma-gescheiden met `alias=e-mailadres` of `alias:e-mailadres`, of als JSON-object.
De gebruikersnaam en het e-mailadres delen dezelfde limiet voor inlogpogingen.

Inlogpogingen zijn begrensd per adres (20 per 5 minuten), per adres en account (10 per
5 minuten) en per account over alle adressen samen (100 per uur). Een onbekend of uitgeschakeld
account doorloopt dezelfde wachtwoordcontrole als een fout wachtwoord. Achter een proxy die het
bezoekersadres in een eigen kop zet, stel je `CLIENT_IP_HEADER` in (achter een Cloudflare-tunnel
`CLIENT_IP_HEADER=cf-connecting-ip`); dan telt alleen die kop en niet een door de bezoeker
meegestuurde `X-Forwarded-For`. Zonder deze variabele geldt het eerste adres uit
`X-Forwarded-For`. Verlopen tellers worden elke minuut opgeruimd.

## Centrale login (Bonkbox Start)

Naast het eigen formulier kan de inlogpagina een knop **Inloggen met Bonkbox Start** tonen. Eén
keer inloggen op Start geldt dan ook voor Lezen. Lezen maakt daarna een eigen sessie, net als bij
het eigen formulier; er is geen gedeelde cookie. Het eigen formulier blijft altijd werken.

- **Verloop**: `/auth/sso/start?next=/pad` (frontend-rewrite naar `/api/auth/sso/start`) zet een
  ondertekende state-cookie (`__Host-lezen-sso`, 5 minuten, `HttpOnly`, `SameSite=Lax`) en stuurt
  door naar `<Start>/sso/authorize?app=lezen&state=…`. Start stuurt terug naar het vaste adres
  `/auth/sso/callback?ticket=…&state=…`. De cookie bewaart tot drie lopende pogingen (twee
  tabbladen tegelijk storen elkaar niet); een antwoord besteedt alleen de eigen poging, een
  onbekende state laat de cookie ongemoeid.
- **Controle** (`app/auth/sso.py`, `verify_ticket`): formaat `v1.<payload>.<sig>` en hooguit 2048
  tekens, HMAC-SHA256 met de eigen sleutel (tijdconstant), `aud` = `lezen`, `state` gelijk aan
  het adres én de state-cookie, `iat`/`exp` gehele getallen met `exp ≥ nu`, `iat ≤ nu + 5` en
  `exp − iat ≤ 60`, `jti` niet eerder gebruikt (in het geheugen tot `exp`), en `sub` staat
  uitdrukkelijk in `SSO_USER_MAP` bij een actief account. Er wordt nooit een account aangemaakt.
  Daarna een gewone sessie en een `303` naar het interne pad uit de state-cookie (alles wat niet
  met één `/` begint, wordt `/`). Inlog- en callbackantwoorden hebben `Cache-Control: private,
  no-store`. Alleen mislukte callbacks tellen mee in de inlogbegrenzing per adres (geslaagde
  niet); bij een blokkade noemt de inlogpagina de wachttijd (`?wacht=<minuten>`, ook in de
  429-melding van het formulier met `Retry-After`). Na een mislukte poging vanuit een
  widgetlink gaat alleen een gecontroleerd artikel-id mee (`&artikel=<uuid>`), zodat inloggen
  daarna het artikel opent. Te lange velden geven dezelfde terugkeer, geen 422. Een nieuwe login
  (Start of wachtwoord) in dezelfde browser vervangt de sessie die die browser nog had.
- **Logs**: de backend start Uvicorn met `--no-access-log` (Dockerfile), zodat ticket en state uit
  het callbackadres nooit in een toegangslog komen; de applicatie logt alleen de reden.
- **Knop**: alleen als Start is ingesteld en `/sso/health` binnen 2 seconden `200` geeft (eens per
  minuut gecontroleerd, `GET /api/auth/sso/status`), en niet in de beginscherm-app van de iPhone
  (die heeft eigen cookies; daar alleen het eigen formulier). Na een mislukte poging toont de
  inlogpagina een melding (`?sso=mislukt`, `geen-account`, `te-vaak`, `uit`).
- **Uitloggen** in Lezen wist alleen de eigen sessie. De inlogpagina meldt dat je met de knop direct
  weer binnenkomt zolang je op Start bent ingelogd. Lezen gaat pas naar de inlogpagina als de
  server het uitloggen bevestigt (of de sessie al weg was); bij een storing blijft de pagina staan
  met een melding (`logout` in `lib/session.ts`).
- **Widget en codes**: de widgetcodes (`lzw_…`) en de widget veranderen niet en hebben niets met
  Start te maken.
- **Instellingen** (backend, buiten Git): `SSO_START_URL=https://start.bonkbox.nl`,
  `SSO_TICKET_KEY` (64 hex-tekens, de eigen sleutel voor `lezen`) of `SSO_TICKET_KEY_FILE` (pad
  naar een bestand met rechten 600) en `SSO_USER_MAP=<naam op Start>:<e-mailadres of id van het
  Lezen-account>`. Ontbreekt een van de drie, dan staat de centrale login uit.
- **Testen**: `backend/tests/test_sso.py` bevat de testvector van het ontwerp en de testgevallen
  (geldig ticket, hergebruik, login-CSRF, verkeerde sleutel/`aud`/tijd/`sub`, onveilige `next`,
  Start onbereikbaar, uitgeschakeld) met zelf ondertekende tickets en een testsleutel.

## Kranten kiezen

Ga naar **Instellingen** (of *Meer › Instellingen* op de hoofdpagina).

- **Kranten toevoegen**: vaste catalogus met gecontroleerde openbare feeds:
  - *Betaalde abonnementen* (“Ik heb een abonnement” staat standaard aan): Financial Times,
    Het Financieele Dagblad (FD), Follow the Money, de Volkskrant (ook Nieuws & achtergrond,
    Opinie en Economie) en AD.
  - *Gratis*: AT5, NOS (ook Binnenland, Buitenland, Economie en Politiek), NOS Teletekst,
    RTV Utrecht, NU.nl, AI Report en Tech Policy Press (Engelstalig, internationaal technologiebeleid).
- **NOS Teletekst** heeft geen RSS. Lezen gebruikt de openbare paginagegevens van nos.nl
  (`teletekst-data.nos.nl/json/<pagina>`): de koppen van pagina 101 met hun nieuwspagina,
  de volledige kop en de eerste regels als intro. *Openen op de site* gaat naar
  `nos.nl/teletekst`. Omdat een paginanummer later een ander verhaal krijgt, telt de kop
  mee in de identiteit van een Teletekst-artikel.
- **Eigen feed of site**: plak het adres van een RSS- of Atom-feed, of van de website. Lezen
  zoekt dan de feed die de site aankondigt (`<link rel="alternate">`).
- **Nieuwsbrieven uit je mail**: koppel onder **Instellingen › Mailboxen voor nieuwsbrieven**
  een IMAP-mailbox (alleen-lezen via SSL/TLS, bijvoorbeeld met een app-wachtwoord). Geef
  daarna bij *Nieuwsbrieven uit je mail* de afzender (`ochtend@krant.nl`) of het domein
  (`@krant.nl`) op en kies de mailbox. Lezen haalt uitsluitend artikellinks naar de site
  van de krant op.
- Per bron: **naam**, **aan/uit**, een **sectie** (anders uit de feed) en
  **Ik heb een abonnement**. Artikelen uit je abonnementen tellen zwaarder mee en openen
  standaard bij die krant als meerdere kranten hetzelfde verhaal brengen.
- **Altijd tonen in Voor jou** (per bron, in de uitgeklapte bron onder Instellingen, of via
  *Altijd tonen van {bron}* in het "…"-menu van een kaart): voor een bron die weinig publiceert
  en die je nooit wilt missen, zoals een wekelijkse nieuwsbrief. Zie *Altijd tonen* hieronder.
  Een bron met deze instelling krijgt in Instellingen het label *Altijd tonen*.

## Kranten die in de eigen app openen

Een artikel van de Volkskrant, AD of FT dat Lezen niet zelf kan ophalen (`opens_externally`) opent
in de eigen krantenapp of browser:

- Brengt ook een leesbare krant (NOS, FD, …) hetzelfde verhaal, dan wordt die de hoofdbron en
  opent het artikel in Lezen. In *Per krant → Volkskrant* blijft de Volkskrant de kop, maar de
  knop wordt *Lezen via NOS*.
- Anders is de kop van de kaart een gewone link (`target="_blank"`) met een klein pijltje in de
  metaregel, en heet de eerste optie in het "…"-menu **Open in {krant}**. Zo kan iOS de krantenapp
  via Universal Links openen; Lezen onthoudt wel dat je het artikel opende.
- *Kies krant* markeert bronnen die extern openen met *Opent in app/browser*.
- In Teletekst lees je eerst het korte stuk; daaronder staat *> Volledig artikel*
  (eventueel met de krant erbij) of *> Open in {krant}*, en de cyaan fastext-knop *Artikel*.
- Een volledig opgehaald (gratis) artikel geldt als leesbaar. Een extern artikel dat toch in het
  leesvenster opent, toont een knop *Open in {krant}-app / site* en geen *Volledige tekst ophalen*.

## Inloggen bij een krant

- Vouw een betaalde krant uit in **Instellingen**. Kies **Login instellen** en vul het
  e-mailadres en wachtwoord van je eigen abonnement in (FD en Follow the Money). Gratis
  bronnen hebben geen login nodig. Onder elke krant staat een korte toelichting.
- **De Volkskrant, AD (DPG Media) en Financial Times** blokkeren automatisch inloggen. Bij
  deze kranten staat **Opent in eigen app** en zijn *Login instellen*, *Login wijzigen* en
  *Inloggen testen* verborgen; alleen *Login verwijderen* blijft als er nog een eerder
  opgeslagen login staat. Ook de backend weigert voor deze kranten opslaan en testen van een
  login (409) en gebruikt een eerder opgeslagen login of sessiecookie niet meer bij het ophalen.
  Gratis DPG-artikelen leest Lezen wel zelf.
- Met **Inloggen testen** zie je of de krant de login accepteert. Bij een captcha,
  tweestapsverificatie of botcontrole zie je **Extra controle nodig** en open je het
  artikel op de krantensite. Lezen omzeilt geen captcha's of botcontroles; de intro en link
  blijven altijd beschikbaar.
- Lezen bewaart krantenlogins, sessiecookies, IMAP-wachtwoorden en artikeltekst
  eigenaargebonden en versleuteld met AES-GCM. Een verlopen sessie wordt zo nodig vernieuwd.
  **Login verwijderen** wist de login en cookies. De privacy-export vermeldt per uitgever
  alleen dat een login is ingesteld en bevat nooit wachtwoorden, cookies of versleutelde
  artikeltekst.

## Nieuwsbrieven en afbeeldingen

- Mail blijft **alleen-lezen** (IMAP `EXAMINE`): niets wordt gemarkeerd, verplaatst of
  verwijderd. Lezen volgt geen kliklinks in nieuwsbrieven (dan zou de krant een klik
  registreren); een link telt alleen als hij naar de site van de krant wijst of dat adres
  zichtbaar meedraagt. Klikdiensten op een subdomein van de krant (`email.`, `links.`, `click.`
  en dergelijke) of met een doorverwijspad (`/r/`, `/c/`, `/ls/click`) tellen nooit; een ander
  subdomein alleen met een artikelslug in het pad (`article_host` in `reading/newsletters.py`).
  Een kapotte link slaat alleen die link over. Persoonlijke parameters in nieuwsbrieflinks
  worden weggelaten.
- Lezen verbindt met de mailserver via het IP-adres dat bij de controle openbaar bleek (en
  controleert het adres na het verbinden opnieuw); het certificaat wordt gecontroleerd op de
  servernaam. Een server op poort 143 zonder STARTTLS wordt geweigerd, nooit platte tekst.
  Per nieuwsbrief haalt Lezen hooguit de eerste 3 MB op, ook als er grote bijlagen in zitten.
  Een afzender met letters met accenten kan de mailserver niet zoeken; gebruik dan het domein.
- Afbeeldingen in de leesweergave lopen via de Lezen-backend zonder krantenlogins of
  sessiecookies mee te sturen. Het proxyadres bevat `?v=` met een korte vingerafdruk van het
  originele adres (`image_version`): een nieuwe foto op dezelfde plek (ververst liveblog) krijgt
  een nieuw adres, een verouderd adres geeft 404. De lijst vraagt met `size=thumb` (kortste
  zijde 264 px) of `size=lead` (1200 px breed) een kleinere WebP-kopie; een kleiner origineel
  blijft ongewijzigd (`resized` in `router.py`, `sizedImage` in `lib/reading.ts`). De kopfoto
  leest alleen het fotoadres, niet de versleutelde tekst.
- De lezer toont een kopfoto één keer als dezelfde foto aan het begin van de tekst staat.
  Lezen herkent ook formaatvarianten, kiest de grotere versie als de breedtes bekend zijn
  en behoudt het bijschrift. Dit geldt ook voor eerder opgehaalde artikelen.

## Ophalen en geplande taak

- De geplande taak (`python -m app.cli run-jobs`) haalt elke bron op die langer dan 25
  minuten niet is opgehaald. Laat de taak elk half uur draaien voor verse koppen.
- Per bron houdt een lease van vijf minuten de geplande taak en **Nu verversen** uit elkaars
  vaarwater. Het einde van de lease is ook de identiteit van de ronde (`job.py`): een ronde slaat
  alleen op zolang de bron nog haar eigen lease draagt en aan staat. Een trage ronde overschrijft
  zo nooit de cursor of ETag van een nieuwere; een bron die tijdens het ophalen is gepauzeerd
  bewaart niets van die ronde. Een gecorrigeerd nieuwsbriefdomein zet site, cursor en lease
  terug, zodat de bron meteen opnieuw wordt opgehaald.
- **Nu verversen** op de pagina haalt alle bronnen direct op (niet vaker dan eens per 20
  seconden).
- **Terug in de app**: stond Lezen minstens tien minuten op de achtergrond (bijvoorbeeld de
  beginschermapp op de iPhone), dan werkt Lezen bij terugkeer de lijst stil bij met wat de
  geplande taak inmiddels heeft opgehaald (`reloadOnReturn` in `lib/reading.ts`). De
  scrollpositie en een open artikel blijven staan; de bronnen worden niet opnieuw opgehaald.
- De geplande taak vult de top 30 van **Voor jou** en bewaarde artikelen aan met volledige
  tekst (maximaal 60 artikelen per run en maximaal 6 per domein). Open een artikel, kies
  **Later lezen** of gebruik **Volledige tekst ophalen** om tussendoor tekst op te halen.
- Lezen gebruikt `ETag`/`Last-Modified`, wacht maximaal 10 seconden per site, haalt
  hooguit 3 MB per feed op en volgt hooguit 4 doorverwijzingen. Alleen `http`/`https` naar
  openbare adressen op poort 80/443 (en voor IMAP alleen openbare IP-adressen): interne en
  lokale netwerken (`127.0.0.1`, `10.x`, `192.168.x`, `localhost`) worden geweigerd.
  Lezen verwerkt per feed de eerste 120 items en slaat nieuwe artikelen tot 30 dagen oud op.
  Bij Tech Policy Press staan de nieuwste artikelen bovenaan in de RSS-feed.
- **Dubbel**: hetzelfde adres (zonder `utm_`- en andere trackingparameters, met of zonder
  `www.`) wordt één artikel. Verhalen over hetzelfde nieuws bij verschillende kranten worden
  op titel herkend en als één verhaal met meerdere bronnen getoond.
- Brengt een andere krant later een verhaal dat je al gelezen (of verborgen) hebt, dan krijgt
  het nieuwe artikel die status meteen mee (`story_state` in `reading/store.py`). Zo komt een
  gelezen verhaal niet terug in Voor jou.
- Artikelen en hun tekst worden na **30 dagen** opgeruimd. Artikelen bij **Later lezen**
  blijven staan, ook als je de bron verwijdert.
- Verwijder je een bron, dan blijven artikelen staan die ook een andere bron bracht (hetzelfde
  adres in twee feeds): die andere bron wordt de hoofdbron, met behoud van gelezen en bewaard
  (`detach_source` in `reading/router.py`).

## Voor jou: waarom staat iets bovenaan?

**Verhalen herkennen**: een nieuw artikel hoort bij een bestaand verhaal van de laatste 48 uur
als genoeg betekenisvolle woorden uit de kop overeenkomen (`story_match` in `text.py`). Passen er
meerdere, dan wint het verhaal met de meeste gedeelde woorden en de grootste overlap, bij gelijke
stand het nieuwste (`Recent.story` in `store.py`). Twee koppen die alleen in de plaats verschillen
("Trein botst op auto in Zwolle" en "... in Breda") zijn twee verhalen (`template_titles`).
Een ruimere plaatsregel is bewust niet ingevoerd: op echte koppen splitste die vooral één verhaal
dat anders was verwoord ("in Nieuw-West" tegenover "in Amsterdam").

**Voor jou** selecteert maximaal 40 ongelezen nieuwsverhalen uit de laatste 36 uur.
Voor uitgevers met gemiddeld minder dan vijf artikelen per dag, gemeten over vier dagen,
loopt het venster tot vier dagen. Zo blijft er plek voor kleinere uitgevers en achtergrondstukken.
Zoeken in Voor jou gebruikt hetzelfde venster. **Nieuwste** opent de volledige lijst op datum.

Elke uitgever krijgt maximaal 10 plekken, een kwart van de 40 beschikbare plekken
(`FOR_YOU_PUBLISHER_SHARE`). De lijst wisselt uitgevers af zolang er verhalen van andere
uitgevers beschikbaar zijn. Een expliciet abonnement geeft het verhaal eenmaal +1,5 punten.
Per uitgever met een abonnement reserveert de selectie maximaal één plek voor het hoogst
scorende verhaal waarvan die uitgever het hoofdartikel levert. Bij een cluster krijgt een
in Lezen leesbaar abonnementsartikel voorrang. FT kan ook met een directe link in Voor jou staan.

**Altijd tonen**: staat bij een ingeschakelde bron *Altijd tonen in Voor jou* aan
(`ReadingSource.always_show`), dan blijven ongelezen artikelen van die bron tot 7 dagen in Voor jou
(`FOR_YOU_PRIORITY_WINDOW`). Ze staan direct na het hoofdverhaal, nieuwste eerst, met maximaal 5
tegelijk (`FOR_YOU_PRIORITY_LIMIT`), en tellen niet mee voor de 40 plekken of de 10 plekken per
uitgever. Het hoofdverhaal blijft het best scorende gewone verhaal. Een verhaal telt als voorrang
wanneer een artikel van zo'n bron erin zit; de kaart toont dan dat artikel. Een gelezen artikel
verdwijnt zoals altijd. Na *Minder hiervan* of *Minder van dit verhaal* vervalt de voorrang en telt
het verhaal gewoon mee in de rangschikking, als het binnen het gewone venster valt. Een zesde of
later voorrangsverhaal doet ook gewoon mee als het binnen het gewone venster valt. Sport blijft
buiten Voor jou en Teletekst houdt de eigen selectie. De kaart krijgt geen extra label.

De score vertrekt vanuit nieuwsbelang. Elke uitgever telt één keer per verhaal, ook als hij
verschillende feeds heeft. NOS Nieuws, de NOS-rubriekfeeds en NOS Teletekst heten in de
artikellijst allemaal **NOS**. De Volkskrant-rubrieken vallen onder **de Volkskrant**.
De gewichten voor clustergrootte (`2,5 × log₂(aantal)`) en voor NOS Teletekst (+3, of +3,5
bij de eerste drie posities) gelden voor het verhaal. De Teletekst-weergave behoudt de
eigen vormgeving en paginanummers. Hard nieuws krijgt +1,6 aan de hand van Nederlandstalige
en Engelstalige termen voor onder meer politiek, conflict, economie, rampen en gezondheid.
Lichte stukken zoals lifestyle, aanbiedingen of puzzels krijgen −1,2.

De persoonlijke bonus is maximaal +3,6 punten. Geleerde voorkeuren en leespatronen dragen
samen maximaal +1,4 bij, zodat expliciete interesses bij vergelijkbaar nieuws de doorslag
kunnen geven. De score halveert na 16 uur, of na 22 uur bij achtergrondstukken. De backend
levert per artikel de belangrijkste redenen (`reasons`). De lijst toont ze niet meer, zodat de
kaarten rustig blijven; ze staan in het API-antwoord en dienen voor controle en tests:

| Reden | Wanneer |
| --- | --- |
| *Groot verhaal: 5 bronnen* | Meerdere bronnen brengen hetzelfde verhaal |
| *Op NOS Teletekst* | Een artikel in het cluster komt uit de Teletekst-selectie |
| *Hard nieuws* | Titel, sectie of feedlabel wijst bijvoorbeeld op politiek of conflict |
| *Licht nieuws of servicebericht* | Het cluster bestaat uit lichtere artikelen, bijvoorbeeld puzzels of aanbiedingen |
| *Past bij: AI, economie* | Je eigen interesses komen voor in titel, intro, sectie of onderwerpen |
| *Je leest vaak over …* | Een onderwerp krijgt meer gewicht door leesgedrag of Meer hiervan |
| *Omdat je vaker las over netcongestie* | Een herhaald leespatroon, zie hieronder |
| *Bovenaan bij NRC* | Bij de eerste drie artikelen van een feed |
| *Achtergrond of analyse* | Opinie, analyse, interview, verdieping en dergelijke secties |
| *Uit je abonnement* | Expliciete instelling *Ik heb een abonnement* bij een bron in het verhaal |
| *Net verschenen* | Minder dan twee uur oud |
| *Minder over inflatie* / *Minder van dit verhaal* | Een keuze via Minder hiervan verlaagt de score; de kaart wordt dan licht gedimd, zonder label |

Openen, **Later lezen** en **Gelezen** verhogen het gewicht van onderwerpen. Oude bron-
en sectiegewichten blijven opgeslagen en tellen niet meer mee. Het menu **Meer hiervan**
en **Minder hiervan** geeft maximaal vier onderwerpen, met namen, plaatsen en conflicten
uit titel en intro vooraan. Meer geeft een steeds kleinere verhoging tot het plafond.
Minder verlaagt de score begrensd en biedt ook **Dit verhaal**. Bij een verlaging dimt de
kaart licht. Met **Ongedaan maken** herstel je de vorige voorkeur.

In **Instellingen → Onderwerpen voor Voor jou** staan de onderwerpvoorkeuren met **Meer**,
**Minder** of **Verborgen**. Je kunt zelf een onderwerp toevoegen met **Meer** of
**Liever niet tonen**. **Wissen** verwijdert de interesse en de opgeslagen gewichten voor
dat onderwerp. Afgezwakte verhalen kun je daar ook wissen. Leespatronen worden berekend
uit recente leesactiviteit. Bronbeheer houdt de afzonderlijke feeds per uitgever beschikbaar.

Migratie `0002_less_reduces` maakte verhalen die door een oude duim omlaag waren verborgen
weer zichtbaar met een lagere score. Voor de huidige onderwerpvoorkeuren en uitgeversindeling
is geen extra migratie nodig.

**Voorstellen in Voor jou**: er is geen apart voorstelblok en geen `/recommendations`-endpoint.
Leesvoorstellen zitten rustig in Voor jou zelf, als bonus met een reden (`reading_patterns` en
`score_story` in `reading/score.py`). Een onderwerp telt alleen als echt leespatroon bij
minstens twee verschillende gelezen of bewaarde verhalen, of minstens drie verschillende
geopende verhalen, van de afgelopen 30 dagen (verborgen verhalen tellen niet, een tweede
artikel van hetzelfde verhaal ook niet, recent weegt zwaarder met een halfwaardetijd van 10
dagen). Eén los artikel, bijvoorbeeld één over Gaza, geeft nooit een voorstel. Een ongelezen
verhaal over zo'n onderwerp krijgt een gematigde bonus binnen het plafond voor geleerde
voorkeuren en de reden *Omdat je vaker las over netcongestie* (maximaal twee
onderwerpen). Na **Minder hiervan** op dat onderwerp, of als het onderwerp bij *Liever niet*
staat, verdwijnt de bonus direct. Algemene woorden (*kabinet*, *minister*, *bewakers*,
*miljoen*, *volgens*, sectienamen en algemene namen als *Nederland*; `GENERIC_TOPICS` in
`reading/text.py`) tellen niet mee voor het leren van voorkeuren. Plaatsnamen en landnamen
kun je wel expliciet kiezen met **Meer hiervan** of **Minder hiervan**. Is er
voldoende nieuws (minstens 20 recente verhalen), dan wordt ook elk onderwerp genegeerd dat in
meer dan 12% van die verhalen voorkomt.

Openen, bewaren, lezen en verbergen verschuiven de onderwerpgewichten een klein stapje
(`LEARN` in `score.py`), alleen de eerste keer voor een verhaal. **Ongedaan maken** van bewaren,
gelezen of verbergen haalt dat stapje er weer af, maar alleen als de laatste zulke actie op het
verhaal een losse actie was die leerde (`last_learned` via het auditlog; *Alles hierboven gelezen*
leert niets en wordt dus ook niet teruggedraaid). Lezen, ongedaan maken en opnieuw lezen telt zo
één keer.

Onderwerpen matchen als heel woord, of als woordbegin bij termen vanaf vijf letters
(*econom* vindt *economische*).

## Weergaven, thema en PWA

- **Voor jou**, **Nieuwste**, **Sport**, **Per krant**, **Later lezen**, **Gelezen** en **Teletekst**.
  Tabblad, zoekterm en gekozen krant staan in de URL.
- **Sport** toont ongelezen sportverhalen op datum. Feedlabels, sportrubrieken en sportpaden
  bepalen welke artikelen meetellen. Algemeen nieuws over bijvoorbeeld sportbeleid blijft
  in het nieuwsaanbod. Sportartikelen vallen buiten Voor jou en blijven zichtbaar in Nieuwste
  en Per krant.
- Via **Dit is sport** in het kaartmenu van Voor jou, Nieuwste en Per krant verplaats je een
  verhaal naar Sport. Kies in Sport **Geen sport** om het terug te laten komen in Voor jou
  als het aan de selectievoorwaarden voldoet. Beide acties staan ook in de lezer. De kaart
  verdwijnt meteen uit de huidige lijst. **Ongedaan maken** herstelt de vorige keuze of de
  automatische herkenning. De correctie geldt voor alle bronnen van het verhaal en staat in
  je privacy-export.
- **Alles hierboven gelezen** staat onderaan Nieuwste, Sport en Per krant (niet tijdens zoeken):
  één knop markeert alle getoonde ongelezen verhalen als gelezen (hooguit 100 tegelijk, alle
  bronnen van elk verhaal; `allReadTargets` in `lib/reading.ts`). De lijst vult zich daarna met de
  volgende ongelezen verhalen en een melding *N gelezen* biedt *Ongedaan maken*, dat precies die
  verhalen terugzet. Dit leert bewust niets voor Voor jou: een hele lijst wegwerken zegt niets over
  je interesses. Endpoint `POST /api/reading/articles/bulk-state` met `{action: "read" | "unread",
  ids}` (1-100 id's, `Origin`-controle en limiet voor wijzigingen; onbekende of andermans artikelen
  tellen niet mee; antwoord `changed` met per veranderd verhaal één id; auditlog
  `reading.articles_read_all`/`reading.articles_unread_all`).
- **Liveblogs** blijven gewoon nieuws: ze tellen mee in Voor jou, Nieuwste en Per krant met de
  normale rangschikking. Lezen herkent een liveblog aan het adres (`/liveblog/`, `/live/`,
  `liveblog-…`, `live-…` of `-live-` in de slug), aan een titel die begint met *LIVE*, *Live |*,
  *Live:* of *Live-updates*, of *Liveblog* bevat, en aan een feedlabel of rubriek *Live*/*Liveblog*
  (`is_liveblog` in `text.py`). Losse woorden als *leven*, *Oliver* of *live-muziek* tellen niet.
  - Brengt hetzelfde verhaal ook een gewoon artikel, dan wordt dat de kop van de kaart en opent dat
    in de lezer (`pick_lead`; in Lezen leesbaar gaat nog steeds voor). Het liveblog blijft onder
    *Kies krant* staan, met *Liveblog* bij de naam.
  - Is er alleen een liveblog, dan staat er een rustig *Liveblog* in de metaregel, in dezelfde
    kleur als de tijd.
  - In de lezer staat eerst de intro, daarna de updates **nieuwste eerst** als compacte items
    (tijd, kop, eerste alinea; de rest achter *Lees verder*). Vijf updates zijn direct zichtbaar,
    *Oudere updates tonen* laat er telkens tien meer zien. Updates komen uit JSON-LD
    `liveBlogUpdate` of uit minstens drie tijdstempels op de pagina (`<time>` of een losse
    "14:32"); die worden blokken van het type `time` (`extract.py`). Zijn de updates niet
    betrouwbaar te scheiden, dan toont Lezen de gewone tekst ingekort tot ongeveer de eerste
    schermen met *Alles tonen* (`liveblogLayout` in `lib/reading.ts`).
  - Bij een lang liveblog sorteert de extractie de JSON-LD-updates eerst op tijd en begrenst ze
    pas daarna (150 updates, 400 blokken): ook een site die oudste eerst levert verliest dan
    alleen de oudste updates (`newest_first` in `extract.py`).
  - Lukt het bijwerken van een liveblog niet, dan blijft de vorige tekst staan en toont de lezer
    bovenaan *Bijwerken lukte niet · stand van 14:32* met *Opnieuw proberen*. De tijd is die van
    de laatste geslaagde ophaling (in de versleutelde tekst bewaard); bij oudere teksten zonder
    die tijd alleen *Bijwerken lukte niet*.
  - Een liveblog wordt bij sluiten **niet** automatisch als gelezen gemarkeerd; de knop *Gelezen*
    werkt wel. Is de opgeslagen tekst ouder dan tien minuten, dan haalt openen hem opnieuw op
    (`body.refresh`); de geplande taak haalt liveblogs niet extra vaak op.
- **Gelezen verdwijnt uit de feeds**: een gelezen artikel verhuist van Voor jou, Nieuwste,
  Sport en Per krant naar **Gelezen**. Later lezen houdt bewaarde artikelen tot je ze
  eruit haalt; Teletekst houdt gelezen koppen (gedimd), zodat de paginanummers 102–116 stabiel blijven.
  De teller daalt direct mee en *Ongedaan maken* zet het artikel terug.
- **Leesvoortgang**: een dunne balk in de themakleur op de onderrand van de kop van de lezer
  laat zien hoe ver je in het artikel bent (`readingProgress` in `lib/reading.ts`). Past het
  artikel in het scherm, dan blijft de balk leeg. Hij volgt ook meer tekst (volledige tekst
  opgehaald, oudere liveblogupdates) en beweegt zonder animatie bij *Beweging beperken*. Alleen
  visueel (`aria-hidden`); schermlezers lezen de tekst zelf.
- **Automatisch gelezen**: sluit je een artikel nadat je onderaan bent gekomen (scrollen tot het
  onzichtbare eindpunt in beeld is, op iOS Safari met een scrollcontrole als vangnet), dan markeert Lezen
  het als gelezen en verschijnt *Gelezen* met *Ongedaan maken*. Past een kort artikel al in
  het scherm, dan telt het na 1,5 seconde leestijd. Pas als de volledige tekst is geladen telt de
  detectie. Is de artikeltekst niet getoond (ophalen mislukt, foutmelding, lege tekst, alleen
  de intro of een externe link), dan wordt er niets automatisch gemarkeerd; per ongeluk openen en weer wegklikken markeert niets. Alle sluitroutes (Terug, ×, Escape,
  buiten klikken) doen hetzelfde. Zet je het artikel zelf terug op ongelezen, dan blijft het ongelezen.
  Artikelen die alleen in de eigen app of browser van de krant openen, worden niet automatisch gemarkeerd.
  Is alleen het openbare deel vóór een betaalmuur opgehaald (blok `paywall` aan het eind, nu bij
  AI Report), dan staat onderaan *De rest van dit artikel staat achter de betaalmuur* en wordt
  het ook niet automatisch gemarkeerd (`isPartialText` in `lib/reading.ts`).
- **Volledige tekst, afkappen**: een alinea boven 6000 tekens wordt na een zin gesplitst en een
  lijst boven 60 punten loopt door in een volgend blok; de woordtelling telt alleen wat getoond
  wordt. Bij meerdere JSON-LD-artikelen op een pagina gebruikt Lezen het artikel waarvan het
  adres (`url`, `@id`, `mainEntityOfPage`) of de kop bij de pagina hoort (`main_items`).
- **Volgende**: onderaan de lezer staat het eerstvolgende verhaal uit de lijst waaruit je het
  artikel opende (titel en krant). Zo lees je door zonder terug naar de lijst. Verhalen uit hetzelfde
  cluster en verhalen die alleen in de app of browser van de krant openen, slaat Lezen over (`nextStory`
  in `lib/reading.ts`). Was het artikel uitgelezen, dan telt *Volgende* als sluiten en wordt het
  gelezen, met dezelfde regels als hierboven (een liveblog niet). Sluit je daarna de lezer, dan staat
  de focus op het laatst geopende verhaal, dat zo nodig in beeld schuift. Aan het eind van de
  geladen lijst, in Teletekst en bij een artikel dat niet in de lijst staat (bijvoorbeeld via de
  widget) is er geen *Volgende*.
- **Per krant** toont korte knoppen (*FD*, *FT*, *FTM*, *Volkskrant*, *NOS*, *AD*, …); alle
  ingeschakelde secties van één krant staan onder één knop. Onder de balk staat de volledige
  naam (*Het Financieele Dagblad*, *de Volkskrant*) en, bij kranten met meer secties, een
  sectiefilter met *Alles* (standaard) en de losse secties. Adres: `bron=<krant>` en optioneel
  `sectie=<bron-id>`; een oud `bron=<bron-id>` blijft werken. `GET /api/reading/articles`
  accepteert `source_id` één of meerdere keren (alleen eigen bronnen, anders 404). De helper
  `sourceChoices` in `lib/reading.ts` bepaalt de korte en volledige namen.
- **Zoeken** (`core/search_query.py`) vindt artikelen waarin elk woord voorkomt in titel, intro,
  krant, sectie of auteur. Daarnaast:
  - een **zin** tussen aanhalingstekens: `"code oranje"` (de woorden aaneen, in deze volgorde);
  - **uitsluiten** met een minteken: `storm -voetbal` of `-"code rood"` (artikelen zonder auteur
    of sectie vallen daardoor niet weg);
  - één **datum of periode** op de publicatiedatum: `23-12-2026`, `23/12/2026`, `2026-12-23`,
    `23 december`, `23 dec 2026`, `dec 2026`, `vandaag`, `gisteren`, `eergisteren`, `deze week`,
    `vorige week` (maandag t/m zondag), `deze maand` en `vorige maand`. Een dag zonder jaar is de
    meest recente (nooit in de toekomst). Dagen lopen van middernacht tot middernacht in
    Nederlandse tijd, ook rond de wisseling van zomer- en wintertijd. Zet een datumwoord tussen
    aanhalingstekens (`"vandaag"`) om op het woord zelf te zoeken.
  Hoofdletters maken niet uit; hooguit acht woorden en acht uitsluitingen tellen mee. Typ je er
  meer, dan meldt de lijst onder het zoekveld hoeveel er zijn genegeerd (`search_note` in het
  lijstantwoord). Het zoekveld neemt hooguit 200 tekens aan, ook bij plakken.
- **Leesweergave** (Instellingen › Weergave › *Artikelen lezen*): tekstgrootte *Klein*, *Normaal*,
  *Groot* of *Extra groot* (×0,9 tot ×1,3 van de gewone 16-18 px) en de letter *Schreefloos* of
  *Met schreef*, met een voorbeeld dat direct meeverandert. Alleen de artikeltekst in de lezer
  verandert, niet de lijsten of Teletekst. De keuze staat per apparaat in `localStorage`
  (`lezen-tekstgrootte`, `lezen-letter`) en een klein script in `<head>` zet hem vóór de eerste
  render als `data-reader-size`/`data-reader-font` op `<html>` (`lib/reader-prefs.ts`,
  `components/reader-settings.tsx`), zodat de tekst niet verspringt.
- **Verder lezen waar je was**: sluit je een gewoon artikel met tekst ergens tussen 10% en 92%,
  dan onthoudt dit apparaat die plek (`localStorage` `lezen-positie`: alleen artikel-id,
  verhouding en tijd; hooguit 60 artikelen, 14 dagen; `lib/reading-position.ts`). Open je het
  artikel opnieuw, dan staat boven de tekst *Verder lezen waar je was (45%)*; die knop springt
  ernaartoe en verdwijnt ook zodra je zelf verder scrolt. Uitgelezen of als gelezen gemarkeerd:
  de plek wordt vergeten. Niet bij liveblogs. Ook bij wegschakelen op de iPhone (`pagehide`)
  wordt de plek bewaard.
- **Sneltoetsen** op een computer of tablet met toetsenbord (`lib/shortcuts.ts`; overzicht via
  *Sneltoetsen* naast *Bijgewerkt* of met `?`): `j`/`k` volgend/vorig artikel, `o` of Enter openen,
  `s` Later lezen aan/uit, `m` Gelezen aan/uit (met de gewone melding en *Ongedaan maken*; verdwijnt
  het artikel uit de lijst, dan gaat de focus naar het volgende), `/` zoeken, `r` Nu verversen en
  `1`-`7` de weergaven Voor jou t/m Teletekst. Letters tellen niet tijdens typen in een veld, met
  Ctrl/Cmd/Alt erbij (browsersneltoetsen blijven werken), in een open venster of lezer, en niet in
  Teletekst, dat eigen cijfer- en pijltoetsen heeft. Op de telefoon is de knop verborgen.
  In een geopend artikel werken `n` (Volgende verhaal), `s` (Later lezen aan/uit) en `m` (Gelezen
  aan/uit), met dezelfde uitzonderingen en niet als er een ander venster boven de lezer open staat
  (`readerCommand`; ook in het overzicht). De desktopmeting controleert `n` en `s`.
- Licht, donker en systeemthema; bruikbaar op desktop en telefoon, volledig met het
  toetsenbord te bedienen en installeerbaar als PWA (de service worker cached geen `/api/`-antwoorden).

### Teletekst

De weergave **Teletekst** (`/?tab=teletext`, ook als knop in de kop en in de ondernavigatie) toont
alleen de belangrijkste koppen van nu, met per verhaal een kort, beknopt stuk tekst.

- **Selectie** (`GET /api/reading/articles?view=teletext`, `score_teletext` in `reading/score.py`,
  gewone rekenkunde zonder taalmodel): de afgelopen 24 uur, of 48 uur als er minder dan vijf
  belangrijke verhalen zijn. Een verhaal is belangrijk bij meerdere kranten, een NOS Teletekst-bron,
  de bovenste plek van een feed, een voorpagina-sectie bij de top vier, of een eigen interesse bij
  de top vier. Verborgen en gedempte verhalen vallen af; gelezen verhalen blijven staan, zodat de
  paginanummers stabiel blijven. Maximaal 15 verhalen als pagina 102 t/m 116, op nieuwsbelang
  (halveringstijd ongeveer 10 uur). Bij minder dan drie belangrijke verhalen (een kleine blog) toont
  Lezen de beste acht recente verhalen. Het antwoord bevat `page_number` en `brief`.
- **Samenvatting** (`teletext_brief` in `reading/teletext.py`): maximaal ongeveer 360 tekens en vier
  zinnen, afgekapt op een zinsgrens. Bron: de intro van de feed, anders de intro van een andere
  krant over hetzelfde verhaal, anders de eerste alinea's van de volledige tekst.
- **Scherm**: altijd zwart, ook in het lichte thema, met de klassieke teletekstkleuren wit, geel,
  cyaan, groen, magenta, rood en blauw (tokens `--tt-*` in `globals.css`, één set voor alle thema's).
  Lettertype **Bedstead** (publiek domein, een vrije versie van de SAA5050-teletekstletter), zelf
  gehost als `public/fonts/bedstead.woff2` met licentietekst ernaast; elk teken is 0,6 em breed.
  Het scherm is een container (`container-type: inline-size`) en rekent de lettergrootte uit als
  `100cqi / 40 / 0,6`: precies 40 kolommen, op 390 px 16,25 px per teken. Op de telefoon loopt het
  scherm van rand tot rand en is de hele pagina zwart.
- **Kopregel**: `P101  Teletekst        za 05 dec 15:42` in wit en geel. Het paginanummer is een
  invoerveld (`inputmode="numeric"`, minstens 16 px zodat iOS niet inzoomt): typ drie cijfers en
  Lezen springt erheen; een onbekende pagina geeft *Pagina 199 bestaat niet.* in rood. Daaronder
  een blauwe balk met gele tekst (*NIEUWS* of de sectie) en rechts het aantal berichten of `3/15`.
- **Pagina 101**: elke kop als regel van 40 tekens met stippels naar het paginanummer
  (` Kabinet valt over asielwet.........104 `), hooguit twee regels per kop
  (`teletextIndexLines` in `lib/reading.ts`). Gelezen koppen staan in cyaan.
- **Pagina 102-116**: de kop in geel, de korte samenvatting in wit, *Bron: …* in cyaan en de acties
  *> Volledig artikel* (groen, de gewone leesdialoog), *> Later lezen* (magenta) en
  *> Markeer gelezen* (cyaan). Redenen staan er niet meer bij.
- **Fastext**: onderaan rood *Vorige*, groen *Volgende*, geel *Index* (101) en cyaan *Nieuws* (op 101,
  naar 102) of *Artikel* (op een verhaal). Bladeren loopt rond: na de laatste pagina komt 101.
- **Bediening**: cijfertoetsen typen een paginanummer, pijl links/rechts bladert, Escape gaat naar 101;
  op de telefoon veeg je naar links (volgende) of rechts (vorige). Alle regels en knoppen zijn
  minstens 44 px hoog.

### Telefoon (iPhone, website en PWA)

De telefoonweergave geldt tot 720 px breed en is ontworpen voor een iPhone 13 (390 × 844 CSS-px).

- **Navigatie**: een vaste ondernavigatie onderaan met de zes leesweergaven Voor jou, Nieuwste,
  Sport, Per krant, Later lezen en Teletekst (`components/mobile-nav.tsx`, logica in
  `lib/navigation.ts`). De balk hangt via een portal direct onder `<body>` met
  `position: fixed; inset-inline: 0; bottom: 0` en `env(safe-area-inset-bottom)` als opvulling. Het
  document scrolt zelf: `html` en `body` hebben geen `overflow`, vaste hoogte of `transform` (zie
  *Ondernavigatie op iOS* hieronder). Bij een open schermtoetsenbord of een ingezoomde pagina
  (`visualViewport`, `navShouldHide`) verdwijnt de balk even. De kop toont merk, een vergrootglas
  en een verversknop (via de plek `HEADER_SLOT_ID`), een Instellingen-knop (44 × 44,
  `aria-label`) en een menu met Instellingen, Gelezen, thema en uitloggen. Onderaan Later lezen staat
  ook een link naar Gelezen. De weergavebalk op de computer toont alle zeven weergaven.
- **Veilige randen**: het viewport heeft `viewport-fit=cover`; de kop, ondernavigatie, leesweergave en
  het inlogscherm houden rekening met `env(safe-area-inset-*)` (de variabelen `--safe-*` in
  `globals.css`). De leesweergave gebruikt `100dvh`, zodat de Safari-adresbalk niets afknipt; de
  pagina zelf niet.
- **Aanraken**: knoppen, links en invoer zijn minstens 44 px hoog (`--tap`), invoervelden hebben
  16 px lettergrootte (anders zoomt iOS in) en acties hebben 8 px ruimte ertussen.
- **Lijst** (Voor jou, Nieuwste, Sport, Per krant, Later lezen, Gelezen): compacte rijen zoals in een
  nieuwsapp, gescheiden door dunne lijnen. Elke rij heeft de titel (2 regels, 17 px, halfvet), een
  metaregel met alleen bron en tijd (*NOS · 14:32*, `shortTime`) en bij meer kranten een klein *+4*
  (`otherSourceCount`), en rechts een vierkante foto van 72 px. Op een breed scherm komt er één regel
  intro bij. Bovenaan Voor jou staat één hoofdverhaal met een brede foto (niet bij zoeken). De hele
  rij opent het artikel; het kleine "…" (aanraakvlak 44 × 44 via `::before`) opent een onderblad met
  Lezen of Open in {krant}, Kies krant, Later lezen, Markeer als gelezen, Meer hiervan, Minder hiervan
  en Altijd tonen van {bron} (`alwaysShowAction`; met compacte melding en Ongedaan maken). Er staan
  geen uitleglabels meer op de kaart; een afgezwakt artikel (`isReduced`) is licht gedimd. Geen
  dubbele kop: op de telefoon is de paginatitel alleen voor schermlezers, het zoekveld klapt open
  via het vergrootglas en *Nu verversen* is een icoon in de kop. Bij Per krant schuift de bronkeuze
  zijwaarts in een eigen rij. "Ongedaan maken" staat als melding boven de ondernavigatie.
- **Leesweergave**: een scherm vol met vaste kop en een vaste onderbalk (**Terug**, Later lezen,
  Gelezen) binnen duimbereik; tekst 18 px met regelafstand 1,65 (circa 38 tekens per regel).
  **Gelezen** en **Later lezen** sluiten het artikel zodra je het markeert of bewaart.
  De focus gaat terug naar de lijst. Bewaren slaat de automatische gelezen-markering over,
  ook onderaan het artikel. **Gelezen** en **Bewaard** verschijnen als compacte meldingen met
  **Ongedaan maken**. Ze verdwijnen na ongeveer drie seconden en blijven staan zolang je
  erop wijst of de knop focus heeft. Bij verminderde beweging verloopt dit zonder animatie.
- **Past in het scherm**: geen horizontale scroll. Lange woorden en URL's breken af; afbeeldingen,
  tabellen, `pre`/code en embeds blijven binnen de kolom of scrollen in hun eigen blok.
  `.app-main` heeft `overflow-x: clip` als vangnet (niet `body`, zie hieronder).

#### Ondernavigatie op iOS

Melding: op de iPhone schoof de ondernavigatie tijdens het scrollen naar het midden van het
scherm. Waarschijnlijke oorzaak in de code (Playwright kan het iOS-gedrag niet nabootsen, zie
onder): `body` had `overflow-x: clip` en `min-height: 100dvh`. Overflow op
`body` gaat in WebKit over naar het viewport, waardoor Safari het viewport als zijwaarts
afgekapte scrollcontainer behandelt; samen met de hoogte in `dvh` (die tijdens het scrollen
meebeweegt met de inklappende adresbalk) en de bekende iOS-fout waarbij `visualViewport.offsetTop`
na het sluiten van het toetsenbord niet terugspringt, raakt een `position: fixed`-balk los van de
onderrand. De balk zat bovendien binnen `.app-shell` in plaats van direct onder `body`.
Oplossing: geen `overflow`, hoogte of `transform` op `html`/`body` (vangnet naar `.app-main`), de
balk via een portal direct onder `body`, `bottom: 0` met `env(safe-area-inset-bottom)`, geen
`-webkit-overflow-scrolling`, en de balk verbergen zolang het toetsenbord open is of de pagina is
ingezoomd. Playwright WebKit kan de inklappende Safari-balk en het schermtoetsenbord niet
nabootsen; de meting controleert dat de balk op elke scrollpositie onderaan blijft en direct onder
`body` hangt. Controleer na uitrol ook op een echte iPhone.

#### Telefoonmeting

`frontend/scripts/measure-mobile.mjs` meet in Playwright WebKit met het profiel *iPhone 13*
(390 × 664 zichtbaar in Safari) en daarna op 390 × 844 (beginschermapp): horizontale overloop,
kaarten in de eerste viewport, de positie van de ondernavigatie bij 0, 25, 50, 75 en 100% scrollen,
de zes navigatielabels en hun aanraakdoelen, en de Teletekst-weergave (40 kolommen, zwart,
aanraakdoelen, springen naar 104 en pijl rechts). De lezerproef controleert direct sluiten,
terugkerende focus, de acties en de compacte melding met Ongedaan maken in licht en donker.
De voortgangsproef (eigen context, licht en donker) controleert dat de balk leeg begint, halverwege
gelijk is aan de werkelijke scrollverhouding op dat moment (ook als de tekst na het scrollen nog
groeit) en onderaan vol is, en op de onderrand van de kop staat.
De sportproef controleert de aanraakdoelen, het direct verdwijnen van de kaart en Ongedaan maken.
De liveblogproef controleert het label *Liveblog* in de metaregel (zelfde kleur als de tijd), vijf
updates met de nieuwste bovenaan, *Lees verder* en *Oudere updates tonen* (44 px), geen overloop en
dat sluiten onderaan het liveblog niet als gelezen markeert.
De proef voor *Altijd tonen* controleert het menu-item (44 px), Ongedaan maken en de schakelaar in
Instellingen (44 px hoog, geen overloop).
De proef voor *Volgende* (eigen context, licht en donker) opent een gewoon artikel in Nieuwste,
scrolt naar onderen, controleert de knop (44 px, niet onder de voetbalk, geen overloop), gaat door
naar het volgende artikel, controleert dat het eerste als gelezen is gemarkeerd en dat na sluiten
de focus op het volgende verhaal staat.
De proef voor *Verder lezen* (eigen context, licht en donker) sluit een artikel halverwege,
opent het opnieuw en controleert de knop (44 px, label met percentage, geen overloop) en de
sprong naar de bewaarde plek.
De apparatenproef controleert *Ingelogde apparaten* in Instellingen in licht en donker (geen
overloop, knoppen van 44 px), één apparaat uitloggen en *Overal anders uitloggen*.
De widgetproef opent `/?artikel=<id>` (de lezer gaat open en het adres wordt opgeschoond) en
controleert de sectie *Widget op beginscherm* in licht en donker: geen overloop, aanraakdoelen van
44 px en invoer van 16 px.
De proef voor *Alles hierboven gelezen* (eigen context, licht en donker) controleert de knop
(44 px, label met aantal, niet onder de ondernavigatie), de melding, dat de gelezen verhalen uit
Nieuwste verdwijnen en dat *Ongedaan maken* de lijst herstelt. Elke weergave moet na het laden
`aria-busy="false"` hebben.
`frontend/scripts/mock-backend.mjs` is een nagemaakte backend met verzonnen artikelen.

```bash
cd frontend && npm run build
node scripts/mock-backend.mjs &                       # nagemaakte API op 127.0.0.1:8000
BACKEND_INTERNAL_URL=http://127.0.0.1:8000 npx next start -p 3100 -H 127.0.0.1 &
mkdir -p /tmp/lezen-meting
docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e BASE_URL=http://127.0.0.1:3100 -v "$PWD/scripts:/scripts:ro" -v /tmp/lezen-meting:/out \
  mcr.microsoft.com/playwright:v1.49.1-jammy sh -c \
  'mkdir -p /tmp/pw && cd /tmp/pw && npm i -s playwright@1.49.1 >/dev/null && cp /scripts/measure-mobile.mjs . && node measure-mobile.mjs'
```

De rewrite naar de backend wordt bij `next build` vastgelegd; de standaard is `127.0.0.1:8000`,
dus de nagemaakte backend luistert daar. Stop daarna beide processen.

Controleer bij wijzigingen aan de opmaak op 390 × 844 (WebKit, iPhone 13), 375 × 667 en 360 × 800 dat
`document.documentElement.scrollWidth <= window.innerWidth` geldt op `/inloggen`, `/`
(alle weergaven), `/instellingen` en in de leesweergave, in licht en donker. Gebruik daarvoor
nagemaakte gegevens, nooit echte accounts of nieuwsbrieven.

#### Desktopmeting

`frontend/scripts/measure-desktop.mjs` meet in Playwright (standaard Chromium,
`BROWSERS=chromium,webkit` voor beide) op 1440 × 900, 1024 × 768 en 820 × 1180, in licht en donker,
alle weergaven plus `/instellingen` en `/inloggen`: geen horizontale overloop, geen scriptfouten of
mislukte API-verzoeken, elke zichtbare knop, link en invoer heeft een naam, de kopnavigatie staat er
en de ondernavigatie van de telefoon is verborgen. Daarna de focus: na sluiten van de lezer met
Escape of × staat de focus weer op het artikel dat je opende (Chromium gaf de focus anders aan
`body`). Zelfde opzet als de telefoonmeting, ook zonder Docker:

```bash
mkdir -p /tmp/pw && cd /tmp/pw && npm i -s playwright@1.49.1 && npx playwright install chromium webkit
BASE_URL=http://127.0.0.1:3100 OUT=/tmp/lezen-meting BROWSERS=chromium,webkit \
  node <repo>/frontend/scripts/measure-desktop.mjs
```

## Widget op het beginscherm (iPhone)

Een PWA kan op iOS geen widgets leveren en een eigen iOS-app vereist Xcode en een
Apple-ontwikkelaarsaccount. Lezen gebruikt daarom de gratis iOS-app **Scriptable** met een eigen
script en een alleen-lezen **widgetcode**. De widget toont de bovenste ongelezen verhalen uit
Voor jou, in dezelfde volgorde als de app (sport eruit, *Altijd tonen*-bronnen mee), met titel en
"bron · tijd" (plus "Liveblog" en "+N" voor andere kranten). Er zijn twee stijlen, met dezelfde
widgetcode: **Foto's** (`lezen-widget-nos.js`: de twee bovenste artikelen als fotokaarten met witte
kop over een donkere gradient, bron · tijd als `NOS · 14m`, middel en groot) en **Tekstlijst**
(`lezen-widget.js`: klein 2, middel 4, groot 6 artikelen zonder foto). De afbeeldingenproxy van de
app werkt alleen met de sessiecookie; de widget haalt zijn foto's daarom via een eigen route (zie
*Beveiliging*).

### Instellen

1. Installeer **Scriptable** uit de App Store.
2. Ga in Lezen (Safari of de beginschermapp) naar **Instellingen › Widget op beginscherm**, kies
   de stijl (Foto's of Tekstlijst) en tik op **Script kopiëren**. Het basisadres van je Lezen (`window.location.origin`, bijvoorbeeld
   `https://<node>.ts.net`) staat dan al in het script.
3. Open Scriptable, tik op **+**, plak het script en noem het *Lezen*.
4. Tik in Lezen op **Widgetcode maken** en daarna op **Code kopiëren**. De code is maar één keer
   zichtbaar. Tik in Scriptable op het script en plak de code; die komt in de iOS-sleutelhanger
   (`Keychain`) van het toestel.
5. Houd een lege plek op het beginscherm ingedrukt › **Wijzig** › **Voeg widget toe** (of **+**),
   kies Scriptable en een formaat: Foto's middel of groot (2 artikelen), Tekstlijst klein (2),
   middel (4) of groot (6). Houd de widget ingedrukt › **Wijzig widget** › Script: *Lezen*.

De scripts staan in `frontend/public/widget/lezen-widget.js` (served op `/widget/lezen-widget.js`)
met een kopie in `docs/scriptable/lezen-widget.js` (een test bewaakt dat beide gelijk zijn) en
`frontend/public/widget/lezen-widget-nos.js` met een direct plakbare kopie in
`docs/scriptable-lezen-nos.js` (basisadres `https://lezen.bonkbox.nl` al ingevuld; ook bewaakt door
een test, `tests/widget-nos.test.mjs` draait het script verder tegen een nagemaakte Scriptable). Het
voorbeeldadres `https://jouw-node.voorbeeld.ts.net` wordt bij kopiëren vervangen
(`fillWidgetScript` in `frontend/src/lib/widget.ts`).

### Gedrag en beperkingen

- **Foto's**: een kaart zonder foto, of waarvan de foto niet binnen 8 seconden laadt, krijgt een
  donkere kaart met rood accent. De foto's krijgen een verloop onderaan zodat de witte kop in licht
  en donker thema leesbaar blijft. De kop en "bron · tijd" blijven native tekst (scherp, 3 regels).
- **Tikken**: in de middelgrote en grote widget opent elke regel (bij Foto's elke kaart) het artikel via
  `https://<node>.ts.net/?artikel=<id>`; de kleine widget heeft één tikvlak (het eerste artikel).
  iOS opent zo'n link in Safari, niet in de beginschermapp (die heeft een eigen cookieopslag). Ben
  je in Safari niet ingelogd, dan gaat het artikel na het inloggen alsnog open
  (`/inloggen?artikel=<id>`; alleen een geldig artikel-id gaat mee, nooit een ander adres).
  Na openen verdwijnt `?artikel=` uit het adres.
- **Verversen**: het script vraagt via `refreshAfterDate` om ongeveer elke 15 minuten opnieuw te
  laden, maar iOS bepaalt zelf wanneer de widget echt ververst; dat kan langer duren.
- **Tailscale**: Lezen is alleen via Tailscale bereikbaar. Laat Tailscale op de iPhone aan staan,
  bijvoorbeeld met *VPN op aanvraag* (VPN on demand) in de Tailscale-app. Zonder verbinding toont
  de widget "Geen verbinding met Lezen – staat Tailscale aan?" met de laatst opgehaalde lijst en
  "bijgewerkt hh:mm" (bewaard in `FileManager.local()`).
- **Ingetrokken of ongeldige code**: de widget toont een melding en wist de bewaarde lijst. Open
  het script in Scriptable om de code te vervangen of te verwijderen.
- **Licht en donker** volgen het toestel (`Color.dynamic`).

### Beveiliging

- De widgetcode is `lzw_` plus 32 willekeurige bytes. Lezen bewaart alleen de SHA-256-hash
  (`widget_tokens.token_hash`); de code zelf wordt één keer getoond.
- De code werkt alleen voor `GET /api/widget/voor-jou?limit=N` (standaard 5, maximaal 10) en voor
  `GET /api/widget/voor-jou/<artikel-id>/foto?v=<vingerafdruk>` met `Authorization: Bearer <code>`.
  Elk item van de lijst heeft `image_url` (dat adres, of `null` zonder foto). De fotoroute geeft
  alleen de omslagfoto van een artikel van de eigenaar, verkleind tot maximaal 1200 px breed (WebP)
  via dezelfde veilige downloader als de app (`image_response`); een onbekend artikel, een artikel
  zonder foto of een vervangen foto (`v`) geeft 404. Alle andere endpoints blijven de sessiecookie vereisen; het
  widget-endpoint negeert cookies. Een code in het adres (`?token=`) wordt niet geaccepteerd, zodat
  hij niet in toegangslogs belandt. Antwoorden hebben `Cache-Control: no-store`.
- Maximaal vijf codes per account. Aanmaken en intrekken gaat met sessie, `Origin`-controle en de
  gewone rate limiting; het widget-endpoint heeft een eigen limiet (30 verzoeken per minuut per
  IP). Beide acties staan in het auditlog (`widget.token_created`, `widget.token_revoked`).
- Wachtwoord wijzigen (ook via `python -m app.cli reset-password`) trekt alle widgetcodes in.
- De privacy-export bevat per code alleen naam, aanmaakmoment en laatst gebruikt, nooit de code of
  de hash.

## Uitrol (Docker Compose en Railway)

### Lokaal met Docker Compose

1. Kopieer `.env.example` naar `.env` en vul minimaal `POSTGRES_PASSWORD`, `SECRET_KEY` en
   `READING_ENCRYPTION_KEY` in.
2. Start de stack:
   ```bash
   docker compose up --build
   ```
3. Maak je account aan in de draaiende backend-container:
   ```bash
   docker compose exec backend python -m app.cli create-user --email lezer@voorbeeld.nl --name "Lezer"
   ```
4. Open `http://localhost:3000`.

### Uitrol op een NAS met Tailscale

Gebruik Docker Engine en Docker Compose v5 op de NAS. Kies een eigen projectmap,
bijvoorbeeld `/srv/lezen`, en plaats de Lezen-repository daarin. Compose gebruikt
projectnaam `lezen-nas`. De frontend, backend en database publiceren geen hostpoorten.
Tailscale Serve biedt de frontend op HTTPS-poort 443 binnen je tailnet aan.

1. Schakel MagicDNS en HTTPS-certificaten in voor het tailnet. Kies een vrije machinenaam
   voor Lezen, standaard `lezen`. Gebruik in de volgende stappen die naam en de
   DNS-naam van het tailnet. [Tailscale HTTPS-certificaten](https://tailscale.com/kb/1153/enabling-https)
2. Maak het configuratiebestand aan vanuit de projectmap.

   ```bash
   umask 077
   cp .env.nas.example .env.nas
   chmod 600 .env.nas
   ```

   Genereer voor elk van `POSTGRES_PASSWORD`, `SECRET_KEY` en
   `READING_ENCRYPTION_KEY` een eigen URL-veilige base64-waarde van 32 willekeurige
   bytes met `openssl rand -base64 32 | tr '+/' '-_'`. Compose gebruikt het
   databasewachtwoord ook in de verbindings-URL.

   Vul `LEZEN_TS_HOSTNAME` en `TS_TAILNET_DOMAIN` in, bijvoorbeeld `lezen` en
   `voorbeeld.ts.net`. Compose staat het daaruit gevormde HTTPS-adres toe als
   origin voor de backend en zet de sessiecookie op `Secure`.
   `LEZEN_DATA_DIR` bepaalt de opslagmap voor PostgreSQL en de Tailscale-node.
   De standaard is `./data`. Lezen draait geplande taken direct na het starten
   van de worker en wacht daarna standaard 600 seconden na iedere ronde.
   Pas dit aan met `JOBS_INTERVAL_SECONDS`.

3. Bouw en start de stack.

   ```bash
   docker compose -f docker-compose.nas.yml --env-file .env.nas up -d --build
   ```

   Laat je `TS_AUTHKEY` leeg, haal dan de inloglink uit de logs en open die om
   de node aan je tailnet toe te voegen.

   ```bash
   docker compose -f docker-compose.nas.yml --env-file .env.nas logs -f tailscale
   ```

   Optioneel kun je vooraf een Tailscale-authenticatiesleutel voor een
   niet-ephemere node in `TS_AUTHKEY` zetten. De opgeslagen Tailscale-status
   blijft bij een herstart behouden. Controleer na registratie in Tailscale of
   de machinenaam en DNS-naam overeenkomen met de waarden in `.env.nas`.
   Kies bij een naamconflict een vrije machinenaam en stel die zowel in
   Tailscale als in `.env.nas` in. Voer daarna het startcommando opnieuw uit.

4. Maak een Lezen-account aan en open vanuit je tailnet het HTTPS-adres,
   bijvoorbeeld `https://lezen.voorbeeld.ts.net`.

   ```bash
   docker compose -f docker-compose.nas.yml --env-file .env.nas exec backend \
     python -m app.cli create-user --email lezer@voorbeeld.nl --name "Lezer"
   ```

Met `ENVIRONMENT=production` weigert de backend (en de geplande taak) te starten als
`SECRET_KEY` korter is dan 32 tekens of als `SECRET_KEY`, het databasewachtwoord of
`READING_ENCRYPTION_KEY` nog een voorbeeldwaarde uit de repository is (`vervang-…`,
`dev-only-…`; `production_problems` in `core/config.py`). Lezen leidt ook nooit een
opslagsleutel af van zo'n voorbeeldwaarde.

Maak vóór een update een databaseback-up. Bewaar ook een beveiligde kopie van
`.env.nas`, met daarin de sleutel die je nodig hebt om opgeslagen gegevens
te ontsleutelen. Bewaar de back-up buiten de repository.

```bash
umask 077
mkdir -p "$HOME/lezen-backups"
docker compose -f docker-compose.nas.yml --env-file .env.nas exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "$HOME/lezen-backups/lezen-$(date +%F).dump"
```

Werk de repository bij vanuit de projectmap en bouw de containers opnieuw.
De backend past databasemigraties toe bij het opstarten.

```bash
git pull --ff-only
docker compose -f docker-compose.nas.yml --env-file .env.nas up -d --build
```

### Productie op Railway

- **PostgreSQL**: Railway Postgres-service.
- **Backend** (`backend/railway.toml`, private service zonder publiek domein):
  - `DATABASE_URL` gekoppeld aan Postgres.
  - `SECRET_KEY` en `READING_ENCRYPTION_KEY` (32 bytes URL-veilige base64).
  - `ALLOWED_ORIGINS` op het publieke domein van de frontend (bijv. `https://lezen.voorbeeld.nl`).
  - `COOKIE_SECURE=true`, `ENVIRONMENT=production`.
  - Geplande taak (Railway Cron op dezelfde backend-image, elke 30 min): `python -m app.cli run-jobs`.
- **Frontend** (`frontend/railway.toml`, publieke service):
  - `BACKEND_INTERNAL_URL` naar de private Railway-URL van de backend (bijv. `http://backend.railway.internal:8000`). Stel deze variabele in voor zowel de Docker-build als het draaien van de frontend. Next.js legt de bestemming van `/api` tijdens de build vast.

## Voor ontwikkelaars

- Backend: `backend/app/` (`core/`, `users/`, `auth/`, `mail/`, `reading/`, `widget/`, `cli.py`,
  `main.py`).
- Migraties: `backend/alembic/versions/`, met `0005_widget_tokens` als enige Alembic-head.
- Frontend: `frontend/src/` (`app/`, `components/`, `lib/`).
- Voeg alleen feeds aan de catalogus toe die de uitgever openbaar aanbiedt en die je zelf
  hebt opgehaald.

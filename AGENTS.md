# Werken aan Lezen

Lezen is een zelfstandige Nederlandstalige nieuws- en leesapp (kranten, nieuwssites, NOS Teletekst en nieuwsbrieven), afgesplitst vanuit BONK.

## Samenwerken met de eigenaar

- Communiceer in het Nederlands, zakelijk, neutraal, kort en concreet — zonder emotie, enthousiasme, opvulwoorden of uitroeptekens. Meld vooral wanneer iets af is en wat er nu werkt; stuur geen screenshots tenzij gevraagd.
- Bouw wat gevraagd wordt volledig af (backend, frontend, tests, documentatie). Bij een twijfelgeval: kies de voorzichtige optie en vermeld die keuze.
- Vraag niet om bevestiging voor gewone stappen; stel alleen een vraag als de keuze echt bij de eigenaar ligt.
- Echte gegevens van de eigenaar (inloggegevens, cookies, mailadressen, nieuwsbrieven) gaan nooit in Git, tests, documentatie of commitberichten. Gebruik nagemaakte voorbeelddata.

## Architectuur en uitgangspunten

- **Stack**: Next.js App Router (TypeScript, standalone output + `/api`-proxy) frontend in `frontend/`, FastAPI + SQLAlchemy + PostgreSQL + Alembic backend in `backend/`. Lokaal via `docker-compose.yml`; in productie via `docker-compose.nas.yml` of Railway (`backend/railway.toml`, `frontend/railway.toml`).
- **Modules (backend)**:
  - `app/core/`: instellingen (`config.py`), database (`database.py`), schemas, HTTP-helpers (`http.py`), rate limiting (`rate_limit.py`), slim zoeken (`search_query.py`) en job-registratie (`jobs.py`).
  - `app/users/` & `app/auth/`: `User`, `UserSession`, `AuditLog`, Argon2id-wachtwoorden, `HttpOnly`-sessiecookies, `Origin`-controle, wachtwoord wijzigen en privacy-export (`privacy.py`). Geen openbare registratie; accountbeheer via `python -m app.cli`.
  - `app/mail/`: zelfstandige alleen-lezen IMAP-koppeling (`EXAMINE` + `BODY.PEEK[]`) met SSRF-controle op publieke IP's en versleutelde wachtwoordopslag.
  - `app/reading/`: feeds, NOS Teletekst, nieuwsbrieven, verhaalclustering, uitlegbare rangschikking (`score.py`: Voor jou, `score_teletext` voor nieuwsbelang en `reading_patterns` voor rustige voorstellen in Voor jou zelf bij een herhaald leespatroon, zonder apart blok of endpoint; gelezen artikelen vallen uit Voor jou, Nieuwste, Sport en Per krant en staan onder Gelezen; `GENERIC_TOPICS` in `text.py` weert algemene woorden), Teletekst-samenvatting (`teletext_brief`), volledige tekst, krantenlogins en afbeeldingen-proxy. `Publisher.browser_only` (DPG Media en Financial Times: geen automatische login) bepaalt `opens_externally`: `pick_lead` kiest eerst een in Lezen leesbare krant, anders opent het artikel via een directe link in de eigen app of browser.
  - `app/cli.py`: accountbeheer (`create-user`, `reset-password`, `list-users`, `delete-user`) en geplande taak (`run-jobs`).
- **Modules (frontend)**:
  - `src/app/`: routes (`/`, `/inloggen`, `/instellingen`, redirects `/lezen` en `/instellingen/lezen`), PWA-manifest (`manifest.ts`), licht/donker/systeemthema (`globals.css`, `reading.css`).
  - `src/components/`: leeswerkruimte (`reading-workspace.tsx` met compacte rijen zoals een nieuwsapp: titel, metaregel "bron · tijd +N", kleine foto, één hoofdverhaal bovenaan Voor jou, snelle acties in het "…"-menu en geen redenlabels op de kaart; Per krant-knoppen via `sourceChoices`), Teletekst-weergave met pagina 101-116 (`teletext-view.tsx`: altijd zwart, 40 kolommen in de zelf gehoste Bedstead-letter uit `public/fonts`, klassieke `--tt-*`-kleuren, paginanummer typen, fastext rood/groen/geel/cyaan, pijltoetsen en vegen; regels via `teletextIndexLines`), bronnen/interesses (`reading-settings.tsx`; `preferredTarget` in `lib/reading.ts` kiest leesdoel of externe link), IMAP-mailboxbeheer (`mailbox-settings.tsx`), account & privacy-export (`account-settings.tsx`), app-shell met vaste ondernavigatie voor de telefoon (Voor jou, Nieuwste, Sport, Per krant, Later lezen en Teletekst; Gelezen via het kopmenu en onderaan Later lezen; via een portal direct onder `<body>`, verborgen bij open toetsenbord; zoeken en verversen als iconen in de kop via `HEADER_SLOT_ID`; Instellingen als knop in de kop en in het menu; `app-shell.tsx`, `mobile-nav.tsx`, `lib/navigation.ts`) en toegankelijke UI-componenten. `ArticleReader` markeert een artikel bij sluiten automatisch als gelezen na onderaan scrollen, alleen als de artikeltekst echt is getoond (niet bij ophaalfout, lege tekst of alleen intro; helpers `reachedArticleEnd`, `hasArticleText` en `shouldAutoMarkRead` in `lib/reading.ts`). Expliciet markeren als gelezen of bewaren voor later sluit de lezer direct en geeft een compacte melding met Ongedaan maken. Bewaren activeert de automatische gelezen-markering niet.
  - `public/sw.js`: service worker die nooit `/api/`-antwoorden cachet.
- **Veiligheid en privacy**:
  - Veilige downloads via `net.py` (gecontroleerde publieke IP's, http/https, poort 80/443, byte- en redirectlimieten) en publieke-IP-controle voor IMAP in `mail/imap.py`.
  - Versleutelde krantenlogins, cookies, IMAP-wachtwoorden en artikeltekst eigenaargebonden opslaan; stoppen bij captcha, tweestapsverificatie en botcontroles; nooit inloggegevens of cookies in API-antwoorden, logs of privacy-export.
  - Geen kliklinks uit nieuwsbrieven volgen; alleen gecontroleerde openbare feeds in de catalogus.
- **UI**: Nederlandstalige labels, themawaarden voor licht en donker, desktop- én telefoonweergave, toetsenbordtoegankelijk. Telefoon (iPhone 13, 390 × 844) is het uitgangspunt: geen horizontale scroll, aanraakdoelen van 44 px, invoer van 16 px, veilige randen via `--safe-*`. Het document scrolt zelf: geen `overflow`, vaste hoogte of `transform` op `html`/`body` (dat brak `position: fixed` op iOS). Meten: `frontend/scripts/measure-mobile.mjs` met `scripts/mock-backend.mjs` in Playwright WebKit (zie docs/LEZEN.md, *Telefoonmeting*).
- **Meer en Minder hiervan**: `topic_choices` rangschikt maximaal vier onderwerpen met namen, plaatsen en conflicten uit titel en intro vooraan. Minder biedt ook Dit verhaal. `score.py` past begrensde onderwerpgewichten toe (`topic:` en `less:topic:`); oude bron- en sectiesleutels blijven buiten de rangschikking. Instellingen toont onderwerpvoorkeuren die je kunt toevoegen of per onderwerp wissen. Ongedaan maken herstelt het vorige gewicht.
- **Voor jou**: maximaal 40 ongelezen nieuwsverhalen uit de laatste 36 uur, of uit vier dagen voor uitgevers met minder dan vijf artikelen per dag. Maximaal 10 plekken per uitgever, met afwisseling in de volgorde. Clustergrootte, Teletekst, hard nieuws en expliciete abonnementen wegen mee in `score.py`. `catalog.publisher_name` groepeert rubriekfeeds voor de naam, bronvermelding en spreiding. Alle NOS-feeds inclusief NOS Teletekst tellen samen als NOS. De kaart vermeldt andere uitgevers als klein "+N".
- **Sport**: `is_sport` in `text.py` gebruikt feedlabels, rubrieken en sportpaden. Een persoonlijke correctie in `reading_story_sport` (sport of geen sport) geldt voor alle bronnen van een verhaal en gaat voor automatische herkenning. Voor jou filtert sport uit vóór rangschikking en spreiding. Sport is een eigen weergave op datum. Nieuwste en Per krant tonen ook sport.

## Workflow

- Werk op een eigen branch `<assistent>/<omschrijving>-<jjjj-mm-dd>`, controleer `git status` en `origin/main` vooraf en merge afgerond werk na volledige lokale controles naar `main`.
- GitHub Actions blijft uit tenzij de eigenaar daarom vraagt. Draai alle controles lokaal (`ruff`, `pytest`, `eslint`, `tsc`, `npm test`, `next build`).
- De NAS-uitrol draait als Compose-project `lezen-nas` met eigen opslag en een eigen Tailscale-node. Publiceer geen hostpoorten. Bewaar `.env.nas` en `data/` buiten Git.
- Migraties: één bestand per wijziging, oplopend genummerd, altijd één Alembic-head (`0003_story_sport`).
- Houd dit bestand actueel bij nieuwe modules of gewijzigde afspraken.

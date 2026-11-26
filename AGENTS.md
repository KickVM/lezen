# Werken aan Lezen

Lezen is een zelfstandige Nederlandstalige nieuws- en leesapp (kranten, nieuwssites, NOS Teletekst en nieuwsbrieven), afgesplitst vanuit BONK.

## Samenwerken met de eigenaar

- Communiceer in het Nederlands, zakelijk, neutraal, kort en concreet — zonder emotie, enthousiasme, opvulwoorden of uitroeptekens. Meld vooral wanneer iets af is en wat er nu werkt; stuur geen screenshots tenzij gevraagd.
- Bouw wat gevraagd wordt volledig af (backend, frontend, tests, documentatie). Bij een twijfelgeval: kies de voorzichtige optie en vermeld die keuze.
- Vraag niet om bevestiging voor gewone stappen; stel alleen een vraag als de keuze echt bij de eigenaar ligt.
- Echte gegevens van de eigenaar (inloggegevens, cookies, mailadressen, nieuwsbrieven) gaan nooit in Git, tests, documentatie of commitberichten. Gebruik nagemaakte voorbeelddata.

## Architectuur en uitgangspunten

- **Stack**: Next.js App Router (TypeScript) frontend, FastAPI + SQLAlchemy + PostgreSQL + Alembic backend, klaar voor Docker Compose lokaal en Railway in productie (publieke frontend, private backend, PostgreSQL).
- **Overgehevelde basis**: in `seed/` staat de werkende Lezen-module uit BONK (`backend/app/reading/`, `backend/tests/test_reading*.py`, `frontend/src/components/reading-*.tsx`, `frontend/src/lib/reading.ts`, `frontend/src/app/reading.css`, `frontend/tests/reading.test.mjs`, `docs/LEZEN.md`). Verplaats en sluit deze aan op een zelfstandige app-structuur; verwijder `seed/` zodra alles is overgezet en getest.
- **Veiligheid en privacy**:
  - Eigen authenticatie (Argon2id-wachtwoorden, HttpOnly-sessiecookies, Origin-controle, rate limiting, geen openbare registratie).
  - Veilige downloads via `net.py` (gecontroleerde publieke IP's, http/https, poort 80/443, byte- en redirectlimieten).
  - Versleutelde krantenlogins, cookies en artikeltekst eigenaargebonden opslaan; stoppen bij captcha, tweestapsverificatie en botcontroles; nooit inloggegevens of cookies in API-antwoorden, logs of privacy-export.
  - Geen kliklinks uit nieuwsbrieven volgen; alleen gecontroleerde openbare feeds in de catalogus.
- **UI**: Nederlandstalige labels, themawaarden voor licht en donker, desktop- én telefoonweergave, toetsenbordtoegankelijk.

## Workflow

- Werk op een eigen branch `<assistent>/<omschrijving>-<jjjj-mm-dd>`, controleer `git status` en `origin/main` vooraf en merge afgerond werk na volledige lokale controles naar `main`.
- GitHub Actions blijft uit tenzij de eigenaar daarom vraagt. Draai alle controles lokaal (`ruff`, `pytest`, `eslint`, `tsc`, `npm test`, `next build`).
- Migraties: één bestand per wijziging, oplopend genummerd (`0001_...`), altijd één Alembic-head.
- Houd dit bestand actueel bij nieuwe modules of gewijzigde afspraken.

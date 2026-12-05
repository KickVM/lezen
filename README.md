# Lezen

Zelfstandige Nederlandstalige nieuws- en leesapp voor kranten, nieuwssites (inclusief NOS Teletekst) en nieuwsbrieven — afgesplitst vanuit BONK.

## Onderdelen

- **Voor jou, Nieuwste, Sport, Per krant, Later lezen en Gelezen**: uitlegbare rangschikking zonder server-taalmodel, verhaalclustering, *Meer hiervan*, *Minder hiervan* en onderwerpsvoorkeuren.
- **Bronnen**: gecontroleerde openbare RSS/Atom-feeds uit de catalogus, eigen feeds (auto-discovery), NOS Teletekst en optionele versleutelde krantenlogins voor volledige artikeltekst in de app.
- **Nieuwsbrieven**: zelfstandige, alleen-lezen IMAP-koppeling (SSL/TLS, `EXAMINE`, nooit kliklinks volgen of mail wijzigen).
- **Beveiliging en privacy**: Argon2id-wachtwoorden, `HttpOnly`-sessiecookies, `Origin`-controle, rate limiting, geen openbare registratie, SSRF-beveiliging op feeds en IMAP, en AES-GCM-versleuteling voor logins, cookies, mailwachtwoorden en artikeltekst.
- **Frontend**: Next.js App Router met licht-, donker- en systeemthema, desktop- en telefoonweergave en installeerbare PWA.

## Structuur

- `backend/`: FastAPI, SQLAlchemy, Alembic, PostgreSQL/SQLite, eigen authenticatie (`app/auth`, `app/users`), alleen-lezen IMAP (`app/mail`), leesmodule (`app/reading`), beheer-CLI (`app/cli.py`), Dockerfile en `railway.toml`.
- `frontend/`: Next.js App Router (TypeScript), same-origin `/api`-proxy naar de backend, UI-werkruimte, instellingen, PWA, Dockerfile en `railway.toml`.
- `docs/LEZEN.md`: gebruikers- en ontwikkeldocumentatie.
- `docker-compose.yml` en `.env.example`: lokale stack met PostgreSQL 16, backend en frontend.
- `docker-compose.nas.yml` en `.env.nas.example`: [uitrol op een NAS met Tailscale](docs/LEZEN.md#uitrol-op-een-nas-met-tailscale).

## Lokaal starten

### Met Docker Compose

```bash
cp .env.example .env
# Vul POSTGRES_PASSWORD, SECRET_KEY en READING_ENCRYPTION_KEY in .env in
docker compose up --build
```

Account aanmaken in de backend-container:

```bash
docker compose exec backend python -m app.cli create-user --email lezer@voorbeeld.nl --name "Lezer" --password "<wachtwoord>"
```

Open daarna `http://localhost:3000`.

### Lokaal zonder Docker (ontwikkeling)

Backend:
```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"
.venv/Scripts/alembic upgrade head
.venv/Scripts/python -m app.cli create-user --email lezer@voorbeeld.nl --name "Lezer" --password "<wachtwoord>"
.venv/Scripts/uvicorn app.main:app --reload --port 8000
```

Frontend:
```bash
cd frontend
npm install
npm run dev
```

## Lokale controles

Backend (vanuit `backend/`):
```bash
.venv/Scripts/alembic heads
.venv/Scripts/ruff check .
.venv/Scripts/pytest -q
```

Frontend (vanuit `frontend/`):
```bash
npm run lint
npm run typecheck
npm test
npm run build
```

Zie [docs/LEZEN.md](docs/LEZEN.md) voor uitgebreide uitleg over krantenlogins, IMAP-nieuwsbrieven, geplande taken (`python -m app.cli run-jobs`) en Railway-deployment.

# Spielplatzkontrolle

Webanwendung zur Kontrolle von Spielplätzen und zur Bearbeitung von Inspektionen und Mängeln. Frontend und Backend sind in einem Python-Projekt zusammengefasst.

## Technologie

Python 3.11+, Django, Django REST Framework, PostgreSQL/PostGIS sowie HTML, CSS und JavaScript. Die Anwendung wird über Gunicorn als WSGI-Dienst betrieben.

## Lokale Entwicklung

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[django,production]'
cp .env.example .env
# .env mit geeigneten lokalen Entwicklungswerten ausfüllen
./start.sh
```

Keine Zugangsdaten, produktiven Datenbankverbindungen oder Schlüssel ins Repository übernehmen. Für Tests und optionale Qualitätswerkzeuge siehe `requirements/`, `tests/` und `pyproject.toml`.

## Lokale Tests

Die folgenden Befehle werden im Repository-Verzeichnis unter Linux, macOS oder WSL ausgeführt (Python 3.11+, empfohlen 3.12; Docker für Datenbanktests). Nur isolierte Testdatenbanken und Testschlüssel verwenden, keine produktive `.env` laden.

### Python- und Django-Tests

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements/ci.txt
python -m pip install --no-build-isolation --no-deps -e '.[django,production]'
export PLAYGROUND_SECURITY_KEY=local-test-key-not-for-deployment-32-characters
export SMTP_FROM=test@example.invalid
python -m unittest discover -s tests -v
```

## Benutzeridentität (UUID)

Die App erzeugt UUIDs bei Neuregistrierungen explizit, ohne Datenbank-DEFAULT oder generierenden Trigger. So können bestehende UUIDs bei späteren Oracle-Importen unverändert übernommen werden; fehlende UUIDs fallen beim Import als Fehler auf. Die fachliche FID bleibt bis zur Ablösung unter Oracle-Hoheit.

## Hinweis

Diese Software wurde mit KI-Unterstützung entwickelt.

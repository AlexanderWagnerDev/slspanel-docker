# SLSPanel 🎥

[![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white)](https://hub.docker.com/r/alexanderwagnerdev/slspanel)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)

A modern web-based control panel for [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla),
the SRT Live Server with integrated SRTLA. Manage your streams, monitor players, and track
statistics with an intuitive interface.

## ✨ Features

- 📺 **Stream Management** - View and control live streams and connected players
- 🔗 **Easy URL Access** - Publishing and playback URLs with one-click copy functionality
- 📊 **Real-Time Statistics** - Monitor bitrate, latency, and connection quality
- 🔐 **Optional Authentication** - Configurable admin login via environment variable
- ⚙️ **REST API Integration** - Seamless communication with SLS server
- 🐳 **Docker Ready** - Easy deployment with Docker Compose

## 🚀 Quick Start

### Prerequisites

- Docker and Docker Compose v2 installed
- Running [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla) instance
- sls-srtla API key (`ak_…`) with `write` permission; deleting streams needs `admin`

### sls-srtla

The panel talks to the sls-srtla v0.1.0 REST API (`/api/v1`). The classic SLS endpoints
(`/api/stream-ids`, `/stats/{player}`) are no longer used, so the panel does not work against the
old srt-live-server.

- `SLS_API_URL` is the sls-srtla HTTP API, port `8080` by default. If the server publishes port
  `8789` on the host, use that port for host access; `SLS_STATS_PORT` must match the public stats
  URL.
- `SLS_API_KEY` is an sls-srtla API key. The first start of sls-srtla prints an admin key once; a
  dedicated key can be created with `POST /api/v1/api-keys`
  (`{"name":"panel","permissions":"admin"}`).
- Live statistics are read by the panel through `GET /api/v1/stats/{publisher}` with the API key.
- The public stats URL for NOALBS accepts a stream or player stats key (`/stats?key=sts_…`).
  sls-srtla returns each stats key only once; the panel shows the stream's key after **Create
  Stream** and after **New Stats Key** (which replaces the old key). Append `&slsstats` for NOALBS'
  `SrtLiveServer` type (publisher name `live`) or `&openirlstats` for its `OpenIRL` type (no
  publisher name). Existing stats keys remain valid; player keys are also accepted by default.
- Player descriptions do not exist in sls-srtla; the description belongs to the stream.

### Stream keys

Keys created in the panel (publisher and player keys) may contain:

- 1–200 characters
- letters `A–Z` and `a–z`, numbers `0–9`
- underscore (`_`), hyphen (`-`) and dot (`.`), but no consecutive dots (`..`)

Slashes (`/`), backslashes, spaces and line breaks are not allowed. sls-srtla uses single-token
stream keys instead of the path-based stream IDs (`group/stream`) of the classic SRT Live Server.
This is not a limitation of the SRT protocol itself, but a deliberate design decision of the
sls-srtla backend and a validation rule of the panel.

Use an underscore, hyphen or dot where you would have used a slash, for example `group_stream1`,
`group-stream1` or `group.stream1`:

```text
Old path-based stream ID: srt-handy/live_123456
Supported stream key:    srt-handy_live_123456
```

When `/api/v1/server` reports legacy publisher aliases as supported and enabled, the panel can add
path-based publisher aliases during stream creation (one per line, at most 20) or to an existing
stream. Alias path segments use the same characters as new stream keys, with at most 256 characters
per alias. Empty or dot segments, consecutive dots, percent encoding, backslashes, whitespace and
wildcards are rejected. Normal publisher and player key validation is unchanged. Existing aliases
are shown only by their non-reversible hint and creation date and are deleted by numeric alias ID;
full aliases and hashes are not displayed. Older or disabled backends keep the normal stream and
player workflows without alias controls.

When `/api/v1/server` reports `capabilities.legacy_stats` as supported and enabled with mode
`legacy_sls_1_5` or `legacy_sls_1_0`, the stream index and stats-key pages also show mode-specific
legacy stats URLs next to the recommended modern authenticated URLs. The backend default is
`disabled`, so older, disabled or unknown backends show no legacy URLs. The legacy stats URLs point
to the backend's opt-in unauthenticated compatibility endpoints, which any web page can read; keep
them firewalled or behind a trusted proxy. The panel emits a legacy URL only when the key can stay
an unchanged literal path; IDs that would need percent-encoding or that HTTP clients normalize (for
example `.`) show only the modern URL.

Imported player keys containing slashes are also preserved. The panel displays the original key,
percent-encodes it in SRT player URLs, and deletes it through a POST form using the numeric stream
ID.

The panel never rewrites a key you enter. Keys that already exist on the server, for example
imported ones, are not changed.

### Installation with Docker Compose (Recommended)

1. Clone the repository:

```bash
git clone https://github.com/AlexanderWagnerDev/slspanel-docker.git
cd slspanel-docker
```

2. Either copy `.env.example` to `.env` and edit it, or edit `docker-compose.yml` directly. The
   provided Compose file reads the variables from `.env` when present:

```yaml
environment:
  REQUIRE_LOGIN: "True" # Enable/disable authentication
  USERNAME: "admin" # Admin username
  PASSWORD: "supersecret" # Admin password
  SLS_API_URL: "http://sls-api-url:8080" # Hostname reachable from the container
  SLS_API_KEY: "your_api_key" # Your SLS API key
  # ... more settings
```

When using `.env`, set `SLS_LANG`, `SLS_ADMIN_USERNAME`, and `SLS_ADMIN_PASSWORD`; the Compose file
maps them to the container's `LANG`, `USERNAME`, and `PASSWORD`. Docker Compose v2
(`docker compose`) is required; Compose v1 may interpolate `$` inside quoted `.env` values and
change passwords. Do not commit the real `.env` because it contains credentials.

3. Start the container:

```bash
docker compose up -d
```

4. Access the panel at `http://localhost:8000`

### Installation with Docker Run

For manual deployment:

```bash
docker run -d \
  --name slspanel \
  -e REQUIRE_LOGIN=True \
  -e USERNAME=admin \
  -e PASSWORD=supersecret \
  -e SLS_API_URL=http://sls-api-url:8080 \
  -e SLS_API_KEY=your_api_key \
  -e SLS_DOMAIN_IP=localhost \
  -e LANG=en \
  -e TZ=Europe/Vienna \
  -e SRT_PUBLISH_PORT=4001 \
  -e SRT_PLAYER_PORT=4000 \
  -e SRTLA_PUBLISH_PORT=5000 \
  -e SLS_STATS_PORT=8080 \
  -p 8000:8000/tcp \
  alexanderwagnerdev/slspanel:latest
```

## ⚙️ Configuration

### Environment Variables

| Variable                     | Description                                                                         | Default                 | Required         |
| ---------------------------- | ----------------------------------------------------------------------------------- | ----------------------- | ---------------- |
| `REQUIRE_LOGIN`              | Enable authentication (`True`/`False`)                                              | `False`                 | No               |
| `USERNAME`                   | Admin username                                                                      | `admin`                 | If login enabled |
| `PASSWORD`                   | Admin password                                                                      | -                       | If login enabled |
| `SLS_API_URL`                | sls-srtla HTTP API                                                                  | `http://localhost:8080` | Yes              |
| `SLS_API_KEY`                | sls-srtla API key (`write`, `admin` to delete streams)                              | -                       | Yes              |
| `SLS_DOMAIN_IP`              | Domain or IP for stream URLs                                                        | `localhost`             | Yes              |
| `LANG`                       | Interface language (`en`/`de`)                                                      | `en`                    | No               |
| `TZ`                         | Timezone                                                                            | `UTC`                   | No               |
| `SRT_PUBLISH_PORT`           | SRT publishing port                                                                 | `4001`                  | Yes              |
| `SRT_PLAYER_PORT`            | SRT playback port                                                                   | `4000`                  | Yes              |
| `SRTLA_PUBLISH_PORT`         | SRTLA publishing port                                                               | `5000`                  | Yes              |
| `SLS_STATS_DOMAIN_IP`        | Domain or IP used in copied statistics URLs                                         | `SLS_DOMAIN_IP`         | No               |
| `SLS_STATS_PUBLIC_DOMAIN_IP` | Public domain or IP used in copied statistics URLs, overrides `SLS_STATS_DOMAIN_IP` | `SLS_STATS_DOMAIN_IP`   | No               |
| `SLS_STATS_SCHEME`           | Scheme for statistics URLs (`http`/`https`)                                         | `http`                  | No               |
| `SLS_STATS_PORT`             | Public port of the sls-srtla `/stats` route (the API port)                          | `8080`                  | No               |

When `REQUIRE_LOGIN=True`, `PASSWORD` must be non-empty and must not be the literal example password
`password`. The container refuses to start otherwise. If an existing database still contains a
superuser with the example password, startup also fails and asks the operator to change or
deactivate that account. That legacy account is not modified automatically; the configured operator
account is created or updated before this check. Because the SQLite database is ephemeral,
recreating the container also starts from a fresh database.

### Example Configuration

Minimal setup without authentication:

```yaml
environment:
  REQUIRE_LOGIN: "False"
  SLS_API_URL: "http://sls-server:8080"
  SLS_API_KEY: "myapikey123"
  SLS_DOMAIN_IP: "streaming.example.com"
```

## 🔧 Troubleshooting

### Cannot connect to SLS server

- Verify `SLS_API_URL` is correct and reachable from the container
- Use a hostname or IP reachable from the container; `localhost` inside the container is the panel
  container, not the Docker host
- Check that `SLS_API_KEY` is a valid sls-srtla API key (`ak_…`); a 401/403 means a wrong key or
  missing permission
- Ensure sls-srtla is running and `GET /healthz` on the API port answers

### Login not working

- Verify `REQUIRE_LOGIN` is set to `True`
- Check `USERNAME` and `PASSWORD` are configured
- Clear browser cache and cookies

### View container logs

```bash
docker compose logs -f slspanel
```

## 📋 Changelog

See [CHANGELOG.md](CHANGELOG.md).

## 📝 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

## 🤝 Support

For questions, issues, or feature requests:

- Open an [issue on GitHub](https://github.com/AlexanderWagnerDev/slspanel-docker/issues)
- Check existing issues for solutions

## 🔗 Related Projects

- [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla) - The streaming server this panel
  manages

---

## SLSPanel 🎥

_[Deutsche Version]_

[![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white)](https://hub.docker.com/r/alexanderwagnerdev/slspanel)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](https://opensource.org/licenses/MIT)

Ein modernes webbasiertes Control Panel für
[sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla), den SRT Live Server mit integriertem
SRTLA. Verwalte deine Streams, überwache Player und tracke Statistiken mit einer intuitiven
Benutzeroberfläche.

### ✨ Features

- 📺 **Stream-Verwaltung** - Live-Streams und verbundene Player anzeigen und steuern
- 🔗 **Einfacher URL-Zugriff** - Publishing- und Playback-URLs mit Ein-Klick-Kopierfunktion
- 📊 **Echtzeit-Statistiken** - Bitrate, Latenz und Verbindungsqualität überwachen
- 🔐 **Optionale Authentifizierung** - Konfigurierbarer Admin-Login per Umgebungsvariable
- ⚙️ **REST-API-Integration** - Nahtlose Kommunikation mit dem SLS-Server
- 🐳 **Docker-Ready** - Einfaches Deployment mit Docker Compose

### 🚀 Schnellstart

#### Voraussetzungen

- Docker und Docker Compose v2 installiert
- Laufende [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla) Instanz
- sls-srtla API-Key (`ak_…`) mit `write`-Berechtigung; zum Löschen von Streams wird `admin` benötigt

#### sls-srtla

Das Panel spricht mit der REST-API von sls-srtla v0.1.0 (`/api/v1`). Die klassischen SLS-Endpunkte
(`/api/stream-ids`, `/stats/{player}`) werden nicht mehr verwendet; mit dem alten srt-live-server
funktioniert das Panel daher nicht.

- `SLS_API_URL` ist die HTTP-API von sls-srtla, standardmäßig Port `8080`. Wenn der Server auf dem
  Host Port `8789` veröffentlicht, verwende diesen für den Hostzugriff; `SLS_STATS_PORT` muss zum
  öffentlichen Stats-Port passen.
- `SLS_API_KEY` ist ein sls-srtla API-Key. Der erste Start von sls-srtla gibt einmalig einen
  Admin-Key aus; ein eigener Key lässt sich mit `POST /api/v1/api-keys`
  (`{"name":"panel","permissions":"admin"}`) anlegen.
- Live-Statistiken liest das Panel über `GET /api/v1/stats/{publisher}` mit dem API-Key.
- Die öffentliche Stats-URL für NOALBS akzeptiert einen Stats-Key des Streams oder Players
  (`/stats?key=sts_…`). sls-srtla gibt jeden Stats-Key nur einmal zurück; das Panel zeigt den Key
  des Streams nach **Stream erstellen** und nach **Neuer Stats-Key** an (der alte Key wird dabei
  ersetzt). Für NOALBS `&slsstats` (Typ `SrtLiveServer`, Publisher-Name `live`) oder `&openirlstats`
  (Typ `OpenIRL`, ohne Publisher-Name) anhängen. Vorhandene Stats-Keys bleiben gültig; Player-Keys
  werden standardmäßig ebenfalls akzeptiert.
- Player-Beschreibungen gibt es in sls-srtla nicht; die Beschreibung gehört zum Stream.

#### Stream-Keys

Im Panel erstellte Keys (Publisher- und Player-Keys) dürfen enthalten:

- 1–200 Zeichen
- Buchstaben `A–Z` und `a–z`, Zahlen `0–9`
- Unterstrich (`_`), Bindestrich (`-`) und Punkt (`.`), aber keine aufeinanderfolgenden Punkte
  (`..`)

Schrägstriche (`/`), Backslashes, Leerzeichen und Zeilenumbrüche sind nicht erlaubt. sls-srtla
verwendet einzelne Stream-Key-Tokens anstelle der pfadbasierten Stream-IDs (`group/stream`) des
klassischen SRT Live Servers. Das ist keine Einschränkung des SRT-Protokolls an sich, sondern eine
bewusste Designentscheidung des sls-srtla-Backends und eine Validierungsregel des Panels.

Verwende statt eines Schrägstrichs einen Unterstrich, Bindestrich oder Punkt, zum Beispiel
`group_stream1`, `group-stream1` oder `group.stream1`:

```text
Alte pfadbasierte Stream-ID: srt-handy/live_123456
Unterstützter Stream-Key:    srt-handy_live_123456
```

Wenn `/api/v1/server` Legacy-Publisher-Aliase als unterstützt und aktiviert meldet, kann das Panel
pfadbasierte Publisher-Aliase beim Erstellen eines Streams (einer pro Zeile, höchstens 20) oder zu
einem bestehenden Stream hinzufügen. Alias-Pfadsegmente verwenden dieselben Zeichen wie neue
Stream-Keys, mit höchstens 256 Zeichen pro Alias. Leere Segmente oder Punktsegmente,
aufeinanderfolgende Punkte, Prozentkodierung, Backslashes, Leerräume und Platzhalter werden
abgelehnt. Die normale Validierung von Publisher- und Player-Keys bleibt unverändert. Bestehende
Aliase werden nur mit ihrem nicht umkehrbaren Hinweis und Erstellungsdatum angezeigt und über die
numerische Alias-ID gelöscht; vollständige Aliase und Hashes werden nicht angezeigt. Bei älteren
oder deaktivierten Backends funktionieren Streams und Player ohne Alias-Steuerelemente wie bisher.

Wenn `/api/v1/server` `capabilities.legacy_stats` als unterstützt und aktiviert mit Modus
`legacy_sls_1_5` oder `legacy_sls_1_0` meldet, zeigen Stream-Index und Stats-Key-Seiten zusätzlich
modusabhängige Legacy-Statistik-URLs neben den empfohlenen modernen authentifizierten URLs. Der
Backend-Standard ist `disabled`; ältere, deaktivierte oder unbekannte Backends zeigen daher keine
Legacy-URLs. Die Legacy-Statistik-URLs verweisen auf die opt-in-unauthentifizierten
Kompatibilitätsendpunkte des Backends, die jede Webseite lesen kann; halte sie hinter Firewall oder
einem vertrauenswürdigen Proxy. Das Panel gibt Legacy-URLs nur aus, wenn der Key unverändert als
wörtlicher Pfad bleiben kann; IDs, die prozentkodiert werden müssten oder die HTTP-Clients
normalisieren (zum Beispiel `.`), zeigen nur die moderne URL.

Importierte Player-Keys mit Schrägstrichen bleiben ebenfalls erhalten. Das Panel zeigt den
ursprünglichen Key an, kodiert ihn in SRT-Player-URLs per Prozentkodierung und löscht ihn über ein
POST-Formular mit der numerischen Stream-ID.

Das Panel schreibt eingegebene Keys nie um. Bereits auf dem Server vorhandene, zum Beispiel
importierte Keys werden nicht verändert.

#### Installation mit Docker Compose (Empfohlen)

1. Repository klonen:

```bash
git clone https://github.com/AlexanderWagnerDev/slspanel-docker.git
cd slspanel-docker
```

2. Entweder `.env.example` nach `.env` kopieren und bearbeiten oder `docker-compose.yml` direkt
   bearbeiten. Die mitgelieferte Compose-Datei liest die Variablen aus `.env`, falls vorhanden:

```yaml
environment:
  REQUIRE_LOGIN: "True" # Authentifizierung aktivieren/deaktivieren
  USERNAME: "admin" # Admin-Benutzername
  PASSWORD: "supersecret" # Admin-Passwort
  SLS_API_URL: "http://sls-api-url:8080" # Vom Container erreichbarer Hostname
  SLS_API_KEY: "your_api_key" # Dein SLS API-Key
  # ... weitere Einstellungen
```

Bei Verwendung von `.env` `SLS_LANG`, `SLS_ADMIN_USERNAME` und `SLS_ADMIN_PASSWORD` setzen; die
Compose-Datei überträgt sie auf `LANG`, `USERNAME` und `PASSWORD` des Containers. Docker Compose v2
(`docker compose`) ist erforderlich; Compose v1 kann `$` in gequoteten `.env`-Werten interpolieren
und Passwörter verändern. Die echte `.env` nicht committen, da sie Zugangsdaten enthält.

3. Container starten:

```bash
docker compose up -d
```

4. Panel unter `http://localhost:8000` aufrufen

#### Installation mit Docker Run

Für manuelles Deployment:

```bash
docker run -d \
  --name slspanel \
  -e REQUIRE_LOGIN=True \
  -e USERNAME=admin \
  -e PASSWORD=supersecret \
  -e SLS_API_URL=http://sls-api-url:8080 \
  -e SLS_API_KEY=your_api_key \
  -e SLS_DOMAIN_IP=localhost \
  -e LANG=de \
  -e TZ=Europe/Vienna \
  -e SRT_PUBLISH_PORT=4001 \
  -e SRT_PLAYER_PORT=4000 \
  -e SRTLA_PUBLISH_PORT=5000 \
  -e SLS_STATS_PORT=8080 \
  -p 8000:8000/tcp \
  alexanderwagnerdev/slspanel:latest
```

### ⚙️ Konfiguration

#### Umgebungsvariablen

| Variable                     | Beschreibung                                                                               | Standard                | Erforderlich |
| ---------------------------- | ------------------------------------------------------------------------------------------ | ----------------------- | ------------ |
| `REQUIRE_LOGIN`              | Authentifizierung aktivieren (`True`/`False`)                                              | `False`                 | Nein         |
| `USERNAME`                   | Admin-Benutzername                                                                         | `admin`                 | Bei Login    |
| `PASSWORD`                   | Admin-Passwort                                                                             | -                       | Bei Login    |
| `SLS_API_URL`                | HTTP-API von sls-srtla                                                                     | `http://localhost:8080` | Ja           |
| `SLS_API_KEY`                | sls-srtla API-Key (`write`, `admin` zum Löschen von Streams)                               | -                       | Ja           |
| `SLS_DOMAIN_IP`              | Domain oder IP für Stream-URLs                                                             | `localhost`             | Ja           |
| `LANG`                       | Sprache der Oberfläche (`en`/`de`)                                                         | `en`                    | Nein         |
| `TZ`                         | Zeitzone                                                                                   | `UTC`                   | Nein         |
| `SRT_PUBLISH_PORT`           | SRT Publishing-Port                                                                        | `4001`                  | Ja           |
| `SRT_PLAYER_PORT`            | SRT Playback-Port                                                                          | `4000`                  | Ja           |
| `SRTLA_PUBLISH_PORT`         | SRTLA Publishing-Port                                                                      | `5000`                  | Ja           |
| `SLS_STATS_DOMAIN_IP`        | Domain oder IP in kopierten Statistik-URLs                                                 | `SLS_DOMAIN_IP`         | Nein         |
| `SLS_STATS_PUBLIC_DOMAIN_IP` | Öffentliche Domain oder IP in kopierten Statistik-URLs, überschreibt `SLS_STATS_DOMAIN_IP` | `SLS_STATS_DOMAIN_IP`   | Nein         |
| `SLS_STATS_SCHEME`           | Schema für Statistik-URLs (`http`/`https`)                                                 | `http`                  | Nein         |
| `SLS_STATS_PORT`             | Öffentlicher Port der sls-srtla `/stats`-Route (der API-Port)                              | `8080`                  | Nein         |

Wenn `REQUIRE_LOGIN=True` gesetzt ist, muss `PASSWORD` nicht leer und darf nicht das literale
Beispielpasswort `password` sein. Der Container startet sonst nicht. Enthält eine bestehende
Datenbank noch einen Superuser mit dem Beispielpasswort, schlägt der Start ebenfalls fehl und
fordert den Betreiber auf, dieses Konto zu ändern oder zu deaktivieren. Dieses Altkonto wird nicht
automatisch verändert; das konfigurierte Betreiberkonto wird vor dieser Prüfung erstellt oder
aktualisiert. Da die SQLite-Datenbank ephemer ist, startet auch ein neu erstellter Container mit
einer frischen Datenbank.

#### Beispiel-Konfiguration

Minimale Einrichtung ohne Authentifizierung:

```yaml
environment:
  REQUIRE_LOGIN: "False"
  SLS_API_URL: "http://sls-server:8080"
  SLS_API_KEY: "myapikey123"
  SLS_DOMAIN_IP: "streaming.example.com"
```

### 🔧 Fehlerbehebung

#### Verbindung zum SLS-Server nicht möglich

- Überprüfe, ob `SLS_API_URL` korrekt ist und vom Container aus erreichbar
- Prüfe, ob `SLS_API_KEY` ein gültiger sls-srtla API-Key (`ak_…`) ist; 401/403 bedeutet falscher Key
  oder fehlende Berechtigung
- Stelle sicher, dass sls-srtla läuft und `GET /healthz` auf dem API-Port antwortet

#### Login funktioniert nicht

- Überprüfe, ob `REQUIRE_LOGIN` auf `True` gesetzt ist
- Prüfe, ob `USERNAME` und `PASSWORD` konfiguriert sind
- Lösche Browser-Cache und Cookies

#### Container-Logs anzeigen

```bash
docker compose logs -f slspanel
```

### 📋 Änderungsprotokoll

Siehe [CHANGELOG.md](CHANGELOG.md) (Englisch).

### 📝 Lizenz

Dieses Projekt ist unter der MIT-Lizenz lizenziert - siehe [LICENSE](LICENSE) Datei für Details.

### 🤝 Support

Für Fragen, Probleme oder Feature-Requests:

- Öffne ein [Issue auf GitHub](https://github.com/AlexanderWagnerDev/slspanel-docker/issues)
- Prüfe bestehende Issues für Lösungen

### 🔗 Verwandte Projekte

- [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla) - Der Streaming-Server, den dieses
  Panel verwaltet

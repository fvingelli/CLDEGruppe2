# Cloudwalker – Fitness-Tracker in der AWS-Cloud

Du erfasst oder importierst Trainings, die Cloud berechnet Tempo, Geschwindigkeit, Kalorien und Statistiken, und jedes Training ist **privat** oder **öffentlich** (Community-Feed). Dazu gibt es eine Galaxie-Wertung mit Planeten, Abzeichen und Profilbildern.

**Live:** https://fvingelli.github.io/CLDEGruppe2/

```
Browser (GitHub Pages, HTTPS)
   │  Login (E-Mail + Passwort)         ┌──────────────┐
   ├───────────────────────────────────►│   Cognito    │
   │  JWT                               └──────────────┘
   │  alle Routen ausser /feed (JWT)  ┌─────────────┐  ┌────────┐  ┌───────────────────────────┐
   └─────────────────────────────────►│ API Gateway ├─►│ Lambda ├─►│ DynamoDB                  │
      /feed (ohne Login)              └─────────────┘  └───┬────┘  │  cloudwalker-workouts     │
                                                           │       │   (Index: nur public)     │
                                          Secrets Manager ◄┤       └───────────────────────────┘
                                          (Garmin-Tokens)  └──► Garmin Connect (extern)
```

Das Frontend ist Vanilla JavaScript ohne Framework und ohne Build-Schritt. Das Backend ist eine einzige Lambda (Python 3.12) hinter einer HTTP API. Alle AWS-Ressourcen werden mit CloudFormation (`template.yaml`) als ein Stack erstellt.

## Datenmodell (DynamoDB)

| Tabelle | Schlüssel | Inhalt |
|---|---|---|
| `cloudwalker-workouts` | `userId` (Partition) + `workoutId` (Sort) | Alle Daten in einer Tabelle. GSI `feed-index` (`feedPk` + `createdAt`) enthält nur öffentliche Trainings. |

Drei Arten von Einträgen liegen in derselben Tabelle:

| Eintrag | Schlüssel | Inhalt |
|---|---|---|
| Training | `userId` + `workoutId` (Zeitstempel und Zufallsteil) | Sport, Datum, Dauer, Distanz, abgeleitete Werte, `visibility`, bei öffentlichen `feedPk` |
| Profil | `userId` + `#profile` | Nickname, Abzeichen, Profilbild |
| Nickname-Reservierung | `NICK#<nickname klein>` + `#nick` | `ownerId`, damit jeder Nickname nur einmal vergeben wird. Profil und Reservierung werden in einer Transaktion geschrieben. |

## Funktionen

- Registrierung und Login mit E-Mail-Bestätigung (Cognito), «Passwort vergessen» mit Code per E-Mail
- Konto löschen (unter Profil, mit Passwort): entfernt alle eigenen Daten und den Cognito-Benutzer
- Trainings erfassen, ändern und löschen, acht Sportarten
- Serverseitig berechnet: Tempo, km/h, Kalorien, Statistiken, Serie, Bestleistungen
- Community-Feed mit Filtern, Suche, Sortierung und «Mehr laden» (Seitenweise)
- Import von GPX, TCX, FIT und ZIP (wird im Browser gelesen) mit Vorschau vor dem Speichern
- Strava-Aktivitäten: per GPX-Export aus Strava und Datei-Upload (die Strava-API verlangt seit 2026 ein Abo, deshalb keine direkte Anbindung)
- Garmin-Connect-Import über das Backend (Vorschau, Speichern erst nach Bestätigung)
- Galaxie-Multiplikator, Planeten-Leiter, Abzeichen, Profilbild und Nickname
- Hell- und Dunkelmodus, responsives Layout
- Demo-Modus ohne Backend (Daten nur lokal im Browser)

## Projektstruktur

| Pfad | Inhalt |
|---|---|
| `index.html` | Grundgerüst der Single-Page-App, lädt CSS und Skripte |
| `config.js` | `region`, `userPoolClientId`, `apiUrl` (aus den CloudFormation-Outputs) |
| `css/` | Design-Tokens, Layout, Komponenten, Effekte, Navigation |
| `js/core/`, `js/api/`, `js/ui/`, `js/features/` | Hilfsfunktionen, Cloud- und Demo-Backend, Himmel und Navigation, Ansichten |
| `assets/images/` | Logo und Favicon |
| `lambda_function.py` | Die gesamte Backend-Logik (Lambda `cloudwalker-api`) |
| `template.yaml` | CloudFormation: DynamoDB-Tabelle, Cognito, Lambda, HTTP API mit 15 Routen |
| `requirements.txt` | Python-Abhängigkeiten der Lambda |
| `deploy_garmin.sh` | Baut das Paket, sichert den laufenden Stand, deployt und prüft |
| `tests/` | Unit-Tests des Backends |

## Was wo passiert

| Schritt | Wo |
|---|---|
| Erfassen | Formular im Browser → `POST /workouts` |
| Verarbeiten | Lambda: Validierung, Tempo (min/km), km/h, Kalorien (MET × Gewicht × Stunden), Statistik, Serie, Bestleistungen |
| Privat / öffentlich | Feld `visibility`. Nur öffentliche Einträge bekommen das Attribut `feedPk` (`PUBLIC#JJJJ-WW`, eine Partition pro Kalenderwoche) und landen im Index `feed-index` (Sparse Index). Private Trainings sind per Design nie im Feed. |
| Datenschutz | Öffentliche Trainings brauchen einen Nickname (im Profil gesetzt); ohne Nickname erscheint nur eine anonyme Kennung, nie die E-Mail. Der Feed zeigt den Nickname, nie E-Mail, User-ID oder Gewicht. «Konto löschen» entfernt alle Daten der Person (`DELETE /account`). Jede Route ausser `/feed` verlangt ein gültiges Cognito-Token; die Lambda liest und schreibt nur Einträge der eigenen User-ID. |
| Galaxie und Profil | Die Lambda berechnet die Galaxie-km und speichert Abzeichen und Profilbild nur, wenn der Planet erreicht ist. Der Browser zeigt sie an. |
| Dateiimport | GPX, TCX, FIT und ZIP werden im Browser gelesen. Gespeichert wird über das normale `POST /workouts`. |
| Garmin | Die Lambda meldet sich mit den Daten der Person bei Garmin an, speichert nur die Tokens pro Person in Secrets Manager, holt damit Aktivitäten und liefert eine Vorschau. Gespeichert wird erst nach Bestätigung. |

## API

| Methode | Pfad | Auth |
|---|---|---|
| `POST` / `GET` | `/workouts` | JWT |
| `PUT` / `DELETE` | `/workouts/{id}` | JWT |
| `GET` | `/stats?today=JJJJ-MM-TT` | JWT |
| `GET` | `/feed?limit=&nextToken=` | keine |
| `GET` / `PUT` | `/profile` | JWT |
| `PUT` | `/profile/equip` | JWT |
| `GET` | `/garmin/status`, `/garmin/activities` | JWT + Freigabe |
| `POST` | `/garmin/connect` (E-Mail und Passwort von Garmin) | JWT + Freigabe |
| `POST` | `/garmin/import/{activityId}` (nur Vorschau) | JWT + Freigabe |
| `DELETE` | `/garmin/disconnect` | JWT + Freigabe |
| `DELETE` | `/account` (Trainings, Profil, Nickname, Garmin-Secret löschen) | JWT |

## Lokal ausprobieren (ohne AWS)

Leere `apiUrl` in `config.js` und öffne `index.html` im Browser. Die App läuft dann im Demo-Modus mit lokalem Speicher und ein paar Beispiel-Posts im Feed.

## Deploy im AWS Learner Lab

Voraussetzung: AWS CloudShell oder die AWS CLI mit den Credentials aus dem Learner Lab («AWS Details»).

**Erstes Mal (Stack erstellen):**

```bash
# 1) Code-Bucket anlegen
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
CODE_BUCKET=cloudwalker-code-$ACCOUNT
aws s3 mb s3://$CODE_BUCKET

# 2) Lambda-Paket bauen (Linux, Python 3.12) und hochladen
pip install -r requirements.txt -t package --platform manylinux2014_x86_64 --only-binary=:all: --python-version 3.12
pip install fitparse -t package
zip -r cloudwalker-lambda.zip lambda_function.py package
aws s3 cp cloudwalker-lambda.zip s3://$CODE_BUCKET/

# 3) Stack erstellen (nutzt die vorhandene LabRole, es werden keine IAM-Rollen angelegt)
ROLE=$(aws iam get-role --role-name LabRole --query Role.Arn --output text)
aws cloudformation deploy --stack-name cloudwalker --template-file template.yaml \
  --parameter-overrides LabRoleArn=$ROLE CodeBucket=$CODE_BUCKET

# 4) Outputs lesen
aws cloudformation describe-stacks --stack-name cloudwalker \
  --query "Stacks[0].Outputs" --output table
```

Danach `config.js` ausfüllen: `region`, `userPoolClientId`, `apiUrl` aus den Outputs (`apiUrl` ohne `/` am Ende), committen und pushen. GitHub Pages liefert die Seite aus (Repository-Einstellungen → Pages → Branch `main`).

**Code ändern (Lambda neu deployen):**

```bash
bash deploy_garmin.sh
```

Das Skript prüft die Dateien im Home-Verzeichnis der CloudShell, sichert den laufenden Stand, baut das Paket, deployt und prüft Routen, Feed und Garmin-Bibliothek. Bei einem Fehler nennt es den Befehl zum Zurückspielen.

Beim Registrieren schickt Cognito einen Bestätigungscode per E-Mail. Die App fragt ihn direkt ab.

## Garmin Connect verbinden

Jede Person verbindet ihr **eigenes** Garmin-Konto direkt in der App: Import → Tab «Garmin» → E-Mail und Passwort von Garmin Connect eingeben → «Verbinden». Das Passwort wird nur für die Anmeldung verwendet und nicht gespeichert. Gespeichert werden nur die Anmelde-Tokens, getrennt pro Person im Secret `cloudwalker/garmin-tokens/<User-ID>`. Konten mit Zwei-Faktor-Code werden in der App nicht unterstützt; dafür gibt es den Dateiimport.

Wer Garmin nutzen darf, steuert der Stack-Parameter `GarminAllowedUser`:

- leer: alle angemeldeten Nutzer
- E-Mail-Adressen mit Komma getrennt: nur diese Konten. Die erste Adresse behält das alte gemeinsame Secret `cloudwalker/garmin-tokens`.

Ändern geht mit `bash deploy_garmin.sh` (das Skript fragt danach) oder in der CloudFormation-Konsole unter «Stack aktualisieren».

## Tests

```bash
AWS_DEFAULT_REGION=us-east-1 python -m pytest tests/ -v
```

Die Tests ersetzen `fitparse` und andere Abhängigkeiten mit `unittest.mock`. Für den vollständigen Lauf müssen `fitparse` und `boto3` installiert sein.

## Hinweise und Grenzen

- Das Frontend läuft über HTTPS (GitHub Pages). S3 wird nur für das Lambda-ZIP verwendet.
- Die Lambda hat 29 s Timeout, weil API Gateway Integrationen nach 30 s abbricht.
- Der Feed liest die letzten 12 Kalenderwochen (plus ältere Einträge der ersten Version mit `feedPk = PUBLIC`). Ältere öffentliche Trainings erscheinen nicht mehr im Feed.
- Plausibilitätsprüfung (Backend und Formular, dieselben Grenzen): Es zählt die Durchschnittsgeschwindigkeit aus Distanz und Dauer. Erlaubt sind laufen 3–24 km/h (max. 250 km), radfahren 5–60 (500 km), schwimmen 0,5–6 (30 km), wandern und gehen 1–9 (80 km); Krafttraining und Yoga haben keine Distanz, «Sonstiges» ist frei. 10 km in 10 Minuten (60 km/h) wird bei Laufen, Gehen, Wandern und Schwimmen abgelehnt.
- `GET /workouts` liefert höchstens 500 Einträge, `GET /stats` liest nur die erste Seite einer Abfrage. Eine Paginierung fehlt.
- Jede Person verbindet ihr eigenes Garmin-Konto; das Garmin-Passwort läuft dabei einmal durch die Lambda (wird weder gespeichert noch geloggt).
- `garminconnect` ist eine inoffizielle Bibliothek. Garmin kann Anmeldungen von AWS-Adressen blockieren; der Import per FIT/ZIP-Datei funktioniert unabhängig davon.
- CORS erlaubt alle Ursprünge (`*`) und die Lambda nutzt die breite `LabRole`. Für Produktion einschränken.
- Lambda-Code ändern ohne Skript: ZIP neu bauen, dann `aws lambda update-function-code --function-name cloudwalker-api --zip-file fileb://cloudwalker-lambda.zip`.
- Aufräumen: Code-Bucket leeren (`aws s3 rm s3://<bucket> --recursive`), dann `aws cloudformation delete-stack --stack-name cloudwalker`.
- Naheliegende Erweiterungen: Likes und Kommentare im Feed, Monatsauswertung, Ziele, CloudWatch-Dashboard.

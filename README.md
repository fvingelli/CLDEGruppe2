# Cloudwalker – Fitness-Tracker in der AWS-Cloud

Du erfasst oder importierst Trainings, die Cloud berechnet Tempo, Geschwindigkeit, Kalorien und Statistiken, und jedes Training ist **privat** oder **öffentlich** (Community-Feed). Dazu gibt es eine Galaxie-Wertung mit Planeten, Abzeichen und Profilbildern.

**Live:** https://fvingelli.github.io/CLDEGruppe2/

```
Browser (GitHub Pages, HTTPS)
   │  Login (E-Mail + Passwort)         ┌──────────────┐
   ├───────────────────────────────────►│   Cognito    │
   │  JWT                               └──────────────┘
   │  alle Routen ausser /feed (JWT)  ┌─────────────┐  ┌────────┐  ┌──────────────────────┐
   └─────────────────────────────────►│ API Gateway ├─►│ Lambda ├─►│ DynamoDB             │
      /feed (ohne Login)              └─────────────┘  └───┬────┘  │  Tabelle: Trainings  │
                                                           │       │  Index: nur public   │
                                          Secrets Manager ◄┤       └──────────────────────┘
                                          (Garmin-Tokens)  └──► Garmin Connect (extern)
```

Das Frontend ist Vanilla JavaScript ohne Framework und ohne Build-Schritt. Das Backend ist eine einzige Lambda (Python 3.12) hinter einer HTTP API. Alle AWS-Ressourcen werden mit CloudFormation (`template.yaml`) als ein Stack erstellt.

## Funktionen

- Registrierung und Login mit E-Mail-Bestätigung (Cognito)
- Trainings erfassen, ändern und löschen, acht Sportarten
- Serverseitig berechnet: Tempo, km/h, Kalorien, Statistiken, Serie, Bestleistungen
- Community-Feed mit Filtern, Suche und Sortierung
- Import von GPX, TCX, FIT und ZIP (wird im Browser gelesen) mit Vorschau vor dem Speichern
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
| `template.yaml` | CloudFormation: DynamoDB, Cognito, Lambda, HTTP API mit 13 Routen |
| `requirements.txt` | Python-Abhängigkeiten der Lambda |
| `deploy_garmin.sh` | Baut das Paket, sichert den laufenden Stand, deployt und prüft |
| `scripts/garmin_login.py` | Einmalige Garmin-Anmeldung, speichert die Tokens in Secrets Manager |
| `tests/` | Unit-Tests des Backends |

## Was wo passiert

| Schritt | Wo |
|---|---|
| Erfassen | Formular im Browser → `POST /workouts` |
| Verarbeiten | Lambda: Validierung, Tempo (min/km), km/h, Kalorien (MET × Gewicht × Stunden), Statistik, Serie, Bestleistungen |
| Privat / öffentlich | Feld `visibility`. Nur öffentliche Einträge bekommen das Attribut `feedPk` und landen im Index `feed-index` (Sparse Index). Private Trainings sind per Design nie im Feed. |
| Datenschutz | Der Feed zeigt Nickname (sonst den Teil der E-Mail vor dem `@`), nie E-Mail, User-ID oder Gewicht. Jede Route ausser `/feed` verlangt ein gültiges Cognito-Token; die Lambda liest und schreibt nur Einträge der eigenen User-ID. |
| Galaxie und Profil | Die Lambda berechnet die Galaxie-km und speichert Abzeichen und Profilbild nur, wenn der Planet erreicht ist. Der Browser zeigt sie an. |
| Dateiimport | GPX, TCX, FIT und ZIP werden im Browser gelesen. Gespeichert wird über das normale `POST /workouts`. |
| Garmin | Die Lambda holt Aktivitäten mit den Tokens aus Secrets Manager und liefert eine Vorschau. Gespeichert wird erst nach Bestätigung. |

## API

| Methode | Pfad | Auth |
|---|---|---|
| `POST` / `GET` | `/workouts` | JWT |
| `PUT` / `DELETE` | `/workouts/{id}` | JWT |
| `GET` | `/stats?today=JJJJ-MM-TT` | JWT |
| `GET` | `/feed` | keine |
| `GET` / `PUT` | `/profile` | JWT |
| `PUT` | `/profile/equip` | JWT |
| `GET` | `/garmin/status`, `/garmin/activities` | JWT + Freigabe |
| `POST` | `/garmin/import/{activityId}` (nur Vorschau) | JWT + Freigabe |
| `DELETE` | `/garmin/disconnect` | JWT + Freigabe |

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

Einmalig in der CloudShell (Python 3.10 oder neuer, `pip install` im aktivierten venv ohne `--user`):

```bash
pip install garminconnect garth boto3
python3 scripts/garmin_login.py --email <deine-garmin-mail>
```

Das Skript fragt Passwort und, falls aktiv, den Zwei-Faktor-Code ab. Es speichert die Tokens nur, wenn sie vollständig sind, im Secret `cloudwalker/garmin-tokens`. Danach den Stack mit `GarminAllowedUser=<E-Mail oder User-ID>` aktualisieren. Im Garmin-Tab der App steht dann «Mit Garmin Connect verbunden». Ohne Eintrag bei `GarminAllowedUser` ist das Feature deaktiviert.

## Tests

```bash
AWS_DEFAULT_REGION=us-east-1 python -m pytest tests/ -v
```

Die Tests ersetzen `fitparse` und andere Abhängigkeiten mit `unittest.mock`. Für den vollständigen Lauf müssen `fitparse` und `boto3` installiert sein.

## Hinweise und Grenzen

- Das Frontend läuft über HTTPS (GitHub Pages). S3 wird nur für das Lambda-ZIP verwendet.
- Die Lambda hat 29 s Timeout, weil API Gateway Integrationen nach 30 s abbricht.
- `GET /workouts` liefert höchstens 500 Einträge, `GET /stats` liest nur die erste Seite einer Abfrage. Eine Paginierung fehlt.
- `garminconnect` ist eine inoffizielle Bibliothek. Garmin kann Anmeldungen von AWS-Adressen blockieren; der Import per FIT/ZIP-Datei funktioniert unabhängig davon.
- CORS erlaubt alle Ursprünge (`*`) und die Lambda nutzt die breite `LabRole`. Für Produktion einschränken.
- Lambda-Code ändern ohne Skript: ZIP neu bauen, dann `aws lambda update-function-code --function-name cloudwalker-api --zip-file fileb://cloudwalker-lambda.zip`.
- Aufräumen: Code-Bucket leeren (`aws s3 rm s3://<bucket> --recursive`), dann `aws cloudformation delete-stack --stack-name cloudwalker`.
- Naheliegende Erweiterungen: Likes und Kommentare im Feed, Monatsauswertung, Ziele, CloudWatch-Dashboard.

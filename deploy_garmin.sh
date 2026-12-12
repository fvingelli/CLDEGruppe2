#!/bin/bash
# Cloudwalker: Garmin-Import + Abzeichen/Profilbilder in EINER Lambda deployen und prüfen.
# Dateien im Home-Verzeichnis (CloudShell: Actions > Upload file): lambda_function.py, template.yaml, requirements.txt, deploy_garmin.sh
# Vorher alte Kopien löschen:  rm -f ~/lambda_function.py ~/template.yaml ~/requirements.txt ~/deploy_garmin.sh
# Aufruf:  bash ~/deploy_garmin.sh
cd ~ || exit 1
STACK=cloudwalker; FN=cloudwalker-api; SECRET=cloudwalker/garmin-tokens
say(){ printf '%s\n' "$*"; }
fail(){ say ""; say "ABBRUCH: $1"; [ -n "${BK:-}" ] && say "Der bisherige Stand ist gesichert: $BK/lambda-live.zip"; say "Schick mir diese Ausgabe, dann sage ich dir den nächsten Schritt."; exit 1; }

say "== 1/6 Dateien prüfen"
for f in lambda_function.py template.yaml requirements.txt; do [ -f "$HOME/$f" ] || fail "$f fehlt im Home-Verzeichnis (Actions > Upload file)."; done
grep -q "def set_equip" lambda_function.py && grep -q "def _get_garmin_client" lambda_function.py || fail "lambda_function.py ist nicht die zusammengeführte Version (set_equip oder Garmin-Code fehlt). 'rm -f ~/lambda_function.py' und neu hochladen."
grep -q "RouteGarminStatus" template.yaml && grep -q "RouteProfileEquip" template.yaml || fail "template.yaml ist nicht die neue Version. 'rm -f ~/template.yaml' und neu hochladen."
python3 -c "import ast,sys; ast.parse(open(sys.argv[1], encoding='utf-8').read())" lambda_function.py 2>/dev/null || fail "lambda_function.py hat einen Syntaxfehler (Upload beschädigt?)."
say "   OK"

say "== 2/6 Sicherung des laufenden Stands"
STAMP=$(date +%Y%m%d-%H%M%S); BK="$HOME/backup-garmin-$STAMP"; mkdir -p "$BK"
curl -s -o "$BK/lambda-live.zip" "$(aws lambda get-function --function-name "$FN" --query Code.Location --output text)" || fail "Die laufende Lambda konnte nicht gesichert werden (läuft das Lab?)."
aws cloudformation get-template --stack-name "$STACK" --query TemplateBody --output text > "$BK/template-live.yaml" 2>/dev/null
OLDUSER=$(aws lambda get-function-configuration --function-name "$FN" --query 'Environment.Variables.GARMIN_ALLOWED_USER' --output text 2>/dev/null); [ "$OLDUSER" = "None" ] && OLDUSER=""
say "   OK: $BK"

say "== 3/6 Wer darf Garmin nutzen?"
say "   Bisher: ${OLDUSER:-alle angemeldeten Nutzer}"
if [ -z "${GARMIN_USER+x}" ]; then
  read -r -p "   Wer darf Garmin nutzen? Enter = unverändert, 'alle' = alle angemeldeten Nutzer, sonst E-Mails mit Komma (die erste behält die bisherigen Tokens): " ANS
else ANS="$GARMIN_USER"; fi
case "$ANS" in "") GUSER="$OLDUSER";; alle|ALLE|Alle) GUSER="";; *) GUSER="$ANS";; esac
say "   Freigeschaltet: ${GUSER:-alle angemeldeten Nutzer}"

say "== Strava (optional): Zugangsdaten der Strava-App"
STRAVA_APP=cloudwalker/strava-app
if aws secretsmanager describe-secret --secret-id "$STRAVA_APP" >/dev/null 2>&1; then
  say "   Strava-App ist schon hinterlegt ($STRAVA_APP). Enter = behalten."
else say "   Noch keine Strava-App hinterlegt. Dafür auf strava.com/settings/api eine App anlegen (Authorization Callback Domain: fvingelli.github.io)."; fi
if [ -z "${STRAVA_CLIENT_ID+x}" ]; then
  read -r -p "   Strava Client-ID (Enter = überspringen/behalten): " STRAVA_CLIENT_ID
  if [ -n "$STRAVA_CLIENT_ID" ]; then read -r -s -p "   Strava Client-Secret (Eingabe bleibt unsichtbar): " STRAVA_CLIENT_SECRET; echo; fi
fi
if [ -n "$STRAVA_CLIENT_ID" ] && [ -n "$STRAVA_CLIENT_SECRET" ]; then
  SV=$(python3 -c 'import json,sys; print(json.dumps({"client_id":sys.argv[1],"client_secret":sys.argv[2]}))' "$STRAVA_CLIENT_ID" "$STRAVA_CLIENT_SECRET")
  aws secretsmanager put-secret-value --secret-id "$STRAVA_APP" --secret-string "$SV" >/dev/null 2>&1 || aws secretsmanager create-secret --name "$STRAVA_APP" --secret-string "$SV" >/dev/null
  say "   Strava-App gespeichert."
fi

say "== 4/6 Lambda-Paket bauen (Garmin-Bibliotheken für Python 3.12)"
W=$(mktemp -d); cp lambda_function.py template.yaml "$W/"; mkdir "$W/package"
pip install -q --target "$W/package" --platform manylinux2014_x86_64 --only-binary=:all: --python-version 3.12 --implementation cp -r requirements.txt 2>&1 | grep -v WARNING | tail -3
pip install -q --no-deps --target "$W/package" "fitparse>=1.2,<2" 2>&1 | grep -v WARNING | tail -3
[ -d "$W/package/garminconnect" ] && [ -d "$W/package/fitparse" ] || fail "Die Bibliotheken konnten nicht installiert werden (pip-Ausgabe oben)."
rm -rf "$W/package/bin" "$W/package/__pycache__"
cd "$W" || exit 1
python3 - <<'PY'
import os, zipfile
with zipfile.ZipFile("cloudwalker-lambda.zip", "w", zipfile.ZIP_DEFLATED) as z:
    z.write("lambda_function.py")
    for r, _, fs in os.walk("package"):
        for f in fs:
            if not f.endswith(".pyc"): z.write(os.path.join(r, f))
print("   ZIP: %.1f MB" % (os.path.getsize("cloudwalker-lambda.zip") / 1e6))
PY

say "== 5/6 Deployen"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || fail "Keine AWS-Verbindung. Ist das Learner Lab gestartet (grüner Punkt)?"
CODE_BUCKET="cloudwalker-code-$ACCOUNT"
ROLE=$(aws iam get-role --role-name LabRole --query Role.Arn --output text) || fail "LabRole nicht gefunden."
aws s3 cp cloudwalker-lambda.zip "s3://$CODE_BUCKET/cloudwalker-lambda.zip" --only-show-errors || fail "Upload ins S3 ($CODE_BUCKET) fehlgeschlagen."
aws cloudformation deploy --stack-name "$STACK" --template-file template.yaml \
  --parameter-overrides "LabRoleArn=$ROLE" "CodeBucket=$CODE_BUCKET" "GarminAllowedUser=$GUSER" "GarminSecretName=$SECRET" --no-fail-on-empty-changeset \
  || fail "CloudFormation-Deploy fehlgeschlagen. Ursache: Konsole > CloudFormation > $STACK > Events (erste rote Zeile)."
aws lambda update-function-code --function-name "$FN" --s3-bucket "$CODE_BUCKET" --s3-key cloudwalker-lambda.zip --query LastModified --output text || fail "Der neue Lambda-Code konnte nicht aktiviert werden."
aws lambda wait function-updated --function-name "$FN"
say "   OK"

say "== 6/6 Nachprüfen"
API_ID=$(aws cloudformation describe-stack-resources --stack-name "$STACK" --query "StackResources[?ResourceType=='AWS::ApiGatewayV2::Api'].PhysicalResourceId" --output text)
API_URL=$(aws cloudformation describe-stacks --stack-name "$STACK" --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
BAD=0; check(){ if [ "$1" = "ok" ]; then say "   OK     $2"; else say "   FEHLER $2"; BAD=$((BAD+1)); fi; }
ROUTES=$(aws apigatewayv2 get-routes --api-id "$API_ID" --query "Items[].RouteKey" --output text | tr '\t' '\n')
for r in "POST /garmin/connect" "GET /garmin/status" "GET /garmin/activities" "POST /garmin/import/{activityId}" "DELETE /garmin/disconnect" "GET /strava/status" "POST /strava/connect" "GET /strava/activity/{activityId}" "DELETE /strava/disconnect" "PUT /profile/equip" "PUT /profile"; do
  echo "$ROUTES" | grep -qxF "$r" && check ok "Route $r" || check bad "Route $r fehlt"
done
for p in garmin/status profile; do [ "$(curl -s -o /dev/null -w '%{http_code}' "$API_URL/$p")" = "401" ] && check ok "GET /$p ohne Login: 401 (Route aktiv, geschützt)" || check bad "GET /$p ohne Login antwortet nicht mit 401"; done
[ "$(curl -s -o /dev/null -w '%{http_code}' "$API_URL/feed")" = "200" ] && check ok "GET /feed: 200" || check bad "GET /feed antwortet nicht mit 200"
# Direkter Test der Lambda: laden die Garmin-Bibliotheken, und darf sie das Secret lesen?
echo '{"routeKey":"GET /garmin/debug","requestContext":{"authorizer":{"jwt":{"claims":{"sub":"deploy-check"}}}}}' > "$W/ev.json"
aws lambda invoke --function-name "$FN" --cli-binary-format raw-in-base64-out --payload "file://$W/ev.json" "$W/out.json" >/dev/null 2>&1
python3 - "$W/out.json" <<'PY' && check ok "Lambda: garminconnect lädt (Python 3.12, Paket vollständig)" || check bad "Lambda: garminconnect lädt NICHT (Debug-Ausgabe: $(head -c 400 "$W/out.json"))"
import json,sys
b=json.loads(json.load(open(sys.argv[1]))["body"]); sys.exit(0 if b.get("garminconnect_import")=="OK" else 1)
PY
aws secretsmanager describe-secret --secret-id "$SECRET" --query Name --output text >/dev/null 2>&1 && check ok "Secret $SECRET existiert (Garmin schon verbunden)" || say "   INFO   Secret $SECRET existiert noch nicht. Das ist normal: es wird beim ersten Verbinden angelegt (siehe Anleitung)."

say ""
if [ "$BAD" -eq 0 ]; then
  say "   ALLES OK. Nächster Schritt: In der App unter Import → Garmin mit dem eigenen Garmin-Konto verbinden."
  say "   Zurück bei Problemen:  aws lambda update-function-code --function-name $FN --zip-file fileb://$BK/lambda-live.zip"
else
  say "   $BAD Prüfung(en) fehlgeschlagen. Schick mir diese Ausgabe."; exit 1
fi

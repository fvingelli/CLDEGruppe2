"""Cloudwalker API – eine Lambda hinter API Gateway (HTTP API, Payload v2).

Routen
  POST   /workouts           Training erfassen (privat oder öffentlich)
  GET    /workouts           eigene Trainings
  PUT    /workouts/{id}      Training ändern (auch Sichtbarkeit)
  DELETE /workouts/{id}      Training löschen
  GET    /stats              Auswertung der eigenen Trainings
  GET    /feed               öffentliche Trainings aller Nutzer (ohne Login)
  POST   /workouts/import    Trainingsdatei importieren (.fit, .tcx, .gpx)
  GET    /garmin/status      Garmin-Verbindungsstatus prüfen
  GET    /garmin/activities  Letzte 20 Garmin-Aktivitäten laden
  POST   /garmin/import/{id} Garmin-Aktivität herunterladen & parsen (Vorschau)
  GET    /garmin/debug       Debug-Info für Garmin-Import (temporär)
  GET    /profile, PUT /profile, PUT /profile/equip   Nickname, Abzeichen, Profilbild
"""
import base64
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

# Füge package-Verzeichnis zum Python-Pfad hinzu (für vendored Dependencies in Lambda)
PACKAGE_DIR = os.path.join(os.path.dirname(__file__), "package")
if os.path.isdir(PACKAGE_DIR):
    sys.path.insert(0, PACKAGE_DIR)

import boto3
from boto3.dynamodb.conditions import Key

# Parser für Sport-Dateien
try:
    import fitparse
except ImportError:
    fitparse = None
try:
    import gpxpy
except ImportError:
    gpxpy = None
try:
    from tcxparser import TCXParser
except ImportError:
    TCXParser = None

# Garmin Connect (inoffizielle Bibliothek)
try:
    from garminconnect import Garmin
    from garminconnect import (
        GarminConnectAuthenticationError,
        GarminConnectConnectionError,
        GarminConnectTooManyRequestsError,
    )
    GARMINCONNECT_AVAILABLE = True
except ImportError as e:
    print(f"WARNUNG: garminconnect Bibliothek nicht verfügbar: {e}")
    Garmin = None
    GarminConnectAuthenticationError = Exception
    GarminConnectConnectionError = Exception
    GarminConnectTooManyRequestsError = Exception
    GARMINCONNECT_AVAILABLE = False

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(os.environ["TABLE_NAME"])
secrets_client = boto3.client("secretsmanager")

GARMIN_SECRET_NAME = os.environ.get("GARMIN_SECRET_NAME", "cloudwalker/garmin-tokens")
# Wer Garmin nutzen darf: E-Mail-Adressen (oder Cognito-sub), kommagetrennt. Leer = alle angemeldeten Nutzer.
# Jede Person verbindet ihr eigenes Garmin-Konto; die Tokens liegen pro Person in einem eigenen Secret.
# Das alte gemeinsame Secret (GARMIN_SECRET_NAME) gehört weiter der ersten Person in der Liste.
GARMIN_ALLOWED_USER = os.environ.get("GARMIN_ALLOWED_USER", "")

MET = {
    "laufen": 9.8, "radfahren": 7.5, "schwimmen": 8.0, "wandern": 6.0,
    "gehen": 3.8, "krafttraining": 5.0, "yoga": 2.5, "sonstiges": 5.0,
}

# Plausibilitäts-Konfiguration pro Sportart
SPORT_VALIDATION_CONFIG = {
    "laufen":        {"min_speed": 3,   "max_speed": 24,  "max_distance": 250, "allow_distance": True},
    "radfahren":     {"min_speed": 5,   "max_speed": 60,  "max_distance": 500, "allow_distance": True},
    "schwimmen":     {"min_speed": 0.5, "max_speed": 6,   "max_distance": 30,  "allow_distance": True},
    "wandern":       {"min_speed": 1,   "max_speed": 9,   "max_distance": 80,  "allow_distance": True},
    "gehen":         {"min_speed": 1,   "max_speed": 9,   "max_distance": 80,  "allow_distance": True},
    "krafttraining": {"min_speed": None,"max_speed": None,"max_distance": 0,   "allow_distance": False},
    "yoga":          {"min_speed": None,"max_speed": None,"max_distance": 0,   "allow_distance": False},
    "sonstiges":     {"min_speed": None,"max_speed": None,"max_distance": None,"allow_distance": True},
}

FEED_PK = "PUBLIC"   # Legacy-Konstante, wird durch feed_pk_for_date() ersetzt
FEED_INDEX = "feed-index"
PROFILE_SK = "#profile"   # Sort Key des Profil-Eintrags (beginnt mit #, damit er nie wie ein Training aussieht)
NICK_SK = "#nick"
NICK_MAX = 20
NICK_MIN = 3
PUBLIC_FIELDS = ("workoutId", "displayName", "sport", "date", "durationMin",
                 "distanceKm", "paceMinKm", "speedKmh", "kcal", "note", "createdAt")
OWN_FIELDS = PUBLIC_FIELDS + ("weightKg", "visibility")
EQUIP_KEYS = ("badge", "avatar")   # Planet-IDs aus der Planetenleiter (siehe unten)

# Anzahl Wochen für Feed-Shards (Time-Bucket Sharding: PUBLIC#YYYY-WW)
FEED_SHARD_WEEKS = 12


def feed_pk_for_date(date_str: str) -> str:
    """Gibt den Shard-Key für ein Datum zurück: PUBLIC#YYYY-WW (ISO-Woche)."""
    d = date.fromisoformat(date_str)
    year, week, _ = d.isocalendar()
    return f"PUBLIC#{year}-{week:02d}"


def validate_plausibility(sport: str, duration_min: float, distance_km: float) -> None:
    """
    Zentrale Plausibilitätsprüfung für Dauer und Distanz.
    Wirft ApiError(400, ...) bei Verstoß.
    """
    cfg = SPORT_VALIDATION_CONFIG.get(sport)
    if not cfg:
        raise ApiError(400, f"Unbekannte Sportart für Plausibilitätsprüfung: {sport}")

    # Dauer validieren: erst NaN/Infinity, dann Range
    if duration_min is None or duration_min != duration_min or math.isinf(duration_min):
        raise ApiError(400, "Dauer muss eine gültige Zahl sein")
    if not (1 <= duration_min <= 1440):
        raise ApiError(400, "Dauer muss zwischen 1 und 1440 Minuten liegen")

    # Distanz validieren: erst NaN/Infinity, dann Range
    if distance_km is not None and (distance_km != distance_km or math.isinf(distance_km)):
        raise ApiError(400, "Distanz muss eine gültige Zahl sein")
    if distance_km is not None and distance_km < 0:
        raise ApiError(400, "Distanz darf nicht negativ sein")

    # Distanz-Regeln pro Sportart
    if not cfg["allow_distance"]:
        if distance_km is not None and distance_km > 0:
            raise ApiError(400, f"Bei {sport} ist keine Distanz erlaubt. Bitte Distanz leer lassen oder auf 0 setzen.")
    else:
        # Max-Distanz prüfen
        if cfg["max_distance"] is not None and distance_km is not None and distance_km > cfg["max_distance"]:
            raise ApiError(400, f"Distanz zu hoch: {distance_km:.1f} km (Maximum für {sport}: {cfg['max_distance']} km)")

    # Geschwindigkeit prüfen (nur wenn Distanz > 0 und Speed-Grenzen definiert)
    if distance_km is not None and distance_km > 0 and duration_min > 0:
        speed_kmh = distance_km / (duration_min / 60)

        if cfg["min_speed"] is not None and speed_kmh < cfg["min_speed"]:
            raise ApiError(400, f"Geschwindigkeit zu niedrig: {speed_kmh:.1f} km/h (Minimum für {sport}: {cfg['min_speed']} km/h). Bitte Dauer und Distanz prüfen.")

        if cfg["max_speed"] is not None and speed_kmh > cfg["max_speed"]:
            raise ApiError(400, f"{speed_kmh:.1f} km/h sind beim {sport} nicht realistisch. Bitte Dauer und Distanz prüfen.")


# ---------- Garmin Connect Client & Token Management ----------

_garmin_client = None
_garmin_tokens_cache = None
_garmin_cache_time = 0
_garmin_activities_cache = None
_garmin_activities_cache_time = 0
CACHE_TTL = 300


_garmin_uid = None        # Person, für die die Garmin-Caches gerade gelten
_garmin_legacy = False    # True: diese Person besitzt das alte gemeinsame Secret


def _garmin_for(uid, legacy=False):
    """Stellt die Garmin-Caches auf eine Person um. Eine Lambda-Instanz bedient nacheinander verschiedene Personen,
    deshalb werden Tokens, Client und Aktivitätsliste verworfen, sobald jemand anderes anfragt."""
    global _garmin_uid, _garmin_legacy, _garmin_client, _garmin_tokens_cache, _garmin_cache_time
    global _garmin_activities_cache, _garmin_activities_cache_time
    if _garmin_uid != uid:
        _garmin_client = None
        _garmin_tokens_cache = None
        _garmin_cache_time = 0
        _garmin_activities_cache = None
        _garmin_activities_cache_time = 0
        _garmin_uid = uid
    _garmin_legacy = legacy


def _user_secret_id():
    return f"{GARMIN_SECRET_NAME}/{_garmin_uid}" if _garmin_uid else GARMIN_SECRET_NAME


def _load_garmin_tokens():
    global _garmin_tokens_cache, _garmin_cache_time
    now = time.time()
    if _garmin_tokens_cache and now - _garmin_cache_time < 60:
        return _garmin_tokens_cache
    ids = [_user_secret_id()] + ([GARMIN_SECRET_NAME] if _garmin_legacy else [])
    for sid in ids:
        try:
            resp = secrets_client.get_secret_value(SecretId=sid)
            secret = json.loads(resp["SecretString"])
            _garmin_tokens_cache = secret.get("tokens", {})
            _garmin_cache_time = now
            return _garmin_tokens_cache
        except secrets_client.exceptions.ResourceNotFoundException:
            continue
        except Exception as e:
            print(f"Fehler beim Laden der Garmin Tokens: {e}")
            return None
    return None


def _save_garmin_tokens(tokens: dict):
    global _garmin_tokens_cache, _garmin_cache_time
    value = json.dumps({"tokens": tokens})
    try:
        try:
            secrets_client.put_secret_value(SecretId=_user_secret_id(), SecretString=value)
        except secrets_client.exceptions.ResourceNotFoundException:
            secrets_client.create_secret(Name=_user_secret_id(), SecretString=value,
                                         Description="Garmin Connect Tokens (Cloudwalker, eine Person)")
        _garmin_tokens_cache = tokens
        _garmin_cache_time = time.time()
        return True
    except Exception as e:
        print(f"Fehler beim Speichern der Garmin Tokens: {e}")
        return False


def _garmin_login(email, password):
    """Meldet sich bei Garmin Connect an und liefert die Tokens. Das Passwort wird nicht gespeichert und nicht geloggt."""
    try:
        import garth
    except ImportError:
        raise ApiError(500, "Garmin-Anmeldung vorübergehend nicht verfügbar.")

    def no_mfa():
        raise ApiError(400, "Dein Garmin-Konto verlangt einen Zwei-Faktor-Code. Das wird in der App nicht unterstützt. "
                            "Nutze stattdessen den Import einer FIT-, ZIP-, GPX- oder TCX-Datei.")
    client = garth.Client()
    try:
        client.login(email, password, prompt_mfa=no_mfa)
    except ApiError:
        raise
    except Exception as e:
        msg = str(e)
        print(f"Garmin-Anmeldung fehlgeschlagen: {type(e).__name__}")
        if "429" in msg or "Too Many" in msg:
            raise ApiError(429, "Garmin hat die Anmeldung vorübergehend blockiert. Bitte später erneut versuchen oder eine Datei importieren.")
        raise ApiError(401, "Garmin-Anmeldung fehlgeschlagen: E-Mail oder Passwort falsch, oder Garmin blockiert die Anfrage.")
    tokens = _extract_tokens_from_garth(client)
    if not all(tokens.get(k) for k in ("oauth1_token", "oauth1_token_secret", "oauth2_token", "oauth2_token_secret")):
        raise ApiError(502, "Garmin hat unvollständige Anmeldedaten geliefert. Bitte erneut versuchen.")
    return tokens


def _garmin_debug():
    import sys, os, traceback
    PACKAGE_DIR = os.path.join(os.path.dirname(__file__), "package")
    info = {
        "package_dir": PACKAGE_DIR,
        "package_exists": os.path.isdir(PACKAGE_DIR),
        "package_contents": sorted(os.listdir(PACKAGE_DIR)) if os.path.isdir(PACKAGE_DIR) else [],
        "sys_path_first5": sys.path[:5],
        "garminconnect_import": None,
        "error": None
    }
    try:
        from garminconnect import Garmin
        info["garminconnect_import"] = "OK"
        info["Garmin_class"] = str(Garmin)
    except Exception as e:
        info["garminconnect_import"] = "FAILED"
        info["error"] = traceback.format_exc()
    return info


import tempfile
import os

def _write_tokens_to_temp_dir(tokens: dict) -> str:
    """Write tokens to a temp directory in garth FileTokenStore format (JSON files)."""
    import json
    from datetime import datetime
    token_dir = os.path.join(tempfile.gettempdir(), "garmin_tokens")
    os.makedirs(token_dir, exist_ok=True)

    # garth FileTokenStore (v0.4.47+) expects JSON files with specific structure
    # OAuth1Token: oauth_token, oauth_token_secret, mfa_token, mfa_expiration_timestamp, domain
    oauth1_token = {
        "oauth_token": tokens.get("oauth1_token") or tokens.get("access_token", ""),
        "oauth_token_secret": tokens.get("oauth1_token_secret") or tokens.get("refresh_token", ""),
        "mfa_token": None,
        "mfa_expiration_timestamp": None,
        "domain": "garmin.com",
    }

    # OAuth2Token: scope, jti, token_type, access_token, refresh_token, expires_in, expires_at, refresh_token_expires_in, refresh_token_expires_at
    # We need to decode the JWT to get jti, scope, etc. For now, use minimal valid structure.
    oauth2_access = tokens.get("oauth2_token", "")
    oauth2_refresh = tokens.get("oauth2_token_secret", "")
    oauth2_expires_at = tokens.get("oauth2_token_expires_at")

    # Try to decode JWT for jti and exp
    jti = ""
    exp = 0
    if oauth2_access:
        try:
            import base64
            payload = oauth2_access.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            decoded = json.loads(base64.urlsafe_b64decode(payload))
            jti = decoded.get("jti", "")
            exp = decoded.get("exp", 0)
        except Exception:
            pass

    if not exp and oauth2_expires_at:
        try:
            exp = int(oauth2_expires_at)
        except Exception:
            exp = int(time.time()) + 3600

    oauth2_token = {
        "scope": "connectapi",
        "jti": jti or "unknown",
        "token_type": "Bearer",
        "access_token": oauth2_access,
        "refresh_token": oauth2_refresh,
        "expires_in": 3600,
        "expires_at": exp,
        "refresh_token_expires_in": 7776000,  # 90 days
        "refresh_token_expires_at": int(time.time()) + 7776000,
    }

    # Write JSON files
    with open(os.path.join(token_dir, "oauth1_token.json"), "w") as f:
        json.dump(oauth1_token, f)
    with open(os.path.join(token_dir, "oauth2_token.json"), "w") as f:
        json.dump(oauth2_token, f)

    return token_dir


def _extract_tokens_from_garth(garth) -> dict:
    """Extract current tokens from garth client after successful login/refresh."""
    tokens = {}
    try:
        # OAuth1 token
        oauth1 = getattr(garth, "oauth1_token", None)
        if oauth1:
            if hasattr(oauth1, "oauth_token") and oauth1.oauth_token:
                tokens["oauth1_token"] = str(oauth1.oauth_token)
            if hasattr(oauth1, "oauth_token_secret") and oauth1.oauth_token_secret:
                tokens["oauth1_token_secret"] = str(oauth1.oauth_token_secret)

        # OAuth2 token
        oauth2 = getattr(garth, "oauth2_token", None)
        if oauth2:
            if hasattr(oauth2, "access_token") and oauth2.access_token:
                at = str(oauth2.access_token)
                if at.startswith("Bearer "):
                    at = at[7:]
                tokens["oauth2_token"] = at
            if hasattr(oauth2, "refresh_token") and oauth2.refresh_token:
                tokens["oauth2_token_secret"] = str(oauth2.refresh_token)
            if hasattr(oauth2, "expires_at") and oauth2.expires_at:
                tokens["oauth2_token_expires_at"] = str(oauth2.expires_at)

        # Fallback: garth.tokens dict (older versions)
        if not tokens and hasattr(garth, "tokens"):
            t = garth.tokens
            if isinstance(t, dict):
                for k in ("oauth1_token", "oauth1_token_secret", "oauth1_token_expires_at",
                          "oauth2_token", "oauth2_token_secret", "oauth2_token_expires_at",
                          "access_token", "refresh_token", "token_expiry"):
                    if t.get(k):
                        # Map old key names to new
                        if k == "access_token":
                            tokens["oauth1_token"] = str(t[k])
                        elif k == "refresh_token":
                            tokens["oauth1_token_secret"] = str(t[k])
                        elif k == "token_expiry":
                            tokens["oauth1_token_expires_at"] = str(t[k])
                        else:
                            tokens[k] = str(t[k])
    except Exception as e:
        print(f"Fehler beim Extrahieren der Tokens aus garth: {e}")

    return tokens


def _get_garmin_client():
    global _garmin_client
    if not GARMINCONNECT_AVAILABLE:
        print("FEHLER: garminconnect Bibliothek nicht installiert/verfügbar")
        raise ApiError(500, "Garmin-Import vorübergehend nicht verfügbar. Bitte Administrator kontaktieren.")
    print("=== FIX DEPLOYED: garth.profile load active ===")
    tokens = _load_garmin_tokens()
    if not tokens:
        raise ApiError(400, "Garmin nicht verbunden. Bitte in der App auf „Mit Garmin verbinden“ klicken oder lokal `scripts/garmin_login.py` ausführen.")

    # Build token data for garth Client.loads() method
    # This bypasses FileTokenStore format issues and login() method issues
    import base64
    import json
    import time

    # OAuth1Token fields: oauth_token, oauth_token_secret, mfa_token, mfa_expiration_timestamp, domain
    oauth1_data = {
        "oauth_token": tokens.get("oauth1_token") or tokens.get("access_token", ""),
        "oauth_token_secret": tokens.get("oauth1_token_secret") or tokens.get("refresh_token", ""),
        "mfa_token": None,
        "mfa_expiration_timestamp": None,
        "domain": "garmin.com",
    }

    # OAuth2Token fields: scope, jti, token_type, access_token, refresh_token, expires_in, expires_at, refresh_token_expires_in, refresh_token_expires_at
    oauth2_access = tokens.get("oauth2_token", "")
    oauth2_refresh = tokens.get("oauth2_token_secret", "")
    oauth2_expires_at = tokens.get("oauth2_token_expires_at")

    # Try to decode JWT for jti and exp
    jti = ""
    exp = 0
    if oauth2_access:
        try:
            payload = oauth2_access.split(".")[1]
            payload += "=" * (-len(payload) % 4)
            decoded = json.loads(base64.urlsafe_b64decode(payload))
            jti = decoded.get("jti", "")
            exp = decoded.get("exp", 0)
        except Exception:
            pass

    if not exp and oauth2_expires_at:
        try:
            exp = int(oauth2_expires_at)
        except Exception:
            exp = int(time.time()) + 3600

    oauth2_data = {
        "scope": "connectapi",
        "jti": jti or "unknown",
        "token_type": "Bearer",
        "access_token": oauth2_access,
        "refresh_token": oauth2_refresh,
        "expires_in": 3600,
        "expires_at": exp,
        "refresh_token_expires_in": 7776000,
        "refresh_token_expires_at": int(time.time()) + 7776000,
    }

    # Encode as base64 JSON string for garth.Client.loads()
    token_pair = [oauth1_data, oauth2_data]
    encoded_tokens = base64.b64encode(json.dumps(token_pair).encode()).decode()

    client = Garmin()
    try:
        # Use client.garth.loads() with base64-encoded token data - works with garth 0.8.0+
        client.garth.loads(encoded_tokens)
    except GarminConnectTooManyRequestsError:
        raise ApiError(429, "Garmin Rate-Limit erreicht. Bitte einige Minuten warten und erneut versuchen.")
    except GarminConnectAuthenticationError as e:
        print(f"Garmin Authentifizierung fehlgeschlagen (evtl. MFA/2FA nötig): {e}")
        raise ApiError(401, "Garmin-Anmeldung fehlgeschlagen: MFA/2FA erforderlich oder Zugangsdaten ungültig. Bitte Verbindung trennen und lokal mit `scripts/garmin_login.py` neu verbinden.")
    except GarminConnectConnectionError as e:
        print(f"Garmin Verbindungsfehler: {e}")
        raise ApiError(503, "Garmin Connect vorübergehend nicht erreichbar. Bitte später erneut versuchen.")
    except Exception as e:
        print(f"Garmin Login mit gespeicherten Tokens fehlgeschlagen: {e}")
        raise ApiError(401, "Garmin-Zugangsdaten ungültig oder abgelaufen. Bitte Verbindung trennen und neu herstellen.")

    # Profil laden → displayName extrahieren und in garminconnect Client setzen (braucht get_user_summary für URL)
    try:
        profile = client.garth.profile
        print(f"Garmin Profil geladen: {profile}")
        # displayName aus Profil extrahieren (das ist die UUID für API-URLs)
        display_name = None
        if isinstance(profile, dict):
            display_name = profile.get("displayName")
            if not display_name and "userProfile" in profile:
                display_name = profile["userProfile"].get("displayName")
        if display_name:
            client.display_name = display_name
            print(f"Garmin display_name gesetzt: {display_name}")
        else:
            print("Warnung: Kein displayName im Profil gefunden")
    except Exception as e:
        print(f"Warnung: Profil nicht ladbar: {e}")

    try:
        client.get_user_summary(date.today().isoformat())
    except GarminConnectTooManyRequestsError:
        raise ApiError(429, "Garmin Rate-Limit erreicht. Bitte einige Minuten warten und erneut versuchen.")
    except (GarminConnectAuthenticationError, GarminConnectConnectionError) as e:
        print(f"Garmin Token abgelaufen/ungültig: {e}, versuche Refresh...")
        try:
            # Try refresh with token data
            client.garth.loads(encoded_tokens)
            # Try to get updated tokens from garth client
            new_tokens = _extract_tokens_from_garth(client.garth) if hasattr(client, "garth") else {}
            if new_tokens:
                _save_garmin_tokens(new_tokens)
                print(f"Token Refresh erfolgreich, {len(new_tokens)} Tokens gespeichert")
            # Profil laden nach Refresh
            try:
                profile = client.garth.profile
                print(f"Garmin Profil nach Refresh geladen: {profile}")
                display_name = None
                if isinstance(profile, dict):
                    display_name = profile.get("displayName")
                    if not display_name and "userProfile" in profile:
                        display_name = profile["userProfile"].get("displayName")
                if display_name:
                    client.display_name = display_name
                    print(f"Garmin display_name nach Refresh gesetzt: {display_name}")
                else:
                    print("Warnung: Kein displayName im Profil nach Refresh gefunden")
            except Exception as e:
                print(f"Warnung: Profil nach Refresh nicht ladbar: {e}")
            client.get_user_summary(date.today().isoformat())
        except GarminConnectTooManyRequestsError:
            raise ApiError(429, "Garmin Rate-Limit erreicht. Bitte einige Minuten warten und erneut versuchen.")
        except GarminConnectAuthenticationError as refresh_err:
            print(f"Token Refresh fehlgeschlagen (Auth): {refresh_err}")
            raise ApiError(401, "Garmin-Sitzung abgelaufen. Bitte in der App auf „Mit Garmin verbinden“ klicken oder lokal `scripts/garmin_login.py` ausführen.")
        except GarminConnectConnectionError as refresh_err:
            print(f"Token Refresh fehlgeschlagen (Connection): {refresh_err}")
            raise ApiError(503, "Garmin Connect vorübergehend nicht erreichbar. Bitte später erneut versuchen.")
        except Exception as refresh_err:
            print(f"Unerwarteter Fehler beim Token Refresh: {refresh_err}")
            raise ApiError(500, "Fehler bei der Garmin-Verbindung. Bitte später erneut versuchen.")
    _garmin_client = client
    return client


def _reset_activity_cache():
    global _garmin_activities_cache
    _garmin_activities_cache = None


def _check_garmin_allowed(uid, claims):
    """Prüft die Freigabe und stellt die Garmin-Caches auf diese Person um."""
    email = str(claims.get("email", "")).lower()
    allowed = [a.strip().lower() for a in GARMIN_ALLOWED_USER.split(",") if a.strip()]
    if allowed and uid.lower() not in allowed and email not in allowed:
        return False
    legacy = bool(allowed) and (uid.lower() == allowed[0] or email == allowed[0])
    _garmin_for(uid, legacy)
    return True


def _parse_fit_from_bytes(fit_bytes: bytes):
    if not fitparse:
        raise ApiError(500, "fitparse nicht installiert")
    fit = fitparse.FitFile(fit_bytes)
    sessions = list(fit.get_messages("session"))
    if not sessions:
        raise ApiError(400, "Keine Session in .fit Datei gefunden")
    s = sessions[0]
    vals = {f.name: f.value for f in s}
    sport = map_sport(vals.get("sport", "laufen"))
    duration = vals.get("total_elapsed_time", 0) / 60
    distance = vals.get("total_distance", 0) / 1000
    elevation = vals.get("total_elevation_gain", 0)
    if duration <= 0 or distance <= 0:
        raise ApiError(400, "Ungültige Dauer oder Distanz in .fit")
    return {
        "sport": sport,
        "durationMin": round(duration, 2),
        "distanceKm": round(distance, 2),
        "elevationGain": round(elevation) if elevation else None,
        "date": (vals.get("start_time") or datetime.now(timezone.utc)).date().isoformat(),
    }


def _download_and_parse_garmin_activity(activity_id: int, fallback_duration: float = None, fallback_distance: float = None):
    client = _get_garmin_client()

    # Try formats in order: ORIGINAL (has .fit) -> TCX -> GPX
    formats = [
        (client.ActivityDownloadFormat.ORIGINAL, "_try_parse_original"),
        (client.ActivityDownloadFormat.TCX, "_try_parse_tcx"),
        (client.ActivityDownloadFormat.GPX, "_try_parse_gpx"),
    ]

    last_error = None
    for fmt, parser_method in formats:
        try:
            zip_data = client.download_activity(activity_id, dl_fmt=fmt)
            parser = getattr(sys.modules[__name__], parser_method)
            parsed = parser(zip_data, fallback_duration=fallback_duration, fallback_distance=fallback_distance)
            parsed["garminActivityId"] = str(activity_id)
            parsed["source"] = "garmin"
            return parsed
        except GarminConnectTooManyRequestsError:
            raise ApiError(429, "Garmin Rate-Limit erreicht. Bitte später erneut versuchen.")
        except ApiError as e:
            # If this format doesn't work, try the next one
            last_error = e
            print(f"Format {fmt.value} fehlgeschlagen: {e.message}, versuche nächsten...")
            continue
        except Exception as e:
            last_error = ApiError(500, f"Fehler beim Herunterladen/Parsen ({fmt.value}): {e}")
            print(f"Format {fmt.value} Fehler: {e}, versuche nächsten...")
            continue

    # All formats failed - try to use fallback metadata if available
    if fallback_duration and fallback_distance:
        print(f"Alle Formate fehlgeschlagen, nutze Fallback-Metadaten: duration={fallback_duration}, distance={fallback_distance}")
        return {
            "sport": "laufen",  # default, will be overridden by user
            "durationMin": round(fallback_duration, 2),
            "distanceKm": round(fallback_distance, 2),
            "date": date.today().isoformat(),
            "garminActivityId": str(activity_id),
            "source": "garmin",
            "fallback": True  # marker that this used fallback data
        }

    if last_error:
        raise last_error
    raise ApiError(500, "Alle Download-Formate fehlgeschlagen")


def _try_parse_original(zip_data: bytes, fallback_duration: float = None, fallback_distance: float = None):
    """Parse ORIGINAL format ZIP for .fit file."""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            fit_files = [name for name in zf.namelist() if name.lower().endswith(".fit")]
            if not fit_files:
                raise ApiError(400, "Keine .fit Datei im Garmin-Export (ORIGINAL) gefunden")
            fit_bytes = zf.read(fit_files[0])
    except zipfile.BadZipFile:
        raise ApiError(400, "Heruntergeladene Datei ist kein gültiges ZIP (ORIGINAL)")
    except Exception as e:
        raise ApiError(500, f"Fehler beim Entpacken (ORIGINAL): {e}")
    return _parse_fit_from_bytes(fit_bytes)


def _try_parse_tcx(zip_data: bytes, fallback_duration: float = None, fallback_distance: float = None):
    """Parse TCX format (may be ZIP or direct XML)."""
    try:
        # TCX might be a ZIP or direct XML
        try:
            with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
                tcx_files = [name for name in zf.namelist() if name.lower().endswith(".tcx")]
                if not tcx_files:
                    raise ApiError(400, "Keine .tcx Datei im Garmin-Export (TCX) gefunden")
                tcx_bytes = zf.read(tcx_files[0])
        except zipfile.BadZipFile:
            # Direct XML
            tcx_bytes = zip_data
    except Exception as e:
        raise ApiError(500, f"Fehler beim Entpacken (TCX): {e}")
    return parse_tcx(tcx_bytes, fallback_duration=fallback_duration, fallback_distance=fallback_distance)


def _try_parse_gpx(zip_data: bytes, fallback_duration: float = None, fallback_distance: float = None):
    """Parse GPX format (may be ZIP or direct XML)."""
    try:
        # GPX might be a ZIP or direct XML
        try:
            with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
                gpx_files = [name for name in zf.namelist() if name.lower().endswith(".gpx")]
                if not gpx_files:
                    raise ApiError(400, "Keine .gpx Datei im Garmin-Export (GPX) gefunden")
                gpx_bytes = zf.read(gpx_files[0])
        except zipfile.BadZipFile:
            # Direct XML
            gpx_bytes = zip_data
    except Exception as e:
        raise ApiError(500, f"Fehler beim Entpacken (GPX): {e}")
    return parse_gpx(gpx_bytes, fallback_duration=fallback_duration, fallback_distance=fallback_distance)


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _json(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else float(o)
    raise TypeError(type(o))


def respond(status, body=None):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "authorization, content-type",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
        },
        "body": json.dumps(body if body is not None else {}, default=_json),
    }


def to_decimal(x):
    return None if x is None else Decimal(str(x))


# ---------- Validierung & Verarbeitung ----------

def number(data, key, lo, hi, default=None):
    v = data.get(key, default)
    if v is None or v == "":
        if default is None:
            raise ApiError(400, f"{key} fehlt")
        v = default
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ApiError(400, f"{key} muss eine Zahl sein")
    if not lo <= v <= hi:
        raise ApiError(400, f"{key} muss zwischen {lo} und {hi} liegen")
    return v


# Realismus-Grenzen pro Sportart: (min km/h, max km/h) als Durchschnitt über das ganze Training.
# Bewusst streng: 10 km in 10 Minuten (60 km/h) wird bei jeder Sportart abgelehnt.
REALISM_KMH = {"laufen": (3, 22), "gehen": (1.5, 8.5), "wandern": (1, 8), "radfahren": (5, 50), "schwimmen": (0.5, 6)}
REALISM_OTHER = (0.5, 45)      # Sportarten mit Distanz, die oben nicht aufgeführt sind


def realism_problem(sport, duration_min, distance_km):
    """Gibt eine deutsche Fehlermeldung zurück, wenn Dauer/Distanz nicht plausibel sind, sonst None."""
    if distance_km <= 0 or duration_min <= 0:
        return None
    lo, hi = REALISM_KMH.get(sport, REALISM_OTHER)
    kmh = distance_km / (duration_min / 60)
    if kmh > hi:
        return (f"Unrealistisch: {distance_km:g} km in {duration_min:g} min ergibt {kmh:.1f} km/h. "
                f"Maximal möglich bei {sport}: {hi:g} km/h. Bitte Dauer und Distanz prüfen.")
    if kmh < lo:
        return (f"Unrealistisch langsam: {distance_km:g} km in {duration_min:g} min ergibt {kmh:.1f} km/h. "
                f"Minimum bei {sport}: {lo:g} km/h. Bitte Dauer und Distanz prüfen.")
    return None


def validate(data):
    sport = data.get("sport")
    if sport not in MET:
        raise ApiError(400, "Unbekannte Sportart")
    try:
        d = date.fromisoformat(str(data.get("date")))
    except ValueError:
        raise ApiError(400, "Datum muss im Format JJJJ-MM-TT sein")
    if d > date.today() + timedelta(days=1):
        raise ApiError(400, "Das Datum liegt in der Zukunft")
    visibility = data.get("visibility", "private")
    if visibility not in ("private", "public"):
        raise ApiError(400, "visibility muss private oder public sein")
    note = str(data.get("note", "")).strip()[:280]
    sid = str(data.get("stravaActivityId") or "")
    if sid and not re.fullmatch(r"\d{1,20}", sid):
        raise ApiError(400, "stravaActivityId ungültig")
    gid = str(data.get("garminActivityId") or "")
    if gid and not re.fullmatch(r"\d{1,20}", gid):
        raise ApiError(400, "garminActivityId ungültig")

    # Dauer/Distanz für Plausibilitätsprüfung extrahieren (number() validiert schon die Grundbereiche)
    duration = float(data.get("durationMin", 0))
    distance = float(data.get("distanceKm", 0)) if data.get("distanceKm") not in (None, "") else 0

    # Zentrale Plausibilitätsprüfung
    validate_plausibility(sport, duration, distance)

    return {
        **({"stravaActivityId": sid} if sid else {}),   # merkt sich importierte Strava-Aktivitäten, damit sie nicht doppelt erscheinen
        **({"garminActivityId": gid} if gid else {}),   # merkt sich importierte Garmin-Aktivitäten, damit sie nicht doppelt erscheinen
        "sport": sport,
        "date": d.isoformat(),
        "durationMin": number(data, "durationMin", 1, 1440),
        "distanceKm": number(data, "distanceKm", 0, 1000, default=0),
        "weightKg": number(data, "weightKg", 30, 300, default=70),
        "note": note,
        "visibility": visibility,
    }


def derive(w):
    hours = w["durationMin"] / 60
    km = w["distanceKm"]
    w["speedKmh"] = round(km / hours, 2) if km > 0 else None
    w["paceMinKm"] = round(w["durationMin"] / km, 2) if km > 0 else None
    w["kcal"] = round(MET[w["sport"]] * w["weightKg"] * hours)
    return w


def to_item(w):
    item = {k: (to_decimal(v) if isinstance(v, float) else v)
            for k, v in w.items() if v is not None}
    if w["visibility"] == "public":
        # NEU: Time-Bucket Sharding statt statischem "PUBLIC"
        item["feedPk"] = feed_pk_for_date(w["date"])
    return item


def clean(item, fields):
    return {k: item[k] for k in fields if k in item}


# ---------- Datei-Parsing ----------

def parse_fit(data: bytes):
    if not fitparse:
        raise ApiError(500, "fitparse nicht installiert")
    fit = fitparse.FitFile(data)
    sessions = list(fit.get_messages("session"))
    if not sessions:
        raise ApiError(400, "Keine Session in .fit Datei gefunden")
    s = sessions[0]
    vals = {f.name: f.value for f in s}
    sport = map_sport(vals.get("sport", "laufen"))
    duration = vals.get("total_elapsed_time", 0) / 60
    distance = vals.get("total_distance", 0) / 1000
    if duration <= 0 or distance <= 0:
        raise ApiError(400, "Ungültige Dauer oder Distanz in .fit")
    return {
        "sport": sport,
        "durationMin": round(duration, 2),
        "distanceKm": round(distance, 2),
        "date": (vals.get("start_time") or datetime.now(timezone.utc)).date().isoformat(),
    }


def parse_gpx(data: bytes, fallback_duration: float = None, fallback_distance: float = None):
    if not gpxpy:
        raise ApiError(500, "gpxpy nicht installiert")
    gpx = gpxpy.parse(data.decode("utf-8"))
    if not gpx.tracks:
        raise ApiError(400, "Keine Tracks in .gpx gefunden")
    trk = gpx.tracks[0]
    if not trk.segments:
        raise ApiError(400, "Keine Segmente in .gpx")
    seg = trk.segments[0]
    if len(seg.points) < 2:
        raise ApiError(400, "Zu wenige Punkte in .gpx")

    first = seg.points[0]
    last = seg.points[-1]

    # Try to get distance from segment
    distance = seg.length_2d() / 1000

    # If segment length is 0, calculate manually from points
    if distance <= 0:
        distance = 0
        for i in range(1, len(seg.points)):
            p1, p2 = seg.points[i-1], seg.points[i]
            if p1.latitude and p1.longitude and p2.latitude and p2.longitude:
                # Haversine formula approximation
                import math
                R = 6371  # Earth radius in km
                lat1, lon1 = math.radians(p1.latitude), math.radians(p1.longitude)
                lat2, lon2 = math.radians(p2.latitude), math.radians(p2.longitude)
                dlat = lat2 - lat1
                dlon = lon2 - lon1
                a = math.sin(dlat/2)**2 + math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
                distance += R * 2 * math.asin(math.sqrt(a))

    # Use fallback distance if file data is missing
    if distance <= 0 and fallback_distance:
        distance = fallback_distance
    # If still no distance, default to 0 (indoor activities, etc.)
    if distance <= 0:
        distance = 0

    # Try to get duration from point timestamps
    duration = 0
    if first.time and last.time:
        duration = (last.time - first.time).total_seconds() / 60
    else:
        # Fallback: try segment moving time if available
        if hasattr(seg, 'get_moving_data'):
            try:
                moving_time, _, _, _ = seg.get_moving_data()
                if moving_time and moving_time > 0:
                    duration = moving_time / 60
            except Exception:
                pass

    # Use fallback if file data is missing
    if duration <= 0 and fallback_duration:
        duration = fallback_duration

    # Duration is required - if still no duration, raise error
    if duration <= 0:
        raise ApiError(400, "GPX-Datei enthält keine Zeitdaten (Timestamps fehlen auf Trackpunkten)")

    sport = map_sport(getattr(trk, "type", "laufen"))
    return {
        "sport": sport,
        "durationMin": round(duration, 2),
        "distanceKm": round(distance, 2),
        "date": (first.time or datetime.now(timezone.utc)).date().isoformat(),
    }


def parse_tcx(data: bytes, fallback_duration: float = None, fallback_distance: float = None):
    if not TCXParser:
        raise ApiError(500, "tcxparser nicht installiert")
    tcx = TCXParser(data.decode("utf-8"))
    if not tcx.activities:
        raise ApiError(400, "Keine Aktivitäten in .tcx")
    act = tcx.activities[0]
    duration = act.duration / 60 if act.duration else 0
    distance = act.distance / 1000 if act.distance else 0

    # Use fallback if file data is missing
    if duration <= 0 and fallback_duration:
        duration = fallback_duration
    if distance <= 0 and fallback_distance:
        distance = fallback_distance

    # Distance can be 0 (indoor activities) - only duration is required
    if distance <= 0:
        distance = 0

    # Duration is required
    if duration <= 0:
        raise ApiError(400, "TCX-Datei enthält keine Zeitdaten (Dauer fehlt)")

    sport = map_sport(getattr(act, "activity_type", "laufen"))
    return {
        "sport": sport,
        "durationMin": round(duration, 2),
        "distanceKm": round(distance, 2),
        "date": (act.started_at or datetime.now(timezone.utc)).date().isoformat(),
    }


def map_sport(raw: str) -> str:
    raw = (raw or "").lower()
    if "run" in raw or "jog" in raw:
        return "laufen"
    if "bike" in raw or "cycl" in raw or "rad" in raw:
        return "radfahren"
    if "swim" in raw or "schwim" in raw:
        return "schwimmen"
    if "hike" in raw or "wandern" in raw:
        return "wandern"
    if "walk" in raw or "gehen" in raw:
        return "gehen"
    if "strength" in raw or "kraft" in raw or "weight" in raw:
        return "krafttraining"
    if "yoga" in raw:
        return "yoga"
    return "sonstiges"


def parse_multipart(body: str, content_type: str):
    if "multipart/form-data" not in content_type:
        raise ApiError(400, "Content-Type muss multipart/form-data sein")
    m = re.search(r'boundary=([^;]+)', content_type)
    if not m:
        raise ApiError(400, "Kein Boundary im Content-Type")
    boundary = m.group(1).strip('"')
    try:
        raw = base64.b64decode(body) if isinstance(body, str) else body
    except Exception:
        raw = body.encode() if isinstance(body, str) else body
    parts = raw.split(("--" + boundary).encode())
    for part in parts:
        if not part.strip() or part.strip() == b"--":
            continue
        try:
            header_raw, part_body = part.split(b"\r\n\r\n", 1)
        except ValueError:
            continue
        headers = header_raw.decode("utf-8", errors="ignore")
        fname_match = re.search(r'filename="([^"]+)"', headers)
        if not fname_match:
            continue
        fname = fname_match.group(1).lower()
        part_body = part_body.rsplit(b"\r\n", 1)[0]
        return fname, part_body
    raise ApiError(400, "Keine Datei im Upload gefunden")


# ---------- Auswertung ----------

def compute_stats(items, today):
    totals = {"count": len(items), "distanceKm": 0.0, "durationMin": 0.0, "kcal": 0}
    by_sport, days = {}, {}
    best = {"longestKm": None, "longestMin": None, "bestPace": None}
    for it in items:
        km, mins = float(it.get("distanceKm", 0)), float(it["durationMin"])
        totals["distanceKm"] += km
        totals["durationMin"] += mins
        totals["kcal"] += int(it.get("kcal", 0))
        s = by_sport.setdefault(it["sport"], {"count": 0, "distanceKm": 0.0, "durationMin": 0.0})
        s["count"] += 1
        s["distanceKm"] += km
        s["durationMin"] += mins
        d = days.setdefault(it["date"], {"durationMin": 0.0, "distanceKm": 0.0})
        d["durationMin"] += mins
        d["distanceKm"] += km
        if best["longestKm"] is None or km > best["longestKm"]:
            best["longestKm"] = km
        if best["longestMin"] is None or mins > best["longestMin"]:
            best["longestMin"] = mins
        pace = it.get("paceMinKm")
        if pace is not None and km >= 1 and (best["bestPace"] is None or float(pace) < best["bestPace"]):
            best["bestPace"] = float(pace)
    last7 = []
    for i in range(6, -1, -1):
        key = (today - timedelta(days=i)).isoformat()
        last7.append({"date": key, **days.get(key, {"durationMin": 0.0, "distanceKm": 0.0})})
    cur = today if today.isoformat() in days else today - timedelta(days=1)
    streak = 0
    while cur.isoformat() in days:
        streak += 1
        cur -= timedelta(days=1)
    return {"totals": totals, "last7": last7, "bySport": by_sport, "bests": best, "streak": streak}


# ---------- Galaxie-km und Planetenleiter (gleiche Regeln wie app.js) ----------
# Ein Abzeichen oder Profilbild ist verdient, wenn die Galaxie-km den Wert "need" des Planeten erreichen.
# Der Server rechnet selbst nach, damit niemand per manipulierter Anfrage Planeten freischalten kann.

WHO_MIN, MULT_MIN, MULT_MAX, MAX_SCORE, EQ_KMH, MAX_WEEKS = 150, 50, 1000, 9, 5, 5
MAX_KMH = {"laufen": 22, "gehen": 9, "wandern": 9, "radfahren": 55, "schwimmen": 6}
MAX_KMH_OTHER, MAX_LATE_DAYS, MAX_DAY_KM, MAX_DAY_MIN = 55, 3, 100, 240
PLANETS = [("Todesstern I", 160), ("Mustafar", 4200), ("Endor", 4900), ("Hoth", 7200), ("Dagobah", 8900),
           ("Mygeeto", 10088), ("Yavin IV", 10200), ("Tatooine", 10465), ("Geonosis", 11370), ("Naboo", 12120),
           ("Coruscant", 12240), ("Alderaan", 12500), ("Kashyyyk", 12765), ("Kamino", 19720), ("Bespin", 118000)]
FINALE = ("Todesstern II", 900)


def _planet_id(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _build_ladder():
    need_by_id, prev_d = {}, None
    for name, d in PLANETS:
        need_by_id[_planet_id(name)] = math.pi * d
        prev_d = d
    need_by_id[_planet_id(FINALE[0])] = prev_d * math.pi + math.pi * FINALE[1]   # Finale obendrauf
    return need_by_id


LADDER_NEED = _build_ladder()


def _km_eq(w):
    return w["distanceKm"] if w["distanceKm"] > 0 else w["durationMin"] / 60 * EQ_KMH


def _rejected(w):
    """Zählt nicht: privat, unplausibles Tempo oder zu spät erfasst."""
    if w.get("visibility") != "public":
        return True
    dist, dur = w["distanceKm"], w["durationMin"]
    if dist > 0 and dur > 0 and dist / (dur / 60) > MAX_KMH.get(w["sport"], MAX_KMH_OTHER):
        return True
    created = w.get("createdAt")
    if created and (date.fromisoformat(str(created)[:10]) - date.fromisoformat(w["date"])).days > MAX_LATE_DAYS:
        return True
    return False


def _multiplier(ds, by_day, day_min):
    def mins(a, b):
        return sum(m for d, m in day_min.items() if a <= d <= b)
    day = date.fromisoformat(ds)
    mon = day - timedelta(days=day.weekday())
    weeks = 1 if mins(mon.isoformat(), ds) >= WHO_MIN else 0
    for k in range(1, MAX_WEEKS + 1):
        a = mon - timedelta(days=7 * k)
        if mins(a.isoformat(), (a + timedelta(days=6)).isoformat()) >= WHO_MIN:
            weeks += 1
        else:
            break
    weeks = min(MAX_WEEKS, weeks)
    first = (day - timedelta(days=6)).isoformat()
    sports, active = set(), 0
    for d, ws in by_day.items():
        if first <= d <= ds:
            active += 1
            sports.update(w["sport"] for w in ws)
    score = weeks + min(3, max(0, len(sports) - 1)) + (1 if active >= 3 else 0)
    return math.floor(MULT_MIN + score * (MULT_MAX - MULT_MIN) / MAX_SCORE + 0.5)   # wie Math.round in JavaScript


def galaxy_total(items):
    by_day = {}
    for it in items:
        w = {**it, "distanceKm": float(it.get("distanceKm", 0)), "durationMin": float(it["durationMin"])}
        if not _rejected(w):
            by_day.setdefault(w["date"], []).append(w)
    day_min = {d: min(MAX_DAY_MIN, sum(w["durationMin"] for w in ws)) for d, ws in by_day.items()}
    total = 0.0
    for d in sorted(by_day):
        km = min(MAX_DAY_KM, sum(_km_eq(w) for w in by_day[d]))
        total += km * _multiplier(d, by_day, day_min)
    return total


def all_workouts(uid):
    """Alle Trainings eines Nutzers (alle Seiten, ohne Profil-Einträge)."""
    items, kw = [], {"KeyConditionExpression": Key("userId").eq(uid)}
    while True:
        res = table.query(**kw)
        items += [i for i in res["Items"] if is_workout(i)]
        if "LastEvaluatedKey" not in res:
            return items
        kw["ExclusiveStartKey"] = res["LastEvaluatedKey"]


# ---------- Profil, Nickname, Abzeichen ----------

def is_workout(item):
    """Trainings haben eine workoutId ohne führendes #; Profil und Reservierungen nicht."""
    return not str(item.get("workoutId", "")).startswith("#")


def valid_nickname(raw):
    nick = str(raw or "").strip()
    if not NICK_MIN <= len(nick) <= NICK_MAX:
        raise ApiError(400, f"Der Nickname muss {NICK_MIN} bis {NICK_MAX} Zeichen lang sein")
    if not all(c.isalnum() or c in "_.-" for c in nick):
        raise ApiError(400, "Erlaubt sind Buchstaben, Zahlen sowie _ . -")
    return nick


def nick_key(nick):
    return "NICK#" + nick.lower()


def get_profile(uid):
    return table.get_item(Key={"userId": uid, "workoutId": PROFILE_SK}, ConsistentRead=True).get("Item") or {}


def get_nickname(uid):
    return get_profile(uid).get("nickname")


def profiles_for(items):
    """Nickname, Abzeichen und Profilbild der Autoren eines Feeds (eine BatchGetItem-Abfrage)."""
    uids = sorted({i["userId"] for i in items if "userId" in i})
    if not uids:
        return {}
    res = dynamodb.batch_get_item(RequestItems={table.name: {
        "Keys": [{"userId": u, "workoutId": PROFILE_SK} for u in uids],
        "ProjectionExpression": "userId, #n, #b, #a",
        "ExpressionAttributeNames": {"#n": "nickname", "#b": "badge", "#a": "avatar"},
    }})
    return {r["userId"]: r for r in res["Responses"].get(table.name, [])}


def set_nickname(uid, nick):
    """Setzt (str) oder entfernt (None) den Nickname atomar samt Reservierung. Abzeichen bleiben erhalten."""
    old = get_nickname(uid)
    if nick == old:
        return
    me = {":me": uid}
    free_or_mine = "attribute_not_exists(userId) OR ownerId = :me"
    now = datetime.now(timezone.utc).isoformat()
    profile_key = {"userId": uid, "workoutId": PROFILE_SK}
    ops = []
    if nick:
        ops.append({"Update": {"TableName": table.name, "Key": profile_key,
                               "UpdateExpression": "SET #n = :n, updatedAt = :t",
                               "ExpressionAttributeNames": {"#n": "nickname"},
                               "ExpressionAttributeValues": {":n": nick, ":t": now}}})
        if not old or old.lower() != nick.lower():
            ops.append({"Put": {"TableName": table.name,
                                "Item": {"userId": nick_key(nick), "workoutId": NICK_SK, "ownerId": uid},
                                "ConditionExpression": free_or_mine, "ExpressionAttributeValues": me}})
    else:
        ops.append({"Update": {"TableName": table.name, "Key": profile_key,
                               "UpdateExpression": "SET updatedAt = :t REMOVE #n",
                               "ExpressionAttributeNames": {"#n": "nickname"},
                               "ExpressionAttributeValues": {":t": now}}})
    if old and (not nick or old.lower() != nick.lower()):
        ops.append({"Delete": {"TableName": table.name,
                               "Key": {"userId": nick_key(old), "workoutId": NICK_SK},
                               "ConditionExpression": free_or_mine, "ExpressionAttributeValues": me}})
    client = dynamodb.meta.client
    try:
        client.transact_write_items(TransactItems=ops)
    except client.exceptions.TransactionCanceledException as e:
        reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
        if "ConditionalCheckFailed" in reasons:
            raise ApiError(409, "Dieser Nickname ist schon vergeben")
        raise


def _write_equip(uid, chosen):
    names = {"#b": "badge", "#a": "avatar"}
    sets, removes, values = ["updatedAt = :t"], [], {":t": datetime.now(timezone.utc).isoformat()}
    for key, ph in (("badge", "#b"), ("avatar", "#a")):
        if chosen.get(key):
            sets.append(f"{ph} = :{key}")
            values[":" + key] = chosen[key]
        else:
            removes.append(ph)
    expr = "SET " + ", ".join(sets) + ((" REMOVE " + ", ".join(removes)) if removes else "")
    used = {k: v for k, v in names.items() if k in expr}
    table.update_item(Key={"userId": uid, "workoutId": PROFILE_SK}, UpdateExpression=expr,
                      ExpressionAttributeNames=used, ExpressionAttributeValues=values)


def set_equip(uid, requested):
    """Speichert Abzeichen und Profilbild. Nur verdiente Planeten werden übernommen."""
    total = None
    chosen = {}
    for key in EQUIP_KEYS:
        value = requested.get(key)
        if value in (None, ""):
            chosen[key] = None
            continue
        if not isinstance(value, str) or value not in LADDER_NEED:
            raise ApiError(400, "Unbekannter Planet")
        if total is None:
            total = galaxy_total(all_workouts(uid))
        chosen[key] = value if total >= LADDER_NEED[value] else None   # nicht verdient: wird nicht gespeichert
    _write_equip(uid, chosen)
    return chosen


def prune_equip(uid):
    """Nach Änderungen an Trainings: nicht mehr verdiente Abzeichen und Bilder entfernen."""
    item = get_profile(uid)
    current = {k: item[k] for k in EQUIP_KEYS if item.get(k)}
    if not current:
        return
    total = galaxy_total(all_workouts(uid))
    kept = {k: (v if total >= LADDER_NEED.get(v, math.inf) else None) for k, v in current.items()}
    if kept != current:
        _write_equip(uid, {**{k: item.get(k) for k in EQUIP_KEYS}, **kept})


def profile_response(claims, uid):
    item = get_profile(uid)
    nick = item.get("nickname")
    return {"email": claims.get("email", ""), "nickname": nick,
            "publicName": nick or display_name(claims),
            "badge": item.get("badge"), "avatar": item.get("avatar")}


# ---------- Handler ----------

# ---------- Handler ----------

def display_name(claims):
    email = claims.get("email", "")
    sub = claims.get("sub", "")
    # NEU: Anonyme ID statt E-Mail-Präfix (Privacy)
    if sub:
        return f"User-{sub[:8]}"
    return "anonym"


def parse_body(event):
    try:
        return json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        raise ApiError(400, "Ungültiges JSON")


def safe_prune(uid):
    try:
        prune_equip(uid)
    except Exception as e:   # darf das Speichern des Trainings nie verhindern
        print("WARN prune_equip", repr(e))


def get_own(uid, wid):
    if str(wid).startswith("#"):   # Profil-Eintrag darf nicht über /workouts verändert werden
        raise ApiError(404, "Training nicht gefunden")
    res = table.get_item(Key={"userId": uid, "workoutId": wid})
    if "Item" not in res:
        raise ApiError(404, "Training nicht gefunden")
    return res["Item"]


# ---------- Strava (echtes OAuth: jede Person verbindet ihr eigenes Strava-Konto) ----------
# Die App-Zugangsdaten (client_id, client_secret) liegen im Secret STRAVA_APP_SECRET, die Tokens je Person
# im Secret STRAVA_TOKEN_PREFIX/<sub>. Das Passwort von Strava sieht Cloudwalker nie: Die Anmeldung läuft bei Strava.
import urllib.request
import urllib.parse
import urllib.error

STRAVA_APP_SECRET = os.environ.get("STRAVA_APP_SECRET", "cloudwalker/strava-app")
STRAVA_TOKEN_PREFIX = os.environ.get("STRAVA_TOKEN_PREFIX", "cloudwalker/strava-tokens")
STRAVA_SPORTS = {
    "Run": "laufen", "TrailRun": "laufen", "VirtualRun": "laufen",
    "Ride": "radfahren", "VirtualRide": "radfahren", "EBikeRide": "radfahren", "MountainBikeRide": "radfahren",
    "GravelRide": "radfahren", "Handcycle": "radfahren",
    "Swim": "schwimmen", "Hike": "wandern", "Walk": "gehen",
    "WeightTraining": "krafttraining", "Workout": "krafttraining", "Crossfit": "krafttraining", "Yoga": "yoga",
}


def _secret_json(secret_id):
    """Liest ein JSON-Secret; None, wenn es nicht existiert."""
    try:
        return json.loads(secrets_client.get_secret_value(SecretId=secret_id)["SecretString"])
    except secrets_client.exceptions.ResourceNotFoundException:
        return None


def _strava_app():
    app = _secret_json(STRAVA_APP_SECRET)
    if app and app.get("client_id") and app.get("client_secret"):
        return app
    return None


def _strava_secret_id(uid):
    return f"{STRAVA_TOKEN_PREFIX}/{uid}"


def _strava_save(uid, tokens):
    value = json.dumps(tokens)
    try:
        secrets_client.put_secret_value(SecretId=_strava_secret_id(uid), SecretString=value)
    except secrets_client.exceptions.ResourceNotFoundException:
        secrets_client.create_secret(Name=_strava_secret_id(uid), SecretString=value,
                                     Description="Strava-Tokens (Cloudwalker, eine Person)")


def _strava_http(url, data=None, token=None):
    """Ein HTTPS-Aufruf an Strava; liefert das JSON. Strava-Fehler werden zu verständlichen ApiErrors (nie 401, das loggt die App aus)."""
    headers = {"Accept": "application/json"}
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        print(f"Strava HTTP {e.code} für {url.split('?')[0]}")
        if e.code == 429:
            raise ApiError(429, "Strava hat zu viele Anfragen erhalten. Bitte in einigen Minuten erneut versuchen.")
        if e.code in (401, 403):
            raise ApiError(400, "Strava verweigert den Zugriff. Bitte die Verbindung trennen und neu verbinden (Zugriff auf Aktivitäten erlauben).")
        if e.code == 404:
            raise ApiError(404, "Aktivität nicht gefunden. Es können nur eigene Aktivitäten des verbundenen Strava-Kontos geladen werden.")
        raise ApiError(502, "Strava ist gerade nicht erreichbar. Bitte später erneut versuchen.")
    except (urllib.error.URLError, TimeoutError):
        raise ApiError(502, "Strava ist gerade nicht erreichbar. Bitte später erneut versuchen.")


def _strava_access_token(uid):
    """Liefert einen gültigen Access-Token; erneuert ihn bei Bedarf mit dem Refresh-Token."""
    tokens = _secret_json(_strava_secret_id(uid))
    if not tokens or not tokens.get("refresh_token"):
        raise ApiError(400, "Strava ist nicht verbunden. Bitte zuerst mit Strava verbinden.")
    if int(tokens.get("expires_at", 0)) - 60 > time.time() and tokens.get("access_token"):
        return tokens["access_token"]
    app = _strava_app()
    if not app:
        raise ApiError(503, "Strava ist in dieser Installation nicht eingerichtet.")
    new = _strava_http("https://www.strava.com/oauth/token", data={
        "client_id": app["client_id"], "client_secret": app["client_secret"],
        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]})
    tokens = {"access_token": new["access_token"], "refresh_token": new.get("refresh_token", tokens["refresh_token"]),
              "expires_at": new.get("expires_at", 0)}
    _strava_save(uid, tokens)
    return tokens["access_token"]


def strava_preview(activity):
    """Wandelt eine Strava-Aktivität in die Vorschau um (gleiche Felder wie beim Garmin-Import)."""
    sport = STRAVA_SPORTS.get(activity.get("sport_type") or activity.get("type") or "", "sonstiges")
    seconds = activity.get("moving_time") or activity.get("elapsed_time") or 0
    distance_m = activity.get("distance") or 0
    local = str(activity.get("start_date_local") or activity.get("start_date") or "")
    local = local[:-1] if local.endswith("Z") else local          # lokale Startzeit, ohne UTC-Verschiebung
    return {
        "sport": sport,
        "durationMin": round(seconds / 60, 1),
        "distanceKm": round(distance_m / 1000, 2),
        "elevationGain": round(activity.get("total_elevation_gain") or 0),
        "startTime": local,
        "name": str(activity.get("name") or "")[:80],
        "stravaActivityId": str(activity.get("id") or ""),
    }


def handler(event, _context):
    try:
        route = event["routeKey"]
        claims = (event.get("requestContext", {}).get("authorizer", {})
                  .get("jwt", {}).get("claims", {}))
        uid = claims.get("sub")
        qs = event.get("queryStringParameters") or {}

        if route == "GET /feed":
            # Query-Parameter für Pagination
            qs = event.get("queryStringParameters") or {}
            limit = min(int(qs.get("limit", "50")), 100)  # Max 100 pro Request
            next_token = qs.get("nextToken")

            # Cursor decodieren (Base64-encoded JSON: {"idx": number})
            start_idx = 0
            if next_token:
                try:
                    import base64, json
                    cursor = json.loads(base64.urlsafe_b64decode(next_token + "==").decode())
                    start_idx = int(cursor.get("idx", 0))
                except Exception:
                    pass  # Ungültiger Token → von vorne beginnen

            # NEU: Time-Bucket Sharding – Query über letzte FEED_SHARD_WEEKS Wochen
            weeks_back = FEED_SHARD_WEEKS
            today = datetime.now(timezone.utc).date()
            shards = []
            for i in range(weeks_back):
                d = today - timedelta(weeks=i)
                year, week, _ = d.isocalendar()
                shards.append(f"PUBLIC#{year}-{week:02d}")
            shards.append(FEED_PK)   # ältere öffentliche Trainings (vor dem Wochen-Sharding) haben feedPk = "PUBLIC"

            # Alle Shards abfragen und Ergebnisse mergen
            all_items = []
            for pk in shards:
                res = table.query(
                    IndexName=FEED_INDEX,
                    KeyConditionExpression=Key("feedPk").eq(pk),
                    ScanIndexForward=False,
                    Limit=50  # pro Shard
                )
                all_items.extend(res["Items"])

            # Global nach createdAt sortieren (neueste zuerst)
            all_items.sort(key=lambda x: x.get("createdAt", ""), reverse=True)

            # Pagination: Slice ab start_idx
            end_idx = start_idx + limit
            items = all_items[start_idx:end_idx]

            # NextToken generieren wenn mehr Items existieren
            next_token_out = None
            if end_idx < len(all_items):
                import base64, json
                cursor = {"idx": end_idx}
                next_token_out = base64.urlsafe_b64encode(json.dumps(cursor).encode()).decode().rstrip("=")

            profiles = profiles_for(items)
            for i in items:
                p = profiles.get(i.get("userId"), {})
                i["displayName"] = p.get("nickname") or i.get("displayName", "anonym")
                for k in EQUIP_KEYS:
                    if p.get(k):
                        i[k] = p[k]

            # NEU: Response als Object mit items + nextToken (statt nur Array)
            return respond(200, {
                "items": [clean(i, PUBLIC_FIELDS + EQUIP_KEYS) for i in items],
                "nextToken": next_token_out
            })

        if not uid:
            raise ApiError(401, "Nicht angemeldet")

        if route == "POST /workouts":
            w = derive(validate(parse_body(event)))

            # NEU: Bei public Visibility Nickname prüfen und als displayName nutzen
            if w["visibility"] == "public":
                profile = get_profile(uid)
                if not profile.get("nickname"):
                    raise ApiError(400, "Für öffentliche Trainings muss im Profil ein Nickname gesetzt sein.")
                w["displayName"] = profile["nickname"]
            else:
                w["displayName"] = display_name(claims)

            now = datetime.now(timezone.utc)
            w["workoutId"] = f"{int(now.timestamp() * 1000):013d}-{uuid.uuid4().hex[:6]}"
            w["createdAt"] = now.isoformat()
            w["userId"] = uid
            table.put_item(Item=to_item(w))
            if w.get("garminActivityId"):
                _reset_activity_cache()
            return respond(201, clean(w, OWN_FIELDS))

        if route == "POST /workouts/import":
            ct = event.get("headers", {}).get("content-type") or event.get("headers", {}).get("Content-Type", "")
            body = event.get("body", "")
            is_b64 = event.get("isBase64Encoded", False)
            if is_b64 and isinstance(body, str):
                import base64
                body = base64.b64decode(body)
            fname, fdata = parse_multipart(body, ct)
            if fname.endswith(".fit"):
                parsed = parse_fit(fdata)
            elif fname.endswith(".gpx"):
                parsed = parse_gpx(fdata)
            elif fname.endswith(".tcx"):
                parsed = parse_tcx(fdata)
            else:
                raise ApiError(400, "Nicht unterstütztes Dateiformat (.fit, .gpx, .tcx)")
            parsed["weightKg"] = 70
            parsed["visibility"] = "private"
            parsed["note"] = f"Importiert aus {fname}"
            w = derive(validate(parsed))
            now = datetime.now(timezone.utc)
            w["workoutId"] = f"{int(now.timestamp() * 1000):013d}-{uuid.uuid4().hex[:6]}"
            w["createdAt"] = now.isoformat()
            w["userId"] = uid
            w["displayName"] = display_name(claims)
            table.put_item(Item=to_item(w))
            return respond(201, clean(w, OWN_FIELDS))

        if route == "GET /workouts":
            res = table.query(KeyConditionExpression=Key("userId").eq(uid),
                              ScanIndexForward=False, Limit=500)
            items = sorted(filter(is_workout, res["Items"]), key=lambda i: (i["date"], i["workoutId"]), reverse=True)
            return respond(200, [clean(i, OWN_FIELDS) for i in items])

        if route == "PUT /workouts/{id}":
            old = get_own(uid, event["pathParameters"]["id"])
            w = derive(validate({**json.loads(json.dumps(old, default=_json)), **parse_body(event)}))
            w.update(workoutId=old["workoutId"], createdAt=old["createdAt"], userId=uid,
                     displayName=display_name(claims))
            table.put_item(Item=to_item(w))
            safe_prune(uid)
            return respond(200, clean(w, OWN_FIELDS))

        if route == "DELETE /workouts/{id}":
            get_own(uid, event["pathParameters"]["id"])
            table.delete_item(Key={"userId": uid, "workoutId": event["pathParameters"]["id"]})
            safe_prune(uid)
            return respond(204)

        if route == "GET /stats":
            today_str = qs.get("today", "")
            today = (date.fromisoformat(today_str) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", today_str)
                     else datetime.now(timezone.utc).date())
            res = table.query(KeyConditionExpression=Key("userId").eq(uid))
            return respond(200, compute_stats([i for i in res["Items"] if is_workout(i)], today))

        # --- Profil, Abzeichen, Profilbild ---
        if route == "GET /profile":
            return respond(200, profile_response(claims, uid))

        if route == "PUT /profile":
            raw = str(parse_body(event).get("nickname") or "").strip()
            set_nickname(uid, valid_nickname(raw) if raw else None)
            return respond(200, profile_response(claims, uid))

        if route == "PUT /profile/equip":
            set_equip(uid, parse_body(event))
            return respond(200, profile_response(claims, uid))

        # --- Garmin Connect ---
        if route == "POST /garmin/connect":
            if not _check_garmin_allowed(uid, claims):
                raise ApiError(403, "Garmin-Import nicht für diesen Nutzer freigeschaltet.")
            body = parse_body(event)
            g_email = str(body.get("email") or "").strip()
            g_pw = str(body.get("password") or "")
            if not g_email or not g_pw or len(g_email) > 200 or len(g_pw) > 200:
                raise ApiError(400, "E-Mail und Passwort von Garmin Connect sind erforderlich.")
            tokens = _garmin_login(g_email, g_pw)
            if not _save_garmin_tokens(tokens):
                raise ApiError(500, "Die Garmin-Verbindung konnte nicht gespeichert werden.")
            return respond(200, {"connected": True})

        if route == "GET /garmin/status":
            if not _check_garmin_allowed(uid, claims):
                raise ApiError(403, "Garmin-Import nicht für diesen Nutzer freigeschaltet.")
            tokens = _load_garmin_tokens()
            if not tokens:
                return respond(200, {"connected": False, "message": "Garmin nicht verbunden. Bitte in der App auf „Mit Garmin verbinden“ klicken oder lokal `scripts/garmin_login.py` ausführen."})
            try:
                client = _get_garmin_client()
                client.get_user_summary(date.today().isoformat())
                return respond(200, {"connected": True})
            except ApiError as e:
                return respond(200, {"connected": False, "message": e.message})
            except Exception as e:
                return respond(200, {"connected": False, "message": f"Verbindungsfehler: {e}"})

        if route == "GET /garmin/activities":
            if not _check_garmin_allowed(uid, claims):
                raise ApiError(403, "Garmin-Import nicht für diesen Nutzer freigeschaltet.")
            global _garmin_activities_cache, _garmin_activities_cache_time
            now = time.time()
            if _garmin_activities_cache and now - _garmin_activities_cache_time < CACHE_TTL:
                return respond(200, _garmin_activities_cache)
            res = table.query(KeyConditionExpression=Key("userId").eq(uid))
            imported_ids = {i.get("garminActivityId") for i in res["Items"] if "garminActivityId" in i}
            strava_activities = [i for i in res["Items"] if i.get("source") == "strava"]
            try:
                client = _get_garmin_client()
                activities = client.get_activities(0, 20)
            except GarminConnectTooManyRequestsError:
                raise ApiError(429, "Garmin Rate-Limit erreicht. Bitte später erneut versuchen.")
            except Exception as e:
                raise ApiError(500, f"Fehler beim Laden der Aktivitäten: {e}")
            result = []
            for a in activities:
                aid = str(a.get("activityId", ""))
                start_ts = a.get("startTimeLocal") or a.get("startTimeGMT")
                try:
                    start_dt = datetime.fromisoformat(start_ts.replace("Z", "+00:00")) if start_ts else None
                except Exception:
                    start_dt = None
                already_imported = aid in imported_ids
                strava_dup = False
                if start_dt:
                    for s in strava_activities:
                        s_start = s.get("createdAt") or s.get("date")
                        try:
                            s_dt = datetime.fromisoformat(s_start.replace("Z", "+00:00"))
                            time_diff = abs((start_dt - s_dt).total_seconds())
                            dist_diff = abs(float(a.get("distance", 0) or 0) / 1000 - float(s.get("distanceKm", 0) or 0))
                            if time_diff <= 60 and dist_diff <= 0.5:
                                strava_dup = True
                                break
                        except Exception:
                            pass
                result.append({
                    "activityId": aid,
                    "date": start_dt.date().isoformat() if start_dt else None,
                    "startTime": start_dt.isoformat() if start_dt else None,
                    "type": a.get("activityType", {}).get("typeKey", "unknown"),
                    "typeName": a.get("activityType", {}).get("typeName", "Unbekannt"),
                    "distanceKm": round((a.get("distance", 0) or 0) / 1000, 2),
                    "durationMin": round((a.get("duration", 0) or 0) / 60, 2),
                    "alreadyImported": already_imported,
                    "stravaDuplicate": strava_dup,
                })
            _garmin_activities_cache = result
            _garmin_activities_cache_time = now
            return respond(200, result)

        if route == "POST /garmin/import/{activityId}":
            if not _check_garmin_allowed(uid, claims):
                raise ApiError(403, "Garmin-Import nicht für diesen Nutzer freigeschaltet.")
            activity_id = event["pathParameters"]["activityId"]
            try:
                aid_int = int(activity_id)
            except ValueError:
                raise ApiError(400, "Ungültige Activity-ID")
            res = table.query(KeyConditionExpression=Key("userId").eq(uid))
            imported_ids = {i.get("garminActivityId") for i in res["Items"] if "garminActivityId" in i}
            if str(aid_int) in imported_ids:
                raise ApiError(409, "Diese Aktivität wurde bereits importiert.")

            # Fetch activity metadata from Garmin for fallback (duration, distance)
            fallback_duration = None
            fallback_distance = None
            activity_details = None
            try:
                client = _get_garmin_client()
                activity_details = client.get_activity(aid_int)
                # get_activity returns dict with duration (seconds) and distance (meters)
                if activity_details:
                    duration_sec = activity_details.get("duration", 0) or 0
                    distance_m = activity_details.get("distance", 0) or 0
                    if duration_sec > 0:
                        fallback_duration = duration_sec / 60  # convert to minutes
                    if distance_m > 0:
                        fallback_distance = distance_m / 1000  # convert to km
                    print(f"Activity metadata fallback: duration={fallback_duration}min, distance={fallback_distance}km")
            except Exception as e:
                print(f"Could not fetch activity metadata for fallback: {e}")

            parsed = _download_and_parse_garmin_activity(aid_int, fallback_duration=fallback_duration, fallback_distance=fallback_distance)
            # Lokales Startdatum und Name aus den Garmin-Metadaten (die Datei selbst kennt nur UTC)
            meta_name = None
            try:
                dto = (activity_details or {}).get("summaryDTO") or {}
                local = str(dto.get("startTimeLocal") or "")[:10]
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", local):
                    parsed["date"] = local
                meta_name = (activity_details or {}).get("activityName")
                if parsed.get("fallback"):
                    parsed["sport"] = map_sport(((activity_details or {}).get("activityTypeDTO") or {}).get("typeKey", "laufen"))
            except Exception as e:
                print(f"Metadaten nicht nutzbar: {e}")
            parsed["weightKg"] = 70
            w = derive(validate(parsed))
            # NUR Vorschau: gespeichert wird erst, wenn der Nutzer in der App auf "Training speichern" klickt (POST /workouts).
            preview = {k: w[k] for k in ("sport", "date", "durationMin", "distanceKm") if k in w}
            preview.update({
                "elevationGain": parsed.get("elevationGain"),
                "garminActivityId": str(aid_int),
                "startTime": f"{w['date']}T12:00:00",   # lokales Datum, ohne Zeitzone, damit der Browser den Tag nicht verschiebt
                "name": str(meta_name)[:60] if meta_name else "Garmin Connect",
                "fallback": bool(parsed.get("fallback")),
            })
            return respond(200, preview)

        if route == "GET /garmin/debug":
            return respond(200, _garmin_debug())

        # DELETE /garmin/disconnect - Garmin-Verbindung trennen (Tokens löschen)
        if route == "DELETE /garmin/disconnect":
            if not _check_garmin_allowed(uid, claims):
                raise ApiError(403, "Garmin-Import nicht für diesen Nutzer freigeschaltet.")
            try:
                ids = [_user_secret_id()] + ([GARMIN_SECRET_NAME] if _garmin_legacy else [])
                deleted = False
                for sid in ids:
                    try:
                        secrets_client.delete_secret(SecretId=sid, ForceDeleteWithoutRecovery=True)
                        deleted = True
                    except secrets_client.exceptions.ResourceNotFoundException:
                        pass
                _garmin_for(None)   # Caches leeren
                return respond(200, {"message": "Garmin-Verbindung getrennt. Tokens gelöscht." if deleted else "Garmin war nicht verbunden."})
            except secrets_client.exceptions.ResourceNotFoundException:
                return respond(200, {"message": "Garmin war nicht verbunden."})
            except Exception as e:
                print(f"Fehler beim Trennen der Garmin-Verbindung: {e}")
                raise ApiError(500, "Fehler beim Trennen der Garmin-Verbindung.")

        # --- Strava (OAuth) ---
        if route == "GET /strava/status":
            app = _strava_app()
            connected = bool(app and _secret_json(_strava_secret_id(uid)))
            return respond(200, {"configured": bool(app), "clientId": app["client_id"] if app else None, "connected": connected})

        if route == "POST /strava/connect":
            app = _strava_app()
            if not app:
                raise ApiError(503, "Strava ist in dieser Installation nicht eingerichtet.")
            body = parse_body(event)
            code = str(body.get("code") or "").strip()
            scope = str(body.get("scope") or "")
            if not re.fullmatch(r"[A-Za-z0-9_\-]{10,100}", code):
                raise ApiError(400, "Ungültiger Strava-Code. Bitte die Verbindung erneut starten.")
            if "activity:read" not in scope:
                raise ApiError(400, "Bitte bei Strava den Zugriff auf deine Aktivitäten erlauben.")
            res = _strava_http("https://www.strava.com/oauth/token", data={
                "client_id": app["client_id"], "client_secret": app["client_secret"],
                "code": code, "grant_type": "authorization_code"})
            if not res.get("access_token") or not res.get("refresh_token"):
                raise ApiError(502, "Strava hat unvollständige Anmeldedaten geliefert. Bitte erneut versuchen.")
            _strava_save(uid, {"access_token": res["access_token"], "refresh_token": res["refresh_token"],
                               "expires_at": res.get("expires_at", 0)})
            return respond(200, {"connected": True})

        if route == "GET /strava/activity/{activityId}":
            activity_id = str(event["pathParameters"]["activityId"])
            if not re.fullmatch(r"\d{1,20}", activity_id):
                raise ApiError(400, "Ungültige Strava-Aktivitäts-ID")
            if activity_id in {w.get("stravaActivityId") for w in all_workouts(uid)}:
                raise ApiError(409, "Diese Aktivität wurde bereits importiert.")
            token = _strava_access_token(uid)
            activity = _strava_http(f"https://www.strava.com/api/v3/activities/{activity_id}", token=token)
            return respond(200, strava_preview(activity))

        if route == "DELETE /strava/disconnect":
            tokens = _secret_json(_strava_secret_id(uid))
            if tokens and tokens.get("access_token"):
                try:
                    _strava_http("https://www.strava.com/oauth/deauthorize", data={"access_token": tokens["access_token"]})
                except ApiError:
                    pass                                  # lokal trennen wir in jedem Fall
            try:
                secrets_client.delete_secret(SecretId=_strava_secret_id(uid), ForceDeleteWithoutRecovery=True)
            except secrets_client.exceptions.ResourceNotFoundException:
                pass
            return respond(200, {"message": "Strava-Verbindung getrennt."})

        raise ApiError(404, "Route unbekannt")

    except ApiError as e:
        return respond(e.status, {"message": e.message})
    except Exception as e:
        print("ERROR", repr(e))
        return respond(500, {"message": "Interner Fehler"})

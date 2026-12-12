"""Tests: Strava-Anbindung (OAuth). Strava selbst wird ersetzt, geprüft wird unsere Logik."""
import importlib, json, os, sys, time, unittest
from unittest import mock

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from moto import mock_aws


def event(route, uid, body=None, path=None):
    e = {"routeKey": route, "body": json.dumps(body) if body is not None else None,
         "requestContext": {"authorizer": {"jwt": {"claims": {"sub": uid, "email": uid + "@x.ch"}}}}}
    if path: e["pathParameters"] = path
    return e


RUN = {"id": 21320824126, "name": "Morgenlauf", "sport_type": "Run", "moving_time": 1800, "distance": 5000.0,
       "total_elevation_gain": 25.4, "start_date_local": "2026-12-12T07:30:00Z"}


class TestStrava(unittest.TestCase):
    def setUp(self):
        self.m = mock_aws(); self.m.start()
        import boto3
        boto3.client("dynamodb").create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}, {"AttributeName": "workoutId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}, {"AttributeName": "workoutId", "KeyType": "RANGE"}])
        os.environ["TABLE_NAME"] = "t"
        import lambda_function as lf
        self.lf = importlib.reload(lf); self.sm = self.lf.secrets_client

    def tearDown(self):
        self.m.stop()

    def _app(self):
        self.sm.create_secret(Name="cloudwalker/strava-app", SecretString=json.dumps({"client_id": "123", "client_secret": "sek"}))

    def _tokens(self, uid, expires=None):
        self.sm.create_secret(Name=f"cloudwalker/strava-tokens/{uid}", SecretString=json.dumps(
            {"access_token": "AT", "refresh_token": "RT", "expires_at": expires or int(time.time()) + 3600}))

    def call(self, route, uid="u1", body=None, path=None):
        r = self.lf.handler(event(route, uid, body, path), None)
        return r["statusCode"], json.loads(r["body"]) if r.get("body") else None

    def test_status_not_configured(self):
        code, b = self.call("GET /strava/status")
        self.assertEqual(code, 200); self.assertFalse(b["configured"]); self.assertFalse(b["connected"])

    def test_connect_stores_tokens_per_user_and_never_the_secret_in_response(self):
        self._app()
        with mock.patch.object(self.lf, "_strava_http", return_value={"access_token": "A1", "refresh_token": "R1", "expires_at": 99}) as h:
            code, b = self.call("POST /strava/connect", "u1", {"code": "abcdef123456", "scope": "read,activity:read_all"})
            sent = h.call_args.kwargs["data"]
        self.assertEqual(code, 200); self.assertTrue(b["connected"])
        self.assertEqual(sent["grant_type"], "authorization_code"); self.assertEqual(sent["client_secret"], "sek")
        self.assertEqual(json.loads(self.sm.get_secret_value(SecretId="cloudwalker/strava-tokens/u1")["SecretString"])["refresh_token"], "R1")
        self.assertEqual(self.call("GET /strava/status", "u1")[1]["connected"], True)
        self.assertEqual(self.call("GET /strava/status", "u2")[1]["connected"], False)   # andere Person nicht verbunden
        self.assertNotIn("sek", json.dumps(self.call("GET /strava/status", "u1")[1]))

    def test_connect_needs_activity_scope(self):
        self._app()
        code, b = self.call("POST /strava/connect", "u1", {"code": "abcdef123456", "scope": "read"})
        self.assertEqual(code, 400)

    def test_connect_rejects_bad_code(self):
        self._app()
        self.assertEqual(self.call("POST /strava/connect", "u1", {"code": "x", "scope": "activity:read"})[0], 400)

    def test_activity_preview_maps_values(self):
        self._app(); self._tokens("u1")
        with mock.patch.object(self.lf, "_strava_http", return_value=RUN):
            code, b = self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "21320824126"})
        self.assertEqual(code, 200)
        self.assertEqual((b["sport"], b["durationMin"], b["distanceKm"], b["stravaActivityId"]), ("laufen", 30.0, 5.0, "21320824126"))
        self.assertEqual(b["startTime"], "2026-12-12T07:30:00")       # ohne Z, keine UTC-Verschiebung

    def test_activity_needs_connection(self):
        self._app()
        self.assertEqual(self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "5"})[0], 400)

    def test_activity_rejects_non_numeric_id(self):
        self._app(); self._tokens("u1")
        self.assertEqual(self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "abc"})[0], 400)

    def test_expired_token_is_refreshed_and_saved(self):
        self._app(); self._tokens("u1", expires=1)
        calls = []
        def fake(url, data=None, token=None):
            calls.append(url)
            if "oauth/token" in url: return {"access_token": "NEW", "refresh_token": "RT2", "expires_at": int(time.time()) + 999}
            self.assertEqual(token, "NEW"); return RUN
        with mock.patch.object(self.lf, "_strava_http", side_effect=fake):
            self.assertEqual(self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "1"})[0], 200)
        self.assertEqual(json.loads(self.sm.get_secret_value(SecretId="cloudwalker/strava-tokens/u1")["SecretString"])["refresh_token"], "RT2")

    def test_imported_activity_is_not_loaded_twice(self):
        self._app(); self._tokens("u1")
        w = {"sport": "laufen", "date": "2026-12-12", "durationMin": 30, "distanceKm": 5, "stravaActivityId": "21320824126"}
        self.assertEqual(self.call("POST /workouts", "u1", w)[0], 201)
        with mock.patch.object(self.lf, "_strava_http", return_value=RUN):
            self.assertEqual(self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "21320824126"})[0], 409)

    def test_disconnect_deletes_only_own_tokens(self):
        self._app(); self._tokens("u1"); self._tokens("u2")
        with mock.patch.object(self.lf, "_strava_http", return_value={}):
            self.assertEqual(self.call("DELETE /strava/disconnect", "u1")[0], 200)
        self.assertFalse(self.call("GET /strava/status", "u1")[1]["connected"])
        self.assertTrue(self.call("GET /strava/status", "u2")[1]["connected"])

    def test_strava_errors_never_use_401(self):
        import urllib.error
        self._app(); self._tokens("u1")
        for http, want in ((401, 400), (403, 400), (404, 404), (429, 429), (500, 502)):
            err = urllib.error.HTTPError("u", http, "x", {}, None)
            with mock.patch("urllib.request.urlopen", side_effect=err):
                code, _ = self.call("GET /strava/activity/{activityId}", "u1", path={"activityId": "7"})
            self.assertEqual(code, want, http)


if __name__ == "__main__":
    unittest.main()

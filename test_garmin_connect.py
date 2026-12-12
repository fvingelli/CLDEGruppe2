"""Tests: Garmin-Verbindung pro Person (Tokens getrennt, Freigabe, Anmeldung ohne Passwort-Speicherung)."""
import importlib, json, os, sys, types, unittest
from unittest import mock

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from moto import mock_aws


def event(route, uid, email, body=None):
    return {"routeKey": route, "body": json.dumps(body) if body is not None else None,
            "requestContext": {"authorizer": {"jwt": {"claims": {"sub": uid, "email": email}}}}}


TOK = lambda n: {"oauth1_token": f"a{n}", "oauth1_token_secret": f"b{n}", "oauth2_token": f"c{n}", "oauth2_token_secret": f"d{n}"}


class TestGarminPerUser(unittest.TestCase):
    def setUp(self):
        self.m = mock_aws(); self.m.start()
        import boto3
        boto3.client("dynamodb").create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}, {"AttributeName": "workoutId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}, {"AttributeName": "workoutId", "KeyType": "RANGE"}])
        os.environ["GARMIN_ALLOWED_USER"] = ""
        os.environ["TABLE_NAME"] = "t"
        os.environ["GARMIN_SECRET_NAME"] = "cloudwalker/garmin-tokens"
        import lambda_function as lf
        self.lf = importlib.reload(lf)
        self.sm = self.lf.secrets_client

    def tearDown(self):
        self.m.stop()

    def _connect(self, uid, email, n):
        with mock.patch.object(self.lf, "_garmin_login", return_value=TOK(n)):
            r = self.lf.handler(event("POST /garmin/connect", uid, email, {"email": "g@x.ch", "password": "pw"}), None)
        return r

    def test_tokens_are_separate_per_user(self):
        self.assertEqual(self._connect("u1", "a@x.ch", 1)["statusCode"], 200)
        self.assertEqual(self._connect("u2", "b@x.ch", 2)["statusCode"], 200)
        self.assertEqual(json.loads(self.sm.get_secret_value(SecretId="cloudwalker/garmin-tokens/u1")["SecretString"])["tokens"]["oauth1_token"], "a1")
        self.assertEqual(json.loads(self.sm.get_secret_value(SecretId="cloudwalker/garmin-tokens/u2")["SecretString"])["tokens"]["oauth1_token"], "a2")
        # Laden nach Wechsel der Person darf keine fremden Tokens liefern
        self.lf._garmin_for("u1"); self.assertEqual(self.lf._load_garmin_tokens()["oauth1_token"], "a1")
        self.lf._garmin_for("u2"); self.assertEqual(self.lf._load_garmin_tokens()["oauth1_token"], "a2")
        self.lf._garmin_for("u3"); self.assertIsNone(self.lf._load_garmin_tokens())

    def test_status_not_connected_for_new_user(self):
        self._connect("u1", "a@x.ch", 1)
        r = self.lf.handler(event("GET /garmin/status", "u9", "z@x.ch"), None)
        self.assertEqual(r["statusCode"], 200); self.assertFalse(json.loads(r["body"])["connected"])

    def test_disconnect_only_own(self):
        self._connect("u1", "a@x.ch", 1); self._connect("u2", "b@x.ch", 2)
        self.assertEqual(self.lf.handler(event("DELETE /garmin/disconnect", "u1", "a@x.ch"), None)["statusCode"], 200)
        self.sm.get_secret_value(SecretId="cloudwalker/garmin-tokens/u2")
        with self.assertRaises(self.sm.exceptions.ResourceNotFoundException):
            self.sm.get_secret_value(SecretId="cloudwalker/garmin-tokens/u1")

    def test_allow_list_and_legacy_secret(self):
        self.lf.GARMIN_ALLOWED_USER = "Alt@x.ch, neu@x.ch"
        self.sm.create_secret(Name="cloudwalker/garmin-tokens", SecretString=json.dumps({"tokens": TOK(0)}))
        self.assertEqual(self.lf.handler(event("POST /garmin/connect", "u5", "fremd@x.ch", {"email": "e", "password": "p"}), None)["statusCode"], 403)
        self.assertTrue(self.lf._check_garmin_allowed("u1", {"email": "alt@x.ch"}))
        self.assertEqual(self.lf._load_garmin_tokens()["oauth1_token"], "a0")        # erste Person erbt das alte Secret
        self.assertTrue(self.lf._check_garmin_allowed("u2", {"email": "NEU@x.ch"}))
        self.assertIsNone(self.lf._load_garmin_tokens())                              # zweite Person: eigenes Secret, nichts geerbt

    def test_connect_validation(self):
        r = self.lf.handler(event("POST /garmin/connect", "u1", "a@x.ch", {"email": "", "password": ""}), None)
        self.assertEqual(r["statusCode"], 400)

    def test_login_errors_and_no_password_in_secret(self):
        fake = types.ModuleType("garth")
        class C:
            def login(self, e, p, prompt_mfa=None):
                if e == "mfa": prompt_mfa()
                raise RuntimeError("401 Unauthorized secret-pw")
        fake.Client = C
        with mock.patch.dict(sys.modules, {"garth": fake}):
            with self.assertRaises(self.lf.ApiError) as c1: self.lf._garmin_login("mfa", "secret-pw")
            self.assertEqual(c1.exception.status, 400)
            with self.assertRaises(self.lf.ApiError) as c2: self.lf._garmin_login("x", "secret-pw")
            self.assertEqual(c2.exception.status, 401); self.assertNotIn("secret-pw", c2.exception.message)
        self._connect("u1", "a@x.ch", 1)
        self.assertNotIn("pw", self.sm.get_secret_value(SecretId="cloudwalker/garmin-tokens/u1")["SecretString"].replace("secret", ""))


if __name__ == "__main__":
    unittest.main()


class RealismTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
        import lambda_function as lf
        self.lf = lf

    def _v(self, sport, dur, dist):
        return self.lf.validate({"sport": sport, "date": "2020-01-01", "durationMin": dur, "distanceKm": dist})

    def test_ten_km_in_ten_min_rejected_everywhere(self):
        for sport in ("laufen", "gehen", "wandern", "schwimmen"):
            with self.assertRaises(self.lf.ApiError) as c:
                self._v(sport, 10, 10)
            self.assertEqual(c.exception.status, 400)
        with self.assertRaises(self.lf.ApiError):     # Radfahren: Grenze liegt bei 60 km/h, darüber wird abgelehnt
            self._v("radfahren", 10, 12)

    def test_plausible_values_pass(self):
        self._v("laufen", 50, 10)
        self._v("radfahren", 60, 25)
        self._v("schwimmen", 30, 1.5)
        self._v("krafttraining", 45, 0)

    def test_too_slow_rejected(self):
        with self.assertRaises(self.lf.ApiError):
            self._v("laufen", 600, 5)

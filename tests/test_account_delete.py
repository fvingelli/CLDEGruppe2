"""Test: DELETE /account löscht alle Daten einer Person und nur ihre."""
import json, os, sys, unittest

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from moto import mock_aws


def ev(route, body=None, pp=None, sub="u1"):
    return {"routeKey": route, "body": json.dumps(body) if body is not None else None, "pathParameters": pp,
            "requestContext": {"authorizer": {"jwt": {"claims": {"sub": sub, "email": sub + "@x.ch"}}}}}


W = {"sport": "laufen", "date": "2026-12-12", "durationMin": 30, "distanceKm": 5, "weightKg": 70, "note": "", "visibility": "public"}


class TestDeleteAccount(unittest.TestCase):
    def setUp(self):
        self.m = mock_aws(); self.m.start()
        import boto3, importlib
        boto3.client("dynamodb").create_table(TableName="t", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "userId", "AttributeType": "S"}, {"AttributeName": "workoutId", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "userId", "KeyType": "HASH"}, {"AttributeName": "workoutId", "KeyType": "RANGE"}])
        os.environ["TABLE_NAME"] = "t"
        import lambda_function as lf
        self.lf = importlib.reload(lf)

    def tearDown(self):
        self.m.stop()

    def call(self, route, body=None, pp=None, sub="u1"):
        r = self.lf.handler(ev(route, body, pp, sub), None)
        return r["statusCode"], json.loads(r["body"]) if r.get("body") else None

    def test_deletes_everything_of_one_user_only(self):
        self.assertEqual(self.call("PUT /profile", {"nickname": "Seelaeufer"})[0], 200)   # öffentlich posten braucht einen Nickname
        self.assertEqual(self.call("PUT /profile", {"nickname": "Andere"}, sub="u2")[0], 200)
        for i in range(3):   # unterschiedliche Dauer, sonst greift die Duplikaterkennung
            self.assertEqual(self.call("POST /workouts", {**W, "date": f"2026-12-0{i+1}", "durationMin": 30 + i * 7})[0], 201)
        self.assertEqual(self.call("POST /workouts", W, sub="u2")[0], 201)

        code, b = self.call("DELETE /account")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(b["deletedItems"], 4)   # 3 Trainings + Profil

        self.assertEqual(self.call("GET /workouts")[1], [])
        self.assertIsNone(self.call("GET /profile")[1]["nickname"])
        # Nickname ist wieder frei, die andere Person ist unberührt
        self.assertEqual(self.call("PUT /profile", {"nickname": "Seelaeufer"}, sub="u3")[0], 200)
        self.assertEqual(len(self.call("GET /workouts", sub="u2")[1]), 1)
        self.assertEqual(self.call("GET /profile", sub="u2")[1]["nickname"], "Andere")

    def test_idempotent_and_requires_login(self):
        self.assertEqual(self.call("DELETE /account")[0], 200)   # nichts vorhanden, trotzdem kein Fehler
        r = self.lf.handler({"routeKey": "DELETE /account", "requestContext": {}}, None)
        self.assertEqual(r["statusCode"], 401)


if __name__ == "__main__":
    unittest.main()

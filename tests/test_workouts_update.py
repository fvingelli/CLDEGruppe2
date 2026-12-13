"""Regressionstest: Training bearbeiten und Sichtbarkeit wechseln (PUT /workouts/{id}).
Früher scheiterte das mit 500 «Interner Fehler», weil ein lokaler 'import json' im Handler das Modul json verdeckte."""
import json, os, sys, unittest

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from moto import mock_aws


def ev(route, body=None, pp=None):
    return {"routeKey": route, "body": json.dumps(body) if body is not None else None, "pathParameters": pp,
            "requestContext": {"authorizer": {"jwt": {"claims": {"sub": "u1", "email": "a@x.ch"}}}}}


class TestUpdateWorkout(unittest.TestCase):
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

    def call(self, route, body=None, pp=None):
        r = self.lf.handler(ev(route, body, pp), None)
        return r["statusCode"], json.loads(r["body"]) if r.get("body") else None

    def test_toggle_visibility_and_edit(self):
        code, w = self.call("POST /workouts", {"sport": "laufen", "date": "2026-12-12", "durationMin": 30, "distanceKm": 5, "weightKg": 70, "note": "", "visibility": "private"})
        self.assertEqual(code, 201)
        pp = {"id": w["workoutId"]}
        code, b = self.call("PUT /workouts/{id}", {"visibility": "public"}, pp)
        self.assertEqual((code, b["visibility"]), (200, "public"))
        code, b = self.call("PUT /workouts/{id}", {"visibility": "private"}, pp)
        self.assertEqual((code, b["visibility"]), (200, "private"))
        code, b = self.call("PUT /workouts/{id}", {"note": "neu", "durationMin": 35}, pp)
        self.assertEqual((code, b["note"], b["durationMin"]), (200, "neu", 35.0))


if __name__ == "__main__":
    unittest.main()

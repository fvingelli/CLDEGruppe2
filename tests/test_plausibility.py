#!/usr/bin/env python3
"""
Unit Tests für Plausibilitätsprüfung (validate_plausibility)
===========================================================
Tests für:
- Dauer-Validierung (1-1440, negativ, 0, NaN, Text)
- Distanz-Validierung (optional, negativ, NaN, Infinity)
- Sportart-spezifische Regeln (min/max Speed, max Distance, allow_distance)
- Pflichtfall: Laufen 34 min / 34 km → abgelehnt

Usage:
    python -m pytest tests/test_plausibility.py -v
    oder direkt: python tests/test_plausibility.py
"""
import unittest
import sys
import os
import math

# Backend-Pfad hinzufügen
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Environment variables MÜSSEN gesetzt werden BEVOR lambda_function importiert wird
os.environ.setdefault("TABLE_NAME", "test-table")
os.environ.setdefault("GARMIN_SECRET_NAME", "test/secret")
os.environ.setdefault("GARMIN_ALLOWED_USER", "")
os.environ.setdefault("AWS_REGION", "eu-central-1")
os.environ.setdefault("USER_POOL_ID", "test-pool")
os.environ.setdefault("USER_POOL_CLIENT_ID", "test-client")

# Lambda-Funktion importieren
import lambda_function as lf


class TestPlausibilityValidation(unittest.TestCase):
    """Tests für validate_plausibility Funktion."""

    def test_laufen_gueltig_innenbereich(self):
        """Laufen: Gültige Werte im erlaubten Bereich."""
        # 10 km in 60 min = 10 km/h (zwischen 3 und 24)
        lf.validate_plausibility("laufen", 60, 10)
        # 20 km in 90 min = 13.3 km/h
        lf.validate_plausibility("laufen", 90, 20)
        # 5 km in 30 min = 10 km/h
        lf.validate_plausibility("laufen", 30, 5)

    def test_laufen_grundlagen_gruppentests(self):
        """Laufen: Grenzwerte und knapp darüber/darunter."""
        # Min Speed: 3 km/h → 1 km in 20 min = 3 km/h (genau Minimum)
        lf.validate_plausibility("laufen", 20, 1)
        # Knapp unter Minimum: 1 km in 21 min = 2.86 km/h → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 21, 1)
        self.assertIn("zu niedrig", str(cm.exception))

        # Max Speed: 24 km/h → 10 km in 25 min = 24 km/h (genau Maximum)
        lf.validate_plausibility("laufen", 25, 10)
        # Knapp über Maximum: 10 km in 24 min = 25 km/h → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 24, 10)
        self.assertIn("nicht realistisch", str(cm.exception))

        # Max Distance: 250 km - mit Speed im erlaubten Bereich (z.B. 10 km/h)
        # 250 km in 1440 min = 10.4 km/h (ok, max Dauer 1440)
        lf.validate_plausibility("laufen", 1440, 250)
        # Knapp über Max Distance: 251 km → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 1440, 251)
        self.assertIn("Distanz zu hoch", str(cm.exception))

    def test_laufen_pflichtfall_34min_34km(self):
        """PFLICHTFALL: Laufen 34 min / 34 km → 60 km/h > 24 max → MUSS abgelehnt werden."""
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 34, 34)
        self.assertIn("60.0 km/h sind beim laufen nicht realistisch", str(cm.exception))

    def test_laufen_ohne_distanz(self):
        """Laufen: Nur Dauer, keine Distanz → nur Dauer-Prüfung."""
        lf.validate_plausibility("laufen", 60, 0)
        lf.validate_plausibility("laufen", 60, None)
        # Dauer 0 → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 0, 0)
        self.assertIn("Dauer muss zwischen 1 und 1440", str(cm.exception))

    def test_radfahren_gueltig(self):
        """Radfahren: Gültige Werte (5-60 km/h, max 500 km)."""
        # 30 km in 60 min = 30 km/h
        lf.validate_plausibility("radfahren", 60, 30)
        # 100 km in 120 min = 50 km/h
        lf.validate_plausibility("radfahren", 120, 100)
        # Min Speed 5 km/h: 10 km in 120 min = 5 km/h (genau)
        lf.validate_plausibility("radfahren", 120, 10)
        # Knapp unter Min: 10 km in 121 min = 4.96 km/h → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("radfahren", 121, 10)
        self.assertIn("zu niedrig", str(cm.exception))
        # Max Speed 60 km/h: 30 km in 30 min = 60 km/h (genau)
        lf.validate_plausibility("radfahren", 30, 30)
        # Knapp über Max: 30 km in 29 min = 62.1 km/h → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("radfahren", 29, 30)
        self.assertIn("nicht realistisch", str(cm.exception))
        # Max Distance 500 km
        lf.validate_plausibility("radfahren", 600, 500)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("radfahren", 600, 501)
        self.assertIn("Distanz zu hoch", str(cm.exception))

    def test_schwimmen_gueltig(self):
        """Schwimmen: Gültige Werte (0.5-6 km/h, max 30 km)."""
        # 2 km in 60 min = 2 km/h
        lf.validate_plausibility("schwimmen", 60, 2)
        # Min Speed 0.5 km/h: 1 km in 120 min = 0.5 km/h (genau)
        lf.validate_plausibility("schwimmen", 120, 1)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("schwimmen", 121, 1)
        self.assertIn("zu niedrig", str(cm.exception))
        # Max Speed 6 km/h: 3 km in 30 min = 6 km/h (genau)
        lf.validate_plausibility("schwimmen", 30, 3)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("schwimmen", 29, 3)
        self.assertIn("nicht realistisch", str(cm.exception))
        # Max Distance 30 km
        lf.validate_plausibility("schwimmen", 600, 30)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("schwimmen", 600, 31)
        self.assertIn("Distanz zu hoch", str(cm.exception))

    def test_wandern_gueltig(self):
        """Wandern: Gültige Werte (1-9 km/h, max 80 km)."""
        lf.validate_plausibility("wandern", 60, 5)  # 5 km/h
        # Min 1 km/h
        lf.validate_plausibility("wandern", 60, 1)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("wandern", 61, 1)  # 0.98 km/h
        self.assertIn("zu niedrig", str(cm.exception))
        # Max 9 km/h
        lf.validate_plausibility("wandern", 20, 3)  # 9 km/h
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("wandern", 19, 3)  # 9.47 km/h
        self.assertIn("nicht realistisch", str(cm.exception))
        # Max Distance 80 km
        lf.validate_plausibility("wandern", 600, 80)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("wandern", 600, 81)
        self.assertIn("Distanz zu hoch", str(cm.exception))

    def test_gehen_gueltig(self):
        """Gehen: Gültige Werte (1-9 km/h, max 80 km) – identisch mit Wandern."""
        lf.validate_plausibility("gehen", 60, 5)
        lf.validate_plausibility("gehen", 60, 1)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("gehen", 61, 1)
        self.assertIn("zu niedrig", str(cm.exception))
        lf.validate_plausibility("gehen", 20, 3)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("gehen", 19, 3)
        self.assertIn("nicht realistisch", str(cm.exception))
        lf.validate_plausibility("gehen", 600, 80)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("gehen", 600, 81)
        self.assertIn("Distanz zu hoch", str(cm.exception))

    def test_krafttraining_keine_distanz(self):
        """Krafttraining: Distanz NICHT erlaubt."""
        # Gültig: nur Dauer
        lf.validate_plausibility("krafttraining", 60, 0)
        lf.validate_plausibility("krafttraining", 60, None)
        # Distanz > 0 → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("krafttraining", 60, 5)
        self.assertIn("keine Distanz erlaubt", str(cm.exception))

    def test_yoga_keine_distanz(self):
        """Yoga: Distanz NICHT erlaubt."""
        lf.validate_plausibility("yoga", 60, 0)
        lf.validate_plausibility("yoga", 60, None)
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("yoga", 60, 1)
        self.assertIn("keine Distanz erlaubt", str(cm.exception))

    def test_sonstiges_nur_dauer(self):
        """Sonstiges: Nur Dauer-Regel, keine Geschwindigkeitsgrenze, keine Max-Distanz."""
        lf.validate_plausibility("sonstiges", 60, 100)  # 100 km/h ok
        lf.validate_plausibility("sonstiges", 10, 1000)  # 6000 km/h ok (kein max_speed)
        lf.validate_plausibility("sonstiges", 60, 999)  # max_distance ist None
        # Aber Dauer muss stimmen
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("sonstiges", 0, 10)
        self.assertIn("Dauer muss zwischen 1 und 1440", str(cm.exception))

    def test_dauer_edge_cases(self):
        """Edge-Cases für Dauer: 0, negativ, NaN, Infinity, Text."""
        # Dauer 0
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 0, 10)
        self.assertIn("Dauer muss zwischen 1 und 1440", str(cm.exception))
        # Dauer negativ
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", -10, 10)
        self.assertIn("Dauer muss zwischen 1 und 1440", str(cm.exception))
        # Dauer NaN
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", float('nan'), 10)
        self.assertIn("gültige Zahl", str(cm.exception))
        # Dauer Infinity
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", float('inf'), 10)
        self.assertIn("gültige Zahl", str(cm.exception))
        # Dauer 1440 (Maximum) ok - aber Distanz muss Speed im erlaubten Bereich ergeben
        # 1440 min = 24h, 10 km → 0.4 km/h (zu niedrig für Laufen min 3 km/h)
        # Stattdessen: 72 km in 1440 min = 3 km/h (genau Minimum)
        lf.validate_plausibility("laufen", 1440, 72)
        # Dauer 1441 → FEHLER
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 1441, 10)
        self.assertIn("Dauer muss zwischen 1 und 1440", str(cm.exception))

    def test_distanz_edge_cases(self):
        """Edge-Cases für Distanz: negativ, NaN, Infinity, None, leerer String."""
        # Distanz negativ
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 60, -5)
        self.assertIn("nicht negativ", str(cm.exception))
        # Distanz NaN
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 60, float('nan'))
        self.assertIn("gültige Zahl", str(cm.exception))
        # Distanz Infinity
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("laufen", 60, float('inf'))
        self.assertIn("gültige Zahl", str(cm.exception))
        # Distanz None → ok (wird als 0 behandelt)
        lf.validate_plausibility("laufen", 60, None)
        # Distanz 0 → ok
        lf.validate_plausibility("laufen", 60, 0)

    def test_unbekannte_sportart(self):
        """Unbekannte Sportart → FEHLER."""
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate_plausibility("unbekannt", 60, 10)
        self.assertIn("Unbekannte Sportart", str(cm.exception))


class TestValidateFunctionIntegration(unittest.TestCase):
    """Integrationstests: validate() ruft validate_plausibility auf."""

    def test_validate_laufen_34_34_rejected(self):
        """validate() lehnt Laufen 34min/34km ab."""
        data = {
            "sport": "laufen",
            "date": "2024-01-15",
            "durationMin": 34,
            "distanceKm": 34,
            "weightKg": 70,
            "visibility": "private"
        }
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate(data)
        self.assertIn("nicht realistisch", str(cm.exception))

    def test_validate_laufen_gueltig_ok(self):
        """validate() akzeptiert gültiges Laufen."""
        data = {
            "sport": "laufen",
            "date": "2024-01-15",
            "durationMin": 60,
            "distanceKm": 10,
            "weightKg": 70,
            "visibility": "private"
        }
        result = lf.validate(data)
        self.assertEqual(result["sport"], "laufen")
        self.assertEqual(result["durationMin"], 60)
        self.assertEqual(result["distanceKm"], 10)

    def test_validate_krafttraining_mit_distanz_rejected(self):
        """validate() lehnt Krafttraining mit Distanz ab."""
        data = {
            "sport": "krafttraining",
            "date": "2024-01-15",
            "durationMin": 60,
            "distanceKm": 5,
            "weightKg": 70,
            "visibility": "private"
        }
        with self.assertRaises(lf.ApiError) as cm:
            lf.validate(data)
        self.assertIn("keine Distanz erlaubt", str(cm.exception))

    def test_validate_ohne_distanz_ok(self):
        """validate() akzeptiert Training ohne Distanz (Distanz = 0/None)."""
        data = {
            "sport": "laufen",
            "date": "2024-01-15",
            "durationMin": 60,
            "distanceKm": 0,
            "weightKg": 70,
            "visibility": "private"
        }
        result = lf.validate(data)
        self.assertEqual(result["distanceKm"], 0)

        # Auch ohne distanceKm Feld
        data2 = {
            "sport": "laufen",
            "date": "2024-01-15",
            "durationMin": 60,
            "weightKg": 70,
            "visibility": "private"
        }
        result2 = lf.validate(data2)
        self.assertEqual(result2["distanceKm"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
"""Offline checks for parsing and EOL matching. Run: python3 -m unittest"""
import datetime as dt
import unittest

from org_checkup import base_images, is_eol, match_cycle, parse_ref

DEBIAN = [{"cycle": "12", "codename": "Bookworm", "eol": "2028-06-30"},
          {"cycle": "10", "codename": "Buster", "eol": "2024-06-30"}]
PYTHON = [{"cycle": "3.10", "eol": "2026-10-31"}, {"cycle": "3.1", "eol": True},
          {"cycle": "3.8", "eol": "2024-10-07"}]


class T(unittest.TestCase):
    def test_base_images(self):
        df = "ARG V=3\nFROM --platform=$P python:3.8-slim AS build\nFROM build\nFROM scratch\nFROM node:${V}\nfrom \\\n  debian:buster\n"
        self.assertEqual(list(base_images(df)), ["python:3.8-slim", "debian:buster"])

    def test_parse_ref(self):
        self.assertEqual(parse_ref("docker.io/library/python:3.8@sha256:ab"), ("python", "3.8"))
        self.assertEqual(parse_ref("localhost:5000/app"), ("localhost:5000/app", None))
        self.assertEqual(parse_ref("ubuntu"), ("ubuntu", None))

    def test_match_cycle(self):
        self.assertEqual(match_cycle("3.10.4-slim", PYTHON)["cycle"], "3.10")  # not 3.1
        self.assertEqual(match_cycle("3.8", PYTHON)["cycle"], "3.8")
        self.assertEqual(match_cycle("buster-slim", DEBIAN)["cycle"], "10")
        self.assertEqual(match_cycle("12.5", DEBIAN)["cycle"], "12")
        self.assertIsNone(match_cycle("3.12", PYTHON))

    def test_is_eol(self):
        today = dt.date(2026, 12, 21)
        self.assertTrue(is_eol({"eol": "2024-06-30"}, today))
        self.assertFalse(is_eol({"eol": "2028-06-30"}, today))
        self.assertTrue(is_eol({"eol": True}, today))
        self.assertFalse(is_eol({"eol": False}, today))


if __name__ == "__main__":
    unittest.main()

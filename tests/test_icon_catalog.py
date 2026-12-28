import hashlib
import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


ICONS = Path(__file__).resolve().parents[1] / "icons"
PACK_ID = "reading-room-flow"
ROOT_URL = "https://raw.githubusercontent.com/Noirero/Miyorare-Source-Packs/main/icons/"


class ReadingRoomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packs = json.loads((ICONS / "index.json").read_text(encoding="utf-8"))["packs"]
        cls.pack = next(p for p in cls.packs if p["id"] == PACK_ID)

    def test_slot_coverage_and_installed_preview(self):
        self.assertEqual(1, sum(p["id"] == PACK_ID for p in self.packs))
        self.assertEqual("Model 6 · Alur / Flow", self.pack["name"])
        self.assertIn("Ruang Baca / Reading Room", self.pack["description"])
        reference = next(p for p in self.packs if p["id"] == "rounded")
        slots = {f["key"] for f in reference["files"]}
        keys = [f["key"] for f in self.pack["files"]]
        self.assertEqual(55, len(keys))
        self.assertEqual(55, len(set(keys)))
        self.assertTrue(set(keys) <= slots)
        self.assertEqual(46, len(slots - set(keys)))
        self.assertNotIn("ic_arrow_forward", keys)
        self.assertEqual(
            sorted(keys)[:10],
            ["ic_action_skip", "ic_add", "ic_alert_outline", "ic_app_update", "ic_appearance",
             "ic_auto_stories", "ic_book_page", "ic_chapter_stack", "ic_cloud_sync", "ic_data_privacy"],
        )

    def test_files_and_attribution(self):
        folder = ICONS / PACK_ID
        self.assertEqual("Apache-2.0", self.pack["license"])
        self.assertEqual((folder / "LICENSE").read_text(encoding="utf-8"), self.pack["licenseText"])
        self.assertIn(self.pack["attribution"], (folder / "NOTICE").read_text(encoding="utf-8"))
        sources = self.pack["sourcePaths"]
        self.assertEqual(48, len(set(sources.values())))
        self.assertEqual(set(sources), {p.stem for p in folder.glob("*.svg")})
        self.assertEqual(set(sources), {f["key"] for f in self.pack["files"]})
        total = 0
        for entry in self.pack["files"]:
            key = entry["key"]
            with self.subTest(key=key):
                self.assertRegex(key, r"^ic_[a-z0-9_]+$")
                self.assertRegex(sources[key], r"^icons/(custom-)?material-symbols/src/main/"
                                               r"valkyrieResources/rounded(Filled)?/[a-z0-9_]+\.svg$")
                name = key + ".svg"
                data = (folder / name).read_bytes()
                total += len(data)
                self.assertEqual(ROOT_URL + PACK_ID + "/" + name, entry["url"])
                self.assertEqual(len(data), entry["sizeBytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
                self.assertTrue(data.startswith(b"<svg"))
                self.assertIn(b"SPDX-License-Identifier: Apache-2.0", data)
                self.assertIn(b"Copyright (C) Google LLC", data)
                self.assertIn(b"Modified for Miyorare:", data)
                svg = ET.fromstring(data)
                self.assertEqual("0 0 24 24", svg.get("viewBox"))
                self.assertEqual(["svg", "g", "path"], [e.tag.split("}")[-1] for e in svg.iter()])
                self.assertEqual("matrix(0.025 0 0 0.025 0 24)", svg[0].get("transform"))
                self.assertTrue(svg[0][0].get("d"))
        self.assertEqual(total, self.pack["totalSizeBytes"])

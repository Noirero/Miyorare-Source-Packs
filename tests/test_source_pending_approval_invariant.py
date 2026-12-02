"""Exercise the real approval CLI against isolated Farm snapshots.

The authoritative planner is supplied by the existing control-plane CI Farm
worktree. Generic discovery without that dependency skips this integration suite;
the explicit control-plane invocation requires it.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_source_pending_approval import approval, registry, ready_state, SHA, NEW_SHA

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = os.environ.get("SOURCE_LAB_FAMILY_VALIDATOR")
CANONICAL = "miyorare:inventory-en:EXAMPLE"


@unittest.skipUnless(VALIDATOR, "requires the authoritative Farm planner")
class ApprovalInvariantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.registry = self.root / "source-registry.json"
        self.state = self.root / "pending-worker-state.json"
        self.families = self.root / "parser-families.json"
        self.plan = self.root / "plan.json"
        self.receipt = self.root / "receipt.json"
        self.harness = self.root / "harness"
        self.harness.mkdir()
        self.reg = registry()
        self.worker = ready_state()
        self.reg["scope"] = {"providers": ["uma", "gekkoushi", "keiyoushi"]}
        self.reg["sources"].append({
            "canonicalId": "anchor", "adapterFamily": "madara",
            "providers": ["uma"],
            "compatibilityEnrollment": {"state": "ACTIVE", "parserCoverageRequired": True},
        })
        self.family_data = {
            "schemaVersion": 1,
            "policies": {key: True for key in (
                "declarativeOnboarding", "failClosed", "requireRegistryMembership",
                "duplicateMembershipForbidden", "realParserExecutionRequired",
            )},
            "families": [{
                "id": "anchor", "provider": "uma", "registryAdapterFamily": "madara",
                "providerParserFamily": "fixture", "runner": "gradle-jvm-test",
                "members": [{"canonicalId": "anchor", "testClass": "compatibilityfarm.Anchor"}],
            }],
        }
        self.write_harness("uma/Anchor.kt", "package compatibilityfarm\nclass Anchor\n")
        self.configure_providers(["uma"])

    def configure_providers(self, selected, held=()):
        source = self.reg["sources"][0]
        providers = sorted(set(selected) | set(held))
        self.reg["providerBaselines"] = {p: SHA for p in providers}
        source["providers"] = providers
        source["currentVersion"] = {p: SHA for p in providers}
        source["lastKnownGood"] = {p: SHA for p in providers}
        source["upstreamIdentities"] = {
            p: {"module": "src/en/example"} if p == "keiyoushi" else {"file": "Example.kt"}
            for p in providers
        }
        entry = self.worker["sources"][CANONICAL]
        entry["selectedProviders"] = list(selected)
        entry["testedVersions"] = {p: SHA for p in selected}
        evidence = entry["evidence"]
        evidence["profile"]["memberships"] = [
            {"provider": p, "profilePass": p in selected} for p in providers
        ]
        evidence["parser"]["memberships"] = [{
            "canonicalId": CANONICAL, "provider": p, "status": "PASS",
            "parserExecution": True, "detailsTraversal": True,
            "chapterTraversal": True, "pageExtraction": True,
            "testClass": "compatibilityfarm.AutoLive_" + p + "_example",
            "fqcn": "tsuki.site.example.Example",
        } for p in selected]

    def write_harness(self, relative, content):
        target = self.harness / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def prepare(self):
        entry = self.worker["sources"][CANONICAL]
        entry["evidenceSha256"] = approval.digest(entry["evidence"])
        approval.save(self.registry, self.reg)
        approval.save(self.state, self.worker)
        approval.save(self.families, self.family_data)
        approval.save(self.plan, approval.plan(self.reg, self.worker))

    def snapshot(self):
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*") if p.is_file()}

    def invoke(self):
        return subprocess.run([
            sys.executable, str(ROOT / "tools/source_pending_approval.py"), "apply",
            "--registry", str(self.registry), "--state", str(self.state),
            "--plan", str(self.plan), "--receipt", str(self.receipt),
            "--approved-by", "fixture:149634319", "--approved-at", "2026-10-01T00:00:00Z",
            "--approval-run-id", "42", "--families", str(self.families),
            "--harness-root", str(self.harness), "--validator", VALIDATOR,
        ], capture_output=True, text=True)

    def assert_rejected_without_writes(self, message):
        before = self.snapshot()
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_all_providers_materialize_and_replay_is_rejected(self):
        self.configure_providers(["uma", "gekkoushi", "keiyoushi"])
        self.prepare()
        before = self.snapshot()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        updated, worker, receipt, families = map(approval.load, (
            self.registry, self.state, self.receipt, self.families,
        ))
        self.assertEqual(updated["sources"][0]["compatibilityEnrollment"]["state"], "ACTIVE")
        self.assertEqual(worker["sources"][CANONICAL]["state"], "APPROVED")
        self.assertEqual(receipt["count"], 1)
        self.assertFalse(receipt["publishEligible"])
        self.assertEqual(updated["providerBaselines"], self.reg["providerBaselines"])
        self.assertEqual(updated["sources"][1], self.reg["sources"][1])
        self.assertEqual(families["families"][0], self.family_data["families"][0])
        new = [f for f in families["families"] if f["id"] != "anchor"]
        self.assertEqual({f["provider"] for f in new}, {"uma", "gekkoushi", "keiyoushi"})
        for provider in ("uma", "gekkoushi", "keiyoushi"):
            content = (self.harness / provider / f"AutoLive_{provider}_example.kt").read_text()
            self.assertIn("class AutoLive_" + provider + "_example", content)
            self.assertIn("KeiSource" if provider == "keiyoushi" else "parser.getPages", content)
        for provider in ("uma", "gekkoushi"):
            self.assertTrue((self.harness / provider / "LiveMangaLoaderContext.kt").is_file())
        self.assertEqual((self.harness / "uma/Anchor.kt").read_bytes(), before["harness/uma/Anchor.kt"])
        self.assertEqual(approval.plan(updated, worker)["count"], 0)
        self.assert_rejected_without_writes("approval plan changed")

    def test_partial_approval_preserves_held_provider(self):
        self.configure_providers(["keiyoushi"], held=["uma", "gekkoushi"])
        self.prepare()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        source = approval.load(self.registry)["sources"][0]
        self.assertEqual(source["providers"], ["keiyoushi"])
        self.assertEqual({x["provider"] for x in source["onboardingApproval"]["heldProviders"]},
                         {"uma", "gekkoushi"})
        self.assertEqual(len(approval.load(self.families)["families"]), 2)
        self.assertFalse((self.harness / "gekkoushi").exists())

    def test_existing_active_gap_blocks_without_backfill(self):
        self.reg["sources"].append({
            "canonicalId": "uncovered", "adapterFamily": "madara",
            "providers": ["uma"],
            "compatibilityEnrollment": {"state": "ACTIVE", "parserCoverageRequired": True},
        })
        self.prepare()
        self.assert_rejected_without_writes("ACTIVE registry membership(s) missing")

    def test_late_incomplete_evidence_does_not_write_earlier_harness(self):
        self.configure_providers(["gekkoushi", "uma"])
        del self.worker["sources"][CANONICAL]["evidence"]["parser"]["memberships"][1]["fqcn"]
        self.prepare()
        self.assert_rejected_without_writes("proven parser fqcn missing")

    def test_existing_harness_collision_is_fail_closed(self):
        self.write_harness("uma/AutoLive_uma_example.kt", "different bytes")
        self.prepare()
        self.assert_rejected_without_writes("refusing to overwrite different harness")

    def test_reused_class_collision_is_fail_closed(self):
        self.worker["sources"][CANONICAL]["evidence"]["parser"]["memberships"][0]["testClass"] = "compatibilityfarm.Anchor"
        self.prepare()
        self.assert_rejected_without_writes("harness testClass collision")

    def test_family_id_collision_is_fail_closed(self):
        digest = hashlib.sha256(f"{CANONICAL}|uma".encode()).hexdigest()[:12]
        self.family_data["families"][0]["id"] = "uma-approved-live-" + digest
        self.prepare()
        self.assert_rejected_without_writes("parser family ID collision")

    def test_stale_pin_rejects_without_writes(self):
        self.prepare()
        changed = copy.deepcopy(self.reg)
        changed["providerBaselines"]["uma"] = NEW_SHA
        approval.save(self.registry, changed)
        self.assert_rejected_without_writes("provider baseline moved")

    def test_stale_plan_rejects_without_writes(self):
        self.prepare()
        plan = approval.load(self.plan)
        plan["sources"][0]["adapterFamily"] = "changed"
        approval.save(self.plan, plan)
        self.assert_rejected_without_writes("approval plan changed")

    def test_matching_pending_declaration_and_harness_are_reused(self):
        # Build the exact reusable harness with the real approval engine, then
        # restore PENDING input while retaining its predeclared coverage.
        self.reg["sources"][0]["adapterFamily"] = "madara"
        self.prepare()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        generated = approval.load(self.families)["families"][1]
        self.family_data["families"].append(generated)
        self.prepare()
        before = self.snapshot()
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(approval.load(self.families), self.family_data)
        after = self.snapshot()
        self.assertEqual({k: v for k, v in before.items() if k.startswith("harness/")},
                         {k: v for k, v in after.items() if k.startswith("harness/")})

    def test_invalid_test_class_cannot_create_a_file(self):
        self.worker["sources"][CANONICAL]["evidence"]["parser"]["memberships"][0]["testClass"] = "compatibilityfarm.Bad/Path"
        self.prepare()
        self.assert_rejected_without_writes("invalid evidence testClass")

    def test_duplicate_profile_evidence_is_rejected(self):
        rows = self.worker["sources"][CANONICAL]["evidence"]["profile"]["memberships"]
        rows.append(copy.deepcopy(rows[0]))
        self.prepare()
        self.assert_rejected_without_writes("approved profile membership")

    def test_existing_pending_declaration_conflict_is_not_silently_replaced(self):
        self.reg["sources"][0]["adapterFamily"] = "madara"
        family = copy.deepcopy(self.family_data["families"][0])
        family["id"] = "pending"
        family["members"] = [{"canonicalId": CANONICAL, "testClass": "compatibilityfarm.Old"}]
        self.family_data["families"].append(family)
        self.prepare()
        self.assert_rejected_without_writes("existing parser declaration conflicts")


if __name__ == "__main__":
    if not VALIDATOR or not Path(VALIDATOR).is_file():
        raise SystemExit("SOURCE_LAB_FAMILY_VALIDATOR must point to the Farm planner")
    unittest.main()

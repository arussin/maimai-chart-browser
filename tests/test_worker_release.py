"""Offline Worker-only driver/recorder flows. All identifiers and approvals are invented."""

import json
import os
import shutil
import sys
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_interface_release as tool
from scripts import release_driver as driver
from scripts import run_release_command as runner
from scripts import site_worker, worker_release
from tests import test_release_tools as fixtures


class WorkerFlows(unittest.TestCase):
    replace = fixtures.WorkerOnlyPreparation.replace
    bind_base = fixtures.WorkerOnlyPreparation.bind_base
    write_acceptance = fixtures.WorkerOnlyPreparation.write_acceptance
    write_hosting = fixtures.WorkerOnlyPreparation.write_hosting
    arguments = fixtures.WorkerOnlyPreparation.arguments
    pipeline = fixtures.WorkerOnlyPreparation.pipeline
    capacity_review = fixtures.Acceptance.capacity_review
    VERSION = "66666666-6666-4666-8666-666666666666"

    def setUp(self):
        fixtures.WorkerOnlyPreparation.setUp(self)
        # Only fixture-owned temporary paths bypass repeated Windows redirect probes;
        # file bytes, inventories, archives and subprocess output remain real.
        self.enterContext(patch.object(tool, "checked", new=lambda p: Path(p).absolute()))
        self.enterContext(
            patch.dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0")
        )
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID", None)
        self.release = self.root / "candidate"
        self.live = self.worker["base_version"]
        self.script = self.root / "uploader.py"
        self.script.write_text(
            "import json, pathlib\n"
            "p=pathlib.Path(__file__).with_name('output.json')\n"
            "v=json.loads(p.read_text())\n"
            "print('\\n'.join(v['lines']))\n"
            "raise SystemExit(v.get('code',0))\n",
            encoding="utf-8",
        )

    def prepare(self, kind="interface"):
        args = vars(self.arguments())
        # Capacity proof is covered with a real 20,003-file base in test_release_tools.
        # These bounded flows exercise the real preparation with a smaller free threshold.
        original_hosting = tool.preparation_hosting

        def small_capacity(args, base):
            hosting, context = original_hosting(args, base)
            return hosting, {**context, "files": 20_003}

        self.enterContext(patch.object(tool, "preparation_hosting", side_effect=small_capacity))
        spec = {
            key: str(value) if isinstance(value, Path) else value
            for key, value in args.items()
            if key not in ("base_deployment", "worker") and value is not None
        }
        spec.update(
            kind=kind,
            source=str(Path(__file__).resolve().parents[1]),
            worker={**self.worker, "compatibility_date": "2026-11-27"},
            node=str(Path(sys.executable).resolve()),
            wrangler=str(self.script),
            wrangler_sha256=driver.digest(self.script),
        )
        # Preparation's argparse defaults are not all specification keys.
        for key in ("without_web_analytics",):
            if not spec.get(key):
                spec.pop(key, None)
        if kind == "catalog":
            for key in (
                "base_commit",
                "allow_headers_change",
                "allow_redirects_change",
                "allow_invitation_change",
                "release_date",
            ):
                spec.pop(key, None)
            run = self.pipeline()
            shutil.copytree(self.root / "package", run / "package")
            (run / "registry").mkdir()
            self.replace(run / "registry/inventory.json", {"fictional": True})
            self.replace(run / "attempt.json", {"fictional": True, "implementation": "fixture"})
            ready = tool.read(run / "ready.json")
            ready["attempt_sha256"] = driver.digest(run / "attempt.json")
            self.replace(run / "ready.json", ready)
            spec.update(run=str(run), export_artwork_source=str(self.base / "public"))
        self.spec = spec
        path = self.root / "spec.json"
        self.replace(path, spec)
        driver.prepare(path)
        return driver.load(self.release)[1]

    def fresh_hosting(self, live=None, **changes):
        value = tool.read(self.hosting_path)
        value.update(observed_at=driver.clock().isoformat(), **changes)
        value["worker"]["deployed"] = [{"version_id": live or self.live, "percentage": 100}]
        path = self.root / "fresh.json"
        self.replace(path, value)
        return path

    @property
    def hosting_path(self):
        return self.root / "hosting.json"

    def run_stage(self, stage, *, target=None, code=0, record=True, output=None):
        target = target or self.VERSION
        lines = (
            fixtures.upload_transcript(target)
            if stage == "worker-version"
            else fixtures.deploy_transcript(self.live, target)
        )
        self.replace(
            self.root / "output.json", {"lines": lines if output is None else output, "code": code}
        )
        number = len(list(self.release.glob("command-*.json"))) + 1
        path = self.root / f"{self.release.name}-receipt-{number}.json"
        result = runner.run(
            self.release,
            stage,
            path,
            None if stage == "worker-version" else self.fresh_hosting(),
            echo=False,
        )
        self.assertEqual(result, code)
        if stage != "worker-version" and code == 0:
            self.live = target
        if record:
            self.record(stage, path, target)
        return path

    def checks(self, stage):
        manifest = driver.digest(
            (self.base if stage == "worker-rollback" else self.release) / "public/manifest.json"
        )
        path = self.root / "checks.json"
        self.replace(
            path,
            {
                "passed": True,
                "manifest_sha256": manifest,
                "live_manifest_sha256": manifest,
                "checks": {
                    "browser": True,
                    "comparison": True,
                    "deployment_status": True,
                    "convergence": "60 seconds, last 30 stable; fictional",
                },
            },
        )
        return path

    def record(self, stage, receipt, target=None):
        driver.record(
            self.release,
            stage,
            None,
            self.checks(stage),
            runner.now(),
            "fixture owner",
            target or self.VERSION,
            receipt,
        )

    def approval(self, stage="worker-deploy", *, recovery=False, history=None):
        state = driver.load(self.release)[1]
        binding = worker_release.approval_binding(self.release, state)
        if recovery:
            source, target = worker_release.recovery_source(self.release, state, history)
            latest = worker_release.actions(self.release, state)
            binding.update(
                stage=stage,
                target_version=target if stage == "worker-rollback" else self.VERSION,
                current_version=self.VERSION if stage == "worker-rollback" else target,
                source=source,
                history_check=history,
                previous_action_sha256=driver.digest(worker_release.action_record_path(latest[0]))
                if latest
                else None,
            )
            binding["target_manifest_sha256"] = worker_release.recovery_manifest(
                self.release, state, stage, binding["target_version"], binding
            )
        path = self.root / "approval.json"
        self.replace(
            path,
            {
                **binding,
                "approved_by": "Adam",
                "approved": True,
                "approved_at": runner.now(),
                "evidence": "invented offline approval",
            },
        )
        return path

    def gate(self, stage="worker-deploy", *, recovery=False, history=None):
        driver.command(
            self.release,
            stage,
            self.approval(stage, recovery=recovery, history=history),
            self.fresh_hosting() if recovery else None,
        )

    def forward(self, kind="interface", *, record=True):
        self.prepare(kind)
        self.run_stage("worker-version")
        self.gate()
        return self.run_stage("worker-deploy", record=record)

    def test_interface_and_catalog_flow_restore_without_pages_records(self):
        for kind in ("interface", "catalog"):
            with self.subTest(kind=kind):
                if kind == "catalog":
                    self.release = self.root / "catalog"
                    original = self.arguments
                    self.arguments = lambda original=original: original("catalog")
                    self.live = self.worker["base_version"]
                self.forward(kind)
                value = tool.read(self.release / "worker-deployment.json")
                self.assertEqual(value["schema"], "maimai-worker-deployment-2")
                self.assertEqual(value["rollback_version"], self.worker["base_version"])
                self.assertEqual(value["source_commit"], self.spec["expected_commit"])
                self.assertEqual(driver.status(self.release)["next_gate"], "retain")
                self.assertFalse((self.release / "deployment.json").exists())
                self.assertFalse((self.release / "preview-upload.json").exists())
                archive = self.root / (kind + ".zip")
                driver.retain(self.release, archive, self.root)
                restored = self.root / (kind + "-restored")
                with zipfile.ZipFile(archive) as packed:
                    self.assertFalse(any(p.endswith("/deployment.json") for p in packed.namelist()))
                    packed.extractall(restored)  # noqa: S202 -- our own temporary archive
                base = restored / self.release.name
                self.assertEqual(tool.baseline(base)[1], tool.baseline(self.release)[1])
                site_worker.worker_base(base, {**self.worker, "base_version": self.VERSION})
                self.assertIn("retained archive verified", driver.status(self.release)["complete"])
                retention = self.release / "retention.json"
                saved = retention.read_bytes()
                value = tool.read(retention)
                self.replace(retention, {**value, "latest_action_sha256": "f" * 64})
                with self.assertRaisesRegex(ValueError, "binding changed"):
                    driver.status(self.release)
                retention.write_bytes(saved)

    def test_pages_modes_and_specification_disagreement_are_refused(self):
        self.prepare()
        hosting = tool.read(self.hosting_path)
        self.replace(self.hosting_path, {**hosting, "zone_plan": "Pro Website"})
        path = self.root / "pro-spec.json"
        self.replace(path, {**self.spec, "release": str(self.root / "pro-refused")})
        with self.assertRaises(ValueError):
            driver.prepare(path)
        self.assertFalse((self.root / "pro-refused").exists())
        self.replace(self.hosting_path, hosting)
        for stage in driver.PAGES_STAGES:
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "outside"):
                driver.command(self.release, stage)
            with self.assertRaisesRegex(ValueError, "outside"):
                runner.run(self.release, stage, self.root / "never.json")
            with self.assertRaisesRegex(ValueError, "outside"):
                self.record(stage, self.root / "missing.json")
        state = driver.load(self.release)[1]
        for key, value in (("environment", "staging-rehearsal"), ("release_mode", "both-hosts")):
            modified = {**self.spec, key: value}
            with self.assertRaises(ValueError):
                driver.validate_spec(modified)
        with self.assertRaisesRegex(ValueError, "serve production"):
            driver.validate_spec(
                {**self.spec, "worker": {**self.spec["worker"], "serves_production": False}}
            )
        prepared = tool.read(self.release / "preparation.json")
        with self.assertRaisesRegex(ValueError, "specification"):
            worker_release.preparation(
                self.release, state["spec"], {**prepared, "schema": "maimai-interface-release-1"}
            )
        (self.base / "worker-deployment.json").unlink()
        with self.assertRaises((ValueError, FileNotFoundError)):
            driver.validate_spec(self.spec)

    def test_observation_approval_and_launch_freshness(self):
        self.prepare()
        self.run_stage("worker-version")
        path = self.approval()
        good = tool.read(path)
        for field in good:
            if field in ("approved_at", "evidence"):
                continue
            self.replace(path, {**good, field: "tampered"})
            with self.subTest(field=field), self.assertRaises(ValueError):
                driver.command(self.release, "worker-deploy", path)
        self.replace(path, good)
        driver.command(self.release, "worker-deploy", path)
        for changes in (
            {"zone_plan": "Pro Website"},
            {"environment": "staging-rehearsal"},
            {"zone_id": "f" * 32},
            {"account_id": "f" * 32},
            {"host": "other.example"},
            {"release_mode": "both-hosts"},
            {"zone_name": "other.example"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                driver.runnable(self.release, "worker-deploy", self.fresh_hosting(**changes))
        fresh = self.fresh_hosting()
        plan = driver.runnable(self.release, "worker-deploy", fresh)
        with (
            patch.object(driver, "runnable", return_value=plan),
            patch.object(driver, "clock", return_value=driver.clock() + timedelta(minutes=16)),
            patch.object(runner.subprocess, "Popen") as spawn,
            self.assertRaisesRegex(ValueError, "15 minutes"),
        ):
            runner.run(self.release, "worker-deploy", self.root / "never.json", fresh)
        spawn.assert_not_called()
        receipt = self.run_stage("worker-deploy", record=False)
        good = tool.read(receipt)
        for location in ("worker_observed", "preparation_observed"):
            for field in site_worker.CONTEXT_FIELDS:
                value = json.loads(json.dumps(good))
                value[location][field] = "tampered"
                self.replace(receipt, value)
                with self.subTest(location=location, field=field), self.assertRaises(ValueError):
                    self.record("worker-deploy", receipt)
        self.replace(receipt, good)
        self.record("worker-deploy", receipt)

    def test_recorded_rollback_rollforward_and_second_rollback(self):
        self.forward()
        driver.retain(self.release, self.root / "before-recovery.zip", self.root)
        original_retention = (self.release / "retention.json").read_bytes()
        original = (self.release / "worker-deployment.json").read_bytes()
        for stage, target in (
            ("worker-rollback", self.worker["base_version"]),
            ("worker-deploy", self.VERSION),
            ("worker-rollback", self.worker["base_version"]),
        ):
            self.gate(stage, recovery=True)
            receipt = self.run_stage(stage, target=target, record=False)
            # Same gate permits a retry already at target; a new approval at target does not.
            repeat = self.run_stage(stage, target=target, record=False)
            self.record(stage, repeat, target)
            self.assertEqual((self.release / "worker-deployment.json").read_bytes(), original)
            self.assertEqual(tool.read(receipt)["stage"], stage)
            if stage == "worker-deploy":
                self.assertEqual(driver.status(self.release)["next_gate"], "retain")
                driver.retain(self.release, self.root / "after-recovery.zip", self.root)
                self.assertTrue((self.release / "retention-0001.json").exists())
                self.assertEqual((self.release / "retention.json").read_bytes(), original_retention)
        self.assertEqual(len(list(self.release.glob("worker-action-*-gate.json"))), 3)
        gate = self.release / "worker-action-0001-gate.json"
        original_gate = gate.read_bytes()
        changed = tool.read(gate)
        changed["approval"]["account_id"] = "f" * 32
        self.replace(gate, changed)
        with self.assertRaises(ValueError):
            driver.status(self.release)
        gate.write_bytes(original_gate)
        with self.assertRaises(ValueError):
            driver.retain(self.release, self.root / "rolled-back.zip", self.root)

    def test_unrecorded_success_rollback_wrong_target_and_wrong_live(self):
        self.forward(record=False)
        self.assertFalse((self.release / "worker-deployment.json").exists())
        path = self.approval("worker-rollback", recovery=True)
        good = tool.read(path)
        self.replace(path, {**good, "target_version": "77777777-7777-4777-8777-777777777777"})
        with self.assertRaisesRegex(ValueError, "binding"):
            driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.replace(path, good)
        for live in (self.worker["base_version"], "77777777-7777-4777-8777-777777777777"):
            with self.assertRaises(ValueError):
                driver.command(self.release, "worker-rollback", path, self.fresh_hosting(live))
        driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        with self.assertRaises(ValueError):
            driver.runnable(
                self.release,
                "worker-rollback",
                self.fresh_hosting("77777777-7777-4777-8777-777777777777"),
            )
        self.run_stage("worker-rollback", target=self.worker["base_version"])
        self.assertFalse((self.release / "worker-deployment.json").exists())
        self.gate("worker-deploy", recovery=True)
        self.run_stage("worker-deploy")
        self.assertIn("recovery_record", tool.read(self.release / "worker-deployment.json"))
        self.assertEqual(driver.status(self.release)["next_gate"], "retain")
        self.gate("worker-rollback", recovery=True)
        self.run_stage("worker-rollback", target=self.worker["base_version"])

    def test_interrupted_first_deploy_requires_history_before_rollback(self):
        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        receipt = self.root / "interrupted.json"
        with patch.object(runner.subprocess, "Popen", side_effect=fixtures.CutShort):
            self.assertEqual(
                runner.run(
                    self.release, "worker-deploy", receipt, self.fresh_hosting(), echo=False
                ),
                130,
            )
        self.live = self.VERSION  # The account reading, not a claim from interrupted output.
        with self.assertRaisesRegex(ValueError, "history"):
            self.gate("worker-rollback", recovery=True)
        self.gate(
            "worker-rollback",
            recovery=True,
            history="Invented history check: first deploy replaced the base",
        )
        self.run_stage("worker-rollback", target=self.worker["base_version"])

    def test_failed_and_ambiguous_uploads_cannot_be_recorded(self):
        self.prepare()
        for code, lines in ((1, ["failed"]), (0, ["no version in output"])):
            with self.subTest(code=code):
                receipt = self.run_stage("worker-version", code=code, output=lines, record=False)
                with self.assertRaises(ValueError):
                    self.record("worker-version", receipt)
                self.assertFalse((self.release / "worker-version.json").exists())

    def test_recorded_unexpected_replacement_is_the_rollback_target(self):
        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        other = "77777777-7777-4777-8777-777777777777"
        receipt = self.run_stage(
            "worker-deploy", record=False, output=fixtures.deploy_transcript(other, self.VERSION)
        )
        checks = self.checks("worker-deploy")
        value = tool.read(checks)
        value["checks"]["unexpected_base"] = "Invented history and owner decision for this fixture"
        self.replace(checks, value)
        driver.record(
            self.release,
            "worker-deploy",
            None,
            checks,
            runner.now(),
            "fixture owner",
            self.VERSION,
            receipt,
        )
        state = driver.load(self.release)[1]
        source, target = worker_release.recovery_source(self.release, state, None)
        self.assertEqual(target, other)
        approval = {
            **worker_release.approval_binding(self.release, state),
            "approved_by": "Adam",
            "approved": True,
            "approved_at": runner.now(),
            "evidence": "invented approval",
            "stage": "worker-rollback",
            "target_version": other,
            "current_version": self.VERSION,
            "source": source,
            "previous_action_sha256": None,
            "history_check": "invented retained target check",
            "target_manifest_sha256": driver.digest(self.base / "public/manifest.json"),
        }
        path = self.root / "rollback-approval.json"
        self.replace(path, approval)
        driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.run_stage("worker-rollback", target=other)
        self.assertEqual(tool.read(self.release / "worker-action-0001.json")["version_id"], other)

    def test_capacity_review_from_real_worker_only_driver_records(self):
        from maimai_intelligence.publication_capacity import read_capacity_review

        self.enterContext(patch.object(tool, "raw_file", new=fixtures.bounded_fixture_file))
        extra = self.base / "public/retained"
        extra.mkdir()
        for number in range(20_003 - len(tool.files(self.base / "public"))):
            (extra / f"{number}.txt").write_bytes(b"retained")
        self.bind_base()
        self.write_acceptance()
        self.forward()
        hosting = self.fresh_hosting()
        review = self.root / "review"
        self.capacity_review(hosting, self.release, review, "--worker")
        result = read_capacity_review(review / "review.json", driver.digest(review / "review.json"))
        self.assertEqual(result.receipt()["worker"], self.worker["name"])
        self.assertEqual(result.receipt()["profile"], "workers-paid-100000")
        # A fully rebound legacy schema set must not masquerade as Worker-only.
        state = tool.read(self.release / "driver.json")
        state["schema"] = driver.SCHEMA
        self.replace(self.release / "driver.json", state)
        driver_sha = driver.digest(self.release / "driver.json")
        for name in ("worker-version.json", "worker-deployment.json"):
            value = tool.read(self.release / name)
            value["receipt"]["schema"] = driver.RECEIPT_SCHEMA
            value["receipt"]["bound"]["driver.json"] = driver_sha
            if name == "worker-deployment.json":
                value["schema"] = "maimai-worker-deployment-1"
                version_sha = driver.digest(self.release / "worker-version.json")
                value["worker_version_sha256"] = version_sha
                value["receipt"]["bound"]["worker-version.json"] = version_sha
            self.replace(self.release / name, value)
        with self.assertRaisesRegex(SystemExit, "mode and driver schema"):
            self.capacity_review(hosting, self.release, self.root / "wrong-mode-review", "--worker")

    def test_forward_repeat_preserves_first_receipt_and_requires_its_evidence(self):
        first = self.forward(record=False)
        first_bytes = first.read_bytes()
        repeated = self.run_stage("worker-deploy", record=False)
        with self.assertRaisesRegex(ValueError, "first_attempt_replaced"):
            self.record("worker-deploy", repeated)
        checks = self.checks("worker-deploy")
        value = tool.read(checks)
        value["first_attempt_replaced"] = self.worker["base_version"]
        value["checks"]["repeated_deploy"] = "Invented history matches the retained first receipt"
        self.replace(checks, value)
        driver.record(
            self.release,
            "worker-deploy",
            None,
            checks,
            runner.now(),
            "fixture owner",
            self.VERSION,
            repeated,
        )
        self.assertEqual(first.read_bytes(), first_bytes)
        self.assertEqual(
            tool.read(self.release / "worker-deployment.json")["rollback_version"],
            self.worker["base_version"],
        )


if __name__ == "__main__":
    unittest.main()

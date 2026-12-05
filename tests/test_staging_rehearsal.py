"""Offline staging adapter and shared recorder flows; all identities are invented."""

import json
import shutil
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import release_driver as driver
from scripts import site_worker, staging_rehearsal, worker_release
from tests import test_release_tools as fixtures
from tests import test_staging_site as staging_fixtures
from tests import test_worker_release as flows


class StagingFlows(unittest.TestCase):
    # Reuse the Worker-only fixture cache and real subprocess recorder helpers.
    setUpClass = classmethod(flows.WorkerFlows.setUpClass.__func__)
    replace = flows.WorkerFlows.replace
    bind_base = flows.WorkerFlows.bind_base
    write_acceptance = flows.WorkerFlows.write_acceptance
    write_hosting = flows.WorkerFlows.write_hosting
    arguments = flows.WorkerFlows.arguments
    pipeline = flows.WorkerFlows.pipeline
    capacity_review = flows.WorkerFlows.capacity_review
    fresh_hosting = flows.WorkerFlows.fresh_hosting
    hosting_path = flows.WorkerFlows.hosting_path
    record = flows.WorkerFlows.record
    approval = flows.WorkerFlows.approval
    gate = flows.WorkerFlows.gate
    forward = flows.WorkerFlows.forward
    archive_script = flows.WorkerFlows.archive_script
    VERSION = flows.WorkerFlows.VERSION

    def setUp(self):
        # Windows CI may expose TEMP through an 8.3 alias. Bind fixture records
        # to the same physical directory the real archiver resolves in its child.
        type(self)._fixture_root = self._fixture_root.resolve()
        flows.WorkerFlows.setUp(self)
        self.enterContext(patch.object(staging, "require_own_library", return_value=None))
        self.enterContext(patch.object(staging, "FREE_RESERVE", 0))
        self.enterContext(patch.object(staging, "raw_file", fixtures.bounded_fixture_file))
        self.enterContext(patch.object(staging, "checked", lambda p: Path(p).absolute()))
        self.worker["name"] = staging.STAGING_WORKER
        if self._template is not None:
            self.base = self.root / "staging-base"

    def prepare(self, kind="interface"):
        if self._template is not None and kind == "interface":
            self.spec = tool.read(self.release / "driver.json")["spec"]
            return driver.load(self.release)[1]
        build = self.root / "staging-build"
        if not build.exists():
            staging_fixtures.staging_build(build)
            args = staging_fixtures.StagingSite.arguments(
                self.base,
                self.root / "staging-base",
                build=build,
                **{"--base-commit": "0" * 40, "--release-date": "2026-12-04"},
            )
            staging.prepare(args)
            self.base = args.release
        candidate_build = self.root / "candidate-build"
        if not candidate_build.exists():
            staging_fixtures.staging_build(candidate_build, tag="STAGING2")
        if kind == "catalog":
            shutil.rmtree(self.release)  # Restored, disposable fixture candidate only.
        self.write_hosting()
        hosting = tool.read(self.hosting_path)
        hosting.update(
            environment="staging-rehearsal", host="staging.maimai.party", zone_plan="Pro Website"
        )
        hosting["worker"].update(name=staging.STAGING_WORKER, routes=["staging.maimai.party/*"])
        self.replace(self.hosting_path, hosting)
        proof = self.root / "baseline-checks.json"
        evidence = {
            "environment": "staging-rehearsal",
            "host": staging.STAGING_ORIGIN,
            "worker": staging.STAGING_WORKER,
            "version_id": self.worker["base_version"],
            "preparation_sha256": driver.digest(self.base / "preparation.json"),
            "inventory_sha256": tool.read(self.base / "preparation.json")["inventory_sha256"],
            "manifest_sha256": driver.digest(self.base / "public/manifest.json"),
            "passed": True,
            "observed_at": tool.now().isoformat(),
        }
        for name in ("comparison", "browser"):
            path = self.root / (name + ".json")
            self.replace(path, {"invented": "offline acceptance fixture"})
            evidence[name] = {"path": path.name, "sha256": driver.digest(path)}
        self.replace(proof, evidence)
        spec = {
            "kind": kind,
            "source": str(staging_fixtures.REPO),
            "expected_commit": "0" * 40,
            "base_commit": "0" * 40,
            "release": str(self.release),
            "base_release": str(self.base),
            "release_date": "2026-12-04",
            "release_mode": "worker-only",
            "environment": "staging-rehearsal",
            "hosting_check": str(self.hosting_path),
            "observed_manifest": str(self.base / "public/manifest.json"),
            "staging_browser": str(candidate_build),
            "staging_baseline_checks": str(proof),
            "worker": {**self.worker, "compatibility_date": "2026-12-01"},
            "node": str(Path(sys.executable).resolve()),
            "wrangler": str(self.script),
            "wrangler_sha256": driver.digest(self.script),
        }
        if kind == "catalog":
            run = self.pipeline()
            shutil.copytree(self.root / "package", run / "package")
            (run / "registry").mkdir()
            self.replace(run / "registry/inventory.json", {"fictional": True})
            self.replace(run / "attempt.json", {"fictional": True})
            ready = tool.read(run / "ready.json")
            ready["attempt_sha256"] = driver.digest(run / "attempt.json")
            self.replace(run / "ready.json", ready)
            spec.update(run=str(run), export_artwork_source=str(self.base / "public"))
        self.spec = spec
        self.replace(self.root / "spec.json", spec)
        driver.prepare(self.root / "spec.json")
        return driver.load(self.release)[1]

    def run_stage(self, stage, **kwargs):
        target = kwargs.get("target") or self.VERSION
        kwargs.setdefault(
            "output",
            fixtures.upload_transcript(target, staging.STAGING_WORKER)
            if stage == "worker-version"
            else fixtures.deploy_transcript(self.live, target, staging.STAGING_WORKER),
        )
        return flows.WorkerFlows.run_stage(self, stage, **kwargs)

    def checks(self, stage):
        (self.release / "owner-evidence").mkdir(exist_ok=True)
        path = flows.WorkerFlows.checks(self, stage)
        checks = tool.read(path)
        evidence = {
            "environment": "staging-rehearsal",
            "host": staging.STAGING_ORIGIN,
            "version_id": self.worker["base_version"]
            if stage == "worker-rollback"
            else self.VERSION,
            "inventory_sha256": tool.read(self.release / "driver.json")["inventory_sha256"],
        }
        for name in ("comparison", "browser", "deployment_status", "convergence"):
            relative = "owner-evidence/" + stage + "-" + name + ".json"
            self.replace(self.release / relative, {"fictional": True})
            evidence[name] = {"path": relative, "sha256": driver.digest(self.release / relative)}
        checks["staging_evidence"] = evidence
        self.replace(path, checks)
        return path

    def test_interface_recovery_retention_restore_and_next_base(self):
        self.forward()
        for stage in ("worker-rollback", "worker-deploy", "worker-rollback", "worker-deploy"):
            self.gate(stage, recovery=True)
            self.run_stage(
                stage,
                target=self.worker["base_version"] if stage == "worker-rollback" else self.VERSION,
            )
        target = self.root / "retained.zip"
        try:
            driver.retain(self.release, target, self.root)
        except subprocess.CalledProcessError as error:
            self.fail(error.stderr)
        self.assertEqual(
            tool.read(self.release / "retention.json")["environment"], "staging-rehearsal"
        )
        with zipfile.ZipFile(target) as archive:
            self.assertIn("candidate/staging-waivers.json", archive.namelist())
        # Restore to the exact bound path; no receipt rewriting or path alias assumptions.
        shutil.rmtree(self.release)
        with zipfile.ZipFile(target) as archive:
            archive.extractall(self.root)
        next_spec = {
            **self.spec,
            "base_release": str(self.release),
            "release": str(self.root / "next"),
            "worker": {**self.spec["worker"], "base_version": self.VERSION},
            "observed_manifest": str(self.release / "public/manifest.json"),
            "hosting_check": str(self.fresh_hosting()),
        }
        next_spec.pop("staging_baseline_checks")
        self.replace(self.root / "next-spec.json", next_spec)
        driver.prepare(self.root / "next-spec.json")
        self.assertEqual(
            driver.load(self.root / "next")[1]["spec"]["environment"], "staging-rehearsal"
        )

    def test_catalog_enters_the_same_driver(self):
        self.forward("catalog")
        record = tool.read(self.release / "worker-deployment.json")
        self.assertEqual(record["kind"], "catalog")
        self.assertNotIn("transition_acceptance_sha256", record)
        self.assertIn("staging_waivers_sha256", record)
        driver.retain(self.release, self.root / "catalog.zip", self.root)

    def test_closed_targets_and_production_route_refusal(self):
        state = self.prepare()
        original = tool.read(self.hosting_path)
        for plan in ("Pro Website", "Free Website"):
            changed = {**original, "zone_plan": plan}
            self.replace(self.hosting_path, changed)
            site_worker.checked_hosting(
                self.hosting_path, state["spec"]["worker"], driver.target_host(state), tool.now()
            )
        for route in ("maimai.party/*", "*maimai.party/*", "https://MAIMAI.PARTY/private"):
            changed = json.loads(json.dumps(original))
            changed["worker"]["routes"].append(route)
            self.replace(self.hosting_path, changed)
            with self.assertRaises(ValueError):
                site_worker.checked_hosting(
                    self.hosting_path,
                    state["spec"]["worker"],
                    driver.target_host(state),
                    tool.now(),
                )

    def test_manual_baseline_needs_proof_and_configuration(self):
        self.prepare()
        spec = dict(self.spec)
        spec.pop("staging_baseline_checks")
        with self.assertRaisesRegex(ValueError, "requires staging_baseline_checks"):
            staging_rehearsal.validate_base(spec)
        (self.base / "worker.jsonc").write_text("{}")
        with self.assertRaisesRegex(ValueError, "configuration differs"):
            staging_rehearsal.validate_base(self.spec)

    def test_production_refuses_staging_base_and_waiver_inputs(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "staging site"):
            tool.baseline(self.release)
        spec = {**self.spec, "environment": "production"}
        with self.assertRaisesRegex(ValueError, "Missing or unknown"):
            driver.validate_spec(spec)
        with self.assertRaisesRegex(ValueError, "production environment|staging site"):
            site_worker.production_base(
                self.release,
                tool.read(self.release / "preparation.json"),
                tool.read(self.release / "driver.json"),
            )

    def test_approval_environment_and_waiver_tampering_refused(self):
        self.prepare()
        self.run_stage("worker-version")
        path = self.approval()
        value = tool.read(path)
        value["environment"] = "production"
        self.replace(path, value)
        with self.assertRaisesRegex(ValueError, "binding changed"):
            driver.command(self.release, "worker-deploy", path)
        self.replace(self.release / "staging-waivers.json", {})
        with self.assertRaisesRegex(ValueError, "waivers changed"):
            driver.load(self.release)

    def test_failed_deploy_checks_can_roll_back(self):
        self.forward(record=False)
        with patch.object(self, "checks") as checks:
            path = self.root / "failed-checks.json"
            self.replace(path, {"passed": False})
            checks.return_value = path
            receipt = sorted(self.release.glob("command-*.json"))[-1]
            with self.assertRaisesRegex(ValueError, "Checks did not pass"):
                self.record("worker-deploy", receipt)
        self.gate("worker-rollback", recovery=True)
        self.run_stage("worker-rollback", target=self.worker["base_version"])

    def test_staging_cannot_supply_production_capacity(self):
        self.forward()
        with (
            patch("runpy.run_path", side_effect=flows.small_capacity_review),
            self.assertRaisesRegex(SystemExit, "Only production can supply capacity evidence"),
        ):
            self.capacity_review(
                self.fresh_hosting(), self.release, self.root / "capacity-review", "--worker"
            )

    def test_staging_cannot_be_the_final_both_hosts_transition(self):
        self.forward()
        worker = {**self.worker, "base_version": self.VERSION}
        prepared = tool.read(self.release / "preparation.json")
        acceptance = tool.read(self.acceptance)
        acceptance.update(
            worker=staging.STAGING_WORKER,
            final_both_hosts_driver_sha256=driver.digest(self.release / "driver.json"),
            final_both_hosts_inventory_sha256=prepared["inventory_sha256"],
            final_both_hosts_worker_version=self.VERSION,
        )
        self.replace(self.acceptance, acceptance)
        with self.assertRaisesRegex(ValueError, "Staging cannot supply production transition"):
            site_worker.transition_acceptance(
                self.acceptance, self.release, worker, prepared, tool.now()
            )

    def test_production_retention_and_approval_reject_staging(self):
        self.forward()
        driver.retain(self.release, self.root / "retained.zip", self.root)
        state = driver.load(self.release)[1]
        state["spec"]["environment"] = "production"
        with self.assertRaisesRegex(ValueError, "Staging cannot supply a production release chain"):
            worker_release.capacity_binding(driver, self.release, state)
        # A full chain can reject earlier, while validating its staging observations.
        with self.assertRaises(ValueError):
            worker_release.retentions(driver, self.release, state)
        value = tool.read(self.release / "production-gate.json")["approval"]
        binding = {**value, "environment": "production"}
        for key in ("approved", "approved_by", "approved_at", "evidence"):
            binding.pop(key)
        with self.assertRaisesRegex(ValueError, "binding changed"):
            worker_release.approve(driver, value, binding, value["approved_at"])

    def test_staging_acceptance_requires_files_and_bound_target(self):
        state = self.prepare()
        checks = tool.read(self.checks("worker-version"))
        original = json.loads(json.dumps(checks))
        checks["staging_evidence"]["host"] = "https://maimai.party"
        with self.assertRaisesRegex(ValueError, "target or inventory"):
            staging_rehearsal.check_evidence(
                self.release, state, checks, "worker-version", self.VERSION
            )
        checks = original
        checks["staging_evidence"]["browser"]["sha256"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            staging_rehearsal.check_evidence(
                self.release, state, checks, "worker-version", self.VERSION
            )

    def test_staging_preparation_requires_observed_manifest_and_fresh_base(self):
        self.prepare()
        spec = {**self.spec, "release": str(self.root / "bad")}
        fresh = tool.read(self.hosting_path)
        fresh["live_manifest_sha256"] = "f" * 64
        self.replace(self.hosting_path, fresh)
        self.replace(self.root / "bad-spec.json", spec)
        with self.assertRaisesRegex(ValueError, "Saved manifest must be bound"):
            driver.prepare(self.root / "bad-spec.json")

    def test_upload_and_deploy_interruptions_preserve_attempts(self):
        from scripts import run_release_command as runner

        self.prepare()
        for stage in ("worker-version", "worker-deploy"):
            if stage == "worker-deploy":
                self.run_stage("worker-version")
                self.gate()
            with patch.object(runner.subprocess, "Popen", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    runner.run(
                        self.release,
                        stage,
                        self.root / (stage + "-interrupted.json"),
                        self.fresh_hosting() if stage == "worker-deploy" else None,
                        echo=False,
                    )
            receipt = tool.read(self.root / (stage + "-interrupted.json"))
            self.assertEqual(receipt["outcome"], "started")
        self.live = self.VERSION
        self.gate("worker-rollback", recovery=True, history="invented saved deployment history")
        self.run_stage("worker-rollback", target=self.worker["base_version"])


if __name__ == "__main__":
    unittest.main()

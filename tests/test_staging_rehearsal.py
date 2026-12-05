"""Offline staging adapter and shared recorder flows; all identities are invented."""

import json
import re
import shutil
import subprocess
import sys
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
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
    fixture_settings = flows.WorkerFlows.fixture_settings
    prepared_fixture = flows.WorkerFlows.prepared_fixture
    test_prepared_fixture_restores_template_after_failed_cold_build = (
        flows.WorkerFlows.test_prepared_fixture_restores_template_after_failed_cold_build
    )
    test_prepared_flow_does_not_cache_calling_test_patch = (
        flows.WorkerFlows.test_prepared_flow_does_not_cache_calling_test_patch
    )
    test_prepared_flow_guards_additional_settings = (
        flows.WorkerFlows.test_prepared_flow_guards_additional_settings
    )
    archive_script = flows.WorkerFlows.archive_script
    VERSION = flows.WorkerFlows.VERSION

    def setUp(self):
        # Windows CI may expose TEMP through an 8.3 alias. Bind fixture records
        # to the same physical directory the real archiver resolves in its child.
        type(self)._fixture_root = self._fixture_root.resolve()
        flows.WorkerFlows.setUp(self)
        self.enterContext(patch.object(staging, "require_own_library", return_value=None))
        self.enterContext(patch.object(staging, "FREE_RESERVE", 0))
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
            value = {"invented": "offline acceptance fixture"}
            if name == "comparison":
                from scripts import compare_hosting as comparison

                cases = self.root / "baseline-cases.json"
                comparison.main(
                    [
                        "cases",
                        "--public",
                        str(self.base / "public"),
                        "--inventory",
                        str(self.base / "inventory.json.gz"),
                        "--output",
                        str(cases),
                    ]
                )
                document = tool.read(cases)
                selected = comparison.select_cases(document, "sweep")
                # Offline summary of an invented complete capture, using the real
                # report/coverage writers and the standalone tool's unedited site.
                run = comparison.Run(
                    {"base": staging.STAGING_ORIGIN, "set": "sweep"},
                    {case["name"]: {} for case in selected},
                    {},
                )
                value = comparison.report(
                    [], [], comparison.coverage_of(document, selected, {"host": run})
                )
            self.replace(path, value)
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
            spec.pop("release_date")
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

    def prepared_catalog(self):
        """Reuse the unchanged catalog only as input to subsequent replan checks."""
        return self.prepared_fixture("catalog", lambda fixture: fixture.prepare("catalog"))

    def prepared_flow(self, *, record=True):
        return self.prepared_fixture(
            ("forward", record), lambda fixture: fixture.forward(record=record)
        )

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
        required = (
            ("comparison", "browser")
            if stage == "worker-version"
            else ("comparison", "deployment_status", "convergence")
        )
        for name in required:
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

    def catalog_candidate(self, *, version=None, date="2026-12-04"):
        """Rebuild a real ready fixture; retain its full browser history for planning."""
        from maimai_intelligence import public_release
        from maimai_intelligence.lab import build_lab

        run = Path(self.spec["run"])
        if version:
            browser = self.root / (version + "-browser")
            package = run / "package"
            build_lab(package, browser, catalog_version=version)
            manifest = tool.read(browser / "manifest.json")
            old = tool.read(run / "browser/manifest.json")
            manifest["releases"].extend(old["releases"])
            self.replace(browser / "manifest.json", manifest)
            for entry in old["releases"]:
                for reference in (entry, entry["integration"]):
                    path = browser / reference["path"]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes((run / "browser" / reference["path"]).read_bytes())
            shutil.rmtree(run / "browser")  # Disposable fixture input only.
            browser.rename(run / "browser")
        shutil.rmtree(run / "public")  # Rebuild the disposable fixture candidate.
        public_release.build_public_release(
            run / "browser",
            run / "public",
            previous_public=self.base / "public",
            release_date=date,
        )
        ready = tool.read(run / "ready.json")
        ready.update(
            catalog_version=tool.read(run / "public/manifest.json")["default"],
            base_catalog_version=tool.read(self.base / "public/manifest.json")["default"],
            files=tool.inventory(run / "public"),
        )
        ready["previous_public"]["inputs"]["files"]["manifest.json"] = tool.fingerprint(
            (self.base / "public/manifest.json").read_bytes()
        )
        ready["release"]["release_date"] = date
        self.replace(run / "ready.json", ready)
        return run

    def reprepare_catalog(self, name="replanned"):
        spec = {**self.spec, "release": str(self.root / name)}
        self.replace(self.root / (name + ".json"), spec)
        driver.prepare(self.root / (name + ".json"))
        self.assertFalse(list((self.root / name).glob("catalog-planning-*")))
        return self.root / name

    def test_catalog_new_version_and_multiple_catalog_base(self):
        self.prepared_catalog()
        run = self.catalog_candidate(version="fixture-v2")
        before = staging_fixtures.tree(run)
        self.release = self.reprepare_catalog()
        self.spec = driver.load(self.release)[1]["spec"]
        self.assertEqual(staging_fixtures.tree(run), before)
        self.assertEqual(len(tool.read(self.release / "public/manifest.json")["releases"]), 2)
        self.assertEqual(
            len(tool.read(self.release / "planner-input/manifest.json")["releases"]), 1
        )
        self.run_stage("worker-version")
        self.gate()
        self.run_stage("worker-deploy")
        self.spec = self.next_spec()
        self.spec["hosting_check"] = str(
            self.fresh_hosting(
                live_manifest_sha256=driver.digest(self.release / "public/manifest.json")
            )
        )
        self.base = self.release
        next_run = self.root / "next-run"
        shutil.copytree(run, next_run)
        self.spec["run"] = str(next_run)
        self.catalog_candidate(version="fixture-v3")
        next_before = staging_fixtures.tree(next_run)
        release = self.reprepare_catalog("third")
        self.assertEqual(len(tool.read(release / "public/manifest.json")["releases"]), 3)
        self.assertEqual(staging_fixtures.tree(run), before)
        self.assertEqual(staging_fixtures.tree(next_run), next_before)

    def test_catalog_earlier_ready_date(self):
        self.prepared_catalog()
        self.catalog_candidate(date="2026-12-03")
        release = self.reprepare_catalog()
        self.assertEqual(
            tool.read(release / "preparation.json")["metadata_changes"]["release_date"],
            "2026-12-03",
        )

    def test_catalog_rejects_specification_date(self):
        self.prepared_catalog()
        with self.assertRaisesRegex(ValueError, "Missing or unknown release inputs"):
            driver.validate_spec({**self.spec, "release_date": "2026-12-04"})

    def test_interface_requires_specification_date(self):
        self.prepare()
        spec = {key: value for key, value in self.spec.items() if key != "release_date"}
        with (
            patch.object(staging_rehearsal, "validate_base") as validate_base,
            self.assertRaisesRegex(ValueError, "Missing or unknown release inputs"),
        ):
            driver.validate_spec(spec)
        validate_base.assert_not_called()

    def test_interface_rejects_invalid_specification_date_before_base_validation(self):
        self.prepare()
        for value in (
            None,
            "",
            True,
            20261204,
            [],
            {},
            "20261204",
            "2026-2-04",
            "2026-02-30",
            "2026-13-04",
            "2026-12-04T00:00:00Z",
        ):
            with (
                self.subTest(release_date=value),
                patch.object(staging_rehearsal, "validate_base") as validate_base,
                self.assertRaises(ValueError),
            ):
                driver.validate_spec({**self.spec, "release_date": value})
            validate_base.assert_not_called()

    def catalog_sitemap_difference(self, damage):
        self.prepared_catalog()
        run = Path(self.spec["run"])
        path = run / "public/sitemap-pages.xml"
        raw = path.read_bytes()
        changed = re.sub(rb"<lastmod>[^<]+</lastmod>", b"<lastmod>2026-12-01</lastmod>", raw)
        if damage:
            changed = changed.replace(b"<loc>", b"<loc>invented/")
        self.assertNotEqual(raw, changed)
        path.write_bytes(changed)
        ready = tool.read(run / "ready.json")
        ready["files"][path.name] = tool.fingerprint(changed)
        self.replace(run / "ready.json", ready)
        if damage:
            with self.assertRaisesRegex(ValueError, "sitemap content"):
                self.reprepare_catalog()
        else:
            self.reprepare_catalog()

    def test_catalog_added_redirects(self):
        self.prepared_catalog()
        run = Path(self.spec["run"])
        changed = (run / "public/_redirects").read_bytes() + b"/songs/invented-old /en/ 301\n"
        release = self.replan_redirects(changed)
        metadata = tool.read(release / "preparation.json")["metadata_changes"]
        self.assertFalse(metadata["allow_redirects_change"])
        self.assertEqual(
            (release / "public/_redirects").read_bytes(), (run / "public/_redirects").read_bytes()
        )

    def test_catalog_existing_export_media_must_match(self):
        from maimai_intelligence import export_artwork, public_release

        self.prepared_catalog()
        run = Path(self.spec["run"])
        name = "media/fictional-export.webp"
        path = run / "public" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"invented candidate export media")
        ready = tool.read(run / "ready.json")
        ready["files"][name] = tool.fingerprint(path.read_bytes())
        self.replace(run / "ready.json", ready)
        with (
            patch.object(
                export_artwork, "read_export_artwork_manifest", return_value={"assets": {name: {}}}
            ),
            patch.object(
                public_release,
                "read_export_artwork_assets",
                return_value={name: b"invented different replanned media"},
            ),
            self.assertRaisesRegex(ValueError, "Unexpected difference from the candidate"),
        ):
            self.reprepare_catalog()

    def test_catalog_refuses_generated_redirect_block(self):
        from maimai_intelligence.hosting_addresses import compose_redirects

        self.prepared_catalog()
        run = Path(self.spec["run"])
        path = run / "public/_redirects"
        changed = compose_redirects(path.read_text("utf-8"), ["/invented /en/ 301"]).encode()
        with self.assertRaisesRegex(ValueError, "planner wrote a generated redirect block"):
            self.replan_redirects(changed)

    def replan_redirects(self, changed):
        from maimai_intelligence import public_release

        run = Path(self.spec["run"])
        path = run / "public/_redirects"
        path.write_bytes(changed)
        ready = tool.read(run / "ready.json")
        ready["files"]["_redirects"] = tool.fingerprint(changed)
        self.replace(run / "ready.json", ready)
        original = public_release.plan_public_release

        def generated(*args, **kwargs):
            plan = original(*args, **kwargs)
            return replace(plan, assets={**plan.assets, "_redirects": changed})

        with patch.object(public_release, "plan_public_release", side_effect=generated):
            return self.reprepare_catalog()

    def next_spec(self):
        spec = {
            **self.spec,
            "base_release": str(self.release),
            "release": str(self.root / "next"),
            "worker": {**self.spec["worker"], "base_version": self.VERSION},
            "observed_manifest": str(self.release / "public/manifest.json"),
            "hosting_check": str(self.fresh_hosting()),
        }
        spec.pop("staging_baseline_checks", None)
        return spec

    def test_catalog_is_the_next_rehearsal_base(self):
        self.forward("catalog")
        spec = self.next_spec()
        spec.update(
            kind="interface", base_commit=spec["expected_commit"], release_date="2026-12-04"
        )
        spec.pop("run")
        spec.pop("export_artwork_source")
        self.replace(self.root / "next.json", spec)
        driver.prepare(self.root / "next.json")
        self.assertEqual(driver.load(self.root / "next")[1]["spec"]["kind"], "interface")
        self.assertNotIn(
            "manual-baseline-lineage", tool.read(self.root / "next/staging-waivers.json")
        )

    def test_unedited_standalone_baseline_is_accepted(self):
        self.prepare()
        before = staging_fixtures.tree(self.base)
        staging_rehearsal.validate_base(self.spec)
        self.assertEqual(staging_fixtures.tree(self.base), before)
        self.assertIn("manual-baseline-lineage", tool.read(self.release / "staging-waivers.json"))

    def test_default_hosting_rejects_valid_staging_pro(self):
        self.prepare()
        site_worker.worker_only_hosting(
            self.hosting_path, self.worker, tool.now(), environment="staging-rehearsal"
        )
        with self.assertRaisesRegex(ValueError, "environment differs"):
            site_worker.worker_only_hosting(self.hosting_path, self.worker, tool.now())

    def test_direct_production_preparation_rejects_staging_hosting(self):
        self.prepare()
        args = SimpleNamespace(
            release_mode="worker-only",
            environment="production",
            worker=self.worker,
            hosting_check=self.hosting_path,
            transition_acceptance=self.acceptance,
            observed_manifest=self.base / "public/manifest.json",
        )
        with self.assertRaisesRegex(ValueError, "environment differs"):
            tool.preparation_hosting(args, self.base, kind="interface")

    def test_validate_base_requires_fixed_worker_first(self):
        self.prepare()
        spec = {**self.spec, "worker": {**self.spec["worker"], "name": "maimai-party-site"}}
        with self.assertRaisesRegex(ValueError, "Staging Worker name required"):
            staging_rehearsal.validate_base(spec)

    def test_rehearsal_marker_without_build_receipt(self):
        self.prepare()
        (self.release / "planner-input/staging-build.json").unlink()
        self.assertTrue(tool.is_staging_site(self.release))

    def test_manual_waiver_on_second_base_refused(self):
        self.prepared_flow()
        spec = self.next_spec()
        spec["staging_baseline_checks"] = self.spec["staging_baseline_checks"]
        with self.assertRaisesRegex(ValueError, "cannot use the manual baseline waiver"):
            staging_rehearsal.validate_base(spec)

    def test_saved_manifest_bytes_must_equal_base(self):
        self.prepare()
        saved = self.root / "saved-manifest.json"
        saved.write_bytes(tool.raw_file(self.base / "public/manifest.json") + b"\n")
        hosting = tool.read(self.hosting_path)
        hosting["live_manifest_sha256"] = driver.digest(saved)
        self.replace(self.hosting_path, hosting)
        args = SimpleNamespace(**{**self.spec, "observed_manifest": saved})
        with self.assertRaisesRegex(ValueError, "Saved staging manifest differs"):
            staging_rehearsal.prepare(args)

    def test_staging_prepare_refuses_production_hosting(self):
        self.prepare()
        hosting = tool.read(self.hosting_path)
        hosting["environment"] = "production"
        self.replace(self.hosting_path, hosting)
        with self.assertRaisesRegex(ValueError, "environment differs"):
            staging_rehearsal.prepare(SimpleNamespace(**self.spec))

    def evidence_refusal(self, consumer, damage):
        self.prepare()
        receipt = self.run_stage("worker-version", record=False)
        path = self.checks("worker-version")
        checks = tool.read(path)
        if consumer == "status":
            driver.record(
                self.release,
                "worker-version",
                None,
                path,
                driver.clock().isoformat(),
                "fixture owner",
                self.VERSION,
                receipt,
            )
        reference = checks["staging_evidence"]["browser"]
        if damage == "escape":
            reference["path"] = "owner-evidence/../../browser.json"
        elif damage == "missing":
            (self.release / reference["path"]).unlink()
        else:
            (self.release / reference["path"]).write_bytes(b"later overwrite")
        if consumer == "status":
            record = tool.read(self.release / "worker-version.json")
            record["checks"] = checks
            self.replace(self.release / "worker-version.json", record)
            with self.assertRaises((ValueError, FileNotFoundError)):
                driver.status(self.release)
        else:
            self.replace(path, checks)
            with self.assertRaises((ValueError, FileNotFoundError)):
                driver.record(
                    self.release,
                    "worker-version",
                    None,
                    path,
                    driver.clock().isoformat(),
                    "fixture owner",
                    self.VERSION,
                    receipt,
                )

    def later_evidence_refusal(self, stage, consumer, damage):
        receipt = self.prepared_flow(record=False)
        target = self.VERSION
        if stage == "worker-rollback":
            self.record("worker-deploy", receipt)
            self.live = self.VERSION
            self.gate(stage, recovery=True)
            target = self.worker["base_version"]
            receipt = self.run_stage(stage, target=target, record=False)
        checks = self.checks(stage)
        if consumer == "status":
            driver.record(
                self.release,
                stage,
                None,
                checks,
                driver.clock().isoformat(),
                "fixture owner",
                target,
                receipt,
            )
        reference = tool.read(checks)["staging_evidence"]["comparison"]
        path = self.release / reference["path"]
        if damage == "missing":
            path.unlink()
        else:
            path.write_bytes(b"invented overwritten evidence")
        with self.assertRaises((ValueError, FileNotFoundError)):
            if consumer == "status":
                driver.status(self.release)
            else:
                driver.record(
                    self.release,
                    stage,
                    None,
                    checks,
                    driver.clock().isoformat(),
                    "fixture owner",
                    target,
                    receipt,
                )

    def hosting_shape_refusal(self, value):
        self.prepare()
        self.replace(self.hosting_path, value)
        with self.assertRaisesRegex(ValueError, "hosting.*object"):
            staging_rehearsal.validate_base(self.spec)

    def base_record_refusal(self, damage):
        self.prepared_flow()
        spec = self.next_spec()
        if damage == "digest":
            path = self.release / "worker-version.json"
            path.write_bytes(path.read_bytes() + b"\n")
        else:
            self.replace(self.release / (damage + ".json"), [])
            if damage == "worker-version":
                deployment = tool.read(self.release / "worker-deployment.json")
                deployment["worker_version_sha256"] = driver.digest(
                    self.release / "worker-version.json"
                )
                self.replace(self.release / "worker-deployment.json", deployment)
        with self.assertRaisesRegex(
            ValueError, "record.*object|deployment must be an object|Worker version.*digest"
        ):
            staging_rehearsal.validate_base(spec)

    def baseline_refusal(self, change):
        self.prepare()
        proof_path = Path(self.spec["staging_baseline_checks"])
        proof = tool.read(proof_path)
        expected = "Manual baseline checks differ"
        if change == "extra-key":
            proof["unexpected"] = True
        elif change == "not-object":
            proof = []
        elif change in ("worker-version.json", "production-gate.json", "unrelated"):
            self.replace(self.base / change, {})
            expected = "partial driver records"
        elif change in ("absolute", "escape", "tampered"):
            reference = proof["browser"]
            if change == "absolute":
                reference["path"] = str(self.root / "browser.json")
            elif change == "escape":
                folder = self.root / "confined-checks"
                folder.mkdir()
                for name in ("comparison", "browser"):
                    shutil.copyfile(self.root / proof[name]["path"], folder / proof[name]["path"])
                proof_path = folder / "checks.json"
                self.spec["staging_baseline_checks"] = str(proof_path)
                self.replace(proof_path, proof)
                staging_rehearsal.validate_base(self.spec)

                reference["path"] = "../browser.json"
            else:
                (self.root / reference["path"]).write_bytes(b"tampered")
            expected = "Unsafe|relative|evidence changed|path"
        elif change == "before-deployment":
            proof["observed_at"] = "2020-01-01T00:00:00+00:00"
            expected = "predate"
        elif change == "preparation-worker":
            prepared = tool.read(self.base / "preparation.json")
            prepared["worker"] = "maimai-party-site"
            self.replace(self.base / "preparation.json", prepared)
            proof["preparation_sha256"] = driver.digest(self.base / "preparation.json")
            expected = "Baseline Worker differs"
        elif change in ("base-browser-page", "browser-manifest"):
            prepared = tool.read(self.base / "preparation.json")
            if change == "base-browser-page":
                prepared["pages"]["of_those_starting_the_base_browser"] = 1
                expected = "pages starting the base browser"
            else:
                path = self.base / "planner-input/staging-build.json"
                build = tool.read(path)
                build["staging_manifest_sha256"] = "a" * 64
                self.replace(path, build)
                prepared["staging_browser"]["receipt_sha256"] = driver.digest(path)
                expected = "Staging browser receipt differs"
            self.replace(self.base / "preparation.json", prepared)
            proof["preparation_sha256"] = driver.digest(self.base / "preparation.json")
        else:
            report_path = self.root / proof["comparison"]["path"]
            report = tool.read(report_path)
            expected = "Baseline comparison"
            if change == "comparison-failed":
                report["passed"] = False
            elif change == "comparison-unexplained":
                report["unexplained"] = 1
            elif change == "comparison-inventory":
                report["coverage"]["release"]["sha256"] = "a" * 64
            elif change == "comparison-sample":
                report["coverage"]["hosts"]["host"]["set"] = "sample"
            elif change == "comparison-origin":
                report["coverage"]["hosts"]["host"]["base"] = "https://maimai.party"
            elif change == "comparison-partial":
                report["coverage"]["hosts"]["host"]["rows"] -= 1
            elif change == "comparison-pair":
                report["coverage"]["hosts"]["candidate"] = report["coverage"]["hosts"].pop("host")
            else:
                raise AssertionError(change)
            self.replace(report_path, report)
            proof["comparison"]["sha256"] = driver.digest(report_path)
        self.replace(proof_path, proof)
        with self.assertRaisesRegex(ValueError, expected):
            staging_rehearsal.validate_base(self.spec)

    def test_reused_base_rechecks_waivers(self):
        self.prepared_flow()
        spec = self.next_spec()
        self.replace(self.release / "staging-waivers.json", {})
        with self.assertRaisesRegex(ValueError, "waivers changed"):
            staging_rehearsal.validate_base(spec)

    def test_reused_base_rechecks_baseline_evidence(self):
        self.prepared_flow()
        spec = self.next_spec()
        (self.release / "staging-baseline-browser").write_bytes(b"changed retained baseline")
        with self.assertRaisesRegex(ValueError, "Retained baseline evidence changed"):
            staging_rehearsal.validate_base(spec)

    def reused_evidence_refusal(self, stage):
        self.prepared_flow()
        spec = self.next_spec()
        name = "worker-version.json" if stage == "worker-version" else "worker-deployment.json"
        record = tool.read(self.release / name)
        reference = record["checks"]["staging_evidence"]["comparison"]
        (self.release / reference["path"]).write_bytes(b"changed after retention")
        with self.assertRaisesRegex(ValueError, "evidence changed"):
            staging_rehearsal.validate_base(spec)

    def evidence_shape_refusal(self, change):
        state = self.prepare()
        checks = tool.read(self.checks("worker-version"))
        if change == "checks-list":
            checks = []
        elif change == "evidence-list":
            checks["staging_evidence"] = []
        else:
            checks["staging_evidence"]["extra"] = {"path": "outside", "sha256": "a" * 64}
        with self.assertRaisesRegex(ValueError, "object|fields"):
            staging_rehearsal.check_evidence(
                self.release, state, checks, "worker-version", self.VERSION
            )

    def route_refusal(self, consumer):
        self.prepare()
        if consumer == "record":
            receipt = self.prepared_flow(record=False)
            value = tool.read(receipt)
            snapshot = next(
                path
                for path in worker_release.command_paths(self.release)
                if tool.read(path) == value
            )
            value["worker_observed"]["worker"]["routes"].append("maimai.party/*")
            self.replace(receipt, value)
            # The recorder retains the same receipt twice. Keep those copies equal
            # so only the observation's production route can cause the refusal.
            self.replace(snapshot, value)
        elif consumer == "runnable":
            self.run_stage("worker-version")
            self.gate()
        hosting = tool.read(self.hosting_path)
        hosting["worker"]["routes"].append("maimai.party/*")
        self.replace(self.hosting_path, hosting)
        with self.assertRaisesRegex(ValueError, "route that reaches production"):
            if consumer == "prepare":
                self.replace(
                    self.root / "route-spec.json", {**self.spec, "release": str(self.root / "bad")}
                )
                driver.prepare(self.root / "route-spec.json")
            elif consumer == "runnable":
                driver.runnable(self.release, "worker-deploy", self.hosting_path)
            else:
                self.record("worker-deploy", receipt)

    def target_refusal(self, field, value):
        state = self.prepare()
        hosting = tool.read(self.hosting_path)
        if field == "worker":
            hosting["worker"]["name"] = value
        else:
            hosting[field] = value
        self.replace(self.hosting_path, hosting)
        with self.assertRaisesRegex(ValueError, "differs|supported|another Worker"):
            site_worker.checked_hosting(
                self.hosting_path, state["spec"]["worker"], driver.target_host(state), tool.now()
            )

    def test_cut_short_upload_cannot_be_recorded(self):
        from scripts import run_release_command as runner

        self.prepare()
        receipt = self.root / "cut-short-upload.json"
        with patch.object(runner.subprocess, "Popen", side_effect=fixtures.CutShort):
            self.assertEqual(runner.run(self.release, "worker-version", receipt, echo=False), 130)
        self.assertEqual(tool.read(receipt)["outcome"], "interrupted")
        with self.assertRaisesRegex(ValueError, "not recorded as completed"):
            self.record("worker-version", receipt)

    def test_cut_short_deploy_recovers_with_history(self):
        from scripts import run_release_command as runner

        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        receipt = self.root / "cut-short-deploy.json"
        with patch.object(runner.subprocess, "Popen", side_effect=fixtures.CutShort):
            self.assertEqual(
                runner.run(
                    self.release, "worker-deploy", receipt, self.fresh_hosting(), echo=False
                ),
                130,
            )
        self.assertEqual(tool.read(receipt)["outcome"], "interrupted")
        self.live = self.VERSION
        self.gate(
            "worker-rollback",
            recovery=True,
            history="Invented history: interrupted deploy replaced base",
        )
        self.run_stage("worker-rollback", target=self.worker["base_version"])

    def test_interface_refuses_export_artwork_input(self):
        self.prepare()
        spec = {**self.spec, "export_artwork_source": str(self.base / "public")}
        with self.assertRaisesRegex(ValueError, "Missing or unknown"):
            driver.validate_spec(spec)

    def test_catalog_refuses_policy_optins_and_invalid_commit(self):
        self.prepared_catalog()
        for field in ("allow_headers_change", "allow_redirects_change", "allow_invitation_change"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, "Missing or unknown"):
                    driver.validate_spec({**self.spec, field: True})
        with self.assertRaisesRegex(ValueError, "full commit SHA"):
            driver.validate_spec({**self.spec, "base_commit": "invalid"})

    def test_staging_folder_refused_by_production_worker_base(self):
        self.prepared_flow()
        worker = {**self.worker, "name": "maimai-party-site", "base_version": self.VERSION}
        with self.assertRaisesRegex(
            ValueError, "^A Worker-only base must explicitly record its production environment$"
        ):
            site_worker.worker_base(self.release, worker, kind="interface")

    def test_production_base_refused_by_validate_base(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "must be a staging site"):
            staging_rehearsal.validate_base({**self.spec, "base_release": str(self.root / "base")})

    def production_spec(self):
        spec = {
            key: value
            for key, value in self.spec.items()
            if key not in ("staging_baseline_checks", "staging_browser", "release_date")
        }
        spec.update(
            environment="production",
            transition_acceptance=str(self.acceptance),
            base_release=str(self.root / "base"),
            release=str(self.root / "production-candidate"),
            worker={**spec["worker"], "name": "maimai-party-site"},
        )
        hosting = tool.read(self.hosting_path)
        hosting.update(
            environment="production",
            host="maimai.party",
            zone_plan="Free Website",
            live_manifest_sha256=driver.digest(self.root / "base/public/manifest.json"),
        )
        hosting["worker"].update(name="maimai-party-site", routes=["maimai.party/*"])
        self.replace(self.root / "production-hosting.json", hosting)
        spec["hosting_check"] = str(self.root / "production-hosting.json")
        spec["observed_manifest"] = str(self.root / "base/public/manifest.json")
        return spec

    def test_driver_prepare_refuses_rehearsal_base(self):
        self.prepared_flow()
        spec = self.production_spec()
        # Establish that every specification input is admitted with the retained
        # production fixture, then change just the base folder.
        driver.validate_spec(spec)
        tool.preparation_hosting(
            SimpleNamespace(**{**spec, "worker": driver.preparation_worker(spec)}),
            Path(spec["base_release"]),
            kind=spec["kind"],
        )
        spec["base_release"] = str(self.release)
        path = self.root / "production-spec.json"
        self.replace(path, spec)
        with self.assertRaisesRegex(
            ValueError, "^A Worker-only base must explicitly record its production environment$"
        ):
            driver.prepare(path)

    def test_production_hosting_cannot_turn_rehearsal_into_capacity(self):
        self.prepared_flow()
        hosting = tool.read(self.fresh_hosting())
        hosting.update(environment="production", host="maimai.party", zone_plan="Free Website")
        hosting["worker"].update(name="maimai-party-site", routes=["maimai.party/*"])
        self.replace(self.hosting_path, hosting)
        with self.assertRaisesRegex(
            SystemExit, "not at the version the live release folder records"
        ):
            self.capacity_review(
                self.hosting_path, self.release, self.root / "production-review", "--worker"
            )

    def test_baseline_copy_uses_the_bytes_validated(self):
        self.prepare()
        proof = Path(self.spec["staging_baseline_checks"])
        original = tool.read(proof)
        browser_path = proof.parent / original["browser"]["path"]
        before = browser_path.read_bytes()
        assemble = staging.prepare

        def race(args, **kwargs):
            browser_path.write_bytes(b"changed after validation")
            return assemble(args, **kwargs)

        spec = {**self.spec, "release": str(self.root / "snapshot-candidate")}
        self.replace(self.root / "snapshot-spec.json", spec)
        with patch.object(staging, "prepare", side_effect=race):
            driver.prepare(self.root / "snapshot-spec.json")
        self.assertEqual(
            (self.root / "snapshot-candidate/staging-baseline-browser").read_bytes(), before
        )

    def test_catalog_plan_refusals(self):
        self.prepared_catalog()
        run = Path(self.spec["run"])
        ready_path = run / "ready.json"
        original = tool.read(ready_path)
        _, browser, receipt = staging.staging_browser(self.spec["staging_browser"])
        for index, (key, value, message) in enumerate(
            (
                ("status", "blocked", "not ready"),
                ("base_catalog_version", "another", "another staging base"),
                ("implementation_hash", "a" * 64, "source differs"),
                ("attempt_sha256", "a" * 64, "attempt changed"),
                ("catalog_version", "another", "versions differ"),
            )
        ):
            with self.subTest(key=key):
                self.replace(ready_path, {**original, key: value})
                args = SimpleNamespace(**self.spec)
                with self.assertRaisesRegex(ValueError, message):
                    staging.catalog_plan(
                        args, self.base, self.root / f"replan-{index}", browser, receipt
                    )
        self.replace(ready_path, original)

    def test_catalog_replan_refuses_lost_or_changed_candidate_bytes(self):
        self.prepared_catalog()
        run = Path(self.spec["run"])
        ready_path = run / "ready.json"
        original = tool.read(ready_path)
        _, browser, receipt = staging.staging_browser(self.spec["staging_browser"])
        for index, name in enumerate(("candidate-extra.json", "robots.txt", "manifest.json")):
            path = run / "public" / name
            old = path.read_bytes() if path.exists() else None
            if name == "manifest.json":
                self.replace(path, {**json.loads(old), "invented": True})
            else:
                path.write_bytes(b"invented changed candidate bytes")
            ready = json.loads(json.dumps(original))
            ready["files"][name] = tool.fingerprint(path.read_bytes())
            self.replace(ready_path, ready)
            with self.subTest(name=name):
                with self.assertRaisesRegex(
                    ValueError, "lost a candidate path|Unexpected difference|Staging replan changed"
                ):
                    staging.catalog_plan(
                        SimpleNamespace(**self.spec),
                        self.base,
                        self.root / f"changed-{index}",
                        browser,
                        receipt,
                    )
            if old is None:
                path.unlink()
            else:
                path.write_bytes(old)
        self.replace(ready_path, original)

    def test_catalog_keeps_planner_sitemap_dates(self):
        self.prepared_catalog()
        spec = {**self.spec, "release": str(self.root / "catalog-dates")}
        self.replace(self.root / "catalog-dates.json", spec)
        with patch.object(
            tool, "finalize_sitemap_dates", side_effect=AssertionError("interface dating")
        ):
            driver.prepare(self.root / "catalog-dates.json")
        run = Path(self.spec["run"])
        for name in ("sitemap.xml", "sitemap-pages.xml"):
            self.assertEqual(
                (self.root / "catalog-dates/public" / name).read_bytes(),
                (run / "public" / name).read_bytes(),
            )

    def test_catalog_artwork_paths_and_completeness(self):
        from maimai_intelligence import export_artwork

        self.prepared_catalog()
        args = SimpleNamespace(**self.spec)
        _, browser, receipt = staging.staging_browser(self.spec["staging_browser"])
        name = "media/fictional-export.webp"
        # The escaped-path case exercises containment after resolution. Actual
        # filesystem redirect rejection is exercised separately below.
        for index, damage in enumerate(("relative", "escaped", "missing")):
            chosen = "../fictional-export.webp" if damage == "relative" else name
            checked = staging.checked

            def redirected(path, damage=damage, checked=checked):
                if damage == "escaped" and Path(path).name == "fictional-export.webp":
                    return self.root / "outside.webp"
                return checked(path)

            with (
                self.subTest(damage=damage),
                patch.object(
                    export_artwork,
                    "read_export_artwork_manifest",
                    return_value={"assets": {chosen: {}}},
                ),
                patch.object(staging, "checked", side_effect=redirected),
                self.assertRaisesRegex(
                    ValueError,
                    "Invalid artifact path|Export media escaped|Export artwork is incomplete",
                ),
            ):
                staging.catalog_plan(
                    args, self.base, self.root / f"artwork-{index}", browser, receipt
                )

    def test_catalog_artwork_refuses_filesystem_redirects(self):
        import stat

        from maimai_intelligence import export_artwork

        self.prepared_catalog()
        _, browser, receipt = staging.staging_browser(self.spec["staging_browser"])
        name = "media/fictional-export.webp"
        target = Path(self.spec["export_artwork_source"]) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fictional artwork")
        lstat = Path.lstat
        with (
            fixtures.fixture_files(),
            patch.object(
                export_artwork,
                "read_export_artwork_manifest",
                return_value={"assets": {name: {}}},
            ),
            patch.object(
                Path,
                "lstat",
                autospec=True,
                side_effect=lambda path: (
                    SimpleNamespace(st_mode=stat.S_IFLNK) if path == target else lstat(path)
                ),
            ),
            self.assertRaisesRegex(ValueError, "Filesystem redirects"),
        ):
            staging.catalog_plan(
                SimpleNamespace(**self.spec),
                self.base,
                self.root / "redirected-artwork",
                browser,
                receipt,
            )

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
        self.prepared_flow(record=False)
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
        self.prepared_flow()
        with (
            patch("runpy.run_path", side_effect=flows.small_capacity_review),
            self.assertRaisesRegex(SystemExit, "Only production can supply capacity evidence"),
        ):
            self.capacity_review(
                self.fresh_hosting(), self.release, self.root / "capacity-review", "--worker"
            )

    def test_staging_cannot_be_the_final_both_hosts_transition(self):
        self.prepared_flow()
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
        self.prepared_flow()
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

    def test_not_started_upload_and_deploy(self):
        from scripts import run_release_command as runner

        self.prepare()
        for stage in ("worker-version", "worker-deploy"):
            if stage == "worker-deploy":
                self.run_stage("worker-version")
                self.gate()
            receipt = self.root / (stage + "-not-started.json")
            with patch.object(runner.subprocess, "Popen", side_effect=OSError("invented failure")):
                self.assertEqual(
                    runner.run(
                        self.release,
                        stage,
                        receipt,
                        self.fresh_hosting() if stage == "worker-deploy" else None,
                        echo=False,
                    ),
                    127,
                )
            self.assertEqual(tool.read(receipt)["outcome"], "not-started")
            with self.assertRaisesRegex(ValueError, "not recorded as completed"):
                self.record(stage, receipt)


def refusal_case(method, *args):
    def test(self):
        getattr(self, method)(*args)

    return test


for consumer in ("record", "status"):
    for stage in ("worker-deploy", "worker-rollback"):
        for damage in ("missing", "overwritten"):
            setattr(
                StagingFlows,
                f"test_{consumer}_{stage.replace('-', '_')}_{damage}",
                refusal_case("later_evidence_refusal", stage, consumer, damage),
            )
    for damage in ("missing", "escape", "overwritten"):
        setattr(
            StagingFlows,
            f"test_{consumer}_evidence_{damage}",
            refusal_case("evidence_refusal", consumer, damage),
        )
for label, value in (("file", []), ("worker", {"worker": []})):
    setattr(
        StagingFlows, "test_hosting_shape_" + label, refusal_case("hosting_shape_refusal", value)
    )
for damage in ("digest", "worker-version", "worker-deployment"):
    setattr(
        StagingFlows,
        "test_base_record_" + damage.replace("-", "_"),
        refusal_case("base_record_refusal", damage),
    )
for damage in (False, True):
    setattr(
        StagingFlows,
        "test_catalog_sitemap_" + ("content" if damage else "dates"),
        refusal_case("catalog_sitemap_difference", damage),
    )
for change in (
    "extra-key",
    "not-object",
    "worker-version.json",
    "production-gate.json",
    "unrelated",
    "absolute",
    "escape",
    "tampered",
    "before-deployment",
    "preparation-worker",
    "base-browser-page",
    "browser-manifest",
    "comparison-failed",
    "comparison-unexplained",
    "comparison-inventory",
    "comparison-sample",
    "comparison-origin",
    "comparison-partial",
    "comparison-pair",
):
    setattr(
        StagingFlows,
        "test_baseline_" + change.replace("-", "_").replace(".", "_"),
        refusal_case("baseline_refusal", change),
    )
for stage in ("worker-version", "worker-deploy"):
    setattr(
        StagingFlows,
        "test_reused_" + stage.replace("-", "_") + "_evidence",
        refusal_case("reused_evidence_refusal", stage),
    )
for change in ("checks-list", "evidence-list", "extra"):
    setattr(
        StagingFlows,
        "test_evidence_" + change.replace("-", "_"),
        refusal_case("evidence_shape_refusal", change),
    )

for consumer in ("prepare", "runnable", "record"):
    setattr(
        StagingFlows, "test_production_route_" + consumer, refusal_case("route_refusal", consumer)
    )
for field, value in (
    ("host", "maimai.party"),
    ("worker", "maimai-party-site"),
    ("zone_name", "staging.maimai.party"),
    ("release_mode", "both-hosts"),
    ("zone_plan", "Unknown plan"),
):
    setattr(
        StagingFlows, "test_staging_target_" + field, refusal_case("target_refusal", field, value)
    )


if __name__ == "__main__":
    unittest.main()

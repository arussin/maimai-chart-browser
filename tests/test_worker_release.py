"""Offline Worker-only driver/recorder flows. All identifiers and approvals are invented."""

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import release_driver as driver
from scripts import run_release_command as runner
from scripts import site_worker, worker_release
from tests import test_release_tools as fixtures
from tests.release_fixture_snapshot import FixtureTree


def small_capacity_review(path, *, run_name):
    """Execute the real script with only its free threshold reduced for small fixtures."""
    source = Path(path).read_text().replace("DEFAULT_FILES = 20_000", "DEFAULT_FILES = 1")
    namespace = {"__name__": run_name, "__file__": str(path)}
    exec(compile(source, str(path), "exec"), namespace)  # noqa: S102 -- trusted local fixture
    return namespace


class WorkerFlows(unittest.TestCase):
    replace = fixtures.WorkerOnlyPreparation.replace
    bind_base = fixtures.WorkerOnlyPreparation.bind_base
    write_acceptance = fixtures.WorkerOnlyPreparation.write_acceptance
    write_hosting = fixtures.WorkerOnlyPreparation.write_hosting
    arguments = fixtures.WorkerOnlyPreparation.arguments
    pipeline = fixtures.WorkerOnlyPreparation.pipeline
    capacity_review = fixtures.Acceptance.capacity_review
    VERSION = "66666666-6666-4666-8666-666666666666"

    @classmethod
    def setUpClass(cls):
        # Prepare once; restore the complete fixture at the same paths for each test.
        # Only catalog/preparation-specific tests build again. No receipt rebinding or
        # mock preparation is needed, and each flow still validates real bytes.
        # CI uses an installed wheel; fixture source binding is deliberately local.
        bound = Path(__file__).resolve().parents[1] / "src/maimai_intelligence/public_release.py"
        cls.enterClassContext(patch.object(driver, "loaded_library", return_value=bound))
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls._fixture_root = Path(directory.name).resolve()
        cls._template = None
        cls._variants = {}
        fixture = cls()
        try:
            fixture.setUp()
            fixture.prepare()
            cls._template = FixtureTree.read(cls._fixture_root)
            cls._settings = fixture.fixture_settings()
        finally:
            fixture.doCleanups()

    def setUp(self):
        if self._template is not None:
            self._template.restore(self._fixture_root)
            self._prepared_fixture = True
        fixtures.WorkerOnlyPreparation.setUp(self)
        # Only fixture-owned temporary paths bypass repeated Windows redirect probes;
        # file bytes, inventories, archives and subprocess output remain real.
        self.enterContext(fixtures.fixture_files(bypass_paths=True))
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

    def prepare(self, kind="interface", *, transition=False):
        if self._template is not None and kind == "interface":
            self.enterContext(patch.object(tool, "DEFAULT_FILES", 1))
            state = driver.load(self.release)[1]
            self.spec = state["spec"]
            return state
        if kind == "catalog" and self.release.exists():
            shutil.rmtree(self.release)  # Only the restored temporary fixture candidate.
        args = vars(self.arguments())
        # Exact free-capacity boundaries use inventory-only fixtures elsewhere.
        self.enterContext(patch.object(tool, "DEFAULT_FILES", 1))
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
            if not transition:
                self.bind_base(
                    schema="maimai-interface-release-2",
                    release_mode="worker-only",
                    environment="production",
                    transition_acceptance_sha256=driver.digest(self.acceptance),
                )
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
        binding = worker_release.approval_binding(driver, self.release, state)
        if recovery:
            source, target = worker_release.recovery_source(driver, self.release, state, history)
            latest = worker_release.actions(driver, self.release, state)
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
                driver, self.release, state, stage, binding["target_version"], binding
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

    def fixture_settings(self):
        return tool.encoded(
            {
                "base": str(self.base),
                "release": str(self.release),
                "worker": self.worker,
                "live": self.live,
                "acceptance": str(self.acceptance),
                "hosting": str(self.hosting),
                "script": str(self.script),
                "VERSION": self.VERSION,
            }
        )

    def prepared_fixture(self, name, build):
        # Only reuse setup from the exact original tree and Python settings. A
        # changed input, another release or a later flow always takes the real path.
        # Module patches and environment overrides are not seen by this guard;
        # a test that applies them before this call must use the real forward().
        if (
            self.fixture_settings() != self._settings
            or FixtureTree.read(self.root) != self._template
        ):
            return build(self)
        if name not in self._variants:
            fixture = type(self)()
            try:
                fixture.setUp()
                result = build(fixture)
                self._variants[name] = (
                    FixtureTree.read(fixture.root),
                    tool.encoded(fixture.spec),
                    fixture.live,
                    copy.deepcopy(result),
                )
            except BaseException:
                self._template.restore(self.root)
                raise
            finally:
                fixture.doCleanups()
        tree, spec, live, result = self._variants[name]
        tree.restore(self.root)
        self.spec = json.loads(spec)
        self.live = live
        return copy.deepcopy(result)

    def prepared_flow(self, *, record=True):
        """A real forward flow, shared only as setup for downstream refusal tests."""
        self.enterContext(patch.object(tool, "DEFAULT_FILES", 1))
        return self.prepared_fixture(
            ("forward", record), lambda fixture: fixture.forward(record=record)
        )

    def test_first_worker_only_catalog_is_refused_by_driver(self):
        with self.assertRaisesRegex(ValueError, "interface transition before a catalog release"):
            self.prepare("catalog", transition=True)
        self.assertFalse(self.release.exists())

    def test_prepared_flow_does_not_cache_calling_test_patch(self):
        with (
            patch.object(type(self), "_variants", {}),
            patch.object(self, "forward", return_value={"test-local": True}) as local,
        ):
            first = self.prepared_flow()
            local.assert_not_called()
            self.assertIsInstance(first, Path)
            self.assertTrue(first.is_file())
            later = type(self)()
            try:
                later.setUp()
                with (
                    patch.object(later, "forward", side_effect=AssertionError("cache miss")),
                    patch.object(later, "prepare", side_effect=AssertionError("pre-check prepare")),
                ):
                    self.assertEqual(later.prepared_flow(), first)
                    self.assertTrue(first.is_file())
                    self.assertEqual(later.live, self.VERSION)
                    self.assertEqual(later.spec, self.spec)
            finally:
                later.doCleanups()

    def test_prepared_fixture_restores_template_after_failed_cold_build(self):
        for error in (ValueError("partial build"), KeyboardInterrupt()):
            with (
                self.subTest(error=type(error).__name__),
                patch.object(type(self), "_variants", {}),
            ):

                def build(fixture, error=error):
                    shutil.rmtree(fixture.release)
                    (fixture.root / "partial").mkdir()
                    (fixture.root / "partial" / "receipt.json").write_text("partial")
                    raise error

                with self.assertRaises(type(error)) as raised:
                    self.prepared_fixture("failed", build)
                self.assertIs(raised.exception, error)
                self.assertEqual(FixtureTree.read(self.root), self._template)
                self.assertEqual(self._variants, {})

    def test_prepared_flow_guards_additional_settings(self):
        variants = {
            ("forward", True): (
                FixtureTree((), ((Path("cached"), b"must not restore"),)),
                b"{}",
                "cached-live",
                {"cached": True},
            )
        }
        for name in ("acceptance", "hosting", "script", "VERSION"):
            value = "changed" if name == "VERSION" else self.root / "changed"
            with (
                self.subTest(setting=name),
                patch.object(type(self), "_variants", copy.deepcopy(variants)),
                patch.object(self, name, value),
                patch.object(self, "forward", return_value={"direct": name}) as forward,
            ):
                self.assertEqual(self.prepared_flow(), {"direct": name})
                forward.assert_called_once_with(record=True)
                self.assertEqual(FixtureTree.read(self.root), self._template)
                self.assertEqual(self._variants, variants)

    def forward(self, kind="interface", *, record=True):
        self.prepare(kind)
        self.run_stage("worker-version")
        self.gate()
        return self.run_stage("worker-deploy", record=record)

    def archive_script(self, release=None):
        target = self.root / "direct.zip"
        if target.exists():
            target.unlink()
        return subprocess.run(  # noqa: S603 -- local offline script, invented fixtures
            [
                sys.executable,
                "-B",
                str(Path(tool.__file__).with_name("retain_release_state.py")),
                str(release or self.release),
                str(target),
                "--root",
                str(self.root),
            ],
            cwd=self.root,
            env={k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_path_archiver_without_pythonpath_and_legacy_errors(self):
        # The both-hosts path must remain stdlib-only even with no project imports available.
        both = self.root / "both"
        (both / "public").mkdir(parents=True)
        (both / "planner-input").mkdir()
        (both / "inventory.json.gz").write_bytes(b"fixture")
        missing = self.archive_script(both)
        self.assertEqual(
            missing.stderr.strip(), "Not a complete release folder; missing preparation.json"
        )
        self.replace(both / "preparation.json", {})
        self.replace(both / "deployment.json", {})
        result = self.archive_script(both)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("schema", json.loads(result.stdout))
        self.forward()
        result = self.archive_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["schema"], "maimai-release-retention-2")
        moved = self.root / "moved"
        shutil.copytree(self.release, moved)
        result = self.archive_script(moved)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Release moved", result.stderr)
        self.replace(self.release / "worker-action-0001.json", {})
        result = self.archive_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no matching gate", result.stderr)

    def test_first_effective_deploy_attempts_recover_through_recorder(self):
        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        for outcome in ("not-started", "failed", "started", "unreadable"):
            with self.subTest(outcome=outcome):
                self.live = self.worker["base_version"]
                for path in self.release.glob("*.json"):
                    if (
                        path.name.startswith(("command-", "worker-action-"))
                        and path.name != "command-0001.json"
                    ):
                        path.unlink()
                for path in self.root.glob("candidate-receipt-*.json"):
                    if path.name != "candidate-receipt-1.json":
                        path.unlink()
                if outcome == "not-started":
                    with patch.object(runner.subprocess, "Popen", side_effect=OSError("fixture")):
                        code = runner.run(
                            self.release,
                            "worker-deploy",
                            self.root / "not-started.json",
                            self.fresh_hosting(),
                            echo=False,
                        )
                    self.assertEqual(code, 127)
                else:
                    first = self.run_stage(
                        "worker-deploy",
                        code=1 if outcome == "failed" else 0,
                        output=["unreadable"] if outcome == "unreadable" else None,
                        record=False,
                    )
                    if outcome == "started":
                        value = tool.read(first)
                        value.update(outcome="started", observed={})
                        for key in ("finished_at", "exit_code", "seconds", "output_lines"):
                            value.pop(key, None)
                        self.replace(self.release / "command-0002.json", value)
                if outcome in ("failed", "not-started"):
                    self.run_stage("worker-deploy", record=False)
                self.live = self.VERSION
                source, _ = worker_release.first_deploy(self.release)
                self.assertEqual(
                    source.name,
                    "command-0003.json" if outcome == "not-started" else "command-0002.json",
                )
                if outcome != "not-started":
                    with self.assertRaisesRegex(ValueError, "explicit deployment history"):
                        self.gate("worker-rollback", recovery=True)
                self.gate(
                    "worker-rollback",
                    recovery=True,
                    history=None
                    if outcome == "not-started"
                    else "Invented account history confirms the base",
                )
                self.run_stage("worker-rollback", target=self.worker["base_version"])
                self.assertEqual(
                    tool.read(self.release / "worker-action-0001.json")["version_id"],
                    self.worker["base_version"],
                )
        (self.release / "command-0002.json").unlink()
        with self.assertRaisesRegex(ValueError, "Command sequence has a gap"):
            worker_release.first_deploy(self.release)

    def test_orphan_deleted_gate_and_rollback_history_are_refused(self):
        self.prepared_flow()
        state = driver.load(self.release)[1]
        orphan = self.release / "worker-action-0001.json"
        self.replace(orphan, {})
        for action in (
            lambda: worker_release.actions(driver, self.release, state),
            lambda: driver.status(self.release),
            lambda: driver.retain(self.release, self.root / "bad.zip", self.root),
        ):
            with self.assertRaisesRegex(ValueError, "no matching gate"):
                action()
        orphan.unlink()
        self.gate("worker-rollback", recovery=True)
        self.run_stage("worker-rollback", target=self.worker["base_version"])
        (self.release / "worker-action-0001-gate.json").unlink()
        for remove_record in (False, True):
            if remove_record:
                orphan.unlink()
            message = "no recovery gates" if remove_record else "no matching gate"
            for action in (
                lambda: driver.status(self.release),
                lambda: driver.retain(self.release, self.root / "bad.zip", self.root),
            ):
                with self.assertRaisesRegex(ValueError, message):
                    action()
            result = self.archive_script()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)

    def test_recovered_deployment_rejects_recursive_source(self):
        self.prepared_flow(record=False)
        self.gate("worker-rollback", recovery=True)
        self.run_stage("worker-rollback", target=self.worker["base_version"])
        self.gate("worker-deploy", recovery=True)
        self.run_stage("worker-deploy")
        path = self.release / "worker-action-0001-gate.json"
        value = tool.read(path)
        value["approval"]["source"]["record"] = "worker-deployment.json"
        self.replace(path, value)
        with self.assertRaisesRegex(ValueError, "Approval binding changed"):
            driver.status(self.release)

    def test_second_rollback_cannot_hide_its_deleted_gate_and_record(self):
        self.prepared_flow()
        for stage, target in (
            ("worker-rollback", self.worker["base_version"]),
            ("worker-deploy", self.VERSION),
            ("worker-rollback", self.worker["base_version"]),
        ):
            self.gate(stage, recovery=True)
            self.run_stage(stage, target=target)
        (self.release / "worker-action-0003-gate.json").unlink()
        (self.release / "worker-action-0003.json").unlink()
        for action in (
            lambda: driver.status(self.release),
            lambda: driver.retain(self.release, self.root / "bad.zip", self.root),
        ):
            with self.assertRaisesRegex(ValueError, "missing recovery gate"):
                action()
        result = self.archive_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing recovery gate", result.stderr)

    def test_malformed_recovery_records_raise_value_error(self):
        self.prepared_flow(record=False)
        state = driver.load(self.release)[1]
        recorded = self.release / "worker-deployment.json"
        for value in (None, 1, [], "invalid"):
            self.replace(recorded, value)
            with (
                self.subTest(record=value),
                self.assertRaisesRegex(ValueError, "deployment record"),
            ):
                worker_release.recovery_source(driver, self.release, state, None)
        recorded.unlink()
        path = self.release / "command-0002.json"
        original = tool.read(path)
        for observed in (None, 1, [], "invalid", {**original["observed"], "replaced": [None]}):
            self.replace(path, {**original, "observed": observed})
            with self.subTest(observed=observed), self.assertRaises(ValueError):
                worker_release.recovery_source(driver, self.release, state, None)

    def test_not_started_deploy_must_have_no_execution_evidence(self):
        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        with patch.object(runner.subprocess, "Popen", side_effect=OSError("fixture")):
            self.assertEqual(
                runner.run(
                    self.release,
                    "worker-deploy",
                    self.root / "not-started.json",
                    self.fresh_hosting(),
                    echo=False,
                ),
                127,
            )
        self.run_stage("worker-deploy", record=False)
        path = self.release / "command-0002.json"
        original = tool.read(path)
        for field, value in (("exit_code", 0), ("observed", {"deployed": {}}), ("output_lines", 1)):
            self.replace(path, {**original, field: value})
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "execution evidence"),
            ):
                worker_release.first_deploy(self.release)
        path.write_text(json.dumps(original), encoding="utf-8")
        self.assertEqual(worker_release.first_deploy(self.release)[0].name, "command-0003.json")

    def test_recovery_approval_follows_latest_forward_attempt(self):
        self.prepare()
        self.run_stage("worker-version")
        self.gate()
        first = self.run_stage("worker-deploy", code=1, record=False)
        later = self.run_stage(
            "worker-deploy",
            record=False,
            output=fixtures.deploy_transcript("77777777-7777-4777-8777-777777777777", self.VERSION),
        )
        history = "Invented history confirms the base after both attempts"
        path = self.approval("worker-rollback", recovery=True, history=history)
        approval = tool.read(path)
        self.assertEqual(approval["target_version"], self.worker["base_version"])
        self.assertEqual(
            worker_release.recovery_after(driver, self.release, approval["source"]),
            tool.read(later)["finished_at"],
        )
        self.replace(path, {**approval, "approved_at": tool.read(first)["finished_at"]})
        with self.assertRaisesRegex(ValueError, "Approval predates checked evidence"):
            driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.replace(path, approval)
        driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.run_stage("worker-rollback", target=self.worker["base_version"])

    def test_every_retention_is_bound_and_requires_new_recovery(self):
        self.prepared_flow()
        first = self.root / "first.zip"
        driver.retain(self.release, first, self.root)
        with self.assertRaisesRegex(ValueError, "new recorded recovery"):
            driver.retain(self.release, self.root / "duplicate.zip", self.root)
        self.assertFalse((self.root / "duplicate.zip").exists())
        self.gate("worker-rollback", recovery=True)
        self.run_stage("worker-rollback", target=self.worker["base_version"])
        self.gate("worker-deploy", recovery=True)
        self.run_stage("worker-deploy")
        driver.retain(self.release, self.root / "second.zip", self.root)
        original = self.release / "retention.json"
        numbered = self.release / "retention-0001.json"
        self.assertEqual(tool.read(numbered)["previous_retention_sha256"], driver.digest(original))
        self.assertEqual(len(driver.status(self.release)["records"]), 2)
        for path, field, bad, message in (
            (original, "environment", "staging", "Retention binding changed"),
            (original, "latest_action_sha256", "f" * 64, "Retained recovery binding changed"),
            (numbered, "previous_retention_sha256", "f" * 64, "Retention binding changed"),
            (numbered, "latest_action_sha256", None, "new recorded recovery"),
        ):
            saved = path.read_bytes()
            self.replace(path, {**tool.read(path), field: bad})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
                driver.status(self.release)
            with self.assertRaisesRegex(ValueError, message):
                driver.retain(self.release, self.root / "bad.zip", self.root)
            result = self.archive_script()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            path.write_bytes(saved)
        saved = original.read_bytes()
        value = tool.read(original)
        for field in ("archive", "archive_sha256"):
            for bad in (None, [], 1, "missing"):
                changed = {**value, field: bad}
                if bad == "missing":
                    changed.pop(field)
                self.replace(original, changed)
                with (
                    self.subTest(field=field, bad=bad),
                    self.assertRaisesRegex(ValueError, "archive fields"),
                ):
                    driver.status(self.release)
        original.write_bytes(saved)
        saved = first.read_bytes()
        first.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "Retained archive changed"):
            driver.status(self.release)
        first.unlink()
        with self.assertRaisesRegex(ValueError, "archive is missing"):
            driver.status(self.release)
        first.write_bytes(saved)

    def test_mode_schema_and_upload_hosting_refusals(self):
        state = self.prepare()
        for action in (
            lambda: driver.command(self.release, "worker-version", hosting=self.fresh_hosting()),
            lambda: driver.runnable(self.release, "worker-version", self.fresh_hosting()),
        ):
            with self.assertRaisesRegex(ValueError, "Worker upload"):
                action()
        self.run_stage("worker-version")
        self.gate()
        legacy = self.fresh_hosting(schema="maimai-hosting-check-2")
        with self.assertRaisesRegex(ValueError, "schema-3 hosting"):
            driver.runnable(self.release, "worker-deploy", legacy)
        receipt = self.run_stage("worker-deploy", record=False)
        good = tool.read(receipt)
        bad = json.loads(json.dumps(good))
        bad["worker_observed"]["schema"] = "maimai-hosting-check-2"
        self.replace(receipt, bad)
        self.replace(self.release / "command-0002.json", bad)
        with self.assertRaisesRegex(ValueError, "schema-3 observation"):
            self.record("worker-deploy", receipt)
        self.replace(receipt, good)
        self.replace(self.release / "command-0002.json", good)
        approval = self.approval("worker-rollback", recovery=True)
        with self.assertRaisesRegex(ValueError, "schema-3 hosting"):
            driver.command(
                self.release,
                "worker-rollback",
                approval,
                self.fresh_hosting(schema="maimai-hosting-check-2"),
            )
        # Isolate the common driver's mode dispatch from unrelated both-hosts records.
        both = {
            **state,
            "schema": driver.SCHEMA,
            "spec": {**state["spec"], "release_mode": "both-hosts"},
        }
        with patch.object(driver, "load", return_value=(self.release, both, {}, {})):
            with self.assertRaisesRegex(ValueError, "does not take --approval in both-hosts"):
                driver.command(self.release, "worker-deploy", approval)
            with self.assertRaisesRegex(ValueError, "outside the selected release mode"):
                driver.command(self.release, "worker-rollback")
        invalid = {**state["spec"]["worker"], "extra": True}
        with self.assertRaisesRegex(ValueError, "takes exactly: .*zone_id"):
            driver.validate_worker(invalid, mode="worker-only")

    def test_retained_forward_records_are_revalidated(self):
        self.prepared_flow()
        for name, field, bad, message in (
            ("transition-acceptance.json", "approved_by", "other", "Transition acceptance changed"),
            (
                "worker-version.json",
                "version_id",
                "77777777-7777-4777-8777-777777777777",
                "output does not name this version",
            ),
            ("production-gate.json", "command", [], "Production gate changed"),
            (
                "worker-deployment.json",
                "rollback_version",
                "77777777-7777-4777-8777-777777777777",
                "Worker deployment binding changed",
            ),
        ):
            path = self.release / name
            original = path.read_bytes()
            self.replace(path, {**tool.read(path), field: bad})
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                driver.status(self.release)
            path.write_bytes(original)

    def test_hosting_path_is_checked_and_recovery_gate_uses_one_time(self):
        import stat
        from types import SimpleNamespace

        self.prepared_flow()
        approval = self.approval("worker-rollback", recovery=True)
        hosting = self.fresh_hosting()
        original_lstat = Path.lstat

        def lstat(path):
            if Path(path) == hosting:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            return original_lstat(path)

        with (
            self.subTest(entry="command"),
            fixtures.fixture_files(),
            patch.object(Path, "lstat", autospec=True, side_effect=lstat),
        ):
            with self.assertRaisesRegex(ValueError, "Filesystem redirects"):
                driver.command(self.release, "worker-rollback", approval, hosting)
        state = driver.load(self.release)[1]
        edge = driver.moment(tool.read(hosting)["observed_at"]) + timedelta(minutes=15)
        with (
            patch.object(driver, "not_ahead"),
            patch.object(driver, "clock", side_effect=[edge, edge + timedelta(seconds=1)]) as clock,
        ):
            worker_release.command(
                driver, self.release, state, "worker-rollback", approval, hosting
            )
        self.assertEqual(clock.call_count, 1)
        gate = tool.read(self.release / "worker-action-0001-gate.json")
        self.assertEqual(gate["created_at"], site_worker.stamp(edge))
        with (
            self.subTest(entry="runnable"),
            fixtures.fixture_files(),
            patch.object(Path, "lstat", autospec=True, side_effect=lstat),
        ):
            with self.assertRaisesRegex(ValueError, "Filesystem redirects"):
                worker_release.runnable(
                    driver, self.release, state, "worker-rollback", hosting, edge
                )

    def test_production_specification_date_remains_optional(self):
        self.prepare()
        spec = {key: value for key, value in self.spec.items() if key != "release_date"}
        for date_input in ({}, {"release_date": None}, {"release_date": "2026-12-04"}):
            with self.subTest(date_input=date_input):
                result = driver.validate_spec({**spec, **date_input})
                self.assertEqual("release_date" in result, "release_date" in date_input)
                self.assertEqual(result.get("release_date"), date_input.get("release_date"))

    def test_capacity_time_hash_profile_and_retained_evidence(self):
        from maimai_intelligence import publication_capacity

        real_read = publication_capacity.read_capacity_review
        real_prepare = data.prepare
        started = driver.clock()
        preparation_checks = []

        def slow_prepare(args):
            before = read.call_count
            real_prepare(args)
            preparation_checks.extend(
                call
                for call in read.call_args_list[before:]
                if Path(call.args[0]) == Path(args.run) / "capacity/review.json"
            )
            clock.return_value = started + timedelta(days=2)

        with (
            patch.object(publication_capacity, "read_capacity_review", wraps=real_read) as read,
            patch.object(driver, "clock", return_value=started) as clock,
            patch.object(data, "prepare", side_effect=slow_prepare),
        ):
            state = self.prepare("catalog")
        prepared = tool.read(self.release / "preparation.json")
        self.assertEqual(state["capacity_checked_at"], prepared["capacity_checked_at"])
        self.assertEqual(len(preparation_checks), 1)
        checked_at = preparation_checks[0].kwargs["now"]
        self.assertEqual(driver.moment(prepared["capacity_checked_at"]), checked_at)
        self.assertLess(checked_at, clock.return_value)
        self.run_stage("worker-version")
        with patch.object(driver, "clock", return_value=checked_at + timedelta(days=2)):
            worker_release.approval_binding(driver, self.release, state)
        for field, value in (
            ("capacity_checked_at", (checked_at - timedelta(hours=1)).isoformat()),
            ("capacity_review_sha256", "f" * 64),
        ):
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "Capacity preparation binding changed"),
            ):
                worker_release.approval_binding(driver, self.release, {**state, field: value})
        review_path = self.release / "capacity/review.json"
        review = real_read(review_path, state["capacity_review_sha256"], now=checked_at)
        wrong_profile = SimpleNamespace(
            profile=SimpleNamespace(name="pages-paid-100000"), receipt=review.receipt
        )
        with patch.object(publication_capacity, "read_capacity_review", return_value=wrong_profile):
            with self.assertRaisesRegex(ValueError, "Capacity profile differs"):
                worker_release.approval_binding(driver, self.release, state)
        for path in sorted((self.release / "capacity").iterdir()):
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.subTest(file=path.name), self.assertRaisesRegex(ValueError, "hash|integrity"):
                worker_release.approval_binding(driver, self.release, state)
            with self.assertRaisesRegex(ValueError, "hash|integrity"):
                driver.load(self.release)
            path.write_bytes(original)

    def test_capacity_copy_cannot_change_after_preparation(self):
        real_prepare = data.prepare

        def changed(args):
            real_prepare(args)
            path = Path(args.run) / "capacity/review.json"
            path.write_bytes(path.read_bytes() + b" ")

        with patch.object(data, "prepare", side_effect=changed):
            with self.assertRaisesRegex(
                ValueError, "Copied capacity review differs from preparation"
            ):
                self.prepare("catalog")
        self.assertFalse((self.release / "driver.json").exists())

    def test_unrecorded_unexpected_target_manifest_and_live_checks(self):
        self.prepare("catalog")
        self.run_stage("worker-version")
        self.gate()
        other = "77777777-7777-4777-8777-777777777777"
        self.run_stage(
            "worker-deploy", record=False, output=fixtures.deploy_transcript(other, self.VERSION)
        )
        state = driver.load(self.release)[1]
        source, target = worker_release.recovery_source(driver, self.release, state, None)
        self.assertEqual(target, other)
        approval = {
            **worker_release.approval_binding(driver, self.release, state),
            "approved_by": "Adam",
            "approved": True,
            "approved_at": runner.now(),
            "evidence": "Invented approval",
            "stage": "worker-rollback",
            "target_version": other,
            "current_version": self.VERSION,
            "source": source,
            "previous_action_sha256": None,
            "history_check": "Invented history",
            "target_manifest_sha256": driver.digest(self.release / "public/manifest.json"),
        }
        path = self.root / "unexpected.json"
        self.replace(path, approval)
        with self.assertRaisesRegex(ValueError, "must differ from the candidate"):
            driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.replace(path, {**approval, "target_manifest_sha256": "f" * 64})
        driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        receipt = self.run_stage("worker-rollback", target=other, record=False)
        with self.assertRaisesRegex(ValueError, "Rollback manifest differs"):
            self.record("worker-rollback", receipt, other)
        self.assertFalse((self.release / "worker-action-0001.json").exists())

    def test_interface_and_catalog_flow_restore_without_pages_records(self):
        for kind in ("interface", "catalog"):
            with self.subTest(kind=kind):
                if kind == "catalog":
                    self.release = self.root / "catalog"
                    original = self.arguments
                    self.arguments = lambda name="catalog", original=original: original(name)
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
                site_worker.worker_base(
                    base, {**self.worker, "base_version": self.VERSION}, kind=kind
                )
                original_base, original_worker, original_acceptance = (
                    self.base,
                    self.worker,
                    self.acceptance,
                )
                self.base = base
                self.worker = {**self.worker, "base_version": self.VERSION}
                self.acceptance = base / "transition-acceptance.json"
                self.write_hosting()
                args = self.arguments("next-" + kind)
                tool.prepare(args)
                next_prepared = tool.read(args.release / "preparation.json")
                self.assertEqual(next_prepared["base_version"], self.VERSION)
                self.assertEqual(next_prepared["base_release"], str(base))
                self.base, self.worker, self.acceptance = (
                    original_base,
                    original_worker,
                    original_acceptance,
                )
                self.write_hosting()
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
                driver,
                self.release,
                state["spec"],
                {**prepared, "schema": "maimai-interface-release-1"},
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
            bad = "tampered"
            message = "Approval binding changed"
            if field == "approved_at":
                bad = (driver.clock() - timedelta(days=1)).isoformat()
                message = "Approval predates checked evidence"
            elif field in ("evidence", "approved_by", "approved"):
                bad = " "
                message = "Record Adam's actual approval"
            self.replace(path, {**good, field: bad})
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, message):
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
        now = driver.clock()
        with (
            patch.object(driver, "runnable", return_value=plan),
            patch.object(
                driver,
                "clock",
                side_effect=[now, now + timedelta(minutes=16), now + timedelta(minutes=16)],
            ),
            patch.object(
                runner.subprocess, "Popen", side_effect=AssertionError("Launch after expiry")
            ) as spawn,
            self.assertRaisesRegex(ValueError, "15 minutes"),
        ):
            runner.run(self.release, "worker-deploy", self.root / "never.json", fresh)
        spawn.assert_not_called()
        self.assertEqual(tool.read(self.release / "command-0002.json")["outcome"], "not-started")
        receipt = self.run_stage("worker-deploy", record=False)
        good = tool.read(receipt)
        for location in ("worker_observed", "preparation_observed"):
            for field in site_worker.CONTEXT_FIELDS:
                value = json.loads(json.dumps(good))
                value[location][field] = "tampered"
                self.replace(receipt, value)
                self.replace(self.release / "command-0003.json", value)
                message = (
                    "Receipt preparation observation changed"
                    if location == "preparation_observed"
                    else "Worker-only.*(observation|schema)"
                )
                with (
                    self.subTest(location=location, field=field),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    self.record("worker-deploy", receipt)
        self.replace(receipt, good)
        self.replace(self.release / "command-0003.json", good)
        self.record("worker-deploy", receipt)

    def test_recorded_rollback_rollforward_and_second_rollback(self):
        self.prepared_flow()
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
        record = self.release / "worker-action-0001.json"
        original_record = record.read_bytes()
        self.replace(record, {**tool.read(record), "gate_sha256": driver.digest(gate)})
        with self.assertRaisesRegex(ValueError, "Approval binding changed"):
            driver.status(self.release)
        gate.write_bytes(original_gate)
        record.write_bytes(original_record)
        with self.assertRaises(ValueError):
            driver.retain(self.release, self.root / "rolled-back.zip", self.root)

    def test_unrecorded_success_rollback_wrong_target_and_wrong_live(self):
        self.prepared_flow(record=False)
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
        source, target = worker_release.recovery_source(driver, self.release, state, None)
        self.assertEqual(target, other)
        approval = {
            **worker_release.approval_binding(driver, self.release, state),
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
            "target_manifest_sha256": driver.digest(self.release / "public/manifest.json"),
        }
        path = self.root / "rollback-approval.json"
        self.replace(path, approval)
        driver.command(self.release, "worker-rollback", path, self.fresh_hosting())
        self.run_stage("worker-rollback", target=other)
        self.assertEqual(tool.read(self.release / "worker-action-0001.json")["version_id"], other)

    def test_capacity_review_from_real_worker_only_driver_records(self):
        from maimai_intelligence.publication_capacity import read_capacity_review

        self.prepared_flow()
        hosting = self.fresh_hosting()
        review = self.root / "review"
        with patch("runpy.run_path", side_effect=small_capacity_review):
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
        with (
            patch("runpy.run_path", side_effect=small_capacity_review),
            self.assertRaisesRegex(SystemExit, "mode and driver schema"),
        ):
            self.capacity_review(hosting, self.release, self.root / "wrong-mode-review", "--worker")

    def test_retained_production_environment_bindings(self):
        self.prepared_flow()
        worker = {**self.worker, "base_version": self.VERSION}
        site_worker.worker_base(self.release, worker, kind="interface")
        original = tool.read(self.release / "worker-deployment.json")
        for location in (None, "preparation_observed", "worker_observed"):
            for environment in (None, "staging-rehearsal"):
                with self.subTest(location=location, environment=environment):
                    changed = json.loads(json.dumps(original))
                    target = changed if location is None else changed["receipt"][location]
                    if environment is None:
                        target.pop("environment")
                    else:
                        target["environment"] = environment
                    self.replace(self.release / "worker-deployment.json", changed)
                    with self.assertRaisesRegex(ValueError, "require production environment"):
                        site_worker.worker_base(self.release, worker, kind="interface")
        self.replace(self.release / "worker-deployment.json", original)

    def test_worker_only_base_requires_production_kind_before_inventory(self):
        self.prepared_flow()
        worker = {**self.worker, "base_version": self.VERSION}
        for arguments in ({}, {"kind": None}, {"kind": "unknown"}):
            with (
                self.subTest(arguments=arguments),
                patch.object(site_worker, "bound_inventory") as inventory,
                self.assertRaisesRegex(ValueError, "requires kind"),
            ):
                site_worker.worker_base(self.release, worker, **arguments)
            inventory.assert_not_called()
        for kind in ("interface", "catalog"):
            with self.subTest(kind=kind):
                site_worker.worker_base(self.release, worker, kind=kind)

    def test_driver_forwards_base_environment_and_kind(self):
        worker = {**self.worker, "compatibility_date": "2026-11-27", "serves_production": True}
        for environment, kind in (("production", "catalog"), ("staging-rehearsal", None)):
            with (
                self.subTest(environment=environment),
                patch.object(site_worker, "worker_base") as base,
            ):
                driver.validate_worker(
                    dict(worker),
                    self.base,
                    mode="worker-only",
                    environment=environment,
                    kind=kind,
                )
                base.assert_called_once_with(self.base, worker, environment=environment, kind=kind)

    def test_capacity_refuses_nonproduction_deployment_environment(self):
        self.prepared_flow()
        hosting = self.fresh_hosting()
        deployment = tool.read(self.release / "worker-deployment.json")
        deployment["environment"] = "staging-rehearsal"
        self.replace(self.release / "worker-deployment.json", deployment)
        with (
            patch("runpy.run_path", side_effect=small_capacity_review),
            self.assertRaisesRegex(SystemExit, "require production environment"),
        ):
            self.capacity_review(hosting, self.release, self.root / "bad-env-review", "--worker")

    def test_production_requires_fixed_worker(self):
        self.prepare()
        worker = {**self.spec["worker"], "name": "maimai-party-site-staging"}
        with self.assertRaisesRegex(ValueError, "Production Worker name required"):
            driver.validate_worker(worker, mode="worker-only")

    def test_production_waivers_refused_individually(self):
        self.prepare()
        for key in ("staging_baseline_checks", "staging_browser", "manual-baseline-lineage"):
            with self.subTest(key=key):
                spec = {**self.spec, key: str(self.root)}
                with self.assertRaisesRegex(ValueError, "Missing or unknown"):
                    driver.validate_spec(spec)
        spec = dict(self.spec)
        spec.pop("transition_acceptance")
        with self.assertRaisesRegex(ValueError, "Missing or unknown"):
            driver.validate_spec(spec)

    def test_production_pro_hosting_refused(self):
        self.prepare()
        hosting = tool.read(self.hosting_path)
        hosting["zone_plan"] = "Pro Website"
        self.replace(self.hosting_path, hosting)
        with self.assertRaisesRegex(ValueError, "mode, plan, zone"):
            site_worker.worker_only_hosting(self.hosting_path, self.worker, tool.now())

    def test_production_approval_refuses_waiver_hash(self):
        self.prepare()
        self.run_stage("worker-version")
        path = self.approval()
        approval = tool.read(path)
        approval["staging_waivers_sha256"] = "a" * 64
        self.replace(path, approval)
        with self.assertRaisesRegex(ValueError, "missing or unknown"):
            driver.command(self.release, "worker-deploy", path)

    def test_production_refuses_manual_lineage_waiver(self):
        self.prepare()
        from scripts import staging_rehearsal

        self.replace(self.release / "staging-waivers.json", staging_rehearsal.BASELINE_WAIVER)
        with self.assertRaisesRegex(ValueError, "Production cannot carry staging waivers"):
            driver.status(self.release)

    def test_production_approval_refuses_staging_environment(self):
        self.prepare()
        self.run_stage("worker-version")
        path = self.approval()
        approval = tool.read(path)
        approval["environment"] = "staging-rehearsal"
        self.replace(path, approval)
        with self.assertRaisesRegex(ValueError, "binding changed"):
            driver.command(self.release, "worker-deploy", path)

    def test_production_retention_refuses_staging_environment(self):
        self.prepared_flow()
        driver.retain(self.release, self.root / "retained.zip", self.root)
        path = self.release / "retention.json"
        receipt = tool.read(path)
        receipt["environment"] = "staging-rehearsal"
        self.replace(path, receipt)
        with self.assertRaisesRegex(ValueError, "Retention binding changed"):
            driver.status(self.release)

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

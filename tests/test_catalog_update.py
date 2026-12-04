import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from maimai_analyzer.dataset import SOURCE_LOCK
from maimai_intelligence.lab import build_lab
from maimai_intelligence.research_package import extend_package
from maimai_intelligence.snapshots import atomic_json, read_json
from scripts import update_catalog as update
from tests.lab_fixture import write_package
from tests.mai_notes_fixture import encoded
from tests.test_export_artwork import export_fixture


class RetiredCommands(unittest.TestCase):
    def test_every_retired_cli_argument_form_names_the_replacement(self):
        for command in ("publish", "refresh"):
            for arguments in (
                [],
                ["some-run"],
                ["--unknown"],
                ["--store"],
                ["--store", "store", "extra"],
            ):
                with self.subTest(command=command, arguments=arguments):
                    result = subprocess.run(  # noqa: S603 -- offline retired entry point
                        [sys.executable, "-B", "-m", "scripts.update_catalog", command, *arguments],
                        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(update.RETIRED_PUBLICATION, result.stderr)
                    self.assertNotIn("the following arguments are required", result.stderr)
            with self.subTest(command=command, help=True):
                result = subprocess.run(  # noqa: S603 -- offline help
                    [sys.executable, "-B", "-m", "scripts.update_catalog", command, "--help"],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("release_driver.py", result.stdout)


class CatalogUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.package = write_package(self.root / "package", grouped=True, constants=True)
        self.charts = json.loads((self.package / "catalog.json").read_bytes())
        self.browser = self.root / "browser"
        build_lab(self.package, self.browser, catalog_version="old")
        self.snapshot = self.root / "mai-notes.json"
        self.snapshot.write_bytes(encoded(self.charts, unavailable={1}))
        self.store = self.root / "updates"
        self.export_source = self.root / "export"
        self.export_manifest, self.export_path, self.export_raw = export_fixture(self.export_source)
        mock = patch(
            "maimai_intelligence.export_artwork.read_export_artwork_manifest",
            return_value=self.export_manifest,
        )
        mock.start()
        self.addCleanup(mock.stop)

    def prepare(self, **kwargs):
        kwargs.setdefault("offline", True)
        kwargs.setdefault("export_artwork_source", self.export_source)
        return update.prepare_update(
            self.store,
            self.browser,
            package=self.package,
            mai_notes_snapshot=self.snapshot,
            **kwargs,
        )

    def test_complete_repeated_candidates_preserve_history_and_do_not_publish(self):
        original = update.file_inventory(self.browser)
        with patch("socket.socket", side_effect=AssertionError("Network forbidden")):
            first, second = self.prepare(offline=True), self.prepare(offline=True)
        a, b = update.verify_candidate(first), update.verify_candidate(second)
        self.assertNotEqual(first, second)
        self.assertEqual(a["catalog_version"], b["catalog_version"])
        self.assertEqual(a["files"], b["files"])
        self.assertFalse((self.store / "latest.json").exists())
        self.assertEqual(update.file_inventory(self.browser), original)
        self.assertEqual(len(read_json(first / "public/manifest.json")["releases"]), 2)
        self.assertEqual(read_json(first / "changes.json")["changed"], [])
        self.assertFalse(any("mai-notes.json" in p for p in a["files"]))
        self.assertNotIn(
            "UNRELATED_SCORE_SENTINEL",
            "".join(
                (first / "public" / p).read_text("utf-8") for p in a["files"] if p.endswith(".json")
            ),
        )
        (first / "public/index.html").write_text("tampered", "utf-8")
        with self.assertRaisesRegex(ValueError, "Candidate changed"):
            update.verify_candidate(first)

    def test_owner_release_inputs_are_complete_bound_and_replayable(self):
        from maimai_intelligence.corpus_attempts import resume_options

        first = self.prepare(release_date="2026-11-22")
        receipt = update.verify_candidate(first)
        self.assertEqual((first / "public" / self.export_path).read_bytes(), self.export_raw)
        self.assertTrue(receipt["release_inputs"]["preserve_web_analytics"])
        self.assertEqual(receipt["release_inputs"]["release_date"], "2026-11-22")
        self.assertEqual(receipt["release"]["release_date"], "2026-11-22")
        self.assertIn(b"<lastmod>2026-11-22</lastmod>", (first / "public/sitemap.xml").read_bytes())
        self.assertEqual(set(receipt["release_inputs"]["export_artwork"]), {self.export_path})
        for name in ("index.html", "browser-shell.html"):
            self.assertIn(b"static.cloudflareinsights.com", (first / "public" / name).read_bytes())
        options = resume_options(first, receipt["implementation_hash"])
        self.assertEqual(options["export_artwork_source"], self.export_source.resolve())
        self.assertTrue(options["preserve_web_analytics"])
        self.assertEqual(options["release_date"], "2026-11-22")
        second = update.corpus_update.prepare_update(
            self.store,
            **options,
            implementation=lambda: receipt["implementation_hash"],
        )
        self.assertEqual(receipt["files"], update.verify_candidate(second)["files"])
        altered_date = {**options, "release_date": "2026-11-23"}
        with self.assertRaisesRegex(ValueError, "release policy differs"):
            update.corpus_update.prepare_update(
                self.store,
                **altered_date,
                implementation=lambda: receipt["implementation_hash"],
            )
        options["preserve_web_analytics"] = False
        with self.assertRaisesRegex(ValueError, "release policy differs"):
            update.corpus_update.prepare_update(
                self.store,
                **options,
                implementation=lambda: receipt["implementation_hash"],
            )
        (self.export_source / self.export_path).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "integrity"):
            update.verify_candidate(first)

    def test_owner_requires_complete_export_source_before_capture(self):
        with self.assertRaisesRegex(ValueError, "requires --export-artwork-source"):
            update.prepare_update(
                self.store,
                self.browser,
                package=self.package,
                mai_notes_snapshot=self.snapshot,
                offline=True,
            )
        for source in (self.root / "absent", self.browser):
            with (
                self.subTest(source=source),
                self.assertRaisesRegex(ValueError, "Required export artwork is missing"),
            ):
                self.prepare(export_artwork_source=source)
        self.assertFalse(any((self.store / "runs").glob("*/ready.json")))
        self.assertFalse(any((self.store / "runs").glob("*/package")))

    def test_owner_resolves_export_source_from_explicit_and_published_public(self):
        first = self.prepare()
        second = self.prepare(previous_public=first / "public", export_artwork_source=None)
        binding = read_json(second / "attempt.json")["body"]["bindings"]["export_artwork_source"]
        self.assertEqual(binding["path"], str((first / "public").resolve()))
        self.assertEqual(set(binding["files"]), {self.export_path})
        atomic_json(first / "publication.json", {"run": first.name})
        atomic_json(self.store / "latest.json", {"run": first.name})
        third = self.prepare(export_artwork_source=None)
        self.assertEqual(
            read_json(third / "attempt.json")["body"]["bindings"]["export_artwork_source"], binding
        )

    def test_release_input_receipt_tampering_is_rejected(self):
        run = self.prepare()
        path = run / "release-inputs.json"
        value = read_json(path)
        value["preserve_web_analytics"] = False
        atomic_json(path, value)
        with self.assertRaisesRegex(ValueError, "public release inputs changed"):
            update.verify_candidate(run)
        atomic_json(path, read_json(run / "ready.json")["release_inputs"])
        ready = read_json(run / "ready.json")
        del ready["release_inputs"]
        atomic_json(run / "ready.json", ready)
        with self.assertRaisesRegex(ValueError, "public release inputs changed"):
            update.verify_candidate(run)

    def test_refresh_preserves_retained_public_maishift_capability(self):
        enabled_browser = self.root / "enabled-browser"
        build_lab(self.package, enabled_browser, catalog_version="old", player_maishift=True)
        preceding = self.root / "preceding-public"
        update.build_public_release(enabled_browser, preceding)
        run = self.prepare(previous_public=preceding)
        receipt = update.verify_candidate(run)
        self.assertEqual(receipt["browser_features"], {"maishift": True})
        self.assertEqual(
            read_json(run / "public/browser-config.json")["features"], {"maishift": True}
        )
        disabled = self.prepare(previous_public=preceding, player_maishift=False)
        self.assertEqual(update.verify_candidate(disabled)["browser_features"], {"maishift": False})

    def test_retained_legacy_capability_is_parsed_without_execution(self):
        root = self.root / "legacy-capabilities"
        root.mkdir()
        path = root / "player-import-config.js"
        for enabled in (True, False):
            path.write_text(
                "globalThis.maimaiPlayerFeatures ||= Object.freeze({maishift:"
                + str(enabled).lower()
                + "});",
                encoding="utf-8",
            )
            self.assertEqual(update.retained_browser_features(root), {"maishift": enabled})
        path.write_text("arbitraryCode();", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unknown retained"):
            update.retained_browser_features(root)

    def test_paid_capacity_is_private_bound_and_target_specific(self):
        from tests.test_publication_capacity import capacity_fixture

        path, digest = capacity_fixture(self.root / "capacity-input")
        run = self.prepare(capacity_review=path, capacity_sha256=digest)
        receipt = update.verify_candidate(run)
        self.assertEqual(receipt["release"]["capacity"]["review_sha256"], digest)
        self.assertFalse(any("capacity" in name for name in receipt["files"]))
        self.calls, self.actor, self.deployed = [], "arussin", False
        with self.assertRaisesRegex(ValueError, "retired"):
            update.publish_update(run, runner=self.runner)
        self.assertFalse(self.deployed)
        self.assertFalse((run / "publish-attempt.json").exists())
        (run / "capacity/cost.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "integrity mismatch"):
            update.verify_candidate(run)
        with self.assertRaisesRegex(ValueError, "required together"):
            self.prepare(capacity_review=path)

    def rewrite_ready(self, run, change):
        ready = read_json(run / "ready.json")
        change(ready)
        (run / "ready.json").unlink()
        atomic_json(run / "ready.json", ready)

    def test_a_receipt_cannot_drop_the_review_its_candidate_was_prepared_under(self):
        import shutil

        from maimai_intelligence import corpus_update
        from tests.test_publication_capacity import capacity_fixture

        def emptied(ready):
            ready["release"]["capacity"] = {}

        def removed(ready):
            del ready["release"]["capacity"]

        def defaulted(ready):
            ready["release"]["capacity"] = {"profile": "pages-default", "max_files": 20000}

        def unbound(ready):
            defaulted(ready)
            del ready["attempt_sha256"]

        def nulled(ready):
            ready["release"]["capacity"] = None

        def listed(ready):
            ready["release"] = []

        for worker in (False, True):
            path, digest = capacity_fixture(self.root / f"capacity-{worker}", worker=worker)
            for change, message in (
                (emptied, "capacity review differs from bound"),
                (removed, "capacity review differs from bound"),
                (defaulted, "capacity review differs from bound"),
                (nulled, "Candidate changed"),
                (listed, "Candidate changed"),
            ):
                run = self.prepare(capacity_review=path, capacity_sha256=digest)
                update.verify_candidate(run)
                self.rewrite_ready(run, change)
                self.calls, self.actor, self.deployed = [], "arussin", False
                with self.subTest(worker=worker, change=change.__name__):
                    with self.assertRaisesRegex(ValueError, message):
                        update.verify_candidate(run)
                    with self.assertRaisesRegex(ValueError, "retired"):
                        update.publish_update(run, runner=self.runner)
                    self.assertEqual(self.calls, [])
                    self.assertFalse(self.deployed)
                    self.assertFalse((run / "publish-attempt.json").exists())
            # Nor can the receipt leave out the attempt whose inputs it is held to, even
            # with the attempt's own record and the staged review taken away as well.
            run = self.prepare(capacity_review=path, capacity_sha256=digest)
            self.rewrite_ready(run, unbound)
            with self.subTest(worker=worker, change="unbound"):
                with self.assertRaisesRegex(ValueError, "does not bind its attempt"):
                    update.verify_candidate(run)
                (run / "attempt.json").unlink()
                shutil.rmtree(run / "capacity")
                with self.assertRaisesRegex(ValueError, "does not bind its attempt"):
                    update.verify_candidate(run)
                with self.assertRaisesRegex(ValueError, "retired"):
                    update.publish_update(run, runner=self.runner)
                self.assertEqual(self.calls, [])
        # A candidate prepared without a review names the default profile, has nothing
        # staged, and is held to the default file limit.
        for change in (emptied, removed):
            plain = self.prepare()
            self.rewrite_ready(plain, change)
            with self.subTest(change=change.__name__):
                with self.assertRaisesRegex(ValueError, "Unknown candidate capacity profile"):
                    update.verify_candidate(plain)
        plain = self.prepare()
        update.verify_candidate(plain)
        (plain / "capacity").mkdir()
        with self.assertRaisesRegex(ValueError, "capacity review changed"):
            update.verify_candidate(plain)
        (plain / "capacity").rmdir()
        files = len(read_json(plain / "ready.json")["files"])
        with patch.object(corpus_update, "DEFAULT_FILES", files - 1):
            with self.assertRaisesRegex(ValueError, "Unknown candidate capacity profile"):
                update.verify_candidate(plain)
        self.rewrite_ready(
            plain,
            lambda ready: ready["release"].update(
                capacity={"profile": "pages-default", "max_files": files - 1}
            ),
        )
        with patch.object(corpus_update, "DEFAULT_FILES", files - 1):
            with self.assertRaisesRegex(ValueError, "exceeds the default file limit"):
                update.verify_candidate(plain)
        with patch.object(corpus_update, "DEFAULT_FILES", files):
            self.rewrite_ready(
                plain,
                lambda ready: ready["release"].update(
                    capacity={"profile": "pages-default", "max_files": files}
                ),
            )
            update.verify_candidate(plain)

    def test_a_worker_review_prepares_a_candidate_this_publisher_refuses(self):
        from tests.test_publication_capacity import capacity_fixture

        path, digest = capacity_fixture(self.root / "capacity-input", worker=True)
        run = self.prepare(capacity_review=path, capacity_sha256=digest)
        receipt = update.verify_candidate(run)
        capacity = receipt["release"]["capacity"]
        self.assertEqual(
            (capacity["profile"], capacity["worker"], capacity["review_sha256"]),
            ("workers-paid-100000", "fictional-site", digest),
        )
        self.assertNotIn("project", capacity)
        self.assertFalse(any("capacity" in name for name in receipt["files"]))
        # The same public files as a candidate prepared without a review.
        self.assertEqual(receipt["files"], update.verify_candidate(self.prepare())["files"])
        # The retired command stops before it calls anything.
        self.calls, self.actor, self.deployed = [], "arussin", False
        with self.assertRaisesRegex(ValueError, "Direct catalog publish and refresh are retired"):
            update.publish_update(run, runner=self.runner)
        self.assertEqual(self.calls, [])
        self.assertFalse(self.deployed)
        self.assertFalse((run / "publish-attempt.json").exists())
        # Nor does it upload under a profile it does not know, whatever let one through.
        for capacity in ({"profile": "workers-unlimited"}, {}):
            unknown = {**receipt, "release": {"capacity": capacity}}
            with patch.object(update, "verify_candidate", return_value=unknown):
                with self.assertRaisesRegex(
                    ValueError, "Direct catalog publish and refresh are retired"
                ):
                    update.publish_update(run, runner=self.runner)
            self.assertEqual(self.calls, [])
        # A receipt cannot name the Pages profile over the Worker's review, or the reverse.
        original = read_json(run / "ready.json")["release"]["capacity"]
        for changed in (
            {**original, "profile": "pages-paid-100000"},
            {
                **{key: value for key, value in original.items() if key != "worker"},
                "profile": "pages-paid-100000",
                "project": "fictional-site",
                "plan": "pro",
                "upload_method": "wrangler-direct-upload-v4",
            },
            {**original, "profile": "workers-unlimited"},
            {**original, "profile": []},
        ):
            self.rewrite_ready(run, lambda ready, to=changed: ready["release"].update(capacity=to))
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "capacity"):
                update.verify_candidate(run)
        self.rewrite_ready(run, lambda ready: ready["release"].update(capacity=original))
        update.verify_candidate(run)
        (run / "capacity/entitlement.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "integrity mismatch"):
            update.verify_candidate(run)

    def test_prepare_retains_preceding_public_references_and_binds_inputs(self):
        preceding = self.root / "preceding-public"
        update.build_public_release(self.browser, preceding)
        before = read_json(preceding / "manifest.json")
        run = self.prepare(previous_public=preceding)
        receipt = update.verify_candidate(run)
        self.assertTrue(receipt["previous_public"]["historical_references_verified"])
        self.assertEqual(
            receipt["previous_public"]["inputs"], update.previous_public_identity(preceding)
        )
        after = read_json(run / "public/manifest.json")
        for old in before["releases"]:
            current = next(row for row in after["releases"] if row["version"] == old["version"])
            for key in ("startup", "startup_shared"):
                if key in old:
                    self.assertEqual(current[key], old[key])
                    path = old[key]["path"]
                    self.assertEqual(
                        (preceding / path).read_bytes(), (run / "public" / path).read_bytes()
                    )
        self.assertEqual(
            read_json(preceding / "permalinks.json"), read_json(run / "public/permalinks.json")
        )
        atomic_json(run / "previous-public.json", {"version": "changed"})
        with self.assertRaisesRegex(ValueError, "preceding public inputs changed"):
            update.verify_candidate(run)

    def test_source_replay_rejects_different_preceding_public_inputs(self):
        preceding = self.root / "preceding-public"
        update.build_public_release(self.browser, preceding)
        prior = self.root / "prior-replay"
        atomic_json(prior / "source-captures.json", {})
        atomic_json(prior / "previous-public.json", update.previous_public_identity(preceding))
        with self.assertRaisesRegex(ValueError, "preceding public inputs differ"):
            self.prepare(
                registry=self.root / "unused-registry",
                replay_sources=prior / "source-captures.json",
            )

    def test_source_replay_requires_matching_public_release_inputs_before_capture(self):
        prior = self.root / "prior-replay"
        atomic_json(prior / "source-captures.json", {})
        registry = self.root / "unused-registry"
        registry.mkdir()
        (registry / "sentinel.json").write_text("{}")
        for record in (
            None,
            {"preserve_web_analytics": False, "export_artwork": {}},
            {"preserve_web_analytics": True, "export_artwork": {}},
        ):
            if record is not None:
                atomic_json(prior / "release-inputs.json", record)
            with (
                self.subTest(record=record),
                self.assertRaisesRegex(ValueError, "public release inputs differ"),
            ):
                self.prepare(registry=registry, replay_sources=prior / "source-captures.json")
        self.assertFalse(any((self.store / "runs").glob("*/ready.json")))

    def test_verified_pointer_supplies_public_history_and_rejects_unbound_candidate(self):
        retained, unbound = self.prepare(), self.prepare()
        publication = {"run": retained.name}
        atomic_json(retained / "publication.json", publication)
        atomic_json(self.store / "latest.json", publication)
        with self.assertRaisesRegex(ValueError, "does not bind the preceding publication"):
            update.verify_candidate(unbound)
        other_public = self.root / "other-public"
        update.build_public_release(self.browser, other_public)
        with self.assertRaisesRegex(ValueError, "does not bind the current preceding publication"):
            self.prepare(previous_public=other_public)
        failed = [
            path
            for path in (self.store / "runs").iterdir()
            if read_json(path / "state.json")["status"] == "failed"
        ]
        self.assertTrue(failed)
        self.assertTrue(all(not (path / "ready.json").exists() for path in failed))
        bound = self.prepare()
        self.assertEqual(
            update.verify_candidate(bound)["previous_public"]["inputs"],
            update.previous_public_identity(retained / "public"),
        )
        (self.store / "latest.json").unlink()
        with self.assertRaisesRegex(ValueError, "supply --previous-public"):
            self.prepare()
        explicit = self.prepare(previous_public=other_public)
        update.verify_candidate(explicit)
        self.assertTrue((retained / "publication.json").exists())

    def test_publish_rejects_unbound_live_historical_manifest(self):
        run = self.prepare()
        preceding = self.root / "preceding-public"
        update.build_public_release(self.browser, preceding)
        self.calls, self.actor, self.deployed = [], "arussin", False
        with self.assertRaisesRegex(ValueError, "Direct catalog publish and refresh are retired"):
            update.publish_update(
                run,
                runner=self.runner,
                fetch_manifest=lambda _: (preceding / "manifest.json").read_bytes(),
            )
        self.assertFalse(self.deployed)
        self.assertFalse((run / "publish-attempt.json").exists())

    def test_cli_passes_explicit_preceding_public_input(self):
        with patch.object(
            update, "prepare_update", return_value=self.root / "candidate"
        ) as prepare:
            update.main(
                [
                    "prepare",
                    "--store",
                    str(self.store),
                    "--previous-browser",
                    str(self.browser),
                    "--previous-public",
                    str(self.root / "public"),
                    "--package",
                    str(self.package),
                    "--export-artwork-source",
                    str(self.export_source),
                ]
            )
        self.assertEqual(prepare.call_args.kwargs["previous_public"], self.root / "public")
        self.assertEqual(prepare.call_args.kwargs["export_artwork_source"], self.export_source)

    def test_refresh_cli_refuses_before_calling_legacy_pointer_reader(self):
        with patch.object(update, "refresh_latest") as refresh:
            with self.assertRaisesRegex(ValueError, "retired"):
                update.main(
                    [
                        "refresh",
                        "--store",
                        str(self.store),
                        "--export-artwork-source",
                        str(self.export_source),
                    ]
                )
        refresh.assert_not_called()

    def test_readiness_rejects_changed_dependency_pins_and_build_policy(self):
        implementation_root = self.root / "implementation"
        inputs = [
            "requirements-dev.txt",
            "requirements-localization.txt",
            "pyproject.toml",
            "web/package-lock.json",
            "web/build.mjs",
            "web/generated-assets.json",
            "usage-worker/wrangler.jsonc",
            "usage-worker/worker.ts",
            "usage-worker/migrations/0001.sql",
            "config/coverage-reviews.json",
        ]
        for name in inputs:
            path = implementation_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("accepted input")
        original_hash = update.implementation_hash
        with patch.object(
            update,
            "verified_source_implementation_hash",
            lambda _: original_hash(implementation_root),
        ):
            run = self.prepare()
            update.verify_candidate(run)
            for name in inputs:
                path = implementation_root / name
                path.write_text("changed pin or policy")
                with (
                    self.subTest(changed=name),
                    self.assertRaisesRegex(ValueError, "Candidate changed"),
                ):
                    update.verify_candidate(run)
                path.write_text("accepted input")
            update.verify_candidate(run)

    def test_download_failure_and_interrupted_write_leave_latest_intact(self):
        retained = self.prepare()
        publication = {"run": retained.name}
        atomic_json(retained / "publication.json", publication)
        atomic_json(self.store / "latest.json", publication)
        with self.assertRaisesRegex(ValueError, "explicit registry"):
            update.prepare_update(
                self.store,
                self.browser,
                package=self.package,
                fetcher=lambda: (_ for _ in ()).throw(OSError("denied")),
            )
        with patch.object(
            update.corpus_update, "build_public_release", side_effect=OSError("interrupted")
        ):
            with self.assertRaises(OSError):
                self.prepare()
        self.assertEqual(read_json(self.store / "latest.json"), publication)
        for run in (self.store / "runs").iterdir():
            if run.resolve() == retained.resolve():
                continue
            self.assertFalse((run / "ready.json").exists())
            self.assertEqual(read_json(run / "state.json")["status"], "failed")
        self.assertFalse((self.store / "writer.lock").exists())
        with update.writer_lock(self.store):
            with self.assertRaisesRegex(ValueError, "running or was interrupted"):
                self.prepare()

    def runner(self, args, **kwargs):
        self.calls.append(args)
        joined = " ".join(args)
        if "api user" in joined:
            return self.actor
        if "branch --show-current" in joined:
            return "main"
        if "status --porcelain" in joined:
            return ""
        if "rev-parse HEAD" in joined or "/branches/main" in joined:
            return "f" * 40
        if "project list" in joined:
            return json.dumps([{"Project Name": "maimai-party", "Git Provider": "No"}])
        if "pages deploy" in joined:
            self.deployed = True
            return "Deployment complete https://123abc.maimai-party.pages.dev"
        raise AssertionError(args)

    def test_retired_publish_and_refresh_have_no_side_effects(self):
        run = self.prepare()
        original = {
            str(p.relative_to(self.store)): p.read_bytes()
            for p in self.store.rglob("*")
            if p.is_file()
        }
        with (
            patch.object(update, "writer_lock", side_effect=AssertionError("no lock")),
            patch.object(update, "verify_candidate", side_effect=AssertionError("no verification")),
            patch.object(update, "published_public", side_effect=AssertionError("no pointer")),
            patch.object(update.subprocess, "run", side_effect=AssertionError("no process")),
            patch.object(
                update.urllib.request, "urlopen", side_effect=AssertionError("no network")
            ),
            patch.object(
                update.corpus_update, "atomic_json", side_effect=AssertionError("no state write")
            ),
        ):
            for operation in (
                lambda: update.publish_update(run),
                lambda: update.publish_update(self.root / "missing"),
                lambda: update.refresh_latest(self.store),
                lambda: update.main(["publish", str(run)]),
                lambda: update.main(["refresh", "--store", str(self.store)]),
            ):
                with self.assertRaisesRegex(ValueError, "prepare_data_release.*release_driver"):
                    operation()
        self.assertEqual(
            original,
            {
                str(p.relative_to(self.store)): p.read_bytes()
                for p in self.store.rglob("*")
                if p.is_file()
            },
        )

    def test_historical_publication_and_attempt_do_not_enable_retired_publish(self):
        run = self.prepare()
        for name in ("publication.json", "publish-attempt.json"):
            atomic_json(run / name, {"historical": True})
            with self.assertRaisesRegex(ValueError, "retired"):
                update.publish_update(run)
            self.assertEqual(read_json(run / name), {"historical": True})

    def test_source_pipeline_uses_reviewed_pin_and_reuses_analysis_cache(self):
        from tests.test_maichart_pack import REVISION, fixture

        source = self.store / "sources" / REVISION
        source.mkdir(parents=True)
        fixture(source)

        def artwork(package, output, cache, **kwargs):
            return extend_package(package, output, {})

        with (
            patch.dict(SOURCE_LOCK, {"revision": REVISION}),
            patch("scripts.prepare_public_artwork.prepare", side_effect=artwork),
            patch("socket.socket", side_effect=AssertionError("Network forbidden")),
        ):
            first = self.root / "first"
            first.mkdir()
            update.source_package(first, self.store, REVISION, self.root / "art", offline=True)
            second = self.root / "second"
            second.mkdir()
            with patch(
                "maimai_intelligence.source_preparation.build_challenge_package.profile_chart",
                side_effect=AssertionError("cache miss"),
            ):
                update.source_package(second, self.store, REVISION, self.root / "art", offline=True)
            self.assertEqual(read_json(second / "profiles/work.json")["work"]["cache_hits"], 1)
        with self.assertRaisesRegex(ValueError, "SOURCE_LOCK"):
            update.source_package(self.root / "wrong", self.store, "0" * 40, self.root / "art")

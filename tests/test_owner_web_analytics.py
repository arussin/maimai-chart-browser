"""Exercise real owner preparation, with only external/source gates replaced."""

import argparse
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from functools import cache
from pathlib import Path
from unittest.mock import patch

from maimai_intelligence import public_release
from maimai_intelligence.web_analytics import beacon_tag, insert_beacon, verify_pages
from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from tests.test_staging_site import (
    COMMIT,
    REPO,
    committed,
    production_release,
    record_inventory,
    staging_build,
)


@cache
def production_fixture_bytes():
    """Build the immutable fixture once; each test still writes its own real files."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        production_release(root, web_analytics_token="0" * 32)
        rows = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }
        # A cached template must never carry another test's absolute paths.
        spellings = (str(root), root.as_posix(), str(root).replace("\\", "\\\\"))
        assert not any(spelling.encode() in raw for raw in rows.values() for spelling in spellings)
        return rows


def production_fixture(root):
    for name, raw in production_fixture_bytes().items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return root / "base"


class OwnerWebAnalytics(unittest.TestCase):
    def setUp(self):
        from tests.test_release_tools import bounded_fixture_file

        self.enterContext(patch.object(tool, "raw_file", new=bounded_fixture_file))
        self.enterContext(patch.object(data, "raw_file", new=bounded_fixture_file))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = production_fixture(self.root)
        self.enterContext(patch.object(tool, "SOURCE", REPO))
        self.enterContext(patch.object(tool, "git", committed))
        self.enterContext(patch.object(tool, "bind_source"))
        self.enterContext(patch.object(tool, "hosting_check", return_value={}))
        self.enterContext(
            patch.object(
                tool,
                "observed_manifest",
                side_effect=lambda args, hosting: tool.raw_file(
                    args.base_release / "public/manifest.json"
                ),
            )
        )
        self.enterContext(patch.object(tool, "FREE_RESERVE", 0))
        self.enterContext(patch.object(data, "FREE_RESERVE", 0))
        self.enterContext(patch.object(staging, "FREE_RESERVE", 0))
        self.enterContext(
            patch(
                "maimai_intelligence.export_artwork.read_export_artwork_manifest",
                return_value={"assets": {}},
            )
        )
        self.enterContext(
            patch("maimai_intelligence.export_artwork.read_export_artwork_assets", return_value={})
        )
        self.enterContext(
            patch.object(public_release, "read_export_artwork_assets", return_value={})
        )

    def arguments(self, name, **changes):
        return argparse.Namespace(
            **{
                "base_release": self.base,
                "release": self.root / name,
                "expected_commit": COMMIT,
                "base_commit": COMMIT,
                "base_deployment": "fictional",
                "hosting_check": self.root / "unused.json",
                "observed_manifest": self.base / "public/manifest.json",
                "export_artwork_source": None,
                "release_date": "2026-12-04",
                "allow_headers_change": False,
                **changes,
            }
        )

    def retired(self, *, untagged=False):
        from tests.test_staging_site import RETIRED, with_a_retired_page

        base = self.base
        if untagged:
            root = self.root / "legacy"
            root.mkdir()
            base = production_release(root)
            tool.save(base / "preparation.json", {"schema": "legacy"})
        self.base = with_a_retired_page(base, self.root / "retired-base")
        # Exercise both route kinds. These are old pages, not new catalog entries.
        version = "ja/versions/retired-fixture-version/index.html"
        target = self.base / "public" / version
        target.parent.mkdir(parents=True)
        target.write_bytes((self.base / "public" / RETIRED).read_bytes())
        record_inventory(self.base)
        if not untagged:
            (self.base / "preparation.json").write_bytes(
                tool.encoded(
                    {
                        "web_analytics": tool.analytics_record(
                            self.base / "public", tool.files(self.base / "public")
                        )
                    }
                )
            )
        return (RETIRED, version)

    def test_first_enablement_accepts_a_legacy_receipt_and_keeps_retired_pages(self):
        kept = self.retired(untagged=True)
        self.assertNotIn("web_analytics", tool.read(self.base / "preparation.json"))
        args = self.arguments("first-enable", web_analytics_token="0" * 32)
        with redirect_stdout(io.StringIO()):
            tool.prepare(args)
        evidence = self.check(args.release, "0" * 32)
        self.assertEqual(evidence["kept_approved_pages"], sorted(kept))
        self.assertEqual(evidence["kept_approved_untagged"], 2)
        for name in kept:
            self.assertEqual(
                tool.raw_file(self.base / "public" / name),
                tool.raw_file(args.release / "public" / name),
            )

    def test_retired_pages_survive_interface_inheritance_rotation_and_disabling(self):
        kept = self.retired()
        for name, options, token, chosen, other in (
            ("kept-inherit", {}, "0" * 32, 2, 0),
            ("kept-rotate", {"web_analytics_token": "1" * 32}, "1" * 32, 0, 2),
            ("kept-disable", {"without_web_analytics": True}, None, 0, 2),
        ):
            args = self.arguments(name, **options)
            with self.subTest(name=name), redirect_stdout(io.StringIO()):
                tool.prepare(args)
            record = self.check(args.release, token)
            self.assertEqual(record["kept_approved_chosen_token"], chosen)
            self.assertEqual(record["kept_approved_other_token"], other)
            for page in kept:
                self.assertEqual(
                    tool.raw_file(self.base / "public" / page),
                    tool.raw_file(args.release / "public" / page),
                )
        # A later release must also accept the mixed-state output as its baseline.
        args = self.arguments("after-disable", base_release=self.root / "kept-disable")
        with redirect_stdout(io.StringIO()):
            tool.prepare(args)
        self.assertEqual(self.check(args.release, None)["kept_approved_other_token"], 2)

    def test_cli_analytics_options_are_mutually_exclusive(self):
        import sys
        from contextlib import redirect_stderr

        common = [
            "--source",
            str(REPO),
            "--expected-commit",
            COMMIT,
            "--base-release",
            str(self.base),
            "--base-deployment",
            "fictional",
            "--release",
            str(self.root / "cli"),
            "--hosting-check",
            str(self.root / "unused"),
            "--web-analytics-token",
            "0" * 32,
            "--without-web-analytics",
        ]
        for module, extra in (
            (tool, ["--base-commit", COMMIT]),
            (data, ["--run", str(self.root), "--export-artwork-source", str(self.base)]),
        ):
            with (
                self.subTest(module=module.__name__),
                patch.object(sys, "argv", ["prepare", *common, *extra]),
                patch.object(module, "prepare") as prepare,
                redirect_stderr(io.StringIO()) as errors,
                self.assertRaises(SystemExit) as caught,
            ):
                module.main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn("not allowed with argument", errors.getvalue())
            prepare.assert_not_called()

    def check(self, release, token):
        rows, _, _, evidence = tool.baseline(release)
        self.assertEqual(evidence["token_sha256"], tool.sha(token.encode()) if token else None)
        self.assertEqual(evidence, tool.read(release / "preparation.json")["web_analytics"])
        return evidence

    def test_interface_inherits_rotates_and_explicitly_disables(self):
        for name, options, token in (
            ("inherit", {}, "0" * 32),
            ("rotate", {"web_analytics_token": "1" * 32}, "1" * 32),
            ("disable", {"without_web_analytics": True}, None),
        ):
            args = self.arguments(name, **options)
            with redirect_stdout(io.StringIO()):
                tool.prepare(args)
            self.check(args.release, token)
        args = self.arguments(
            "enable", base_release=self.root / "disable", web_analytics_token="0" * 32
        )
        with redirect_stdout(io.StringIO()):
            tool.prepare(args)
        self.check(args.release, "0" * 32)

    def pipeline(self, name="run", *, browser=None, preserve=False):
        run = self.root / name
        run.mkdir()
        # A ready pipeline run: its planner input is untagged, as corpus acquisition remains.
        import shutil

        shutil.copytree(browser or self.root / "preview", run / "browser")
        public_release.build_public_release(
            run / "browser",
            run / "public",
            previous_public=self.base / "public",
            release_date="2026-12-04",
            preserve_web_analytics=preserve,
        )
        version = tool.read(run / "public/manifest.json")["default"]
        tool.save(run / "state.json", {"status": "ready"})
        tool.save(
            run / "ready.json",
            {
                "status": "ready",
                "base_catalog_version": tool.read(self.base / "public/manifest.json")["default"],
                "catalog_version": version,
                "previous_public": {
                    "inputs": {
                        "files": {
                            "manifest.json": tool.fingerprint(
                                tool.raw_file(self.base / "public/manifest.json")
                            )
                        }
                    }
                },
                "implementation_hash": "fixture",
                "attempt_sha256": "0" * 64,
                "files": tool.inventory(run / "public"),
                "release": {"release_date": "2026-12-04"},
            },
        )
        return run

    def test_data_release_carries_tag_without_a_second_token_input(self):
        run = self.pipeline()
        args = self.arguments("data", run=run, export_artwork_source=self.base / "public")
        with (
            patch(
                "maimai_intelligence.source_identity.source_implementation_hash",
                return_value="fixture",
            ),
            redirect_stdout(io.StringIO()),
        ):
            data.prepare(args)
        self.assertTrue(self.check(args.release, "0" * 32)["enabled"])
        receipt = tool.read(args.release / "preparation.json")
        self.assertEqual(
            set(receipt["differences_from_pipeline_output"]["analytics_sitemap_dates"]),
            {"sitemap-pages.xml", "sitemap.xml"},
        )
        for name in tool.files(self.base / "public"):
            if name.startswith("sitemap"):
                self.assertEqual(
                    tool.raw_file(args.release / "public" / name),
                    tool.raw_file(self.base / "public" / name),
                )

    def prepare_data(self, args):
        with (
            patch(
                "maimai_intelligence.source_identity.source_implementation_hash",
                return_value="fixture",
            ),
            redirect_stdout(io.StringIO()),
        ):
            data.prepare(args)

    def test_data_retains_retired_pages_for_inherited_explicit_and_disabled_choices(self):
        kept = self.retired()
        run = self.pipeline(preserve=True)
        for name, options, token in (
            ("data-inherit", {}, "0" * 32),
            ("data-rotate", {"web_analytics_token": "1" * 32}, "1" * 32),
            ("data-disable", {"without_web_analytics": True}, None),
        ):
            args = self.arguments(
                name, run=run, export_artwork_source=self.base / "public", **options
            )
            with self.subTest(name=name):
                self.prepare_data(args)
                evidence = self.check(args.release, token)
                self.assertEqual(evidence["kept_approved_pages"], sorted(kept))
                self.assertEqual(
                    evidence["kept_approved_chosen_token"], 2 if token == "0" * 32 else 0
                )
                self.assertEqual(
                    evidence["kept_approved_other_token"], 0 if token == "0" * 32 else 2
                )
                for page in kept:
                    self.assertEqual(
                        tool.raw_file(self.base / "public" / page),
                        tool.raw_file(args.release / "public" / page),
                    )

    def test_data_rejects_localized_sitemap_and_url_changes(self):
        run = self.pipeline()
        for index, name in enumerate(("sitemap-en.xml", "sitemap-pages.xml", "sitemap.xml")):
            path = run / "public" / name
            original = path.read_bytes()
            changed = original.replace(b"https://maimai.party/", b"https://maimai.party/changed/")
            self.assertNotEqual(changed, original)
            path.write_bytes(changed)
            receipt = tool.read(run / "ready.json")
            receipt["files"] = tool.inventory(run / "public")
            (run / "ready.json").write_bytes(tool.encoded(receipt))
            args = self.arguments(
                "bad-sitemap-" + str(index), run=run, export_artwork_source=self.base / "public"
            )
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "sitemap|Unexpected difference"),
            ):
                self.prepare_data(args)
            path.write_bytes(original)

    def test_data_changed_catalog_keeps_new_changed_and_unchanged_songs(self):
        import shutil

        from maimai_intelligence.lab import build_lab
        from maimai_intelligence.snapshots import canonical

        package = self.root / "changed-package"
        shutil.copytree(self.root / "package", package)
        rows = tool.read(package / "catalog.json")
        rows[0]["level"] = "15"
        # A new song uses the fixture's second chart, with canonical identity
        # updated in both catalog and navigation preparation inputs.
        navigation = tool.read(package / "navigation.json")
        chart_id = rows[1]["chart_id"]
        rows[1]["song_id"] = "synthetic:new-song"
        navigation["charts"][chart_id]["song_id"] = "synthetic:new-song"
        for name, value in (("catalog.json", rows), ("navigation.json", navigation)):
            raw = canonical(value)
            (package / name).write_bytes(raw)
            manifest = tool.read(package / "package.json")
            next(row for row in manifest["files"] if row["path"] == name).update(
                tool.fingerprint(raw)
            )
            (package / "package.json").write_bytes(canonical(manifest))
        browser = self.root / "changed-browser"
        build_lab(package, browser, catalog_version="fixture-v2")
        original_source = self.root / "preview"
        manifest = tool.read(browser / "manifest.json")
        old = tool.read(original_source / "manifest.json")
        manifest["releases"].extend(old["releases"])
        (browser / "manifest.json").write_bytes(canonical(manifest))
        for entry in old["releases"]:
            for reference in (entry, entry["integration"]):
                target = browser / reference["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((original_source / reference["path"]).read_bytes())
        run = self.pipeline(browser=browser, preserve=True)
        args = self.arguments("changed-data", run=run, export_artwork_source=self.base / "public")
        from maimai_intelligence.sitemap_dates import date_sitemaps

        with patch("maimai_intelligence.sitemap_dates.date_sitemaps", wraps=date_sitemaps) as dates:
            self.prepare_data(args)
        self.assertIs(dates.call_args.kwargs["home_catalog_unchanged"], False)
        self.check(args.release, "0" * 32)
        self.assertEqual(tool.read(args.release / "public/manifest.json")["default"], "fixture-v2")
        before = tool.read(self.base / "public/permalinks.json")
        after = tool.read(args.release / "public/permalinks.json")
        self.assertIn("synthetic:new-song", after["songs"])
        from maimai_intelligence.sitemap_dates import page_content, song_content_reader

        before_song = song_content_reader(lambda name: tool.raw_file(self.base / "public" / name))
        after_song = song_content_reader(lambda name: tool.raw_file(args.release / "public" / name))

        states = set()
        for song, slug in after["songs"].items():
            name = "en/songs/" + slug + "/index.html"
            path = args.release / "public" / name
            if song not in before["songs"]:
                states.add("new")
            elif path.is_file():
                old_raw = tool.raw_file(self.base / "public" / name)
                states.add(
                    "unchanged"
                    if page_content(name, old_raw, before_song)
                    == page_content(name, path.read_bytes(), after_song)
                    else "changed"
                )
        self.assertEqual(states, {"new", "changed", "unchanged"})

    def test_unverifiable_inheritance_or_excluded_tag_is_refused(self):
        rows = tool.files(self.base / "public")
        current = tool.analytics_record(self.base / "public", rows)
        (self.base / "preparation.json").unlink()
        with self.assertRaisesRegex(ValueError, "cannot inherit"):
            tool.analytics_choice(self.arguments("bad"), self.base, current)
        support = self.base / "public/support.html"
        support.write_bytes(insert_beacon(support.read_bytes(), "0" * 32))
        with self.assertRaisesRegex(ValueError, "scope"):
            tool.analytics_record(self.base / "public", rows)

    def test_inventory_and_analytics_receipt_cannot_hide_a_missing_tag(self):
        index = self.base / "public/index.html"
        index.write_bytes(index.read_bytes().replace(beacon_tag("0" * 32), b""))
        record_inventory(self.base)
        with self.assertRaisesRegex(ValueError, "scope|record"):
            tool.baseline(self.base)

    def test_a_record_cannot_call_a_generated_page_kept(self):
        """Which pages were kept is known afterwards only from the record. A page the
        release's own sitemaps list was generated by its source, so the record cannot
        excuse it as kept; and the record must be an object at all."""
        public = self.base / "public"
        page = sorted(tool.sitemap_pages(public, tool.files(public)) - {"index.html"})[0]
        target = public / page
        target.write_bytes(target.read_bytes().replace(beacon_tag("0" * 32), b""))
        record_inventory(self.base)
        rows = tool.files(public)
        record = tool.analytics_record(public, rows, regenerated=set(rows) - {page})
        self.assertEqual(
            (record["kept_approved_pages"], record["kept_approved_untagged"]), ([page], 1)
        )
        (self.base / "preparation.json").write_bytes(tool.encoded({"web_analytics": record}))
        with self.assertRaisesRegex(ValueError, "listed in the release's sitemaps"):
            tool.baseline(self.base)
        (self.base / "preparation.json").write_bytes(tool.encoded({"web_analytics": None}))
        with self.assertRaisesRegex(ValueError, "Invalid Web Analytics preparation record"):
            tool.baseline(self.base)

    def staging_arguments(self):
        build = self.root / "staging-browser"
        staging_build(build)
        args = staging.arguments(
            [
                "--source",
                str(REPO),
                "--expected-commit",
                COMMIT,
                "--base-release",
                str(self.base),
                "--base-commit",
                COMMIT,
                "--staging-browser",
                str(build),
                "--release",
                str(self.root / "staging"),
                "--compatibility-date",
                "2026-12-01",
                "--release-date",
                "2026-12-04",
            ]
        )
        return args

    def test_staging_retired_tagged_pages_require_opt_in_and_are_recorded(self):
        kept = self.retired()
        args = self.staging_arguments()
        with (
            patch.object(staging, "require_own_library"),
            redirect_stdout(io.StringIO()),
            self.assertRaisesRegex(ValueError, "allow-base-app-pages"),
        ):
            staging.prepare(args)
        args.allow_base_app_pages = True
        args.release = self.root / "staging-allowed"
        with patch.object(staging, "require_own_library"), redirect_stdout(io.StringIO()):
            staging.prepare(args)
        _, _, _, evidence = tool.baseline(args.release, staging=True)
        self.assertFalse(evidence["enabled"])
        self.assertEqual(evidence["tagged_pages"], 0)
        self.assertEqual(evidence["kept_approved_other_token"], 2)
        self.assertEqual(evidence["kept_approved_pages"], sorted(kept))
        for name in kept:
            self.assertEqual(
                tool.raw_file(self.base / "public" / name),
                tool.raw_file(args.release / "public" / name),
            )

    def test_staging_from_tagged_production_has_no_tags(self):
        args = self.staging_arguments()
        with patch.object(staging, "require_own_library"), redirect_stdout(io.StringIO()):
            staging.prepare(args)
        public = self.root / "staging/public"
        self.assertFalse(
            verify_pages(tool.files(public), lambda name: tool.raw_file(public / name), None)[
                "enabled"
            ]
        )

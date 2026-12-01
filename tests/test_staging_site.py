"""The staging site is assembled like a release, with the staging browser and nothing else."""

import gzip
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from maimai_intelligence import public_release
from maimai_intelligence.browser_bundle import browser_assets
from maimai_intelligence.catalog_document import decode_catalog_document
from maimai_intelligence.lab import build_lab
from scripts import prepare_data_release as data
from scripts import prepare_interface_release as tool
from scripts import prepare_staging_site as staging
from scripts import site_worker
from tests.lab_fixture import write_package

REPO = Path(__file__).resolve().parents[1]
ORIGIN = "https://staging.maimai.party"
STAGING_ENTRY = "browser/browser-entry-STAGING1.js"
# What the fabricated entry gains: other bytes, with the staging origin among them.
NAMES_ORIGIN = b'\n//"' + ORIGIN.encode() + b'"\n'
# The class below replaces this check while it assembles; one test runs the real one.
REQUIRE_OWN_LIBRARY = staging.require_own_library


def committed(*args):
    """Stands in for Git: the committed file is the one in the working tree."""
    if args[0] != "show":
        raise AssertionError(args)
    return (REPO / args[1].split(":", 1)[1]).read_bytes()


def receipt_for(production, manifest_raw):
    return {
        "schema_version": "maimai-staging-browser-1",
        "usage_origin": ORIGIN,
        "production_manifest_sha256": tool.sha(production),
        "staging_manifest_sha256": tool.sha(manifest_raw),
        "usage_adapter": "web/src/usage-staging.ts",
        "public_request_credentials": "same-origin",
        "offline_request_credentials": "omit",
        "shared_entry": "web/src/browser-entry.ts",
    }


def staging_build(folder, *, marker=NAMES_ORIGIN):
    """A folder shaped like ``node build.mjs --staging-output``: the packaged graph with
    another hosted entry. Python never runs the browser, so the entry's bytes only have
    to differ and to name the staging origin."""
    graph, assets = browser_assets()
    graph = json.loads(json.dumps(graph))
    old = graph["entries"]["hosted"]
    body = assets[old] + marker
    del graph["assets"][old]
    graph["assets"][STAGING_ENTRY] = tool.fingerprint(body)
    graph["entries"]["hosted"] = STAGING_ENTRY
    written = {
        name: raw for name, raw in assets.items() if name not in (old, "browser-assets.json")
    }
    written[STAGING_ENTRY] = body
    written["browser-assets.json"] = (json.dumps(graph, indent=2) + "\n").encode()
    receipt = receipt_for(assets["browser-assets.json"], written["browser-assets.json"])
    written["staging-build.json"] = (json.dumps(receipt, indent=2) + "\n").encode()
    for name, raw in written.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return old


def production_release(root):
    """A release folder as the production tools leave one: the public tree with the Web
    Analytics allowance, the planner input and the recorded inventory."""
    preview = root / "preview"
    build_lab(write_package(root / "package"), preview, catalog_version="fixture-v1")
    base = root / "base"
    base.mkdir()
    public_release.build_public_release(
        preview, base / "public", preserve_web_analytics=True, release_date="2026-11-24"
    )
    manifest = tool.read(base / "public" / "manifest.json")
    entry = next(row for row in manifest["releases"] if row["version"] == manifest["default"])
    raw, integration = public_release.read_public_catalog_inputs(base / "public", entry)
    source = tool.read(preview / "manifest.json")
    source_entry = next(row for row in source["releases"] if row["version"] == source["default"])
    document = decode_catalog_document(source_entry, raw, integration)
    data.retain_planner_input(preview, base / "planner-input", document)
    with (base / "inventory.json.gz").open("xb") as stream:
        stream.write(gzip.compress(tool.encoded(tool.inventory(base / "public")), mtime=0))
    return base


def assemble(arguments):
    """Run the tool, keeping the summary it prints out of the test output."""
    with redirect_stdout(io.StringIO()):
        staging.prepare(arguments)


def tree(root):
    return {name: path.read_bytes() for name, path in tool.files(root).items()}


class StagingSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.object(tool, "SOURCE", REPO))
        cls.enterClassContext(patch.object(tool, "git", committed))
        cls.enterClassContext(patch.object(tool, "bind_source", lambda commit: None))
        cls.enterClassContext(patch.object(staging, "require_own_library", lambda: None))
        cls.enterClassContext(patch.object(staging, "FREE_RESERVE", 0))
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.base = production_release(cls.root)
        cls.build = cls.root / "staging-browser"
        cls.production_entry = staging_build(cls.build)
        cls.site = cls.root / "staging-1"
        assemble(cls.arguments(cls.base, cls.site))

    @classmethod
    def arguments(cls, base, release, **changes):
        return SimpleNamespace(
            **{
                "base_release": base,
                "release": release,
                "expected_commit": "0" * 40,
                "base_commit": "1" * 40,
                "staging_browser": cls.build,
                "compatibility_date": "2026-12-01",
                "allow_invitation_change": False,
                "allow_redirects_change": False,
                "release_date": "2026-12-01",
                **changes,
            }
        )

    def test_the_site_is_the_base_release_generated_with_the_staging_browser(self):
        before, after = tree(self.base / "public"), tree(self.site / "public")
        self.assertLessEqual(set(before), set(after))
        for name in before:
            if name.startswith(tool.DATA) or name in ("manifest.json", "permalinks.json"):
                self.assertEqual(after[name], before[name], name)
        pages = [name for name in after if name.endswith(".html")]
        self.assertGreater(len(pages), 20)
        # Production's pages allow Web Analytics and name production's entry. No staging
        # page does either, and every page that starts the app starts the staging entry.
        self.assertIn(b"cloudflareinsights", before["index.html"])
        self.assertIn(self.production_entry.encode(), before["index.html"])
        started = 0
        for name in pages:
            self.assertNotIn(b"cloudflareinsights", after[name], name)
            self.assertNotIn(self.production_entry.encode(), after[name], name)
            if b"data-maimai-browser" in after[name]:
                started += 1
                self.assertIn(STAGING_ENTRY.encode(), after[name], name)
        self.assertGreater(started, 20)
        self.assertEqual(
            after["browser-assets.json"], (self.build / "browser-assets.json").read_bytes()
        )
        self.assertEqual(after[STAGING_ENTRY], (self.build / STAGING_ENTRY).read_bytes())
        self.assertEqual(
            json.loads(after["browser-resources.json"])["entry"]["path"], STAGING_ENTRY
        )
        # The build's receipt marks the planner input and is never a public file.
        self.assertNotIn("staging-build.json", after)
        self.assertTrue((self.site / "planner-input" / "staging-build.json").is_file())
        self.assertEqual(
            {"browser/" + name for name in tool.files(self.site / "planner-input" / "browser")},
            {name for name in tool.files(self.build) if name.startswith("browser/")},
        )

    def test_every_file_is_answered_noindex_and_nothing_else_about_headers_changes(self):
        before = (self.base / "public" / "_headers").read_text("utf-8").split("\n")
        after = (self.site / "public" / "_headers").read_text("utf-8").split("\n")
        at = after.index("/*")
        self.assertEqual(after[at + 1], "  X-Robots-Tag: noindex")
        self.assertEqual(after[: at + 1] + after[at + 2 :], before)
        receipt = tool.read(self.site / "preparation.json")
        self.assertEqual(
            [
                line
                for line in receipt["metadata_changes"]["headers_diff"].splitlines()
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            ],
            ["+  X-Robots-Tag: noindex"],
        )

    def test_the_staging_browser_does_not_give_the_song_pages_a_new_date(self):
        sitemaps = tool.read(self.site / "preparation.json")["metadata_changes"]["sitemaps"]
        # The home page is compared byte for byte and is dated; a song page is compared
        # without its browser files and its policy, and keeps the date it had.
        self.assertEqual(sitemaps["sitemap-pages.xml"]["release_date"], 1)
        localized = [row for name, row in sitemaps.items() if name[8:-4] in ("en", "ja", "ko")]
        self.assertEqual(len(localized), 3)
        for row in localized:
            self.assertEqual((row["changed"], row["release_date"]), (False, 0))
            self.assertEqual(row["kept_date"], row["entries"])

    def test_the_folder_names_the_staging_worker_and_records_what_it_is(self):
        self.assertEqual(
            (self.site / "worker.jsonc").read_text("utf-8"),
            site_worker.configuration(
                "maimai-party-site-staging", "2026-12-01", self.site / "public"
            ),
        )
        receipt = tool.read(self.site / "preparation.json")
        self.assertEqual(receipt["schema"], "maimai-staging-site-1")
        self.assertEqual(receipt["worker"], "maimai-party-site-staging")
        self.assertEqual(receipt["published"], False)
        self.assertEqual(receipt["base_is_a_staging_site"], False)
        self.assertEqual(receipt["staging_browser"]["entry"], STAGING_ENTRY)
        self.assertEqual(
            receipt["staging_browser"]["receipt"],
            json.loads((self.build / "staging-build.json").read_text("utf-8")),
        )
        self.assertEqual(
            receipt["worker_configuration_sha256"],
            tool.sha((self.site / "worker.jsonc").read_bytes()),
        )
        with gzip.open(self.site / "inventory.json.gz", "rb") as stream:
            raw = stream.read()
        self.assertEqual(receipt["inventory_sha256"], tool.sha(raw))
        rows = json.loads(raw)
        tool.verify(self.site / "public", rows)
        self.assertEqual(receipt["files"], len(rows))
        self.assertEqual(receipt["removed_files"], 0)
        self.assertEqual(receipt["added_other"], sorted(receipt["added_other"]))
        self.assertIn(STAGING_ENTRY, receipt["added_other"])
        self.assertIn("_headers", receipt["changed_other"])
        self.assertEqual(
            receipt["changed_files"],
            receipt["changed_pages"] + len(receipt["changed_other"]),
        )
        self.assertEqual(sum(receipt["changed_by_kind"].values()), receipt["changed_files"])

    def test_a_staging_site_is_a_base_for_the_next_staging_site_and_for_nothing_else(self):
        second = self.root / "staging-2"
        assemble(self.arguments(self.site, second))
        self.assertEqual(tree(second / "public"), tree(self.site / "public"))
        receipt = tool.read(second / "preparation.json")
        self.assertEqual(receipt["base_is_a_staging_site"], True)
        self.assertEqual((receipt["changed_files"], receipt["added_files"]), (0, 0))
        self.assertEqual(receipt["metadata_changes"]["headers_diff"], "")
        # The production tools read their base through this, without the staging word.
        with self.assertRaisesRegex(ValueError, "base is a staging site"):
            tool.baseline(self.site)
        tool.baseline(self.base)
        # And the library refuses the staging planner the production allowance.
        with self.assertRaisesRegex(ValueError, "staging browser"):
            public_release.plan_public_release(
                self.site / "planner-input", preserve_web_analytics=True
            )

    def test_nothing_is_written_when_the_inputs_are_refused(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            assemble(self.arguments(self.base, self.site))
        target = self.root / "refused"
        cases = (
            ({"compatibility_date": "2026-13-01"}, "compatibility date"),
            ({"release_date": "December 1"}, "Release date"),
            ({"staging_browser": self.base / "planner-input"}, "something other than"),
            # A changed sitemap needs its date here as in a release.
            ({"release_date": None}, "--release-date"),
        )
        for changes, message in cases:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                assemble(self.arguments(self.base, target, **changes))
            if target.exists():
                # Refused after allocation: no public tree and no receipt were written.
                self.assertFalse((target / "public").exists())
                self.assertFalse((target / "preparation.json").exists())
                shutil.rmtree(target)

    def test_the_library_must_be_the_one_in_the_source_being_built(self):
        with (
            patch.object(tool, "SOURCE", self.root / "another-checkout"),
            self.assertRaisesRegex(ValueError, "not the one in the source"),
        ):
            REQUIRE_OWN_LIBRARY()


class StagingBrowser(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.build = self.root / "build"

    def refused(self, message):
        return self.assertRaisesRegex(ValueError, message)

    def rewrite_receipt(self, **changes):
        path = self.build / "staging-build.json"
        path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), **changes}), "utf-8")

    def test_a_staging_build_is_accepted_whole(self):
        staging_build(self.build)
        graph, assets, receipt = staging.staging_browser(self.build)
        self.assertEqual(graph["entries"]["hosted"], STAGING_ENTRY)
        self.assertEqual(
            set(assets), {name for name in tool.files(self.build)} - {"staging-build.json"}
        )
        self.assertEqual(receipt, (self.build / "staging-build.json").read_bytes())

    def test_the_folder_holds_the_graph_and_the_receipt_and_nothing_else(self):
        staging_build(self.build)
        (self.build / "browser" / "left-over-ABCDEFGH.js").write_bytes(b"1")
        with self.refused("something other than"):
            staging.staging_browser(self.build)
        (self.build / "browser" / "left-over-ABCDEFGH.js").unlink()
        (self.build / "staging-build.json").unlink()
        with self.refused("something other than"):
            staging.staging_browser(self.build)

    def test_every_file_is_held_to_the_manifest(self):
        staging_build(self.build)
        with (self.build / STAGING_ENTRY).open("ab") as stream:
            stream.write(b" ")
        with self.refused("integrity mismatch"):
            staging.staging_browser(self.build)
        (self.build / STAGING_ENTRY).unlink()
        with self.refused("lacks a file its manifest names"):
            staging.staging_browser(self.build)

    def test_the_receipt_is_the_one_a_staging_build_of_this_source_writes(self):
        for changes in (
            {"usage_origin": "https://maimai.party"},
            {"usage_origin": "https://maimai-party-staging.pages.dev"},
            {"production_manifest_sha256": "0" * 64},
            {"staging_manifest_sha256": "0" * 64},
            {"usage_adapter": "web/src/usage.ts"},
            {"public_request_credentials": "omit"},
            {"extra": True},
        ):
            with self.subTest(changes=changes):
                shutil.rmtree(self.build, ignore_errors=True)
                staging_build(self.build)
                self.rewrite_receipt(**changes)
                with self.refused("not the one a staging build of this source writes"):
                    staging.staging_browser(self.build)

    def test_the_bytes_are_a_staging_build_whatever_the_receipt_says(self):
        # The packaged production graph under a receipt that describes it faithfully.
        graph, assets = browser_assets()
        for name, raw in assets.items():
            path = self.build / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        receipt = receipt_for(assets["browser-assets.json"], assets["browser-assets.json"])
        (self.build / "staging-build.json").write_text(json.dumps(receipt), "utf-8")
        with self.refused("packaged production entry"):
            staging.staging_browser(self.build)
        # Another entry that never names the staging origin.
        shutil.rmtree(self.build)
        staging_build(self.build, marker=b"\n//another build\n")
        with self.refused("names the staging origin"):
            staging.staging_browser(self.build)


class NoindexEverywhere(unittest.TestCase):
    def test_the_line_goes_into_the_one_rule_for_every_path(self):
        source = b"/media/*\n  Cache-Control: immutable\n/*\n  Referrer-Policy: no-referrer\n"
        self.assertEqual(
            staging.noindex_everywhere(source),
            b"/media/*\n  Cache-Control: immutable\n/*\n  X-Robots-Tag: noindex\n"
            b"  Referrer-Policy: no-referrer\n",
        )

    def test_a_file_without_exactly_one_such_rule_is_refused(self):
        for source in (
            b"/media/*\n  Cache-Control: immutable\n",
            b"/*\n  A: 1\n/*\n  B: 2\n",
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "one rule"):
                staging.noindex_everywhere(source)

    def test_a_rule_that_already_answers_for_robots_is_refused(self):
        with self.assertRaisesRegex(ValueError, "already sets"):
            staging.noindex_everywhere(b"/*\n  A: 1\n  x-robots-tag: all\n/other\n  B: 2\n")
        # Another rule's header is not this rule's.
        self.assertEqual(
            staging.noindex_everywhere(b"/*\n  A: 1\n/support\n  X-Robots-Tag: noindex\n"),
            b"/*\n  X-Robots-Tag: noindex\n  A: 1\n/support\n  X-Robots-Tag: noindex\n",
        )

    def test_the_planner_writes_a_file_this_can_mark(self):
        with tempfile.TemporaryDirectory() as directory:
            preview = Path(directory) / "preview"
            build_lab(
                write_package(Path(directory) / "package"), preview, catalog_version="fixture-v1"
            )
            headers = public_release.plan_public_release(preview).assets["_headers"]
        marked = staging.noindex_everywhere(headers).decode("utf-8")
        self.assertEqual(marked.count("\n/*\n  X-Robots-Tag: noindex\n"), 1)
        self.assertEqual(
            marked.replace("/*\n  X-Robots-Tag: noindex\n", "/*\n", 1).encode(), headers
        )


if __name__ == "__main__":
    unittest.main()

"""The staging site is assembled like a release, with the staging browser and nothing else."""

import gzip
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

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
COMMIT = "0" * 40
# What the fabricated files gain: other bytes, with the staging origin among them.
NAMES_ORIGIN = b'\n//"' + ORIGIN.encode() + b'"\n'
# A page the base holds and the source no longer generates.
RETIRED = "en/songs/retired-fixture-song/index.html"
LOCALES = ("en", "ja", "ko", "zh-hans", "id")
RENDERER = "browser/score-export-canvas-"
# The class below replaces this check while it assembles; one test runs the real one.
REQUIRE_OWN_LIBRARY = staging.require_own_library


def committed(*args):
    """Stands in for Git: the committed file is the one in the working tree."""
    if args[0] != "show":
        raise AssertionError(args)
    return (REPO / args[1].split(":", 1)[1]).read_bytes()


def made_from(*more):
    """The files of this checkout a staging build says it was made from."""
    return {
        name: tool.sha((REPO / name).read_bytes()) for name in (*staging.REQUIRED_INPUTS, *more)
    }


def receipt_for(production, manifest_raw, inputs=None):
    return {
        "schema_version": "maimai-staging-browser-2",
        "usage_origin": ORIGIN,
        "production_manifest_sha256": tool.sha(production),
        "staging_manifest_sha256": tool.sha(manifest_raw),
        "usage_adapter": "web/src/usage-staging.ts",
        "public_request_credentials": "same-origin",
        "offline_request_credentials": "omit",
        "shared_entry": "web/src/browser-entry.ts",
        "inputs": made_from() if inputs is None else inputs,
    }


def staging_build(
    folder, *, tag="STAGING1", entry_gains=NAMES_ORIGIN, preload_gains=b"\n//\n", change=None
):
    """A folder shaped like ``node build.mjs --staging-output``: the packaged graph with
    another hosted entry, another first preload and another image export renderer, as the
    real build's are. The renderer is neither an entry nor a preload: the browser asks for
    it only when an image is made. Python never runs the browser, so their bytes only have
    to differ, and the entry to name the staging origin. Returns the names it gave and the
    packaged names they stand for."""
    graph, assets = browser_assets()
    graph = json.loads(json.dumps(graph))
    written = {name: raw for name, raw in assets.items() if name != "browser-assets.json"}
    old_entry, old_preload = graph["entries"]["hosted"], graph["preloads"][0]
    (old_lazy,) = (name for name in graph["assets"] if name.startswith(RENDERER))
    entry, preload = f"browser/browser-entry-{tag}.js", f"browser/application-{tag}.js"
    lazy = f"{RENDERER}{tag}.js"
    for old, new, gains in (
        (old_entry, entry, entry_gains),
        (old_preload, preload, preload_gains),
        (old_lazy, lazy, b"\n//\n"),
    ):
        written[new] = written.pop(old) + gains
        del graph["assets"][old]
        graph["assets"][new] = tool.fingerprint(written[new])
    graph["entries"]["hosted"] = entry
    graph["preloads"] = [preload, *graph["preloads"][1:]]
    if change is not None:
        change(graph, written)
    written["browser-assets.json"] = (json.dumps(graph, indent=2) + "\n").encode()
    receipt = receipt_for(assets["browser-assets.json"], written["browser-assets.json"])
    written["staging-build.json"] = (json.dumps(receipt, indent=2) + "\n").encode()
    for name, raw in written.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return SimpleNames(entry, preload, lazy, old_entry, old_preload, old_lazy)


class SimpleNames:
    def __init__(self, entry, preload, lazy, production_entry, production_preload, production_lazy):
        self.entry, self.preload, self.lazy = entry, preload, lazy
        self.production_entry, self.production_preload = production_entry, production_preload
        self.production_lazy = production_lazy


def record_inventory(release):
    with (release / "inventory.json.gz").open("wb") as stream:
        stream.write(gzip.compress(tool.encoded(tool.inventory(release / "public")), mtime=0))


def production_release(root, *, web_analytics_token=None):
    """A release folder as the production tools leave one: the public tree with the Web
    Analytics allowance and sitemap dates, the planner input and the recorded inventory."""
    preview = root / "preview"
    build_lab(write_package(root / "package"), preview, catalog_version="fixture-v1")
    base = root / "base"
    base.mkdir()
    public_release.build_public_release(
        preview,
        base / "public",
        preserve_web_analytics=True,
        release_date="2026-11-24",
        web_analytics_token=web_analytics_token,
    )
    manifest = tool.read(base / "public" / "manifest.json")
    entry = next(row for row in manifest["releases"] if row["version"] == manifest["default"])
    raw, integration = public_release.read_public_catalog_inputs(base / "public", entry)
    source = tool.read(preview / "manifest.json")
    source_entry = next(row for row in source["releases"] if row["version"] == source["default"])
    document = decode_catalog_document(source_entry, raw, integration)
    data.retain_planner_input(preview, base / "planner-input", document)
    record_inventory(base)
    if web_analytics_token is not None:
        tool.save(
            base / "preparation.json",
            {"web_analytics": tool.analytics_record(base / "public", tool.files(base / "public"))},
        )
    return base


def with_a_retired_page(base, copy):
    """A copy of a release that also holds the page of a song the catalog no longer has,
    as a real release can: an earlier page, which starts that release's browser."""
    shutil.copytree(base, copy)
    song_page = next(
        path
        for name, path in sorted(tool.files(copy / "public").items())
        if name.startswith("en/songs/") and name.endswith("/index.html")
    )
    retired = copy / "public" / RETIRED
    retired.parent.mkdir(parents=True)
    retired.write_bytes(song_page.read_bytes())
    record_inventory(copy)
    return copy


def assemble(arguments):
    """Run the tool, keeping the summary it prints out of the test output."""
    with redirect_stdout(io.StringIO()):
        staging.prepare(arguments)


def tree(root):
    return {name: path.read_bytes() for name, path in tool.files(root).items()}


class StagingSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bound = Mock()
        cls.enterClassContext(patch.object(tool, "SOURCE", REPO))
        cls.enterClassContext(patch.object(tool, "git", committed))
        cls.enterClassContext(patch.object(tool, "bind_source", cls.bound))
        cls.enterClassContext(patch.object(staging, "require_own_library", lambda: None))
        cls.enterClassContext(patch.object(staging, "FREE_RESERVE", 0))
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.base = production_release(cls.root)
        cls.build = cls.root / "staging-browser"
        cls.names = staging_build(cls.build)
        cls.site = cls.root / "staging-1"
        assemble(cls.arguments(cls.base, cls.site))
        cls.bound_while_assembling = list(cls.bound.call_args_list)

    @classmethod
    def arguments(cls, base, release, *options, build=None, **values):
        """What the command line gives ``prepare``, through the tool's own parser."""
        given = {
            "--source": REPO,
            "--expected-commit": COMMIT,
            "--base-release": base,
            "--base-commit": "1" * 40,
            "--staging-browser": build or cls.build,
            "--release": release,
            "--compatibility-date": "2026-12-01",
            "--release-date": "2026-12-01",
            **values,
        }
        argv = [str(item) for pair in given.items() if pair[1] is not None for item in pair]
        return staging.arguments([*argv, *options])

    def test_every_generated_page_starts_the_staging_browser_and_only_it(self):
        before, after = tree(self.base / "public"), tree(self.site / "public")
        self.assertLessEqual(set(before), set(after))
        for name in before:
            if name.startswith(tool.DATA) or name in ("manifest.json", "permalinks.json"):
                self.assertEqual(after[name], before[name], name)
        names = self.names
        # Production's pages allow Web Analytics, start production's entry and preload
        # production's files. No generated staging page does any of it.
        for mark in (b"cloudflareinsights", names.production_entry, names.production_preload):
            mark = mark if isinstance(mark, bytes) else mark.encode()
            self.assertIn(mark, before["index.html"])
        pages = [name for name in after if name.endswith(".html")]
        started = 0
        for name in pages:
            self.assertNotIn(b"cloudflareinsights", after[name], name)
            self.assertNotIn(names.production_entry.encode(), after[name], name)
            self.assertNotIn(names.production_preload.encode(), after[name], name)
            if b"data-maimai-browser" in after[name]:
                started += 1
                self.assertIn(names.entry.encode(), after[name], name)
                self.assertIn(names.preload.encode(), after[name], name)
        self.assertGreater(started, 20)
        self.assertEqual(
            after["browser-assets.json"], (self.build / "browser-assets.json").read_bytes()
        )
        self.assertEqual(after[names.entry], (self.build / names.entry).read_bytes())
        resources = json.loads(after["browser-resources.json"])
        self.assertEqual(resources["entry"]["path"], names.entry)
        self.assertNotIn(b"cloudflareinsights", after[resources["shell"]["path"]])
        self.assertIn(b"cloudflareinsights", before[resources_of(before)["shell"]["path"]])
        # The build's receipt marks the planner input and is never a public file.
        self.assertNotIn("staging-build.json", after)
        self.assertTrue((self.site / "planner-input" / "staging-build.json").is_file())
        self.assertEqual(
            {"browser/" + name for name in tool.files(self.site / "planner-input" / "browser")},
            {name for name in tool.files(self.build) if name.startswith("browser/")},
        )

    def test_a_part_the_browser_asks_for_later_is_the_staging_build_s_too(self):
        # The image export renderer is loaded only when an image is made. A staging build
        # changes it (its artwork request carries the session), so the site must publish
        # the build's own, name it in the graph, and keep the base's file where it was.
        before, after = tree(self.base / "public"), tree(self.site / "public")
        names = self.names
        self.assertEqual(after[names.lazy], (self.build / names.lazy).read_bytes())
        self.assertEqual(after[names.production_lazy], before[names.production_lazy])
        self.assertNotEqual(after[names.lazy], after[names.production_lazy])
        graph = json.loads(after["browser-assets.json"])
        self.assertIn(names.lazy, graph["assets"])
        self.assertNotIn(names.production_lazy, graph["assets"])
        self.assertNotIn(names.lazy, [graph["entries"]["hosted"], *graph["preloads"]])
        planned = tool.files(self.site / "planner-input" / "browser")
        self.assertIn(names.lazy.removeprefix("browser/"), planned)
        self.assertNotIn(names.production_lazy.removeprefix("browser/"), planned)
        self.assertIn(names.lazy, tool.read(self.site / "preparation.json")["added_other"])

    def test_a_base_page_that_starts_another_browser_is_refused_unless_kept_on_purpose(self):
        base = with_a_retired_page(self.base, self.root / "base-with-a-retired-page")
        refused = self.root / "retired-page-refused"
        with self.assertRaisesRegex(
            ValueError, "holds 1 page.*--allow-base-app-pages.*retired-fixture-song"
        ):
            assemble(self.arguments(base, refused))
        self.assertEqual([path.name for path in refused.iterdir()], ["planner-input"])
        site = self.root / "retired-page-kept"
        assemble(self.arguments(base, site, "--allow-base-app-pages"))
        before = (base / "public" / RETIRED).read_bytes()
        self.assertEqual((site / "public" / RETIRED).read_bytes(), before)
        self.assertIn(self.names.production_entry.encode(), before)
        pages = tool.read(site / "preparation.json")["pages"]
        self.assertEqual(pages["kept_from_the_base_without_regeneration"], 1)
        self.assertEqual(pages["of_those_starting_the_base_browser"], 1)
        self.assertEqual(pages["first_of_those"], [RETIRED])
        # A base without such a page, as the live release is, records none.
        pages = tool.read(self.site / "preparation.json")["pages"]
        self.assertEqual(pages["of_those_starting_the_base_browser"], 0)
        self.assertEqual(pages["first_of_those"], [])
        self.assertGreater(pages["generated_starting_the_staging_browser"], 20)
        self.assertGreater(pages["generated"], pages["generated_starting_the_staging_browser"])

    def test_every_file_is_answered_noindex_and_nothing_else_about_headers_changes(self):
        before = (self.base / "public" / "_headers").read_text("utf-8").split("\n")
        after = (self.site / "public" / "_headers").read_text("utf-8").split("\n")
        at = after.index("/*")
        self.assertEqual(after[at + 1], "  X-Robots-Tag: noindex")
        self.assertEqual(after[: at + 1] + after[at + 2 :], before)
        receipt = tool.read(self.site / "preparation.json")
        self.assertEqual(receipt["headers_against_the_base"], "noindex line only")
        # The record says the option was not given, though the one line went through.
        self.assertEqual(receipt["metadata_changes"]["allow_headers_change"], False)
        self.assertEqual(
            [
                line
                for line in receipt["metadata_changes"]["headers_diff"].splitlines()
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            ],
            ["+  X-Robots-Tag: noindex"],
        )

    def test_any_other_change_to_headers_needs_the_opt_in_as_in_a_release(self):
        base = self.root / "base-with-older-headers"
        shutil.copytree(self.base, base)
        headers = base / "public" / "_headers"
        text = headers.read_text("utf-8")
        self.assertEqual(text.count("  Access-Control-Allow-Origin: *\n"), 1)
        headers.write_text(
            text.replace("  Access-Control-Allow-Origin: *\n", ""), "utf-8", newline="\n"
        )
        record_inventory(base)
        refused = self.root / "older-headers-refused"
        with self.assertRaisesRegex(ValueError, "_headers changed; pass --allow-headers-change"):
            assemble(self.arguments(base, refused))
        self.assertFalse((refused / "public").exists())
        site = self.root / "older-headers-allowed"
        assemble(self.arguments(base, site, "--allow-headers-change"))
        receipt = tool.read(site / "preparation.json")
        self.assertEqual(receipt["headers_against_the_base"], "other")
        self.assertEqual(receipt["metadata_changes"]["allow_headers_change"], True)
        self.assertEqual(
            sorted(
                line
                for line in receipt["metadata_changes"]["headers_diff"].splitlines()
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            ),
            ["+  Access-Control-Allow-Origin: *", "+  X-Robots-Tag: noindex"],
        )

    def test_the_staging_browser_does_not_give_the_song_pages_a_new_date(self):
        sitemaps = tool.read(self.site / "preparation.json")["metadata_changes"]["sitemaps"]
        # The home page is compared byte for byte and is dated; a song page is compared
        # without its browser files and its policy, and keeps the date it had.
        self.assertEqual(sitemaps["sitemap-pages.xml"]["release_date"], 1)
        for locale in LOCALES:
            row = sitemaps[f"sitemap-{locale}.xml"]
            self.assertEqual((row["changed"], row["release_date"]), (False, 0), locale)
            self.assertEqual(row["kept_date"], row["entries"], locale)
            self.assertGreater(row["entries"], 0, locale)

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
        self.assertEqual(receipt["source_commit"], COMMIT)
        build = receipt["staging_browser"]
        self.assertEqual(build["entry"], self.names.entry)
        self.assertEqual(
            build["receipt_sha256"], tool.sha((self.build / "staging-build.json").read_bytes())
        )
        self.assertEqual(build["source_files_checked"], len(made_from()))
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
        self.assertIn(self.names.entry, receipt["added_other"])
        self.assertIn("_headers", receipt["changed_other"])
        self.assertEqual(
            receipt["changed_files"],
            receipt["changed_pages"] + len(receipt["changed_other"]),
        )
        self.assertEqual(sum(receipt["changed_by_kind"].values()), receipt["changed_files"])

    def test_the_source_is_checked_at_the_start_and_again_before_anything_is_published(self):
        self.assertEqual(self.bound_while_assembling, [call(COMMIT), call(COMMIT)])

    def test_the_same_build_on_a_staging_site_changes_nothing(self):
        second = self.root / "staging-same-build"
        assemble(self.arguments(self.site, second))
        self.assertEqual(tree(second / "public"), tree(self.site / "public"))
        receipt = tool.read(second / "preparation.json")
        self.assertEqual(receipt["base_is_a_staging_site"], True)
        self.assertEqual((receipt["changed_files"], receipt["added_files"]), (0, 0))
        self.assertEqual(receipt["metadata_changes"]["headers_diff"], "")
        self.assertEqual(receipt["headers_against_the_base"], "same")
        self.assertEqual(receipt["metadata_changes"]["allow_headers_change"], False)

    def test_another_build_on_a_staging_site_replaces_the_browser_and_keeps_the_files(self):
        build = self.root / "staging-browser-2"
        names = staging_build(build, tag="STAGING2")
        second = self.root / "staging-next-build"
        assemble(self.arguments(self.site, second, build=build))
        after = tree(second / "public")
        # The first staging build's files stay published, as any release's do, but the
        # planner holds the new build only, and every generated page starts it.
        self.assertIn(self.names.entry, after)
        self.assertIn(self.names.lazy, after)
        self.assertEqual(after[names.lazy], (build / names.lazy).read_bytes())
        self.assertEqual(
            {"browser/" + name for name in tool.files(second / "planner-input" / "browser")},
            {name for name in tool.files(build) if name.startswith("browser/")},
        )
        started = [
            name
            for name, body in after.items()
            if name.endswith(".html") and b"data-maimai-browser" in body
        ]
        self.assertGreater(len(started), 20)
        for name in started:
            self.assertIn(names.entry.encode(), after[name], name)
            self.assertIn(names.preload.encode(), after[name], name)
            self.assertNotIn(self.names.entry.encode(), after[name], name)
            self.assertNotIn(self.names.preload.encode(), after[name], name)
        self.assertEqual(after["_headers"], (self.site / "public" / "_headers").read_bytes())

    def test_a_staging_site_is_never_the_base_of_a_production_release(self):
        # The production tools read their base through this, without the staging word.
        with self.assertRaisesRegex(ValueError, "base is a staging site"):
            tool.baseline(self.site)
        tool.baseline(self.base)
        self.assertEqual(
            (tool.is_staging_site(self.site), tool.is_staging_site(self.base)), (True, False)
        )
        # Either mark is enough: the build's receipt in the planner input, or the record.
        for removed in ("planner-input", "preparation.json"):
            copy = self.root / ("staging-without-" + removed)
            shutil.copytree(
                self.site,
                copy,
                ignore=lambda folder, names, removed=removed: (
                    [removed] if Path(folder) == self.site else []
                ),
            )
            with self.subTest(removed=removed), self.assertRaisesRegex(ValueError, "staging site"):
                tool.baseline(copy)
        # A production release's own record does not make it a staging site.
        records = self.root / "records"
        records.mkdir()
        self.assertEqual(tool.is_staging_site(records), False)
        for value, expected in (
            ({"schema": "maimai-interface-release-1"}, False),
            ({"schema": "maimai-data-release-1"}, False),
            ([], False),
            ({"schema": "maimai-staging-site-1"}, True),
        ):
            (records / "preparation.json").write_text(json.dumps(value), "utf-8")
            self.assertEqual(tool.is_staging_site(records), expected, value)
        # And the library refuses the staging planner the production allowance.
        with self.assertRaisesRegex(ValueError, "staging browser"):
            public_release.plan_public_release(
                self.site / "planner-input", preserve_web_analytics=True
            )

    def test_inputs_refused_before_the_base_is_read_leave_no_folder(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            assemble(self.arguments(self.base, self.site))
        target = self.root / "refused-early"
        cases = (
            ({"--compatibility-date": "2026-13-01"}, "compatibility date"),
            ({"--release-date": "December 1"}, "Release date"),
            ({"--staging-browser": self.base / "planner-input"}, "something other than"),
            ({"--base-release": self.root / "no-such-release"}, "no recorded inventory"),
        )
        for values, message in cases:
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, message):
                assemble(self.arguments(self.base, target, **values))
            self.assertFalse(target.exists())

    def test_a_refusal_after_the_folder_exists_leaves_no_site_and_no_record(self):
        # A changed sitemap needs its date here as in a release, and that is known late.
        target = self.root / "refused-late"
        with self.assertRaisesRegex(ValueError, "--release-date"):
            assemble(self.arguments(self.base, target, **{"--release-date": None}))
        self.assertEqual([path.name for path in target.iterdir()], ["planner-input"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            assemble(self.arguments(self.base, target))

    def test_the_library_must_be_the_one_in_the_source_being_built(self):
        with (
            patch.object(tool, "SOURCE", self.root / "another-checkout"),
            self.assertRaisesRegex(ValueError, "not the one in the source"),
        ):
            REQUIRE_OWN_LIBRARY()
        location = Path(public_release.__file__).resolve()
        if location.parts[-3:-1] == ("src", "maimai_intelligence"):
            # Run from a checkout, as the tool is: that checkout is accepted.
            with patch.object(tool, "SOURCE", location.parents[2]):
                REQUIRE_OWN_LIBRARY()


def resources_of(files):
    return json.loads(files["browser-resources.json"])


class StagingBrowser(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(tool, "SOURCE", REPO))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.build = self.root / "build"

    def refused(self, message):
        return self.assertRaisesRegex(ValueError, message)

    def rebuilt(self, **options):
        shutil.rmtree(self.build, ignore_errors=True)
        return staging_build(self.build, **options)

    def rewrite_receipt(self, **changes):
        path = self.build / "staging-build.json"
        path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), **changes}), "utf-8")

    def test_a_staging_build_is_accepted_whole(self):
        names = self.rebuilt()
        graph, assets, receipt = staging.staging_browser(self.build)
        self.assertEqual(graph["entries"]["hosted"], names.entry)
        self.assertEqual(set(assets), set(tool.files(self.build)) - {"staging-build.json"})
        self.assertEqual(receipt, (self.build / "staging-build.json").read_bytes())

    def test_the_folder_holds_the_graph_and_the_receipt_and_nothing_else(self):
        self.rebuilt()
        (self.build / "browser" / "left-over-ABCDEFGH.js").write_bytes(b"1")
        with self.refused("something other than"):
            staging.staging_browser(self.build)
        (self.build / "browser" / "left-over-ABCDEFGH.js").unlink()
        (self.build / "staging-build.json").unlink()
        with self.refused("something other than"):
            staging.staging_browser(self.build)

    def test_every_file_is_held_to_the_manifest(self):
        names = self.rebuilt()
        with (self.build / names.entry).open("ab") as stream:
            stream.write(b" ")
        with self.refused("integrity mismatch"):
            staging.staging_browser(self.build)
        (self.build / names.entry).unlink()
        with self.refused("lacks a file its manifest names"):
            staging.staging_browser(self.build)

    def test_the_receipt_is_the_one_a_staging_build_of_this_source_writes(self):
        for changes in (
            {"schema_version": "maimai-staging-browser-1"},
            {"usage_origin": "https://maimai.party"},
            {"usage_origin": "https://maimai-party-staging.pages.dev"},
            {"production_manifest_sha256": "0" * 64},
            {"staging_manifest_sha256": "0" * 64},
            {"usage_adapter": "web/src/usage.ts"},
            {"public_request_credentials": "omit"},
            {"extra": True},
        ):
            with self.subTest(changes=changes):
                self.rebuilt()
                self.rewrite_receipt(**changes)
                with self.refused("not the one a staging build of this source writes"):
                    staging.staging_browser(self.build)
        self.rebuilt()
        (self.build / "staging-build.json").write_text("[]", "utf-8")
        with self.refused("not the one a staging build of this source writes"):
            staging.staging_browser(self.build)

    def test_the_build_was_made_from_the_source_being_built(self):
        current = made_from()
        stale = {**current, "web/src/usage-staging.ts": "0" * 64}
        without = {name: value for name, value in current.items() if name != "web/build.mjs"}
        cases = (
            # Made before the staging adapter last changed: nothing else would show it.
            (stale, "made from other source than the one being built: web/src/usage-staging.ts"),
            (made_from("web/src/usage.ts"), "does not list what a staging build is made from"),
            (without, "does not list what a staging build is made from"),
            ([], "does not list what a staging build is made from"),
            ({**current, "web/src/no-such-file.ts": "0" * 64}, "made from other source"),
            ({**current, "../outside.ts": "0" * 64}, "Invalid artifact path"),
        )
        for inputs, message in cases:
            with self.subTest(message=message):
                self.rebuilt()
                self.rewrite_receipt(inputs=inputs)
                with self.refused(message):
                    staging.staging_browser(self.build)
        # The same build held against a source that has changed since: the staging
        # profile, or the compiler configuration, which no module import shows.
        self.rebuilt()
        for changed in ("web/staging-profile.mjs", "web/tsconfig.json", "web/package.json"):
            other = self.root / ("later-source-" + Path(changed).stem)
            for name in current:
                (other / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / name, other / name)
            with (other / changed).open("ab") as stream:
                stream.write(b"\n")
            with (
                self.subTest(changed=changed),
                patch.object(tool, "SOURCE", other),
                self.refused("other source than the one being built: " + changed),
            ):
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
        # The packaged entry's bytes under another name.
        self.rebuilt(entry_gains=b"")
        with self.refused("packaged production entry"):
            staging.staging_browser(self.build)
        # An entry that never names the staging origin, though a file it preloads does.
        self.rebuilt(entry_gains=b"\n//another build\n", preload_gains=NAMES_ORIGIN)
        self.assertIn(
            ORIGIN.encode(), (self.build / "browser/application-STAGING1.js").read_bytes()
        )
        with self.refused("entry does not name the staging origin"):
            staging.staging_browser(self.build)

        def another_offline(graph, written):
            old = graph["entries"]["offline"]
            new = "browser/browser-offline-STAGING9.js"
            written[new] = written.pop(old) + b"\n//\n"
            del graph["assets"][old]
            graph["assets"][new] = tool.fingerprint(written[new])
            graph["entries"]["offline"] = new

        def another_replaces(graph, written):
            graph["replaces"] = graph["replaces"][:-1]

        def another_recovery(graph, written):
            old = graph["recoveryPagination"]
            body = written.pop(old) + b"\n"
            new = "browser/recovery-pagination-" + tool.sha(body)[:16] + ".js"
            written[new] = body
            del graph["assets"][old]
            graph["assets"][new] = tool.fingerprint(body)
            graph["recoveryPagination"] = new

        for change in (another_offline, another_replaces, another_recovery):
            with self.subTest(change=change.__name__):
                self.rebuilt(change=change)
                with self.refused("outside the hosted graph"):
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
        for source in (
            b"/*\n  A: 1\n  x-robots-tag: all\n/other\n  B: 2\n",
            b"/*\n\tX-Robots-Tag: all\n",
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "already sets"):
                staging.noindex_everywhere(source)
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


class HeadersAgainstTheBase(unittest.TestCase):
    def test_the_one_line_is_told_from_any_other_difference_without_ever_refusing(self):
        planned = b"/media/*\n  A: 1\n/*\n  B: 2\n"
        marked = staging.noindex_everywhere(planned)
        compare = staging.headers_against_the_base
        self.assertEqual(compare(marked, planned, False), "noindex line only")
        self.assertEqual(compare(marked, marked, True), "same")
        self.assertEqual(compare(marked, marked, False), "same")
        # A staging base has the line already, so it is never granted a second time.
        self.assertEqual(compare(marked, planned, True), "other")
        # Bases the line cannot be added to are other files, for the opt-in to decide.
        for base in (
            None,
            planned.replace(b"\n", b"\r\n"),
            b"/media/*\n  A: 1\n",
            b"/*\n  X-Robots-Tag: all\n  B: 2\n",
            planned + b"/*\n  C: 3\n",
            b"\xff",
            planned + b"/other\n  D: 4\n",
        ):
            with self.subTest(base=base):
                self.assertEqual(compare(marked, base, False), "other")


class CommandLine(unittest.TestCase):
    def test_the_parser_gives_prepare_every_value_it_reads(self):
        args = staging.arguments(
            [
                *("--source", "S", "--expected-commit", "C", "--base-release", "B"),
                *("--base-commit", "D", "--staging-browser", "W", "--release", "R"),
                *("--compatibility-date", "2026-12-01"),
            ]
        )
        self.assertEqual(
            vars(args),
            {
                "source": Path("S"),
                "expected_commit": "C",
                "base_release": Path("B"),
                "base_commit": "D",
                "staging_browser": Path("W"),
                "release": Path("R"),
                "compatibility_date": "2026-12-01",
                "allow_invitation_change": False,
                "allow_base_app_pages": False,
                "allow_headers_change": False,
                "allow_redirects_change": False,
                "release_date": None,
                "git": "git",
            },
        )
        with (
            patch.object(staging, "prepare") as prepare,
            patch.object(tool, "SOURCE", None),
            patch.object(tool, "GIT", None),
        ):
            staging.main(
                [
                    *("--source", str(REPO), "--expected-commit", "C", "--base-release", "B"),
                    *("--base-commit", "D", "--staging-browser", "W", "--release", "R"),
                    *("--compatibility-date", "2026-12-01", "--git", "G", "--allow-headers-change"),
                ]
            )
            self.assertEqual((tool.SOURCE, tool.GIT), (REPO, "G"))
        self.assertEqual(prepare.call_args.args[0].allow_headers_change, True)


if __name__ == "__main__":
    unittest.main()

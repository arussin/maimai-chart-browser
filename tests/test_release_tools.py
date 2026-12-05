"""Offline small-input acceptance checks; no Git, hosting, or live-check substitutes."""

import argparse
import copy
import gzip
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

from scripts import prepare_interface_release as tool
from scripts import release_driver as driver
from scripts import run_release_command as runner
from scripts import site_worker
from tests.release_file_fixture import fixture_files

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


@cache
def fixture_inventory(files):
    row = tool.fingerprint(b"fixture")
    raw = tool.encoded({f"fixture/{number}.txt": row for number in range(files)})
    return raw, tool.sha(raw), gzip.compress(raw, mtime=0)


def rebind_base(base):
    """Rebind surrounding records after a deliberate downstream fixture mutation."""
    prepared = driver.digest(base / "preparation.json")
    state = tool.read(base / "driver.json")
    state["preparation_sha256"] = prepared
    (base / "driver.json").write_bytes(tool.encoded(state))
    for name in ("worker-version.json", "worker-deployment.json"):
        path = base / name
        if not path.exists():
            continue
        value = tool.read(path)
        value["preparation_sha256"] = prepared
        value["receipt"]["bound"].update(
            {"preparation_sha256": prepared, "driver.json": driver.digest(base / "driver.json")}
        )
        version = base / "worker-version.json"
        if name == "worker-deployment.json" and version.exists():
            value["worker_version_sha256"] = driver.digest(version)
            value["receipt"]["bound"]["worker-version.json"] = driver.digest(version)
        path.write_bytes(tool.encoded(value))


def sitemap(rows):
    return (
        "<urlset "
        + NS
        + ">"
        + "".join(
            "<url><loc>https://maimai.party/"
            + path
            + "</loc>"
            + ("<lastmod>" + date + "</lastmod>" if date else "")
            + "</url>"
            for path, date in rows
        )
        + "</urlset>"
    ).encode()


STAND_IN_WRANGLER = '''\
"""Stands in for Wrangler in tests: logs how it was called and prints what it is told to."""
import json
import os
import sys
from pathlib import Path

here = Path(__file__).parent
args = sys.argv[1:]
if args[0] == "pages":
    kind = "production" if args[args.index("--branch") + 1] == "main" else "preview"
else:
    kind = "worker-version" if args[1] == "upload" else "worker-deploy"
names = ("CLOUDFLARE_ACCOUNT_ID", "CI", "WRANGLER_SEND_METRICS", "WRANGLER_LOG", "COLUMNS")
call = {"kind": kind, "args": args, "cwd": os.getcwd()}
call["env"] = {name: os.environ.get(name) for name in names}
with (here / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps(call) + "\\n")
# Wrangler leaves a small cache where it runs.
(Path.cwd() / ".wrangler/cache").mkdir(parents=True, exist_ok=True)
(Path.cwd() / ".wrangler/cache/pages.json").write_text("{}", "utf-8")
answer = json.loads((here / "answers.json").read_text("utf-8"))[kind]
sys.stdout.reconfigure(encoding="utf-8")
print("\\n".join(answer["lines"]))
sys.exit(answer["code"])
'''


def upload_transcript(version, worker="maimai-party-site"):
    """What Wrangler 4.135.0 printed for a version upload on November 29, 2026."""
    return [
        "",
        " \u26c5\ufe0f wrangler 4.135.0 (update available 4.169.1)",
        "\u2500" * 47,
        "\U0001f300 Building list of assets...",
        "\u2728 Read 47569 files from the assets directory C:\\release\\public",
        "\U0001f300 Starting asset upload...",
        "\U0001f300 Found 3 new or modified static assets to upload. Proceeding with upload...",
        "+ /media/probe-2.webp",
        "Uploaded 1 of 3 assets",
        "\u2728 Success! Uploaded 3 files (38868 already uploaded) (1.19 sec)",
        "",
        "Total Upload: 0.34 KiB / gzip: 0.24 KiB",
        "Worker Startup Time: 0 ms",
        "Uploaded " + worker + " (53.73 sec)",
        "Worker Version ID: " + version,
        "Version Preview URL: https://" + version[:8] + "-" + worker + ".example.workers.dev",
        "",
        "To deploy this version to production traffic use the command wrangler versions deploy",
    ]


def deploy_transcript(current, version, worker="maimai-party-site"):
    """What Wrangler 4.135.0 printed for a version deploy on November 29, 2026."""
    return [
        "",
        " \u26c5\ufe0f wrangler 4.135.0 (update available 4.169.1)",
        "\u2500" * 47,
        "\u256d Deploy Worker Versions by splitting traffic between multiple versions",
        "\u2502",
        "\u251c Fetching latest deployment",
        "\u2502",
        "\u251c Your current deployment has 1 version(s):",
        "\u2502",
        "\u2502 (100%) " + current,
        "\u2502       Created:  2026-11-29T18:21:20.637178Z",
        "\u2502           Tag:  -",
        "\u2502       Message:  interface release bbbbbbbbbbbb",
        "\u2502",
        "\u251c Fetching versions",
        "\u2502",
        "\u251c Which version(s) do you want to deploy?",
        "\u251c 1 Worker Version(s) selected",
        "\u2502",
        "\u251c     Worker Version 1:  " + version,
        "\u2502              Created:  2026-11-29T18:25:00.594828Z",
        "\u2502                  Tag:  -",
        "\u2502              Message:  interface release aaaaaaaaaaaa",
        "\u2502",
        "\u251c\u200aWhat percentage of traffic should Worker Version 1 receive?",
        "\u251c\u200a100% of traffic",
        "\u251c",
        "\u251c Add a deployment message",
        "\u2502 Deployment message interface release aaaaaaaaaaaa",
        "\u2502",
        "\u251c Deploying 1 version(s)",
        "\u2502",
        "\u2502 No non-versioned settings to sync. Skipping...",
        "\u2502",
        "\u2570\u200a SUCCESS \u200aDeployed "
        + worker
        + " version "
        + version
        + " at 100% (0.36 sec)",
    ]


class CutShort:
    """Stands in for a process whose output ends with the operator's Ctrl-C."""

    events: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs):
        self.stdout = self

    def __iter__(self):
        return self

    def __next__(self):
        raise KeyboardInterrupt

    def terminate(self):
        self.events.append("terminate")

    def wait(self, timeout=None):
        self.events.append("wait")
        return -15

    def kill(self):
        self.events.append("kill")

    def close(self):
        self.events.append("close")


class Stubborn(CutShort):
    """One that also ignores the request to stop."""

    def wait(self, timeout=None):
        self.events.append("wait")
        if timeout is not None:
            raise subprocess.TimeoutExpired("wrangler", timeout)
        return -9


class Broken(CutShort):
    """One whose output cannot be read any further."""

    def __next__(self):
        raise RuntimeError("the pipe broke")


class Closed(io.StringIO):
    """Somewhere output can no longer be shown."""

    def write(self, text):
        raise OSError("closed")


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.enterContext(fixture_files())
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)

    def record(self, assets):
        for name, raw in assets.items():
            target = self.base / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        return {name: tool.fingerprint(raw) for name, raw in assets.items()}

    def check(self, pending, prior, headers=False, date=None, redirects=False):
        return tool.metadata_changes(
            pending,
            prior,
            self.base,
            allow_headers_change=headers,
            release_date=date,
            allow_redirects_change=redirects,
        )

    def test_noop_needs_no_optins(self):
        old = {"_headers": b"/*\n  X-Test: old\n", "sitemap.xml": sitemap([("", None)])}
        receipt = self.check(old, self.record(old))
        self.assertEqual(receipt["headers_diff"], "")
        self.assertEqual(receipt["sitemaps"]["sitemap.xml"]["no_date"], 1)

    def test_header_permission_and_exact_diff(self):
        prior = self.record({"_headers": b"old\n"})
        with self.assertRaisesRegex(ValueError, "--allow-headers-change"):
            self.check({"_headers": b"new\n"}, prior, date="2026-11-22")
        self.assertEqual(
            self.check({"_headers": b"new\n"}, prior, headers=True)["headers_diff"],
            "--- previous/_headers\n+++ candidate/_headers\n@@ -1 +1 @@\n-old\n+new\n",
        )

    def test_redirects_permission_and_exact_diff(self):
        prior = self.record({"_redirects": b"/old /new 301\n"})
        same = self.check({"_redirects": b"/old /new 301\n"}, prior)
        self.assertEqual(same["redirects_diff"], "")
        changed = {"_redirects": b"/old /newer 301\n"}
        for options in ({}, {"headers": True}):
            with self.assertRaisesRegex(ValueError, "--allow-redirects-change"):
                self.check(changed, prior, **options)
        receipt = self.check(changed, prior, redirects=True)
        self.assertTrue(receipt["allow_redirects_change"])
        self.assertEqual(
            receipt["redirects_diff"],
            "--- previous/_redirects\n+++ candidate/_redirects\n@@ -1 +1 @@\n"
            "-/old /new 301\n+/old /newer 301\n",
        )
        with self.assertRaisesRegex(ValueError, "--allow-redirects-change"):
            self.check({"_redirects": b"/a /b 301\n"}, {})

    def test_generated_redirect_block_is_added_only_on_request_and_then_kept_current(self):
        kept = b"/songs/* /en/songs/:splat 301\n"
        names = {"index.html", "support.html", "robots.txt", "en/songs/a-000000000001/index.html"}
        block = (
            b"# Alternative page addresses, generated from the file list. Do not edit.\n"
            b"/index.html / 308\n/index / 308\n/index/ / 308\n"
            b"/support.html /support 308\n/support/ /support 308\n"
            b"# End of generated alternative page addresses.\n"
        )

        def interface(planned, previous, files=names, add=False):
            return tool.release_redirects(planned, previous, files, add=add, kept_may_change=False)

        # Without the request nothing changes; with it the block goes first, lines kept.
        self.assertEqual(interface(kept, kept), kept)
        self.assertEqual(interface(kept, None), kept)
        self.assertEqual(interface(kept, kept, add=True), block + kept)
        # Once a release has the block, every later one rewrites it from its own files.
        self.assertEqual(interface(kept, block + kept), block + kept)
        grown = interface(kept, block + kept, files=names | {"lab/index.html"})
        self.assertIn(b"/lab /lab/ 308\n/lab/index.html /lab/ 308\n", grown)
        self.assertTrue(grown.endswith(b"# End of generated alternative page addresses.\n" + kept))
        # The hand-kept lines stay production metadata in an interface release.
        for previous in (b"/songs/* /other/:splat 301\n", block + b"/x /y 301\n"):
            with self.assertRaisesRegex(ValueError, "Production redirect lines changed"):
                interface(kept, previous, add=True)
        with self.assertRaisesRegex(ValueError, "planner wrote a generated redirect block"):
            interface(block + kept, kept)
        # The file list is checked for two files claiming one address, block or no block.
        with self.assertRaisesRegex(ValueError, "same address"):
            interface(kept, kept, files=names | {"support/index.html"})
        with self.assertRaisesRegex(ValueError, "routed folder"):
            interface(kept, kept, files=names | {"en/songs/about.html"})

    def test_a_release_whose_planner_writes_no_redirects_still_checks_and_keeps_the_block(self):
        kept = b"/songs/* /en/songs/:splat 301\n"
        names = {"index.html", "en/songs/a-000000000001/index.html"}
        start = b"# Alternative page addresses, generated from the file list. Do not edit.\n"
        root_lines = b"/index.html / 308\n/index / 308\n/index/ / 308\n"
        end = b"# End of generated alternative page addresses.\n"
        block = start + root_lines + end

        def release(previous, files=names, add=False, catalog=False):
            return tool.release_redirects(None, previous, files, add=add, kept_may_change=catalog)

        # Nothing to write: the published file, if any, stays as it is.
        self.assertIsNone(release(None))
        self.assertIsNone(release(kept))
        self.assertIsNone(release(kept, catalog=True))
        # The file list is checked all the same.
        with self.assertRaisesRegex(ValueError, "same address"):
            release(kept, files=names | {"index"})
        # A published block is still rewritten from the file list, over the published lines.
        self.assertEqual(release(block + kept), block + kept)
        grown = release(block + kept, files=names | {"support.html"})
        self.assertEqual(
            grown,
            start
            + root_lines
            + b"/support.html /support 308\n/support/ /support 308\n"
            + end
            + kept,
        )
        with self.assertRaisesRegex(ValueError, "use an interface release"):
            release(block + kept, files=names | {"support.html"}, catalog=True)
        self.assertEqual(release(kept, add=True), block + kept)
        self.assertEqual(release(None, add=True), block)

    def test_a_grown_block_needs_the_opt_in_and_lost_markers_are_refused(self):
        kept = b"/songs/* /en/songs/:splat 301\n"
        names = {"index.html", "en/songs/a-000000000001/index.html"}
        first = tool.release_redirects(kept, kept, names, add=True, kept_may_change=False)
        prior = self.record({"_redirects": first})
        # The same files again: nothing changes and nothing has to be allowed.
        again = tool.release_redirects(kept, first, names, add=False, kept_may_change=False)
        self.assertEqual(self.check({"_redirects": again}, prior)["redirects_diff"], "")
        # A new page outside the language folders grows the block, which must be allowed.
        grown = tool.release_redirects(
            kept, first, names | {"about.html"}, add=False, kept_may_change=False
        )
        with self.assertRaisesRegex(ValueError, "--allow-redirects-change"):
            self.check({"_redirects": grown}, prior)
        diff = self.check({"_redirects": grown}, prior, redirects=True)["redirects_diff"]
        self.assertIn("+/about.html /about 308\n+/about/ /about 308\n", diff)
        # Markers removed by hand leave generated lines that nothing would maintain.
        marker = b"# Alternative page addresses, generated from the file list. Do not edit.\n"
        end = b"# End of generated alternative page addresses.\n"
        stripped = first.replace(marker, b"").replace(end, b"")
        for catalog in (False, True):
            with self.assertRaisesRegex(ValueError, "without their markers"):
                tool.release_redirects(kept, stripped, names, add=False, kept_may_change=catalog)

    def test_redirect_limits_apply_only_to_a_release_that_carries_the_lines(self):
        kept = b"/songs/* /en/songs/:splat 301\n"
        many = {f"page-{number}.html" for number in range(1001)}

        def release(previous, add=False):
            return tool.release_redirects(kept, previous, many, add=add, kept_may_change=False)

        self.assertEqual(release(kept), kept)
        with self.assertRaisesRegex(ValueError, "exceed the limit"):
            release(kept, add=True)

    def test_a_catalog_release_may_not_change_headers(self):
        old = b"/*\n  X-Test: old\n"
        prior = self.record({"_headers": old})
        tool.require_unchanged_headers({"_headers": old, "index.html": b"new"}, prior)
        tool.require_unchanged_headers({"index.html": b"new"}, prior)
        for planned, published in (
            ({"_headers": b"/*\n  X-Test: new\n"}, prior),
            ({"_headers": old + b"https://example.pages.dev/*\n  X-Robots-Tag: noindex\n"}, prior),
            ({"_headers": old}, {}),
        ):
            with self.assertRaisesRegex(ValueError, "interface release with --allow-headers"):
                tool.require_unchanged_headers(planned, published)

    def test_catalog_release_carries_the_block_and_may_add_its_own_lines(self):
        kept = b"/songs/* /en/songs/:splat 301\n"
        names = {"index.html", "en/songs/a-000000000001/index.html"}
        block = (
            b"# Alternative page addresses, generated from the file list. Do not edit.\n"
            b"/index.html / 308\n/index / 308\n/index/ / 308\n"
            b"# End of generated alternative page addresses.\n"
        )
        more = kept + b"/en/songs/old-000000000002/ /en/songs/a-000000000001/ 301\n"

        def catalog(planned, previous, files=names):
            return tool.release_redirects(planned, previous, files, add=False, kept_may_change=True)

        self.assertEqual(catalog(more, kept), more)
        self.assertEqual(catalog(more, block + kept), block + more)
        self.assertEqual(catalog(more, None), more)
        with self.assertRaisesRegex(ValueError, "use an interface release"):
            catalog(more, block + kept, files=names | {"support.html"})

    def test_sitemap_requires_date_even_with_header_permission(self):
        old = {"sitemap.xml": sitemap([("", None)])}
        prior = self.record(old)
        for pending in (
            {"sitemap.xml": sitemap([("new.html", None)])},
            {"sitemap-extra.xml": sitemap([("", None)])},
        ):
            with self.assertRaisesRegex(ValueError, "--release-date"):
                self.check(pending, prior, headers=True)

    def test_invalid_dates(self):
        for date in ("2026-02-30", "20261122", "2026-1-22", ""):
            with self.assertRaises(ValueError):
                self.check({}, {}, date=date)

    def test_immutable_guards_survive_both_optins(self):
        for name in (
            *tool.PRESERVED,
            "catalog-parts/x.json",
            "media/x.webp",
            "browser/chunk-ABCDEFGH.js",
            "browser-resources/x.html",
        ):
            prior = self.record({name: b"old"})
            with self.assertRaisesRegex(ValueError, "Immutable bytes"):
                self.check({name: b"new"}, prior, headers=True, date="2026-11-22", redirects=True)

    def test_seed_carry_forward_changes_and_idempotence(self):
        old = {
            "index.html": b"<html>home</html>",
            "same.html": b"<html>same</html>",
            "changed.html": b"<html>old</html>",
            "sitemap.xml": sitemap(
                [("", None), ("same.html", "2026-11-20"), ("changed.html", "2026-11-20")]
            ),
        }
        prior = self.record(old)
        pending = {**old, "changed.html": b"<html>new</html>"}
        tool.finalize_sitemap_dates(pending, {}, self.base, "2026-11-22")
        once = dict(pending)
        tool.finalize_sitemap_dates(pending, {}, self.base, "2026-11-22")
        self.assertEqual(pending, once)
        counts = self.check(pending, prior, date="2026-11-22")["sitemaps"]["sitemap.xml"]
        self.assertEqual(
            (counts["kept_date"], counts["release_date"], counts["no_date"]), (1, 2, 0)
        )

    def test_omitted_date_preserves_old_and_leaves_changed_undated(self):
        old = {
            "index.html": b"home",
            "changed.html": b"old",
            "sitemap.xml": sitemap([("", "2026-11-20"), ("changed.html", "2026-11-20")]),
        }
        self.record(old)
        pending = {**old, "changed.html": b"new"}
        tool.finalize_sitemap_dates(pending, {}, self.base, None)
        self.assertEqual(
            pending["sitemap.xml"], sitemap([("", "2026-11-20"), ("changed.html", None)])
        )

    def test_index_counts_are_not_url_counts(self):
        child = sitemap([("", None)])
        index = (
            "<sitemapindex " + NS + "><sitemap><loc>https://maimai.party/sitemap-main.xml"
            "</loc></sitemap></sitemapindex>"
        ).encode()
        old = {"index.html": b"home", "sitemap-main.xml": child, "sitemap.xml": index}
        prior = self.record(old)
        pending = dict(old)
        tool.finalize_sitemap_dates(pending, {}, self.base, "2026-11-22")
        receipt = self.check(pending, prior, date="2026-11-22")["sitemaps"]
        self.assertEqual(receipt["sitemap.xml"]["entry_kind"], "sitemap")
        self.assertEqual(receipt["sitemap.xml"]["release_date"], 1)
        self.assertEqual(receipt["sitemap-main.xml"]["entry_kind"], "url")

    def test_removed_url_and_index_maximum(self):
        child = sitemap([("", "2026-11-20"), ("gone.html", "2026-11-20")])
        index = (
            "<sitemapindex " + NS + "><sitemap><loc>https://maimai.party/sitemap-main.xml"
            "</loc><lastmod>2026-11-20</lastmod></sitemap></sitemapindex>"
        ).encode()
        old = {
            "index.html": b"home",
            "gone.html": b"gone",
            "sitemap-main.xml": child,
            "sitemap.xml": index,
        }
        prior = self.record(old)
        pending = {**old, "sitemap-main.xml": sitemap([("", None)])}
        tool.finalize_sitemap_dates(pending, {}, self.base, "2026-11-22")
        receipt = self.check(pending, prior, date="2026-11-22")["sitemaps"]
        self.assertEqual(receipt["sitemap-main.xml"]["removed_entries"], 1)
        self.assertEqual(receipt["sitemap-main.xml"]["kept_date"], 1)
        self.assertEqual(receipt["sitemap.xml"]["release_date"], 1)

    def test_final_shell_is_compared_and_catalogs_not_published(self):
        old = {"index.html": b"final shell", "sitemap.xml": sitemap([("", "2026-11-20")])}
        self.record(old)
        pending = dict(old)
        tool.finalize_sitemap_dates(
            pending,
            {"index.html": b"intermediate shell", "song-catalog/test.json": b"data"},
            self.base,
            "2026-11-22",
        )
        self.assertEqual(pending, old)

    def test_reject_surprising_url_date(self):
        with self.assertRaisesRegex(ValueError, "Unexpected new sitemap URL date"):
            self.check({"sitemap.xml": sitemap([("", "2026-11-21")])}, {}, date="2026-11-22")

    def test_classification(self):
        names = [
            "_headers",
            "sitemap.xml",
            "index.html",
            "en/songs/x/index.html",
            "browser-resources/abc.html",
            "favicon.ico",
            "og-image.png",
        ]
        groups = tool.files_by_kind(names)
        self.assertEqual(groups["brand_assets"], ["favicon.ico", "og-image.png"])
        self.assertEqual(sum(map(len, groups.values())), len(names))

    def test_a_path_pages_leaves_out_and_a_worker_would_publish_is_refused(self):
        tool.require_publishable(
            [
                "index.html",
                "en/songs/a/index.html",
                ".well-known/security.txt",
                "a.b/c.d",
                "_headers",
                "_redirects",
                "browser/_worker.js",
            ]
        )
        for name in (
            ".git/config",
            "media/.DS_Store",
            "node_modules/pkg/index.js",
            "browser/node_modules/pkg.js",
            "a/.hidden/b.txt",
            ".env",
            "a/.well-known-not/x",
            # The one dot folder with a public purpose, and only as a folder at the top.
            ".well-known",
            "media/.well-known",
            "a/.well-known/x",
            # Names are compared without regard to case, as the file systems here do.
            "Node_Modules/pkg.js",
            # Pages would run or obey these; a Worker would publish them as files.
            "_worker.js",
            "_routes.json",
            "_Worker.js",
            # Pages also runs a folder of that name.
            "_worker.js/index.js",
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "would publish"):
                tool.require_publishable(["index.html", name])

    def test_a_release_near_a_hosting_limit_says_so(self):
        def rows(count, largest):
            value = {f"file-{number}": {"bytes": 1, "sha256": ""} for number in range(count - 1)}
            return {**value, "data/largest.json": {"bytes": largest, "sha256": ""}}

        # The live release: far from the file limit, close to the limit for one file.
        self.assertEqual(
            tool.headroom(rows(38_870, 25_100_660)),
            {
                "files_used": 0.3887,
                "largest_file": "data/largest.json",
                "largest_file_used": 0.9575,
                "warnings": ["data/largest.json is 95.8% of the 25 MiB one file may be"],
            },
        )
        self.assertEqual(tool.headroom(rows(100, 23_592_959))["warnings"], [])
        self.assertEqual(len(tool.headroom(rows(100, 23_592_960))["warnings"]), 1)
        self.assertEqual(tool.headroom(rows(79_999, 1))["warnings"], [])
        self.assertEqual(
            tool.headroom(rows(80_000, 1))["warnings"],
            ["80,000 files is 80.0% of the 100,000 a release may hold"],
        )
        # A count just under the limit is not rounded up to it, and both warnings can fire.
        self.assertEqual(
            tool.headroom(rows(99_500, 26_214_400))["warnings"],
            [
                "99,500 files is 99.5% of the 100,000 a release may hold",
                "data/largest.json is 100.0% of the 25 MiB one file may be",
            ],
        )
        # Of two files of the same size, the one named is always the same.
        tied = {name: {"bytes": 5, "sha256": ""} for name in ("b.json", "a.json", "c.json")}
        self.assertEqual(tool.headroom(tied)["largest_file"], "c.json")

    def test_both_prepare_tools_apply_the_path_rule_and_record_the_headroom(self):
        # Neither tool can be run here end to end, so this only guards against the calls
        # being dropped: the rule before anything is written, the headroom in the receipt.
        import inspect

        for module, prefix in ((tool, ""), (driver.data, "tool.")):
            source = inspect.getsource(module.prepare)
            with self.subTest(module=module.__name__):
                self.assertLess(
                    source.index(prefix + "require_publishable(rows)"), source.index("materialize(")
                )
                self.assertIn('"headroom": ' + prefix + "headroom(rows)", source)
                self.assertIn('receipt["limits"]["headroom"]["warnings"]', source)

    def test_the_capacity_review_is_written_from_either_form_of_the_hosting_check(self):
        import runpy

        from maimai_intelligence.publication_capacity import read_capacity_review

        script = Path(tool.__file__).with_name("write_capacity_review.py")
        deployment = "00000000-0000-0000-0000-000000000001"
        live = self.base / "live"
        live.mkdir()
        site = {"production_deployment": deployment, "files": 38_870, "uploader": "wrangler"}
        tool.save(live / "deployment.json", {"site": site, "released_at": "2026-11-24T00:00:00Z"})
        for number, accepted in ((1, True), (2, True), (3, False)):
            hosting = self.base / f"capacity-hosting-{number}.json"
            tool.save(
                hosting,
                {
                    "schema": f"maimai-hosting-check-{number}",
                    "observed_at": tool.now().isoformat(),
                    "account_id": "0" * 31 + "1",
                    "project": "maimai-party",
                    "zone_plan": "Pro Website",
                    "pages_wrangler_major_version": "4",
                    "production_deployment": deployment,
                    # The second form also reads the Worker; the review keeps the whole check.
                    **(
                        {
                            "worker": {
                                "name": "maimai-party-site",
                                "deployed": [
                                    {
                                        "version_id": "0" * 8 + "-0000-4000-8000-" + "0" * 12,
                                        "percentage": 100,
                                    }
                                ],
                                "deployed_at": "2026-11-30T10:00:00Z",
                                "routes": [],
                            }
                        }
                        if number == 2
                        else {}
                    ),
                },
            )
            output = self.base / f"review-{number}"
            arguments = [str(script), str(hosting), str(live), str(output)]
            with self.subTest(number=number), patch.object(sys, "argv", arguments):
                with patch.object(sys, "stdout", io.StringIO()) as printed:
                    if not accepted:
                        with self.assertRaisesRegex(SystemExit, "Unexpected hosting check"):
                            runpy.run_path(str(script), run_name="__main__")
                        self.assertFalse(output.exists())
                        continue
                    runpy.run_path(str(script), run_name="__main__")
                written = json.loads(printed.getvalue())
                review = read_capacity_review(written["review"], written["sha256"])
                self.assertEqual((review.project, review.plan), ("maimai-party", "pro"))

    WORKER_VERSION = "44444444-4444-4444-8444-444444444444"

    UPLOAD: ClassVar = ["node", "wrangler", "versions", "upload", "--config", "worker.jsonc"]

    def worker_live(
        self,
        name,
        files=38_870,
        account="0" * 31 + "1",
        command=UPLOAD,
        schema="maimai-data-release-1",
        **deploy,
    ):
        """A live release folder as the driver leaves one after a Worker deploy, reduced to
        the records, and the fields of them, that the Worker's capacity review reads."""
        live = self.base / name
        # The capacity writer now verifies the recorded inventory, without public/ I/O.
        inventory_raw, inventory_sha, compressed = fixture_inventory(int(files))
        tool.save(
            live / "preparation.json",
            {"schema": schema, "files": files, "inventory_sha256": inventory_sha},
        )
        (live / "inventory.json.gz").write_bytes(compressed)
        prepared = driver.digest(live / "preparation.json")
        tool.save(
            live / "driver.json",
            {
                "schema": driver.SCHEMA,
                "spec": {"worker": {"name": "maimai-party-site", "account_id": account}},
                "preparation_sha256": prepared,
                "inventory_sha256": inventory_sha,
            },
        )

        def receipt(stage, observed, **more):
            return {
                "schema": driver.RECEIPT_SCHEMA,
                "stage": stage,
                "outcome": "completed",
                "exit_code": 0,
                "account_id": account,
                "observed": observed,
                "bound": {
                    "driver.json": driver.digest(live / "driver.json"),
                    "preparation_sha256": prepared,
                    "inventory_sha256": inventory_sha,
                    **{
                        name: driver.digest(live / name)
                        for name in driver.EARLIER_RECORDS[stage]
                        if (live / name).exists()
                    },
                },
                **more,
            }

        tool.save(
            live / "worker-version.json",
            {
                "version_id": self.WORKER_VERSION,
                "preparation_sha256": prepared,
                "command": command,
                "receipt": receipt(
                    "worker-version", {"worker_version": self.WORKER_VERSION}, argv=command
                ),
            },
        )
        tool.save(
            live / "worker-deployment.json",
            {
                "schema": "maimai-worker-deployment-1",
                "worker": "maimai-party-site",
                "version_id": self.WORKER_VERSION,
                "released_at": (tool.now() - timedelta(days=1)).isoformat(),
                "preparation_sha256": prepared,
                "worker_version_sha256": driver.digest(live / "worker-version.json"),
                "receipt": receipt(
                    "worker-deploy",
                    {
                        "deployed": {"worker": "maimai-party-site", "version": self.WORKER_VERSION},
                        "replaced": [],
                    },
                ),
                **deploy,
            },
        )
        return live

    def worker_hosting(self, file, /, schema=2, **worker):
        """A hosting check after the zone has left its paid plan: the Pages part no longer
        permits a large release, and the Worker's review does not read it."""
        path = self.base / file
        observed = tool.now()
        tool.save(
            path,
            {
                "schema": f"maimai-hosting-check-{schema}",
                "observed_at": observed.isoformat(),
                "account_id": "0" * 31 + "1",
                "project": "maimai-party",
                "zone_plan": "Free Website",
                "pages_wrangler_major_version": "4",
                "production_deployment": "00000000-0000-0000-0000-000000000001",
                "worker": {
                    "name": "maimai-party-site",
                    "deployed": [{"version_id": self.WORKER_VERSION, "percentage": 100}],
                    "deployed_at": (observed - timedelta(days=1)).isoformat(),
                    "routes": ["maimai.party/*"],
                    **worker,
                },
            },
        )
        return path

    def capacity_review(self, *arguments):
        import runpy

        script = Path(tool.__file__).with_name("write_capacity_review.py")
        values = [str(script), *(str(argument) for argument in arguments)]
        with patch.object(sys, "argv", values), patch.object(sys, "stdout", io.StringIO()) as out:
            runpy.run_path(str(script), run_name="__main__")
        return json.loads(out.getvalue())

    def test_the_worker_capacity_review_rests_on_the_worker_not_on_the_zone_plan(self):
        from maimai_intelligence.capacity_policy import WORKERS_PAID
        from maimai_intelligence.publication_capacity import read_capacity_review

        live, hosting = self.worker_live("live"), self.worker_hosting("hosting.json")
        written = self.capacity_review(hosting, live, self.base / "review", "--worker")
        review = read_capacity_review(written["review"], written["sha256"])
        self.assertIs(review.profile, WORKERS_PAID)
        self.assertEqual(
            (review.project, review.plan, review.billing),
            ("maimai-party-site", "workers-paid", (5, "USD", "month")),
        )
        self.assertEqual(review.receipt()["worker"], "maimai-party-site")
        folder = Path(written["review"]).parent
        self.assertEqual(
            sorted(path.name for path in folder.iterdir()),
            ["cost.json", "entitlement.json", "review.json", "upload.json"],
        )
        entitlement = tool.read(folder / "entitlement.json")
        self.assertEqual(entitlement["hosting_check"], tool.read(hosting))
        self.assertEqual(
            entitlement["demonstrated"],
            {
                "worker": "maimai-party-site",
                "version_id": self.WORKER_VERSION,
                "files_in_release": 38_870,
                "files_in_version_at_least": 38_868,
                "meaning": entitlement["demonstrated"]["meaning"],
            },
        )
        # What is carried from the owner's records, not read today, says so.
        self.assertIn("not re-read today", entitlement["plan"]["basis"])
        cost = tool.read(folder / "cost.json")
        self.assertIs(cost["plan_read_from_api"], False)
        self.assertIn("Not re-read today", cost["price_basis"])
        self.assertEqual(tool.read(folder / "upload.json")["uploader"], self.UPLOAD)
        # The flag may stand anywhere, and the same check is no review for Pages.
        self.capacity_review("--worker", hosting, live, self.base / "review-again")
        with self.assertRaisesRegex(SystemExit, "no longer permits a large release"):
            self.capacity_review(hosting, live, self.base / "review-pages")
        self.assertFalse((self.base / "review-pages").exists())
        # Two fewer files than the release holds are in the version, and that count has to
        # be above the default.
        self.capacity_review(
            hosting, self.worker_live("just-over", 20_003), self.base / "review-over", "--worker"
        )

    def test_the_library_and_the_tools_agree_on_what_a_worker_may_be_called(self):
        import re

        from maimai_intelligence.capacity_policy import WORKERS_PAID

        script = Path(tool.__file__).with_name("write_capacity_review.py").read_text("utf-8")
        self.assertIn('re.fullmatch(r"' + WORKERS_PAID.target_pattern + '"', script)
        # What the script reads of a preparation receipt is what both prepare tools write.
        from scripts import prepare_data_release as data

        for module, schema in (
            (tool, "maimai-interface-release-1"),
            (data, "maimai-data-release-1"),
        ):
            source = Path(module.__file__).read_text("utf-8")
            with self.subTest(schema=schema):
                self.assertIn('"schema": "' + schema + '",', source)
                self.assertIn('"files": len(rows),', source)
                self.assertIn('"' + schema + '"', script)
        for name in ("a", "0", "maimai-party-site", "a" * 63, "a" * 64, "", "-a", "a-", "A", "a_b"):
            with self.subTest(name=name):
                self.assertEqual(
                    site_worker.valid_name(name),
                    re.fullmatch(WORKERS_PAID.target_pattern, name) is not None,
                )

    def test_the_worker_capacity_review_refuses_what_it_cannot_stand_on(self):
        live, hosting = self.worker_live("live"), self.worker_hosting("hosting.json")
        other = "55555555-5555-4555-8555-555555555555"
        in_place = {"version_id": self.WORKER_VERSION, "percentage": 100}
        later = (tool.now() + timedelta(minutes=5)).isoformat()

        def changed(name, file, **values):
            folder = self.worker_live(name)
            value = {**tool.read(folder / file), **values}
            (folder / file).unlink()
            tool.save(folder / file, value)
            return folder

        def receipted(name, **values):
            folder = self.worker_live(name)
            return changed(
                name + "-receipt",
                "worker-deployment.json",
                receipt={**tool.read(folder / "worker-deployment.json")["receipt"], **values},
            )

        bound = tool.read(live / "worker-deployment.json")["receipt"]["bound"]
        self.assertEqual(bound["worker-version.json"], driver.digest(live / "worker-version.json"))
        substituted = changed("substituted-upload", "worker-version.json", version_id=other)
        deploy = {
            **tool.read(substituted / "worker-deployment.json"),
            "version_id": other,
            "worker_version_sha256": driver.digest(substituted / "worker-version.json"),
        }
        (substituted / "worker-deployment.json").unlink()
        tool.save(substituted / "worker-deployment.json", deploy)
        without = self.worker_live("pages-only")
        (without / "worker-deployment.json").unlink()
        stale = self.base / "stale.json"
        tool.save(
            stale,
            {
                **tool.read(hosting),
                "observed_at": (tool.now() - timedelta(hours=1, minutes=1)).isoformat(),
            },
        )
        ahead = self.base / "ahead.json"
        tool.save(
            ahead,
            {**tool.read(hosting), "observed_at": (tool.now() + timedelta(minutes=5)).isoformat()},
        )
        elsewhere = self.base / "elsewhere.json"
        tool.save(elsewhere, {**tool.read(hosting), "account_id": "0" * 31 + "2"})
        unnamed = self.base / "unnamed.json"
        tool.save(
            unnamed,
            {key: value for key, value in tool.read(hosting).items() if key != "account_id"},
        )
        cases = (
            (self.worker_hosting("first-form.json", schema=1), live, "needs maimai-hosting-check"),
            (stale, live, "maximum age is one hour"),
            (ahead, live, "maximum age is one hour"),
            (unnamed, live, "Unexpected hosting check"),
            (self.worker_hosting("named.json", name="Maimai_Site"), live, "Unexpected hosting"),
            (self.worker_hosting("partial.json", extra=True), live, "Unexpected hosting check"),
            (
                self.worker_hosting("split.json", deployed=[in_place, in_place]),
                live,
                "one version alone at 100%",
            ),
            (
                self.worker_hosting(
                    "half.json", deployed=[{"version_id": self.WORKER_VERSION, "percentage": 50}]
                ),
                live,
                "one version alone at 100%",
            ),
            (
                self.worker_hosting(
                    "named-twice.json",
                    deployed=[{"version_id": self.WORKER_VERSION, "percentage": 100, "id": 1}],
                ),
                live,
                "one version alone at 100%",
            ),
            (self.worker_hosting("none.json", deployed=[]), live, "one version alone at 100%"),
            (
                self.worker_hosting(
                    "unnamed-version.json", deployed=[{"version_id": None, "percentage": 100}]
                ),
                live,
                "one version alone at 100%",
            ),
            (
                self.worker_hosting(
                    "short-version.json", deployed=[{"version_id": "4444", "percentage": 100}]
                ),
                live,
                "one version alone at 100%",
            ),
            (
                self.worker_hosting("routes.json", routes="maimai.party/*"),
                live,
                "Unexpected hosting check",
            ),
            (
                self.worker_hosting("undeployed.json", deployed_at=None),
                live,
                "deployed before it was read",
            ),
            (
                self.worker_hosting("unzoned.json", deployed_at="2026-11-30T10:00:00"),
                live,
                "deployed before it was read",
            ),
            (
                self.worker_hosting("later.json", deployed_at=later),
                live,
                "deployed before it was read",
            ),
            (
                self.worker_hosting(
                    "moved.json", deployed=[{"version_id": other, "percentage": 100}]
                ),
                live,
                "not at the version the live release folder records",
            ),
            (self.worker_hosting("renamed.json", name="another-site"), live, "not at the version"),
            (hosting, without, "has no worker-deployment.json"),
            (
                hosting,
                changed("other-schema", "worker-deployment.json", schema="maimai-deployment-1"),
                "not at the version the live release folder records",
            ),
            (elsewhere, live, "another Worker or another account"),
            (hosting, self.worker_live("other-account", account="0" * 32), "another account"),
            (hosting, changed("no-spec", "driver.json", spec=None), "another Worker"),
            (hosting, self.worker_live("at-default", 20_002), "does not demonstrate capacity"),
            (hosting, changed("counted", "preparation.json", files=90_000), "do not agree"),
            (hosting, changed("uploaded", "worker-version.json", command=[]), "do not agree"),
            (hosting, changed("unversioned", "driver.json", schema="driver-0"), "do not agree"),
            (hosting, self.worker_live("unprepared", schema="release-0"), "do not agree"),
            # The specification edited after the commands ran: their receipts no longer bind it.
            (hosting, changed("respecified", "driver.json", note="edited"), "as completed"),
            (hosting, self.worker_live("unproven", receipt=None), "as completed"),
            (hosting, receipted("interrupted", outcome="interrupted"), "as completed"),
            (hosting, receipted("failed", exit_code=1), "as completed"),
            (hosting, receipted("truthy", exit_code=False), "as completed"),
            (hosting, receipted("other-stage", stage="worker-version"), "as completed"),
            (
                hosting,
                receipted("first-form", schema=driver.EARLIER_RECEIPT_SCHEMA),
                "as completed",
            ),
            (hosting, receipted("another", account_id="0" * 32), "as completed"),
            (hosting, receipted("unbound", bound={}), "as completed"),
            (hosting, receipted("unobserved", observed={}), "do not show this version"),
            (hosting, receipted("silent", observed=None), "do not show this version"),
            (
                hosting,
                receipted(
                    "another-version",
                    observed={"deployed": {"worker": "maimai-party-site", "version": other}},
                ),
                "do not show this version",
            ),
            (
                hosting,
                receipted(
                    "another-upload",
                    bound={**bound, "worker-version.json": "0" * 64},
                ),
                "do not show this version",
            ),
            # The version changed in the records around the receipts, which still name the
            # version the commands really reported.
            (
                self.worker_hosting(
                    "substituted.json", deployed=[{"version_id": other, "percentage": 100}]
                ),
                substituted,
                "do not show this version",
            ),
            (hosting, self.worker_live("no-command", command=[]), "with what command"),
            (hosting, self.worker_live("no-list", command="versions upload"), "with what command"),
            (
                hosting,
                self.worker_live("pages-command", command=["node", "wrangler", "pages", "deploy"]),
                "with what command",
            ),
            (hosting, self.worker_live("undated", released_at=None), "when it was deployed"),
            (hosting, self.worker_live("unzoned", released_at="2026-12-28T10:00:00"), "when it"),
            (hosting, self.worker_live("unparsed", released_at="yesterday"), "when it was"),
            (hosting, self.worker_live("ahead", released_at=later), "when it was deployed"),
            (
                hosting,
                changed("rebound", "worker-deployment.json", preparation_sha256="0" * 64),
                "do not agree",
            ),
        )
        for number, (check, folder, message) in enumerate(cases):
            output = self.base / f"refused-{number}"
            with self.subTest(message=message, number=number):
                with self.assertRaisesRegex(SystemExit, message):
                    self.capacity_review(check, folder, output, "--worker")
                self.assertFalse(output.exists())
        # A count that is not a whole number of files is no count.
        uncounted = self.worker_live("uncounted", files="38870")
        with self.assertRaisesRegex(SystemExit, "does not demonstrate capacity"):
            self.capacity_review(hosting, uncounted, self.base / "refused-count", "--worker")
        for arguments in (
            (hosting, live),
            (hosting, live, self.base / "twice", "--worker", "--worker"),
            (hosting, live, self.base / "extra", "more"),
        ):
            with self.subTest(arguments=len(arguments)):
                with self.assertRaisesRegex(SystemExit, "Usage"):
                    self.capacity_review(*arguments)
        self.capacity_review(hosting, live, self.base / "written", "--worker")
        with self.assertRaisesRegex(SystemExit, "Refusing to overwrite"):
            self.capacity_review(hosting, live, self.base / "written", "--worker")

    def test_both_forms_of_the_hosting_check_are_read_for_the_pages_part(self):
        deployment = "00000000-0000-0000-0000-000000000001"
        check = {
            "observed_at": tool.now().isoformat(),
            "project": "maimai-party",
            "source": "direct-upload",
            "zone_plan": "Pro Website",
            "pages_wrangler_major_version": "4",
            "production_deployment": deployment,
        }
        for number, accepted in ((1, True), (2, True), (3, False)):
            path = self.base / f"hosting-{number}.json"
            tool.save(path, {**check, "schema": f"maimai-hosting-check-{number}"})
            with self.subTest(number=number):
                if accepted:
                    self.assertEqual(
                        tool.hosting_check(path, deployment)["project"], "maimai-party"
                    )
                else:
                    with self.assertRaisesRegex(ValueError, "Unexpected hosting check"):
                        tool.hosting_check(path, deployment)

    def test_worker_review_inventory_and_production_isolation(self):
        from tests.test_site_worker import worker_only_check

        live = self.worker_live("inventory-live", 20_003)
        hosting = self.worker_hosting("inventory-hosting.json")
        output = self.base / "refused-inventory"
        snapshots = {path: path.read_bytes() for path in live.iterdir()}
        original_hosting = hosting.read_bytes()

        def attempt(message):
            with self.assertRaisesRegex(SystemExit, message):
                self.capacity_review(hosting, live, output, "--worker")
            self.assertFalse(output.exists())

        def restore():
            for path, raw in snapshots.items():
                path.write_bytes(raw)
            hosting.write_bytes(original_hosting)

        inventory = live / "inventory.json.gz"
        # The last malformed stream has a valid gzip header and an invalid deflate block.
        for raw, message in (
            (None, "has no inventory"),
            (b"not gzip", "Invalid compressed release inventory"),
            (
                bytes.fromhex("1f8b0800000000000003") + b"\x07" + b"\0" * 8,
                "Invalid compressed release inventory",
            ),
            (gzip.compress(tool.encoded({}), mtime=0), "hash and count"),
        ):
            if raw is None:
                inventory.unlink()
            else:
                inventory.write_bytes(raw)
            attempt(message)
            restore()
        for value, message in (
            ({**tool.read(hosting), "environment": "staging-rehearsal"}, "Only production"),
            ({**tool.read(hosting), "release_mode": "worker-only"}, "Schema-2 hosting requires"),
            (
                {**tool.read(hosting), "observed_at": tool.now().replace(tzinfo=None).isoformat()},
                "maximum age",
            ),
            (
                {
                    **worker_only_check(tool.now(), self.WORKER_VERSION),
                    "host": "staging.maimai.party",
                },
                "mode, plan, zone",
            ),
        ):
            hosting.write_bytes(tool.encoded(value))
            attempt(message)
        restore()
        marker = live / "planner-input" / tool.STAGING_BROWSER_RECEIPT
        marker.parent.mkdir()
        marker.write_bytes(b"{}")
        attempt("staging site cannot")
        marker.unlink()
        for name, change, message in (
            (
                "preparation.json",
                lambda v: v.update(schema="maimai-staging-site-1"),
                "records do not agree",
            ),
            ("preparation.json", lambda v: v.update(files=20_004), "inventory hash and count"),
            (
                "driver.json",
                lambda v: v["spec"].update(environment="staging-rehearsal"),
                "Only production",
            ),
            (
                "driver.json",
                lambda v: v["spec"].update(release_mode="worker-only"),
                "modes disagree",
            ),
        ):
            value = tool.read(live / name)
            change(value)
            (live / name).write_bytes(tool.encoded(value))
            rebind_base(live)
            attempt(message)
            restore()
        # A self-consistent staging Worker reaches the production-name gate.
        name = "maimai-party-site-staging"
        value = tool.read(hosting)
        value["worker"].update(name=name, routes=["staging.maimai.party/*"])
        hosting.write_bytes(tool.encoded(value))
        state = tool.read(live / "driver.json")
        state["spec"]["worker"]["name"] = name
        (live / "driver.json").write_bytes(tool.encoded(state))
        deployed = tool.read(live / "worker-deployment.json")
        deployed["worker"] = name
        deployed["receipt"]["observed"]["deployed"]["worker"] = name
        (live / "worker-deployment.json").write_bytes(tool.encoded(deployed))
        rebind_base(live)
        attempt("staging or other Worker cannot")
        restore()

    def test_worker_review_closed_observation_and_worker_identity(self):
        from tests.test_site_worker import worker_only_check

        live = self.worker_live("closed-live", 20_003)
        hosting = self.base / "closed-hosting.json"
        check = worker_only_check(tool.now(), self.WORKER_VERSION)
        tool.save(hosting, check)
        prepared = tool.read(live / "preparation.json")
        prepared.update(
            schema="maimai-data-release-2",
            release_mode="worker-only",
            environment="production",
            worker={
                "name": "maimai-party-site",
                "account_id": check["account_id"],
                "zone_id": check["zone_id"],
            },
        )
        (live / "preparation.json").write_bytes(tool.encoded(prepared))
        state = tool.read(live / "driver.json")
        state["schema"] = driver.WORKER_ONLY_SCHEMA
        state["spec"].update(release_mode="worker-only", environment="production")
        (live / "driver.json").write_bytes(tool.encoded(state))
        for name in ("worker-version.json", "worker-deployment.json"):
            value = tool.read(live / name)
            value["receipt"]["schema"] = driver.WORKER_ONLY_RECEIPT_SCHEMA
            if name == "worker-deployment.json":
                value["schema"] = "maimai-worker-deployment-2"
                value["environment"] = "production"
                value["receipt"].update(
                    preparation_observed={"environment": "production"},
                    worker_observed={"environment": "production"},
                )
            (live / name).write_bytes(tool.encoded(value))
        rebind_base(live)
        original_read = site_worker.read_once
        with patch.object(site_worker, "read_once", wraps=original_read) as reader:
            self.capacity_review(hosting, live, self.base / "closed-review", "--worker")
        reader.assert_called_once_with(hosting, closed=True)
        self.assertEqual(
            tool.read(self.base / "closed-review/entitlement.json")["hosting_check"], check
        )
        for field, value in (("name", "other"), ("account_id", "e" * 32), ("zone_id", "f" * 32)):
            changed = copy.deepcopy(prepared)
            changed["worker"][field] = value
            (live / "preparation.json").write_bytes(tool.encoded(changed))
            rebind_base(live)
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(SystemExit, "another Worker, account or zone"),
            ):
                self.capacity_review(hosting, live, self.base / "wrong-identity", "--worker")
        # Schema 2 has no separate Worker-only hosting validator: matching absent or
        # malformed zones still cannot establish the base's production identity.
        for zone in (None, "not-a-zone"):
            changed = copy.deepcopy(prepared)
            changed["worker"]["zone_id"] = zone
            (live / "preparation.json").write_bytes(tool.encoded(changed))
            rebind_base(live)
            hosting.write_bytes(
                tool.encoded(
                    {
                        **check,
                        "schema": "maimai-hosting-check-2",
                        "release_mode": "both-hosts",
                        "zone_id": zone,
                    }
                )
            )
            with (
                self.subTest(zone=zone),
                self.assertRaisesRegex(SystemExit, "another Worker, account or zone"),
            ):
                self.capacity_review(hosting, live, self.base / "absent-zone", "--worker")
        (live / "preparation.json").write_bytes(tool.encoded(prepared))
        rebind_base(live)
        hosting.write_text(
            json.dumps(check).replace(
                '"zone_plan": "Free Website"',
                '"zone_plan": "Pro Website", "zone_plan": "Free Website"',
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(SystemExit, "Duplicate contract key"):
            self.capacity_review(hosting, live, self.base / "duplicate-check", "--worker")

    def test_pages_capacity_script_starts_without_pythonpath(self):
        live = self.base / "standalone-live"
        check = self.base / "standalone-hosting.json"
        tool.save(
            check,
            {
                "schema": "maimai-hosting-check-2",
                "observed_at": tool.now().isoformat(),
                "account_id": "1" * 32,
                "project": "maimai-party",
                "zone_plan": "Pro Website",
                "pages_wrangler_major_version": "4",
                "production_deployment": "fictional",
            },
        )
        tool.save(
            live / "deployment.json",
            {
                "site": {
                    "production_deployment": "fictional",
                    "files": 20_001,
                    "uploader": ["fictional"],
                },
                "released_at": tool.now().isoformat(),
            },
        )
        environment = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
        result = subprocess.run(  # noqa: S603 -- local offline script and fixture
            [
                sys.executable,
                "-B",
                str(Path(tool.__file__).with_name("write_capacity_review.py")),
                str(check),
                str(live),
                str(self.base / "standalone-review"),
            ],
            cwd=self.base,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )  # noqa: S603 -- local offline script and fixture
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            tool.read(json.loads(result.stdout)["review"])["profile"], "pages-paid-100000"
        )

    def test_worker_capacity_script_starts_without_pythonpath(self):
        live = self.worker_live("standalone-worker", files=20_003)
        hosting = self.worker_hosting("standalone-worker-hosting.json")
        result = subprocess.run(  # noqa: S603 -- local offline script and fixture
            [
                sys.executable,
                "-B",
                str(Path(tool.__file__).with_name("write_capacity_review.py")),
                str(hosting),
                str(live),
                str(self.base / "standalone-worker-review"),
                "--worker",
            ],
            cwd=self.base,
            env={key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            tool.read(json.loads(result.stdout)["review"])["profile"], "workers-paid-100000"
        )

    def test_naive_hosting_time_is_refused_cleanly_by_pages_preparation(self):
        path = self.base / "naive.json"
        tool.save(path, {"schema": "maimai-hosting-check-2", "observed_at": "2026-12-01T12:00:00"})
        with self.assertRaisesRegex(ValueError, "timezone"):
            tool.hosting_check(path, "fictional")
        path.write_bytes(tool.encoded({"schema": "maimai-hosting-check-2"}))
        with self.assertRaisesRegex(ValueError, "timezone"):
            tool.hosting_check(path, "fictional")

    def test_repeat_inputs_produce_identical_metadata_bytes(self):
        old = {"index.html": b"home", "_headers": b"old\n", "sitemap.xml": sitemap([("", None)])}
        prior = self.record(old)
        results = []
        for _ in range(2):
            pending = {**old, "_headers": b"new\n"}
            tool.finalize_sitemap_dates(pending, {}, self.base, "2026-11-22")
            receipt = self.check(pending, prior, headers=True, date="2026-11-22")
            results.append((pending, tool.encoded(receipt)))
        self.assertEqual(results[0], results[1])


class InvitationAndObservation(unittest.TestCase):
    def test_both_hosts_cli_requires_pages_base_before_calling_preparation(self):
        from scripts import prepare_data_release as data

        common = [
            "--source",
            ".",
            "--expected-commit",
            "0" * 40,
            "--base-release",
            ".",
            "--release",
            "unused",
            "--hosting-check",
            "unused",
        ]
        for module, extra in (
            (tool, ["--base-commit", "0" * 40]),
            (data, ["--run", ".", "--export-artwork-source", "."]),
        ):
            for mode in ([], ["--release-mode", "both-hosts"]):
                with (
                    self.subTest(module=module.__name__, mode=mode),
                    patch.object(sys, "argv", ["prepare", *common, *extra, *mode]),
                    patch.object(sys, "stderr", io.StringIO()) as errors,
                    patch.object(module, "prepare") as prepare,
                    self.assertRaises(SystemExit) as caught,
                ):
                    module.main()
                self.assertEqual(caught.exception.code, 2)
                self.assertIn("required: --base-deployment", errors.getvalue())
                prepare.assert_not_called()

    def test_invitation_only_and_exact_receipt(self):
        old = {"messages": {"x": "old"}, "support": {"invitation": "old", "enabled": True}}
        new = {"messages": {"x": "new"}, "support": {"invitation": "新 text", "enabled": True}}
        with self.assertRaisesRegex(ValueError, "--allow-invitation-change"):
            tool.configuration_changes(old, new)
        self.assertEqual(
            tool.configuration_changes(old, new, allow_invitation_change=True),
            {"old": "old", "new": "新 text"},
        )
        self.assertEqual(new["support"]["invitation"], "新 text")
        for key in ("enabled", "origin", "publishableKey", "project", "title", "thanks"):
            changed = copy.deepcopy(new)
            changed["support"][key] = "different"
            with self.assertRaisesRegex(ValueError, "configuration change"):
                tool.configuration_changes(old, changed, allow_invitation_change=True)
        with self.assertRaisesRegex(ValueError, "configuration change"):
            tool.configuration_changes(old, {**new, "features": {}}, allow_invitation_change=True)

    def test_invitation_cannot_be_added_removed_or_nontext(self):
        for value in (None, 1, {}, False):
            with self.assertRaises(ValueError):
                tool.configuration_changes(
                    {"support": {"invitation": "old"}},
                    {"support": {"invitation": value}},
                    allow_invitation_change=True,
                )
        self.assertIsNone(tool.configuration_changes({"messages": "old"}, {"messages": "new"}))

    def test_saved_manifest_is_bound_and_never_uses_network(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "manifest.json"
            path.write_bytes(b"manifest")
            with patch.object(tool, "live_manifest", side_effect=AssertionError("network")):
                args = argparse.Namespace(observed_manifest=path)
                with self.assertRaisesRegex(ValueError, "live_manifest_sha256"):
                    tool.observed_manifest(args, {})
                self.assertEqual(
                    tool.observed_manifest(args, {"live_manifest_sha256": tool.sha(b"manifest")}),
                    b"manifest",
                )


class DriverGates(unittest.TestCase):
    def setUp(self):
        self.enterContext(fixture_files())
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.release = self.root / "release"
        self.base = self.root / "base"
        self.node, self.wrangler = self.root / "node.exe", self.root / "wrangler.js"
        self.node.write_bytes(b"not executable")
        self.wrangler.write_bytes(b"never executed")
        self.spec = {
            "kind": "interface",
            "source": str(Path(__file__).resolve().parents[1]),
            "expected_commit": "a" * 40,
            "base_commit": "b" * 40,
            "base_release": str(self.base),
            "base_deployment": "00000000-0000-0000-0000-000000000001",
            "release": str(self.release),
            "hosting_check": str(self.root / "hosting.json"),
            "observed_manifest": str(self.root / "observed.json"),
            "node": str(self.node),
            "wrangler": str(self.wrangler),
            "wrangler_sha256": tool.sha(b"never executed"),
            "preview_branch": "review-test",
        }
        tool.save(self.root / "hosting.json", {})
        tool.save(self.root / "observed.json", {})
        self.make_release(self.base, b"old")
        # CI imports the installed package; the source binding itself is tested below.
        bound = Path(__file__).resolve().parents[1] / "src/maimai_intelligence/public_release.py"
        binding = patch.object(driver, "loaded_library", return_value=bound)
        binding.start()
        self.addCleanup(binding.stop)
        self.pre_id = "11111111-1111-4111-8111-111111111111"
        self.prod_id = "22222222-2222-4222-8222-222222222222"
        # No account from the caller's shell reaches the recorder, and the fictional morning
        # used below lies in the past of a fixed clock.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID", None)
        noon = datetime(2026, 11, 23, 12, tzinfo=UTC)
        self.clock = patch.object(driver, "clock", return_value=noon)
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def test_production_specification_date_remains_optional(self):
        for date_input in ({}, {"release_date": None}, {"release_date": "2026-12-04"}):
            with self.subTest(date_input=date_input):
                result = driver.validate_spec({**self.spec, **date_input})
                self.assertEqual("release_date" in result, "release_date" in date_input)
                self.assertEqual(result.get("release_date"), date_input.get("release_date"))

    # --- A release that also publishes one Worker version -------------------------------

    ACCOUNT = "0" * 31 + "1"
    VERSION = "33333333-3333-4333-8333-333333333333"
    EARLIER = "44444444-4444-4444-8444-444444444444"
    WORKER = {
        "name": "maimai-party-site",
        "compatibility_date": "2026-11-27",
        "account_id": ACCOUNT,
        "base_version": EARLIER,
        "serves_production": False,
    }
    # A fictional release morning. Each command starts, finishes and is reported, and the
    # approval at 02:00 falls between the Worker version and Pages production.
    TIMES = {
        "preview": ("00:50", "00:55", "01:00"),
        "worker-version": ("01:10", "01:30", "01:35"),
        "production": ("02:10", "02:20", "03:00"),
        "worker-deploy": ("03:05", "03:06", "03:10"),
    }
    # When the account was read again, just before each stage that changes what is published.
    READ = {"production": "02:05", "worker-deploy": "03:01"}

    def at(self, clock):
        return "2026-11-23T" + clock + ":00Z"

    def hosting(self, **changes):
        """A hosting check, read five minutes ago, that shows the Worker as the section
        describes it: this Worker, on this account, with the base version alone at 100%."""
        worker = self.spec["worker"]
        seen = {
            "name": worker["name"],
            "deployed": [{"version_id": worker["base_version"], "percentage": 100}],
            "deployed_at": "2026-11-22T10:00:00Z",
            "routes": ["maimai.party/*"] if worker["serves_production"] else [],
        }
        observed = driver.clock() - timedelta(minutes=5)
        value = {
            "schema": "maimai-hosting-check-2",
            "observed_at": observed.isoformat().replace("+00:00", "Z"),
            "account_id": worker["account_id"],
            **changes,
            "worker": {**seen, **changes.get("worker", {})},
        }
        (self.root / "hosting.json").write_text(json.dumps(value), "utf-8")
        return value

    def prepare_with_worker(self, kind="interface", **worker):
        self.spec = {**self.spec, "worker": {**self.WORKER, **worker}}
        self.hosting()
        return self.prepare(kind)

    def expected_argv(self, stage, kind=None):
        """Each stage's command written out, not taken from the driver."""
        spec = tool.read(self.release / "driver.json")["spec"]
        start = [spec["node"], spec["wrangler"]]
        message = ["--message", (kind or spec["kind"]) + " release " + "a" * 12]
        if stage == "worker-version":
            config = str(self.release / "worker.jsonc")
            return [*start, "versions", "upload", "--config", config, *message]
        if stage == "worker-deploy":
            which = [self.VERSION + "@100%", "-y", "--name", "maimai-party-site"]
            return [*start, "versions", "deploy", *which, *message]
        return [
            *start,
            "pages",
            "deploy",
            str(self.release / "public"),
            "--project-name",
            "maimai-party",
            "--branch",
            "main" if stage == "production" else "review-test",
            "--commit-hash",
            "a" * 40,
            "--commit-dirty=false",
            "--no-bundle",
        ]

    def observed(self, stage):
        return {
            "preview": {"pages_deployment": self.pre_id[:8]},
            "production": {"pages_deployment": self.prod_id[:8]},
            "worker-version": {"worker_version": self.VERSION},
            "worker-deploy": {
                "deployed": {"worker": "maimai-party-site", "version": self.VERSION},
                "replaced": [{"version": self.EARLIER, "percent": 100}],
            },
        }[stage]

    def reading(self, stage, **changes):
        """What the account showed of the Worker just before a production stage ran."""
        worker = self.spec["worker"]
        seen = {
            "name": worker["name"],
            "deployed": [{"version_id": worker["base_version"], "percentage": 100}],
            "deployed_at": "2026-11-22T10:00:00Z",
            "routes": ["maimai.party/*"] if worker["serves_production"] else [],
        }
        value = {
            "sha256": "ab" * 32,
            "observed_at": self.at(self.READ[stage]),
            "account_id": worker["account_id"],
            **changes,
        }
        return {**value, "worker": {**seen, **changes.get("worker", {})}}

    def receipt(self, stage, name=None, /, **changes):
        """A receipt as the recorder writes it, for a run on the fictional morning."""
        state = tool.read(self.release / "driver.json")
        value = {
            "schema": "maimai-release-command-receipt-2",
            "outcome": "completed",
            "release": str(self.release),
            "stage": stage,
            "argv": self.expected_argv(stage),
            "bound": driver.receipt_binding(self.release, state, stage),
            "account_id": self.ACCOUNT,
            "account_source": runner.ACCOUNT_SOURCE,
            "started_at": self.at(self.TIMES[stage][0]),
            "exit_code": 0,
            "finished_at": self.at(self.TIMES[stage][1]),
            "seconds": 240.5,
            "observed": self.observed(stage),
            "output_lines": 12,
            "worker_observed": self.reading(stage) if stage in self.READ else None,
        }
        path = self.root / (name or stage + "-receipt.json")
        path.write_text(json.dumps({**value, **changes}), "utf-8")
        return path

    def worker_checks(self, stage, **extra):
        checks = {
            "worker-version": {"browser": "checked", "comparison": "passed"},
            "worker-deploy": {"browser": "checked", "deployment_status": "this version at 100%"},
        }[stage]
        return self.checks(stage + "-checks.json", **{"checks": checks, **extra})

    def record_worker_stage(self, stage, wrong=None, **changes):
        values = {
            "deployment_id": None,
            "checks_path": self.worker_checks(stage),
            "ran_at": self.at(self.TIMES[stage][2]),
            "released_by": "owner",
            "version_id": self.VERSION,
        }
        if "receipt" not in changes:
            values["receipt"] = self.receipt(stage, **(wrong or {}))
        driver.record(self.release, stage, **{**values, **changes})

    def record_version(self, wrong=None, **changes):
        self.record_worker_stage("worker-version", wrong, **changes)

    def record_deploy(self, wrong=None, **changes):
        self.record_worker_stage("worker-deploy", wrong, **changes)

    def approve_again(self, **extra):
        # The approval file is written before it is judged, so a refused one is cleared.
        (self.root / "approval.json").unlink(missing_ok=True)
        self.approve(**extra)

    def through(self, stage):
        """Record every stage up to and including the named one."""
        steps = (
            ("preview", self.preview),
            ("worker-version", self.record_version),
            ("approval", lambda: self.approve_again(worker_version=self.VERSION)),
            ("production", self.production),
            ("worker-deploy", self.record_deploy),
        )
        for name, step in steps:
            step()
            if name == stage:
                return
        raise AssertionError("Unknown stage: " + stage)

    def quiet(self, stage, **options):
        with patch.object(sys, "stdout", io.StringIO()) as output:
            driver.command(self.release, stage, **options)
        return output.getvalue()

    def next_gate(self):
        return driver.status(self.release)["next_gate"]

    def refused_while(self, name, change, message, action=None):
        """Change one recorded file, expect the next read of it to be refused, restore it."""
        path = self.release / name
        original = path.read_text("utf-8")
        value = json.loads(original)
        change(value)
        path.write_text(json.dumps(value), "utf-8")
        try:
            with self.subTest(file=name, message=message):
                with self.assertRaisesRegex(ValueError, message):
                    (action or (lambda: driver.status(self.release)))()
        finally:
            path.write_text(original, "utf-8")

    def test_worker_section_is_validated_and_its_configuration_is_generated_and_bound(self):
        good = self.WORKER
        for worker in (
            {**good, "name": "Site"},
            {**good, "name": "site-"},
            {**good, "compatibility_date": "27 November"},
            {**good, "compatibility_date": "2026-02-30"},
            {**good, "account_id": "not-an-account"},
            {**good, "account_id": self.ACCOUNT.upper() + "F"},
            {**good, "base_version": "none"},
            {**good, "base_version": "{" + self.EARLIER + "}"},
            {**good, "serves_production": "no"},
            {name: value for name, value in good.items() if name != "base_version"},
            {**good, "routes": ["maimai.party/*"]},
            "site",
        ):
            with self.subTest(worker=worker), self.assertRaisesRegex(ValueError, "[Ww]orker"):
                driver.validate_spec({**self.spec, "worker": worker})
        # The version this release replaces is the one its base release deployed.
        earlier = self.base / "worker-deployment.json"
        tool.save(earlier, {"worker": good["name"], "version_id": self.VERSION})
        with self.assertRaisesRegex(ValueError, "not the version its base release deployed"):
            driver.validate_spec({**self.spec, "worker": good})
        earlier.unlink()
        tool.save(earlier, {"worker": good["name"], "version_id": self.EARLIER})
        self.assertEqual(driver.validate_spec({**self.spec, "worker": good})["worker"], good)
        earlier.unlink()
        state = self.prepare_with_worker()
        config = tool.read(self.release / "worker.jsonc")
        self.assertEqual(
            config,
            {
                "name": "maimai-party-site",
                "compatibility_date": "2026-11-27",
                "assets": {
                    "directory": (self.release / "public").as_posix(),
                    "html_handling": "auto-trailing-slash",
                    "not_found_handling": "404-page",
                },
                "workers_dev": False,
                "preview_urls": True,
                "observability": {"enabled": False},
            },
        )
        self.assertEqual(
            state["worker_config_sha256"], driver.digest(self.release / "worker.jsonc")
        )
        self.assertEqual(
            (self.release / "worker.jsonc").read_text("utf-8"),
            site_worker.configuration("maimai-party-site", "2026-11-27", self.release / "public"),
        )
        (self.release / "worker.jsonc").write_text('{"name": "other"}\n', "utf-8")
        with self.assertRaisesRegex(ValueError, "Worker configuration changed"):
            driver.status(self.release)

    def test_a_release_is_prepared_only_where_the_hosting_check_shows_the_worker_to_be(self):
        self.spec = {**self.spec, "worker": dict(self.WORKER)}
        other = "55555555-5555-4555-8555-555555555555"
        base = {"version_id": self.EARLIER, "percentage": 100}
        late = (driver.clock() - timedelta(hours=1, seconds=1)).isoformat()
        ahead = (driver.clock() + timedelta(seconds=1)).isoformat()
        cases = (
            # The Pages-only form of the check says nothing about the Worker.
            ({"schema": "maimai-hosting-check-1"}, "needs a hosting check that reads the Worker"),
            ({"observed_at": late}, "Refresh the hosting check"),
            ({"observed_at": ahead}, "Refresh the hosting check"),
            ({"account_id": "f" * 32}, "another account"),
            ({"worker": {"name": "another-worker"}}, "read another Worker"),
            # The Worker has moved since the section was written, or shares its traffic.
            ({"worker": {"deployed": [{**base, "version_id": other}]}}, "not at the version"),
            (
                {"worker": {"deployed": [{**base, "percentage": 50}, {**base, "percentage": 50}]}},
                "not at the version",
            ),
            ({"worker": {"deployed": []}}, "not at the version"),
            ({"worker": {"note": "extra"}}, "worker part takes exactly"),
            ({"worker": {"routes": "maimai.party/*"}}, "worker part takes exactly"),
            ({"worker": {"deployed_at": "not-a-time"}}, "time is text with an explicit timezone"),
            ({"worker": {"deployed_at": "2026-11-22T10:00:00"}}, "explicit timezone"),
            ({"worker": {"deployed_at": "2099-01-01T00:00:00Z"}}, "deployed after it was read"),
            # A route that can reach the production hostname in any form but the plain one.
            *(
                ({"worker": {"routes": [pattern]}}, "can match the production hostname but is not")
                for pattern in (
                    "https://maimai.party/*",
                    "MAIMAI.PARTY/*",
                    "*maimai.party/*",
                    "*/*",
                    "maimai.party/app/*",
                    "*://maimai.party/*",
                )
            ),
            # The section says Pages still answers the hostname, and the zone says otherwise.
            (
                {"worker": {"routes": ["maimai.party/*"]}},
                "does not serve production, but the zone has route maimai.party/\\* to it",
            ),
        )
        for changes, message in cases:
            (self.root / "spec.json").unlink(missing_ok=True)
            self.hosting(**changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.prepare()
            # Refused before anything is built.
            self.assertFalse(self.release.exists())
        # And the other way round.
        self.spec["worker"]["serves_production"] = True
        (self.root / "spec.json").unlink(missing_ok=True)
        self.hosting(worker={"routes": ["next.maimai.party/*"]})
        with self.assertRaisesRegex(ValueError, "serves production, but the zone has no route"):
            self.prepare()
        self.assertFalse(self.release.exists())
        (self.root / "spec.json").unlink(missing_ok=True)
        # A check that changes while the release is being built is not the one that was read.
        self.hosting(worker={"routes": ["maimai.party/*"]})
        original = self.make_release

        def swapped(*arguments):
            self.hosting(worker={"routes": ["maimai.party/*", "next.maimai.party/*"]})
            original(*arguments)

        with patch.object(self, "make_release", swapped):
            with self.assertRaisesRegex(ValueError, "hosting check changed while the release"):
                self.prepare()
        (self.root / "spec.json").unlink()
        self.spec["release"] = str(self.root / "release-2")
        self.release = self.root / "release-2"
        check = self.hosting(worker={"routes": ["maimai.party/*", "next.maimai.party/*"]})
        state = self.prepare()
        # What the account showed is kept with the release, and bound into its receipts.
        self.assertEqual(
            state["worker_hosting"],
            {
                "sha256": driver.digest(self.root / "hosting.json"),
                "observed_at": check["observed_at"],
                "account_id": self.ACCOUNT,
                "worker": check["worker"],
            },
        )
        self.assertEqual(driver.PRODUCTION_HOST, "maimai.party")

    def test_a_release_without_a_worker_section_is_recorded_as_before(self):
        self.prepare()
        self.assertFalse((self.release / "worker.jsonc").exists())
        with self.assertRaisesRegex(ValueError, "other releases have none"):
            self.preview(receipt=self.root / "hosting.json")
        self.preview()
        for stage in ("worker-version", "worker-deploy"):
            with self.subTest(stage=stage), self.assertRaisesRegex(ValueError, "no Worker section"):
                self.quiet(stage)
        with self.assertRaisesRegex(ValueError, "no Worker section"):
            driver.record(
                self.release,
                "worker-version",
                None,
                self.checks("c.json"),
                "2026-11-23T01:35:00Z",
                "owner",
                version_id=self.VERSION,
            )
        with self.assertRaisesRegex(ValueError, "only when there is one"):
            self.approve_again(worker_version=self.VERSION)
        self.assertNotIn("run_release_command", self.quiet("preview"))
        with self.assertRaisesRegex(ValueError, "Only a release with a worker section"):
            runner.run(self.release, "preview", self.root / "never.json", echo=False)
        self.assertFalse((self.root / "never.json").exists())
        # The gate and the deployment record keep the shape they had before the Worker path,
        # so a release that was under way when the driver changed can be resumed.
        self.approve_again()
        gate = tool.read(self.release / "production-gate.json")
        self.assertEqual(set(gate), {"approval", "command", "preview_sha256"})
        self.approve_again()
        self.production()
        deployment = tool.read(self.release / "deployment.json")
        self.assertNotIn("site_worker", deployment)
        self.assertNotIn("receipt", deployment["upload"])
        self.assertEqual(deployment["workers"], "Not managed by this driver")
        self.assertEqual(self.next_gate(), "retain")

    def test_complete_flow_with_a_worker_version_keeps_pages_first(self):
        self.prepare_with_worker()
        self.assertEqual(self.next_gate(), "preview upload and checks")
        # The Worker version is uploaded only after the Pages preview is checked.
        with self.assertRaises((ValueError, OSError)):
            self.quiet("worker-version")
        with self.assertRaisesRegex(ValueError, "records every command with its receipt"):
            self.preview(receipt=None)
        self.preview()
        self.assertEqual(self.next_gate(), "Worker version upload and checks")
        with self.assertRaisesRegex(ValueError, "before asking for approval"):
            self.approve_again(worker_version=self.VERSION)
        printed = self.quiet("worker-version")
        self.assertIn(driver.powershell(self.expected_argv("worker-version")), printed)
        self.assertIn("scripts.run_release_command", printed)
        self.assertIn("--stage worker-version", printed)
        self.assertNotIn("--hosting", printed)
        self.record_version()
        with self.assertRaises(FileExistsError):
            self.record_version()
        self.assertEqual(self.next_gate(), "Adam's production approval")
        # The approval names the Worker version that was checked.
        for approval in ({}, {"worker_version": self.EARLIER}):
            with (
                self.subTest(approval=approval),
                self.assertRaisesRegex(ValueError, "Worker version"),
            ):
                self.approve_again(**approval)
        with self.assertRaisesRegex(ValueError, "predates a checked upload"):
            self.approve_again(worker_version=self.VERSION, approved_at=self.at("01:20"))
        self.approve_again(worker_version=self.VERSION)
        gate = tool.read(self.release / "production-gate.json")
        self.assertEqual(
            (gate["worker_version_sha256"], gate["driver_sha256"]),
            (
                driver.digest(self.release / "worker-version.json"),
                driver.digest(self.release / "driver.json"),
            ),
        )
        with self.assertRaisesRegex(ValueError, "Production gate already exists"):
            self.quiet("worker-version")
        with self.assertRaisesRegex(ValueError, "Production gate already exists"):
            self.record_version()
        # The Worker is deployed only after Pages production is recorded.
        with self.assertRaisesRegex(ValueError, "Publish and record Pages first"):
            self.quiet("worker-deploy")
        with self.assertRaisesRegex(ValueError, "Publish and record Pages first"):
            self.record_worker_stage("worker-deploy", receipt=self.root / "hosting.json")
        self.production()
        deployment = tool.read(self.release / "deployment.json")
        self.assertEqual(
            deployment["site_worker"],
            {
                "name": "maimai-party-site",
                "approved_version": self.VERSION,
                "base_version": self.EARLIER,
                "serves_production": False,
                "deploy": "recorded separately in worker-deployment.json, after this",
            },
        )
        self.assertEqual(deployment["upload"]["receipt"]["stage"], "production")
        self.assertEqual(self.next_gate(), "Worker deploy and checks")
        with self.assertRaisesRegex(ValueError, "Record the Worker deploy before retaining"):
            driver.retain(self.release, self.root / "archive.zip", self.root)
        printed = self.quiet("worker-deploy")
        self.assertIn(driver.powershell(self.expected_argv("worker-deploy")), printed)
        # The hint for a stage that changes what is published asks for the fresh reading.
        self.assertIn("--stage worker-deploy --receipt", printed)
        self.assertIn("--hosting HOSTING_CHECK_READ_JUST_NOW.json", printed)
        self.record_deploy()
        recorded = tool.read(self.release / "worker-deployment.json")
        self.assertEqual(
            {name: recorded[name] for name in ("worker", "version_id", "rollback_version")},
            {
                "worker": "maimai-party-site",
                "version_id": self.VERSION,
                "rollback_version": self.EARLIER,
            },
        )
        self.assertIs(recorded["serves_production"], False)
        self.assertEqual(
            recorded["rollback_evidence"],
            "the deploy's output: it replaced the specification's base_version",
        )
        self.assertEqual(
            set(recorded["receipt"]["bound"]),
            {
                "driver.json",
                "preparation_sha256",
                "inventory_sha256",
                "worker_config_sha256",
                "node_sha256",
                "wrangler_sha256",
                "preview-upload.json",
                "worker-version.json",
                "production-gate.json",
                "deployment.json",
            },
        )
        self.assertEqual(
            recorded["receipt"]["bound"]["deployment.json"],
            driver.digest(self.release / "deployment.json"),
        )
        with self.assertRaisesRegex(ValueError, "Worker deploy already recorded"):
            self.quiet("worker-deploy")
        with self.assertRaises(FileExistsError):
            self.record_deploy()
        self.assertEqual(self.next_gate(), "retain")
        with patch.object(sys, "stdout", io.StringIO()):
            driver.retain(self.release, self.root / "archive.zip", self.root)
        retained = tool.read(self.release / "retention.json")
        self.assertEqual(
            retained["worker_deployment_sha256"],
            driver.digest(self.release / "worker-deployment.json"),
        )
        self.assertIn("update production record", self.next_gate())
        self.refused_while(
            "retention.json",
            lambda value: value.update(worker_deployment_sha256="0" * 64),
            "Retained deployment receipt changed",
        )

    def test_a_stage_is_recorded_only_with_the_receipt_of_its_own_completed_command(self):
        self.prepare_with_worker()
        with self.assertRaisesRegex(ValueError, "different Pages deployment"):
            self.preview(receipt=self.receipt("preview", observed={"pages_deployment": "f" * 8}))
        self.preview()
        for change in (
            lambda value: value.update(reported_by=" "),
            lambda value: value.update(deployment_id="not-a-deployment"),
            lambda value: value.update(note="added"),
        ):
            self.refused_while("preview-upload.json", change, "preview upload record changed")
        state = tool.read(self.release / "driver.json")
        bound = driver.receipt_binding(self.release, state, "worker-version")
        argv = self.expected_argv("worker-version")
        wrong_receipts = (
            ({"schema": "something-else"}, "Not a command receipt"),
            # The recorder's first form had no reading of the account before production.
            ({"schema": "maimai-release-command-receipt-1"}, "recorder's first form"),
            ({"outcome": "started"}, "not recorded as completed"),
            ({"outcome": "interrupted"}, "not recorded as completed"),
            ({"release": str(self.base)}, "different command, stage or state"),
            ({"stage": "preview"}, "different command, stage or state"),
            ({"argv": [*argv, "--extra"]}, "different command, stage or state"),
            (
                {"bound": {**bound, "preview-upload.json": "0" * 64}},
                "different command, stage or state",
            ),
            ({"bound": {**bound, "inventory_sha256": "0" * 64}}, "different command, stage"),
            ({"account_id": "f" * 32}, "different account"),
            ({"exit_code": 1}, "did not succeed"),
            ({"exit_code": False}, "did not succeed"),
            ({"exit_code": None}, "did not succeed"),
            ({"seconds": None}, "elapsed time"),
            ({"seconds": True}, "elapsed time"),
            ({"seconds": -1}, "elapsed time"),
            ({"seconds": float("inf")}, "elapsed time"),
            ({"finished_at": self.at("01:05")}, "out of order"),
            ({"started_at": "2026-11-23T01:10:00"}, "timezone"),
            ({"started_at": self.at("00:59")}, "before the gate it follows"),
            ({"observed": {"worker_version": self.EARLIER}}, "does not name this version"),
            ({"observed": {"worker_version": None}}, "does not name this version"),
            ({"observed": None}, "lacks what the command reported"),
            # Only the stages that change what is published carry a reading of the Worker.
            (
                {"worker_observed": self.reading("production")},
                "Only a production stage's receipt",
            ),
        )
        for wrong, message in wrong_receipts:
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, message):
                self.record_version(wrong)
        wrong_records = (
            ({"receipt": None}, "records every command with its receipt"),
            ({"ran_at": self.at("01:20")}, "out of order"),
            ({"version_id": "3333"}, "full Worker version UUID"),
            ({"version_id": self.EARLIER}, "version this upload created"),
            ({"deployment_id": self.pre_id}, "by its version"),
            ({"checks_path": self.checks("plain-checks.json")}, "checks.comparison"),
        )
        for changes, message in wrong_records:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.record_version(**changes)
        self.assertFalse((self.release / "worker-version.json").exists())
        self.record_version()
        # Until the approval seals it, the version record is checked in full on every read.
        self.refused_while(
            "worker-version.json",
            lambda value: value["receipt"].update(exit_code=1),
            "did not succeed",
            lambda: self.approve_again(worker_version=self.VERSION),
        )
        self.refused_while(
            "worker-version.json",
            lambda value: value["receipt"].update(observed={"worker_version": self.EARLIER}),
            "does not name this version",
        )
        self.approve_again(worker_version=self.VERSION)
        with self.assertRaisesRegex(ValueError, "before the gate it follows"):
            self.production(receipt=self.receipt("production", started_at=self.at("01:50")))
        # Before production the account was read again, and the receipt carries that reading.
        other = "55555555-5555-4555-8555-555555555555"
        moved = {"deployed": [{"version_id": other, "percentage": 100}]}
        for reading, message in (
            (None, "reading of the Worker takes exactly"),
            (self.reading("production", observed_at=self.at("01:54")), "maximum age is 15 minutes"),
            (self.reading("production", observed_at=self.at("02:11")), "maximum age is 15 minutes"),
            (self.reading("production", account_id="f" * 32), "another account"),
            (self.reading("production", sha256="short"), "reading of the Worker takes exactly"),
            # Someone deployed to the Worker, or added the route, after the release was prepared.
            (self.reading("production", worker=moved), "not at the version this release names"),
            (
                self.reading("production", worker={"routes": ["maimai.party/*"]}),
                "does not serve production, but the zone has route",
            ),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.production(receipt=self.receipt("production", worker_observed=reading))
        self.production()
        # Until the Worker deploy seals it, so is the Pages production record.
        for change, message in (
            (lambda value: value["upload"]["receipt"].update(exit_code=1), "did not succeed"),
            (lambda value: value["approval"].update(evidence="other"), "binding changed"),
            (lambda value: value["checks_after_deployment"].update(passed=False), "did not pass"),
            (lambda value: value["site"].update(rollback_deployment="none"), "binding changed"),
            (lambda value: value["site"].update(files=0), "binding changed"),
            (lambda value: value["source"].update(main_commit="c" * 40), "binding changed"),
            (
                lambda value: value["site_worker"].update(approved_version=self.EARLIER),
                "binding changed",
            ),
            (lambda value: value.update(released_by="someone else"), "binding changed"),
            (lambda value: value["upload"].update(reported_by=" "), "upload record changed"),
            (lambda value: value["upload"].update(note="added"), "upload record changed"),
        ):
            self.refused_while(
                "deployment.json", change, message, lambda: self.quiet("worker-deploy")
            )
        deployed = self.observed("worker-deploy")
        wrong_deploys = (
            ({"started_at": self.at("02:59")}, "before the gate it follows"),
            (
                {"worker_observed": self.reading("worker-deploy", worker=moved)},
                "at neither base_version nor the approved version",
            ),
            ({"worker_observed": None}, "reading of the Worker takes exactly"),
            ({"outcome": "interrupted"}, "not recorded as completed"),
            ({"exit_code": 2}, "did not succeed"),
            ({"stage": "worker-version"}, "different command, stage or state"),
            (
                {"observed": {**deployed, "deployed": {"worker": "other", "version": other}}},
                "does not report this version deployed",
            ),
            ({"observed": {**deployed, "deployed": None}}, "does not report this version"),
            (
                {"observed": {**deployed, "replaced": [{"version": other, "percent": 100}]}},
                "checks.unexpected_base",
            ),
            (
                {"observed": {**deployed, "replaced": [{"version": self.VERSION, "percent": 100}]}},
                "checks.repeated_deploy",
            ),
            (
                {
                    "observed": {
                        **deployed,
                        "replaced": [
                            {"version": self.EARLIER, "percent": 50},
                            {"version": other, "percent": 50},
                        ],
                    }
                },
                "does not show one earlier version at 100%",
            ),
            ({"observed": {**deployed, "replaced": []}}, "does not show one earlier version"),
        )
        for wrong, message in wrong_deploys:
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, message):
                self.record_deploy(wrong)
        for changes, message in (
            ({"version_id": self.EARLIER}, "version that was approved"),
            ({"ran_at": self.at("03:05")}, "out of order"),
            ({"checks_path": self.checks("no-status.json")}, "checks.deployment_status"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.record_deploy(**changes)
        self.assertFalse((self.release / "worker-deployment.json").exists())
        # A deploy that finds the version already in place (a repeat after a run that was cut
        # short) does not show what the first attempt replaced. The operator has to say what
        # the deployment history shows, and the record says that is where it comes from.
        again = {**deployed, "replaced": [{"version": self.VERSION, "percent": 100}]}
        told = {
            "deployment_status": "this version at 100%",
            "repeated_deploy": "the history shows the first attempt replaced the base version",
        }
        with self.assertRaisesRegex(ValueError, "first_attempt_replaced"):
            self.record_deploy({"observed": again}, checks_path=self.checks("t1.json", checks=told))
        for first in ("the base", self.VERSION):
            with self.subTest(first=first), self.assertRaisesRegex(ValueError, "first_attempt"):
                checks = self.checks("t2.json", checks=told, first_attempt_replaced=first)
                self.record_deploy({"observed": again}, checks_path=checks)
        with self.assertRaisesRegex(ValueError, "checks.repeated_deploy"):
            bare = {**told, "repeated_deploy": True}
            checks = self.checks("t2.json", checks=bare, first_attempt_replaced=self.EARLIER)
            self.record_deploy({"observed": again}, checks_path=checks)
        # If the history shows the first attempt replaced some other version, that needs its
        # explanation too; the record never falls back to the specification by itself.
        with self.assertRaisesRegex(ValueError, "checks.unexpected_base"):
            checks = self.checks("t3.json", checks=told, first_attempt_replaced=other)
            self.record_deploy({"observed": again}, checks_path=checks)
        checks = self.checks("t4.json", checks=told, first_attempt_replaced=self.EARLIER)
        # Read just before the repeat, the account showed the approved version in place.
        in_place = {"deployed": [{"version_id": self.VERSION, "percentage": 100}]}
        repeat = {
            "observed": again,
            "worker_observed": self.reading("worker-deploy", worker=in_place),
        }
        self.record_deploy(repeat, checks_path=checks)
        recorded = tool.read(self.release / "worker-deployment.json")
        self.assertEqual(recorded["rollback_version"], self.EARLIER)
        self.assertEqual(
            recorded["rollback_evidence"],
            "the operator's reading of the deployment history (checks.repeated_deploy), because "
            "this deploy found the version already in place: it replaced the specification's "
            "base_version",
        )
        # A Pages stage is still recorded by its deployment, never by a version.
        with self.assertRaisesRegex(ValueError, "by its deployment"):
            self.preview(version_id=self.VERSION)

    def test_a_recorded_worker_deploy_is_checked_in_full_every_time_it_is_read(self):
        self.prepare_with_worker()
        self.through("worker-deploy")
        self.assertEqual(self.next_gate(), "retain")
        changes = (
            (lambda value: value.pop("receipt"), "Not a command receipt"),
            (lambda value: value["receipt"].update(outcome="interrupted"), "not recorded as"),
            (lambda value: value["receipt"].update(exit_code=1), "did not succeed"),
            (lambda value: value["receipt"].update(account_id="f" * 32), "different account"),
            (
                lambda value: value["receipt"]["observed"].update(replaced=[]),
                "does not show one earlier version at 100%",
            ),
            (lambda value: value.update(rollback_version=self.VERSION), "binding changed"),
            (lambda value: value.update(worker="another-worker"), "binding changed"),
            (lambda value: value.update(serves_production=True), "binding changed"),
            (lambda value: value["approval"].update(evidence="other"), "binding changed"),
            (lambda value: value.update(pages_deployment_sha256="0" * 64), "binding changed"),
            (lambda value: value.update(released_by=" "), "Name who ran the deploy"),
            (lambda value: value.update(released_at=self.at("03:05")), "out of order"),
            (lambda value: value["checks"].update(passed=False), "did not pass"),
        )
        for change, message in changes:
            self.refused_while("worker-deployment.json", change, message)
            self.refused_while(
                "worker-deployment.json",
                change,
                message,
                lambda: driver.retain(self.release, self.root / "archive.zip", self.root),
            )
        # An earlier record changed after the fact no longer matches what later ones bound.
        for name in ("preview-upload.json", "worker-version.json", "deployment.json"):
            with self.subTest(name=name):
                self.refused_while(name, lambda value: value.update(note="edited"), ".")
        self.assertEqual(self.next_gate(), "retain")
        self.assertFalse((self.root / "archive.zip").exists())

    def test_the_capacity_review_reads_the_records_the_driver_and_recorder_really_write(self):
        import runpy

        self.prepare_with_worker()
        self.through("worker-deploy")
        # The account as it reads after the deploy, read just now by the real clock, which
        # the script uses: the approved version is in place.
        check = {
            **self.hosting(worker={"deployed": [{"version_id": self.VERSION, "percentage": 100}]}),
            "observed_at": datetime.now(UTC).isoformat(),
        }
        path = self.root / "after-deploy.json"
        path.write_text(json.dumps(check), "utf-8")
        script = Path(tool.__file__).with_name("write_capacity_review.py")

        def review(output, hosting=path):
            arguments = [str(script), str(hosting), str(self.release), str(output), "--worker"]
            with patch.object(sys, "argv", arguments), patch.object(sys, "stdout", io.StringIO()):
                runpy.run_path(str(script), run_name="__main__")

        # Every record of the folder is found and agrees, so this small release is stopped
        # only by the last question, how many files it holds.
        with self.assertRaisesRegex(SystemExit, "does not demonstrate capacity above the default"):
            review(self.root / "review")
        self.assertFalse((self.root / "review").exists())
        # The same folder while the Worker is still at the version before this release.
        earlier = self.root / "before-deploy.json"
        earlier.write_text(
            json.dumps({**self.hosting(), "observed_at": datetime.now(UTC).isoformat()}), "utf-8"
        )
        with self.assertRaisesRegex(SystemExit, "not at the version the live release folder"):
            review(self.root / "review-earlier", earlier)
        # And once the specification is edited, the receipts no longer bind it.
        state = tool.read(self.release / "driver.json")
        state["spec"]["release_note"] = "edited after the commands ran"
        (self.release / "driver.json").write_text(json.dumps(state), "utf-8")
        with self.assertRaisesRegex(SystemExit, "as completed on this account"):
            review(self.root / "review-edited")

    def test_a_deploy_that_replaced_another_version_is_recorded_as_what_it_replaced(self):
        self.prepare_with_worker()
        self.through("production")
        other = "55555555-5555-4555-8555-555555555555"
        found = {**self.observed("worker-deploy"), "replaced": [{"version": other, "percent": 100}]}
        # The deploy has happened. Repeating it would only hide what it replaced.
        with self.assertRaisesRegex(ValueError, "Do not repeat the deploy"):
            self.record_deploy({"observed": found})
        explained = {
            "deployment_status": "this version at 100%",
            "unexpected_base": "a rehearsal left that version deployed; Adam kept the release",
        }
        # A bare "true" explains nothing.
        with self.assertRaisesRegex(ValueError, "checks.unexpected_base"):
            unexplained = self.checks("true.json", checks={**explained, "unexpected_base": True})
            self.record_deploy({"observed": found}, checks_path=unexplained)
        checks = self.checks("explained.json", checks=explained)
        self.record_deploy({"observed": found}, checks_path=checks)
        recorded = tool.read(self.release / "worker-deployment.json")
        self.assertEqual(
            (recorded["version_id"], recorded["rollback_version"]), (self.VERSION, other)
        )
        self.assertIn("checks.unexpected_base", recorded["rollback_evidence"])
        self.assertEqual(self.next_gate(), "retain")
        self.refused_while(
            "worker-deployment.json",
            lambda value: value["checks"]["checks"].pop("unexpected_base"),
            "checks.unexpected_base",
        )
        self.refused_while(
            "worker-deployment.json",
            lambda value: value.update(rollback_version=self.EARLIER),
            "binding changed",
        )

    def test_the_specification_and_recorded_times_cannot_shift_under_a_release(self):
        self.prepare_with_worker()
        # A recorded time cannot be corrected, and the next command may only run after it,
        # so a time ahead of the clock is refused when it is given.
        with self.assertRaisesRegex(ValueError, "time given for this stage is later than now"):
            self.preview(ran_at="2026-11-23T13:00:00Z")
        self.through("worker-version")
        with self.assertRaisesRegex(ValueError, "approval time is later than now"):
            self.approve_again(worker_version=self.VERSION, approved_at="2026-11-23T13:00:00Z")
        self.assertFalse((self.release / "production-gate.json").exists())
        self.approve_again(worker_version=self.VERSION)
        self.production()
        # What the section says is bound into every receipt and into the approval's gate:
        # which host answers the production hostname cannot be changed after the fact.
        # The section must also still agree with what the account showed at preparation.
        for change, message in (
            (
                lambda value: value["spec"]["worker"].update(serves_production=True),
                "serves production, but the zone has no route",
            ),
            (
                lambda value: value["spec"]["worker"].update(base_version=self.VERSION),
                "not at the version this release names as base_version",
            ),
            (lambda value: value["spec"]["worker"].update(account_id="f" * 32), "another account"),
            (
                lambda value: value["worker_hosting"]["worker"].update(routes=["x.example/*"]),
                "not the one the release was prepared with",
            ),
            # A release prepared before the reading was kept is named for what it is.
            (lambda value: value.pop("worker_hosting"), "prepared before the Worker's hosting"),
            # Anything else in the file is caught by the receipts, which bind it whole.
            (lambda value: value.update(note="edited"), "different command, stage or"),
        ):
            for action in (None, lambda: self.quiet("worker-deploy")):
                self.refused_while("driver.json", change, message, action)
            self.refused_while(
                "driver.json",
                change,
                message,
                lambda: runner.run(
                    self.release, "worker-deploy", self.root / "no.json", self.root / "hosting.json"
                ),
            )
        self.assertFalse((self.root / "no.json").exists())
        self.record_deploy()
        self.assertEqual(self.next_gate(), "retain")

    def test_the_reading_must_still_be_fresh_when_the_command_is_about_to_start(self):
        self.prepare_with_worker()
        self.through("approval")
        noon = driver.clock()
        # Read 14 minutes before the recorder began. Verifying the release then took two
        # minutes, so at launch the reading is 16 minutes old.
        aged = self.read_again("aged.json", observed_at=(noon - timedelta(minutes=14)).isoformat())
        self.clock.stop()
        with patch.object(driver, "clock", side_effect=[noon, noon + timedelta(minutes=2)]):
            with self.assertRaisesRegex(ValueError, "now more than 15 minutes old"):
                runner.run(self.release, "production", self.root / "aged-receipt.json", aged)
        # Refused before the receipt is reserved, so nothing was started.
        self.assertFalse((self.root / "aged-receipt.json").exists())

    def test_whichever_host_answers_the_production_hostname_shows_the_live_manifest(self):
        # Before the cutover Pages answers it: Pages production needs the live manifest, and
        # the deployed Worker, which has no hostname, is confirmed from its deployment status.
        self.prepare_with_worker()
        self.through("approval")
        without_live = self.checks("without-live.json", live_manifest_sha256=None)
        with self.assertRaisesRegex(ValueError, "Live manifest check mismatch"):
            self.production(checks_path=without_live)
        self.production()
        status_only = self.worker_checks("worker-deploy", live_manifest_sha256=None)
        self.record_deploy(checks_path=status_only)
        self.assertEqual(self.next_gate(), "retain")

    def test_after_the_cutover_the_worker_must_show_the_live_manifest_and_pages_need_not(self):
        # A catalog release, whose manifest differs from the one both hosts show beforehand.
        self.new_default = "newer"
        self.prepare_with_worker("catalog", serves_production=True)
        self.assertNotEqual(
            driver.digest(self.release / "public/manifest.json"),
            driver.digest(self.base / "public/manifest.json"),
        )
        self.through("approval")
        # Pages no longer answers the production hostname; it is checked at its own address.
        self.production(checks_path=self.checks("pages-address.json", live_manifest_sha256=None))
        status_only = {"browser": "checked", "deployment_status": "this version at 100%"}
        compared = {**status_only, "comparison": "production sample passed"}
        with self.assertRaisesRegex(ValueError, "Live manifest check mismatch"):
            self.record_deploy(
                checks_path=self.checks("d1.json", checks=compared, live_manifest_sha256=None)
            )
        with self.assertRaisesRegex(ValueError, "checks.comparison"):
            self.record_deploy(checks_path=self.checks("d2.json", checks=status_only))
        with self.assertRaisesRegex(ValueError, "checks.deployment_status"):
            self.record_deploy(checks_path=self.checks("d3.json", checks={"comparison": "passed"}))
        self.record_deploy(checks_path=self.checks("d4.json", checks=compared))
        recorded = tool.read(self.release / "worker-deployment.json")
        self.assertIs(recorded["serves_production"], True)
        deployment = tool.read(self.release / "deployment.json")
        self.assertIs(deployment["site_worker"]["serves_production"], True)
        self.assertEqual(
            (deployment["catalog"]["version"], deployment["site"]["catalog_default"]),
            ("newer", "newer"),
        )
        self.assertEqual(self.next_gate(), "retain")

    # --- The recorder, run for real against a stand-in for Wrangler ---------------------

    def use_stand_in(self, **answers):
        """Make the release's Node and Wrangler this Python and a script that prints what
        Wrangler 4.135.0 printed, so the recorder runs a real process and nothing leaves."""
        script = self.root / "stand_in_wrangler.py"
        script.write_text(STAND_IN_WRANGLER, "utf-8")
        self.clock.stop()  # A real process is timed by the real clock.
        self.spec.update(
            node=str(Path(os.path.realpath(sys.executable)).resolve()),
            wrangler=str(script),
            wrangler_sha256=driver.digest(script),
        )
        self.answer(**answers)

    def answer(self, **changes):
        banner = ["", " ⛅️ wrangler 4.135.0 (update available 4.169.1)", "─" * 47]
        complete = "✨ Deployment complete! Take a peek over at https://"
        answers = {
            "preview": [
                *banner,
                "✨ Success! Uploaded 2 files (1.37 sec)",
                "\U0001f30e Deploying...",
                complete + self.pre_id[:8] + ".maimai-party.pages.dev",
                "✨ Deployment alias URL: https://review-test.maimai-party.pages.dev",
            ],
            "production": [
                *banner,
                "\U0001f30e Deploying...",
                complete + self.prod_id[:8] + ".maimai-party.pages.dev",
            ],
            # Two invented lines follow the real ones, to show that such text is masked.
            "worker-version": [
                *upload_transcript(self.VERSION),
                "Signed in as someone@example.com",
                "token: abc123",
            ],
            "worker-deploy": deploy_transcript(self.EARLIER, self.VERSION),
        }
        document = {name: {"code": 0, "lines": lines} for name, lines in answers.items()}
        document.update(changes)
        (self.root / "answers.json").write_text(json.dumps(document), "utf-8")

    def calls(self):
        path = self.root / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()]

    def run_stage(self, stage, name=None, hosting=None):
        receipt = self.root / (name or stage + "-ran.json")
        arguments = ["--release", str(self.release), "--stage", stage, "--receipt", str(receipt)]
        if hosting is not None:
            arguments += ["--hosting", str(hosting)]
        with patch.object(sys, "stdout", io.StringIO()) as output:
            code = runner.main(arguments)
        return code, receipt, output.getvalue()

    def read_again(self, name="read-again.json", **changes):
        """The account read again just now, saved beside the first hosting check."""
        value = self.hosting(**changes)
        path = self.root / name
        path.write_text(json.dumps(value), "utf-8")
        return path

    def cli(self, *arguments):
        with patch.object(sys, "argv", ["release_driver", *map(str, arguments)]):
            with patch.object(sys, "stdout", io.StringIO()) as output:
                driver.main()
        return output.getvalue()

    def cli_record(self, stage, flag, identifier, receipt, checks):
        self.cli(
            "record",
            "--release",
            self.release,
            "--stage",
            stage,
            flag,
            identifier,
            "--checks",
            checks,
            "--ran-at",
            runner.now(),
            "--released-by",
            "owner",
            "--receipt",
            receipt,
        )

    def test_the_recorder_runs_each_stage_and_the_driver_accepts_its_receipts(self):
        self.use_stand_in()
        self.prepare_with_worker("catalog")
        with self.assertRaisesRegex(ValueError, "folder does not exist"):
            runner.run(self.release, "preview", self.root / "missing/receipt.json", echo=False)
        # A receipt inside the release would be published, archived or read as configuration.
        for inside in (self.release / "public/receipt.json", self.release / "wrangler.jsonc"):
            with (
                self.subTest(inside=inside),
                self.assertRaisesRegex(ValueError, "outside the release folder"),
            ):
                runner.run(self.release, "preview", inside, echo=False)
            self.assertFalse(inside.exists())
        # So would one above the release that is named like the uploader's configuration.
        for name in ("wrangler.json", "wrangler.jsonc", "Wrangler.toml"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "configuration"):
                runner.run(self.release, "preview", self.root / name, echo=False)
            self.assertFalse((self.root / name).exists())
        (self.root / "held.json.partial").write_text("", "utf-8")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.run_stage("preview", "held.json")
        (self.root / "held.json.partial").unlink()
        with self.assertRaisesRegex(ValueError, "Record Adam's approval|preview-upload"):
            self.run_stage("production", "too-early.json")
        # Only the stages that change what is published take a fresh reading of the account.
        with self.assertRaisesRegex(ValueError, "Only the production stages take a hosting check"):
            self.run_stage("preview", "unread.json", self.read_again())
        self.assertEqual(self.calls(), [])
        settings = {"WRANGLER_LOG": "debug", "COLUMNS": "40", "CLOUDFLARE_ACCOUNT_ID": ""}
        with patch.dict(os.environ, settings):
            code, receipt, shown = self.run_stage("preview")
        self.assertEqual(code, 0)
        value = tool.read(receipt)
        self.assertEqual(
            {name: value[name] for name in ("schema", "outcome", "release", "stage", "argv")},
            {
                "schema": "maimai-release-command-receipt-2",
                "outcome": "completed",
                "release": str(self.release),
                "stage": "preview",
                "argv": self.expected_argv("preview"),
            },
        )
        self.assertEqual(
            (value["account_id"], value["exit_code"], value["observed"], value["output_lines"]),
            (self.ACCOUNT, 0, {"pages_deployment": self.pre_id[:8]}, 7),
        )
        self.assertFalse(receipt.with_name(receipt.name + ".partial").exists())
        self.assertIn("Deployment complete!", shown)
        # The command ran in the release folder, on the release's account, quietly.
        self.assertEqual(
            self.calls()[0],
            {
                "kind": "preview",
                "args": self.expected_argv("preview")[2:],
                "cwd": str(self.release),
                "env": {
                    "CLOUDFLARE_ACCOUNT_ID": self.ACCOUNT,
                    "CI": "true",
                    "WRANGLER_SEND_METRICS": "false",
                    "WRANGLER_LOG": None,
                    "COLUMNS": None,
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.run_stage("preview")
        checks = self.checks("preview-checks.json")
        self.cli_record("preview", "--deployment-id", self.pre_id, receipt, checks)
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.run_stage("preview", "again.json")
        printed = self.cli("upload-command", "--release", self.release, "--stage", "worker-version")
        self.assertIn("'versions' 'upload'", printed)
        # A command may only run after the gate before it. Checked before it runs: a receipt
        # that starts earlier than that gate's recorded time could never be recorded.
        with patch.object(driver, "clock", return_value=datetime(2020, 1, 1, tzinfo=UTC)):
            with self.assertRaisesRegex(ValueError, "dated later than now"):
                self.run_stage("worker-version", "early.json")
        code, receipt, shown = self.run_stage("worker-version")
        value = tool.read(receipt)
        self.assertEqual((code, value["observed"]), (0, {"worker_version": self.VERSION}))
        self.assertEqual(value["argv"], self.expected_argv("worker-version", "catalog"))
        # What the tool printed is shown with addresses and credentials masked, and not kept.
        self.assertIn("Worker Version ID: " + self.VERSION, shown)
        self.assertIn("Signed in as <email>", shown)
        self.assertIn("token: <hidden>", shown)
        kept = receipt.read_text("utf-8")
        for text in ("someone@example.com", "abc123"):
            self.assertNotIn(text, shown + kept)
        for text in ("Version Preview URL", "workers.dev", "<email>", "Signed in"):
            self.assertNotIn(text, kept)
        checks = self.worker_checks("worker-version")
        self.cli_record("worker-version", "--version-id", self.VERSION, receipt, checks)
        with self.assertRaisesRegex(ValueError, "Record Adam's approval"):
            self.run_stage("production", "unapproved.json")
        self.approve_again(worker_version=self.VERSION, approved_at=runner.now())
        with self.assertRaisesRegex(ValueError, "Publish and record Pages first"):
            self.run_stage("worker-deploy", "before-pages.json")
        # A stage that changes what is published needs the account read again just before.
        other = "55555555-5555-4555-8555-555555555555"
        long_ago = (driver.clock() - timedelta(minutes=16)).isoformat()
        for hosting, message in (
            (None, "the account is read again"),
            (self.read_again("old.json", observed_at=long_ago), "maximum age is 15 minutes"),
            (
                self.read_again(
                    "moved.json", worker={"deployed": [{"version_id": other, "percentage": 100}]}
                ),
                "not at the version this release names as base_version",
            ),
            (
                self.read_again("routed.json", worker={"routes": ["maimai.party/*"]}),
                "does not serve production, but the zone has route",
            ),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.run_stage("production", "unread.json", hosting)
        fresh = self.read_again()
        code, receipt, _ = self.run_stage("production", hosting=fresh)
        value = tool.read(receipt)
        self.assertEqual((code, value["observed"]), (0, {"pages_deployment": self.prod_id[:8]}))
        self.assertEqual(
            (value["worker_observed"]["sha256"], value["worker_observed"]["worker"]["deployed"]),
            (driver.digest(fresh), [{"version_id": self.EARLIER, "percentage": 100}]),
        )
        checks = self.checks("production-checks.json")
        self.cli_record("production", "--deployment-id", self.prod_id, receipt, checks)
        with self.assertRaisesRegex(ValueError, "the account is read again"):
            self.run_stage("worker-deploy", "unread.json")
        # Before the deploy the Worker is at the base version, or, for a repeat, already at
        # the approved one; anything else, or a route that has appeared, stops it.
        in_place = [{"version_id": self.VERSION, "percentage": 100}]
        plan = driver.runnable(
            self.release,
            "worker-deploy",
            self.read_again("repeat.json", worker={"deployed": in_place}),
        )
        self.assertEqual(plan["worker_observed"]["worker"]["deployed"], in_place)
        for hosting, message in (
            (
                self.read_again(
                    "moved.json", worker={"deployed": [{"version_id": other, "percentage": 100}]}
                ),
                "at neither base_version nor the approved version",
            ),
            (
                self.read_again("routed.json", worker={"routes": ["maimai.party/*"]}),
                "does not serve production, but the zone has route",
            ),
            (self.read_again("old.json", observed_at=long_ago), "maximum age is 15 minutes"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.run_stage("worker-deploy", "unread.json", hosting)
        code, receipt, _ = self.run_stage("worker-deploy", hosting=self.read_again())
        value = tool.read(receipt)
        self.assertEqual(code, 0)
        self.assertEqual(value["argv"], self.expected_argv("worker-deploy", "catalog"))
        self.assertEqual(value["observed"], self.observed("worker-deploy"))
        checks = self.worker_checks("worker-deploy")
        self.cli_record("worker-deploy", "--version-id", self.VERSION, receipt, checks)
        with self.assertRaisesRegex(ValueError, "already recorded"):
            self.run_stage("worker-deploy", "twice.json")
        # Four commands ran, in order; every refused attempt ran nothing and left no receipt.
        self.assertEqual(
            [call["kind"] for call in self.calls()],
            ["preview", "worker-version", "production", "worker-deploy"],
        )
        for name in (
            "too-early",
            "held",
            "again",
            "early",
            "unapproved",
            "before-pages",
            "unread",
            "twice",
        ):
            self.assertFalse((self.root / (name + ".json")).exists())
        self.assertEqual(self.next_gate(), "retain")
        # Whatever the uploader left in its cache, the archiver skips it, so it cannot block.
        (self.release / ".wrangler/tmp").mkdir()
        (self.release / ".wrangler/tmp/bundle%1.js").write_text("", "utf-8")
        archive = self.root / "a.zip"
        self.cli("retain", "--release", self.release, "--target", archive, "--root", self.root)
        self.assertIn("update production record", self.next_gate())
        import zipfile

        with zipfile.ZipFile(archive) as retained:
            names = retained.namelist()
        for name in ("worker.jsonc", "worker-version.json", "worker-deployment.json"):
            self.assertIn("release/" + name, names)
        self.assertIn("run/ready.json", names)
        # The cache the uploader left in the release folder is not part of the release.
        self.assertTrue((self.release / ".wrangler/cache/pages.json").is_file())
        self.assertFalse([name for name in names if ".wrangler" in name])

    def test_a_run_that_fails_or_is_cut_short_leaves_a_receipt_that_cannot_be_recorded(self):
        refused = {"code": 1, "lines": ["✘ [ERROR] A request to the Cloudflare API failed."]}
        self.use_stand_in(preview=refused)
        self.prepare_with_worker()
        code, receipt, _ = self.run_stage("preview", "failed.json")
        value = tool.read(receipt)
        self.assertEqual((code, value["outcome"], value["exit_code"]), (1, "completed", 1))
        self.assertEqual(value["observed"], {"pages_deployment": None})
        with self.assertRaisesRegex(ValueError, "did not succeed"):
            self.preview(receipt=receipt, ran_at=runner.now())
        # A command that succeeds without the line the stage is recorded with says so at once.
        self.answer(preview={"code": 0, "lines": ["Uploaded, in words this recorder cannot read"]})
        with patch.object(sys, "stderr", io.StringIO()) as errors:
            code, receipt, _ = self.run_stage("preview", "unread.json")
        self.assertEqual((code, tool.read(receipt)["observed"]), (0, {"pages_deployment": None}))
        self.assertIn("this receipt will be refused", errors.getvalue())
        with self.assertRaisesRegex(ValueError, "different Pages deployment"):
            self.preview(receipt=receipt, ran_at=runner.now())
        # A command that cannot start, and one stopped part-way, both leave their receipt.
        with patch.object(runner.subprocess, "Popen", side_effect=FileNotFoundError("node")):
            with patch.object(sys, "stderr", io.StringIO()) as errors:
                code, receipt, _ = self.run_stage("preview", "absent.json")
        value = tool.read(receipt)
        self.assertEqual((code, value["outcome"], value["exit_code"]), (127, "not-started", None))
        self.assertIn("could not be started", errors.getvalue())
        with self.assertRaisesRegex(ValueError, "not recorded as completed"):
            self.preview(receipt=receipt, ran_at=runner.now())
        CutShort.events.clear()
        with patch.object(runner.subprocess, "Popen", CutShort):
            with patch.object(sys, "stderr", io.StringIO()) as errors:
                code, receipt, _ = self.run_stage("preview", "stopped.json")
        value = tool.read(receipt)
        self.assertEqual((code, value["outcome"], value["observed"]), (130, "interrupted", {}))
        self.assertEqual(CutShort.events, ["terminate", "wait", "close"])
        self.assertIn("may or may not have taken effect", errors.getvalue())
        with self.assertRaisesRegex(ValueError, "not recorded as completed"):
            self.preview(receipt=receipt, ran_at=runner.now())
        # A receipt only ever reserved means the recorder itself was stopped.
        reserved = {**value, "outcome": "started"}
        (self.root / "reserved.json").write_text(json.dumps(reserved), "utf-8")
        with self.assertRaisesRegex(ValueError, "not recorded as completed"):
            self.preview(receipt=self.root / "reserved.json", ran_at=runner.now())
        self.assertEqual([call["kind"] for call in self.calls()], ["preview", "preview"])
        # A command that ignores the request to stop is ended all the same.
        CutShort.events.clear()
        with patch.object(runner.subprocess, "Popen", Stubborn):
            with patch.object(sys, "stderr", io.StringIO()):
                code, receipt, _ = self.run_stage("preview", "stubborn.json")
        self.assertEqual((code, tool.read(receipt)["outcome"]), (130, "interrupted"))
        self.assertEqual(CutShort.events, ["terminate", "wait", "kill", "wait", "close"])
        # Any other failure while reading the output is recorded the same way, then raised.
        with patch.object(runner.subprocess, "Popen", Broken):
            with patch.object(sys, "stderr", io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "the pipe broke"):
                    self.run_stage("preview", "broken.json")
        self.assertEqual(tool.read(self.root / "broken.json")["outcome"], "interrupted")
        # When the output can no longer be shown, the command still runs to its end.
        with patch.object(sys, "stdout", Closed()), patch.object(sys, "stderr", io.StringIO()):
            arguments = ["--release", str(self.release), "--stage", "preview"]
            code = runner.main([*arguments, "--receipt", str(self.root / "unseen.json")])
        self.assertEqual((code, tool.read(self.root / "unseen.json")["outcome"]), (0, "completed"))
        # When the receipt cannot be completed, the recorder says how the command ended.
        with patch.object(runner.os, "replace", side_effect=OSError("locked")):
            with patch.object(sys, "stderr", io.StringIO()) as errors:
                with self.assertRaisesRegex(OSError, "locked"):
                    self.run_stage("preview", "unfinished.json")
        self.assertIn('still says "started"', errors.getvalue())
        self.assertIn("completed with exit status 0", errors.getvalue())
        self.assertEqual(tool.read(self.root / "unfinished.json")["outcome"], "started")
        (self.root / "unfinished.json.partial").unlink()
        self.assertEqual(len(self.calls()), 4)
        # Nothing runs on another account, beside a stray configuration, or with code.
        with patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "f" * 32}):
            with self.assertRaisesRegex(ValueError, "different account"):
                self.run_stage("preview", "other-account.json")
        for stray in (self.release / "wrangler.toml", self.root / "wrangler.jsonc"):
            stray.write_text("", "utf-8")
            with self.subTest(stray=stray), self.assertRaisesRegex(ValueError, "pick up"):
                self.run_stage("preview", "stray.json")
            stray.unlink()
        (self.release / "functions").mkdir()
        with self.assertRaisesRegex(ValueError, "published as code"):
            self.run_stage("preview", "functions.json")
        (self.release / "functions").rmdir()
        (self.root / "stand_in_wrangler.py").write_text("raise SystemExit(0)\n", "utf-8")
        with self.assertRaisesRegex(ValueError, "Reviewed Wrangler changed"):
            self.run_stage("preview", "changed-tool.json")
        (self.root / "stand_in_wrangler.py").write_text(STAND_IN_WRANGLER, "utf-8")
        (self.release / "public/index.html").write_bytes(b"changed after preparation")
        with self.assertRaisesRegex(ValueError, "Artifact bytes changed"):
            self.run_stage("preview", "changed-release.json")
        self.assertEqual([call["kind"] for call in self.calls()], ["preview"] * 4)
        for name in ("other-account", "stray", "functions", "changed-tool", "changed-release"):
            self.assertFalse((self.root / (name + ".json")).exists())

    def test_a_command_that_follows_its_gate_within_the_same_second_is_in_order(self):
        self.use_stand_in()
        self.prepare_with_worker()
        noon = datetime(2026, 11, 23, 12, tzinfo=UTC)

        def at(microsecond):
            return patch.object(driver, "clock", return_value=noon.replace(microsecond=microsecond))

        with at(10_000):
            _, receipt, _ = self.run_stage("preview")
        with at(100_000):
            self.preview(receipt=receipt, ran_at="2026-11-23T12:00:00.100000Z")
        # Half a tenth of a second before the preview was reported done: too early, and
        # refused before anything runs.
        with at(50_000), self.assertRaisesRegex(ValueError, "dated later than now"):
            self.run_stage("worker-version", "before.json")
        self.assertFalse((self.root / "before.json").exists())
        # A tenth of a second after it, within the same second: in order, and recorded.
        with at(200_000):
            code, receipt, _ = self.run_stage("worker-version", "after.json")
            self.record_version(receipt=receipt, ran_at="2026-11-23T12:00:00.200000Z")
        recorded = tool.read(self.release / "worker-version.json")
        self.assertEqual(
            (code, recorded["receipt"]["started_at"], recorded["receipt"]["finished_at"]),
            (0, "2026-11-23T12:00:00.200000Z", "2026-11-23T12:00:00.200000Z"),
        )
        self.assertEqual([call["kind"] for call in self.calls()], ["preview", "worker-version"])
        self.assertEqual(self.next_gate(), "Adam's production approval")

    def test_the_recorder_reads_whole_lines_of_output_and_shows_them_safely(self):
        other = "55555555-5555-4555-8555-555555555555"
        self.assertEqual(
            runner.observe("worker-version", upload_transcript(self.VERSION)),
            {"worker_version": self.VERSION},
        )
        # A version named anywhere else in the output is not the version uploaded.
        elsewhere = ["Previous version: " + other, "Worker Version ID: " + self.VERSION]
        self.assertEqual(
            runner.observe("worker-version", elsewhere), {"worker_version": self.VERSION}
        )
        for lines in (
            [],
            ["Worker Version ID: " + self.VERSION, "Worker Version ID: " + other],
            ["Worker Version ID: " + self.VERSION + " (draft)"],
            ["Previous Worker Version ID: " + self.VERSION],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(runner.observe("worker-version", lines), {"worker_version": None})
        self.assertEqual(
            runner.observe("worker-deploy", deploy_transcript(self.EARLIER, self.VERSION)),
            self.observed("worker-deploy"),
        )
        split = deploy_transcript(self.EARLIER, self.VERSION)
        split.insert(10, "│ (12.5%) " + other)
        self.assertEqual(
            runner.observe("worker-deploy", split)["replaced"],
            [{"version": self.EARLIER, "percent": 100}, {"version": other, "percent": 12.5}],
        )
        unfinished = deploy_transcript(self.EARLIER, self.VERSION)[:-1]
        self.assertIsNone(runner.observe("worker-deploy", unfinished)["deployed"])
        complete = "✨ Deployment complete! Take a peek over at https://"
        for lines, found in (
            ([complete + "5ee7654d.maimai-party.pages.dev"], "5ee7654d"),
            ([complete + "5ee7654d.another-project.pages.dev"], None),
            ([complete + "5ee7654d.maimai-party.pages.dev.example"], None),
            (["✨ Deployment alias URL: https://5ee7654d.maimai-party.pages.dev"], None),
        ):
            with self.subTest(lines=lines):
                self.assertEqual(runner.observe("production", lines), {"pages_deployment": found})
        for line, shown in (
            ("⛅️ wrangler@4.135.0 (update available)", None),
            ("Author:      someone@example.com", "Author:      <email>"),
            ("user@sub.my-domain.example", "<email>"),
            ("Authorization: Bearer abc.def-123", "Authorization: <hidden>"),
            ("using bearer abc.def-123 now", "using bearer <hidden> now"),
            ("CLOUDFLARE_API_TOKEN=abc123 and more", "CLOUDFLARE_API_TOKEN=<hidden>"),
            ("X-Auth-Key: abc123", "X-Auth-Key: <hidden>"),
            ("Token Permissions for this run", None),
            ('{"CLOUDFLARE_API_TOKEN": "fictional"}', '{"CLOUDFLARE_API_TOKEN": <hidden>'),
            ("Set-Cookie: session=fictional; Path=/", "Set-Cookie: <hidden>"),
            (
                "PUT https://example.com/a?X-Amz-Signature=abc&part=1",
                "PUT https://example.com/a?X-Amz-Signature=<hidden>",
            ),
            ("Worker Version ID: " + self.VERSION, None),
        ):
            with self.subTest(line=line):
                self.assertEqual(runner.scrub(line), line if shown is None else shown)
        narrow = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")
        runner.show("⛅ ✨ Success! café", narrow)
        narrow.seek(0)
        self.assertEqual(narrow.read(), "? ? Success! café\n")

    def test_redirect_opt_in_is_a_boolean_for_interface_releases_only(self):
        accepted = driver.validate_spec({**self.spec, "allow_redirects_change": True})
        self.assertIs(accepted["allow_redirects_change"], True)
        with self.assertRaisesRegex(ValueError, "JSON booleans"):
            driver.validate_spec({**self.spec, "allow_redirects_change": "yes"})
        catalog = {k: v for k, v in self.spec.items() if k != "base_commit"}
        catalog.update(kind="catalog", run=str(self.root), export_artwork_source=str(self.root))
        with self.assertRaisesRegex(ValueError, "Missing or unknown release inputs"):
            driver.validate_spec({**catalog, "allow_redirects_change": True})

    def test_incomplete_worker_only_driver_spec_stops_before_preparation_or_write(self):
        self.assertEqual(
            driver.validate_spec({**self.spec, "release_mode": "both-hosts"}), self.spec
        )
        with self.assertRaisesRegex(ValueError, "Missing or unknown release inputs"):
            driver.validate_spec({**self.spec, "environment": "production"})
        for mode in ("worker-only", "unknown", None, False):
            path = self.root / "unsupported-spec.json"
            path.write_bytes(tool.encoded({"release_mode": mode}))
            with (
                self.subTest(mode=mode),
                patch.object(tool, "prepare", side_effect=AssertionError("no preparation")),
                patch.object(tool, "save", side_effect=AssertionError("no writes")),
                self.assertRaises(ValueError),
            ):
                driver.prepare(path)
            self.assertFalse(self.release.exists())

    def test_analytics_choice_is_validated_for_both_owner_paths(self):
        for kind in ("interface", "catalog"):
            spec = {**self.spec, "kind": kind}
            if kind == "catalog":
                del spec["base_commit"]
                spec.update(run=str(self.root / "run"), export_artwork_source=str(self.base))
            for options in (
                {"web_analytics_token": "0" * 32},
                {"without_web_analytics": True},
                {},
            ):
                self.assertEqual(driver.validate_spec({**spec, **options}), {**spec, **options})
            for options in (
                {"web_analytics_token": None},
                {"web_analytics_token": "A" * 32},
                {"without_web_analytics": "yes"},
                {"without_web_analytics": True, "web_analytics_token": "0" * 32},
            ):
                with self.subTest(kind=kind, options=options), self.assertRaises(ValueError):
                    driver.validate_spec({**spec, **options})

    def test_driver_binds_analytics_specification_and_page_evidence(self):
        from maimai_intelligence.web_analytics import insert_beacon

        # First enablement must also accept a pre-change base receipt with no key.
        base_receipt = tool.read(self.base / "preparation.json")
        del base_receipt["web_analytics"]
        (self.base / "preparation.json").write_bytes(tool.encoded(base_receipt))
        spec = {**self.spec, "web_analytics_token": "0" * 32}
        tool.save(self.root / "spec.json", spec)

        def prepared(args):
            self.assertEqual(args.web_analytics_token, "0" * 32)
            self.make_release(
                Path(args.release), insert_beacon(b"<body></body>", args.web_analytics_token)
            )
            receipt = tool.read(self.release / "preparation.json")
            receipt["web_analytics"] = tool.analytics_record(
                self.release / "public", tool.files(self.release / "public")
            )
            (self.release / "preparation.json").write_bytes(tool.encoded(receipt))

        with (
            patch.object(tool, "prepare", side_effect=prepared),
            patch.object(sys, "stdout", io.StringIO()),
        ):
            driver.prepare(self.root / "spec.json")
        _, state, _, _ = driver.load(self.release)
        self.assertEqual(state["spec"]["web_analytics_token"], "0" * 32)
        summary = tool.read(self.release / "review-summary.json")
        self.assertEqual(summary["web_analytics"]["tagged_pages"], 1)
        self.assertTrue(summary["web_analytics"]["enabled"])
        receipt = tool.read(self.release / "preparation.json")
        receipt["web_analytics"]["enabled"] = False
        (self.release / "preparation.json").write_bytes(tool.encoded(receipt))
        with self.assertRaisesRegex(ValueError, "Preparation receipt changed"):
            driver.load(self.release)

    def test_driver_requires_record_and_rejects_spec_output_mismatches(self):
        from maimai_intelligence.web_analytics import insert_beacon

        for kind in ("interface", "catalog"):
            for case, output_token, record in (
                ("missing", None, False),
                ("untagged", None, True),
                ("wrong", "1" * 32, True),
            ):
                release = self.root / (kind + case)
                spec = {
                    **self.spec,
                    "kind": kind,
                    "release": str(release),
                    "web_analytics_token": "0" * 32,
                }
                if case == "missing":
                    # Off agrees with the base and output. Only the mandatory-record
                    # check can reject this case; a choice mismatch cannot mask it.
                    del spec["web_analytics_token"]
                if kind == "catalog":
                    del spec["base_commit"]
                    spec.update(run=str(self.root), export_artwork_source=str(self.base))
                path = self.root / (kind + case + ".json")
                tool.save(path, spec)

                def prepared(args, output_token=output_token, record=record):
                    self.make_release(
                        Path(args.release), insert_beacon(b"<body></body>", output_token)
                    )
                    if not record:
                        receipt_path = Path(args.release) / "preparation.json"
                        receipt = tool.read(receipt_path)
                        del receipt["web_analytics"]
                        receipt_path.write_bytes(tool.encoded(receipt))

                with (
                    self.subTest(kind=kind, case=case),
                    patch.object(
                        tool if kind == "interface" else driver.data,
                        "prepare",
                        side_effect=prepared,
                    ),
                    self.assertRaisesRegex(ValueError, "Web Analytics"),
                ):
                    driver.prepare(path)
                self.assertFalse((release / "driver.json").exists())

    def test_driver_holds_kept_pages_to_the_base_release(self):
        """A kept page is excused from the chosen state. The driver has both inventories,
        so a page counts as kept only if it is the base release's page, byte for byte: a
        page this release generated cannot be passed off as kept by its record."""
        from maimai_intelligence.web_analytics import insert_beacon

        tool.save(self.root / "spec.json", {**self.spec, "web_analytics_token": "0" * 32})
        page = "en/songs/fixture/index.html"

        def prepared(args):
            release = Path(args.release)
            self.make_release(release, insert_beacon(b"<body></body>", "0" * 32))
            target = release / "public" / page
            target.parent.mkdir(parents=True)
            target.write_bytes(b"<body></body>")
            rows = tool.inventory(release / "public")
            raw = tool.encoded(rows)
            (release / "inventory.json.gz").write_bytes(gzip.compress(raw, mtime=0))
            receipt = tool.read(release / "preparation.json")
            record = tool.analytics_record(release / "public", rows, regenerated=set(rows) - {page})
            self.assertEqual(record["kept_approved_pages"], [page])
            receipt.update(web_analytics=record, inventory_sha256=tool.sha(raw), files=len(rows))
            (release / "preparation.json").write_bytes(tool.encoded(receipt))

        with (
            patch.object(tool, "prepare", side_effect=prepared),
            self.assertRaisesRegex(ValueError, "calls kept is not the base release's page"),
        ):
            driver.prepare(self.root / "spec.json")
        self.assertFalse((self.release / "driver.json").exists())

    def test_driver_inherits_and_disables_for_both_release_kinds(self):
        from maimai_intelligence.web_analytics import insert_beacon

        tagged_base = self.root / "tagged-base"
        self.make_release(tagged_base, insert_beacon(b"<body></body>", "0" * 32))
        for kind in ("interface", "catalog"):
            for disable in (False, True):
                release = self.root / (kind + str(disable))
                spec = {
                    **self.spec,
                    "kind": kind,
                    "base_release": str(tagged_base),
                    "release": str(release),
                }
                # Inheriting is saying nothing at all: neither key is in the specification.
                if disable:
                    spec["without_web_analytics"] = True
                if kind == "catalog":
                    del spec["base_commit"]
                    spec.update(run=str(self.root), export_artwork_source=str(tagged_base))
                path = self.root / (kind + str(disable) + ".json")
                tool.save(path, spec)

                def prepared(args, disable=disable):
                    self.assertEqual(getattr(args, "without_web_analytics", False), disable)
                    self.assertIsNone(getattr(args, "web_analytics_token", None))
                    self.make_release(
                        Path(args.release),
                        insert_beacon(b"<body></body>", None if disable else "0" * 32),
                    )

                with (
                    self.subTest(kind=kind, disable=disable),
                    patch.object(
                        tool if kind == "interface" else driver.data,
                        "prepare",
                        side_effect=prepared,
                    ),
                    patch.object(sys, "stdout", io.StringIO()),
                ):
                    driver.prepare(path)
                self.assertEqual(
                    tool.read(release / "review-summary.json")["web_analytics"]["enabled"],
                    not disable,
                )

    def test_the_driver_passes_the_redirect_opt_in_to_preparation(self):
        tool.save(self.root / "spec.json", {**self.spec, "allow_redirects_change": True})
        seen = []

        def prepared(args):
            seen.append((args.allow_redirects_change, args.allow_headers_change))
            self.make_release(Path(args.release), b"new")

        with patch.object(tool, "prepare", side_effect=prepared):
            with patch.object(sys, "stdout", io.StringIO()) as output:
                driver.prepare(self.root / "spec.json")
        self.assertEqual(seen, [(True, False)])
        self.assertIn('"redirects_diff": ""', output.getvalue())

    def test_review_summary_shows_the_redirects_diff(self):
        (self.base / "public/_redirects").write_bytes(b"/old /new 301\n")
        release = self.root / "next"
        self.make_release(release, b"new")
        (release / "public/_redirects").write_bytes(b"/index.html / 308\n/old /new 301\n")
        prior, rows = tool.inventory(self.base / "public"), tool.inventory(release / "public")
        summary = driver.summarize(self.base, release, prior, rows)
        self.assertEqual(
            summary["redirects_diff"],
            "--- previous/_redirects\n+++ candidate/_redirects\n@@ -1 +1,2 @@\n"
            "+/index.html / 308\n /old /new 301\n",
        )
        self.assertEqual(summary["headers_diff"], "")

    def test_library_from_another_location_is_refused(self):
        tool.save(self.root / "spec.json", self.spec)
        elsewhere = Path(self.root / "site-packages/maimai_intelligence/public_release.py")
        with patch.object(driver, "loaded_library", return_value=elsewhere):
            with self.assertRaisesRegex(ValueError, "PYTHONPATH"):
                driver.validate_spec(tool.read(self.root / "spec.json"))

    new_default = "fictional"

    def make_release(self, root, html, default="fictional"):
        (root / "public").mkdir(parents=True)
        (root / "planner-input").mkdir()
        (root / "public/index.html").write_bytes(html)
        tool.save(root / "public/manifest.json", {"default": default})
        rows = tool.inventory(root / "public")
        raw = tool.encoded(rows)
        (root / "inventory.json.gz").write_bytes(gzip.compress(raw, mtime=0))
        hosting = json.loads((self.root / "hosting.json").read_text("utf-8"))
        # The fields of the real receipt that anything reads afterwards.
        tool.save(
            root / "preparation.json",
            {
                "schema": "maimai-interface-release-1",
                "web_analytics": tool.analytics_record(root / "public", rows),
                "inventory_sha256": tool.sha(raw),
                "files": len(rows),
                "hosting_check": hosting,
            },
        )

    def prepare(self, kind="interface"):
        spec = dict(self.spec, kind=kind)
        if kind == "catalog":
            del spec["base_commit"]
            run = self.root / "run"
            run.mkdir()
            for name in ("browser", "package", "registry"):
                (run / name).mkdir()
                (run / name / "data.json").write_text("{}")
            for name in ("ready.json", "state.json", "attempt.json"):
                tool.save(run / name, {})
            (run / "public").mkdir()
            (run / "public/omit.txt").write_text("not another public copy")
            # An uploader cache in the run, with a name no published file may have.
            (run / ".wrangler/tmp").mkdir(parents=True)
            (run / ".wrangler/tmp/bundle%1.js").write_text("left by the uploader")
            spec.update(run=str(run), export_artwork_source=str(self.base / "public"))
        tool.save(self.root / "spec.json", spec)
        selected = tool if kind == "interface" else driver.data
        with patch.object(
            selected,
            "prepare",
            side_effect=lambda args: self.make_release(
                Path(args.release), b"new", self.new_default
            ),
        ) as prepare:
            with patch.object(sys, "stdout", io.StringIO()):
                driver.prepare(self.root / "spec.json")
            prepare.assert_called_once()
        return tool.read(self.release / "driver.json")

    def checks(self, name, **extra):
        path = self.root / name
        sha = driver.digest(self.release / "public/manifest.json")
        value = {
            "passed": True,
            "checks": {"browser": "checked"},
            "manifest_sha256": sha,
            "live_manifest_sha256": sha,
            **extra,
        }
        path.write_text(json.dumps(value), "utf-8")
        return path

    def record_pages_stage(self, stage, identifier, ran_at, changes):
        values = {
            "deployment_id": identifier,
            "checks_path": self.checks(stage + "-checks.json"),
            "ran_at": ran_at,
            "released_by": "owner",
        }
        # A release with a worker section records every command with its receipt.
        if "worker" in self.spec and "receipt" not in changes:
            values["receipt"] = self.receipt(stage)
        driver.record(self.release, stage, **{**values, **changes})

    def preview(self, **changes):
        self.record_pages_stage("preview", self.pre_id, "2026-11-23T01:00:00Z", changes)

    def approve(self, **extra):
        state = tool.read(self.release / "driver.json")
        path = self.root / "approval.json"
        tool.save(
            path,
            {
                "approved_by": "Adam",
                "approved": True,
                "evidence": "fictional test approval",
                "approved_at": "2026-11-23T02:00:00Z",
                "preparation_sha256": state["preparation_sha256"],
                "preview_deployment": self.pre_id,
                **extra,
            },
        )
        with patch.object(sys, "stdout", io.StringIO()):
            driver.command(self.release, "production", path)

    def production(self, **changes):
        self.record_pages_stage("production", self.prod_id, "2026-11-23T03:00:00Z", changes)

    def test_complete_catalog_flow_and_real_small_archive(self):
        self.prepare("catalog")
        self.assertEqual(driver.status(self.release)["next_gate"], "preview upload and checks")
        with patch.object(driver.subprocess, "run", side_effect=AssertionError("no execution")):
            with patch.object(sys, "stdout", io.StringIO()) as output:
                driver.command(self.release, "preview")
                self.assertIn("'review-test'", output.getvalue())
                self.assertIn("'--commit-hash' '" + "a" * 40, output.getvalue())
            self.preview()
            self.assertEqual(driver.status(self.release)["next_gate"], "Adam's production approval")
            self.approve()
            self.assertEqual(
                driver.status(self.release)["next_gate"], "production upload and checks"
            )
            self.production()
        self.assertEqual(driver.status(self.release)["next_gate"], "retain")
        with patch.object(sys, "stdout", io.StringIO()):
            driver.retain(self.release, self.root / "archive.zip", self.root)
        self.assertIn("update production record", driver.status(self.release)["next_gate"])
        import zipfile

        with zipfile.ZipFile(self.root / "archive.zip") as archive:
            self.assertIn("run/browser/data.json", archive.namelist())
            self.assertIn("run/ready.json", archive.namelist())
            self.assertNotIn("run/public/omit.txt", archive.namelist())
            # Neither the run's public copy nor its uploader cache is archived or blocks it.
            self.assertFalse([name for name in archive.namelist() if ".wrangler" in name])

    def test_no_production_before_preview_and_approval(self):
        self.prepare()
        with self.assertRaises((ValueError, FileNotFoundError)):
            driver.command(self.release, "production")
        self.preview()
        with self.assertRaisesRegex(ValueError, "approval"):
            driver.command(self.release, "production")
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.production()
        with self.assertRaisesRegex(ValueError, "Approval must name"):
            self.approve(preview_deployment=self.prod_id)

    def test_failed_checks_and_changed_artifact_block(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "did not pass"):
            driver.record(
                self.release,
                "preview",
                self.pre_id,
                self.checks("bad.json", passed=False),
                "2026-11-23T01:00:00Z",
                "owner",
            )
        self.assertFalse((self.release / "preview-upload.json").exists())
        (self.release / "public/index.html").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Artifact bytes changed"):
            driver.command(self.release, "preview")

    def test_uploader_drift_duplicate_record_and_archive_guard(self):
        self.prepare()
        self.wrangler.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Wrangler changed"):
            driver.command(self.release, "preview")
        self.wrangler.write_bytes(b"never executed")
        self.preview()
        with self.assertRaises(FileExistsError):
            driver.record(
                self.release,
                "preview",
                self.pre_id,
                self.root / "preview-checks.json",
                "2026-11-23T01:00:00Z",
                "owner",
            )
        self.approve()
        self.production()
        with self.assertRaisesRegex(ValueError, "outside retained inputs"):
            driver.retain(self.release, self.release / "bad.zip", self.root)

    def test_inputs_refuse_main_unknown_fields_and_narrow_optins(self):
        for fields in (
            {"preview_branch": "main"},
            {"unexpected": True},
            {"allow_invitation_change": "yes"},
            {"expected_commit": "a" * 7},
        ):
            with self.assertRaises(ValueError):
                driver.validate_spec({**self.spec, **fields})

    def test_summary_rejects_loss_and_immutable_changes(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "disappear"):
            driver.summarize(self.base, self.release, {"lost": {}}, {})
        with self.assertRaisesRegex(ValueError, "Immutable"):
            driver.summarize(
                self.base,
                self.release,
                {"browser/x.js": {"sha256": "old"}},
                {"browser/x.js": {"sha256": "new"}},
            )


class WorkerOnlyPreparation(unittest.TestCase):
    def setUp(self):
        from maimai_intelligence import public_release
        from scripts import prepare_data_release as data
        from tests.test_owner_web_analytics import production_fixture
        from tests.test_staging_site import REPO, committed

        self.enterContext(fixture_files())
        # Resolved, because the tools resolve what they are given: where the temporary
        # folder has a short (8.3) name, records would otherwise hold another spelling
        # of the same folder than a subprocess started on it computes.
        self.root = (
            getattr(self, "_fixture_root", None)
            or Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        restored = getattr(self, "_prepared_fixture", False)
        self.base = self.root / "base" if restored else production_fixture(self.root)
        self.worker = {
            "name": "maimai-party-site",
            "account_id": "0" * 31 + "1",
            "zone_id": "2" * 32,
            "base_version": Acceptance.WORKER_VERSION,
        }
        self.enterContext(patch.object(tool, "SOURCE", REPO))
        self.enterContext(patch.object(tool, "git", committed))
        self.enterContext(patch.object(tool, "bind_source"))
        self.enterContext(
            patch.object(tool, "live_manifest", side_effect=AssertionError("no network"))
        )
        self.enterContext(patch.object(tool, "FREE_RESERVE", 0))
        self.enterContext(patch.object(data, "FREE_RESERVE", 0))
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
        self.enterContext(
            patch(
                "maimai_intelligence.source_identity.source_implementation_hash",
                return_value="fixture",
            )
        )
        self.enterContext(patch.object(sys, "stdout", io.StringIO()))
        if restored:
            self.acceptance = self.root / "transition.json"
            self.hosting = self.root / "hosting.json"
        else:
            self.bind_base()
            self.write_acceptance()
            self.write_hosting()

    def replace(self, path, value):
        path.write_bytes(tool.encoded(value))

    def bind_base(self, *, refresh_inventory=False, **changes):
        from tests.test_staging_site import record_inventory

        if refresh_inventory:
            record_inventory(self.base)
        raw = gzip.decompress((self.base / "inventory.json.gz").read_bytes())
        rows = json.loads(raw)
        digest = tool.sha(raw)
        analytics = (
            tool.analytics_record(self.base / "public", rows)
            if refresh_inventory
            else tool.read(self.base / "preparation.json")["web_analytics"]
        )
        self.replace(
            self.base / "preparation.json",
            {
                "schema": "maimai-interface-release-1",
                "files": len(rows),
                "inventory_sha256": digest,
                "web_analytics": analytics,
                **({"worker": self.worker} if changes.get("release_mode") == "worker-only" else {}),
                **changes,
            },
        )
        prepared = driver.digest(self.base / "preparation.json")
        self.replace(
            self.base / "driver.json",
            {
                "schema": driver.WORKER_ONLY_SCHEMA
                if changes.get("release_mode") == "worker-only"
                else driver.SCHEMA,
                "spec": {
                    "worker": self.worker,
                    **(
                        {"release_mode": "worker-only", "environment": "production"}
                        if changes.get("release_mode") == "worker-only"
                        else {}
                    ),
                },
                "preparation_sha256": prepared,
                "inventory_sha256": digest,
            },
        )
        self.replace(
            self.base / "worker-deployment.json",
            {
                "schema": "maimai-worker-deployment-2"
                if changes.get("release_mode") == "worker-only"
                else "maimai-worker-deployment-1",
                **(
                    {"environment": "production"}
                    if changes.get("release_mode") == "worker-only"
                    else {}
                ),
                "worker": self.worker["name"],
                "version_id": self.worker["base_version"],
                "preparation_sha256": prepared,
                "receipt": {
                    "schema": driver.WORKER_ONLY_RECEIPT_SCHEMA
                    if changes.get("release_mode") == "worker-only"
                    else driver.RECEIPT_SCHEMA,
                    "stage": "worker-deploy",
                    "outcome": "completed",
                    "exit_code": 0,
                    **(
                        {
                            "preparation_observed": {"environment": "production"},
                            "worker_observed": {"environment": "production"},
                        }
                        if changes.get("release_mode") == "worker-only"
                        else {}
                    ),
                    "observed": {
                        "deployed": {
                            "worker": self.worker["name"],
                            "version": self.worker["base_version"],
                        }
                    },
                    "account_id": self.worker["account_id"],
                    "bound": {
                        "driver.json": driver.digest(self.base / "driver.json"),
                        "preparation_sha256": prepared,
                        "inventory_sha256": digest,
                    },
                },
            },
        )

    def write_acceptance(self):
        self.acceptance = self.root / "transition.json"
        self.replace(
            self.acceptance,
            {
                "schema": site_worker.TRANSITION_SCHEMA,
                "environment": "production",
                "account_id": self.worker["account_id"],
                "worker": self.worker["name"],
                "approved_by": "Adam",
                "approved_at": (tool.now() - timedelta(days=1)).isoformat(),
                "approval_source": "Fictional approval for offline tests only",
                "final_both_hosts_driver_sha256": driver.digest(self.base / "driver.json"),
                "final_both_hosts_inventory_sha256": tool.read(self.base / "preparation.json")[
                    "inventory_sha256"
                ],
                "final_both_hosts_worker_version": self.worker["base_version"],
                "rollback_uses_worker_versions": True,
                "effective_zone_plan": "Free Website",
            },
        )

    def write_hosting(self):
        from tests.test_site_worker import worker_only_check

        self.hosting = self.root / "hosting.json"
        self.replace(
            self.hosting,
            {
                **worker_only_check(tool.now(), self.worker["base_version"]),
                "live_manifest_sha256": driver.digest(self.base / "public/manifest.json"),
            },
        )

    def arguments(self, name="candidate", **changes):
        from tests.test_owner_web_analytics import OwnerWebAnalytics

        return OwnerWebAnalytics.arguments(
            self,
            name,
            **{
                "release_mode": "worker-only",
                "environment": "production",
                "base_deployment": None,
                "worker": self.worker,
                "transition_acceptance": self.acceptance,
                "hosting_check": self.hosting,
                **changes,
            },
        )

    def pipeline(self):
        from maimai_intelligence.publication_capacity import read_capacity_review
        from tests.test_owner_web_analytics import OwnerWebAnalytics
        from tests.test_publication_capacity import capacity_fixture

        run = OwnerWebAnalytics.pipeline(self, preserve=True)
        path, _ = capacity_fixture(run / "capacity", worker=True)
        value = tool.read(path)
        value.update(account_id=self.worker["account_id"], worker=self.worker["name"])
        self.replace(path, value)
        ready = tool.read(run / "ready.json")
        ready["release"]["capacity"] = read_capacity_review(path, driver.digest(path)).receipt()
        self.replace(run / "ready.json", ready)
        return run

    def test_interface_and_catalog_prepare_the_same_public_bytes_in_both_modes(self):
        from scripts import prepare_data_release as data

        # These fixture directories are owned by the test; redirect rejection has
        # separate coverage. Keep the four real assemblies and byte comparisons.
        self.enterContext(fixture_files(bypass_paths=True))
        self.assertEqual(tool.DEFAULT_FILES, 20_000)
        self.assertEqual(tool.WORKER_CONFIGURATION_FILES, 2)
        self.enterContext(patch.object(tool, "DEFAULT_FILES", 10))
        self.enterContext(patch.object(tool, "WORKER_CONFIGURATION_FILES", 1))
        extra = self.base / "public" / "retained"
        extra.mkdir()
        for number in range(12):
            (extra / f"{number}.txt").write_bytes(b"retained")
        self.bind_base(refresh_inventory=True)
        self.write_acceptance()
        run = self.pipeline()
        for kind, module, more in (
            ("interface", tool, {}),
            ("catalog", data, {"run": run, "export_artwork_source": self.base / "public"}),
        ):
            worker_args = self.arguments(kind + "-worker", **more)
            if kind == "catalog":
                self.bind_base(
                    schema="maimai-interface-release-2",
                    release_mode="worker-only",
                    environment="production",
                    transition_acceptance_sha256=driver.digest(self.acceptance),
                )
            with patch.object(sys, "stdout", io.StringIO()) as printed:
                module.prepare(worker_args)
            summary = json.loads(printed.getvalue())
            self.assertEqual(summary["release_mode"], "worker-only")
            self.assertIn("Adam's approval before production", summary["remaining_gates"])
            worker_receipt = tool.read(worker_args.release / "preparation.json")
            if kind == "catalog":
                self.bind_base()
            pages_check = {
                "schema": "maimai-hosting-check-2",
                "observed_at": tool.now().isoformat(),
                "project": "maimai-party",
                "source": "direct-upload",
                "zone_plan": "Pro Website",
                "pages_wrangler_major_version": "4",
                "production_deployment": "fictional",
                "live_manifest_sha256": driver.digest(self.base / "public/manifest.json"),
            }
            path = self.root / (kind + "-pages.json")
            self.replace(path, pages_check)
            pages_args = self.arguments(
                kind + "-pages",
                release_mode="both-hosts",
                base_deployment="fictional",
                transition_acceptance=None,
                hosting_check=path,
                **more,
            )
            module.prepare(pages_args)
            self.assertEqual(
                tool.inventory(worker_args.release / "public"),
                tool.inventory(pages_args.release / "public"),
            )
            pages_receipt = tool.read(pages_args.release / "preparation.json")
            before = tool.inventory(self.base / "public")
            after = tool.inventory(worker_args.release / "public")
            self.assertLessEqual(before.keys(), after.keys())
            for name in before:
                if name.startswith(tool.IMMUTABLE):
                    self.assertEqual(before[name], after[name], name)
            self.assertTrue(pages_receipt["schema"].endswith("-1"))
            self.assertNotIn("release_mode", pages_receipt)
            self.assertTrue(worker_receipt["schema"].endswith("-2"))
            self.assertNotIn("base_deployment", worker_receipt)
            self.assertEqual(worker_receipt["base_version"], self.worker["base_version"])
            self.assertEqual(
                worker_receipt["transition_acceptance_sha256"], driver.digest(self.acceptance)
            )
            self.assertEqual(worker_receipt["web_analytics"], pages_receipt["web_analytics"])
            self.assertEqual(
                "Worker version upload and checks", worker_receipt["remaining_gates"][0]
            )

    def test_first_worker_only_catalog_is_refused_by_direct_assembler(self):
        from scripts import prepare_data_release as data

        args = self.arguments("catalog-transition", run=self.root / "run")
        with self.assertRaisesRegex(ValueError, "interface transition before a catalog release"):
            data.prepare(args)
        self.assertFalse(args.release.exists())

    def test_production_base_requires_explicit_kind_before_inventory(self):
        from scripts import site_worker

        for arguments in ({}, {"kind": None}, {"kind": "unknown"}, {"kind": "catalog"}):
            with (
                self.subTest(arguments=arguments),
                patch.object(site_worker, "bound_inventory") as inventory,
                self.assertRaisesRegex(ValueError, "requires kind|interface transition"),
            ):
                site_worker.worker_base(self.base, self.worker, **arguments)
            inventory.assert_not_called()
        with patch.object(site_worker, "bound_inventory", return_value={}) as inventory:
            site_worker.worker_base(self.base, self.worker, kind="interface")
            inventory.assert_called_once()

    def test_preparation_requires_every_worker_gate_before_writing(self):
        from scripts import prepare_data_release as data

        for module in (tool, data):
            for changes, message in (
                ({"observed_manifest": None}, "requires observed_manifest"),
                ({"transition_acceptance": None}, "requires transition_acceptance"),
                ({"base_deployment": "fictional"}, "rejects Pages inputs"),
                ({"preview_branch": "preview"}, "rejects Pages inputs"),
                ({"worker": None}, "input takes name"),
                ({"environment": "staging-rehearsal"}, "Only production"),
                (
                    {"release_mode": "both-hosts", "base_deployment": None},
                    "both-hosts requires base_deployment",
                ),
                ({"release_mode": None}, "Only production"),
            ):
                args = self.arguments(run=self.root, **changes)
                with (
                    self.subTest(module=module.__name__, changes=changes),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    module.prepare(args)
                self.assertFalse(args.release.exists())
        for file in (
            "worker-deployment.json",
            "driver.json",
            "preparation.json",
            "inventory.json.gz",
        ):
            path = self.base / file
            raw = path.read_bytes()
            path.unlink()
            try:
                for module in (tool, data):
                    message = "Expected a regular file"
                    if file == "inventory.json.gz":
                        message = (
                            "interface transition before a catalog release"
                            if module is data
                            else "has no inventory"
                        )
                    with (
                        self.subTest(missing=file, module=module.__name__),
                        self.assertRaisesRegex(ValueError, message),
                    ):
                        module.prepare(self.arguments(run=self.root))
                    self.assertFalse((self.root / "candidate").exists())
            finally:
                path.write_bytes(raw)

    def test_base_and_acceptance_bindings_and_chaining(self):
        for file, change, message in (
            ("preparation.json", lambda v: v.update(files=99999), "hash and count"),
            (
                "preparation.json",
                lambda v: v.update(schema="maimai-staging-site-1"),
                "staging site cannot",
            ),
            (
                "preparation.json",
                lambda v: v.update(environment="staging-rehearsal"),
                "Only production",
            ),
            ("driver.json", lambda v: v.update(inventory_sha256="e" * 64), "hash and count"),
            (
                "worker-deployment.json",
                lambda v: v.update(schema="unknown"),
                "deployment, account, version",
            ),
            (
                "worker-deployment.json",
                lambda v: v.update(worker="maimai-party-site-staging"),
                "deployment, account, version",
            ),
            (
                "worker-deployment.json",
                lambda v: v.update(version_id="0" * 36),
                "deployment, account, version",
            ),
            (
                "worker-deployment.json",
                lambda v: v["receipt"].update(account_id="a" * 32),
                "deployment, account, version",
            ),
            (
                "worker-deployment.json",
                lambda v: v["receipt"]["bound"].update(inventory_sha256="e" * 64),
                "hash and count",
            ),
            (
                "worker-deployment.json",
                lambda v: v["receipt"]["bound"].update(preparation_sha256="e" * 64),
                "deployment, account, version",
            ),
        ):
            path = self.base / file
            snapshots = {p: p.read_bytes() for p in self.base.glob("*.json")}
            value = tool.read(path)
            change(value)
            self.replace(path, value)
            if file != "worker-deployment.json":
                rebind_base(self.base)
            try:
                with (
                    self.subTest(file=file, message=message),
                    self.assertRaisesRegex(ValueError, message),
                ):
                    tool.preparation_hosting(self.arguments(), self.base, kind="interface")
            finally:
                for saved, raw in snapshots.items():
                    saved.write_bytes(raw)
        original = tool.read(self.acceptance)
        for field in site_worker.TRANSITION_FIELDS:
            value = dict(original)
            del value[field]
            self.replace(self.acceptance, value)
            with (
                self.subTest(missing=field),
                self.assertRaisesRegex(ValueError, "Invalid Worker-only transition"),
            ):
                tool.preparation_hosting(self.arguments(), self.base, kind="interface")
        for changes in (
            {"extra": True},
            {"approved_by": "someone else"},
            {"approval_source": " "},
            {"approved_at": tool.now().replace(tzinfo=None).isoformat()},
            {"approved_at": (tool.now() + timedelta(days=1)).isoformat()},
            {"account_id": "b" * 32},
            {"worker": "maimai-party-site-staging"},
            {"rollback_uses_worker_versions": False},
            {"effective_zone_plan": "Pro Website"},
            {"final_both_hosts_driver_sha256": "e" * 64},
            {"final_both_hosts_inventory_sha256": "e" * 64},
            {"final_both_hosts_worker_version": "55555555-5555-4555-8555-555555555555"},
        ):
            self.replace(self.acceptance, {**original, **changes})
            message = (
                "timezone"
                if "approved_at" in changes and "+" not in changes["approved_at"]
                else "future"
                if "approved_at" in changes
                else "does not name the final"
                if next(iter(changes)).startswith("final_both_hosts_")
                else "Invalid Worker-only transition"
            )
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                tool.preparation_hosting(self.arguments(), self.base, kind="interface")
        self.replace(self.acceptance, original)
        digest = driver.digest(self.acceptance)
        self.bind_base(
            schema="maimai-interface-release-2",
            release_mode="worker-only",
            transition_acceptance_sha256=digest,
        )
        with self.assertRaisesRegex(ValueError, "explicitly record"):
            tool.preparation_hosting(self.arguments(), self.base, kind="interface")
        for schema in ("maimai-interface-release-2", "maimai-data-release-2"):
            self.bind_base(
                schema=schema,
                release_mode="worker-only",
                environment="production",
                transition_acceptance_sha256=digest,
            )
            self.assertEqual(
                tool.preparation_hosting(self.arguments(), self.base, kind="interface")[1][
                    "transition_acceptance_sha256"
                ],
                digest,
            )
        self.bind_base(
            schema="maimai-interface-release-2",
            release_mode="worker-only",
            environment="production",
            transition_acceptance_sha256="f" * 64,
        )
        with self.assertRaisesRegex(ValueError, "another transition"):
            tool.preparation_hosting(self.arguments(), self.base, kind="interface")

    def test_receipt_identity_staging_and_redirect_refusals(self):
        import stat
        from types import SimpleNamespace

        deployed_path = self.base / "worker-deployment.json"
        original = tool.read(deployed_path)
        for observed in (
            None,
            {},
            {"deployed": {"worker": self.worker["name"], "version": "wrong"}},
            {"deployed": {"worker": "other", "version": self.worker["base_version"]}},
        ):
            changed = copy.deepcopy(original)
            changed["receipt"]["observed"] = observed
            self.replace(deployed_path, changed)
            with (
                self.subTest(observed=observed),
                self.assertRaisesRegex(ValueError, "deployment, account, version"),
            ):
                site_worker.worker_base(self.base, self.worker, kind="interface")
        self.replace(deployed_path, original)
        marker = self.base / "planner-input" / tool.STAGING_BROWSER_RECEIPT
        marker.parent.mkdir(exist_ok=True)
        marker.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "staging site cannot"):
            tool.preparation_hosting(self.arguments(), self.base, kind="interface")
        marker.unlink()
        inventory = self.base / "inventory.json.gz"
        original_lstat = Path.lstat
        with (
            patch.object(
                Path,
                "lstat",
                autospec=True,
                side_effect=lambda path: (
                    SimpleNamespace(st_mode=stat.S_IFLNK)
                    if path == inventory
                    else original_lstat(path)
                ),
            ),
            self.assertRaisesRegex(ValueError, "Filesystem redirects"),
        ):
            site_worker.worker_base(self.base, self.worker, kind="interface")
        for field, value in (("name", "other"), ("account_id", "e" * 32), ("zone_id", "f" * 32)):
            self.bind_base(
                schema="maimai-interface-release-2",
                release_mode="worker-only",
                environment="production",
                worker={**self.worker, field: value},
            )
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(ValueError, "another Worker, account or zone"),
            ):
                site_worker.worker_base(self.base, self.worker, kind="interface")
        self.bind_base()
        state = tool.read(self.base / "driver.json")
        state["spec"]["release_mode"] = "worker-only"
        self.replace(self.base / "driver.json", state)
        rebind_base(self.base)
        with self.assertRaisesRegex(ValueError, "modes disagree"):
            site_worker.worker_base(self.base, self.worker, kind="interface")

    def test_cli_worker_file_summary_and_manifest_requirement(self):
        from scripts import prepare_data_release as data

        target = self.root / "target.json"
        self.replace(target, self.worker)
        for module in (tool, data):
            for flag in ("--worker", "--transition-acceptance"):
                with (
                    patch.object(
                        sys,
                        "argv",
                        [
                            "prepare",
                            "--source",
                            str(Path.cwd()),
                            "--export-artwork-source",
                            str(self.base / "public"),
                            "--base-release",
                            str(self.base),
                            "--release",
                            str(self.root / "cli"),
                            "--expected-commit",
                            "a" * 40,
                            "--hosting-check",
                            str(self.hosting),
                            "--base-deployment",
                            "fictional",
                            flag,
                            str(target),
                        ]
                        + (
                            ["--run", str(self.root)]
                            if module is data
                            else ["--base-commit", "b" * 40]
                        ),
                    ),
                    patch.object(sys, "stderr", io.StringIO()) as errors,
                    self.assertRaisesRegex(SystemExit, "2"),
                ):
                    module.main()
                self.assertIn("require --release-mode worker-only", errors.getvalue())
        args = self.arguments(worker=target)
        with (
            patch.object(tool, "DEFAULT_FILES", 1),
            patch.object(sys, "stdout", io.StringIO()) as printed,
        ):
            tool.prepare(args)
        summary = json.loads(printed.getvalue())
        self.assertEqual(summary["release_mode"], "worker-only")
        self.assertIn("Adam's approval before production", summary["remaining_gates"])
        with self.assertRaisesRegex(ValueError, "no network fallback"):
            tool.observed_manifest(
                argparse.Namespace(observed_manifest=None), {"schema": "maimai-hosting-check-3"}
            )
        # Exercise the actual CLI parser's --worker TARGET.json conversion.
        with (
            patch.object(
                sys,
                "argv",
                [
                    "prepare",
                    "--source",
                    str(Path.cwd()),
                    "--release-date",
                    "2026-12-04",
                    "--release-mode",
                    "worker-only",
                    "--worker",
                    str(target),
                    "--transition-acceptance",
                    str(self.acceptance),
                    "--base-release",
                    str(self.base),
                    "--release",
                    str(self.root / "parsed"),
                    "--expected-commit",
                    "a" * 40,
                    "--base-commit",
                    "b" * 40,
                    "--hosting-check",
                    str(self.hosting),
                    "--observed-manifest",
                    str(self.base / "public/manifest.json"),
                ],
            ),
            patch.object(tool, "DEFAULT_FILES", 1),
        ):
            tool.main()
        self.assertEqual(tool.read(self.root / "parsed/preparation.json")["worker"], self.worker)

    def test_exact_free_boundary_uses_only_recorded_inventory(self):
        self.assertEqual((tool.DEFAULT_FILES, tool.WORKER_CONFIGURATION_FILES), (20_000, 2))
        for count in (20_002, 20_003):
            raw, digest, compressed = fixture_inventory(count)
            (self.base / "inventory.json.gz").write_bytes(compressed)
            for name in ("preparation.json", "driver.json", "worker-deployment.json"):
                value = tool.read(self.base / name)
                if name == "preparation.json":
                    value.update(files=count, inventory_sha256=digest)
                elif name == "driver.json":
                    value["inventory_sha256"] = digest
                else:
                    value["receipt"]["bound"]["inventory_sha256"] = digest
                self.replace(self.base / name, value)
            rebind_base(self.base)
            self.write_acceptance()
            # Reaching baseline proves the >20,002 gate passed without writing public files.
            with (
                patch.object(tool, "baseline", side_effect=ValueError("reached baseline")),
                self.assertRaisesRegex(
                    ValueError,
                    "does not demonstrate capacity" if count == 20_002 else "reached baseline",
                ),
            ):
                tool.prepare(self.arguments())

    def test_data_capacity_shapes_and_redirects(self):
        import stat
        from types import SimpleNamespace

        from scripts import prepare_data_release as data

        self.bind_base(
            schema="maimai-interface-release-2",
            release_mode="worker-only",
            environment="production",
            transition_acceptance_sha256=driver.digest(self.acceptance),
        )
        run = self.pipeline()
        # This base is unchanged throughout; validate it once before downstream refusals.
        self.enterContext(patch.object(tool, "baseline", return_value=tool.baseline(self.base)))
        path = run / "ready.json"
        ready = tool.read(path)
        for field in ("release", "capacity"):
            for value in (None, [], "bad"):
                changed = copy.deepcopy(ready)
                if field == "release":
                    changed[field] = value
                else:
                    changed["release"][field] = value
                self.replace(path, changed)
                with (
                    self.subTest(field=field, value=value),
                    self.assertRaisesRegex(ValueError, "Candidate " + field + " must be an object"),
                ):
                    data.prepare(self.arguments(run=run))
        self.replace(path, ready)
        review = run / "capacity/review.json"
        targets = [
            review,
            *(review.parent / row["path"] for row in tool.read(review)["evidence"].values()),
        ]
        original_lstat = Path.lstat
        for index, target in enumerate(targets):
            # Preparation resolves the run folder, so on a machine whose temporary
            # folder has a short (8.3) name the same file arrives under another
            # spelling: compare the files, not the spellings.
            real = os.path.realpath(target)
            with (
                self.subTest(target=target.name),
                patch.object(
                    Path,
                    "lstat",
                    autospec=True,
                    side_effect=lambda path, wanted=real: (
                        SimpleNamespace(st_mode=stat.S_IFLNK)
                        if os.path.realpath(path) == wanted
                        else original_lstat(path)
                    ),
                ),
                self.assertRaisesRegex(ValueError, "Filesystem redirects"),
            ):
                data.prepare(
                    self.arguments(
                        f"redirect-{index}", run=run, export_artwork_source=self.base / "public"
                    )
                )

    def test_data_capacity_and_manifest_gates_and_analytics_choices(self):
        from scripts import prepare_data_release as data

        self.bind_base(
            schema="maimai-interface-release-2",
            release_mode="worker-only",
            environment="production",
            transition_acceptance_sha256=driver.digest(self.acceptance),
        )
        run = self.pipeline()
        # This base is unchanged throughout; validate it once before downstream refusals.
        self.enterContext(patch.object(tool, "baseline", return_value=tool.baseline(self.base)))
        ready_path = run / "ready.json"
        ready = tool.read(ready_path)
        for capacity in (
            {},
            {"profile": "pages-paid-100000"},
            {**ready["release"]["capacity"], "account_id": "e" * 32},
            {**ready["release"]["capacity"], "worker": "maimai-party-site-staging"},
            {**ready["release"]["capacity"], "review_sha256": "e" * 64},
        ):
            changed = copy.deepcopy(ready)
            changed["release"]["capacity"] = capacity
            self.replace(ready_path, changed)
            message = (
                "requires workers-paid"
                if capacity.get("profile") != "workers-paid-100000"
                else "Capacity review hash or size mismatch"
                if capacity.get("review_sha256") == "e" * 64
                else "Candidate capacity review differs"
            )
            with self.subTest(capacity=capacity), self.assertRaisesRegex(ValueError, message):
                data.prepare(self.arguments(run=run, export_artwork_source=self.base / "public"))
            self.assertFalse((self.root / "candidate").exists())
        self.replace(ready_path, ready)
        wrong_manifest = self.root / "wrong-manifest.json"
        review_path = run / "capacity/review.json"
        original_review = review_path.read_bytes()
        review_path.unlink()
        with self.assertRaisesRegex(ValueError, "Expected a regular file"):
            data.prepare(self.arguments(run=run))
        review_path.write_bytes(original_review)
        from maimai_intelligence.publication_capacity import read_capacity_review

        for changes in ({"account_id": "e" * 32}, {"worker": "maimai-party-site-staging"}):
            self.replace(review_path, {**tool.read(review_path), **changes})
            wrong_ready = copy.deepcopy(ready)
            wrong_ready["release"]["capacity"] = read_capacity_review(
                review_path, driver.digest(review_path)
            ).receipt()
            self.replace(ready_path, wrong_ready)
            with self.assertRaisesRegex(ValueError, "another account or Worker"):
                data.prepare(self.arguments(run=run))
            review_path.write_bytes(original_review)
        self.replace(ready_path, ready)
        wrong_manifest.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "live_manifest_sha256"):
            data.prepare(self.arguments(run=run, observed_manifest=wrong_manifest))
        self.replace(
            self.hosting,
            {**tool.read(self.hosting), "live_manifest_sha256": driver.digest(wrong_manifest)},
        )
        with self.assertRaisesRegex(ValueError, "live site is not"):
            data.prepare(self.arguments(run=run, observed_manifest=wrong_manifest))
        self.write_hosting()
        with self.assertRaisesRegex(ValueError, "does not demonstrate capacity"):
            tool.prepare(self.arguments())
        for name, options, token in (
            ("inherit", {}, "0" * 32),
            ("rotate", {"web_analytics_token": "1" * 32}, "1" * 32),
            ("disable", {"without_web_analytics": True}, None),
        ):
            args = self.arguments(
                name, run=run, export_artwork_source=self.base / "public", **options
            )
            data.prepare(args)
            receipt = tool.read(args.release / "preparation.json")
            self.assertEqual(
                receipt["web_analytics"]["token_sha256"],
                tool.sha(token.encode()) if token else None,
            )

    def test_size_count_and_publishability_guards_apply_in_both_modes(self):
        from scripts import prepare_data_release as data

        self.enterContext(fixture_files(bypass_paths=True))
        run = self.pipeline()
        context = tool.preparation_hosting(self.arguments(), self.base, kind="interface")
        # Capacity is separately tested with a real >20,002-file base. Isolate the
        # unchanged final assembly guards here, keeping these failure fixtures small.
        context[1]["files"] = 20_003
        for mode in ("both-hosts", "worker-only"):
            for module in (tool, data):
                self.assertEqual(module.PAID_FILES, 100_000)
                self.assertEqual(module.MAX_FILE, 25 * 1024**2)
                for field, value, message in (
                    ("PAID_FILES", 1, "file limit"),
                    ("MAX_FILE", 1, "Per-file"),
                ):
                    args = self.arguments(
                        f"guard-{mode}-{module.__name__}-{field}",
                        release_mode=mode,
                        run=run,
                        export_artwork_source=self.base / "public",
                    )
                    with (
                        patch.object(
                            tool,
                            "preparation_hosting",
                            return_value=(
                                context[0],
                                context[1] if mode == "worker-only" else None,
                            ),
                        ),
                        patch.object(module, field, value),
                        self.assertRaisesRegex(ValueError, message),
                    ):
                        module.prepare(args)
                    self.assertFalse((args.release / "preparation.json").exists())
        hidden = self.base / "public/.hidden"
        hidden.write_bytes(b"not publishable")
        self.bind_base(refresh_inventory=True)
        self.write_acceptance()
        for mode in ("both-hosts", "worker-only"):
            for module in (tool, data):
                args = self.arguments(
                    f"hidden-{mode}-{module.__name__}",
                    release_mode=mode,
                    run=run,
                    export_artwork_source=self.base / "public",
                )
                with (
                    patch.object(
                        tool,
                        "preparation_hosting",
                        return_value=(context[0], context[1] if mode == "worker-only" else None),
                    ),
                    self.assertRaisesRegex(ValueError, "would publish"),
                ):
                    module.prepare(args)
                self.assertFalse((args.release / "preparation.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2, testRunner=unittest.TextTestRunner(stream=sys.stdout, verbosity=2))

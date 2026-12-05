"""Comparison cases come from the release, and only written acceptances excuse a difference."""

import contextlib
import gzip
import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from maimai_intelligence import public_routes
from maimai_intelligence.hosting_addresses import page_addresses, redirect_lines
from scripts import compare_hosting
from scripts.compare_hosting import Difference, Run
from scripts.hosting_cases import (
    QUERY,
    SAMPLE,
    SWEEP,
    build_cases,
    cached_folders,
    expected_headers,
    header_rules,
    inventory_of,
    ruled_headers,
)

ROUTES = public_routes.ROUTE_MODEL
ORIGIN = "https://candidate.example"
IMMUTABLE = "public, max-age=31536000, immutable"
HEADERS = (
    "# long-lived folders\n"
    f"/media/*\n  Cache-Control: {IMMUTABLE}\n"
    f"/chart-details/*\n  Cache-Control: {IMMUTABLE}\n"
    "/manifest.json\n  Cache-Control: no-cache\n"
    "/support\n  Cache-Control: no-store\n  Content-Security-Policy: default-src 'none'\n"
    "https://preview.example/*\n  X-Robots-Tag: noindex\n"
    "/*\n  X-Content-Type-Options: nosniff\n  Content-Security-Policy: frame-ancestors 'none'\n"
)
LEGACY = (
    "/songs/* /en/songs/:splat 301\n"
    "/zh-Hans/* /zh-hans/:splat 301\n"
    "/en/songs/old-000000000009/ /en/songs/first-000000000001/ 301\n"
)
RULE = {"host": ORIGIN, "reason": "fixture", "accepted_by": "test", "accepted_on": "2026-12-01"}
PERMANENT_ONLY = [
    {**RULE, "type": "status", "expected": 308, "actual": 307},
    {**RULE, "type": "header:cache-control", "expected": ["no-store"], "actual": ["max-age=0"]},
    {**RULE, "type": "header:cache-control", "expected": ["no-store"], "actual": [IMMUTABLE]},
]


def release(extra_redirects=""):
    files = {
        "index.html": b"<!doctype html><title>Home</title>",
        "404.html": b"<!doctype html><title>Page not found</title>",
        "support.html": b"<!doctype html><title>Support</title>",
        "lab/index.html": b"<!doctype html><title>Lab</title>",
        "browser-resources/abc.html": b"<!doctype html><title>Shell</title>",
        "robots.txt": b"User-agent: *\n",
        "manifest.json": b"{}",
        "media/cover.webp": b"webp-bytes",
        "media/notes.txt": b"text",
        "chart-details/one.json": b'{"chart":1}',
        "chart-details/two.json": b'{"chart":2}',
        "_headers": HEADERS.encode(),
        "_redirects": (LEGACY + extra_redirects).encode(),
    }
    for locale in ROUTES.locales:
        for slug in ("first-000000000001", "日本語-000000000002"):
            files[f"{locale}/songs/{slug}/index.html"] = f"<title>{locale} {slug}</title>".encode()
        name = f"{locale}/versions/v1-000000000003/index.html"
        files[name] = f"<title>{locale} v1</title>".encode()
    return files


def inventory(files):
    return {
        name: {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
        for name, body in files.items()
    }


def cases_for(files, **options):
    return build_cases(
        inventory(files),
        redirects_text=files["_redirects"].decode(),
        headers_text=files["_headers"].decode(),
        routes=ROUTES,
        seed=options.pop("seed", "fixture-seed"),
        **options,
    )


class StaticHost:
    """A stand-in host that resolves each request against the files, as a static host does.

    It does not use the address model under test: it finds the file a path names and
    redirects the other spellings of that path, so the two must agree independently.
    """

    def __init__(self, files, *, origin=ORIGIN, permanent=True, missing_cache=None, tag=False):
        self.files, self.origin, self.tag = files, origin, tag
        self.alias_status = 308 if permanent else 307
        self.missing_cache = missing_cache
        self.lines = [line.split() for line in files["_redirects"].decode().splitlines() if line]
        self.rules = header_rules(files["_headers"].decode(), urlsplit(origin).hostname)
        self.extra_headers = []

    def _legacy(self, path):
        for source, target, status in self.lines:
            if source == path:
                return int(status), target
            if source.endswith("/*") and path.startswith(source[:-1]):
                return int(status), target.replace(":splat", path[len(source) - 1 :])
        return None

    def _resolve(self, path):
        """("file", name), ("redirect", path) or None for one decoded request path."""
        page = lambda name: name if name in self.files else None  # noqa: E731
        for ending in ("/index.html", "/index/", "/index"):
            if path.endswith(ending):
                folder = path[: -len(ending)] + "/"
                return ("redirect", folder) if page(folder[1:] + "index.html") else None
        if path.endswith(".html"):
            return ("redirect", path[: -len(".html")]) if page(path[1:]) else None
        if path.endswith("/"):
            if page(path[1:] + "index.html"):
                return "file", path[1:] + "index.html"
            return ("redirect", path[:-1]) if page(path[1:-1] + ".html") else None
        if page(path[1:] + ".html"):
            return "file", path[1:] + ".html"
        if page(path[1:] + "/index.html"):
            return "redirect", path + "/"
        configuration = path[1:] in ("_headers", "_redirects")
        return ("file", path[1:]) if page(path[1:]) and not configuration else None

    def answer(self, case):
        path, _, query = case["path"].partition("?")
        suffix = f"?{query}" if query else ""
        method = case["method"]
        row = {"kind": "row", "name": case["name"], "group": case["group"], "method": method}
        row.update(path=case["path"], request_headers=case.get("headers") or {}, requests=1)
        row.update(encoding=None, decoded=True, ms=1)
        sent = expected_headers(self.rules, path)
        body = b""
        legacy = self._legacy(path)
        found = self._resolve(unquote(path))
        if method == "POST":
            status = 405
        elif legacy:
            status, target = legacy
            sent["location"] = [target + suffix]
        elif found and found[0] == "redirect":
            status = self.alias_status
            target = "/".join(_quote(part) for part in found[1].split("/"))
            sent["location"] = [target + suffix]
        elif found:
            status = 200
            body = self.files[found[1]]
            sent["etag"] = ['"' + hashlib.sha256(body).hexdigest()[:8] + '"']
        else:
            status = 404
            body = self.files["404.html"]
            sent["cache-control"] = [
                self.missing_cache or sent.get("cache-control", ["max-age=0"])[0]
            ]
        html = body.startswith(b"<")
        if html:
            sent["content-type"] = ["text/html; charset=utf-8"]
        headers = [[name, value] for name, values in sent.items() for value in values]
        headers += self.extra_headers
        if method == "HEAD":
            body = b""
        served = body + (b"<!-- tag -->" if html and self.tag and status == 200 else b"")
        row.update(status=status, headers=headers, bytes_wire=len(served), bytes=len(served))
        row["sha256"] = hashlib.sha256(served).hexdigest()
        if html and body:
            row["html"] = {
                "pages_analytics_blocks": int(served != body),
                "bytes_plain": len(body),
                "sha256_plain": hashlib.sha256(body).hexdigest(),
                "title": body.decode().partition("<title>")[2].partition("</title>")[0],
                "lang": None,
                "canonical": None,
                "og_url": None,
                "robots": None,
                "hreflang": [],
            }
        if case.get("conditional"):
            again = {"status": 304, "bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()}
            row["revalidation"] = {**again, "headers": headers, "decoded": True, "encoding": None}
        return row

    def run(self, document, name, digest=None):
        selected = [case for case in document["cases"] if name in case["sets"]]
        rows = {case["name"]: self.answer(case) for case in selected}
        meta = {"kind": "meta", "schema": compare_hosting.ROWS_SCHEMA, "base": self.origin}
        meta.update(set=name, user_agent="fixture", cases=len(rows), cases_sha256=digest)
        summary = {"kind": "summary", "cases": len(rows), "requests": len(rows)}
        return Run(meta, rows, {**summary, "started": "a", "finished": "b"})


def _quote(part):
    return quote(part, safe="")


def types(differences):
    return sorted({difference.type for difference in differences})


class HeaderRuleTests(unittest.TestCase):
    def test_every_matching_rule_applies_in_file_order_and_host_rules_are_left_out(self):
        rules = header_rules(HEADERS)
        self.assertEqual([pattern for pattern, _ in rules][-1], "/*")
        self.assertNotIn("https://preview.example/*", [pattern for pattern, _ in rules])
        # Two rules setting one header send it twice, as production does for the support
        # return page's two policies (measured November 29, 2026).
        self.assertEqual(
            expected_headers(rules, "/support"),
            {
                "cache-control": ["no-store"],
                "content-security-policy": ["default-src 'none'", "frame-ancestors 'none'"],
                "x-content-type-options": ["nosniff"],
            },
        )
        self.assertEqual(expected_headers(rules, "/media/a/b.webp")["cache-control"], [IMMUTABLE])
        self.assertNotIn("cache-control", expected_headers(rules, "/media"))
        self.assertNotIn("x-robots-tag", expected_headers(rules, "/anything"))
        self.assertEqual(ruled_headers(rules, "/anything")["x-robots-tag"], [])
        # On the hostname a rule names, that rule applies as its path, in its place in the file.
        named = header_rules(HEADERS, "preview.example")
        self.assertEqual(len(named), len(rules) + 1)
        self.assertEqual(expected_headers(named, "/anything")["x-robots-tag"], ["noindex"])
        self.assertEqual(header_rules(HEADERS, "other.example"), rules)
        for pattern in (
            "https://*.example/*",
            "https://:project.pages.dev/*",
            "http://preview.example/*",
            "preview.example/*",
            "https://preview.example:8443/*",
        ):
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, "Unsupported"):
                header_rules(f"{pattern}\n  X-A: b\n")
        detached = header_rules("/*\n  X-A: one\n/b\n  ! X-A\n/c/:name\n  X-C: yes\n")
        self.assertEqual(expected_headers(detached, "/b"), {})
        self.assertEqual(expected_headers(detached, "/c/d"), {"x-a": ["one"], "x-c": ["yes"]})
        self.assertNotIn("x-c", expected_headers(detached, "/c/d/e"))
        for text in ("  X-A: one\n", "/a\n  no separator\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                header_rules(text)

    def test_long_lived_folders_are_read_at_any_depth_and_by_lifetime(self):
        self.assertEqual(cached_folders(header_rules(HEADERS)), ("media", "chart-details"))
        text = (
            "/a/b/*\n  Cache-Control: max-age=86400\n"
            "/short/*\n  Cache-Control: max-age=60\n"
            "/file.js\n  Cache-Control: max-age=86400\n"
        )
        self.assertEqual(cached_folders(header_rules(text)), ("a/b",))


class CaseGenerationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for the fetcher contract")
    def test_generated_cases_pass_fetcher_validation_unchanged(self):
        files = release()
        files[".well-known/security.txt"] = b"Contact: mailto:security@example.invalid\n"
        document = cases_for(files)
        self.assertTrue(any(row["method"] == "POST" for row in document["cases"]))
        self.assertTrue(
            any(
                row["method"] == "POST" and row["path"] == "/.well-known/security.txt"
                for row in document["cases"]
            )
        )
        for row in document["cases"]:
            self.assertNotIn("#", row["path"])
            if row["method"] == "POST":
                self.assertNotIn("?", row["path"])
                self.assertNotRegex(row["path"], r"(?i)%23|%3f")
        fetcher = Path(__file__).resolve().parents[1] / "scripts/fetch_hosting_cases.mjs"
        script = (
            "import {readFileSync} from 'node:fs';"
            "import {validateCases} from " + json.dumps(fetcher.as_uri()) + ";"
            "const cases=JSON.parse(readFileSync(0,'utf8'));"
            "const original=JSON.stringify(cases); validateCases(cases);"
            "if(original!==JSON.stringify(cases)) throw Error('Cases changed');"
        )
        result = subprocess.run(  # noqa: S603 -- local pure validation, no requests
            [shutil.which("node"), "--input-type=module", "-e", script],
            input=json.dumps(document["cases"]),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def setUp(self):
        self.files = release()
        self.document = cases_for(self.files)
        self.cases = {case["name"]: case for case in self.document["cases"]}

    def test_every_file_and_page_is_swept_once_with_its_release_hash_and_headers(self):
        self.assertEqual(len(self.cases), len(self.document["cases"]))
        sweep = [case for case in self.cases.values() if SWEEP in case["sets"]]
        for name, row in inventory(self.files).items():
            if name in ("_headers", "_redirects"):
                continue
            hits = [
                case
                for case in sweep
                if case["group"] in ("file", "page")
                and case.get("expect", {}).get("sha256") == row["sha256"]
            ]
            self.assertEqual(len(hits), 1, name)
            self.assertEqual(
                {k: hits[0]["expect"][k] for k in ("status", "bytes")},
                {"status": 200, "bytes": row["bytes"]},
            )
        media = self.cases["file:file GET /media/cover.webp"]["expect"]["headers"]
        self.assertEqual(media["cache-control"], [IMMUTABLE])
        support = self.cases["page:page GET /support"]["expect"]["headers"]
        self.assertEqual(support["content-security-policy"][0], "default-src 'none'")
        configuration = self.cases["special:configuration GET /_headers"]
        self.assertEqual(configuration["expect"]["status"], 404)
        self.assertEqual(self.document["inventory"]["pages"], 20)
        self.assertEqual(self.document["inventory"]["routed_pages"], 15)
        self.assertEqual(self.document["schema"], "maimai-hosting-cases/3")
        # No rule gives an ordinary file X-Robots-Tag, so its absence is expected too.
        self.assertEqual(media["x-robots-tag"], [])
        self.assertEqual(support["x-robots-tag"], [])
        self.assertEqual(self.document["headers_text"], HEADERS)

    def test_alias_cases_cover_every_form_in_the_sweep_and_each_language_in_the_sample(self):
        pages = page_addresses(self.files, ROUTES)
        for line in redirect_lines(pages):
            alias, target, status = line.split()
            case = self.cases[f"alias:form GET {alias}"]
            self.assertEqual(case["expect"]["status"], int(status))
            self.assertEqual(case["expect"]["location"], target)
            self.assertEqual(case["sets"], [SAMPLE, SWEEP])
            queried = self.cases[f"alias:query GET {alias}{QUERY}"]
            self.assertEqual(queried["expect"]["location"], target + QUERY)
            self.assertEqual(self.cases[f"alias:head HEAD {alias}"]["expect"]["status"], 308)
            self.assertNotIn("expect", self.cases[f"alias:post POST {alias}"])
        for page in pages:
            group = "routed-alias" if page.routed else "alias"
            for alias in page.aliases:
                self.assertIn(SWEEP, self.cases[f"{group}:form GET {alias}"]["sets"], alias)
        one = cases_for(self.files, aliases_per_stratum=1)
        sampled = [
            case
            for case in one["cases"]
            if case["name"].startswith("routed-alias:form") and SAMPLE in case["sets"]
        ]
        covered = {tuple(case["path"].split("/")[1:3]) for case in sampled}
        self.assertEqual(covered, {(a, b) for a in ROUTES.locales for b in ROUTES.kinds})
        # A slug that needs percent-encoding is always among the sampled song pages.
        self.assertTrue(any("%" in case["path"] for case in sampled if "/songs/" in case["path"]))
        swept = [c for c in one["cases"] if c["name"].startswith("routed-alias:form")]
        self.assertEqual(len(swept), 15 * 4)
        self.assertLess(len(sampled), len(swept))

    def test_a_release_missing_a_language_or_kind_is_refused(self):
        files = {name: body for name, body in self.files.items() if "ja/versions/" not in name}
        with self.assertRaisesRegex(ValueError, "No published page under ja/versions"):
            cases_for(files)

    def test_legacy_lines_get_real_requests_and_alias_lines_are_not_legacy(self):
        legacy = {
            case["path"]: case.get("expect")
            for case in self.cases.values()
            if case["group"] == "legacy" and "no-slash" not in case["name"]
        }
        old = legacy["/en/songs/old-000000000009/"]
        self.assertEqual((old["status"], old["location"]), (301, "/en/songs/first-000000000001/"))
        splat = [path for path in legacy if path.startswith("/songs/") and "?" not in path]
        self.assertEqual(len(splat), 2)
        self.assertEqual(sum("%" in path for path in splat), 1)
        for path in splat:
            self.assertEqual(legacy[path]["location"], "/en" + path)
            self.assertEqual(legacy[path + QUERY]["location"], "/en" + path + QUERY)
        upper = [path for path in legacy if path.startswith("/zh-Hans/") and "?" not in path]
        self.assertEqual(legacy[upper[0]]["location"], "/zh-hans/" + upper[0][len("/zh-Hans/") :])
        self.assertNotIn("expect", self.cases["legacy:no-slash GET /en/songs/old-000000000009"])
        # Even when the first page in order has a non-Latin address, a plain one is asked too.
        first = dict(self.files)
        first["en/songs/0日本-000000000004/index.html"] = b"<title>first in order</title>"
        asked = [
            case["path"]
            for case in cases_for(first)["cases"]
            if case["name"].startswith("legacy:line GET /songs/")
        ]
        self.assertEqual([("%" in path) for path in asked], [False, True])

        generated = "\n".join(redirect_lines(page_addresses(self.files, ROUTES))) + "\n"
        with_lines = cases_for(release(generated))
        self.assertEqual(
            with_lines["counts"][SWEEP]["legacy"], self.document["counts"][SWEEP]["legacy"]
        )
        for line in ("/a/:name /b/:name 301", "/a/* /b/ 301", "/a /b", "/a /b permanent"):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "Unsupported"):
                cases_for(release(line + "\n"))
        with self.assertRaisesRegex(ValueError, "No published page"):
            cases_for(release("/old/* /nowhere/:splat 301\n"))

    def test_missing_addresses_cover_each_long_lived_folder_and_each_file_type_in_it(self):
        self.assertEqual(
            self.document["inventory"]["long_lived_folders"], ["media", "chart-details"]
        )
        missing = [case for case in self.cases.values() if case["group"] == "missing"]
        not_found = inventory(self.files)["404.html"]
        media = [case for case in missing if case["path"].startswith("/media/")]
        self.assertEqual({case["path"].rsplit(".", 1)[1] for case in media}, {"webp", "txt"})
        for suffix in ("webp", "txt"):
            by_method = {c["method"]: c for c in media if c["path"].endswith(suffix)}
            self.assertEqual(set(by_method), {"GET", "HEAD", "POST"})
            expect = by_method["GET"]["expect"]
            self.assertEqual((expect["status"], expect["sha256"]), (404, not_found["sha256"]))
            # The folder's own lifetime never reaches a missing file.
            self.assertEqual(expect["headers"]["cache-control"], ["no-store"])
            self.assertEqual(expect["headers"]["x-content-type-options"], ["nosniff"])
            self.assertNotIn("sha256", by_method["HEAD"]["expect"])
            self.assertNotIn("expect", by_method["POST"])
            self.assertEqual(by_method["POST"]["sets"], [SAMPLE])
        edge = [case for case in self.cases.values() if case["group"] == "edge"]
        self.assertTrue(all("expect" not in case and case["sets"] == [SAMPLE] for case in edge))
        labels = {case["name"].split(" ")[0] for case in edge}
        self.assertLessEqual(
            {"edge:missing-no-slash", "edge:missing-nested-index-html", "edge:listing-index"},
            labels,
        )

    def test_the_sample_is_bounded_repeatable_and_moves_with_the_seed(self):
        one = {"per_stratum": 1, "aliases_per_stratum": 1, "variants_per_stratum": 1}
        small = cases_for(self.files, **one)
        self.assertEqual(small, cases_for(self.files, **one))
        self.assertLess(small["counts"][SAMPLE]["page"], self.document["counts"][SAMPLE]["page"])
        self.assertEqual(small["counts"][SWEEP]["page"], 20)
        other = cases_for(self.files, seed="another", **one)
        self.assertNotEqual(
            [case["name"] for case in small["cases"]], [case["name"] for case in other["cases"]]
        )
        variants = [case for case in self.cases.values() if case["group"] == "variant"]
        labels = {case["name"].split(" ")[0] for case in variants}
        self.assertLessEqual(
            {f"variant:accept-{name}" for name in ("br", "gzip", "zstd", "identity")}
            | {"variant:head", "variant:conditional", "variant:range", "variant:post"}
            | {"variant:double-slash-index", "variant:extra-segment-no-slash"},
            labels,
        )
        self.assertTrue(all(case["sets"] == [SAMPLE] for case in variants))
        # The root is varied once per file type, so a page, a text file and JSON all appear.
        root = {case["path"] for case in variants if case["name"].startswith("variant:head")}
        self.assertLessEqual({"/robots.txt", "/manifest.json"}, root)
        self.assertTrue(root & {"/", "/support", "/404"})
        for options in ({"seed": ""}, {"per_stratum": 0}, {"variants_per_stratum": 0}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                cases_for(self.files, **options)

    def test_inventory_is_read_from_the_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, body in self.files.items():
                target = Path(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(body)
            self.assertEqual(inventory_of(Path(folder)), inventory(self.files))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.files = release()
        self.document = cases_for(self.files)

    def selected(self, name):
        return compare_hosting.select_cases(self.document, name)

    def check(self, host, name=SWEEP):
        run = host.run(self.document, name)
        return compare_hosting.check_rows(self.selected(name), run, self.document["headers_text"])

    def pair(self, old, new):
        runs = old.run(self.document, SAMPLE), new.run(self.document, SAMPLE)
        return compare_hosting.pair_rows(self.selected(SAMPLE), *runs)

    def faithful(self, **options):
        return StaticHost(self.files, missing_cache="no-store", **options)

    def test_a_faithful_host_passes_every_generated_case(self):
        self.assertEqual(self.check(self.faithful()), [])
        self.assertEqual(self.check(self.faithful(), SAMPLE), [])
        self.assertEqual(self.pair(self.faithful(), self.faithful()), [])

    # Pins existing comparison behavior; no comparison implementation change is required.
    def test_tagged_release_still_reports_pages_double_insertion(self):
        from maimai_intelligence.web_analytics import beacon_tag

        self.files["index.html"] += b"<body>" + beacon_tag("0" * 32) + b"</body>"
        self.document = cases_for(self.files)
        self.assertEqual(self.check(self.faithful()), [])
        self.assertEqual(types(self.check(self.faithful(tag=True))), ["pages-analytics-block"])

    def test_a_rule_for_one_hostname_is_required_there_and_refused_everywhere_else(self):
        text = self.document["headers_text"]
        cases = self.selected(SWEEP)
        named = StaticHost(self.files, origin="https://preview.example", missing_cache="no-store")
        run = named.run(self.document, SWEEP)
        # On the named host the rule's header is part of what the release determines.
        self.assertEqual(compare_hosting.check_rows(cases, run, text), [])
        # Without the file, a check only knows what every host must send.
        self.assertEqual(types(compare_hosting.check_rows(cases, run)), ["header:x-robots-tag"])
        # The named host not sending it fails.
        silent = self.faithful()
        silent.origin = "https://preview.example"
        found = compare_hosting.check_rows(cases, silent.run(self.document, SWEEP), text)
        self.assertEqual(types(found), ["header:x-robots-tag"])
        self.assertEqual(
            {(tuple(d.expected), tuple(d.actual)) for d in found}, {(("noindex",), ())}
        )
        # Any other host sending it fails: the header must not reach the main site.
        leaking = self.faithful()
        leaking.extra_headers = [["x-robots-tag", "noindex"]]
        found = self.check(leaking)
        self.assertEqual(types(found), ["header:x-robots-tag"])
        self.assertEqual(
            {(tuple(d.expected), tuple(d.actual)) for d in found}, {((), ("noindex",))}
        )
        # A missing address keeps its forced no-store on the named host as well.
        missing = [d for d in compare_hosting.check_rows(cases, run, text) if d.group == "missing"]
        self.assertEqual(missing, [])

    def test_an_unknown_or_empty_set_is_an_error_not_a_pass(self):
        for name in ("smple", None, ""):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Unknown set"):
                self.selected(name)
        self.assertFalse(compare_hosting.report([], [], {"cases": 0})["passed"])

    def test_each_kind_of_wrong_answer_is_named(self):
        found = self.check(StaticHost(self.files, permanent=False))
        self.assertEqual(types(found), ["header:cache-control", "status"])
        statuses = [d for d in found if d.type == "status"]
        self.assertTrue(all((d.expected, d.actual) == (308, 307) for d in statuses))
        self.assertEqual({d.group for d in statuses}, {"alias", "routed-alias"})
        stored = [(d.expected, d.actual) for d in found if d.type == "header:cache-control"]
        self.assertIn((["no-store"], [IMMUTABLE]), stored)

        self.assertEqual(types(self.check(self.faithful(tag=True))), ["pages-analytics-block"])
        changed = dict(self.files)
        changed.update({"media/cover.webp": b"other", "support.html": b"<title>x</title>"})
        self.assertEqual(types(self.check(StaticHost(changed, missing_cache="no-store"))), ["body"])

        bare = self.faithful()
        bare.rules = ()
        self.assertEqual(
            types(self.check(bare)),
            [
                "header:cache-control",
                "header:content-security-policy",
                "header:x-content-type-options",
            ],
        )

    def test_failures_of_the_run_itself_are_differences_in_both_modes(self):
        run = self.faithful().run(self.document, SWEEP)
        cases = self.selected(SWEEP)
        rows = dict(run.rows)
        files = [case for case in cases if case["group"] == "file"]
        del rows[files[0]["name"]]
        rows[files[1]["name"]] = {**rows[files[1]["name"]], "error": "ECONNRESET: socket hang up"}
        rows[files[2]["name"]] = {**rows[files[2]["name"]], "decoded": False, "encoding": "snappy"}
        rows[files[3]["name"]] = {**rows[files[3]["name"]], "path": "/elsewhere"}
        compare_only = next(case for case in self.selected(SAMPLE) if "expect" not in case)
        self.assertIn(compare_only["name"], self.faithful().run(self.document, SAMPLE).rows)
        page = next(case for case in cases if case["group"] == "page")
        rows[page["name"]] = {**rows[page["name"]], "status": 503}
        broken = Run(run.meta, rows, run.summary)
        expected = ["case-mismatch", "not-fetched", "request-error", "server-error", "status"]
        expected.append("undecoded-body")
        self.assertEqual(types(compare_hosting.check_rows(cases, broken)), sorted(expected))
        # Two hosts failing the same way are still two failures, not agreement.
        both = compare_hosting.pair_rows(cases, broken, broken)
        self.assertEqual(
            types(both),
            ["case-mismatch", "not-fetched", "request-error", "server-error", "undecoded-body"],
        )
        self.assertEqual(sum(d.type == "undecoded-body" for d in both), 2)

    def test_a_server_error_fails_a_case_the_release_cannot_judge(self):
        cases = self.selected(SAMPLE)
        run = self.faithful().run(self.document, SAMPLE)
        target = next(case for case in cases if "expect" not in case)
        rows = {**run.rows, target["name"]: {**run.rows[target["name"]], "status": 500}}
        found = compare_hosting.check_rows(cases, Run(run.meta, rows, run.summary))
        self.assertEqual([(d.type, d.name) for d in found], [("server-error", target["name"])])

    def test_redirect_targets_compare_by_destination_not_by_form(self):
        def relocated(prefix):
            host = self.faithful()
            answer = host.answer

            def moved(case):
                row = answer(case)
                row["headers"] = [
                    [name, prefix + value if name == "location" else value]
                    for name, value in row["headers"]
                ]
                return row

            host.answer = moved
            return host

        self.assertEqual(self.check(relocated(ORIGIN)), [])
        self.assertEqual(types(self.pair(self.faithful(), relocated(ORIGIN))), ["header:location"])
        self.assertEqual(types(self.check(relocated("https://other.example"))), ["redirect-target"])
        row = {"headers": [["location", ORIGIN + "/support#part"]]}
        self.assertEqual(compare_hosting.redirect_target(row, ORIGIN), "/support#part")
        twice = {"headers": [["location", "/a"], ["location", "/b"]]}
        self.assertEqual(compare_hosting.redirect_target(twice, ORIGIN), ["/a", "/b"])
        self.assertIsNone(compare_hosting.redirect_target({"headers": []}, ORIGIN))

    def test_pairs_compare_every_header_and_drop_only_what_changes_per_request(self):
        old, new = self.faithful(), self.faithful()
        shared = [["server-timing", 'cfL4;desc="?rtt=1"'], ["nel", '{"max_age":604800}']]
        old.extra_headers = [
            *shared,
            ["access-control-allow-origin", "*"],
            ["vary", "accept-encoding"],
            ["date", "one"],
            ["cf-ray", "one"],
            ["report-to", '{"endpoints":[{"url":"https://a.example/report?s=one"}]}'],
            ["set-cookie", "__cf_bm=one; path=/; expires=Sun, 29 Nov 2026; HttpOnly; Secure"],
        ]
        new.extra_headers = [
            ["server-timing", 'cfL4;desc="?rtt=2"'],
            ["nel", '{"max_age":604800}'],
            ["date", "two"],
            ["cf-ray", "two"],
            ["report-to", '{"endpoints":[{"url":"https://a.example/report?s=two"}]}'],
            ["set-cookie", "__cf_bm=two; path=/; expires=Mon, 30 Nov 2026; HttpOnly; Secure"],
        ]
        found = self.pair(old, new)
        # The conditional second answer is held to the same rules as the first.
        both = ["header:access-control-allow-origin", "header:vary"]
        self.assertEqual(types(found), sorted([*both, *(f"revalidation-{kind}" for kind in both)]))
        first = next(d for d in found if d.type == "header:access-control-allow-origin")
        self.assertEqual((first.expected, first.actual), (["*"], []))

        # Presence and settings still count: a dropped date, a changed reporting policy and
        # a cookie that lost its flags are all differences.
        new.extra_headers = [
            ["server-timing", 'cfL4;desc="?rtt=2"'],
            ["nel", '{"max_age":1}'],
            ["cf-ray", "two"],
            ["report-to", '{"endpoints":[{"url":"https://a.example/report?s=two"}]}'],
            ["set-cookie", "__cf_bm=two; path=/other"],
        ]
        old.extra_headers = [header for header in old.extra_headers if header[0] != "vary"]
        new.extra_headers.append(["access-control-allow-origin", "*"])
        changed = [kind for kind in types(self.pair(old, new)) if kind.startswith("header:")]
        self.assertEqual(changed, ["header:date", "header:nel", "header:set-cookie"])

    def test_pairs_name_status_body_fact_size_and_revalidation_differences(self):
        changed = dict(self.files, **{"index.html": b"<title>Changed</title>"})
        new = StaticHost(changed, permanent=False)
        answer = new.answer

        def altered(case):
            row = answer(case)
            if "revalidation" in row and case["path"] == "/robots.txt":
                row["revalidation"] = {"skipped": "no etag"}
            elif "revalidation" in row:
                row["revalidation"]["headers"] = [["cache-control", "max-age=31536000"]]
            return row

        new.answer = altered
        found = types(self.pair(self.faithful(tag=True), new))
        for kind in (
            "status",
            "body",
            "page-fact:title",
            "pages-analytics-block",
            "transfer-size",
            "revalidation",
            "revalidation-header:cache-control",
            "header:cache-control",
        ):
            self.assertIn(kind, found)

    def test_sizes_differ_exactly_and_a_tolerance_is_a_written_acceptance(self):
        case = {"name": "file:file GET /x", "group": "file", "method": "GET", "path": "/x"}

        def run(wire, encoding="br"):
            headers = [["content-encoding", encoding], ["content-length", str(wire)]]
            row = {"status": 200, "decoded": True, "encoding": encoding, "bytes": 5000}
            row.update(sha256="a", bytes_wire=wire, headers=headers, method="GET", path="/x")
            return Run({"base": ORIGIN}, {case["name"]: row}, {})

        found = compare_hosting.pair_rows([case], run(1000), run(1015))
        self.assertEqual(types(found), ["header:content-length", "transfer-size"])
        rules = [
            {**RULE, "type": "transfer-size", "within": 0.02},
            {**RULE, "type": "header:content-length", "within": 0.02},
        ]
        self.assertTrue(all(compare_hosting.accepting_rule(d, rules) is not None for d in found))
        wider = compare_hosting.pair_rows([case], run(1000), run(1100))
        self.assertTrue(all(compare_hosting.accepting_rule(d, rules) is None for d in wider))
        # A body sent uncompressed by one host is a size difference too.
        plain = compare_hosting.pair_rows([case], run(1000), run(5000, "identity"))
        self.assertIn("transfer-size", types(plain))
        self.assertIn("header:content-encoding", types(plain))

    def test_an_offered_etag_must_revalidate(self):
        host = self.faithful()
        answer = host.answer

        def ignores(case):
            row = answer(case)
            if "revalidation" in row:
                row["revalidation"]["status"] = 200
            return row

        host.answer = ignores
        self.assertEqual(types(self.check(host, SAMPLE)), ["revalidation"])


class AcceptanceTests(unittest.TestCase):
    STATUS = {**RULE, "type": "status", "expected": 308, "actual": 307}

    def difference(self, **changes):
        values = {"type": "status", "group": "alias", "name": "alias:form GET /x", "expected": 308}
        return Difference(**{**values, "actual": 307, **changes})

    def load(self, rules, host=ORIGIN):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder, "accepted.json")
            target.write_text(json.dumps(rules), "utf-8")
            return compare_hosting.load_accepted(target, host)

    def test_an_acceptance_needs_its_host_reason_owner_date_and_values(self):
        for name in ("type", "host", "reason", "accepted_by", "accepted_on"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, f"lacks {name}"):
                self.load([{**self.STATUS, name: " "}])
        cases = (
            ({**self.STATUS, "because": "x"}, "unknown fields"),
            ({**RULE, "type": "status"}, "which values"),
            ({**RULE, "type": "header:vary"}, "which values"),
            ({**self.STATUS, "type": "header:*"}, "cannot be accepted"),
            ({**self.STATUS, "type": "*"}, "cannot be accepted"),
            ({**self.STATUS, "within": 0.02}, "only to sizes"),
            ({**RULE, "type": "transfer-size", "within": 0.5}, "only to sizes"),
        )
        for rule, message in cases:
            with self.subTest(rule=rule), self.assertRaisesRegex(ValueError, message):
                self.load([rule])
        for kind in sorted(compare_hosting.NEVER_ACCEPTED):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "cannot be accepted"):
                self.load([{**self.STATUS, "type": kind}])
        with self.assertRaisesRegex(ValueError, "must be a list"):
            self.load({"rules": []})
        # Written for one host; refused for any other, such as production.
        with self.assertRaisesRegex(ValueError, "written for"):
            self.load([self.STATUS], "https://maimai.party")
        self.assertEqual(self.load([self.STATUS]), [self.STATUS])
        self.assertEqual(compare_hosting.load_accepted(None, ORIGIN), [])

    def test_an_acceptance_covers_only_what_it_names(self):
        accepts = compare_hosting.accepting_rule
        self.assertEqual(accepts(self.difference(), [self.STATUS]), 0)
        self.assertIsNone(accepts(self.difference(type="body"), [self.STATUS]))
        self.assertIsNone(accepts(self.difference(actual=500), [self.STATUS]))
        narrow = {**self.STATUS, "group": "routed-alias"}
        self.assertIsNone(accepts(self.difference(), [narrow]))
        self.assertEqual(accepts(self.difference(group="routed-alias"), [narrow]), 0)
        named = {**self.STATUS, "name_pattern": r"GET /en/songs/"}
        self.assertIsNone(accepts(self.difference(), [named]))
        self.assertEqual(accepts(self.difference(name="x GET /en/songs/a"), [named]), 0)
        added = {**RULE, "type": "header:etag", "expected": [], "actual_pattern": r'\["W/.+"\]'}
        etag = self.difference(type="header:etag", expected=[], actual=['W/"abc"'])
        self.assertEqual(accepts(etag, [added]), 0)
        self.assertIsNone(
            accepts(self.difference(type="header:etag", expected=[], actual=[]), [added])
        )
        for kind in sorted(compare_hosting.NEVER_ACCEPTED):
            self.assertIsNone(accepts(self.difference(type=kind), [{**self.STATUS, "type": kind}]))

    def test_a_report_passes_only_when_nothing_is_left_unexplained(self):
        found = [self.difference(), self.difference(name="b"), self.difference(type="body")]
        unused = {**RULE, "type": "header:vary", "expected": ["a"], "actual": []}
        result = compare_hosting.report(found, [self.STATUS, unused], {"cases": 3})
        self.assertFalse(result["passed"])
        self.assertEqual((result["unexplained"], result["accepted"]), (1, 2))
        self.assertEqual([rule["matched"] for rule in result["acceptances"]], [2, 0])
        body = next(entry for entry in result["differences"] if entry["type"] == "body")
        self.assertEqual(body["examples"][0]["name"], "alias:form GET /x")
        self.assertTrue(compare_hosting.report(found[:2], [self.STATUS], {"cases": 2})["passed"])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.files = release()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.public = self.root / "public"
        for name, body in self.files.items():
            target = self.public / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        self.cases = self.root / "cases.json"
        self.printed = io.StringIO()

    def main(self, *arguments):
        with contextlib.redirect_stdout(self.printed):
            return compare_hosting.main([str(argument) for argument in arguments])

    def write(self, name, host, case_set, digest="same"):
        document = json.loads(self.cases.read_text("utf-8"))
        digest = compare_hosting.file_sha256(self.cases) if digest == "same" else digest
        run = host.run(document, case_set, digest)
        lines = [run.meta, *run.rows.values(), run.summary]
        target = self.root / name
        target.write_text("".join(json.dumps(line) + "\n" for line in lines), "utf-8")
        return target

    def test_cases_check_and_pair_run_from_files(self):
        recorded = self.root / "inventory.json.gz"
        with gzip.open(recorded, "wt", encoding="utf-8") as handle:
            json.dump(inventory(self.files), handle)
        arguments = ("cases", "--public", self.public, "--output", self.cases)
        self.assertEqual(self.main(*arguments, "--inventory", recorded), 0)
        document = json.loads(self.cases.read_text("utf-8"))
        compact = json.dumps(
            inventory(self.files), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        digest = hashlib.sha256(compact.encode()).hexdigest()
        self.assertEqual(document["inventory"]["sha256"], digest)
        self.assertEqual(document["seed"], digest[:16])

        good = self.write("good.jsonl", StaticHost(self.files, missing_cache="no-store"), SWEEP)
        report = self.root / "report.json"
        check = ("check", "--cases", self.cases, "--rows")
        self.assertEqual(self.main(*check, good, "--report", report), 0)
        result = json.loads(report.read_text("utf-8"))
        self.assertTrue(result["passed"])
        coverage = result["coverage"]
        self.assertEqual(coverage["hosts"]["host"]["rows"], coverage["cases"])
        self.assertEqual(coverage["release"]["files"], len(self.files))
        self.assertEqual(coverage["cases_judged_only_in_pairs"], 0)

        bare = self.write("bare.jsonl", StaticHost(self.files, permanent=False), SWEEP)
        self.assertEqual(self.main(*check, bare), 1)
        accepted = self.root / "accepted.json"
        accepted.write_text(json.dumps(PERMANENT_ONLY), "utf-8")
        self.assertEqual(self.main(*check, bare, "--accepted", accepted), 0)

        old = self.write("old.jsonl", StaticHost(self.files, missing_cache="no-store"), SAMPLE)
        new = self.write("new.jsonl", StaticHost(self.files, permanent=False), SAMPLE)
        pair = ("pair", "--cases", self.cases, "--baseline", old, "--candidate", new)
        self.assertEqual(self.main(*pair), 1)
        self.assertEqual(self.main(*pair, "--accepted", accepted), 0)
        with self.assertRaisesRegex(ValueError, "different sets"):
            self.main("pair", "--cases", self.cases, "--baseline", good, "--candidate", new)
        with self.assertRaisesRegex(ValueError, "Unknown set"):
            self.main(*check, good, "--set", "smple")
        printed = self.printed.getvalue()
        self.assertIn("PASS: 0 unexplained, 0 accepted", printed)
        self.assertIn("unexplained status [routed-alias]", printed)
        self.assertIn("accepted    status [routed-alias]", printed)

    def test_a_fetch_result_must_be_whole_and_belong_to_the_case_file(self):
        self.main("cases", "--public", self.public, "--output", self.cases)
        host = StaticHost(self.files, missing_cache="no-store")
        good = self.write("good.jsonl", host, SWEEP)
        lines = good.read_text("utf-8").splitlines()

        def refused(name, kept, message):
            target = self.root / name
            target.write_text("\n".join(kept) + "\n", "utf-8")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                compare_hosting.load_rows(target)

        refused("unfinished", lines[:-1], "did not finish")
        refused("doubled", [*lines[:2], lines[1], *lines[2:]], "fetched twice")
        refused("short", [lines[0], *lines[2:]], "rows its own counts name")
        refused("two-metas", [lines[0], *lines], "unexpected or repeated 'meta'")
        refused("after-summary", [*lines, lines[1]], "unexpected or repeated 'row'")
        refused("unknown", [lines[0], '{"kind":"note"}', *lines[1:]], "unexpected or repeated")
        refused("not-rows", ['{"kind":"meta","schema":"other"}', lines[-1]], "not a fetch result")
        other = self.write("other.jsonl", host, SWEEP, digest="0" * 64)
        with self.assertRaisesRegex(ValueError, "different case file"):
            self.main("check", "--cases", self.cases, "--rows", other)

        self.cases.write_text(json.dumps({"schema": "other", "cases": []}), "utf-8")
        with self.assertRaisesRegex(ValueError, "not a case file"):
            compare_hosting.load_cases(self.cases)

    def test_a_recorded_inventory_must_match_the_folder_exactly(self):
        stale = inventory(self.files)
        stale["robots.txt"] = {**stale["robots.txt"], "sha256": "0" * 64}
        recorded = self.root / "stale.json"
        recorded.write_text(json.dumps(stale), "utf-8")
        with self.assertRaisesRegex(ValueError, "does not match the public folder"):
            self.main(
                "cases", "--public", self.public, "--inventory", recorded, "--output", self.cases
            )

    def test_redirects_prints_lines_and_rules_and_sees_every_file(self):
        self.assertEqual(
            self.main("redirects", "--public", self.public, "--host", "maimai.party"), 0
        )
        printed = json.loads(self.printed.getvalue())
        self.assertIn("/support.html /support 308", printed["redirect_lines"])
        self.assertEqual(len(printed["zone_rules"]), 4)
        (self.public / "support").write_bytes(b"clash")
        with self.assertRaisesRegex(ValueError, "same address"):
            self.main("redirects", "--public", self.public, "--host", "maimai.party")


if __name__ == "__main__":
    unittest.main()

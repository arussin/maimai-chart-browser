"""Finite recovery routes preserve presentation without trusting display identity."""

import hashlib
import json
import re
import unittest
from dataclasses import replace
from urllib.parse import parse_qs, unquote, urlsplit

from maimai_intelligence.browser_bundle import BrowserResourceReference, BrowserResources
from maimai_intelligence.recovery_policy import decide_chart_recovery
from maimai_intelligence.route_recovery import NOTICES, POLICY, prepare_route_recovery
from maimai_intelligence.seo import LOCALES, empty_permalinks, prepare_seo
from maimai_intelligence.serialization import canonical
from tests.test_seo import catalog


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def style_inputs():
    assets = {}

    def reference(raw, extension):
        sha = digest(raw)
        path = f"browser-resources/{sha}.{extension}"
        assets[path] = raw
        return BrowserResourceReference(path, sha, len(raw))

    script = b"export const fixture = true;"
    return BrowserResources(
        BrowserResourceReference("browser/fixture-FIXTURE0.js", digest(script), len(script)),
        reference(b"{}", "json"),
        reference(b"<main>Fixture</main>", "html"),
        reference(b'{"catalog":true}', "json"),
        reference(b"body{color:black}", "css"),
        reference(b'{"songs":{}}', "json"),
        reference(b".seo-document{display:block}", "css"),
    ), assets


class RecoveryPolicyTests(unittest.TestCase):
    def test_exact_identity_and_version_are_the_only_link_authority(self):
        decisions = decide_chart_recovery(
            ("canonical:日本語/STD:MASTER", "missing"),
            frozenset({"canonical:日本語/STD:MASTER", "same-title-different-id"}),
            "retained version + 日本語",
        )
        self.assertEqual(decisions[0].reason, "exact-baseline-chart")
        self.assertEqual(
            parse_qs(urlsplit(decisions[0].target).query),
            {
                "view": ["catalog"],
                "chart": ["canonical:日本語/STD:MASTER"],
                "version": ["retained version + 日本語"],
            },
        )
        self.assertIsNone(decisions[1].target)
        self.assertEqual(decisions[1].reason, "chart-absent-from-baseline")
        self.assertEqual(decide_chart_recovery((), frozenset(), "retained"), ())

    def test_invalid_or_mutable_identity_inputs_fail(self):
        for ids, baseline, version in (
            (["a"], frozenset(), "v"),
            ((), set(), "v"),
            (("a", "a"), frozenset(), "v"),
            (("",), frozenset(), "v"),
            ((1,), frozenset(), "v"),
            (("a\x7f",), frozenset(), "v"),
            (("a",), frozenset({"a\n"}), "v"),
            (("x" * 1025,), frozenset(), "v"),
            ((), frozenset(), ""),
            ((), frozenset(), None),
        ):
            with (
                self.subTest(ids=ids, baseline=baseline, version=version),
                self.assertRaises(ValueError),
            ):
                decide_chart_recovery(ids, baseline, version)


class RouteRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalog()
        self.prepared = prepare_seo(self.catalog)
        self.resources, self.styles = style_inputs()
        self.baseline = canonical(
            {
                "package": {"status": "research_preview"},
                "catalog": [{"chart_id": row["chart_id"]} for row in self.catalog["catalog"]],
            }
        )
        self.reference = {
            "version": "retained + 日本語",
            "sha256": digest(self.baseline),
            "path": f"catalogs/{digest(self.baseline)}.json",
        }

    def prepare(self, prepared=None, **kwargs):
        defaults = {
            "baseline_reference": self.reference,
            "baseline_catalog": self.baseline,
            "resources": self.resources,
            "resource_assets": self.styles,
            "candidate_inventory_sha256": "a" * 64,
            "baseline_inventory_sha256": "c" * 64,
        }
        return prepare_route_recovery(prepared or self.prepared, **{**defaults, **kwargs})

    def mutate_document(self, old, new):
        prepared = self.prepared
        record = prepared.emitted_routes[0]
        assets = dict(prepared.assets)
        assets[record.filename] = assets[record.filename].replace(old, new)
        records = (
            replace(record, html_sha256=digest(assets[record.filename])),
            *prepared.emitted_routes[1:],
        )
        return replace(prepared, assets=assets, emitted_routes=records)

    def test_only_the_approved_beacon_is_accepted_and_discarded(self):
        from maimai_intelligence.web_analytics import beacon_tag

        tag = beacon_tag("0" * 32)
        tagged = self.mutate_document(b"</body>", tag + b"</body>")
        self.assertEqual(self.prepare(tagged).assets, self.prepare().assets)
        for bad in (
            b'<script src="https://static.cloudflareinsights.com/beacon.min.js"></script>',
            tag.replace(b" defer", b" async"),
            tag.replace(b" defer", b" defer defer"),
            tag.replace(b" defer", b' defer="false"'),
            tag.replace(b"https://static.", b"https://other."),
            tag.replace(b"0" * 32, b"A" * 32),
            tag.replace(b'{"token":', b'{"extra": true, "token":'),
            tag.replace(b'{"token":', b'{"token": "bad", "token":'),
            tag.replace(b'{"token": "' + b"0" * 32 + b'"}', b'[["token", "' + b"0" * 32 + b'"]]'),
            tag.replace(b"></script>", b">alert(1)</script>"),
            tag.replace(b"<script", b"<div").replace(b"</script>", b"</div>"),
            tag + tag,
            tag.replace(b" defer", b"  defer"),
            tag.replace(b"></script>", b" />"),
            b'<script src="https://static.cloudflareinsights.com/BEACON.MIN.JS"></script>',
            b"<div>" + tag + b"</div>",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.prepare(self.mutate_document(b"</body>", bad + b"</body>"))
        with self.assertRaisesRegex(ValueError, "placement|directly under body"):
            self.prepare(self.mutate_document(b"</head>", tag + b"</head>"))
        # The recovery reader holds the release check's own boundary: the form Pages
        # inserts, a tag that is not the last thing in the body, and another spelling of
        # the closing tag are all refused.
        for bad in (
            b"<!-- Cloudflare Pages Analytics -->" + tag + b"<!-- Cloudflare Pages Analytics -->",
            tag + b"<p></p>",
            tag.replace(b"</script>", b"</SCRIPT>"),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.prepare(self.mutate_document(b"</body>", bad + b"</body>"))

    def test_tagged_public_plan_prepares_script_free_recovery(self):
        import tempfile
        from pathlib import Path

        from maimai_intelligence.lab import build_lab
        from maimai_intelligence.public_release import plan_public_release
        from tests.lab_fixture import write_package

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            preview = root / "preview"
            build_lab(write_package(root / "package"), preview, catalog_version="fixture-v1")
            plan = plan_public_release(
                preview, preserve_web_analytics=True, web_analytics_token="0" * 32
            )
            recovered = self.prepare(plan.prepared_seo)
            self.assertTrue(recovered.assets)
            for name, raw in recovered.assets.items():
                if name.endswith(".html"):
                    self.assertNotIn(b"<script", raw)
                    self.assertNotIn(b"beacon.min.js", raw)

    def test_emitted_routes_are_exact_and_do_not_include_historical_ledger_entries(self):
        ledger = empty_permalinks()
        ledger["songs"]["absent"] = "historical-song"
        prepared = prepare_seo(self.catalog, previous=ledger)
        self.assertEqual(len(prepared.emitted_routes), 7 * len(LOCALES))
        self.assertEqual({record.locale for record in prepared.emitted_routes}, set(LOCALES))
        for record in prepared.emitted_routes:
            self.assertEqual(record.filename, unquote(record.path[1:]) + "index.html")
            self.assertEqual(record.html_sha256, digest(prepared.assets[record.filename]))
            self.assertNotIn("historical-song", record.path)
            self.assertEqual(len(record.chart_ids), 4 if record.kind == "song" else 0)
        self.assertEqual(
            set(self.prepare(prepared).assets), {r.filename for r in prepared.emitted_routes}
        )

    def test_ordinary_and_static_fixture_inventories_match_reviewed_bytes(self):
        # Song-discovery review compared all bytes against production 30de8cd:
        # only titles/descriptions change in 25 fictional song documents, in
        # both ordinary and recovery inventories. Routes, bodies, chart recovery
        # decisions and version documents remain identical (see SEO validation).
        # Compare the complete historical inventory after removing ONLY this
        # audit's new icon/social head tags. Bodies, routes, catalogs and every
        # other byte must still match the previously reviewed fixtures.
        def inventory_digest(assets):
            normalized = {}
            for name, raw in sorted(assets.items()):
                if name.endswith(".html"):
                    head, separator, body = raw.partition(b"</head>")
                    head = head.replace(
                        b'<link rel="icon" href="/favicon.ico" sizes="16x16 32x32 48x48">', b""
                    )
                    head = re.sub(
                        rb'<meta (?:property="og:[^"]+"|name="twitter:[^"]+") '
                        rb'content="[^"]*">\n?',
                        b"",
                        head,
                    )
                    raw = head + separator + body
                normalized[name] = digest(raw)
            return digest(canonical(normalized))

        self.assertEqual(
            inventory_digest(self.prepared.assets),
            "a5b1b231d03fc9c563d6560a5357f74e01821e61cfbc3189634a36ed9d64453b",
        )
        self.assertEqual(
            inventory_digest(self.prepare().assets),
            "d6000e3a83657b0ca0f08b6e86cb8d056b17d4f469170bec479402f9e2f737ec",
        )
        data = json.loads(self.baseline)
        data["catalog"] = data["catalog"][1:]
        raw = canonical(data)
        reference = {
            **self.reference,
            "sha256": digest(raw),
            "path": f"catalogs/{digest(raw)}.json",
        }
        self.assertEqual(
            inventory_digest(
                self.prepare(baseline_catalog=raw, baseline_reference=reference).assets
            ),
            "5d359b5ad8c9c7950b0fad2b1790f04d8459032ec92dd8c2522a48c35ddd59c6",
        )

    def test_recovery_accepts_only_the_reviewed_brand_link_and_social_properties(self):
        for raw in self.prepare().assets.values():
            self.assertIn(b'href="/favicon.ico"', raw)
            self.assertIn(b'property="og:image" content="https://maimai.party/og-image.png"', raw)
        for old, new in (
            (b'href="/favicon.ico"', b'href="https://unreviewed.example/icon.ico"'),
            (b'property="og:image"', b'property="og:unreviewed"'),
        ):
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.prepare(self.mutate_document(old, new))

    def test_static_recovery_removes_application_module_preloads(self):
        prepared = self.mutate_document(
            b"</head>",
            b'<link rel="modulepreload" data-maimai-modulepreload '
            b'href="/browser/application-FIXTURE.js">'
            b'<link rel="modulepreload" href="/browser/shared-FIXTURE.js"></head>',
        )
        recovered = self.prepare(prepared)
        self.assertEqual(dict(recovered.assets), dict(self.prepare().assets))
        self.assertTrue(all(b"modulepreload" not in body for body in recovered.assets.values()))

    def test_all_locales_are_finite_static_and_keep_public_presentation(self):
        result = self.prepare()
        self.assertEqual(result, self.prepare())
        self.assertEqual(result.evidence_sha256, digest(result.evidence))
        with self.assertRaises(TypeError):
            result.assets["unexpected"] = b""
        for document in result.documents:
            text = document.content.decode()
            locale = document.path.split("/")[1]
            self.assertIn(NOTICES[locale], text)
            self.assertIn(
                '<meta name="maimai-route-recovery" content="static-v1" data-path="'
                + document.path
                + '">',
                text,
            )
            self.assertIn('name="robots" content="noindex"', text)
            self.assertIn(POLICY.replace("'", "&#x27;"), text)
            self.assertIn('class="seo-document"', text)
            self.assertIn('rel="canonical"', text)
            self.assertEqual(text.count('rel="alternate"'), len(LOCALES) + 1)
            self.assertEqual(text.count('integrity="sha256-'), 2)
            for forbidden in (
                "<script",
                "<input",
                "<label",
                "data-song-binding",
                'browser-resources"',
                "data-open-browser",
                "data-seo-intl",
                "data-seo-jp",
                "lang=",
                "release=",
            ):
                # The HTML lang attribute remains for localization; query lang= does not.
                if forbidden == "lang=":
                    self.assertNotIn("&amp;lang=", text)
                else:
                    self.assertNotIn(forbidden, text)
            if "/songs/" in document.path:
                self.assertEqual(text.count('<tr id="chart-'), 4)
                self.assertIn('data-seo-page="song"', text)
                self.assertIn("version=retained+%2B+%E6%97%A5%E6%9C%AC%E8%AA%9E", text)
            else:
                self.assertIn('data-seo-page="version"', text)
                self.assertEqual(text.count("<li>"), 5)
                self.assertNotIn(" hidden", text)
                self.assertNotIn("?view=catalog", text)
        self.assertTrue(
            any("%E6%97%A5" in d.path and "日本" in d.filename for d in result.documents)
        )

    def test_missing_baseline_charts_remain_public_without_invented_mappings(self):
        absent = self.catalog["catalog"][0]["chart_id"]
        data = json.loads(self.baseline)
        data["catalog"] = [row for row in data["catalog"] if row["chart_id"] != absent]
        raw = canonical(data)
        reference = {
            **self.reference,
            "sha256": digest(raw),
            "path": f"catalogs/{digest(raw)}.json",
        }
        result = self.prepare(baseline_catalog=raw, baseline_reference=reference)
        evidence = json.loads(result.evidence)
        decisions = [d for row in evidence["documents"] for d in row["decisions"]]
        missing = [d for d in decisions if d["chart_id"] == absent]
        self.assertEqual(len(missing), len(LOCALES))
        self.assertTrue(
            all(
                d["target"] is None and d["reason"] == "chart-absent-from-baseline" for d in missing
            )
        )
        self.assertTrue(
            any(
                b'data-recovery-reason="chart-absent-from-baseline"' in d.content
                for d in result.documents
            )
        )

    def test_candidate_baseline_and_styles_bind_evidence_identity(self):
        original = self.prepare()
        changed = self.prepare(candidate_inventory_sha256="b" * 64)
        self.assertNotEqual(original.evidence_sha256, changed.evidence_sha256)
        self.assertEqual(original.documents, changed.documents)
        changed_baseline = self.prepare(baseline_inventory_sha256="d" * 64)
        self.assertNotEqual(original.evidence_sha256, changed_baseline.evidence_sha256)
        self.assertEqual(original.documents, changed_baseline.documents)
        self.assertEqual(changed_baseline.baseline_inventory_sha256, "d" * 64)
        evidence = json.loads(original.evidence)
        self.assertEqual(evidence["baseline_catalog"], self.reference)
        self.assertEqual(evidence["candidate_inventory_sha256"], "a" * 64)
        self.assertEqual(evidence["baseline_inventory_sha256"], "c" * 64)
        self.assertEqual(len(evidence["styles"]), 2)
        for document, row in zip(original.documents, evidence["documents"], strict=True):
            self.assertEqual(row["original_sha256"], document.original_sha256)
            self.assertEqual(row["sha256"], digest(document.content))
            self.assertEqual(row["bytes"], len(document.content))

    def test_stale_route_source_or_route_set_is_rejected(self):
        record = self.prepared.emitted_routes[0]
        for prepared in (
            replace(self.prepared, assets={**self.prepared.assets, record.filename: b"tampered"}),
            replace(
                self.prepared,
                assets={k: v for k, v in self.prepared.assets.items() if k != record.filename},
            ),
            replace(self.prepared, emitted_routes=self.prepared.emitted_routes[1:]),
            replace(self.prepared, emitted_routes=(record, *self.prepared.emitted_routes)),
            replace(
                self.prepared,
                assets={**self.prepared.assets, "en/songs/unrecorded/index.html": b"extra"},
            ),
            replace(
                self.prepared,
                emitted_routes=(
                    replace(record, path="/jp/songs/wrong/"),
                    *self.prepared.emitted_routes[1:],
                ),
            ),
        ):
            with (
                self.subTest(prepared=prepared.emitted_routes[0].path),
                self.assertRaises(ValueError),
            ):
                self.prepare(prepared)

    def test_invalid_baseline_reference_bytes_and_duplicate_ids_fail(self):
        for overrides in (
            {"baseline_catalog": self.baseline + b" "},
            {"baseline_reference": {**self.reference, "path": "catalogs/wrong.json"}},
            {"baseline_integration": b"{}"},
            {"candidate_inventory_sha256": "not-a-digest"},
            {"candidate_inventory_sha256": None},
            {"baseline_inventory_sha256": "not-a-digest"},
            {"baseline_inventory_sha256": None},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.prepare(**overrides)
        for rows in ([{"chart_id": "same"}, {"chart_id": "same"}], [{"chart_id": 1}], {}):
            raw = canonical({"package": {"status": "research_preview"}, "catalog": rows})
            with self.assertRaises(ValueError):
                self.prepare(
                    baseline_catalog=raw,
                    baseline_reference={
                        **self.reference,
                        "sha256": digest(raw),
                        "path": f"catalogs/{digest(raw)}.json",
                    },
                )

    def test_missing_tampered_or_mutable_css_is_rejected(self):
        for resources, styles in (
            (self.resources, {}),
            (self.resources, {**self.styles, self.resources.styles.path: b"tampered"}),
            (replace(self.resources, seoStyle=None), self.styles),
            (
                replace(
                    self.resources,
                    styles=replace(self.resources.styles, path="challenge-review.css"),
                ),
                self.styles,
            ),
        ):
            with self.subTest(resources=resources), self.assertRaises(ValueError):
                self.prepare(resources=resources, resource_assets=styles)

    def test_song_version_facts_keep_exact_routes_and_hide_international_fallback(self):
        recovered = self.prepare()
        for document in recovered.documents:
            html = document.content.decode()
            self.assertNotIn('<a hidden href="/">', html)
            if document.path.split("/")[2] == "songs":
                self.assertIn("<dd><span><a href=", html)
                self.assertIn("<span hidden><a href=", html)
                self.assertIn("Japan release</a>", html)
                self.assertIn("International release</a>", html)
                self.assertNotIn("<ul>", html)

    def test_version_presentation_rejects_unknown_or_contradictory_markup(self):
        for old, new in (
            (b"<dd data-seo-version-links>", b'<dd data-seo-version-links="unexpected">'),
            (b"<dd data-seo-version-links>", b"<div data-seo-version-links>"),
            (
                b'<span data-seo-jp-visible="true" data-seo-intl-visible="false">',
                b'<span data-seo-jp-visible="true" data-seo-intl-visible="true">',
            ),
            (
                b'<span data-seo-jp-visible="true" data-seo-intl-visible="false">',
                b'<span data-seo-jp-visible="true" data-seo-intl-visible="false" hidden>',
            ),
            (b"</main>", b"<span>Unreviewed</span></main>"),
        ):
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.prepare(self.mutate_document(old, new))

    def test_scripts_are_removed_even_when_not_the_application_entry(self):
        changed = self.mutate_document(
            b"</head>",
            b'<script type="application/json">{"public":true}</script>'
            b"<script>window.bad=true</script></head>",
        )
        self.assertTrue(all(b"<script" not in d.content for d in self.prepare(changed).documents))

    def test_new_interactions_or_changed_chart_links_need_explicit_review(self):
        for old, new in (
            (b"</main>", b"<button>Unexpected</button></main>"),
            (b'<main id="seo-content"', b'<main onclick="alert(1)" id="seo-content"'),
            (b'<input type="checkbox" data-seo-international>', b'<input type="text">'),
            (b"chart=song%3Afive%3ASTD%3ABASIC", b"chart=unreviewed"),
            (
                b'<tr id="chart-song%3Afive%3ASTD%3AMASTER">',
                b'<tr id="chart-song%3Afive%3ASTD%3ABASIC">',
            ),
            (b"/seo-pages.css", b"https://unreviewed.example/style.css"),
            (b"</head>", b'<meta http-equiv="refresh" content="0;url=/"></head>'),
        ):
            changed = self.mutate_document(old, new)
            self.assertTrue(changed.assets != self.prepared.assets, new)
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.prepare(changed)

    def test_extracted_tag_boundaries_keep_rejecting_unreviewed_markup(self):
        for old, new in (
            (b'<main id="seo-content"', b'<main id="seo-content" id="duplicate"'),
            (b'<main id="seo-content"', b'<main style="color:red" id="seo-content"'),
            (b'class="check international-data-option"', b'class="unexpected-control"'),
            (b"</main>", b'<input type="checkbox" data-seo-international></main>'),
            (b"</head>", b'<link rel="stylesheet" href="/seo-pages.css"></head>'),
            (b"</head>", b'<link rel="preload" href="/"></head>'),
            (b"</main>", b'<a href="https://unexpected.invalid/">Unexpected</a></main>'),
            (b"</main>", b'<img src="https://unexpected.invalid/image.webp"></main>'),
            (b'data-seo-page="song"', b'data-seo-page="version"'),
            (b'data-locale="en"', b'data-locale="fr"'),
            (b"</main>", b"<template>hidden markup</template></main>"),
        ):
            changed = self.mutate_document(old, new)
            self.assertNotEqual(changed.assets, self.prepared.assets, new)
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.prepare(changed)

    def test_reader_limit_and_duplicate_chart_records_are_enforced(self):
        record = self.prepared.emitted_routes[0]
        with self.assertRaises(ValueError):
            self.prepare(
                replace(
                    self.prepared,
                    assets={**self.prepared.assets, record.filename: b"x" * (2 * 1024 * 1024 + 1)},
                )
            )
        with self.assertRaises(ValueError):
            self.prepare(
                replace(
                    self.prepared,
                    emitted_routes=(
                        replace(record, chart_ids=(*record.chart_ids, record.chart_ids[0])),
                        *self.prepared.emitted_routes[1:],
                    ),
                )
            )


if __name__ == "__main__":
    unittest.main()

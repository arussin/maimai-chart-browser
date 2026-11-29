"""Alternative page addresses, redirect lines and zone rules come from the file list."""

import re
import unittest

from maimai_intelligence import public_routes, seo
from maimai_intelligence.hosting_addresses import (
    ALIAS_BLOCK_END,
    ALIAS_BLOCK_START,
    MAX_STATIC_REDIRECTS,
    PageAddress,
    address,
    compose_redirects,
    missing_address_header_rule,
    page_addresses,
    redirect_lines,
    split_redirects,
    zone_redirect_rules,
)
from maimai_intelligence.route_model import valid_permalink_slug

ROUTES = public_routes.ROUTE_MODEL
PATH = "http.request.uri.path"
HOST = "maimai.party"

# What production (Cloudflare Pages) answered 308 for, and where to. Recorded from single
# requests on November 28, 2026 and the 2,513-case sample of November 29, 2026; written out
# here by hand so the model is held to observations, not to itself.
OBSERVED_ON_PRODUCTION = {
    "/index.html": "/",
    "/index": "/",
    "/index/": "/",
    "/support.html": "/support",
    "/support/": "/support",
    "/support-return.html": "/support-return",
    "/support-return/": "/support-return",
    "/browser-shell.html": "/browser-shell",
    "/browser-shell/": "/browser-shell",
    "/404.html": "/404",
    "/404/": "/404",
    "/player-import-help.zh-Hans.html": "/player-import-help.zh-Hans",
    "/player-import-help.zh-Hans/": "/player-import-help.zh-Hans",
    "/lab": "/lab/",
    "/lab/index.html": "/lab/",
    "/lab/index": "/lab/",
    "/lab/index/": "/lab/",
    "/browser-resources/abc.html": "/browser-resources/abc",
    "/browser-resources/abc/": "/browser-resources/abc",
    "/en/songs/fixture-000000000001": "/en/songs/fixture-000000000001/",
    "/en/songs/fixture-000000000001/index.html": "/en/songs/fixture-000000000001/",
    "/en/songs/fixture-000000000001/index": "/en/songs/fixture-000000000001/",
    "/en/songs/fixture-000000000001/index/": "/en/songs/fixture-000000000001/",
}
OBSERVED_FILES = (
    "index.html",
    "support.html",
    "support-return.html",
    "browser-shell.html",
    "404.html",
    "player-import-help.zh-Hans.html",
    "lab/index.html",
    "browser-resources/abc.html",
    "en/songs/fixture-000000000001/index.html",
)


def simulate(rules, method, path, host=HOST):
    """Answer one request the way the generated rules read: the first match redirects."""
    for rule in rules:
        # The folder list ends '")) and ', and what follows is the rule's own condition.
        scope, _, condition = rule.expression[1:-1].rpartition('")) and ')
        scope += '")'
        if re.match(r'http\.host eq "([^"]+)"', scope).group(1) != host:
            return None
        methods = re.search(r"http\.request\.method in \{([^}]*)\}", scope).group(1).split()
        if f'"{method}"' not in methods:
            return None
        prefixes = re.findall(rf'starts_with\({re.escape(PATH)}, "([^"]+)"\)', scope)
        if not any(path.startswith(prefix) for prefix in prefixes):
            return None
        suffix = re.fullmatch(rf'ends_with\({re.escape(PATH)}, "([^"]+)"\)', condition)
        if suffix:
            if not path.endswith(suffix.group(1)):
                continue
            cut = re.search(rf"substring\({re.escape(PATH)}, 0, (-\d+)\)", rule.target)
            return rule.status_code, path[: int(cut.group(1))]
        expected = f'not ends_with({PATH}, "/") and not {PATH} contains "."'
        if condition != expected or rule.target != f'concat("https://", http.host, {PATH}, "/")':
            raise AssertionError(f"Unrecognized rule: {rule}")
        if not path.endswith("/") and "." not in path:
            return rule.status_code, path + "/"
    return None


class PageAddressTests(unittest.TestCase):
    def test_each_page_shape_lists_every_form_a_static_host_redirects(self):
        pages = {
            page.filename: page
            for page in page_addresses(
                [
                    "index.html",
                    "support.html",
                    "player-import-help.zh-Hans.html",
                    "lab/index.html",
                    "browser-resources/abc.html",
                    "en/songs/日本語-000000000001/index.html",
                    "robots.txt",
                    "media/cover.webp",
                ],
                ROUTES,
            )
        }
        self.assertEqual(
            pages["index.html"],
            PageAddress("index.html", "/", ("/index.html", "/index", "/index/"), False),
        )
        self.assertEqual(
            pages["support.html"],
            PageAddress("support.html", "/support", ("/support.html", "/support/"), False),
        )
        self.assertEqual(
            pages["lab/index.html"],
            PageAddress(
                "lab/index.html",
                "/lab/",
                ("/lab", "/lab/index.html", "/lab/index", "/lab/index/"),
                False,
            ),
        )
        song = pages["en/songs/日本語-000000000001/index.html"]
        self.assertTrue(song.routed)
        self.assertEqual(song.canonical, ROUTES.path("en", "songs", "日本語-000000000001"))
        self.assertEqual(song.aliases[0], song.canonical[:-1])
        self.assertEqual(len(song.aliases), 4)
        self.assertNotIn("robots.txt", pages)
        self.assertEqual(address("media/a b.webp"), "/media/a%20b.webp")

    def test_the_forms_production_was_seen_to_redirect_are_exactly_the_ones_listed(self):
        pages = page_addresses(OBSERVED_FILES, ROUTES)
        listed = {alias: page.canonical for page in pages for alias in page.aliases}
        self.assertEqual(listed, OBSERVED_ON_PRODUCTION)

    def test_two_files_claiming_one_address_are_refused(self):
        for names in (
            ["support.html", "support/index.html"],
            ["support.html", "support"],
            ["lab/index.html", "lab"],
            ["lab/index.html", "lab/index"],
            ["index.html", "index"],
            ["a.html", "a.html/index.html"],
        ):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, "same address"):
                page_addresses(names, ROUTES)
        for names in (["index.html", ".html"], ["d/index.html", "d/.html"]):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, "no page name"):
                page_addresses(names, ROUTES)
        # Other files under a flat page's name are not a second claim on its address.
        self.assertEqual(len(page_addresses(["support.html", "support/logo.svg"], ROUTES)), 1)

    def test_only_routed_pages_may_sit_in_a_routed_folder(self):
        # The zone rules answer every address there as a routed page, so anything else
        # would loop or become unreachable.
        for name in (
            "en/songs/about.html",
            "en/songs/index.html",
            "en/songs/index/index.html",
            "ko/versions/a/b/index.html",
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "routed folder"):
                page_addresses([name], ROUTES)
        self.assertEqual(len(page_addresses(["en/about.html", "en/songs/a/x.json"], ROUTES)), 1)

    def test_redirect_lines_cover_every_unrouted_alias_and_no_routed_page(self):
        pages = page_addresses(
            ["index.html", "404.html", "lab/index.html", "en/versions/v-000000000001/index.html"],
            ROUTES,
        )
        self.assertEqual(
            redirect_lines(pages),
            (
                "/404.html /404 308",
                "/404/ /404 308",
                "/index.html / 308",
                "/index / 308",
                "/index/ / 308",
                "/lab /lab/ 308",
                "/lab/index.html /lab/ 308",
                "/lab/index /lab/ 308",
                "/lab/index/ /lab/ 308",
            ),
        )
        encoded = redirect_lines(page_addresses(["日本.html"], ROUTES))
        self.assertEqual(encoded[0], "/%E6%97%A5%E6%9C%AC.html /%E6%97%A5%E6%9C%AC 308")
        too_many = [f"page-{number}.html" for number in range(MAX_STATIC_REDIRECTS // 2 + 1)]
        with self.assertRaisesRegex(ValueError, "exceed the limit"):
            redirect_lines(page_addresses(too_many, ROUTES))
        with self.assertRaisesRegex(ValueError, "cannot be written safely"):
            redirect_lines(page_addresses(["x" * 600 + ".html"], ROUTES))


class RedirectFileTests(unittest.TestCase):
    KEPT = "/songs/* /en/songs/:splat 301\n/en/songs/old/ /en/songs/new/ 301\n"
    LINES = ("/index.html / 308", "/support/ /support 308")

    def test_the_generated_block_goes_first_and_comes_back_out_unchanged(self):
        text = compose_redirects(self.KEPT, self.LINES)
        self.assertEqual(
            text,
            f"{ALIAS_BLOCK_START}\n/index.html / 308\n/support/ /support 308\n"
            f"{ALIAS_BLOCK_END}\n{self.KEPT}",
        )
        self.assertEqual(split_redirects(text), (self.LINES, self.KEPT))
        self.assertEqual(split_redirects(self.KEPT), (None, self.KEPT))
        self.assertEqual(compose_redirects(self.KEPT, None), self.KEPT)
        self.assertEqual(split_redirects(compose_redirects("", ())), ((), ""))
        # The hand-kept part follows the block byte for byte, final line ending or not.
        for rest in ("/a /b 301", "/a /b 301\n", "\n# note\n/a /b 301\n\n"):
            composed = compose_redirects(rest, self.LINES)
            self.assertEqual(split_redirects(composed), (self.LINES, rest))
            self.assertTrue(composed.endswith(ALIAS_BLOCK_END + "\n" + rest))
        # Both markers are comments to the host.
        self.assertTrue(ALIAS_BLOCK_START.startswith("# ") and ALIAS_BLOCK_END.startswith("# "))

    def test_a_damaged_or_doubled_block_is_refused(self):
        text = compose_redirects(self.KEPT, self.LINES)
        for damaged in (
            text.replace(ALIAS_BLOCK_END + "\n", ""),
            text.replace(ALIAS_BLOCK_START + "\n", ""),
            self.KEPT + text,
            text + ALIAS_BLOCK_END + "\n",
        ):
            with self.subTest(damaged=damaged[:40]), self.assertRaisesRegex(ValueError, "damaged"):
                split_redirects(damaged)
        with self.assertRaisesRegex(ValueError, "already holds a generated block"):
            compose_redirects(text, self.LINES)

    def test_markers_must_be_exact_lines_with_lf_endings(self):
        text = compose_redirects(self.KEPT, self.LINES)
        for damaged in (
            text.replace("\n", "\r\n"),
            text.replace(ALIAS_BLOCK_START, " " + ALIAS_BLOCK_START),
            text.replace(ALIAS_BLOCK_END, ALIAS_BLOCK_END + " "),
            text.replace(ALIAS_BLOCK_END, ALIAS_BLOCK_END + "\r"),
            ALIAS_BLOCK_END + "\n" + ALIAS_BLOCK_START + "\n",
            text + text,
        ):
            with self.subTest(damaged=damaged[:40]), self.assertRaisesRegex(ValueError, "damaged"):
                split_redirects(damaged)
        self.assertEqual(split_redirects(""), (None, ""))
        self.assertEqual(split_redirects("/a /b 301\r\n"), (None, "/a /b 301\r\n"))
        # The block ending the file, with or without a last line ending, leaves nothing over.
        bare = f"{ALIAS_BLOCK_START}\n/a /b 308\n{ALIAS_BLOCK_END}"
        self.assertEqual(split_redirects(bare), (("/a /b 308",), ""))
        self.assertEqual(split_redirects(bare + "\n"), (("/a /b 308",), ""))

    def test_only_plain_exact_lines_may_be_generated(self):
        for line in (
            "/a /b",
            "/a  /b 308",
            " /a /b 308",
            "/a\t/b\t308",
            "/a /b 308\n/c /d 308",
            "/a/* /b/:splat 308",
            "/a/:name /b 308",
            "a /b 308",
            "/a /b permanent",
            ALIAS_BLOCK_END,
            "# comment",
            "",
        ):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "Not a generated"):
                compose_redirects(self.KEPT, (line,))

    def test_a_generated_line_may_not_answer_before_a_wildcard_line(self):
        # /songs/about would be answered by /songs/* today; a static line above it would
        # take that request away without anyone deciding so.
        for line, pattern in (
            ("/songs/about.html /songs/about 308", "/songs/*"),
            ("/songs/ /songs 308", "/songs/*"),
            ("/item/7/ /item/7 308", "/item/:id/"),
        ):
            kept = f"{pattern} /en/songs/:splat 301\n"
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "wildcard line"):
                compose_redirects(kept, (line,))
        compose_redirects("/songs/* /en/songs/:splat 301\n", ("/songs /en/songs/ 308",))

    def test_repeated_sources_and_too_many_lines_are_refused(self):
        with self.assertRaisesRegex(ValueError, "written twice"):
            compose_redirects("/index.html /elsewhere 301\n", self.LINES)
        with self.assertRaisesRegex(ValueError, r"written twice: \['/a'\]"):
            compose_redirects("", ("/a /b 308", "/a /c 308"))
        many = tuple(f"/page-{number} /target 308" for number in range(MAX_STATIC_REDIRECTS))
        compose_redirects("/songs/* /en/songs/:splat 301\n# a comment\n", many)
        with self.assertRaisesRegex(ValueError, "exceed the limits"):
            compose_redirects("/one /more 301\n", many)
        wild = "".join(f"/w{number}/* /t/:splat 301\n" for number in range(101))
        with self.assertRaisesRegex(ValueError, "exceed the limits"):
            compose_redirects(wild, ())

    def test_line_length_and_line_endings_hold_for_the_whole_file(self):
        # Two 100-character non-Latin slugs make a redirect the host would not accept.
        long_slug = "/en/songs/" + "%E6%97%A5" * 100 + "/"
        ledger = f"{long_slug} {long_slug} 301\n"
        self.assertGreater(len(ledger), 1000)
        with self.assertRaisesRegex(ValueError, "longer than the host accepts"):
            compose_redirects(ledger, self.LINES)
        exact = "/a " + "/" + "b" * 992 + " 301"
        self.assertEqual(len(exact), 1000)
        compose_redirects(exact + "\n", self.LINES)
        with self.assertRaisesRegex(ValueError, "longer than the host accepts"):
            compose_redirects("/a /" + "b" * 993 + " 301\n", self.LINES)
        with self.assertRaisesRegex(ValueError, "longer than the host accepts"):
            compose_redirects("", ("/x /" + "y" * 1000 + " 308",))
        with self.assertRaisesRegex(ValueError, "LF line endings"):
            compose_redirects("/a /b 301\r\n", self.LINES)
        # Without a block the file is returned exactly as it was given.
        self.assertEqual(
            compose_redirects("/a /b 301\r\n" + ledger, None), "/a /b 301\r\n" + ledger
        )


class ZoneRuleTests(unittest.TestCase):
    def setUp(self):
        self.rules = zone_redirect_rules(HOST, ROUTES)

    def test_rules_are_scoped_to_one_host_two_methods_and_every_routed_folder(self):
        self.assertEqual(
            [rule.ref for rule in self.rules],
            ["page_index_html", "page_index_slash", "page_index", "page_trailing_slash"],
        )
        for rule in self.rules:
            self.assertEqual((rule.status_code, rule.preserve_query_string), (308, True))
            self.assertTrue(rule.expression.startswith(f'(http.host eq "{HOST}" and '))
            self.assertIn('http.request.method in {"GET" "HEAD"}', rule.expression)
            self.assertTrue(rule.target.startswith('concat("https://", http.host, '))
            self.assertNotIn("matches", rule.expression)  # the paid regular-expression operator
            self.assertLess(len(rule.expression), 4096)
            for locale in ROUTES.locales:
                for kind in ROUTES.kinds:
                    self.assertIn(f'starts_with({PATH}, "/{locale}/{kind}/")', rule.expression)
        for host in ("", "maimai.party/x", 'a"b', "a b", "Maimai.party", "maimai.party:443"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                zone_redirect_rules(host, ROUTES)
        for host in ("localhost", "maimai.party\n", "-a.example", "a..example"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                zone_redirect_rules(host, ROUTES)

    def test_the_header_rule_gives_every_missing_address_on_one_host_no_store(self):
        rule = missing_address_header_rule(HOST)
        self.assertEqual(
            (rule.ref, rule.expression, rule.header, rule.value),
            (
                "missing_address_no_store",
                '(http.host eq "maimai.party" and http.response.code eq 404)',
                "Cache-Control",
                "no-store",
            ),
        )
        self.assertTrue(rule.description)
        for host in ("", 'a"b', "Maimai.party", "maimai.party:443", "localhost", "a..example"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                missing_address_header_rule(host)

    def test_every_alias_of_a_routed_page_reaches_its_canonical_address(self):
        slugs = ("fixture-000000000001", "日本語-000000000002", "my-index", "index-000000000003")
        names = [
            f"{locale}/{kind}/{slug}/index.html"
            for locale in ROUTES.locales
            for kind in ROUTES.kinds
            for slug in slugs
        ]
        pages = page_addresses(names, ROUTES)
        self.assertEqual(len(pages), len(names))
        for page in pages:
            self.assertTrue(page.routed)
            self.assertIsNone(simulate(self.rules, "GET", page.canonical))
            for alias in page.aliases:
                for method in ("GET", "HEAD"):
                    self.assertEqual(simulate(self.rules, method, alias), (308, page.canonical))
                self.assertIsNone(simulate(self.rules, "POST", alias))
                self.assertIsNone(simulate(self.rules, "GET", alias, host="www.maimai.party"))

    def test_other_addresses_are_left_to_the_static_host(self):
        for path in (
            "/",
            "/support",
            "/lab",
            "/media/cover",
            "/en/",
            "/en/other/page",
            "/en/songs/fixture-000000000001/data.json",
            "/en/songs/fixture-000000000001/",
            "/en/songs/fixture-000000000001.html",
        ):
            self.assertIsNone(simulate(self.rules, "GET", path), path)

    def test_the_known_costs_of_the_rules_are_on_record(self):
        # Each of these is redirected although no page answers the target. They are the
        # price of answering 308 without a line per page, and need the owner's acceptance.
        for path, target in (
            ("/en/songs/absent", "/en/songs/absent/"),
            ("/en/songs/absent/index.html", "/en/songs/absent/"),
            ("/en/songs/index.html", "/en/songs/"),
            ("/en/songs/absent/extra", "/en/songs/absent/extra/"),
            ("/en/songs/fixture-000000000001//index.html", "/en/songs/fixture-000000000001//"),
        ):
            self.assertEqual(simulate(self.rules, "GET", path), (308, target), path)

    def test_the_rules_depend_on_a_reserved_slug(self):
        self.assertFalse(valid_permalink_slug("index"))
        for slug in ("Index", "index-1", "indexes", "my-index"):
            self.assertTrue(valid_permalink_slug(slug), slug)
        self.assertIsNone(ROUTES.parse_path("/en/songs/index/"))
        self.assertIsNone(ROUTES.parse_filename("en/songs/index/index.html"))
        ledger = {"schema_version": "maimai-permalinks-1", "versions": {}, "redirects": {}}
        self.assertTrue(seo.validate_permalinks({**ledger, "songs": {"a": "index-1"}}))
        with self.assertRaisesRegex(ValueError, "Invalid permalink identity or slug"):
            seo.validate_permalinks({**ledger, "songs": {"a": "index"}})


if __name__ == "__main__":
    unittest.main()

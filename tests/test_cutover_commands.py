"""The cutover's zone requests and the checks of what the zone reads back. Files only."""

import argparse
import copy
import io
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from scripts import cutover_commands as cutover

# Fictional identifiers in the form Cloudflare gives them.
ZONE = "0" * 31 + "2"
REDIRECTS = "0" * 31 + "3"
HEADERS = "0" * 31 + "4"
FIREWALL = "0" * 31 + "5"
P = "http.request.uri.path"
# Written out, not taken from the tool: the ten folders in the order they were tested.
FOLDERS = " or ".join(
    f'starts_with({P}, "/{language}/{kind}/")'
    for language in ("en", "ja", "ko", "zh-hans", "id")
    for kind in ("songs", "versions")
)
SCOPE = f'http.host eq "maimai.party" and http.request.method in {{"GET" "HEAD"}} and ({FOLDERS})'
REDIRECT_RULES = (
    (
        "Page address ending /index.html to its folder",
        f'ends_with({P}, "/index.html")',
        f'concat("https://", http.host, substring({P}, 0, -10))',
    ),
    (
        "Page address ending /index/ to its folder",
        f'ends_with({P}, "/index/")',
        f'concat("https://", http.host, substring({P}, 0, -6))',
    ),
    (
        "Page address ending /index to its folder",
        f'ends_with({P}, "/index")',
        f'concat("https://", http.host, substring({P}, 0, -5))',
    ),
    (
        "Page address without its trailing slash",
        f'not ends_with({P}, "/") and not {P} contains "."',
        f'concat("https://", http.host, {P}, "/")',
    ),
)


def redirect_body(description, condition, target):
    """The request body that added a redirect rule on November 29, 2026."""
    return {
        "action": "redirect",
        "action_parameters": {
            "from_value": {
                "status_code": 308,
                "target_url": {"expression": target},
                "preserve_query_string": True,
            }
        },
        "expression": f"({SCOPE} and {condition})",
        "description": description,
        "enabled": True,
    }


REDIRECT_BODIES = [redirect_body(*rule) for rule in REDIRECT_RULES]
HEADER_BODY = {
    "action": "rewrite",
    "action_parameters": {"headers": {"Cache-Control": {"operation": "set", "value": "no-store"}}},
    "expression": '(http.host eq "maimai.party" and http.response.code eq 404)',
    "description": "A missing address is never stored",
    "enabled": True,
}
ROUTE_BODY = {"pattern": "maimai.party/*", "script": "maimai-party-site"}


def identifier(number):
    return f"{number:032x}"


def stored(body, number):
    """A rule as Cloudflare returns it: what was sent, plus what it adds."""
    return {
        **copy.deepcopy(body),
        "id": identifier(number),
        "ref": identifier(number),
        "version": "1",
        "last_updated": "2026-12-01T11:59:00.000000Z",
    }


WWW_RULE = stored(
    {
        "action": "redirect",
        "action_parameters": {
            "from_value": {
                "preserve_query_string": True,
                "status_code": 301,
                "target_url": {"expression": f'concat("https://maimai.party", {P})'},
            }
        },
        "description": "www to apex",
        "enabled": True,
        "expression": '(http.host eq "www.maimai.party")',
    },
    100,
)


def ruleset(identity, phase, rules, version="16"):
    return {
        "description": "",
        "id": identity,
        "kind": "zone",
        "last_updated": "2026-12-01T11:59:00.000000Z",
        "name": "default",
        "phase": phase,
        "rules": rules,
        "version": version,
    }


def listed(identity, phase, version, kind="zone"):
    """A ruleset as the list of the zone's rulesets shows it: without its rules."""
    return {"id": identity, "phase": phase, "version": version, "kind": kind, "name": "default"}


def page_rule(number, **changes):
    value = {
        "id": identifier(number),
        "status": "active",
        "priority": 1,
        "targets": [{"target": "url", "constraint": {"operator": "matches", "value": "*"}}],
        "actions": [{"id": "always_use_https"}],
    }
    return {**value, **changes}


def route(number, pattern, script):
    return {
        "id": identifier(number),
        "pattern": pattern,
        "script": script,
        "request_limit_fail_open": False,
    }


def zone_reading():
    """The zone as it read on November 29, 2026, with fictional identifiers."""
    return {
        "schema": "maimai-zone-reading-1",
        "read_at": "2026-12-01T12:00:00Z",
        "zone": {"id": ZONE, "name": "maimai.party"},
        "redirect_ruleset": ruleset(REDIRECTS, cutover.PHASES["redirect-rules"], [stored_www()]),
        "response_header_ruleset": None,
        "routes": [
            route(1, "maimai.party/api/player-import/maishift", "maimai-player-imports"),
            route(2, "maimai.party/api/support/*", "maimai-support"),
            route(3, "maimai.party/badges/community.svg*", "maimai-community-badge"),
            route(4, "maimai.party/api/player-import/oauth/*", "maimai-provider-imports"),
            route(5, "maimai.party/__usage", "maimai-private-usage"),
        ],
        "rulesets": [
            listed(REDIRECTS, cutover.PHASES["redirect-rules"], "16"),
            listed(FIREWALL, "http_request_firewall_custom", "2"),
            # Cloudflare's own rulesets are listed too, and change without anyone here.
            listed(identifier(900), "http_request_firewall_managed", "88", "managed"),
        ],
        "page_rules": [],
    }


def stored_www():
    return copy.deepcopy(WWW_RULE)


def after(steps, reading=None, partial=None):
    """The same zone after the named steps were carried out as planned. ``partial`` cuts the
    redirect rules off after that many requests."""
    value = copy.deepcopy(reading or zone_reading())
    value["read_at"] = "2026-12-01T12:04:00Z"
    if "redirect-rules" in steps:
        bodies = REDIRECT_BODIES if partial is None else REDIRECT_BODIES[:partial]
        value["redirect_ruleset"]["rules"] += [
            stored(body, 200 + index) for index, body in enumerate(bodies)
        ]
        value["redirect_ruleset"]["version"] = "20"
        value["rulesets"][0]["version"] = "20"
    if "missing-address-header" in steps:
        phase = cutover.PHASES["missing-address-header"]
        value["response_header_ruleset"] = ruleset(HEADERS, phase, [stored(HEADER_BODY, 300)], "1")
        value["rulesets"].append(listed(HEADERS, phase, "1"))
    if "route" in steps:
        value["routes"].append(route(400, **ROUTE_BODY))
    return value


class CutoverCommands(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        clock = patch.object(cutover, "now", return_value=datetime(2026, 12, 1, 12, 5, tzinfo=UTC))
        clock.start()
        self.addCleanup(clock.stop)
        self.count = 0

    def file(self, value):
        self.count += 1
        path = self.root / f"file-{self.count}.json"
        path.write_text(json.dumps(value), "utf-8")
        return path

    def plan(self, reading=None, host="maimai.party", worker="maimai-party-site", review=None):
        return cutover.plan(host, worker, self.file(reading or zone_reading()), review)

    def planned(self, reading=None, review=None):
        """A plan file, the reading it was made from, and its SHA-256, as approved."""
        source = self.file(reading or zone_reading())
        plan = self.file(cutover.plan("maimai.party", "maimai-party-site", source, review))
        return argparse.Namespace(
            plan=plan, plan_sha256=cutover.sha256(plan), planned_from=source, reviewed=review
        )

    def arguments(self, reading, applied=(), planned=None):
        planned = planned or self.planned()
        return argparse.Namespace(
            **vars(planned), reading=self.file(reading), applied=list(applied)
        )

    def check(self, reading, applied=(), planned=None):
        return cutover.check(self.arguments(reading, applied, planned))

    def recover(self, reading, planned=None):
        return cutover.recover(self.arguments(reading, planned=planned))

    def refused(self, message, reading, applied=(), planned=None):
        with self.assertRaisesRegex(ValueError, message):
            self.check(reading, applied, planned)

    def test_the_plan_holds_the_requests_in_the_forms_that_were_run_on_the_account(self):
        plan = self.plan()
        self.assertEqual([step["name"] for step in plan["steps"]], list(cutover.STEPS))
        redirects, header, route_step = (step["requests"] for step in plan["steps"])
        # The redirect ruleset exists: each rule is appended, so "www to apex" stays first.
        self.assertEqual(
            redirects,
            [
                {
                    "method": "POST",
                    "path": f"/zones/{ZONE}/rulesets/{REDIRECTS}/rules",
                    "body": body,
                }
                for body in REDIRECT_BODIES
            ],
        )
        # The reading says the zone has no response-header ruleset: it is created.
        self.assertEqual(
            header,
            [
                {
                    "method": "PUT",
                    "path": f"/zones/{ZONE}/rulesets/phases/http_response_headers_transform"
                    "/entrypoint",
                    "body": {"rules": [HEADER_BODY]},
                }
            ],
        )
        self.assertEqual(
            route_step,
            [{"method": "POST", "path": f"/zones/{ZONE}/workers/routes", "body": ROUTE_BODY}],
        )
        self.assertEqual(plan["zone"], {"id": ZONE, "name": "maimai.party"})
        self.assertEqual(len(plan["route_folders"]), 10)
        self.assertIsNone(plan["before"]["missing-address-header"])
        self.assertEqual(len(plan["before"]["route"]), 5)
        # What else is on the zone is recorded, Cloudflare's own rulesets aside.
        self.assertEqual(
            plan["before"]["elsewhere"],
            {
                "rulesets": [
                    {
                        "id": FIREWALL,
                        "phase": "http_request_firewall_custom",
                        "kind": "zone",
                        "version": "2",
                    }
                ],
                "page_rules": [],
            },
        )
        # The one rule already there is for another hostname and nothing else.
        self.assertEqual(
            plan["earlier_rules"],
            [
                {
                    "step": "redirect-rules",
                    "id": identifier(100),
                    "description": "www to apex",
                    "expression": '(http.host eq "www.maimai.party")',
                    "enabled": True,
                    "reason": "Its whole condition is another hostname: www.maimai.party",
                }
            ],
        )
        for step in plan["steps"]:
            self.assertTrue(step["effect"])
        # Nothing in the plan is taken from this machine or from the clock.
        self.assertEqual(self.plan(), plan)
        # A reading saved with a byte-order mark, or with its routes in another order.
        shuffled = zone_reading()
        shuffled["routes"].reverse()
        path = self.root / "marked.json"
        path.write_text(json.dumps(shuffled), "utf-8-sig")
        other = cutover.plan("maimai.party", "maimai-party-site", path, None)
        self.assertEqual(other["before"], plan["before"])
        self.assertEqual(other["steps"], plan["steps"])

    def test_the_other_form_of_each_request_when_a_ruleset_is_absent_or_present(self):
        reading = zone_reading()
        reading["redirect_ruleset"] = None
        reading["rulesets"].pop(0)
        phase = cutover.PHASES["missing-address-header"]
        other = stored({**HEADER_BODY, "expression": '(http.host eq "traffic.maimai.party")'}, 301)
        other["description"] = "Another hostname's rule"
        reading["response_header_ruleset"] = ruleset(HEADERS, phase, [other])
        reading["rulesets"].append(listed(HEADERS, phase, "16"))
        planned = self.planned(reading)
        redirects, header, _ = (
            step["requests"] for step in json.loads(planned.plan.read_text())["steps"]
        )
        self.assertEqual(
            redirects,
            [
                {
                    "method": "PUT",
                    "path": f"/zones/{ZONE}/rulesets/phases/http_request_dynamic_redirect"
                    "/entrypoint",
                    "body": {"rules": REDIRECT_BODIES},
                }
            ],
        )
        self.assertEqual(
            header,
            [
                {
                    "method": "POST",
                    "path": f"/zones/{ZONE}/rulesets/{HEADERS}/rules",
                    "body": HEADER_BODY,
                }
            ],
        )
        # Applied: the redirect ruleset this step created is removed whole, and the header
        # rule added to a ruleset that held another rule is removed by itself.
        done = copy.deepcopy(reading)
        done["read_at"] = "2026-12-01T12:04:00Z"
        made = identifier(77)
        done["redirect_ruleset"] = ruleset(
            made,
            cutover.PHASES["redirect-rules"],
            [stored(body, 200 + index) for index, body in enumerate(REDIRECT_BODIES)],
            "1",
        )
        done["rulesets"].append(listed(made, cutover.PHASES["redirect-rules"], "1"))
        done["response_header_ruleset"]["rules"].append(stored(HEADER_BODY, 300))
        record = self.check(done, ("redirect-rules", "missing-address-header"), planned)
        self.assertEqual(
            record["undo"],
            {
                "redirect-rules": [{"method": "DELETE", "path": f"/zones/{ZONE}/rulesets/{made}"}],
                "missing-address-header": [
                    {
                        "method": "DELETE",
                        "path": f"/zones/{ZONE}/rulesets/{HEADERS}/rules/{identifier(300)}",
                    }
                ],
            },
        )

    def test_a_reading_must_say_everything_in_so_many_words(self):
        def changed(change):
            reading = zone_reading()
            change(reading)
            return reading

        def misspelt(reading):
            reading["response_headers_ruleset"] = reading.pop("response_header_ruleset")

        fields = "exactly these fields"
        cases = (
            (lambda r: r.update(schema="something-else"), "Not a zone reading"),
            # Left out or misspelt, a ruleset would read as "none" and be replaced whole.
            (lambda r: r.pop("response_header_ruleset"), fields),
            (lambda r: r.pop("redirect_ruleset"), fields),
            (misspelt, fields),
            (lambda r: r.pop("routes"), fields),
            (lambda r: r.pop("page_rules"), fields),
            (lambda r: r.update(note="extra"), fields),
            (lambda r: r["redirect_ruleset"].pop("rules"), "with its rules"),
            (lambda r: r["redirect_ruleset"].update(phase="http_request_transform"), "ruleset"),
            (lambda r: r["redirect_ruleset"].update(kind="managed"), "ruleset"),
            (lambda r: r["redirect_ruleset"].update(id=int("1" * 32)), "ruleset"),
            (lambda r: r["redirect_ruleset"]["rules"][0].pop("id"), "rule in the reading"),
            (lambda r: r["redirect_ruleset"]["rules"][0].pop("expression"), "rule in the reading"),
            (lambda r: r["redirect_ruleset"]["rules"][0].update(enabled="yes"), "rule in the"),
            (lambda r: r["redirect_ruleset"]["rules"].append(stored_www()), "repeats a rule"),
            (lambda r: r["zone"].update(id="zone"), "does not name its zone"),
            (lambda r: r.update(read_at="2026-12-01T12:00:00"), "timezone"),
            (lambda r: r["routes"][0].pop("pattern"), "route in the reading is incomplete"),
            (lambda r: r["routes"].append(dict(r["routes"][0])), "repeats a route"),
            (lambda r: r.update(routes={}), "are lists"),
            (lambda r: r["rulesets"].pop(0), "list of rulesets and its"),
            (
                lambda r: r["rulesets"].append(
                    listed(HEADERS, cutover.PHASES["missing-address-header"], "1")
                ),
                "list of rulesets and its",
            ),
            (lambda r: r["rulesets"][1].pop("phase"), "ruleset in the reading's list"),
            (lambda r: r["rulesets"][1].pop("kind"), "ruleset in the reading's list"),
            (lambda r: r["rulesets"][1].pop("version"), "ruleset in the reading's list"),
            (lambda r: r["redirect_ruleset"].pop("version"), "with its rules"),
            # The list and the ruleset itself are two requests and must agree in one reading.
            (lambda r: r["rulesets"][0].update(version="999"), "list of rulesets and its"),
            (lambda r: r["page_rules"].append({"status": "active"}), "page rule in the reading"),
            (lambda r: r["page_rules"].append(page_rule(50, priority="1")), "page rule in the"),
            (lambda r: r["page_rules"].append(page_rule(50, targets=None)), "page rule in the"),
            (lambda r: r["page_rules"].extend([page_rule(50)] * 2), "repeats a page rule"),
            (lambda r: r["rulesets"].append(dict(r["rulesets"][1])), "repeats a ruleset"),
        )
        for change, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.plan(changed(change))

    def test_a_zone_the_steps_were_not_tested_on_is_refused(self):
        def changed(change):
            reading = zone_reading()
            change(reading)
            return reading

        def with_route(pattern, script="other"):
            return changed(lambda r: r["routes"].append(route(9, pattern, script)))

        existing = stored(REDIRECT_BODIES[0], 150)
        cases = (
            (lambda r: r["zone"].update(name="example.com"), "not in the reading's zone"),
            (lambda r: r["redirect_ruleset"]["rules"].append(existing), "already has a rule"),
        )
        for change, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.plan(changed(change))
        # A route that can match the hostname must be a plain, more specific one to a Worker.
        for pattern in (
            "maimai.party/*",
            "maimai.party/**",
            "https://maimai.party/*",
            "HTTP://maimai.party/app/*",
            "MAIMAI.PARTY/*",
            "*maimai.party/*",
            "https://*maimai.party/api/*",
            "*/*",
            "maimai.party",
            "maimai.party/",
            # A wildcard may stand for the scheme, or begin the path.
            "*://maimai.party/*",
            "http*://maimai.party/api/*",
            "*://*",
            "maimai.party/*/",
            "maimai.party/*/*",
            "maimai.party/*.html",
        ):
            with self.subTest(pattern=pattern), self.assertRaisesRegex(ValueError, "plain, more"):
                self.plan(with_route(pattern))
        # One with no Worker sends its requests past every Worker: part of the site on Pages.
        for script in (None, "", " "):
            with (
                self.subTest(script=script),
                self.assertRaisesRegex(ValueError, "plain, more specific route to a named Worker"),
            ):
                self.plan(with_route("maimai.party/media/*", script))
        # Routes that cannot match this hostname are no concern, wildcard or not.
        for pattern in ("traffic.maimai.party/*", "*.staging.maimai.party/*", "example.com/*"):
            with self.subTest(pattern=pattern):
                self.plan(with_route(pattern))
        for worker in ("Site", "site-", ""):
            with self.subTest(worker=worker), self.assertRaisesRegex(ValueError, "Worker name"):
                self.plan(worker=worker)
        for host in ("Maimai.party", "maimai.party:443", "maimai"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "host"):
                self.plan(host=host)
        # The same steps for a hostname inside the zone, as in the rehearsal.
        inner = self.plan(host="next.maimai.party")
        self.assertEqual(inner["steps"][2]["requests"][0]["body"]["pattern"], "next.maimai.party/*")

    def test_a_rule_already_on_the_zone_needs_a_reason_it_does_not_get_in_the_way(self):
        def with_rule(expression, enabled=True, number=150):
            reading = zone_reading()
            rule = stored({**WWW_RULE, "expression": expression, "enabled": enabled}, number)
            rule["description"] = "Someone's rule"
            reading["redirect_ruleset"]["rules"].append(rule)
            return reading, rule

        def review(*entries):
            return self.file({"schema": "maimai-reviewed-rules-1", "rules": list(entries)})

        def entry(rule, **changes):
            value = {
                "id": rule["id"],
                "expression": rule["expression"],
                "reason": "It matches only requests from one test address",
                "reviewed_by": "Adam",
                "reviewed_on": "2026-12-01",
            }
            return {**value, **changes}

        # The tool cannot read what an expression matches. None of these names the
        # hostname in quotes, and each would answer before the new rules.
        for expression in (
            "true",
            f'starts_with({P}, "/en/")',
            'starts_with(http.request.full_uri, "https://maimai.party/")',
            '(http.host ne "www.maimai.party")',
            'ends_with(http.host, "maimai.party")',
            '(http.host eq "www.maimai.party" or http.host eq "maimai.party")',
            '(http.host eq "maimai.party")',
            # A hostname http.host can never equal is not "another hostname".
            '(http.host eq "MAIMAI.PARTY")',
            '(http.host eq "maimai.party ")',
            '(http.host eq "maimai.party:443")',
            # Nor can it tell that a rule is harmless: one that is switched off still needs
            # a person to say so.
            '(http.host eq "maimai.party" and ip.src eq 192.0.2.1)',
        ):
            reading, rule = with_rule(expression, enabled=expression != "true")
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(ValueError, "has not been reviewed: Someone's rule"):
                    self.plan(reading)
                plan = self.plan(reading, review=review(entry(rule)))
                self.assertEqual(
                    plan["earlier_rules"][1],
                    {
                        "step": "redirect-rules",
                        "id": rule["id"],
                        "description": "Someone's rule",
                        "expression": expression,
                        "enabled": rule["enabled"],
                        "reason": "It matches only requests from one test address",
                        "reviewed_by": "Adam",
                        "reviewed_on": "2026-12-01",
                    },
                )
                self.assertEqual(len(plan["reviewed"]["sha256"]), 64)
        reading, rule = with_rule("true")
        absent = entry(rule, id=identifier(999))
        for reviews, message in (
            ([entry(rule, expression="false")], "reviewed when it read differently"),
            ([entry(rule), absent], "reviewed rule is not on the zone"),
            ([entry(rule), entry(rule)], "reviewed twice"),
            ([entry(rule, reason=" ")], "needs id, expression, reason"),
            ([entry(rule, reviewed_on="yesterday")], "Invalid isoformat"),
            ([{"id": rule["id"]}], "needs id, expression, reason"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.plan(reading, review=review(*reviews))
        with self.assertRaisesRegex(ValueError, "Not a file of reviewed rules"):
            self.plan(reading, review=self.file({"rules": [entry(rule)]}))
        # A review is part of what the plan was made from: checking needs the same one.
        reviewed = review(entry(rule))
        planned = self.planned(reading, reviewed)
        fresh = copy.deepcopy(reading)
        fresh["read_at"] = "2026-12-01T12:04:00Z"
        self.assertEqual(self.check(fresh, planned=planned)["applied"], [])
        planned.reviewed = None
        self.refused("has not been reviewed", fresh, planned=planned)

    def test_before_anything_is_applied_the_zone_must_read_as_it_did_for_the_plan(self):
        fresh = zone_reading()
        fresh["read_at"] = "2026-12-01T12:04:30Z"
        # Versions and timestamps Cloudflare keeps may move; what the rules are may not.
        fresh["redirect_ruleset"]["version"] = "17"
        fresh["rulesets"][0]["version"] = "17"
        fresh["redirect_ruleset"]["rules"][0]["last_updated"] = "2026-12-01T12:01:00Z"
        # So may Cloudflare's own rulesets, and the order routes are listed in.
        fresh["rulesets"][2]["version"] = "89"
        fresh["routes"].reverse()
        record = self.check(fresh)
        self.assertEqual(
            {name: record[name] for name in ("schema", "applied", "undo")},
            {"schema": "maimai-cutover-check-1", "applied": [], "undo": {}},
        )
        self.assertTrue(record["matches"].startswith("the plan's starting state, in what"))
        self.assertEqual(record["zone"], {"id": ZONE, "name": "maimai.party"})

        def changed(change):
            reading = copy.deepcopy(fresh)
            change(reading)
            return reading

        def gone(reading):
            reading["redirect_ruleset"] = None
            reading["rulesets"].pop(0)

        def replaced(reading):
            reading["redirect_ruleset"]["id"] = identifier(8)
            reading["rulesets"][0]["id"] = identifier(8)

        def header(rules):
            def change(reading):
                phase = cutover.PHASES["missing-address-header"]
                reading["response_header_ruleset"] = ruleset(HEADERS, phase, rules, "1")
                reading["rulesets"].append(listed(HEADERS, phase, "1"))

            return change

        cases = (
            (lambda r: r.update(read_at="2026-12-01T11:49:59Z"), "Read the zone again"),
            (lambda r: r.update(read_at="2026-12-01T12:06:00Z"), "Read the zone again"),
            (lambda r: r["zone"].update(id=identifier(7)), "another zone"),
            (lambda r: r["redirect_ruleset"]["rules"][0].update(enabled=False), "has changed"),
            (lambda r: r["redirect_ruleset"]["rules"].clear(), "has changed, moved or gone"),
            (gone, "is gone or replaced"),
            (replaced, "is gone or replaced"),
            (
                lambda r: r["redirect_ruleset"]["rules"].append(stored(REDIRECT_BODIES[3], 250)),
                "redirect-rules step is partial on the zone, not absent",
            ),
            (header([stored(HEADER_BODY, 300)]), "is complete on the zone, not absent"),
            # A ruleset that would be created by the plan and has appeared, even empty.
            (header([]), "did not exist when the plan was made"),
            (lambda r: r["routes"].pop(), "route that was there before has changed or gone"),
            (lambda r: r["routes"][1].update(script="another-worker"), "has changed or gone"),
            (lambda r: r["routes"].append(route(400, **ROUTE_BODY)), "is complete on the zone"),
            (lambda r: r["routes"].append(route(401, "maimai.party/x", "y")), "neither there"),
            # Elsewhere on the zone: another phase's ruleset, and page rules.
            (lambda r: r["rulesets"][1].update(version="3"), "ruleset in another phase"),
            (
                lambda r: r["rulesets"].append(
                    listed(identifier(6), "http_request_transform", "1")
                ),
                "ruleset in another phase",
            ),
            (lambda r: r["rulesets"].pop(1), "ruleset in another phase"),
            (lambda r: r["page_rules"].append(page_rule(50)), "page rule was added"),
            # A ruleset of a kind this tool does not know is still the zone's, and recorded.
            (
                lambda r: r["rulesets"].append(
                    listed(identifier(6), "http_request_dynamic_redirect", "1", "custom")
                ),
                "ruleset in another phase",
            ),
        )
        for change, message in cases:
            with self.subTest(message=message):
                self.refused(message, changed(change))
        # The other way round: the plan appends to an empty ruleset that has since gone.
        empty = zone_reading()
        header([])(empty)
        planned = self.planned(empty)
        self.check(changed(header([])), planned=planned)
        self.refused("is gone or replaced", fresh, planned=planned)

    def test_after_each_step_the_zone_holds_exactly_what_was_planned_and_how_to_undo_it(self):
        rule_path = f"/zones/{ZONE}/rulesets/{REDIRECTS}/rules/"
        undo = {
            # The rules are removed last first.
            "redirect-rules": [
                {"method": "DELETE", "path": rule_path + identifier(200 + index)}
                for index in (3, 2, 1, 0)
            ],
            # This step created the ruleset and it holds nothing else, so it goes whole.
            "missing-address-header": [
                {"method": "DELETE", "path": f"/zones/{ZONE}/rulesets/{HEADERS}"}
            ],
            # The rollback of the cutover is this one request.
            "route": [
                {"method": "DELETE", "path": f"/zones/{ZONE}/workers/routes/{identifier(400)}"}
            ],
        }
        planned = self.planned()
        for applied in (
            ("redirect-rules",),
            ("redirect-rules", "missing-address-header"),
            ("redirect-rules", "missing-address-header", "route"),
            # After a rollback the rules may stay while the route is gone.
            ("missing-address-header",),
        ):
            with self.subTest(applied=applied):
                record = self.check(after(applied), applied, planned)
                self.assertEqual(record["applied"], list(applied))
                self.assertEqual(record["undo"], {step: undo[step] for step in applied})
                self.assertIn("plus the applied steps", record["matches"])
                self.assertEqual(record["plan_sha256"], planned.plan_sha256)
        # Steps are named in the order they are applied, whatever order they are given in.
        every = ("route", "redirect-rules", "missing-address-header")
        self.assertEqual(self.check(after(every), every, planned)["applied"], list(cutover.STEPS))
        # Claimed but not there, and there but not claimed.
        self.refused(
            "redirect-rules step is absent on the zone, not complete", after(()), every[1:2]
        )
        self.refused("route step is absent on the zone, not complete", after(every[1:]), every)
        self.refused(
            "redirect-rules step is complete on the zone, not absent", after(every), every[2:]
        )
        self.refused("route step is complete on the zone, not absent", after(every), every[1:])
        with self.assertRaisesRegex(ValueError, "Unknown or repeated step"):
            self.check(after(every), ("route", "route"), planned)

    def test_the_route_is_never_approved_without_both_rule_steps(self):
        planned = self.planned()
        # The zone really is in the state named each time: it is the state that is refused,
        # because the Worker would be answering visitors without the rules.
        for applied, lacking in (
            (("route",), "redirect-rules and missing-address-header"),
            (("redirect-rules", "route"), "missing-address-header"),
            (("route", "missing-address-header"), "redirect-rules"),
        ):
            with self.subTest(applied=applied):
                self.refused(
                    "The route is named as applied without " + lacking + ". ",
                    after(applied),
                    applied,
                    planned,
                )
                record = self.recover(after(applied), planned)
                self.assertEqual(record["steps"]["route"], "complete")
                self.assertEqual(
                    record["problems"],
                    [
                        "A route to the site Worker is on the zone without the whole of "
                        + lacking
                        + ": the Worker is answering visitors without those rules. Delete the"
                        " route first"
                    ],
                )
                self.assertEqual(
                    record["undo"]["route"],
                    [
                        {
                            "method": "DELETE",
                            "path": f"/zones/{ZONE}/workers/routes/{identifier(400)}",
                        }
                    ],
                )
        # A rule step that is there in part protects nobody, and a second planned route is
        # still a route.
        reading = after(cutover.STEPS, partial=3)
        self.assertIn(
            "A route to the site Worker is on the zone without the whole of redirect-rules: ",
            self.recover(reading, planned)["problems"][0],
        )
        reading = after(("route",))
        reading["routes"].append(route(401, **ROUTE_BODY))
        record = self.recover(reading, planned)
        self.assertEqual(record["steps"]["route"], "partial")
        self.assertIn(
            "without the whole of redirect-rules and missing-address-header", record["problems"][0]
        )
        # The header rule changed under the route counts as much as the redirect rules.
        reading = after(cutover.STEPS)
        reading["response_header_ruleset"]["rules"][0]["enabled"] = False
        self.assertIn(
            "A route to the site Worker is on the zone without the whole of"
            " missing-address-header: ",
            self.recover(reading, planned)["problems"][-1],
        )
        # A route that is not the planned one still sends visitors to the Worker: another
        # spelling of the pattern, or an earlier route changed to name the site Worker. It is
        # reported, and it is not offered for removal as the plan's own.
        for change in ("spelling", "earlier"):
            with self.subTest(change=change):
                reading = after(("redirect-rules",))
                if change == "spelling":
                    reading["routes"].append(
                        route(401, "https://MAIMAI.PARTY/*", ROUTE_BODY["script"])
                    )
                else:
                    reading["routes"][1]["script"] = ROUTE_BODY["script"]
                record = self.recover(reading, planned)
                self.assertEqual(record["steps"]["route"], "absent")
                self.assertNotIn("route", record["undo"])
                self.assertEqual(
                    record["problems"][-1],
                    "A route to the site Worker is on the zone without the whole of"
                    " missing-address-header: the Worker is answering visitors without those"
                    " rules. Delete the route first",
                )
        # A route to the site Worker for another hostname is not this site's concern here.
        reading = after(())
        reading["routes"].append(route(401, "other.example/*", ROUTE_BODY["script"]))
        self.assertNotIn("answering visitors", " ".join(self.recover(reading, planned)["problems"]))
        # A route to the site Worker that was there before the plan is no step of it. The
        # plan refuses such a zone; were one planned all the same, check would approve it
        # only with both rule steps there.
        earlier = zone_reading()
        earlier["routes"][1]["script"] = ROUTE_BODY["script"]
        with self.assertRaisesRegex(
            ValueError,
            "A route already sends requests for this hostname to the site Worker: "
            "maimai.party/api/support/",
        ):
            self.plan(earlier)
        with patch.object(cutover, "check_before"):
            started = self.planned(earlier)
            for steps in ((), ("redirect-rules",), ("missing-address-header",)):
                with self.subTest(earlier=steps):
                    self.refused(
                        "A route on the zone sends this hostname to the site Worker without ",
                        after(steps, earlier),
                        steps,
                        started,
                    )
                    self.assertIn(
                        "answering visitors without those rules",
                        self.recover(after(steps, earlier), started)["problems"][-1],
                    )
            for steps in (cutover.STEPS[:2], cutover.STEPS):
                self.assertEqual(
                    self.check(after(steps, earlier), steps, started)["applied"], list(steps)
                )
        # The refusal comes from the steps named, before anything is read: it is the same on
        # a zone that holds all three steps and with a reading too old to be used.
        self.refused("The route is named as applied without ", after(cutover.STEPS), ("route",))
        stale = after(("route",))
        stale["read_at"] = "2026-12-01T09:00:00Z"
        self.refused("The route is named as applied without ", stale, ("route",), planned)
        self.refused("15 minutes", stale, cutover.STEPS, planned)
        # Without the route, rules in any part are no problem of this kind.
        for steps in ((), ("redirect-rules",), ("missing-address-header",), cutover.STEPS[:2]):
            self.assertEqual(self.recover(after(steps), planned)["problems"], [])
        self.assertEqual(self.recover(after(cutover.STEPS), planned)["problems"], [])

    def test_a_step_that_was_carried_out_differently_is_refused(self):
        every = cutover.STEPS
        planned = self.planned()

        def changed(change):
            reading = after(every)
            change(reading)
            return reading

        def rules(reading):
            return reading["redirect_ruleset"]["rules"]

        def swap(reading):
            rules(reading)[1], rules(reading)[2] = rules(reading)[2], rules(reading)[1]

        def first(reading):
            rules(reading).append(rules(reading).pop(0))

        def temporary(reading):
            rules(reading)[1]["action_parameters"]["from_value"]["status_code"] = 307

        def stored_value(reading):
            headers = reading["response_header_ruleset"]["rules"][0]["action_parameters"]
            headers["headers"]["Cache-Control"]["value"] = "no-cache"

        def second_header(reading):
            extra = stored({**HEADER_BODY, "description": "Another rule"}, 301)
            reading["response_header_ruleset"]["rules"].append(extra)

        partial, unplanned = "step is partial on the zone", "neither there before nor planned"
        cases = (
            (swap, "redirect-rules " + partial),
            (first, "has changed, moved or gone"),
            (temporary, unplanned),
            (lambda r: rules(r)[2].update(enabled=False), unplanned),
            (lambda r: rules(r)[4].update(expression=rules(r)[4]["expression"] + " "), unplanned),
            (lambda r: rules(r).pop(), "redirect-rules " + partial),
            (
                lambda r: rules(r).append(stored(REDIRECT_BODIES[0], 260)),
                "redirect-rules " + partial,
            ),
            (lambda r: rules(r)[0].update(description="www to apex, edited"), "has changed"),
            (stored_value, unplanned),
            (second_header, unplanned),
            (lambda r: r["routes"][-1].update(script="another-worker"), unplanned),
            (lambda r: r["routes"][-1].update(pattern="maimai.party/app/*"), unplanned),
            (lambda r: r["routes"].append(route(401, "maimai.party/x", "y")), unplanned),
            (lambda r: r["routes"].append(route(402, **ROUTE_BODY)), "route " + partial),
            (lambda r: r["routes"][0].update(script="another-worker"), "has changed or gone"),
        )
        for change, message in cases:
            with self.subTest(change=change.__name__, message=message):
                self.refused(message, changed(change), every, planned)
        self.check(after(every), every, planned)

    def test_a_zone_that_is_not_as_planned_still_says_what_is_there_and_how_to_undo_it(self):
        planned = self.planned()
        rule_path = f"/zones/{ZONE}/rulesets/{REDIRECTS}/rules/"
        # The four redirect rules are four requests. Stopped after any of them, the rules
        # that went in are found and can be taken out again.
        for sent in (1, 2, 3):
            with self.subTest(sent=sent):
                reading = after(("redirect-rules",), partial=sent)
                self.refused("partial on the zone", reading, ("redirect-rules",), planned)
                record = self.recover(reading, planned)
                self.assertEqual(
                    record["steps"],
                    {
                        "redirect-rules": "partial",
                        "missing-address-header": "absent",
                        "route": "absent",
                    },
                )
                self.assertEqual(
                    record["undo"],
                    {
                        "redirect-rules": [
                            {"method": "DELETE", "path": rule_path + identifier(200 + index)}
                            for index in reversed(range(sent))
                        ]
                    },
                )
                self.assertEqual(record["problems"], [])
                self.assertEqual(record["schema"], "maimai-cutover-recovery-1")
        # The route's rollback is still given when something else on the zone has drifted.
        reading = after(cutover.STEPS)
        reading["redirect_ruleset"]["rules"][0]["enabled"] = False
        reading["redirect_ruleset"]["rules"].append(stored({**WWW_RULE, "expression": "true"}, 500))
        reading["rulesets"][1]["version"] = "3"
        reading["routes"].append(route(401, "maimai.party/x", "y"))
        self.refused("has changed, moved or gone", reading, cutover.STEPS, planned)
        record = self.recover(reading, planned)
        self.assertEqual(
            record["undo"]["route"],
            [{"method": "DELETE", "path": f"/zones/{ZONE}/workers/routes/{identifier(400)}"}],
        )
        self.assertEqual(len(record["undo"]["redirect-rules"]), 4)
        self.assertEqual(
            record["undo"]["missing-address-header"],
            [{"method": "DELETE", "path": f"/zones/{ZONE}/rulesets/{HEADERS}"}],
        )
        self.assertEqual(record["steps"]["route"], "complete")
        self.assertEqual(
            record["problems"],
            [
                "A rule that was there before the redirect-rules step has changed, moved or gone",
                "The zone has a rule that was neither there before nor planned: redirect-rules",
                "The zone has a route that was neither there before nor planned",
                # The redirect rules are no longer there as planned, and the route is.
                "A route to the site Worker is on the zone without the whole of redirect-rules:"
                " the Worker is answering visitors without those rules. Delete the route first",
                "A ruleset in another phase was added, changed or removed",
            ],
        )
        # A rule that was there before is never offered for removal, even when it has been
        # changed to read exactly like a planned one.
        reading = after(())
        reading["redirect_ruleset"]["rules"][0].update(REDIRECT_BODIES[0])
        record = self.recover(reading, planned)
        self.assertEqual((record["undo"], record["steps"]["redirect-rules"]), ({}, "absent"))
        self.assertEqual(
            record["problems"],
            ["A rule that was there before the redirect-rules step has changed, moved or gone"],
        )
        # A zone exactly as planned has nothing to report.
        clean = self.recover(after(cutover.STEPS), planned)
        self.assertEqual((clean["steps"]["route"], clean["problems"]), ("complete", []))

    def test_only_the_approved_plan_made_from_its_own_reading_is_accepted(self):
        planned = self.planned()
        plan = json.loads(planned.plan.read_text("utf-8"))
        # The file that was approved is known by its SHA-256.
        wrong = argparse.Namespace(**{**vars(planned), "plan_sha256": "0" * 64})
        self.refused("not the plan that was approved", after(()), planned=wrong)
        # An edited plan, even with its own hash given, is not what the tool writes from
        # the reading it names: the starting state, the Worker and the requests are bound.
        for change, message in (
            (lambda p: p.update(schema="other"), "Not a cutover plan"),
            (lambda p: p.pop("worker"), "incomplete"),
            (lambda p: p["steps"].reverse(), "not what this tool writes"),
            (lambda p: p["steps"][0]["requests"].pop(), "not what this tool writes"),
            (lambda p: p["before"]["redirect-rules"]["rules"][0].update(enabled=False), "not what"),
            (lambda p: p["before"]["route"].pop(), "not what this tool writes"),
            (lambda p: p["earlier_rules"].clear(), "not what this tool writes"),
            (lambda p: p["steps"][2].update(effect="Nothing to see"), "not what this tool writes"),
        ):
            edited = copy.deepcopy(plan)
            change(edited)
            path = self.file(edited)
            given = argparse.Namespace(
                **{**vars(planned), "plan": path, "plan_sha256": cutover.sha256(path)}
            )
            with self.subTest(message=message):
                self.refused(message, after(()), planned=given)
        # The Worker and the route's request edited together are still the plan this tool
        # would write for that Worker, so only the approved hash tells them apart.
        swapped = copy.deepcopy(plan)
        swapped["worker"] = "another-worker"
        swapped["steps"][2]["requests"][0]["body"]["script"] = "another-worker"
        path = self.file(swapped)
        given = argparse.Namespace(**{**vars(planned), "plan": path})
        self.refused("not the plan that was approved", after(()), planned=given)
        # A plan checked against a reading other than the one it was made from.
        other = zone_reading()
        other["routes"].pop()
        given = argparse.Namespace(**{**vars(planned), "planned_from": self.file(other)})
        self.refused("not what this tool writes from that reading", after(()), planned=given)

    def test_the_commands_write_files_once_and_print_what_they_wrote(self):
        reading, output = self.file(zone_reading()), self.root / "plan.json"
        arguments = ["plan", "--host", "maimai.party", "--worker", "maimai-party-site"]
        arguments += ["--reading", str(reading), "--output", str(output)]
        with patch.object(sys, "stdout", io.StringIO()) as printed:
            self.assertEqual(cutover.main(arguments), 0)
        shown = json.loads(printed.getvalue())
        self.assertEqual(
            shown["steps"], [["redirect-rules", 4], ["missing-address-header", 1], ["route", 1]]
        )
        self.assertEqual(shown["sha256"], cutover.sha256(output))
        with self.assertRaises(FileExistsError), patch.object(sys, "stdout", io.StringIO()):
            cutover.main(arguments)
        common = ["--plan", str(output), "--plan-sha256", shown["sha256"]]
        common += ["--planned-from", str(reading)]
        record = self.root / "check.json"
        arguments = ["check", *common, "--reading", str(self.file(after(cutover.STEPS)))]
        arguments += ["--applied", *cutover.STEPS, "--output", str(record)]
        with patch.object(sys, "stdout", io.StringIO()) as printed:
            self.assertEqual(cutover.main(arguments), 0)
        written = json.loads(record.read_text("utf-8"))
        self.assertEqual(
            (written["applied"], written["plan_sha256"]), (list(cutover.STEPS), shown["sha256"])
        )
        self.assertEqual(json.loads(printed.getvalue())["undo"], written["undo"])
        report = self.root / "recover.json"
        arguments = ["recover", *common, "--reading", str(self.file(after(cutover.STEPS)))]
        with patch.object(sys, "stdout", io.StringIO()) as printed:
            self.assertEqual(cutover.main([*arguments, "--output", str(report)]), 0)
        self.assertEqual(json.loads(printed.getvalue())["steps"]["route"], "complete")
        self.assertEqual(json.loads(report.read_text("utf-8"))["undo"], written["undo"])


if __name__ == "__main__":
    unittest.main()

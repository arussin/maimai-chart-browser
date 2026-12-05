"""The site Worker's configuration, its one-time creation and its hosting check. Files only."""

import io
import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from scripts import site_worker

ACCOUNT = "0" * 31 + "1"
BASE = "44444444-4444-4444-8444-444444444444"
APPROVED = "33333333-3333-4333-8333-333333333333"
OTHER = "55555555-5555-4555-8555-555555555555"
NOON = datetime(2026, 12, 1, 12, tzinfo=UTC)
HOST = "maimai.party"
WORKER = {
    "name": "maimai-party-site",
    "compatibility_date": "2026-11-27",
    "account_id": ACCOUNT,
    "base_version": BASE,
    "serves_production": False,
}
SERVING = {**WORKER, "serves_production": True}


def hosting(**changes):
    """A hosting check read five minutes before noon that shows the Worker as WORKER says."""
    seen = {
        "name": "maimai-party-site",
        "deployed": [{"version_id": BASE, "percentage": 100}],
        "deployed_at": "2026-11-30T10:00:00Z",
        "routes": [],
    }
    value = {
        "schema": "maimai-hosting-check-2",
        "observed_at": "2026-12-01T11:55:00Z",
        "account_id": ACCOUNT,
        **changes,
    }
    return {**value, "worker": {**seen, **changes.get("worker", {})}}


def worker_only_check(at=NOON, version=BASE):
    return {
        "schema": site_worker.WORKER_ONLY_SCHEMA,
        "observed_at": site_worker.stamp(at - timedelta(minutes=5)),
        "environment": "production",
        "release_mode": "worker-only",
        "account_id": ACCOUNT,
        "zone_id": "2" * 32,
        "zone_name": HOST,
        "host": HOST,
        "zone_plan": "Free Website",
        "capacity_profile": "workers-paid-100000",
        "live_manifest_sha256": "a" * 64,
        "worker": {
            "name": "maimai-party-site",
            "deployed": [{"version_id": version, "percentage": 100}],
            "deployed_at": site_worker.stamp(at - timedelta(days=1)),
            "routes": [HOST + "/*"],
        },
    }


class WorkerOnlyHosting(unittest.TestCase):
    def test_closed_production_matrix_and_observation_refusals(self):
        import copy

        worker = {
            "name": "maimai-party-site",
            "account_id": ACCOUNT,
            "zone_id": "2" * 32,
            "base_version": BASE,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "hosting.json"

            def validate(value):
                path.write_text(json.dumps(value), "utf-8")
                return site_worker.worker_only_hosting(path, worker, NOON)

            self.assertEqual(validate(worker_only_check()), worker_only_check())
            for changes in (
                {"zone_plan": "Pro Website"},
                {"zone_plan": None},
                {"zone_plan": "unknown"},
                {"release_mode": "both-hosts"},
                {"release_mode": None},
                {"environment": "staging-rehearsal"},
                {"environment": "unknown"},
                {"host": "staging.maimai.party"},
                {"zone_name": "staging.maimai.party"},
                {"account_id": "3" * 32},
                {"zone_id": "3" * 32},
                {"live_manifest_sha256": "bad"},
                {"capacity_profile": "pages-paid-100000"},
                {"observed_at": "2026-12-01T11:55:00"},
                {"observed_at": "2026-12-01T10:59:59Z"},
                {"observed_at": "2026-12-01T12:00:01Z"},
                {"project": "maimai-party"},
                {"uploader": {}},
                {"evidence": {}},
            ):
                field = next(iter(changes))
                message = (
                    "fields or schema"
                    if field in ("project", "uploader", "evidence")
                    else "Only production"
                    if changes.get("environment") == "unknown"
                    or changes.get("release_mode", "") is None
                    else "Hosting environment differs"
                    if changes.get("environment") == "staging-rehearsal"
                    else "timezone"
                    if field == "observed_at" and changes[field] == "2026-12-01T11:55:00"
                    else "maximum age"
                    if field == "observed_at"
                    else "another account"
                    if field == "account_id"
                    else "mode, plan, zone"
                )
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                    validate({**worker_only_check(), **changes})
            for changes in (
                {"name": "maimai-party-site-staging"},
                {"routes": []},
                {"routes": ["https://maimai.party/*"]},
                {"routes": ["*.maimai.party/*"]},
                {"routes": ["maimai.party/part/*"]},
                {"routes": ["maimai.party/*", "MAIMAI.PARTY/*"]},
                {
                    "deployed": [
                        {"version_id": BASE, "percentage": 50},
                        {"version_id": OTHER, "percentage": 50},
                    ]
                },
                {"deployed": [{"version_id": OTHER, "percentage": 100}]},
                {"deployed_at": "2026-12-01T11:56:00Z"},
                {"deployed_at": "2026-12-01T10:00:00"},
            ):
                check = worker_only_check()
                check["worker"].update(changes)
                field = next(iter(changes))
                message = (
                    "another Worker"
                    if field == "name"
                    else "alone at 100%"
                    if field == "deployed"
                    else "timezone"
                    if field == "deployed_at" and changes[field].endswith("00")
                    else "deployed after"
                    if field == "deployed_at"
                    else "not exactly"
                    if changes["routes"] and changes["routes"] != ["*.maimai.party/*"]
                    else "has no.*route"
                )
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                    validate(check)
            for field in site_worker.WORKER_ONLY_FIELDS:
                check = copy.deepcopy(worker_only_check())
                del check[field]
                with (
                    self.subTest(missing=field),
                    self.assertRaisesRegex(ValueError, "fields or schema"),
                ):
                    validate(check)
            staging = worker_only_check()
            staging.update(host="staging.maimai.party", zone_name="staging.maimai.party")
            staging["worker"].update(
                name="maimai-party-site-staging", routes=["staging.maimai.party/*"]
            )
            path.write_text(json.dumps(staging), "utf-8")
            with self.assertRaisesRegex(ValueError, "mode, plan, zone"):
                site_worker.worker_only_hosting(
                    path, {**worker, "name": "maimai-party-site-staging"}, NOON
                )
            self.assertEqual(site_worker.release_context({}), ("both-hosts", "production"))
            self.assertEqual(len(site_worker.PRODUCTION_MODES), 4)
            path.write_text(
                json.dumps(worker_only_check()).replace(
                    '"zone_plan": "Free Website"',
                    '"zone_plan": "Pro Website", "zone_plan": "Free Website"',
                ),
                "utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Duplicate contract key"):
                site_worker.worker_only_hosting(path, worker, NOON)


class SiteWorker(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.node, self.wrangler = self.root / "node.exe", self.root / "wrangler.js"
        self.node.write_bytes(b"not executable")
        self.wrangler.write_bytes(b"never executed")
        clock = patch.object(site_worker, "now", return_value=NOON)
        clock.start()
        self.addCleanup(clock.stop)
        self.count = 0

    def file(self, value):
        self.count += 1
        path = self.root / f"file-{self.count}.json"
        path.write_text(json.dumps(value), "utf-8")
        return path

    def check(self, value, worker=WORKER, at=NOON, **options):
        return site_worker.checked_hosting(self.file(value), worker, HOST, at, **options)

    def absence(self, **changes):
        value = {
            "schema": "maimai-worker-absence-1",
            "observed_at": "2026-12-01T11:50:00Z",
            "account_id": ACCOUNT,
            "worker": "maimai-party-site",
            "found": False,
        }
        return self.file({**value, **changes})

    def bootstrap(self, **changes):
        values = {
            "name": "maimai-party-site",
            "compatibility_date": "2026-11-27",
            "account_id": ACCOUNT,
            "node": self.node,
            "wrangler": self.wrangler,
            "wrangler_sha256": site_worker.sha256(self.wrangler),
            "output": self.root / "new",
        }
        values = {**values, **changes}
        if "absence" not in values:
            values["absence"] = self.absence()
        return site_worker.bootstrap(**values)

    def test_the_configuration_is_the_one_that_was_tested_and_names_no_route(self):
        folder = self.root / "release" / "public"
        text = site_worker.configuration("maimai-party-site", "2026-11-27", folder)
        self.assertEqual(
            json.loads(text),
            {
                "name": "maimai-party-site",
                "compatibility_date": "2026-11-27",
                "assets": {
                    "directory": folder.as_posix(),
                    "html_handling": "auto-trailing-slash",
                    "not_found_handling": "404-page",
                },
                "workers_dev": False,
                "preview_urls": True,
                "observability": {"enabled": False},
            },
        )
        self.assertTrue(text.endswith("}\n"))
        for absent in ("route", "main", "account_id"):
            self.assertNotIn(absent, text)

    def test_bootstrap_writes_the_placeholder_and_the_one_command_and_runs_nothing(self):
        output = self.root / "bootstrap"
        arguments = ["bootstrap", "--name", "maimai-party-site", "--compatibility-date"]
        arguments += ["2026-11-27", "--account-id", ACCOUNT, "--absence", str(self.absence())]
        arguments += ["--node", str(self.node), "--wrangler", str(self.wrangler)]
        arguments += ["--wrangler-sha256", site_worker.sha256(self.wrangler)]
        arguments += ["--output", str(output)]
        with patch.object(sys, "stdout", io.StringIO()) as printed:
            self.assertEqual(site_worker.main(arguments), 0)
        config = output / "bootstrap.jsonc"
        self.assertEqual(
            config.read_text("utf-8"),
            site_worker.configuration("maimai-party-site", "2026-11-27", output / "placeholder"),
        )
        self.assertEqual(
            sorted(path.relative_to(output).as_posix() for path in output.rglob("*")),
            ["bootstrap.json", "bootstrap.jsonc", "placeholder", "placeholder/index.html"],
        )
        page = (output / "placeholder/index.html").read_text("utf-8")
        self.assertIn("Nothing is published here yet", page)
        record = json.loads((output / "bootstrap.json").read_text("utf-8"))
        # The form that created the test Workers: deploy, with the configuration named.
        command = [str(self.node), str(self.wrangler), "deploy", "--config", str(config)]
        wanted = {
            "schema": "maimai-site-worker-bootstrap-1",
            "worker": "maimai-party-site",
            "compatibility_date": "2026-11-27",
            "account_id": ACCOUNT,
            "environment": {"CLOUDFLARE_ACCOUNT_ID": ACCOUNT},
            "run_in": str(output),
            "command": command,
        }
        self.assertEqual({name: record[name] for name in wanted}, wanted)
        self.assertEqual(record["configuration_sha256"], site_worker.sha256(config))
        self.assertEqual(record["wrangler_sha256"], site_worker.sha256(self.wrangler))
        self.assertEqual(record["node_sha256"], site_worker.sha256(self.node))
        self.assertEqual(len(record["absence_sha256"]), 64)
        # The account is named in the record and for the command, never in the configuration.
        self.assertNotIn(ACCOUNT, config.read_text("utf-8"))
        shown = printed.getvalue().splitlines()
        self.assertEqual(
            shown[:3],
            [
                "Set-Location '" + str(output) + "'",
                "$env:CLOUDFLARE_ACCOUNT_ID = '" + ACCOUNT + "'",
                site_worker.powershell(command),
            ],
        )
        rest = "\n".join(shown[3:])
        for said in (
            "no route and no workers.dev address",
            "only while the account has no Worker of this name",
            "It is not safe to repeat",
            "puts the placeholder in place of what is deployed and resets the Worker's routes",
            "Current Version ID:",
            "Never run deploy for this Worker again",
        ):
            self.assertIn(said, rest)
        # A second run never writes over the first.
        with self.assertRaisesRegex(ValueError, "already exists"):
            site_worker.main(arguments)
        self.assertEqual(site_worker.powershell(["a'b", "c"]), "& 'a''b' 'c'")

    def test_bootstrap_refuses_what_it_cannot_name_find_or_be_sure_of(self):
        cases = (
            ({"name": "Site"}, "Worker name"),
            ({"name": "site-"}, "Worker name"),
            ({"compatibility_date": "2026-02-30"}, "compatibility date"),
            ({"compatibility_date": "27 November"}, "compatibility date"),
            ({"account_id": "the account"}, "32-character identifier"),
            ({"wrangler": self.root / "absent.js"}, "reviewed Node and Wrangler"),
            ({"node": self.root / "absent.exe"}, "reviewed Node and Wrangler"),
            ({"wrangler_sha256": "0" * 64}, "not the reviewed Wrangler"),
            ({"output": self.root / "absent" / "new"}, "parent does not exist"),
            # The Worker must just have been seen not to exist, on this account.
            ({"absence": self.absence(found=True)}, "A Worker of this name exists"),
            ({"absence": self.absence(found="no")}, "A Worker of this name exists"),
            ({"absence": self.absence(account_id="f" * 32)}, "another account or another Worker"),
            ({"absence": self.absence(worker="another")}, "another account or another Worker"),
            ({"absence": self.absence(observed_at="2026-12-01T11:44:59Z")}, "Read the account"),
            ({"absence": self.absence(observed_at="2026-12-01T12:00:01Z")}, "Read the account"),
            ({"absence": self.absence(observed_at="2026-12-01T11:50:00")}, "explicit timezone"),
            ({"absence": self.absence(schema="other")}, "Not a reading of whether"),
            ({"absence": self.file({"found": False})}, "Not a reading of whether"),
        )
        for changes, message in cases:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.bootstrap(**changes)
            # Nothing is written for a bootstrap that is refused.
            self.assertFalse((self.root / "new").exists())
        self.bootstrap()

    def test_a_hosting_check_must_show_the_worker_where_the_section_says_it_is(self):
        seen = self.check(hosting())
        self.assertEqual(set(seen), {"sha256", "observed_at", "account_id", "worker"})
        self.assertEqual(seen["worker"]["deployed"], [{"version_id": BASE, "percentage": 100}])
        self.assertEqual(len(seen["sha256"]), 64)
        # Exactly an hour old is still in time, and so is one read this instant.
        self.check(hosting(observed_at="2026-12-01T11:00:00Z"))
        self.check(hosting(observed_at="2026-12-01T12:00:00Z"))
        routed = hosting(worker={"routes": ["maimai.party/*"]})
        self.assertEqual(self.check(routed, SERVING)["worker"]["routes"], ["maimai.party/*"])
        # Routes to it on other hostnames are no concern, wildcard or not.
        elsewhere = ["next.maimai.party/*", "*.staging.maimai.party/*", "example.com/*"]
        self.check(hosting(worker={"routes": elsewhere}))
        self.check(hosting(worker={"routes": [*elsewhere, "maimai.party/*"]}), SERVING)
        split = [{"version_id": BASE, "percentage": 90}, {"version_id": OTHER, "percentage": 10}]
        cases = (
            (hosting(schema="maimai-hosting-check-1"), WORKER, "reads the Worker"),
            ({}, WORKER, "reads the Worker"),
            (hosting(observed_at="2026-12-01T10:59:59Z"), WORKER, "maximum age is one hour"),
            (hosting(observed_at="2026-12-01T12:00:01Z"), WORKER, "maximum age is one hour"),
            (hosting(observed_at="2026-12-01T11:55:00"), WORKER, "explicit timezone"),
            (hosting(observed_at=None), WORKER, "explicit timezone"),
            (hosting(account_id="f" * 32), WORKER, "another account"),
            (hosting(worker={"name": "other"}), WORKER, "read another Worker"),
            (
                hosting(worker={"deployed": [{"version_id": OTHER, "percentage": 100}]}),
                WORKER,
                "not at the version this release names as base_version",
            ),
            (hosting(worker={"deployed": split}), WORKER, "alone at 100%"),
            (hosting(worker={"deployed": []}), WORKER, "alone at 100%"),
            (hosting(worker={"deployed_at": ""}), WORKER, "explicit timezone"),
            (hosting(worker={"deployed_at": "yesterday"}), WORKER, "explicit timezone"),
            (hosting(worker={"deployed_at": "2026-11-30T10:00:00"}), WORKER, "explicit timezone"),
            (
                hosting(worker={"deployed_at": "2026-12-01T11:55:01Z"}),
                WORKER,
                "deployed after it was read",
            ),
            (routed, WORKER, "does not serve production, but the zone has route"),
            (hosting(), SERVING, "serves production, but the zone has no route"),
            (hosting(worker={"routes": None}), WORKER, "worker part takes exactly"),
            (hosting(worker={"routes": [None]}), WORKER, "not a pattern as the zone gives it"),
            (hosting(worker={"routes": [""]}), WORKER, "not a pattern as the zone gives it"),
            (hosting(worker={"routes": ["   "]}), WORKER, "not a pattern as the zone gives it"),
            (
                hosting(worker={"routes": [" maimai.party/*"]}),
                WORKER,
                "not a pattern as the zone gives it",
            ),
            (hosting(worker={"extra": 1}), WORKER, "worker part takes exactly"),
        )
        for check, worker, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.check(check, worker)
        with self.assertRaisesRegex(ValueError, "maximum age is one hour"):
            self.check(hosting(), at=NOON + timedelta(hours=1))
        with self.assertRaisesRegex(ValueError, "judged at has an explicit timezone"):
            self.check(hosting(), at=NOON.replace(tzinfo=None))
        with self.assertRaisesRegex(ValueError, "Expected a regular file"):
            site_worker.checked_hosting(self.root / "absent.json", WORKER, HOST, NOON)
        # The hostname given is compared as the zone does, without regard to case.
        self.assertTrue(site_worker.route_reaches("maimai.party/*", "Maimai.Party"))
        # The hash kept is of the bytes that were judged.
        path = self.file(hosting())
        seen = site_worker.checked_hosting(path, WORKER, HOST, NOON)
        self.assertEqual(seen["sha256"], site_worker.sha256(path))

    def test_a_route_that_reaches_production_in_any_other_form_is_refused(self):
        # Each of these sends production requests to the Worker, or some of them, without
        # being the one route the release tools know.
        for pattern in (
            "https://maimai.party/*",
            "http://maimai.party/*",
            "*://maimai.party/*",
            "MAIMAI.PARTY/*",
            "Maimai.Party/*",
            "*maimai.party/*",
            "*.party/*",
            "*/*",
            "maimai.party*",
            "maimai.party/app/*",
            "maimai.party/manifest.json",
            "maimai.party",
        ):
            for worker in (WORKER, SERVING):
                routes = [pattern, "maimai.party/*"] if worker is SERVING else [pattern]
                with (
                    self.subTest(pattern=pattern, serves=worker["serves_production"]),
                    self.assertRaisesRegex(ValueError, "can match the production hostname but"),
                ):
                    self.check(hosting(worker={"routes": routes}), worker)
        self.assertEqual(
            site_worker.route_parts("HTTPS://Maimai.Party/a/*"),
            ("HTTPS://", "maimai.party", "/", "a/*"),
        )
        self.assertEqual(site_worker.route_parts("maimai.party"), (None, "maimai.party", "", ""))
        self.assertTrue(site_worker.route_reaches("*.party/*", HOST))
        self.assertFalse(site_worker.route_reaches("*.staging.maimai.party/*", HOST))

    def test_before_a_production_stage_the_reading_is_recent_and_may_find_a_repeat(self):
        quarter = site_worker.MAX_ACTION_AGE
        fresh = hosting(observed_at="2026-12-01T11:45:00Z")
        self.check(fresh, max_age=quarter)
        with self.assertRaisesRegex(ValueError, "maximum age is 15 minutes"):
            self.check(hosting(observed_at="2026-12-01T11:44:59Z"), max_age=quarter)
        # Before a deploy the Worker is at the base version, or, when the deploy is being
        # repeated, already at the approved one. Nothing else.
        in_place = hosting(worker={"deployed": [{"version_id": APPROVED, "percentage": 100}]})
        self.check(in_place, versions=(BASE, APPROVED))
        self.check(hosting(), versions=(BASE, APPROVED))
        with self.assertRaisesRegex(ValueError, "not at the version this release names"):
            self.check(in_place)
        moved = hosting(worker={"deployed": [{"version_id": OTHER, "percentage": 100}]})
        with self.assertRaisesRegex(ValueError, "neither base_version nor the approved"):
            self.check(moved, versions=(BASE, APPROVED))
        # The same checks apply to a reading as a receipt carries it.
        seen = self.check(hosting())
        site_worker.checked_observation(seen, WORKER, HOST, NOON, (BASE,), quarter)
        for change, message in (
            ({"sha256": "short"}, "reading of the Worker takes exactly"),
            ({"note": "extra"}, "reading of the Worker takes exactly"),
            ({"account_id": "f" * 32}, "another account"),
        ):
            changed = {**seen, **change}
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                site_worker.checked_observation(changed, WORKER, HOST, NOON, (BASE,), quarter)
        with self.assertRaisesRegex(ValueError, "reading of the Worker takes exactly"):
            site_worker.checked_observation(None, WORKER, HOST, NOON, (BASE,), quarter)


if __name__ == "__main__":
    unittest.main()

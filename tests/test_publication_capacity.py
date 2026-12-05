import hashlib
import json
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from maimai_intelligence.capacity_policy import PAGES_PAID, WORKERS_PAID
from maimai_intelligence.publication_capacity import (
    PAID_PROFILE_NAMES,
    read_capacity_review,
    stage_capacity_review,
)


def capacity_fixture(directory, *, verified_at=None, worker=False):
    """Fictional owner evidence for local tests; never claims a real entitlement.

    The Pages project's review, or with ``worker`` the site Worker's.
    """
    directory = Path(directory)
    directory.mkdir(exist_ok=True)
    evidence = {}
    for purpose in ("entitlement", "cost", "upload_method"):
        raw = json.dumps({"fictional": True, "purpose": purpose}).encode()
        name = purpose + ".json"
        (directory / name).write_bytes(raw)
        evidence[purpose] = {"path": name, "sha256": hashlib.sha256(raw).hexdigest()}
    value = {
        "schema_version": "workers-capacity-review-1" if worker else "pages-capacity-review-1",
        "profile": "workers-paid-100000" if worker else "pages-paid-100000",
        "account_id": "a" * 32,
        **({"worker": "fictional-site"} if worker else {"project": "fictional-preview"}),
        "plan": "workers-paid" if worker else "pro",
        "verified_at": (verified_at or datetime.now(UTC)).isoformat(),
        "billing": {"amount": 5 if worker else 25, "currency": "USD", "interval": "month"},
        "upload_method": "wrangler-versions-upload-v4" if worker else "wrangler-direct-upload-v4",
        "evidence": evidence,
    }
    path = directory / "review.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


class GeneratedWorkerCapacity(unittest.TestCase):
    def test_both_hosting_forms_and_historical_base_modes_round_trip(self):
        from types import SimpleNamespace

        from scripts import prepare_interface_release as tool
        from tests.test_release_tools import Acceptance
        from tests.test_site_worker import worker_only_check

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = SimpleNamespace(base=root, WORKER_VERSION=Acceptance.WORKER_VERSION)
            for schema in (2, 3):
                for mode in ("both-hosts", "worker-only"):
                    live = Acceptance.worker_live(fixture, f"live-{schema}-{mode}")
                    if mode == "worker-only":
                        # Worker-only bases use the driver/recorder's second contract.
                        prepared = tool.read(live / "preparation.json")
                        prepared.update(
                            schema="maimai-data-release-2",
                            release_mode=mode,
                            environment="production",
                            worker={
                                "name": "maimai-party-site",
                                "account_id": "0" * 31 + "1",
                                "zone_id": "2" * 32,
                            },
                        )
                        (live / "preparation.json").write_bytes(tool.encoded(prepared))
                        prepared_sha = tool.sha((live / "preparation.json").read_bytes())
                        state = tool.read(live / "driver.json")
                        state["schema"] = "maimai-release-driver-2"
                        state["spec"].update(release_mode="worker-only", environment="production")
                        state["preparation_sha256"] = prepared_sha
                        (live / "driver.json").write_bytes(tool.encoded(state))
                        driver_sha = tool.sha((live / "driver.json").read_bytes())
                        for name in ("worker-version.json", "worker-deployment.json"):
                            value = tool.read(live / name)
                            value["receipt"]["schema"] = "maimai-release-command-receipt-3"
                            value["preparation_sha256"] = prepared_sha
                            value["receipt"]["bound"].update(
                                {"driver.json": driver_sha, "preparation_sha256": prepared_sha}
                            )
                            if name == "worker-deployment.json":
                                value["schema"] = "maimai-worker-deployment-2"
                                value["environment"] = "production"
                                value["receipt"].update(
                                    preparation_observed={"environment": "production"},
                                    worker_observed={"environment": "production"},
                                )
                                upload_sha = tool.sha((live / "worker-version.json").read_bytes())
                                value["worker_version_sha256"] = upload_sha
                                value["receipt"]["bound"]["worker-version.json"] = upload_sha
                            (live / name).write_bytes(tool.encoded(value))
                    if schema == 2:
                        hosting = Acceptance.worker_hosting(fixture, f"hosting-{mode}.json")
                        hosting.write_bytes(
                            tool.encoded({**tool.read(hosting), "zone_id": "2" * 32})
                        )
                    else:
                        hosting = root / f"hosting-3-{mode}.json"
                        hosting.write_bytes(
                            tool.encoded(worker_only_check(tool.now(), fixture.WORKER_VERSION))
                        )
                    output = root / f"review-{schema}-{mode}"
                    written = Acceptance.capacity_review(fixture, hosting, live, output, "--worker")
                    verified = read_capacity_review(written["review"], written["sha256"])
                    self.assertEqual(verified.profile, WORKERS_PAID)
                    self.assertEqual(verified.account_id, "0" * 31 + "1")
                    self.assertEqual(verified.project, "maimai-party-site")
                    self.assertEqual(
                        {p.name for p in output.iterdir()},
                        {"review.json", "entitlement.json", "upload.json", "cost.json"},
                    )
                    # No public/ tree exists: evidence uses only the hash-bound inventory.
                    self.assertFalse((live / "public").exists())
                    with self.assertRaisesRegex(ValueError, "stale"):
                        read_capacity_review(
                            written["review"],
                            written["sha256"],
                            now=tool.now() + timedelta(hours=25),
                        )
                    (output / "entitlement.json").write_bytes(b"tampered")
                    with self.assertRaisesRegex(ValueError, "integrity"):
                        read_capacity_review(written["review"], written["sha256"])


class PublicationCapacityTests(unittest.TestCase):
    """Every test runs for the Pages review here and for the Worker's in the subclass."""

    worker = False
    profile, other = PAGES_PAID, WORKERS_PAID
    target = "fictional-preview"

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path, self.digest = capacity_fixture(self.root, worker=self.worker)

    def rejected(self, value):
        raw = json.dumps(value).encode()
        self.path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "Invalid paid capacity review"):
            read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())

    def test_the_review_selects_its_own_profile_and_receipt(self):
        review = read_capacity_review(self.path, self.digest)
        original = json.loads(self.path.read_bytes())
        self.assertIs(review.profile, self.profile)
        self.assertEqual((review.project, review.plan), (self.target, original["plan"]))
        # The whole receipt, in order: a release records it and is verified against it.
        self.assertEqual(
            list(review.receipt().items()),
            [
                ("profile", self.profile.name),
                ("max_files", 100000),
                ("account_id", "a" * 32),
                (self.profile.target, self.target),
                ("plan", original["plan"]),
                ("verified_at", original["verified_at"]),
                ("billing", original["billing"]),
                ("upload_method", self.profile.upload_method),
                ("review_sha256", self.digest),
                (
                    "evidence",
                    {name: row["sha256"] for name, row in sorted(original["evidence"].items())},
                ),
            ],
        )
        self.assertNotIn(self.other.target, review.receipt())
        self.assertIn(review.receipt()["profile"], PAID_PROFILE_NAMES)

    def test_a_review_cannot_borrow_from_the_other_profile(self):
        original = json.loads(self.path.read_bytes())
        named = {key: value for key, value in original.items() if key != self.profile.target}
        for mutation in (
            {"schema_version": self.other.review_schema},
            {"profile": self.other.name},
            {"plan": self.other.plans[0]},
            {"upload_method": self.other.upload_method},
            # Both names for what is published to, and the other one alone.
            {self.other.target: self.target},
        ):
            with self.subTest(mutation=mutation):
                self.rejected({**original, **mutation})
        self.rejected({**named, self.other.target: self.target})
        self.rejected(named)
        # The other profile's schema with every one of its other fields is that profile's
        # review, not this one's.
        swapped = {
            **named,
            "schema_version": self.other.review_schema,
            "profile": self.other.name,
            "plan": self.other.plans[0],
            "upload_method": self.other.upload_method,
            self.other.target: "fictional-name",
        }
        raw = json.dumps(swapped).encode()
        self.path.write_bytes(raw)
        review = read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())
        self.assertIs(review.profile, self.other)
        for schema in ([], None, "capacity-review-1"):
            with self.subTest(schema=schema):
                self.rejected({**original, "schema_version": schema})
        raw = json.dumps([original]).encode()
        self.path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "Invalid paid capacity review"):
            read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())

    def test_staging_binds_evidence_and_excludes_unrelated_private_files(self):
        (self.root / "unrelated.json").write_text("private")
        expected = read_capacity_review(self.path, self.digest)
        staged = self.root / "staged"
        self.assertEqual(stage_capacity_review(self.path, self.digest, staged), expected)
        self.assertEqual(len(list(staged.iterdir())), 4)
        self.assertFalse((staged / "unrelated.json").exists())
        (staged / "cost.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "integrity mismatch"):
            read_capacity_review(staged / "review.json", self.digest)

    def test_hash_staleness_and_missing_evidence_reject_capacity(self):
        with self.assertRaisesRegex(ValueError, "hash or size"):
            read_capacity_review(self.path, "0" * 64)
        checked = datetime.fromisoformat(json.loads(self.path.read_bytes())["verified_at"])
        for instant in (checked - timedelta(seconds=1), checked + timedelta(hours=25)):
            with (
                self.subTest(instant=instant),
                self.assertRaisesRegex(ValueError, "stale or.*future"),
            ):
                read_capacity_review(self.path, self.digest, now=instant)
        (self.root / "entitlement.json").unlink()
        with self.assertRaises(FileNotFoundError):
            read_capacity_review(self.path, self.digest)

    def test_rejected_inputs_cannot_opt_into_a_paid_profile(self):
        original = json.loads(self.path.read_bytes())
        mutations = [
            {"plan": []},
            {"profile": "unlimited"},
            {"account_id": "unknown"},
            {self.profile.target: "../production"},
            {"plan": "free"},
            {"upload_method": "dashboard"},
            {"billing": {"amount": float("inf"), "currency": "USD", "interval": "month"}},
            {"billing": {"amount": 25, "currency": "USD", "interval": []}},
            {"extra": True},
            {"evidence": {}},
        ]
        for mutation in mutations:
            raw = json.dumps({**original, **mutation}).encode()
            self.path.write_bytes(raw)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())
        plan = '"plan": "' + original["plan"] + '"'
        self.assertIn(plan, json.dumps(original))
        raw = json.dumps(original).replace(plan, '"plan": "free", ' + plan).encode()
        self.path.write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())


class WorkerPublicationCapacityTests(PublicationCapacityTests):
    worker = True
    profile, other = WORKERS_PAID, PAGES_PAID
    target = "fictional-site"

    def test_a_worker_is_named_as_cloudflare_names_one(self):
        original = json.loads(self.path.read_bytes())
        for name in ("a", "maimai-party-site", "a" * 63, "0-0"):
            raw = json.dumps({**original, "worker": name}).encode()
            self.path.write_bytes(raw)
            with self.subTest(name=name):
                review = read_capacity_review(self.path, hashlib.sha256(raw).hexdigest())
                self.assertEqual(review.receipt()["worker"], name)
        for name in ("", "-site", "site-", "Site", "my_site", "a" * 64, "site\n", None, 7):
            with self.subTest(name=name):
                self.rejected({**original, "worker": name})

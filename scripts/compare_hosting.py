"""Compare what a host answers with a release, or two hosts with each other.

Owner tool. It reads files only; the requests are made by ``fetch_hosting_cases.mjs``.

  cases      write the comparison cases for one release
  redirects  print the redirect lines and zone rules generated for one release
  check      one host's answers against the release
  pair       a candidate host's answers against a baseline host's

A comparison passes only when every difference is explained by a written acceptance that
names the host, the exact kind of difference, a reason and who accepted it. A case that
was not fetched, a failed request, a body that could not be decoded, a server error and a
row that does not belong to its case can never be accepted.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from maimai_intelligence.hosting_addresses import (
    page_addresses,
    redirect_lines,
    zone_redirect_rules,
)
from maimai_intelligence.public_routes import ROUTE_MODEL
from scripts.hosting_cases import SCHEMA as CASES_SCHEMA
from scripts.hosting_cases import build_cases, header_rules, inventory_of, ruled_headers

ROWS_SCHEMA = "maimai-hosting-rows/1"
PAGE_FACTS = ("title", "lang", "canonical", "og_url", "robots", "hreflang")
# Failures of the comparison itself. No acceptance may cover them.
NEVER_ACCEPTED = frozenset(
    {"not-fetched", "request-error", "undecoded-body", "server-error", "case-mismatch"}
)
# Sizes that legitimately vary with the compressor; an acceptance may state a tolerance.
SIZES = frozenset({"transfer-size", "header:content-length"})
ACCEPTANCE_FIELDS = ("type", "host", "reason", "accepted_by", "accepted_on")
# An acceptance must say which values it covers, so "307 for 308" cannot also excuse a 500.
ACCEPTANCE_VALUES = ("expected", "actual", "expected_pattern", "actual_pattern", "within")
ACCEPTANCE_OPTIONS = ("group", "name_pattern", *ACCEPTANCE_VALUES)


@dataclass(frozen=True)
class Difference:
    type: str
    group: str
    name: str
    expected: Any
    actual: Any


@dataclass(frozen=True)
class Run:
    """One finished fetch: its description, its rows by case name, and its summary."""

    meta: Mapping[str, Any]
    rows: Mapping[str, Mapping[str, Any]]
    summary: Mapping[str, Any]

    @property
    def base(self) -> str:
        return str(self.meta["base"])


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cases(path: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(path.read_text("utf-8"))
    if document.get("schema") != CASES_SCHEMA or not isinstance(document.get("cases"), list):
        raise ValueError(f"{path} is not a case file")
    names = [case["name"] for case in document["cases"]]
    if len(set(names)) != len(names):
        raise ValueError(f"{path} repeats a case name")
    return document


def load_rows(path: Path, cases_sha256: str | None = None) -> Run:
    """Read one fetch result, refusing an unfinished run or one made from another case file."""
    meta: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    rows: dict[str, dict[str, Any]] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            value = json.loads(line)
            kind = value.get("kind")
            if kind == "meta" and not meta and not rows:
                meta = value
            elif kind == "summary" and not summary:
                summary = value
            elif kind == "row" and meta and not summary:
                if value["name"] in rows:
                    raise ValueError(f"Case fetched twice: {value['name']}")
                rows[value["name"]] = value
            else:
                raise ValueError(f"{path} has an unexpected or repeated {kind!r} line")
    if meta.get("schema") != ROWS_SCHEMA:
        raise ValueError(f"{path} is not a fetch result")
    if not summary:
        raise ValueError(f"{path} has no summary line; the fetch did not finish")
    if summary.get("cases") != len(rows) or meta.get("cases") != len(rows):
        raise ValueError(f"{path} does not hold the rows its own counts name")
    if cases_sha256 is not None and meta.get("cases_sha256") != cases_sha256:
        raise ValueError(f"{path} was fetched from a different case file")
    return Run(meta, rows, summary)


def select_cases(document: Mapping[str, Any], name: str | None) -> list[Mapping[str, Any]]:
    """The cases of one set. An unknown or empty set is an error, never an empty pass."""
    known = {item for case in document["cases"] for item in case["sets"]}
    if name not in known:
        raise ValueError(f"Unknown set {name!r}; the case file has {sorted(known)}")
    return [case for case in document["cases"] if name in case["sets"]]


def header_values(row: Mapping[str, Any], name: str) -> list[str]:
    return [value for key, value in row.get("headers", ()) if key == name]


def redirect_target(row: Mapping[str, Any], origin: str) -> str | list[str] | None:
    """Where a redirect leads, as a path on the same host when it stays there."""
    values = header_values(row, "location")
    if len(values) != 1:
        return values or None
    parts = urlsplit(values[0])
    if parts.scheme and f"{parts.scheme}://{parts.netloc}" == origin:
        query = f"?{parts.query}" if parts.query else ""
        return parts.path + query + (f"#{parts.fragment}" if parts.fragment else "")
    return values[0]


def body_of(row: Mapping[str, Any]) -> list[Any]:
    """The decoded body's hash and size, without the tag Pages inserts into pages."""
    html = row.get("html")
    if html:
        return [html["sha256_plain"], html["bytes_plain"]]
    return [row.get("sha256"), row.get("bytes")]


def _normal(name: str, value: str) -> str:
    """Keep a header's presence and settings; drop only what changes on every request."""
    if name in ("date", "cf-ray", "age"):
        return "*"
    if name == "server-timing":
        return ", ".join(part.split(";", 1)[0].strip() for part in value.split(","))
    if name == "report-to":
        return re.sub(r'"url":"[^"]*"', '"url":"*"', value)
    if name == "set-cookie":
        cookie, _, attributes = value.partition(";")
        kept = re.sub(r"(?i)(expires)=[^;]*", r"\1=*", attributes)
        return cookie.split("=", 1)[0] + "=*" + (";" + kept if attributes else "")
    return value


def comparable_headers(row: Mapping[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, value in row.get("headers", ()):
        out.setdefault(name, []).append(_normal(name, value))
    return out


class _Collector:
    def __init__(self) -> None:
        self.found: list[Difference] = []

    def add(self, case: Mapping[str, Any], kind: str, expected: Any, actual: Any) -> None:
        if expected != actual:
            self.found.append(Difference(kind, case["group"], case["name"], expected, actual))

    def usable(self, case: Mapping[str, Any], row: Mapping[str, Any] | None, side: str) -> bool:
        """Whether a row exists, succeeded, and is the answer to this very case."""
        if row is None:
            self.add(case, "not-fetched", side, None)
            return False
        if "error" in row:
            self.add(case, "request-error", side, row["error"])
            return False
        asked = [case["method"], case["path"], case.get("headers") or {}]
        self.add(
            case,
            "case-mismatch",
            asked,
            [row.get("method"), row.get("path"), row.get("request_headers") or {}],
        )
        if int(row.get("status") or 0) >= 500:
            self.add(case, "server-error", side, row.get("status"))
        if row.get("bytes") and not row.get("decoded", True):
            self.add(case, "undecoded-body", side, row.get("encoding"))
        again = row.get("revalidation") or {}
        if again.get("bytes") and not again.get("decoded", True):
            self.add(case, "undecoded-body", side, again.get("encoding"))
        return True


def check_rows(
    cases: Iterable[Mapping[str, Any]], run: Run, headers_text: str | None = None
) -> list[Difference]:
    """Differences between one host's answers and what the release determines.

    With the release's ``_headers`` text, the header expectations include the rules written
    for this run's hostname, so a rule that must fire on one host only is checked on that
    host and its absence is checked everywhere else.
    """
    out = _Collector()
    rules = None
    if headers_text is not None:
        rules = header_rules(headers_text, urlsplit(run.base).hostname)
    for case in cases:
        row = run.rows.get(case["name"])
        if not out.usable(case, row, "host") or row is None:
            continue
        expect = case.get("expect") or {}
        if "status" in expect:
            out.add(case, "status", expect["status"], row.get("status"))
        if "location" in expect:
            out.add(case, "redirect-target", expect["location"], redirect_target(row, run.base))
        if "sha256" in expect:
            out.add(case, "body", [expect["sha256"], expect.get("bytes")], body_of(row))
            blocks = (row.get("html") or {}).get("pages_analytics_blocks", 0)
            out.add(case, "pages-analytics-block", 0, blocks)
        expected = expect.get("headers") or {}
        if rules is not None and "headers" in expect:
            ruled = ruled_headers(rules, case["path"].split("?", 1)[0])
            expected = {**ruled, **expect.get("forced_headers", {})}
        for name, values in expected.items():
            out.add(case, f"header:{name}", values, header_values(row, name))
        # A host that offers an ETag must honour it.
        again = row.get("revalidation") or {}
        if "status" in again:
            out.add(case, "revalidation", 304, again["status"])
    return out.found


def pair_rows(
    cases: Iterable[Mapping[str, Any]], baseline: Run, candidate: Run
) -> list[Difference]:
    """Differences between a candidate host's answers and a baseline host's, case by case."""
    out = _Collector()
    for case in cases:
        old, new = baseline.rows.get(case["name"]), candidate.rows.get(case["name"])
        ready = [out.usable(case, old, "baseline"), out.usable(case, new, "candidate")]
        if not all(ready) or old is None or new is None:
            continue
        out.add(case, "status", old.get("status"), new.get("status"))
        out.add(
            case,
            "redirect-target",
            redirect_target(old, baseline.base),
            redirect_target(new, candidate.base),
        )
        out.add(case, "body", body_of(old), body_of(new))
        old_html, new_html = old.get("html") or {}, new.get("html") or {}
        out.add(
            case,
            "pages-analytics-block",
            old_html.get("pages_analytics_blocks", 0),
            new_html.get("pages_analytics_blocks", 0),
        )
        for fact in PAGE_FACTS:
            out.add(case, f"page-fact:{fact}", old_html.get(fact), new_html.get(fact))
        out.add(case, "transfer-size", old.get("bytes_wire"), new.get("bytes_wire"))
        _pair_headers(out, case, "header", old, new)
        old_again, new_again = old.get("revalidation"), new.get("revalidation")
        if old_again is not None or new_again is not None:
            old_again, new_again = old_again or {}, new_again or {}
            out.add(
                case,
                "revalidation",
                old_again.get("status", old_again.get("skipped")),
                new_again.get("status", new_again.get("skipped")),
            )
            if "status" in old_again and "status" in new_again:
                out.add(case, "revalidation-body", body_of(old_again), body_of(new_again))
                _pair_headers(out, case, "revalidation-header", old_again, new_again)
    return out.found


def _pair_headers(
    out: _Collector,
    case: Mapping[str, Any],
    kind: str,
    old: Mapping[str, Any],
    new: Mapping[str, Any],
) -> None:
    old_headers, new_headers = comparable_headers(old), comparable_headers(new)
    for name in sorted(set(old_headers) | set(new_headers)):
        out.add(case, f"{kind}:{name}", old_headers.get(name, []), new_headers.get(name, []))


def load_accepted(path: Path | None, host: str) -> list[dict[str, Any]]:
    """Written acceptances for one host. Each names an exact difference, a reason and an owner."""
    if path is None:
        return []
    rules = json.loads(path.read_text("utf-8"))
    if not isinstance(rules, list):
        raise ValueError("Acceptances must be a list")
    for rule in rules:
        shown = json.dumps(rule)[:160]
        missing = [name for name in ACCEPTANCE_FIELDS if not str(rule.get(name, "")).strip()]
        if missing:
            raise ValueError(f"Acceptance lacks {', '.join(missing)}: {shown}")
        unknown = set(rule) - {*ACCEPTANCE_FIELDS, *ACCEPTANCE_OPTIONS}
        if unknown:
            raise ValueError(f"Acceptance has unknown fields {sorted(unknown)}: {shown}")
        kind = rule["type"]
        if kind in NEVER_ACCEPTED or "*" in kind or "?" in kind:
            raise ValueError(f"This kind of difference cannot be accepted: {shown}")
        if rule["host"] != host:
            raise ValueError(f"Acceptance was written for {rule['host']}, not {host}: {shown}")
        if not set(rule) & set(ACCEPTANCE_VALUES):
            raise ValueError(f"Acceptance must say which values it covers: {shown}")
        if "within" in rule and (kind not in SIZES or not 0 < float(rule["within"]) <= 0.2):
            raise ValueError(f"A tolerance applies only to sizes, up to 20%: {shown}")
        for name in ("expected_pattern", "actual_pattern", "name_pattern"):
            re.compile(rule.get(name, ""))
    return rules


def _size(value: Any) -> float | None:
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def accepting_rule(difference: Difference, rules: Iterable[Mapping[str, Any]]) -> int | None:
    """The first acceptance that covers a difference, or None."""
    if difference.type in NEVER_ACCEPTED:
        return None
    for index, rule in enumerate(rules):
        if rule["type"] != difference.type:
            continue
        if "group" in rule and rule["group"] != difference.group:
            continue
        if "expected" in rule and rule["expected"] != difference.expected:
            continue
        if "actual" in rule and rule["actual"] != difference.actual:
            continue
        # A pattern must match the whole value, written as JSON.
        sides = (("expected_pattern", difference.expected), ("actual_pattern", difference.actual))
        if any(
            name in rule and not re.fullmatch(rule[name], json.dumps(value, ensure_ascii=False))
            for name, value in sides
        ):
            continue
        if "name_pattern" in rule and not re.search(rule["name_pattern"], difference.name):
            continue
        if "within" in rule:
            old, new = _size(difference.expected), _size(difference.actual)
            if not old or new is None or abs(new - old) / old > float(rule["within"]):
                continue
        return index
    return None


def report(
    differences: Iterable[Difference],
    rules: list[dict[str, Any]],
    coverage: Mapping[str, Any],
) -> dict[str, Any]:
    """Every difference by type and group, with what is accepted and what is not."""
    matched = [0] * len(rules)
    kinds: dict[tuple[str, str], dict[str, Any]] = {}
    for difference in differences:
        entry = kinds.setdefault(
            (difference.type, difference.group),
            {
                "type": difference.type,
                "group": difference.group,
                "count": 0,
                "accepted": 0,
                "unexplained": 0,
                "examples": [],
            },
        )
        entry["count"] += 1
        rule = accepting_rule(difference, rules)
        if rule is None:
            entry["unexplained"] += 1
            if len(entry["examples"]) < 5:
                entry["examples"].append(asdict(difference))
        else:
            entry["accepted"] += 1
            matched[rule] += 1
    by_type = [kinds[key] for key in sorted(kinds)]
    return {
        "passed": bool(coverage.get("cases")) and not any(e["unexplained"] for e in by_type),
        "unexplained": sum(entry["unexplained"] for entry in by_type),
        "accepted": sum(entry["accepted"] for entry in by_type),
        "coverage": dict(coverage),
        "differences": by_type,
        "acceptances": [
            {**rule, "matched": count} for rule, count in zip(rules, matched, strict=True)
        ],
    }


def coverage_of(
    document: Mapping[str, Any], cases: list[Mapping[str, Any]], runs: Mapping[str, Run]
) -> dict[str, Any]:
    """What was asked and what was actually fetched, so a thin run cannot pass as a full one."""
    groups: dict[str, int] = {}
    for case in cases:
        groups[case["group"]] = groups.get(case["group"], 0) + 1
    out: dict[str, Any] = {
        "release": document.get("inventory"),
        "cases": len(cases),
        "cases_with_release_expectation": sum(bool(case.get("expect")) for case in cases),
        # Judged only against another host, so `check` alone says nothing about them.
        "cases_judged_only_in_pairs": sum(not case.get("expect") for case in cases),
        "cases_by_group": dict(sorted(groups.items())),
        "hosts": {},
    }
    names = {case["name"] for case in cases}
    for label, run in runs.items():
        fetched = [row for name, row in run.rows.items() if name in names]
        encodings: dict[str, int] = {}
        for row in fetched:
            key = row.get("encoding") or "none"
            encodings[key] = encodings.get(key, 0) + 1
        out["hosts"][label] = {
            "base": run.meta.get("base"),
            "set": run.meta.get("set"),
            "user_agent": run.meta.get("user_agent"),
            "rows": len(fetched),
            "errors": sum("error" in row for row in fetched),
            "bodies_hashed": sum(
                bool(row.get("bytes")) and row.get("decoded", True) for row in fetched
            ),
            "content_encodings": dict(sorted(encodings.items())),
            "requests": run.summary.get("requests"),
            "started": run.summary.get("started"),
            "finished": run.summary.get("finished"),
        }
    return out


def _read_inventory(args: argparse.Namespace) -> dict[str, Any]:
    """Hash the folder itself. A recorded inventory, if given, must agree with it exactly."""
    inventory = inventory_of(args.public)
    if args.inventory is not None:
        opener = gzip.open if args.inventory.suffix == ".gz" else open
        with opener(args.inventory, "rt", encoding="utf-8") as handle:
            recorded = json.load(handle)
        if recorded != inventory:
            raise ValueError("The recorded inventory does not match the public folder")
    return inventory


def _finish(result: dict[str, Any], target: Path | None) -> int:
    if target is not None:
        target.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", "utf-8")
    for entry in result["differences"]:
        state = "unexplained" if entry["unexplained"] else "accepted"
        print(f"{entry['count']:>7}  {state:<11} {entry['type']} [{entry['group']}]")
        for example in entry["examples"][:2]:
            print(f"           {example['name']}: {example['expected']!r} -> {example['actual']!r}")
    coverage = result["coverage"]
    print(
        f"{'PASS' if result['passed'] else 'FAIL'}: {result['unexplained']} unexplained, "
        f"{result['accepted']} accepted, {coverage['cases']} cases "
        f"({coverage['cases_judged_only_in_pairs']} judged only in pairs)"
    )
    return 0 if result["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)

    cases = commands.add_parser("cases")
    cases.add_argument("--public", type=Path, required=True)
    cases.add_argument("--inventory", type=Path)
    cases.add_argument("--output", type=Path, required=True)
    cases.add_argument("--seed")
    cases.add_argument("--per-stratum", type=int, default=40)
    cases.add_argument("--aliases-per-stratum", type=int, default=10)
    cases.add_argument("--variants-per-stratum", type=int, default=4)

    redirects = commands.add_parser("redirects")
    redirects.add_argument("--public", type=Path, required=True)
    redirects.add_argument("--host", required=True)

    for name in ("check", "pair"):
        command = commands.add_parser(name)
        command.add_argument("--cases", type=Path, required=True)
        command.add_argument("--set", dest="case_set")
        command.add_argument("--accepted", type=Path)
        command.add_argument("--report", type=Path)
        if name == "check":
            command.add_argument("--rows", type=Path, required=True)
        else:
            command.add_argument("--baseline", type=Path, required=True)
            command.add_argument("--candidate", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "cases":
        inventory = _read_inventory(args)
        # The same encoding the release tools hash, so this equals a release's own record.
        compact = json.dumps(inventory, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(compact.encode()).hexdigest()
        document = build_cases(
            inventory,
            redirects_text=(args.public / "_redirects").read_text("utf-8"),
            headers_text=(args.public / "_headers").read_text("utf-8"),
            routes=ROUTE_MODEL,
            seed=args.seed or digest[:16],
            per_stratum=args.per_stratum,
            aliases_per_stratum=args.aliases_per_stratum,
            variants_per_stratum=args.variants_per_stratum,
        )
        document["inventory"]["sha256"] = digest
        args.output.write_text(json.dumps(document, ensure_ascii=False) + "\n", "utf-8")
        shown = {key: document[key] for key in ("seed", "inventory", "counts")}
        print(json.dumps({**shown, "cases_sha256": file_sha256(args.output)}, indent=1))
        return 0
    if args.command == "redirects":
        pages = page_addresses(inventory_names(args.public), ROUTE_MODEL)
        rules = [asdict(rule) for rule in zone_redirect_rules(args.host, ROUTE_MODEL)]
        print(json.dumps({"redirect_lines": redirect_lines(pages), "zone_rules": rules}, indent=1))
        return 0

    document = load_cases(args.cases)
    digest = file_sha256(args.cases)
    if args.command == "check":
        run = load_rows(args.rows, digest)
        selected = select_cases(document, args.case_set or run.meta.get("set"))
        differences = check_rows(selected, run, document.get("headers_text"))
        runs, judged = {"host": run}, run
    else:
        old, new = load_rows(args.baseline, digest), load_rows(args.candidate, digest)
        if not args.case_set and old.meta.get("set") != new.meta.get("set"):
            raise ValueError("The two runs fetched different sets; name one with --set")
        selected = select_cases(document, args.case_set or old.meta.get("set"))
        differences = pair_rows(selected, old, new)
        runs, judged = {"baseline": old, "candidate": new}, new
    rules = load_accepted(args.accepted, judged.base)
    return _finish(report(differences, rules, coverage_of(document, selected, runs)), args.report)


def inventory_names(public: Path) -> list[str]:
    """Every file under a public folder, so two files claiming one address are seen."""
    return [path.relative_to(public).as_posix() for path in public.rglob("*") if path.is_file()]


if __name__ == "__main__":
    sys.exit(main())

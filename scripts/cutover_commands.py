"""Write the exact requests for the cutover's zone changes, and check what the zone reads back.

Owner tool. It reads and writes files only and never contacts Cloudflare. The requests it
writes are carried out separately, each on Adam's word, and what the zone answers afterwards
is saved to a file this tool reads.

  plan     from a saved reading of the zone: the requests for each step, in order
  check    a fresh reading against the plan: before anything is applied, or after some steps;
           for the steps that are applied it also writes the requests that undo them. The
           route is accepted as applied only with both rule steps
  recover  a fresh reading of a zone that is not as planned (a step carried out in part, or
           something else changed): what of the plan is there, how to undo it, what is wrong

The steps, in the order they are applied:

  redirect-rules          four zone redirect rules: the alternative forms of song and version
                          pages keep answering 308
  missing-address-header  one zone response-header rule: every 404 answers no-store
  route                   the route that sends the hostname to the site Worker: the cutover

The request forms are those run against the account on November 29, 2026. Nothing here knows
an account or a zone: the zone comes from the reading.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from maimai_intelligence.hosting_addresses import (
    ZoneHeaderRule,
    ZoneRedirectRule,
    missing_address_header_rule,
    zone_redirect_rules,
)
from maimai_intelligence.public_routes import ROUTE_MODEL
from scripts import site_worker

READING_SCHEMA = "maimai-zone-reading-1"
REVIEW_SCHEMA = "maimai-reviewed-rules-1"
PLAN_SCHEMA = "maimai-cutover-plan-1"
CHECK_SCHEMA = "maimai-cutover-check-1"
RECOVERY_SCHEMA = "maimai-cutover-recovery-1"
STEPS = ("redirect-rules", "missing-address-header", "route")
PHASES = {
    "redirect-rules": "http_request_dynamic_redirect",
    "missing-address-header": "http_response_headers_transform",
}
# The reading's field for each phase.
READING_FIELDS = {
    "redirect-rules": "redirect_ruleset",
    "missing-address-header": "response_header_ruleset",
}
# Every field is required. A field left out or misspelt would read as "there is none", and
# a plan made from that could replace what is really there.
READING_KEYS = frozenset(
    {"schema", "read_at", "zone", *READING_FIELDS.values(), "routes", "rulesets", "page_rules"}
)
# A reading is of the zone as it is now, not as it was this morning.
MAX_READING_AGE = timedelta(minutes=15)
# What a rule is, apart from what Cloudflare adds to it (version, last_updated, ref).
RULE_FIELDS = ("action", "action_parameters", "expression", "description", "enabled")
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
# The one condition this tool can read for itself: the rule is for one named hostname.
# The hostname must be one http.host can equal: lower case, no port, nothing else.
ONE_HOSTNAME = re.compile(
    r'\(http\.host eq "([a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+)"\)'
)
EFFECTS = {
    "redirect-rules": (
        "Cloudflare answers the alternative forms of song and version pages with 308 before "
        "the site is reached, on Pages and on the Worker alike. Visible at once: such an "
        "address with no page behind it redirects before it answers 404, and these "
        "redirects carry a full address, a short body and none of the site's own headers."
    ),
    "missing-address-header": (
        "Every 404 on the hostname answers Cache-Control: no-store, whatever produced it. "
        "Visible at once on any 404 that a route Worker answers without that header today. "
        "Pages already answers its own 404s that way."
    ),
    "route": (
        "The cutover. Requests for the hostname go to the site Worker, except where a more "
        "specific route sends them elsewhere. Undone by deleting this one route: requests "
        "then reach Pages again through the unchanged DNS record."
    ),
}


def now() -> datetime:
    return datetime.now(UTC)


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text("utf-8-sig"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def moment(value: object) -> datetime:
    require(isinstance(value, str), "A time is text with an explicit timezone")
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    require(parsed.utcoffset() is not None, "An explicit timezone is required")
    return parsed


def identified(value: object) -> bool:
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def redirect_body(rule: ZoneRedirectRule) -> dict[str, Any]:
    return {
        "action": "redirect",
        "action_parameters": {
            "from_value": {
                "status_code": rule.status_code,
                "target_url": {"expression": rule.target},
                "preserve_query_string": rule.preserve_query_string,
            }
        },
        "expression": rule.expression,
        "description": rule.description,
        "enabled": True,
    }


def header_body(rule: ZoneHeaderRule) -> dict[str, Any]:
    return {
        "action": "rewrite",
        "action_parameters": {"headers": {rule.header: {"operation": "set", "value": rule.value}}},
        "expression": rule.expression,
        "description": rule.description,
        "enabled": True,
    }


def wanted_rules(host: str) -> dict[str, list[dict[str, Any]]]:
    """The rules each step adds, as request bodies, in the order they must be evaluated."""
    return {
        "redirect-rules": [redirect_body(rule) for rule in zone_redirect_rules(host, ROUTE_MODEL)],
        "missing-address-header": [header_body(missing_address_header_rule(host))],
    }


def projected(rule: Any) -> dict[str, Any]:
    return {name: rule.get(name) for name in RULE_FIELDS}


def checked_ruleset(value: Any, phase: str) -> dict[str, Any] | None:
    """One phase's entry-point ruleset as read, or None when the reading says there is none."""
    if value is None:
        return None
    require(
        isinstance(value, dict)
        and value.get("phase") == phase
        and value.get("kind") == "zone"
        and identified(value.get("id"))
        and isinstance(value.get("version"), str)
        # A ruleset with no rules is written with an empty list, never with the field left out.
        and isinstance(value.get("rules"), list),
        "The reading's " + phase + " ruleset is not a zone entry-point ruleset with its rules",
    )
    for rule in value["rules"]:
        require(
            isinstance(rule, dict)
            and identified(rule.get("id"))
            and isinstance(rule.get("action"), str)
            and isinstance(rule.get("expression"), str)
            and isinstance(rule.get("enabled"), bool)
            and isinstance(rule.get("description", ""), str)
            and isinstance(rule.get("action_parameters", {}), dict),
            "A rule in the reading is incomplete",
        )
    identifiers = [rule["id"] for rule in value["rules"]]
    require(len(set(identifiers)) == len(identifiers), "The reading repeats a rule")
    return {
        "id": value["id"],
        "version": value["version"],
        "rules": [{"id": rule["id"], **projected(rule)} for rule in value["rules"]],
    }


def checked_reading(path: Path, *, fresh: bool) -> dict[str, Any]:
    """A saved reading of the zone, reduced to what the plan and the checks compare."""
    value = read_json(path)
    require(isinstance(value, dict) and value.get("schema") == READING_SCHEMA, "Not a zone reading")
    require(
        set(value) == READING_KEYS,
        "A reading has exactly these fields, with null or [] where the zone has none: "
        + ", ".join(sorted(READING_KEYS)),
    )
    zone = value["zone"]
    require(
        isinstance(zone, dict) and identified(zone.get("id")) and isinstance(zone.get("name"), str),
        "The reading does not name its zone",
    )
    read_at = moment(value["read_at"])
    if fresh:
        require(
            timedelta(0) <= now() - read_at <= MAX_READING_AGE,
            "Read the zone again: a reading is used within 15 minutes of being taken",
        )
    routes, rulesets, page_rules = value["routes"], value["rulesets"], value["page_rules"]
    require(
        isinstance(routes, list) and isinstance(rulesets, list) and isinstance(page_rules, list),
        "The reading's routes, rulesets and page_rules are lists",
    )
    seen = []
    for route in routes:
        require(
            isinstance(route, dict)
            and identified(route.get("id"))
            and isinstance(route.get("pattern"), str)
            and (route.get("script") is None or isinstance(route.get("script"), str)),
            "A route in the reading is incomplete",
        )
        seen.append({"id": route["id"], "pattern": route["pattern"], "script": route.get("script")})
    require(len({route["id"] for route in seen}) == len(seen), "The reading repeats a route")
    reduced: dict[str, Any] = {
        "zone": {"id": zone["id"], "name": zone["name"]},
        "read_at": value["read_at"],
        "sha256": sha256(path),
        "route": sorted(seen, key=lambda route: (route["pattern"], route["id"])),
    }
    for step, field in READING_FIELDS.items():
        reduced[step] = checked_ruleset(value[field], PHASES[step])
    # What else on the zone can answer or change a request: its own rulesets in other
    # phases, and its page rules. They are not judged here, only recorded, so that a change
    # between the plan and the cutover shows.
    others = []
    for item in rulesets:
        require(
            isinstance(item, dict)
            and identified(item.get("id"))
            and all(isinstance(item.get(name), str) for name in ("phase", "kind", "version")),
            "A ruleset in the reading's list is incomplete",
        )
        # Cloudflare's own rulesets are listed too, and change without anyone here. Every
        # other ruleset is the zone's, and is recorded unless it is one of the two phases'.
        own_phase = item["kind"] == "zone" and item["phase"] in PHASES.values()
        if item["kind"] != "managed" and not own_phase:
            others.append({name: item[name] for name in ("id", "phase", "kind", "version")})
    require(
        len({item["id"] for item in rulesets}) == len(rulesets), "The reading repeats a ruleset"
    )
    for step, phase in PHASES.items():
        # The list and the ruleset read by itself are two requests: within one reading they
        # must name the same ruleset at the same version.
        listed = [
            (item["id"], item["version"])
            for item in rulesets
            if item["phase"] == phase and item["kind"] == "zone"
        ]
        own = reduced[step]
        require(
            listed == ([(own["id"], own["version"])] if own else []),
            "The reading's list of rulesets and its " + phase + " ruleset disagree",
        )
    for rule in page_rules:
        require(
            isinstance(rule, dict)
            and identified(rule.get("id"))
            and isinstance(rule.get("status"), str)
            and type(rule.get("priority")) is int
            and isinstance(rule.get("targets"), list)
            and isinstance(rule.get("actions"), list),
            "A page rule in the reading is incomplete",
        )
    require(
        len({rule["id"] for rule in page_rules}) == len(page_rules),
        "The reading repeats a page rule",
    )
    reduced["elsewhere"] = {
        "rulesets": sorted(others, key=lambda item: (item["phase"], item["id"])),
        "page_rules": sorted(
            (
                {
                    name: rule.get(name)
                    for name in ("id", "status", "priority", "targets", "actions")
                }
                for rule in page_rules
            ),
            key=lambda rule: str(rule["id"]),
        ),
    }
    return reduced


def earlier_rules(path: Path | None, reading: dict[str, Any], host: str) -> list[dict[str, Any]]:
    """Rules already in the two phases are evaluated before the new ones, and this tool
    cannot tell what an expression matches. It accepts one form by itself: a rule whose whole
    condition is another hostname. Every other rule must have been looked at by a person,
    who says why it does not get in the way. A rule nobody reviewed, and a review of a rule
    that is no longer there or reads differently, both stop the plan."""
    entries: list[Any] = []
    if path is not None:
        value = read_json(path)
        require(
            isinstance(value, dict)
            and value.get("schema") == REVIEW_SCHEMA
            and isinstance(value.get("rules"), list),
            "Not a file of reviewed rules",
        )
        entries = value["rules"]
    reviews: dict[str, Any] = {}
    for entry in entries:
        require(
            isinstance(entry, dict)
            and identified(entry.get("id"))
            and isinstance(entry.get("expression"), str)
            and all(
                isinstance(entry.get(name), str) and entry[name].strip()
                for name in ("reason", "reviewed_by", "reviewed_on")
            ),
            "A reviewed rule needs id, expression, reason, reviewed_by and reviewed_on",
        )
        date.fromisoformat(entry["reviewed_on"])
        require(entry["id"] not in reviews, "A rule is reviewed twice")
        reviews[entry["id"]] = entry
    result = []
    for step in PHASES:
        for rule in reading[step]["rules"] if reading[step] else []:
            entry = reviews.pop(rule["id"], None)
            other = ONE_HOSTNAME.fullmatch(rule["expression"])
            if entry is not None:
                require(
                    entry["expression"] == rule["expression"],
                    "A rule was reviewed when it read differently: " + str(rule["description"]),
                )
                basis = {name: entry[name] for name in ("reason", "reviewed_by", "reviewed_on")}
            else:
                require(
                    other is not None and other[1] != host,
                    "A rule already on the zone is evaluated before the new ones and has not "
                    "been reviewed: " + str(rule["description"]),
                )
                basis = {"reason": "Its whole condition is another hostname: " + other[1]}
            result.append(
                {
                    "step": step,
                    "id": rule["id"],
                    "description": rule["description"],
                    "expression": rule["expression"],
                    "enabled": rule["enabled"],
                    **basis,
                }
            )
    require(not reviews, "A reviewed rule is not on the zone: " + ", ".join(sorted(reviews)))
    return result


def rule_requests(zone: str, phase: str, ruleset: dict[str, Any] | None, bodies: list[Any]) -> Any:
    """Add rules to a phase: appended one by one to an existing ruleset, so the rules already
    there are kept and stay first, or as a new entry-point ruleset where the reading says,
    in so many words, that there is none."""
    if ruleset is None:
        path = f"/zones/{zone}/rulesets/phases/{phase}/entrypoint"
        return [{"method": "PUT", "path": path, "body": {"rules": bodies}}]
    path = f"/zones/{zone}/rulesets/{ruleset['id']}/rules"
    return [{"method": "POST", "path": path, "body": body} for body in bodies]


def route_pattern(host: str) -> str:
    return host + "/*"


def check_route(route: dict[str, Any], host: str) -> None:
    """A route already on the zone must either be unable to match this hostname, or be what
    was tested beside the new route: a plain, more specific path on it, to a named Worker.

    A pattern may begin with a scheme, hostnames match without regard to case, and ``*``
    stands for any run of characters. A route with no Worker sends its requests past every
    Worker, so it would keep part of the site on Pages."""
    pattern = route["pattern"]
    scheme, name, slash, path = site_worker.route_parts(pattern)
    if not site_worker.route_reaches(pattern, host):
        return
    require(
        scheme is None
        and name == host
        and slash == "/"
        and path != ""
        and not path.startswith("*")
        and isinstance(route["script"], str)
        and route["script"].strip() != "",
        "A route that can match this hostname is not a plain, more specific route to a named "
        "Worker: " + pattern,
    )


def check_before(host: str, worker: str, reading: dict[str, Any]) -> None:
    """Refuse a zone the new rules and route would not behave on as they were tested."""
    name = reading["zone"]["name"]
    require(host == name or host.endswith("." + name), "The hostname is not in the reading's zone")
    for step, bodies in wanted_rules(host).items():
        for rule in reading[step]["rules"] if reading[step] else []:
            require(
                all(
                    rule["description"] != body["description"]
                    and rule["expression"] != body["expression"]
                    for body in bodies
                ),
                "The zone already has a rule of the " + step + " step; check it instead",
            )
    for route in reading["route"]:
        check_route(route, host)
        # The plan's starting state is one in which the site Worker answers nobody on
        # this hostname. A more specific route to it would already be answering, and
        # without the rules.
        require(
            not (route["script"] == worker and site_worker.route_reaches(route["pattern"], host)),
            "A route already sends requests for this hostname to the site Worker: "
            + route["pattern"],
        )


def plan(host: str, worker: str, reading_path: Path, review_path: Path | None) -> dict[str, Any]:
    require(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", worker) is not None,
        "Invalid Worker name",
    )
    reading = checked_reading(reading_path, fresh=False)
    check_before(host, worker, reading)
    earlier = earlier_rules(review_path, reading, host)
    zone = reading["zone"]["id"]
    wanted = wanted_rules(host)
    steps = [
        {
            "name": step,
            "effect": EFFECTS[step],
            "requests": rule_requests(zone, phase, reading[step], wanted[step]),
        }
        for step, phase in PHASES.items()
    ]
    steps.append(
        {
            "name": "route",
            "effect": EFFECTS["route"],
            "requests": [
                {
                    "method": "POST",
                    "path": f"/zones/{zone}/workers/routes",
                    "body": {"pattern": route_pattern(host), "script": worker},
                }
            ],
        }
    )
    return {
        "schema": PLAN_SCHEMA,
        "host": host,
        "worker": worker,
        "zone": reading["zone"],
        "reading": {"sha256": reading["sha256"], "read_at": reading["read_at"]},
        "reviewed": None if review_path is None else {"sha256": sha256(review_path)},
        "route_folders": [
            f"/{locale}/{kind}/" for locale in ROUTE_MODEL.locales for kind in ROUTE_MODEL.kinds
        ],
        "earlier_rules": earlier,
        "before": {name: reading[name] for name in (*STEPS, "elsewhere")},
        "steps": steps,
    }


def checked_plan(path: Path, approved: str, source: Path, review: Path | None) -> dict[str, Any]:
    """A plan file is accepted when it is the file that was approved, by its SHA-256, and is,
    whole, what this tool writes from the reading and the review it was made from."""
    require(
        sha256(path) == approved.lower(),
        "This is not the plan that was approved: its SHA-256 differs",
    )
    value = read_json(path)
    require(isinstance(value, dict) and value.get("schema") == PLAN_SCHEMA, "Not a cutover plan")
    require(
        isinstance(value.get("host"), str) and isinstance(value.get("worker"), str),
        "The plan is incomplete",
    )
    require(
        value == plan(value["host"], value["worker"], source, review),
        "The plan is not what this tool writes from that reading and review; make it again",
    )
    return value


def phase_state(step: str, before: Any, current: Any, wanted: list[Any], zone: str) -> Any:
    """What one phase holds now, against the plan: which planned rules are there, how to
    remove them, and anything that is not as it was or as planned."""
    earlier = before["rules"] if before else []
    rules = current["rules"] if current else []
    problems = []
    if before is not None and (current is None or current["id"] != before["id"]):
        problems.append("The " + step + " ruleset that was there before is gone or replaced")
    if rules[: len(earlier)] != earlier:
        problems.append(
            "A rule that was there before the " + step + " step has changed, moved or gone"
        )
    # A rule that was there before is never one of ours, whatever it now says: it is told
    # apart by its identifier, so an undo can never name it.
    known = {rule["id"] for rule in earlier}
    rest = [rule for rule in rules if rule["id"] not in known]
    ours = [rule for rule in rest if projected(rule) in wanted]
    if len(ours) != len(rest):
        problems.append("The zone has a rule that was neither there before nor planned: " + step)
    if not ours:
        state = "absent"
        if before is None and current is not None:
            # The plan would create this ruleset. One that has appeared, even empty, is news.
            problems.append("The " + step + " ruleset did not exist when the plan was made")
    elif rules == earlier + ours and [projected(rule) for rule in ours] == wanted:
        state = "complete"
    else:
        state = "partial"
    if ours and before is None and len(ours) == len(rules):
        # The step created the ruleset and it holds nothing else: it is removed whole.
        undo = [{"method": "DELETE", "path": f"/zones/{zone}/rulesets/{current['id']}"}]
    else:
        undo = [
            {
                "method": "DELETE",
                "path": f"/zones/{zone}/rulesets/{current['id']}/rules/{rule['id']}",
            }
            for rule in reversed(ours)
        ]
    return {"state": state, "undo": undo, "problems": problems}


def zone_state(value: dict[str, Any], reading: dict[str, Any]) -> dict[str, Any]:
    """Every step's state on the zone now, and anything else that differs from the plan."""
    host, worker, zone = value["host"], value["worker"], value["zone"]["id"]
    before = value["before"]
    wanted = wanted_rules(host)
    states = {
        step: phase_state(step, before[step], reading[step], wanted[step], zone) for step in PHASES
    }
    known = {route["id"] for route in before["route"]}
    problems = []
    if [route for route in reading["route"] if route["id"] in known] != before["route"]:
        problems.append("A route that was there before has changed or gone")
    new = [route for route in reading["route"] if route["id"] not in known]
    ours = [
        route
        for route in new
        if route["pattern"] == route_pattern(host) and route["script"] == worker
    ]
    if len(ours) != len(new):
        problems.append("The zone has a route that was neither there before nor planned")
    states["route"] = {
        "state": "absent" if not ours else "complete" if len(ours) == 1 else "partial",
        # Also true for a route that is not the planned one: another spelling of the
        # pattern, or an earlier route changed to name the site Worker.
        "reaches_worker": any(
            route["script"] == worker and site_worker.route_reaches(route["pattern"], host)
            for route in reading["route"]
        ),
        "undo": [
            {"method": "DELETE", "path": f"/zones/{zone}/workers/routes/{route['id']}"}
            for route in ours
        ],
        "problems": problems,
    }
    elsewhere = []
    if reading["elsewhere"]["rulesets"] != before["elsewhere"]["rulesets"]:
        elsewhere.append("A ruleset in another phase was added, changed or removed")
    if reading["elsewhere"]["page_rules"] != before["elsewhere"]["page_rules"]:
        elsewhere.append("A page rule was added, changed or removed")
    return {"steps": states, "elsewhere": elsewhere}


def opened(args: argparse.Namespace) -> Any:
    """The approved plan and a fresh reading of its zone, for check and recover."""
    value = checked_plan(args.plan, args.plan_sha256, args.planned_from, args.reviewed)
    reading = checked_reading(args.reading, fresh=True)
    require(reading["zone"] == value["zone"], "The reading is of another zone")
    record = {
        "host": value["host"],
        "worker": value["worker"],
        "zone": value["zone"],
        "plan_sha256": sha256(args.plan),
        "reading": {"sha256": reading["sha256"], "read_at": reading["read_at"]},
    }
    return record, zone_state(value, reading)


def rules_the_route_lacks(present: Any) -> list[str]:
    """The rule steps that are not among ``present`` although the route is. The rules go in
    before the route and come out after it, so the Worker never answers visitors without
    them: a zone with the route and without a rule step is in no state the cutover or its
    rollback passes through."""
    if "route" not in present:
        return []
    return [step for step in PHASES if step not in present]


def check(args: argparse.Namespace) -> dict[str, Any]:
    """The zone is exactly the plan's starting state plus the steps named, or this refuses."""
    applied = list(args.applied)
    require(
        len(set(applied)) == len(applied) and set(applied) <= set(STEPS), "Unknown or repeated step"
    )
    lacking = rules_the_route_lacks(applied)
    require(
        not lacking,
        "The route is named as applied without "
        + " and ".join(lacking)
        + ". The rules go in before the route and come out after it, so check approves no"
        " such state: use recover",
    )
    record, state = opened(args)
    for step in STEPS:
        found = state["steps"][step]
        require(not found["problems"], "; ".join(found["problems"]))
        expected = "complete" if step in applied else "absent"
        require(
            found["state"] == expected,
            "The " + step + " step is " + found["state"] + " on the zone, not " + expected,
        )
    require(not state["elsewhere"], "; ".join(state["elsewhere"]))
    # A route that is not a step of the plan can send this hostname to the site Worker
    # too, and the steps named do not speak for it. The plan refuses a zone that starts
    # that way; this holds the same line for whatever is read now.
    if state["steps"]["route"]["reaches_worker"]:
        lacking = rules_the_route_lacks({*applied, "route"})
        require(
            not lacking,
            "A route on the zone sends this hostname to the site Worker without "
            + " and ".join(lacking)
            + ": use recover",
        )
    return {
        "schema": CHECK_SCHEMA,
        **record,
        "applied": [step for step in STEPS if step in applied],
        "matches": (
            "the plan's starting state"
            if not applied
            else "the plan's starting state plus the applied steps"
        )
        + ", in what a reading covers: the redirect and response-header rules, the routes, "
        "the zone's other rulesets by version, and its page rules",
        "undo": {step: state["steps"][step]["undo"] for step in STEPS if step in applied},
    }


def recover(args: argparse.Namespace) -> dict[str, Any]:
    """For a zone that is not as planned. It reports and never approves: which steps are
    there in whole or in part, the requests that remove what is there, and what is wrong."""
    record, state = opened(args)
    problems = [problem for step in STEPS for problem in state["steps"][step]["problems"]]
    # Any route to the site Worker sends visitors to it, the planned one or not; a rule step
    # protects them only when the whole of it is there.
    found = {step: state["steps"][step]["state"] for step in STEPS}
    present = [step for step in PHASES if found[step] == "complete"]
    if found["route"] != "absent" or state["steps"]["route"]["reaches_worker"]:
        present.append("route")
    lacking = rules_the_route_lacks(present)
    if lacking:
        problems.append(
            "A route to the site Worker is on the zone without the whole of "
            + " and ".join(lacking)
            + ": the Worker is answering visitors without those rules. Delete the route first"
        )
    return {
        "schema": RECOVERY_SCHEMA,
        **record,
        "steps": found,
        "undo": {step: held["undo"] for step, held in state["steps"].items() if held["undo"]},
        "problems": problems + state["elsewhere"],
    }


def save(path: Path, value: Any) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan")
    planner.add_argument("--host", required=True)
    planner.add_argument("--worker", required=True)
    planner.add_argument("--reading", type=Path, required=True)
    for name in ("check", "recover"):
        command = commands.add_parser(name)
        command.add_argument("--plan", type=Path, required=True)
        command.add_argument(
            "--plan-sha256", required=True, help="As printed when the plan was written"
        )
        command.add_argument(
            "--planned-from", type=Path, required=True, help="The reading the plan was made from"
        )
        command.add_argument("--reading", type=Path, required=True, help="A fresh reading")
        if name == "check":
            command.add_argument("--applied", nargs="*", default=[], choices=STEPS)
    for command in commands.choices.values():
        command.add_argument("--reviewed", type=Path, help="Reviews of rules already on the zone")
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    shown: Any
    if args.command == "plan":
        value = plan(args.host, args.worker, args.reading, args.reviewed)
        shown = {"steps": [(step["name"], len(step["requests"])) for step in value["steps"]]}
    elif args.command == "check":
        value = check(args)
        shown = {name: value[name] for name in ("applied", "matches", "undo")}
    else:
        value = recover(args)
        shown = {name: value[name] for name in ("steps", "undo", "problems")}
    save(args.output, value)
    print(
        json.dumps({**shown, "written": str(args.output), "sha256": sha256(args.output)}, indent=1)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

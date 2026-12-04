# The cutover's zone changes

Moving the site from Pages to a Worker with static assets changes three things on the
Cloudflare zone, and nothing else: the DNS record and the Pages project stay as they are.
`scripts/cutover_commands.py` writes the exact request for each change and checks what the
zone reads back. It reads and writes files only. It never contacts Cloudflare and knows no
account or zone: those come from a reading of the zone that is saved to a file.

Carrying out a request is a change to the account. Each one needs the owner's word when it
is reached. Writing a plan needs nothing.

## The three steps

Applied in this order:

1. **`redirect-rules`**: four zone redirect rules. The alternative forms of song and
   version pages (`/index.html`, `/index/`, `/index`, and the address without its slash)
   keep answering 308, for `GET` and `HEAD` only, on this hostname only. The rules come from
   the same function as the comparison's cases
   ([Comparing a host with a release](HOSTING_COMPARISON.md)). They are appended to the
   zone's redirect ruleset, so the rules already there stay first.
2. **`missing-address-header`**: one zone response-header rule. Every 404 on the hostname
   answers `Cache-Control: no-store`. A Worker with static assets gives a missing address
   the cache lifetime of its folder, so a file asked for before it is published would
   otherwise stay missing in that browser for up to a year.
3. **`route`**: the route `<hostname>/*` to the site Worker. This is the cutover. More
   specific routes on the hostname keep going where they go today.

The rules go in before the route, so the Worker never answers visitors without them.

What each step changes for visitors, and how each statement is known:

- **Redirect rules.** They answer in front of whatever serves the site. Measured on
  November 29, 2026 on a hostname inside the zone served by a Worker with static assets:
  every alternative form of the sampled pages answered 308, an alternative form with no
  page behind it redirected before it answered 404, and these redirects carried a full
  address in `Location`, a short HTML body and none of the site's own headers. That they
  answer the same way in front of Pages follows from the order in which Cloudflare handles a
  request. It has not been measured.
- **Header rule.** Measured the same day for a 404 from a Worker with static assets: it
  answered `no-store`. The rule is for every 404 on the hostname, so it also applies to a
  404 from Pages, which answers `no-store` by itself already, and to a 404 from one of the
  route Workers, some of which send no `Cache-Control` on a 404 today. Neither of those was
  measured.
- **Route.** Every request that no more specific route takes goes to the Worker.

**Rolling back the cutover is one request:** delete the route. Requests then reach Pages
again through the unchanged DNS record. Measured on November 28, 2026 on a test hostname in
front of a one-page Pages project: about a second, seen from one location. The rules may
stay. Releases never touch the route ([Owner publication](OWNER_PUBLICATION.md)).

## A reading of the zone

A reading is a JSON file with what six read-only requests return. Keep it outside the
repository; it holds the zone's identifiers. It has exactly these fields:

```json
{
  "schema": "maimai-zone-reading-1",
  "read_at": "2026-12-01T12:00:00Z",
  "zone": {"id": "ZONE_ID", "name": "maimai.party"},
  "redirect_ruleset": {},
  "response_header_ruleset": null,
  "routes": [],
  "rulesets": [],
  "page_rules": []
}
```

- `zone.name`: from `GET /zones/ZONE_ID`.
- `redirect_ruleset`: the `result` of
  `GET /zones/ZONE_ID/rulesets/phases/http_request_dynamic_redirect/entrypoint`.
- `response_header_ruleset`: the `result` of
  `GET /zones/ZONE_ID/rulesets/phases/http_response_headers_transform/entrypoint`.
- `routes`: the `result` of `GET /zones/ZONE_ID/workers/routes`.
- `rulesets`: the `result` of `GET /zones/ZONE_ID/rulesets`, the list of every ruleset.
- `page_rules`: the `result` of `GET /zones/ZONE_ID/pagerules`.

A zone with no ruleset in a phase answers that request with HTTP 404 and error 10003
("could not find entrypoint ruleset"). Write `null` for it. Any other failure is not a
reading. Every field must be there, spelt as above, and a ruleset with no rules is written
with `"rules": []`: a field left out would read as "the zone has none", and a plan made from
that would replace what is really there.

## Rules already on the zone

Rules already in the two phases are evaluated before the new ones, and the tool cannot tell
what an expression matches. It accepts one form by itself: a rule whose whole condition is
another hostname, such as `(http.host eq "www.maimai.party")`. Any other rule stops the plan
until a person has looked at it and written why it does not get in the way, in a file given
with `--reviewed`:

```json
{
  "schema": "maimai-reviewed-rules-1",
  "rules": [
    {
      "id": "RULE_ID",
      "expression": "the rule's expression, exactly as the reading has it",
      "reason": "Why it cannot answer a request the new rules are for",
      "reviewed_by": "Adam",
      "reviewed_on": "2026-12-01"
    }
  ]
}
```

A review of a rule that is gone, or that now reads differently, also stops the plan. The
plan lists every earlier rule with the reason it was accepted.

Routes already on the zone are judged by the tool. One that cannot match the hostname is no
concern. One that can must be what was tested beside the new route: a plain path on the
hostname, more specific than `/*`, to a named Worker. A scheme, a wildcard in the hostname,
a path that is empty or begins with a wildcard, or a route with no Worker stops the plan.

## Commands

Run from the repository root with the project environment and `PYTHONPATH` set to `src` and
the root, as for the comparison tools. Outputs go to a work folder outside the source tree
and are never overwritten.

```powershell
# The requests, from a reading. It prints the plan's SHA-256.
python -m scripts.cutover_commands plan --host maimai.party --worker maimai-party-site `
  --reading <work>\reading-1.json --output <work>\cutover-plan.json

# Just before applying anything: a fresh reading must still match the plan.
python -m scripts.cutover_commands check --plan <work>\cutover-plan.json `
  --plan-sha256 <the approved plan's SHA-256> --planned-from <work>\reading-1.json `
  --reading <work>\reading-2.json --output <work>\check-before.json

# After applying steps: name every step that is applied now.
python -m scripts.cutover_commands check --plan <work>\cutover-plan.json `
  --plan-sha256 <the approved plan's SHA-256> --planned-from <work>\reading-1.json `
  --reading <work>\reading-3.json --applied redirect-rules missing-address-header `
  --output <work>\check-rules.json

# When the zone is not as planned: what is there, how to undo it, what is wrong.
python -m scripts.cutover_commands recover --plan <work>\cutover-plan.json `
  --plan-sha256 <the approved plan's SHA-256> --planned-from <work>\reading-1.json `
  --reading <work>\reading-4.json --output <work>\recover.json
```

Add `--reviewed <work>\reviewed-rules.json` to every command when the plan was made with
one.

**`plan`** writes, for each step, its requests (method, path and body) and what it changes
for visitors, beside the state the zone was read in. Where a phase already has a ruleset,
each rule is one `POST` that appends it. Where the reading says there is none, the ruleset
is created with one `PUT`. The request forms are those run against the account on
November 29, 2026. `plan` refuses when the hostname is not in the reading's zone, when a
rule of a step is already there, and for the rules and routes described above.

**The plan's SHA-256 is what identifies the plan that was approved.** The files are
unsigned. Quote that value when asking for the owner's word, and give it to `check` and
`recover`, which refuse any other file. They also rebuild the whole plan from the reading
it was made from and refuse a plan that differs, so a plan cannot be edited to match a zone
that has changed.

**`check`** takes a reading no more than 15 minutes old and compares what the rules and
routes are, not the version numbers and timestamps Cloudflare keeps beside them:

- Every rule and route that was there for the plan is unchanged and, for rules, still
  first and in the same order. A ruleset that was there is the same one; a ruleset the plan
  would create has not appeared in the meantime.
- Each step named with `--applied` is there exactly as planned: the same rules in the same
  order, switched on, and the one route to the named Worker.
- Nothing else was added to those two phases or to the routes. A step that is there but not
  named is refused, and so is one that is named but not there, or there in part.
- The zone's other rulesets (every one that is not Cloudflare's own) have the versions
  they had, none was added or removed, and the page rules are as they were. These are
  recorded, not judged: the plan lists them under `before.elsewhere` for a person to
  read.

For the applied steps `check` also writes the requests that undo them, now that the zone
has given the new rules and the route their identifiers: one `DELETE` per rule, last rule
first; the whole ruleset where the step created it and it holds nothing else; one `DELETE`
for the route. Keep the check file from right after the cutover: its `undo.route` is the
rollback.

**`recover`** is for a zone `check` refuses. It takes the same approved plan and a
reading no more than 15 minutes old. The four redirect rules are four requests,
and a step can stop part-way; something else may have changed. `recover` never approves
anything. It says, for each step, whether it is absent, complete or there in part, gives
the requests that remove whatever of the plan is there, and lists what is wrong. The
route's rollback is given even when the rules have drifted.

## What this does not show

- That a request was carried out by the person the plan was shown to, or at all. `check`
  shows what the zone held when it was read, and a reading is a file someone saved.
- Anything a reading does not cover: account-level bulk redirects, which answer before
  these rules; DNS records; Worker custom domains; zone settings; what the rules inside
  the other rulesets say. Read those separately before the cutover.
- That the rules answer as intended on the production hostname, in front of Pages, or for
  a 404 produced by a route Worker's own code. They were tried switched on, on a hostname
  inside this zone served by a Worker with static assets, while the zone was on the Pro
  plan, from one location.
- That a Free zone runs them. A Free zone accepted the four redirect rules switched off.
  The response-header rule has not been sent to a Free zone at all, and neither kind has
  been tried switched on there.
- How fast a change reaches every Cloudflare location.
- Anything about the Worker itself. The comparison tools cover what it serves.

Once the downgrade takes effect, rollback by deleting the route ends; use the explicitly recorded Worker version through the release recorder.

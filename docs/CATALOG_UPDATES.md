# Catalog updates

The persistent inventory updater refreshes metadata and supplemental transcriptions
as part of every online `prepare --registry` invocation. This is the normal
product pipeline, not a separate backfill script. See
[the source waterfall](CATALOG_WATERFALL.md) for matching, validation and cache rules.
Persistent title states, public mapping reconciliation and bounded song artwork
are described in [sustainable coverage](SUSTAINABLE_COVERAGE.md).

Direct `scripts/update_catalog.py publish` and `refresh` are retired. Both refuse
before network access, subprocesses, locks, candidate verification or state writes.
Prepare candidates with explicit retained inputs, then assemble and publish through
`scripts/prepare_data_release.py` and `scripts/release_driver.py`, as described in
[Owner publication](OWNER_PUBLICATION.md).

After a driver publication, use a store **without `latest.json`**, with explicit
`--previous-browser`, `--previous-public`, `--package` (or `--revision` for a full
source update) and `--registry`. The public
input is the current retained driver release's `public/`; browser, package and
registry come from its retained catalog run (or the last catalog run for an
interface-only release). The driver does not advance the legacy store pointer.
Use a fresh store; preserve the old store and its publication/attempt records.

The installed library still reads historical pointers. Both `_retain_public_inputs`
and `verify_candidate` refuse an explicit preceding public identity that differs
from an existing pointer. With no pointer they permit explicit previous public
inputs, even when historical `runs/*/publication.json` records exist; without those
explicit inputs, historical publications cause refusal. No tool infers staleness
from an offline pointer or deletes it automatically.

Owner `prepare` always enables the existing Web Analytics CSP
allowance. This is a fixed owner-workflow policy, not inferred from page text;
it neither configures an account nor inserts a new analytics token.
It also requires the complete packaged export-artwork inventory. Supply
`--export-artwork-source PATH` to select a reviewed input store, or omit it to
use `--previous-public` (otherwise the verified `latest.json` public directory).
An initial owner run must supply an explicit artwork store. A missing or corrupt
image stops preparation before source acquisition; there is no thumbnail-only
owner fallback. A newer packaged artwork index may require a newer explicit store.

`attempt.json` records the resolved artwork source and checksums of every reviewed
image, excluding unrelated files. The packaged index is bound by implementation
identity. `release-inputs.json` and `ready.json.release_inputs` bind those checksums
and the analytics boolean. Continuations preserve these inputs; relocated artwork
is accepted only with the same verified bytes. Source replay requires the same
release-input receipt. Artwork is rechecked after rendering and during candidate
verification. Installed synthetic preparations remain opt-in through
`--export-artwork-source` and `--preserve-web-analytics`; the generic release
planner and interface-only release defaults are unchanged.

The candidate planner retains verified catalog/startup/index references and the
permalink ledger. The owner preparation tools additionally retain every previously
published path and reject changed immutable bytes. Publish the assembled release,
not the raw candidate. The library's 20,000-file default guard remains; reviewed
production assembly retains the 100,000-file and 25 MiB-per-file limits.

New official inventory admissions and primary corpus pin changes still follow
[the accepted inventory workflow](REGISTRY_IMPLEMENTATION.md#owner-preparation).

`python -m scripts.update_catalog` is the owner-run candidate preparation
workflow. It has no public endpoint, GitHub deployment workflow or hosted
trigger. Contributions continue through ordinary pull requests; only
arussin's authenticated owner environment can publish the official site.

Since 19 December 2026 a weekly task in that owner environment (Claude, on
Adam's PC, Saturdays) runs this workflow when the official song list is ahead of
the site. Adam's standing approval of that day covers a catalog release of new
official songs to both hosts when every check of the procedure passes, with a
summary email to him after a publication or a failed attempt. It does not cover
interface releases, a possible match between a new song and an existing one
(still decided by a person), a refusal by the release tools, a check showing
anything beyond the accepted kinds, or a rollback other than the one below: the
task stops and tells him. The approval record of each such release quotes his
words, says that he had not seen that release's checks, and what they showed.

On 20 December 2026 Adam added one rollback to that task: when the live checks
taken after the Worker deploy and a settled watch fail, and fail again on one
retake 60 seconds later, the task puts the Worker back to the version that
deploy replaced, at 100%, through the Cloudflare API, checks that visitors are on
the previous release again, and tells him at once. Pages then still holds the new
release as the fallback; its rollback stays his, in the dashboard, and the route
is not deleted meanwhile. A watch that never settled, a deploy that replaced an
unexpected version and a visitor error rate on its own are not covered: the task
changes nothing and tells him. As of that day the request had not been sent to
the production Worker; the Worker rollbacks rehearsed earlier went through
Wrangler (see "Rollback" in `OWNER_PUBLICATION.md`).

Run from the repository with the package installed (or `PYTHONPATH=src;.` on
Windows). Source preparation also needs Pillow for existing artwork conversion.
The tools preserve research qualifications and do not access personal scores,
report archives or the private report service.

## Prepare an update

For a full source update, first review the upstream commit and set its exact SHA
in `maimai_analyzer.dataset.SOURCE_LOCK` through the normal code review/checks.
The workflow deliberately refuses a different revision; it never follows an
unreviewed upstream branch automatically.

```text
python -m scripts.update_catalog prepare --store output/catalog-updates --previous-browser output/site/lab --previous-public output/site/public --revision e164add85213bab150e1487d5eb15ccb631aedb9 --artwork-cache output/artwork-cache/downloads --overrides config/mai-notes-overrides.json
```

This captures the pinned public chart text, verifies its Git blob hashes,
extracts exact difficulties, builds profiles and pattern/Flow data, restores
decimal constants, refreshes SEGA jacket metadata (reusing cached artwork), and
fetches the mai-notes metadata index once. Profile and overview caches under the
update store are bound to source bytes and implementation hashes; unchanged
analysis can be reused across candidate runs. Existing curated version logos and
search aliases retain their reviewed source pins. Updating the search-alias pin
uses the existing [song search preparation](SONG_SEARCH.md) before this workflow.

To refresh mai-notes and prepare a release from an already accepted chart package:

```text
python -m scripts.update_catalog prepare --store output/catalog-updates --previous-browser output/site/lab --previous-public output/site/public --package output/challenge-constants-v1 --overrides config/mai-notes-overrides.json
```

This mode preserves chart analysis. It is also the first-run path for adding
mai-notes to the currently accepted catalog. Use `--mai-notes-snapshot PATH` to
replay an explicitly retained metadata file. With `--offline`, that snapshot is
required and source/artwork acquisition uses only available caches. Reports
distinguish a retained snapshot from a fresh download.

Each invocation creates a fresh `STORE/runs/RUN_ID/` containing:

- `report.md`: counts and review instructions.
- `changes.json`: chart additions/removals/changes and player-link changes.
- `mai-notes-audit.json`: retained and new player-link coverage.
- `registry/`: the accepted registry for the next update.
- `previous-public.json`: bound preceding manifest/permalink identities when supplied
  or resolved from the current publication. Exact source replay requires those same inputs.
- `release-inputs.json`: bound export-artwork inventory and explicit analytics allowance;
  source locations are retained privately in `attempt.json`.
- `source-captures.json` and `source-audit.json`: reproducible inputs, metadata gaps,
  validation outcomes and provider failures for online registry updates.
- `package/`: the complete versioned research package with its link index.
- `browser/`: a preview retaining earlier catalog versions and deep links.
- `public/`: allowlisted candidate assets, used as input to owner release assembly.
- `ready.json`: source/implementation identity and every public file's checksum.

The readiness receipt is written last. Downloads, validation or partial writes
that fail cannot produce a ready candidate. Preparation never advances `latest.json`.
Inputs are never overwritten. A writer lock prevents overlapping updates. After
a process crash, inspect its PID and run state before removing a stale lock;
there is no automatic lock expiry or forced takeover.

For subsequent updates, use the previously published run's `browser/` as
`--previous-browser`, and its `package/` for a metadata-only refresh. This retains
all accepted releases. A historical `STORE/latest.json` describes only the retired
publisher; neither candidate preparation nor the driver advances it.

## Review and publish

Serve the candidate's `browser/` or `public/` using a local static server. Check
the change report, affected rows and comparisons, mobile wrapping, old links and
the new source's metadata coverage. Source code must pass the repository's
required checks and be merged to `main` before publication.

Use the driver procedure in [Owner publication](OWNER_PUBLICATION.md): prepare,
check the uploaded version (and Pages preview in both-hosts), record Adam's approval
(his own for that release, or the standing approval above for a catalog update),
deploy, check the live host, then retain. Both-hosts publishes Pages first and then
the Worker. Worker-only requires an observed Free zone and publishes only the Worker.

An interrupted command retains its attempt receipt; inspect account history before
repeating. Worker-only rollback uses an explicit recorded UUID through the recorder,
a separate approval and numbered recovery records. It never deletes the route.
After rollback, keep both releases: tabs from the abandoned version may need reloads.
Preparation from separate content and retained-history bases is not implemented.

## mai-notes link rules

The legacy package-only link path makes one bounded request to
<https://mai-notes.com/data/manifest.json> per online preparation, with no retries,
redirect following, account access or chart/audio downloads. HTTP errors and
invalid index schemas stop that legacy path. Registry updates use the resilient
[waterfall](CATALOG_WATERFALL.md), including public transcription acquisition. This is a public site asset, not a
documented stable integration API; recheck the source contract if it changes.

Link discovery requires a unique normalized title **and artist**, STD/DX format,
and exact difficulty, plus `has_chart_data: true`. Normalization permits Unicode
width, case and spacing differences, not fuzzy title guesses. Duplicate local or
provider identities remain unresolved. Levels/constants are not identity keys.
Each published link is bound to our chart ID and source hash. A missing or
uncertain mapping produces no link or placeholder. The row's difficulty selector
updates the plain `mai-notes simai player` link beside YouTube; comparison
selections and similar-chart cards use the same helper.

`config/mai-notes-overrides.json` holds explicit reviewed naming exceptions:

```json
[
  {
    "chart_id": "exact local chart ID",
    "source_hash": "exact current chart source SHA-256",
    "mai_notes_id": "exact provider chart UUID",
    "evidence": "What was checked to establish this specific chart match"
  }
]
```

Overrides cannot change format/difficulty or map multiple charts to one player.
Stale exceptions stop preparation for review. The public index contains only
link identities and provenance timestamps/hashes. Provider score fields, raw
responses and matching audits never enter public assets. Browsing, searching and
changing difficulty make no requests to mai-notes; following a link opens their
player without a referrer. These links are display conveniences and do not
qualify research charts for personal recommendations. Earlier catalog versions
without a player index remain usable and show only their existing links.

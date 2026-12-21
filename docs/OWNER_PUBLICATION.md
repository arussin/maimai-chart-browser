# Owner publication and rollback

For the fixed Access-protected Worker-only rehearsal, use
[Staging rehearsal](STAGING_REHEARSAL.md). Its evidence never authorizes production.

## Current production

Since 21 December 2026 (17:07 UTC) production is version
`61e3bf2e-b35d-4a73-bd11-1ff4b047cb77` of the Worker `maimai-party-site`, an
interface release built from `main` at
`08a4092cf9b7d27b798bb0cc2b5928f1954b7c79` (pull request 112). It renews the
copy of the Diving-Fish and LXNS song lists that tracker imports are matched
with, applies twelve reviewed artist spellings, and shows a China tracker
profile's Best 50 total as its rating
([Direct imports](DIRECT_IMPORTS.md)). The catalog is unchanged:
`research-96f65527e4fb` (1,722 songs, 7,368 charts). The rollback version is
`ea68ba7d-de22-4612-a125-bb069ac0f39d`, the catalog release of 19 December
(19:17 UTC) from `fd7615f9116f6949e0c3c99167a0f8fbffa697c9`.

The Worker answers `maimai.party` since 14 December 2026 (01:09 UTC), when the
route `maimai.party/*` was added; until then Pages did. The same files are Pages
deployment `292cd6bc-17c3-41db-814e-99babcb76263`
(<https://292cd6bc.maimai-party.pages.dev>), published two minutes before the
Worker deploy. Pages is what would answer if the route were removed, so until
the Pages project is retired every production release goes to both hosts, Pages
first and then the Worker, and none goes to the Worker alone. The Pages rollback
deployment is `874e78a8-8e41-413a-b81f-74e30ce5cb64`. The provider import Worker
`maimai-provider-imports` was redeployed separately the same morning (version
`425b7d4e`, pull request 111: LXNS BUDDY scores above 101 are read); the other
Workers were not redeployed.

Adam approved this release himself after seeing its preview
(`f7f8666d-1756-4a22-8258-55a75baca3d4`) and checks. It was prepared, previewed,
uploaded to the Worker as an inactive version and compared there with a full
sweep of 76,809 addresses and the 2,920-case sample; its differences from the
release, all effects of a version address outside the zone, are the kinds
accepted by name on 6 December ([Comparing a host with a
release](HOSTING_COMPARISON.md)). A 14-item browser walk-through at the
version's own address passed. After the deploy, old and new answers were mixed
for about 15 seconds; once only new answers came, the same sample through
`maimai.party` showed nothing unexplained, and the zone recorded no server error
among visitors' requests in the first twenty-five minutes. No tracker import was
run against the new files before or after publication: only the production
hostname serves one, and it needs a real tracker account. The release folder
`interface-20261221` holds the full record: `deployment.json` (source, changes,
checks before and after publication, the approval and the upload command),
`worker-version.json` and `worker-deployment.json`.
`C:\Dev\maimai\WORKSPACE-RETENTION.md` lists that folder, its archive and what
the next release is built on. Update this section after each production
release; the driver's `status` names it as the last step.

The catalog release of 19 December (`catalog-20261219`, Worker version
`ea68ba7d-de22-4612-a125-bb069ac0f39d`, Pages deployment
`874e78a8-8e41-413a-b81f-74e30ce5cb64`) added the 16 songs (64 charts) SEGA
listed between 27 November and 10 December. It was the first catalog release
made with the release driver, and the first under Adam's standing approval of
19 December 2026 for catalog updates (see
[the catalog workflow](CATALOG_UPDATES.md)): Claude applied it after the checks
and emailed him the summary; he had not seen that release's checks beforehand.

The [3 October 2026 release](PRODUCTION_RELEASE_20261003.md) and the launch
record further down (12 September) are historical, not the current deployment.
Reuse the sealed release files; never rerun a stopped release executor.

For catalog and mai-notes updates, use the [owner-run catalog workflow](CATALOG_UPDATES.md).
It joins the source, metadata, analysis, link preparation, change report and
verified candidate preparation, followed by assembly and publication through the
release driver. Ordinary interface-only releases can still reuse
the accepted package with the commands below.

## Build-time Web Analytics

Both owner preparation commands below accept `--web-analytics-token <32-lowercase-hex>`.
Supply the approved public-site value as an owner input; never commit it or default it
in source. The corresponding driver spec field is `web_analytics_token`. The owner
tools already select `preserve_web_analytics=True`, the required production CSP option.
There is no new corpus-acquisition or generic CLI token option.

Omitting the option inherits the base release's verified choice. Data releases carry
the tag forward without another token input. An explicit token enables or rotates it;
`--without-web-analytics` (driver JSON: `"without_web_analytics": true`) explicitly
removes it from regenerated pages. The two options are mutually exclusive. A tagged
base needs a matching preparation record. Regenerated approved pages must carry
exactly the selected state; retained approved pages keep their bytes, with no tag or
one valid approved tag using any valid token. Malformed, doubled or misplaced tags
and tags outside the approved scope stop preparation. No finished page is patched.
`preparation.json` records the choice, token digest, chosen-token page count,
approved-page-set digest, retained approved page names and their counts (untagged,
chosen token, other token). The driver requires the record and checks it against
the specification and complete release inventory.

The approved pages are `index.html` and all five languages' song/version pages.
The shell is an inert template fetched as verified `.txt` data, so it receives no tag.
Support, return, lab, 404, player-import help and recovery pages remain untagged.
Adding or rotating the tag leaves localized sitemap dates unchanged; the home page's
exact-byte comparison still requires an explicit release date when its tag changes.

Publish the first tagged release on Pages before Worker cutover. Cloudflare states
that enabling Pages insertion takes effect on the next deployment; its block is
comment-wrapped, and a Worker inserts nothing. This project has not measured the
effect of switching Pages insertion off, insertion when HTML already has a tag,
what rollback to an earlier Pages deployment serves, or whether switching insertion
off preserves the Web Analytics site and history.

The token is the one the site already reports with: the `data-cf-beacon` value the
production home page is served with today, which is also the Pages project's own
site under Cloudflare's Web Analytics, and no other site listed there. Prepare the
first tagged release with it and a release date, and publish it to a Pages
preview first. Read the preview's served home page and one song page with the
hosting comparison against the tagged release's own cases: matching bodies and
no `pages-analytics-block` difference mean one tag. If Pages still adds its own
block beside it, the owner switches the Pages setting off, confirms that
zone-level automatic insertion is off, and the reading is repeated before
production. Keep the Pages project.

Repeat the reading after any Pages setting change, the first tagged production
publication and any rollback, against the cases of the release then live. A
tagged release must be served with one tag: two, or none, stop the work; tell the
owner. An untagged release (an earlier deployment restored by a rollback, or the
live site between a setting change and the tagged publication) is served with
one Pages block while Pages' insertion is on, reported as a
`pages-analytics-block` difference, and with none while it is off, when nothing
is collected; say which was read. Do not assume a setting or rollback sequence
guarantees either. Check CSP, successful reports and arriving dashboard
collection, including after rollback.
Preparation alone changes no hosting setting and authorizes no deployment.
See [the full analytics procedure](ANALYTICS.md).

## Release tools (since November 22, 2026)

Every release since November 22, 2026 has been assembled over the previous
release with these owner scripts, so that no published path disappears. They
were kept outside the repository at first and were added here on November 23.
None of them uploads, deploys, changes an account or deletes anything, and each
refuses to write into an existing folder. The one tool that does run an upload
is `scripts/run_release_command.py`, described with the release driver below. Run them with `python -B` and
`PYTHONPATH=<repo>/src;<repo>`.

- `scripts/prepare_interface_release.py` assembles an interface-only release.
  It takes the previous release folder (`public`, `planner-input`,
  `inventory.json.gz`), a clean checkout at the commit being released and a
  hosting check. A changed `_headers` needs `--allow-headers-change`; a changed
  `_redirects` needs `--allow-redirects-change`; a changed
  sitemap needs `--release-date YYYY-MM-DD`. The hand-kept lines of `_redirects`
  can never change in an interface release. With `--allow-redirects-change`, a
  release whose previous `_redirects` has no generated block gains one: an exact
  308 line for every alternative form of each page outside the language folders
  (see [Comparing a host with a release](HOSTING_COMPARISON.md)). Every later
  interface release rewrites that block from its own file list, and needs the
  flag again only when the block changes. A catalog release carries the block
  forward unchanged and may add redirect lines of its own, as before; if its
  files would change the block, it is refused, and an interface release with
  the flag has to make that change first. Every release's file list is also
  checked for two files that would claim one address, and for a page inside a
  language folder that is not a song or version page. Authored shell templates must be
  unchanged since the previous release. `--allow-invitation-change` permits only
  replacement of `support.invitation` text, recording the exact old/new text in
  `planner_refresh.invitation_change`; payment, feature and other configuration
  changes still fail, even with this flag.
- `scripts/prepare_data_release.py` assembles a catalog release from a ready
  `update_catalog prepare` run. It verifies a re-plan with export artwork and
  the Web Analytics allowance (also accepting older runs missing those options),
  overlays the previous release to retain all published paths, and writes the
  `planner-input` the next interface release starts from. The current pipeline
  carries artwork and the allowance but still omits unreferenced historical
  paths; this tool remains necessary. It does not bypass readiness/source checks.
  A catalog release cannot change `_headers`: if the source it is built from
  would write a different one, it is refused, and an interface release with
  `--allow-headers-change` has to publish that change first.
- `scripts/retain_release_state.py` writes one archive of a published release
  folder, and any extra folders, for keeping outside the build cache. Run it
  after every release; the next one cannot be built without the previous
  `public` tree and `planner-input`.
- `scripts/write_capacity_review.py` and
  `scripts/write_reconciliation_review.py` write the capacity review and the
  new-song reconciliation review that `update_catalog` requires. The second
  stops when a new official song might match an existing one; that decision
  stays with a person. The capacity review has two forms. Without a flag it
  is the Pages project's, which rests on the zone's paid plan. With `--worker`
  it is the site Worker's, which rests on Workers Paid. It accepts schema 2
  independently of the zone plan, or production schema 3 on a Free zone. It needs
  a live release folder whose recorded Worker deploy is the version the check
  shows in place, of a release with more than 20,000 files. The folder's
  upload and deploy receipts must show that version, completed on that
  account, and be bound to its preparation and driver records as they are. Use the Pages
  form while the zone is on its paid plan. The Worker's form is the one that
  still holds after the zone leaves it, and it can be written only once a
  release has been deployed to the Worker and recorded.

The hosting check is a small JSON file with schema `maimai-hosting-check-1`,
read from the Cloudflare API no more than an hour before preparation:
`observed_at`, `project` (`maimai-party`), `source` (`direct-upload`),
`zone_plan`, `pages_wrangler_major_version` and `production_deployment`. The
tools stop unless production is the release the candidate is built on and the
live `manifest.json` matches the base release byte for byte. A second form,
`maimai-hosting-check-2`, has the same fields and also reads the site Worker;
a release that is published to the Worker too needs that form (see
"Publishing one Worker version beside Pages").

Both prepare tools hold a release to the limits the two hosts share, 100,000
files and 25 MiB for one file, and say so in the receipt and on the screen
when a release reaches 80% of the first or 90% of the second. They also refuse
paths that the two hosts would treat differently. A Worker publishes whatever
is in the folder, so a release may not hold `node_modules`, or any file or
folder beginning with a dot other than a `.well-known` folder at the top
(Pages leaves `node_modules`, `.git` and `.DS_Store` out of an upload by
itself). Nor may it hold `_worker.js` or `_routes.json` at the top, which
Pages would run or obey and a Worker would publish as files.

After preparation, upload `public` as a preview with the reviewed Wrangler,
check it, and publish to production only with the owner's approval. Record the
deployment in `deployment.json` beside `preparation.json`.

### Staging site

`scripts/prepare_staging_site.py` assembles the complete site for the staging
Worker, `maimai-party-site-staging`. It is not a release tool, and nothing it
writes is ever published to production or recorded in `deployment.json`. It
follows `prepare_interface_release.py` step for step, over a release folder,
and keeps every path that folder has; the base may be a production release or
an earlier staging site. It reads no hosting check and nothing from the
network. The site differs from a release of the same source in three things:

- the browser files are the staging build, from `node build.mjs
  --staging-output` in a prepared `web` workspace of the same source (see
  `usage-worker/README.md`). Every page this source generates is generated
  with it, since each page names its browser entry and the files it preloads;
  no page is edited afterwards;
- no generated page allows Cloudflare Web Analytics;
- `_headers` answers every file with `X-Robots-Tag: noindex`, in its rule for
  every path, so the hostname and the Worker's version addresses are all
  covered.

Before anything is written, the staging build's folder is checked:

- it holds the graph its manifest names, each file with the recorded hash,
  the build's receipt, and nothing else;
- the receipt is the one a staging build writes, and every file it lists as
  what the build was made from (the build's own files, the package and
  compiler configuration, the dependency lock, each source file the compiler
  read) is the file the source being built has.
  A build made before any of them changed, or in another checkout, is refused;
- read from the bytes: the hosted entry is not the packaged production entry
  and names the staging origin, and everything outside the hosted graph (the
  offline entry, the recovery helper, the list of replaced files) is as
  packaged.

This catches a stale or mixed-up build. It is not proof against someone who
edits the build's folder and its receipt together.

```powershell
python -B -m scripts.prepare_staging_site --source SOURCE --expected-commit COMMIT --base-release RELEASE --base-commit BASE_COMMIT --staging-browser STAGING_BUILD --release NEW_FOLDER --compatibility-date DATE --release-date YYYY-MM-DD
```

It writes `public`, `planner-input` (with the staging build's receipt),
`inventory.json.gz`, `preparation.json` (schema `maimai-staging-site-1`) and
`worker.jsonc`, the configuration `scripts/site_worker.py` gives every site
Worker, naming the staging Worker and this folder. Uploading the folder is a
change to the account and is not this tool's.

- A page the base holds and the source no longer generates is kept as the
  base has it, like every other path. If such a page starts the app, it
  starts the base's browser, not the staging build: behind Access that
  browser cannot read the data, and a production page keeps the Web
  Analytics allowance and any build-time tag it has. The tool then stops, after
  it has planned and before
  it writes the site, unless `--allow-base-app-pages` says to keep them so.
  `preparation.json` counts kept pages under `pages` and names the first
  twenty that start the app. The release live on December 1, 2026 has none.
- `_headers` may differ from the base's by the one `noindex` line (from a
  production base) or not at all (from a staging base). Any other difference
  needs `--allow-headers-change`, as in a release, and is recorded as a diff.
- `--allow-redirects-change` and `--allow-invitation-change` mean what they
  mean for an interface release, for the staging site only.

A production release cannot be built on a staging site. `baseline`, which both
prepare tools and the driver read a release folder through, refuses a folder
that holds the staging build's receipt in `planner-input` or whose
`preparation.json` has the staging schema, and the library refuses a planner
with that receipt the Web Analytics allowance.

### Offline release driver

Use `python -B -m scripts.release_driver` with `PYTHONPATH=<source>/src;<source>`.
The driver never runs Wrangler, reads authentication stores or contacts hosting.
It calls the existing prepare tool, verifies the result, and records explicit
owner-supplied upload/check results. Uploaded deployment ids and check results
are assertions from the operator, not independent network verification.

Start with a JSON specification outside the checkout, using absolute paths:

```json
{
  "kind": "interface",
  "source": "C:/Dev/maimai/maimai-chart-browser-registry",
  "expected_commit": "FULL_40_CHARACTER_COMMIT_SHA",
  "base_commit": "FULL_40_CHARACTER_BASE_COMMIT_SHA",
  "base_release": "C:/DevCache/projects/maimai-chart-browser-registry/CACHE/releases/BASE",
  "base_deployment": "FULL_BASE_DEPLOYMENT_UUID",
  "release": "C:/DevCache/projects/maimai-chart-browser-registry/CACHE/releases/NEW",
  "hosting_check": "C:/DevCache/REVIEW/hosting.json",
  "observed_manifest": "C:/DevCache/REVIEW/live-manifest.json",
  "node": "C:/DevTools/REVIEWED/node.exe",
  "wrangler": "C:/DevTools/REVIEWED/wrangler/bin/wrangler.js",
  "wrangler_sha256": "REVIEWED_WRANGLER_ENTRYPOINT_SHA256",
  "preview_branch": "review-release",
  "release_date": "2026-11-23",
  "allow_headers_change": false,
  "allow_redirects_change": false,
  "allow_invitation_change": false
}
```

For a catalog release set `kind` to `catalog`, replace `base_commit` and the
interface-only date/opt-in fields with `run` (ready update run folder) and
`export_artwork_source`. Interface releases may also specify export artwork.
The source must be clean and exactly at the full commit, with Git line endings;
the imported library must come from that source. The release must not exist and
its parent must exist. Unknown specification fields fail rather than being ignored.

Release file checks cache plain directories for the life of the process, so keep
checked directories and their ancestors unchanged throughout a command: replacing
a cached directory with a filesystem redirect is not detected on later checks.

The hosting JSON retains the existing one-hour check, paid-plan profile and base
deployment binding. For offline preparation it additionally needs
`live_manifest_sha256`, the SHA-256 of the separately saved live manifest from
that same observation. The saved bytes must match the base release. Do not copy
the base manifest and describe it as a fresh live observation. Direct prepare
tools accept `--observed-manifest` for the same offline path; omitting it retains
their existing live read. Receipts distinguish saved observations from live reads.

```text
python -B -m scripts.release_driver prepare --spec SPEC.json
python -B -m scripts.release_driver status --release RELEASE
python -B -m scripts.release_driver upload-command --release RELEASE --stage preview
```

Preparation prints changed/added files and pages, the headers diff, the
redirects diff and previous/candidate sitemap dates, and retains
`review-summary.json`. Inspect that summary.
`upload-command` prints a PowerShell command using the explicit local Node and
reviewed Wrangler, fixed project `maimai-party`, the preview branch and source
commit. Run that command separately only when authorized; the driver never
executes it. No `npx`, installation or implicit uploader discovery is used.

After uploading and checking the preview, supply a checks JSON:

```json
{
  "passed": true,
  "manifest_sha256": "SHA256_OF_VERIFIED_DEPLOYMENT_MANIFEST",
  "checks": {
    "headers": "Describe the observed headers",
    "browser": "Describe the tested pages and results"
  }
}
```

```text
python -B -m scripts.release_driver record --release RELEASE --stage preview --deployment-id UUID --checks preview-checks.json --ran-at 2026-11-23T12:00:00Z --released-by OPERATOR
```

The preview receipt records the exact command, id, operator-supplied upload time
and checks. Recording twice is refused. Once Adam approves the checked preview,
write an approval JSON with `approved: true`, `approved_by: "Adam"`, `approved_at`
(with timezone), `evidence` (his actual instruction), `preparation_sha256` (from
`driver.json`) and `preview_deployment` (the full checked preview UUID). This
records existing approval; it is not a new confirmation phrase or a substitute
for approval. Production commands are gated on that bound approval and preview.

```text
python -B -m scripts.release_driver upload-command --release RELEASE --stage production --approval approval.json
python -B -m scripts.release_driver record --release RELEASE --stage production --deployment-id UUID --checks production-checks.json --ran-at 2026-11-23T13:00:00Z --released-by OPERATOR
python -B -m scripts.release_driver retain --release RELEASE --target ARCHIVE.zip --root CACHE_ROOT
python -B -m scripts.release_driver status --release RELEASE
```

Production checks additionally require `live_manifest_sha256`, matching the
prepared manifest after checking the custom domain. `record` writes the existing
`maimai-release-deployment-1` shape, including source, site, changes, before/after
checks and rollback base. It refuses production before approval. It does not
claim to update the catalog store's `latest.json` or Worker deployments.

Every subsequent operation verifies the entire public inventory and bound
preparation/summary. Node and Wrangler entrypoint hashes are checked before
printing or recording commands. Keep the reviewed Wrangler installation and its
dependencies unchanged. `retain` invokes the existing archiver with the release
and, for catalog releases, the retained run inputs/receipts excluding its redundant
`public` tree and disposable caches. It rejects missing inputs, archive overwrite,
or an archive inside its own inputs. The archive's hash is checked and recorded;
`status` checks it again. Retention is a local archive check, not backup recovery
acceptance. Status leaves the production record and `WORKSPACE-RETENTION.md`
updates as an explicit final owner gate; it never silently marks them done.

#### Publishing one Worker version beside Pages

A specification with a `worker` section also publishes the release as one
version of a Worker with static assets, for the move from Pages to a Worker.
Without the section nothing below applies: a release is prepared, recorded and
retained exactly as before, with no receipts.

```json
"worker": {
  "name": "maimai-party-site",
  "compatibility_date": "2026-11-27",
  "account_id": "THE_32_CHARACTER_ACCOUNT_IDENTIFIER",
  "base_version": "UUID_OF_THE_WORKER_VERSION_DEPLOYED_NOW",
  "serves_production": false
}
```

- `account_id` is the account every command of the release runs on.
- `base_version` is the Worker version deployed at 100% when the release is
  prepared. When the base release recorded a Worker deploy, it must be that
  version. The deploy's own output then shows which version it replaced, and
  that decides the recorded rollback version (below).
- `serves_production` says which host answers `maimai.party`: `false` while that
  is still Pages, `true` from the first release after the route to the Worker
  is added.

**The hosting check must show the Worker where the section says it is.** For
such a release the hosting check is the second form,
`maimai-hosting-check-2`: the Pages fields as before, `account_id`, and a
`worker` part read from the same account at the same time.

```json
"worker": {
  "name": "maimai-party-site",
  "deployed": [{"version_id": "UUID", "percentage": 100}],
  "deployed_at": "2026-12-01T10:00:00Z",
  "routes": []
}
```

- `deployed` and `deployed_at`: `versions` and `created_on` of the first entry
  of `result.deployments` from
  `GET /accounts/ACCOUNT/workers/scripts/NAME/deployments`. The list is newest
  first, and Wrangler's own `deployments status` reads the same entry.
- `routes`: the pattern of every route in `GET /zones/ZONE/workers/routes`
  whose script is this Worker.

The check is held against the section at two moments.

- **Before anything is built**, `prepare` refuses unless the check is no more
  than an hour old, was read on the section's account, shows this Worker with
  `base_version` alone at 100%, and has the route `maimai.party/*` to it exactly
  when `serves_production` is true. What it showed is kept in `driver.json`,
  and every later step requires the section to still agree with it.
- **Just before each stage that changes what is published** (`production` and
  `worker-deploy`), the account is read again, because hours may have passed:
  someone may have deployed to the Worker, or the route may have been added.
  The recorder takes that fresh check with `--hosting` and refuses to run
  unless it is no more than 15 minutes old and shows the same thing of the
  Worker. Only the Worker part is read at this point (`observed_at`,
  `account_id`, `worker`), not the Pages fields. Before a repeated deploy it
  may show the approved version already in place. The receipt carries what
  the check showed.

A route to the Worker that can match `maimai.party` in any form other than
exactly `maimai.party/*` is refused: one written with a scheme or in another
case, one with a wildcard in the hostname, or one for part of the site. The
tools could not say which host answers what.

What the check does not cover: Worker custom domains, which are not zone
routes; and the Workers plan, which cannot be read with the access the check is
made with. A release beyond what the account allows fails at the version
upload, before anything is deployed.

**Once, before the first such release.** The Worker has to exist already:
`wrangler versions upload` works only for a Worker that has been deployed once.
`scripts/site_worker.py` writes what that takes and runs nothing:

```text
python -B -m scripts.site_worker bootstrap --name maimai-party-site --compatibility-date 2026-11-27 --account-id ACCOUNT --absence ABSENCE.json --node NODE --wrangler REVIEWED_WRANGLER_ENTRY --wrangler-sha256 REVIEWED_SHA256 --output NEW_FOLDER
```

`ABSENCE.json` is a reading, no more than 15 minutes old, that the account has
no Worker of that name:

```json
{
  "schema": "maimai-worker-absence-1",
  "observed_at": "2026-12-01T12:00:00Z",
  "account_id": "ACCOUNT",
  "worker": "maimai-party-site",
  "found": false
}
```

`found` is whether `GET /accounts/ACCOUNT/workers/scripts` lists a script with
that name. If it does, there is nothing to create and the tool refuses.

The tool writes a one-page placeholder, a configuration that differs from a
release's only in the folder it names, and a record, and prints the folder to
run in, the account to set, and the one command: `wrangler deploy --config
NEW_FOLDER/bootstrap.jsonc`. Running that command creates the Worker with no
route and no `workers.dev` address. It is a change to the account, made
separately on the owner's word, and not part of any release; the driver never
prints `wrangler deploy`. The line `Current Version ID:` in its output is the
`base_version` of the first release.

**Run it once.** Against a Worker that exists, the same command puts the
placeholder in place of what is deployed and resets the Worker's routes, so
after the cutover it would take the site down. `wrangler deploy` is never run
for this Worker again.

`prepare` writes `worker.jsonc` into the release folder: the Worker's name, the
release's `public` folder as its assets, `auto-trailing-slash` and `404-page`
handling, no `workers.dev` address, version addresses on, and no route.
Versions never touch routes; the production route is added and removed by its
own recorded action, never by a release
([The cutover's zone changes](HOSTING_CUTOVER.md)). The file is bound like the
rest of the release: a changed copy is refused.

Pages stays first at every step, so the fallback is never behind the Worker:

1. Pages preview: upload, check and record it.
2. **Worker version.** `wrangler versions upload`. Check the version at its
   version address (the full sweep in
   [Comparing a host with a release](HOSTING_COMPARISON.md), plus the browser
   checks). The checks JSON must carry a `comparison` entry.
3. Approval. The approval JSON also needs `worker_version`, the version that was
   checked. Approval of a different version, or of none, is refused.
4. Pages production: upload, check and record it.
5. **Worker deploy.** `wrangler versions deploy UUID@100% -y`, refused until
   Pages production is recorded. The checks JSON must carry a
   `deployment_status` entry: what `wrangler deployments status --name
   maimai-party-site` showed afterwards.
6. `retain` and `status` then require the Worker deploy to be recorded too.

Whichever host answers `maimai.party` must show the release's manifest there.
The other is checked at its own address:

| Checks for | `serves_production: false` | `serves_production: true` |
| --- | --- | --- |
| Pages production | `manifest_sha256` from the deployment address and `live_manifest_sha256` from `maimai.party`, as before | `manifest_sha256` from the Pages deployment address only |
| Worker deploy | `manifest_sha256` from the version address, `deployment_status` | `manifest_sha256` from the version address, `live_manifest_sha256` from `maimai.party`, `deployment_status`, and a `comparison` entry for the production sample |

Every command of such a release, the two Pages uploads included, is run by the
recorder and recorded with the receipt it writes:

```text
python -B -m scripts.release_driver upload-command --release RELEASE --stage worker-version
python -B -m scripts.run_release_command --release RELEASE --stage worker-version --receipt version-receipt.json
python -B -m scripts.release_driver record --release RELEASE --stage worker-version --version-id UUID --checks version-checks.json --ran-at 2026-11-23T12:40:00Z --released-by OPERATOR --receipt version-receipt.json
```

The stages are `preview`, `worker-version`, `production` and `worker-deploy`.
Pages stages are recorded with `--deployment-id`, Worker stages with
`--version-id`. `--ran-at` is when the upload was reported done: copy the
receipt's `finished_at` or give a later time. A time more than five minutes
later than now is refused: a recorded time cannot be corrected, and the next
command does not run until that time has passed. The same holds for the
approval's `approved_at`. For
`production`, record the approval first with `upload-command --stage
production --approval approval.json`. `production` and `worker-deploy` also
take `--hosting`, the account read again in the last 15 minutes (above):

```text
python -B -m scripts.release_driver upload-command --release RELEASE --stage production --approval approval.json
python -B -m scripts.run_release_command --release RELEASE --stage production --receipt production-receipt.json --hosting HOSTING_CHECK_READ_JUST_NOW.json
```

The 15 minutes are counted to the moment the command starts, after the
recorder has verified the release's files, which takes a while. Keep receipt
files outside the
repository and outside the release folder; the recorder refuses one inside
the release, where it would be published or archived.

`run_release_command` is not given a command. It asks the driver for the
stage's command at that moment, after the driver has verified the release's
files, the reviewed Node and Wrangler, and every gate before the stage; a stage
that is already recorded does not run again, and neither does one whose
preceding gate is dated later than now. It then runs the command without a
shell, in the release folder, on the account from the specification, and
refuses when the environment names another account or when a Wrangler
configuration file sits in that folder or above it. Wrangler's output is shown
with email addresses and the common written forms of a credential masked.
That masking is a courtesy, not a guarantee: treat what the recorder prints as
private. None of the output is kept, and the recorder never reads a
credential. Wrangler leaves a small `.wrangler` cache in the release folder,
which the archive skips.

The receipt file is created before the command starts and completed when it
ends. It holds the release, the stage, the exact arguments, the account, the
start and finish times to the microsecond, the exit status and the SHA-256 of
what the run was bound to: `driver.json` (and so the whole specification,
the `worker` section included), the preparation, the inventory,
`worker.jsonc`, Node, Wrangler and every record made before the stage. From
the output it keeps only the Pages deployment's address prefix, the Worker
version ID, and for a deploy the version reported deployed and the version it
replaced.

`record` refuses a receipt that is for another release, stage, command or
account, or that was made before the specification or an earlier record
changed; a run that failed or did not finish; times out of order (a command
starts after the gate before it, finishes, and is then reported); and an
upload whose output names a different deployment or version. Every later gate
of such a release builds each record again from the release and the records
before it and compares, so a record edited afterwards is refused too.

The Worker deploy's own output shows which version it replaced, and the
record's `rollback_version` and `rollback_evidence` follow from that:

- It replaced `base_version`: recorded as it is. This is the ordinary case.
- It replaced some other version: someone deployed in between. The deploy has
  already happened, so the record names the version that was really replaced
  as the rollback version, and is accepted only with an `unexpected_base`
  entry in the checks saying why the Worker was at that version and what Adam
  decided. Do not repeat the deploy to get past this: a repeat finds the new
  version in place and hides what the first one replaced. Both this entry and
  `repeated_deploy` below must be written explanations, not `true`.
- It found the approved version already in place (a repeat after a run that
  was cut short): the output cannot show what the first attempt replaced. Read
  that from the deployment history (`node WRANGLER deployments list --name
  maimai-party-site`) or from the first attempt's receipt. The checks JSON then
  needs `first_attempt_replaced`, the UUID of that version, beside
  `manifest_sha256`, and a `repeated_deploy` entry saying how the history shows
  it. The record says that the rollback version rests on that reading. If that
  version is not `base_version`, the `unexpected_base` entry is needed as well.
- Anything else, such as two versions sharing traffic, is refused.

What a receipt does not prove: it is an unsigned local file. The account is the
one the command was told to use, not one read back from Cloudflare. The checks
are still the operator's observations. The facts taken from the output are read
from whole lines as Wrangler 4.135.0 prints them, so after the reviewed
Wrangler changes, rehearse the four commands against a test Worker and project
before a production release: a line that can no longer be read means a
finished command that cannot be recorded. Receipts stay outside the
repository.

**When a command does not finish cleanly.** The receipt says what happened:

- `completed` with a non-zero exit status: the command failed, but look
  before repeating, as below: a command can fail after part of it took effect.
- `not-started`: nothing ran.
- `interrupted`, or still `started` (the recorder itself was stopped): the
  command may or may not have taken effect. Look before repeating: `node
  WRANGLER deployments status --name maimai-party-site`, `node WRANGLER
  versions list --name maimai-party-site`, and the Pages deployment list.

After looking, a stage is repeated with a new receipt file. A repeated Pages
upload makes another deployment of the same files; record the one the receipt
names. A repeated version upload makes another version that serves nothing
until deployed; check, approve and deploy the one the receipt names. A
repeated deploy of the approved version should find it already at 100%, which
is the `repeated_deploy` case above. That last case was run against Wrangler
4.135.0 on a test Worker on December 3, 2026: the command exited 0, its output
named the same version as deployed and as replaced, the deployment history
gained an entry, the site's answers did not change, and the driver's check of
the replaced version, given the facts read from that output, asked for
`first_attempt_replaced` and the `repeated_deploy` explanation. What has not
been run is a repeat through `scripts/run_release_command.py` itself, recorded
with its explanation and carried through to `retain`. Never repeat a deploy
that `record` refused because of the version it replaced.

**When Pages production is published and the Worker deploy cannot be
recorded,** `status` stays at "Worker deploy and checks" and `retain` refuses.
There are two supported ends, and Adam decides between them. Either finish
it: if the deploy did not take effect, fix the cause and repeat it; if it
took effect and replaced another version, record it with the
`unexpected_base` entry and do not repeat it. Or take both hosts back: roll Pages back to the
release's `rollback_deployment` (see Rollback below) and, if the Worker deploy
took effect, deploy again the version it replaced. That is the version under
`observed.replaced` in the receipt of the first deploy that took effect; it is
`base_version` unless someone deployed in between. The receipt of a repeat
names the approved version itself and is no use for this: go by the first
receipt or the deployment history. The release folder is then kept as evidence, not retained, and the next
release is built on the same base as this one. A release is never left on one
host only.

While releases go to both hosts, every release carries the section. A release
without it leaves the Worker one release behind Pages. That is tolerable only
while Pages still answers `maimai.party`, and the next release then names
whatever version the Worker has as its `base_version`.

To automate hosting observations later, a separately authorized broker/connector
would need to return the plan, Pages upload setting, production deployment and
timestamp through an existing authenticated read-only interface, plus fetch and
hash the public manifest in the same observation. The driver would consume only
that non-secret output. This change implements no broker, token access or
authentication-store reader. Fresh hosting evidence and approval remain necessary
at the actual upload; this offline driver cannot prevent someone running a printed
command later against changed hosting state.

The official site is a static Cloudflare Pages Direct Upload project named
`maimai-party`, with `main` as its production branch and `maimai.party` as its
custom domain. The site launched on 12 September 2026 at
[maimai.party](https://maimai.party). The public repository's `main` branch now
contains the complete browser, engine, tooling, tests and retained attribution
history, merged through [pull request #1](https://github.com/arussin/maimai-chart-browser/pull/1).

## Verified launch

- Source: `4447e819d6c35fd56e58644aa98db4b406f58c53` (merge commit; same
  application tree as checked head `1c346d37de660435541ff24315329b1d070bd105`).
- Production: `1b2ba178-955b-408f-8094-83dc9d1e0432`, also available at
  [its immutable deployment address](https://1b2ba178.maimai-party.pages.dev).
- Previous production: `ef3de3bc-c7b1-46fb-8a55-33893684ecf9`. Both deployments
  contain identical public assets. Live rollback to the previous deployment and
  restoration of the merged-main deployment succeeded; the comparison deep link
  still loaded afterward.
- Catalog: `research-8295bb80a71d`; engine and package: `0.2.0`.
  Public manifest SHA-256:
  `31729b74adc20497596f74d2fdbcfac423ee4e749a46c5e174aa6f004a681c6e`.
- Required CI passed on Linux Python 3.11/3.13 and Windows Python 3.13.
  The browser job passed 156 checks, with three optional skips. The local Python
  suite ran 405 tests, with seven optional skips.
- Live checks covered catalog loading, romaji search, difficulty selection,
  exact-chart pattern occurrences, Flow, similarity, two-chart comparison,
  keyboard focus, and an older catalog through the `/lab/` compatibility link.
  HTTP navigation reached HTTPS with the version and view preserved. Responsive
  layouts, imports/clearing, incompatible files and privacy behavior also passed CI.
- GA4 Realtime received the consented visit and showed only the expected broad
  page titles: Charts, Pattern dictionary and Compare charts. The public footer
  links to GitHub without a private label and retains creator support and credits.

Pattern recognition remains experimental. Independent held-out accuracy and
teaching review are still pending; this release does not qualify research chart
identities for personal recommendations.

## Ownership boundary

Only arussin should hold hosting write permission and official corpus publication
credentials. Keep those credentials in the owner's local authentication store,
outside this repository and all site assets. The launch account-member check
found only the owner's accepted Super Administrator membership, and GitHub listed
arussin as the sole collaborator. The public repository's tests use synthetic data and
read-only permissions; they have no automatic hosting job or corpus writer.
Forks and pull requests can propose engine improvements without publishing data.
The website itself has no server, upload endpoint or catalog-update endpoint.

Do not enable Git integration, deploy hooks, or automatic publication from pull
requests. Direct Upload deliberately separates code contributions from official
catalog updates. Public source allows anyone to run their own copy; owner-only
publication controls the official site, not other people's independent copies.

Two active GitHub rulesets protect `main`: **Production history and required
checks** prevents deletion and force-push and requires all four CI jobs, with no
bypass; **Owner-controlled production updates** restricts updates to arussin and
requires owner review for outside contributions. Only arussin has an exception
for the sole maintainer's own review requirement. That exception does not waive
the separate test and history protections.

## Prepare the reviewed assets

Install this package and run these commands from the checkout. Replace the
example accepted package/version with the explicitly reviewed release when
updating the corpus. An ordinary interface release reuses the accepted package.

```text
maimai-chart lab --package output/challenge-constants-v1 --output output/site/lab --catalog-version research-9fed7bd21e1f
maimai-chart public-release --source output/site/lab --output output/public-release-next
```

The current package restores the retained decimal chart constants; see
[chart constant preparation](CHART_CONSTANTS.md). Existing analysis is preserved.

Choose a fresh destination for every build. Existing nonempty outputs are refused.
The builder validates all input hashes before writing and writes the manifest
last. If a write fails, keep the previous complete release and use a new directory
on retry. Never upload a directory whose build failed.

Only the browser interface, accepted catalog versions and declared artwork are
copied. Personal exports, raw responses, source caches, and the fictional demo
are excluded. Catalogs are divided into pieces of at most 8 MiB. Manifest 1.1
records each piece's checksum and size; the browser checks all pieces and the
original whole-catalog checksum before loading. Original version IDs, chart IDs
and data remain unchanged. Both old 1.0 and new 1.1 manifests are supported.
The `/lab/` compatibility page preserves query parameters and fragments while
redirecting to the real browser at `/`.

The builder checks Cloudflare Pages' limits before writing any release files:
no more than 20,000 files and no file larger than 25 MiB. Full catalogs retain
their original bytes in 8 MiB parts. The startup index omits duplicate regional
observation details while keeping every field needed by the data preference.
Use Wrangler rather than the dashboard uploader, whose 1,000-file limit is too
small for retained history. Cloudflare documents [Direct Upload and its limits](https://developers.cloudflare.com/pages/get-started/direct-upload/).

A larger composition is permitted only through the existing owner-reviewed
capacity interface, after actual entitlement, price and the supported upload
method are verified. `read_capacity_review(path, reviewed_sha256)` binds all three
evidence files and rejects reviews older than 24 hours or dated in the future.
There are two fixed reviewed profiles, each permitting up to 100,000 files:
`pages-paid-100000` for the Pages project on a paid zone plan, and
`workers-paid-100000` for the site Worker on Workers Paid. The review's
schema selects the profile (`pages-capacity-review-1` or
`workers-capacity-review-1`), and every other field must be that profile's
own: its name, what it publishes to (`project` or `worker`), one of its plans
and its upload method. A review that mixes the two is refused, and a release's
receipt records the profile it was prepared under. A catalog candidate is held
to the review its attempt was given: its receipt must name that review and no
other, a receipt that names none is refused when one was staged with the
candidate, and a candidate without a review may hold no more than 20,000
files. The per-file limit remains
25 MiB. A numeric override cannot opt into either profile. Review evidence and
fictional test fixtures are never publication authorization.

The Workers plan cannot be read through the API with the access these tools
have. The Worker's review therefore states what was read (the account's Worker
holds a version with more files than Workers Free allows) and labels the plan's
name and price as carried from the owner's records. Direct `update_catalog publish`
and `refresh` are retired for every capacity profile. Use explicit preparation
inputs in a store without `latest.json`; see [Catalog updates](CATALOG_UPDATES.md).
Worker-only production now uses the driver/recorder procedure below. Staging
acceptance uses the separate [staging rehearsal procedure](STAGING_REHEARSAL.md);
production capacity evidence still accepts production only.

Pass the returned review to `plan_release_composition` as capacity, together
with an explicit aware `capacity_checked_at` from the caller's clock. Pass that
same review to `assemble_release(capacity=...)`. The pure planner detaches and
binds the complete authority; the assembly adapter rejects another review,
rechecks freshness before writing and before its private completion receipt.
The completion records the selected profile and evidence digests. Omit the
review for the unchanged 20,000-file default. Optional numeric limits can only
tighten the selected profile. A deliberately nondeployable review bundle remains
the correct output while owner evidence is unavailable; never use test approvals
to turn one into a release.

### Worker-only preparation contract

Preparation and the driver validate mode and environment through
`scripts/site_worker.py`.
Historical records and omitted preparation options default to `both-hosts`
and `production`; omission never selects Worker-only. New Worker-only records
must carry both fields explicitly. Only these production combinations are permitted:

| Environment | Host / zone name | Worker | Observed zone plan | Release mode |
| --- | --- | --- | --- | --- |
| `production` | `maimai.party` | `maimai-party-site` | `Pro Website` | `both-hosts` |
| `production` | `maimai.party` | `maimai-party-site` | `Free Website` | `worker-only` |

Unknown, missing or contradictory plan evidence stops preparation. A failed
Pages operation never selects another mode. The fixed staging row and its
approval-bound exceptions use [Staging rehearsal](STAGING_REHEARSAL.md); they
cannot supply production preparation, capacity or transition evidence.

Both-hosts keeps `maimai-hosting-check-1` / `maimai-hosting-check-2` and
`maimai-interface-release-1` / `maimai-data-release-1`, with no new receipt
fields. The Pages check still requires `project: maimai-party`,
`source: direct-upload`, `zone_plan: Pro Website`,
`pages_wrangler_major_version: "4"`, and `production_deployment` equal to
`base_deployment`. Schema 2 additionally carries the existing Worker reading.
Neither the Pages preparation validator nor the Pages capacity writer accepts
schema 3. Historical records remain readable and are never rewritten.

`maimai-hosting-check-3` is Worker-only and takes exactly these fields:

- `schema`, `observed_at`, `environment`, `release_mode`;
- `account_id`, `zone_id`, `zone_name`, `zone_plan`, `host`;
- `capacity_profile` (exactly `workers-paid-100000`);
- `worker`, containing exactly `name`, `deployed`, `deployed_at`, `routes`;
- `live_manifest_sha256`.

All times have explicit UTC offsets. `observed_at` is at most one hour old and
not in the future; `deployed_at` cannot be later than the observation. Use the
earliest observation time when combining readings. The account and zone must
match the preparation target. The Worker must show exactly one `version_id`
at `percentage: 100`, equal to the base version, and the exact
`maimai.party/*` route. Scheme-specific, partial, differently cased or wildcard
routes reaching that host are refused. A custom domain is not route evidence.

This is a validator of a supplied observation, not an authenticated account
reader. Schema 3 is self-contained: there are no raw-response evidence files
and no `uploader` block. The plan name in the check is only as good as the
reading it was copied from. The existing driver hashes the reviewed Node and
Wrangler files; the supported pin and uploader checks are unchanged. A flag
alone is not evidence of the effective zone plan.

Direct preparation accepts `--release-mode worker-only --environment production`,
`--worker TARGET.json` and `--transition-acceptance ACCEPTANCE.json`.
The target JSON takes exactly `name`, `account_id`, `zone_id`, `base_version`.
`--observed-manifest` is mandatory and its saved bytes must both match
`live_manifest_sha256` and equal the retained base's manifest. There is no
network fallback. `--base-deployment` and a supplied `preview_branch` are
refused in Worker-only mode; both-hosts still requires `--base-deployment`.
The analytics token inherits, rotates or is explicitly disabled in either mode
using the existing options.

The base must have `preparation.json`, `driver.json`, `inventory.json.gz` and
`worker-deployment.json`. Both-hosts bases use `maimai-worker-deployment-1` and
`maimai-release-driver-1`; Worker-only bases use version 2 of both schemas.
Preparation and driver records must agree on mode and production environment.
The successful command receipt's own observation must name this Worker and
version deployed; its account, preparation hash and driver hash must agree.
A Worker-only base's recorded Worker name, account and zone must match the target.
Existing deployment
records bind the decompressed inventory SHA-256 through their command receipt's
`bound.inventory_sha256`; this must equal the preparation, driver and actual
inventory hash, and its count must equal `preparation.files`. Preparation also
verifies every base public file. A staging base is never production evidence.

The transition acceptance is the closed `maimai-worker-only-transition-1` object:

- `schema`, `environment` (`production`), `account_id`, `worker`;
- `approved_by` (exactly `Adam`), `approved_at` (aware, not future),
  `approval_source` (nonempty text identifying his actual approval);
- `final_both_hosts_driver_sha256` (hash of `driver.json`),
  `final_both_hosts_inventory_sha256` (hash of the decompressed inventory JSON,
  as in `preparation.json`),
  `final_both_hosts_worker_version`;
- `rollback_uses_worker_versions` (exactly `true`),
  `effective_zone_plan` (exactly `Free Website`).

For a both-hosts base, all three final-release bindings must match that base.
For an already Worker-only production base, its recorded
`transition_acceptance_sha256` must equal the supplied acceptance's hash.
The effective condition is an observed Free zone, not a calendar date or a
requested billing change. Another both-hosts release requires a new acceptance
naming that final release. These tools validate the record; they do not acquire
or manufacture Adam's approval.

Worker-only preparation writes `maimai-interface-release-2` or
`maimai-data-release-2`. These replace `base_deployment` with `base_version`,
add `release_mode`, `environment`, `worker`, and `transition_acceptance_sha256`,
plus `capacity_checked_at` and `capacity_review_sha256` for catalog releases,
and replace `remaining_gates` with Worker version
upload/checks, approval, Worker deployment/checks and Worker-only retention.
Preparation alone writes no driver, command, deployment, approval or retention
records. The driver procedure below defines those Worker-only records.

An interface preparation needs no separate capacity review: the verified base
deployed on the Worker must contain more than 20,000 files after conservatively
subtracting two configuration files. That demonstrates acceptance of that
particular release; it does not prove a 100,000-file ceiling or a current paid
subscription. A catalog preparation must verify the run's staged
`capacity/review.json` and its three evidence files against the reviewed hash,
the full `ready.release.capacity` receipt, the same account and the same Worker.
It must use `workers-paid-100000`; its 24-hour freshness limit applies at preparation.

`write_capacity_review.py --worker` accepts schema 2 or production schema 3,
with either historical preparation mode: both-hosts uses driver/deployment schema
1 and command receipt schema 2; Worker-only uses driver/deployment schema 2 and
command receipt schema 3.
It checks `inventory.json.gz` itself, its recorded hashes and count; it trusts
that bound inventory and does not rehash `public/`. For a Worker-only base,
the hosting check must supply its matching, valid `zone_id`, including in
schema 2. Staging Workers and staging
receipts are refused. The resulting `workers-capacity-review-1`, `entitlement.json`,
`upload.json` and `cost.json` contracts and bytes are unchanged for the same
valid schema-2 inputs. The conservative subtraction, one-hour hosting freshness,
24-hour review expiry and carried price/plan labels remain unchanged.

In both modes all inventory entries count toward 100,000, each file is at most
`25 * 1024**2` bytes, every previous path survives, and immutable paths keep
their bytes. `require_publishable()` still rejects dependency folders,
disallowed dotfiles and top-level Pages code/configuration; the existing
top-level `.well-known` exception is unchanged. The library's unreviewed
20,000-file default remains. Multi-base rollback recovery and
case-set hash binding are outside this contract.

## Publish an update

Use the reviewed local Wrangler installation matching the repository lockfile
(4.135.0 for this candidate), authenticated through the existing owner workflow.
Record its package integrity and entry-point path in the capacity evidence;
do not implicitly install a different uploader during publication.
Confirm the selected Cloudflare account and project before sending files.
The `maimai-party` project already exists; do not recreate it.
These commands publish only the named prepared directory; they do not download,
import game data, recalculate the corpus, or touch report history.

```text
node REVIEWED_WRANGLER_ENTRY whoami
node REVIEWED_WRANGLER_ENTRY pages deploy REVIEWED_PUBLIC_DIRECTORY --project-name maimai-party --branch main --commit-hash REVIEWED_MAIN_COMMIT
```

Record the deployment ID, immutable preview URL, source commit, catalog version,
and public manifest checksum outside the site assets. First verify the returned
Pages URL and the existing `maimai.party` custom domain, whose DNS and certificate
are active. The launch uses the apex domain; `www` is not configured. If adding
`www` later, establish its domain association before its DNS record and preserve
paths and queries in the canonical redirect.
See [Cloudflare custom domains](https://developers.cloudflare.com/pages/configuration/custom-domains/).

For source changes, open a short-lived branch and pull request, wait for required
checks, and merge into `main` with the original commits retained. The repository
is already public and was verified without authentication. Keep the rules in
[PUBLIC_RELEASE.md](PUBLIC_RELEASE.md) enforced. Rebuild the interface for an
interface release; never change a catalog's contents under an existing version ID.

For each release, check the root page, an older catalog, chart
and comparison links, pattern discovery, mobile/keyboard use, invalid versions,
consent settings and a consented GA Realtime visit on the actual HTTPS domain.
Do not send search terms, chart IDs or personal content to analytics.

## Rollback

Retain the prior complete deployment and its recorded ID. In Pages deployment
history, choose that successful production deployment and Rollback. Verify the
homepage's default version and a deep link afterward. Do not delete older
deployments or mutate catalog files to perform rollback. The local equivalent
is to serve the previous complete release directory.

This procedure was exercised at launch using the two production IDs above.
Cloudflare also permits restoring a newer successful production deployment after
a rollback; preview deployments are not rollback targets. See the
[Cloudflare rollback instructions](https://developers.cloudflare.com/pages/configuration/rollbacks/).

While releases are also published as a Worker version (see "Publishing one
Worker version beside Pages"), a rollback takes both hosts back. The Worker's
previous version is `rollback_version` in the release's
`worker-deployment.json`. Deploy it again with the reviewed Wrangler:

```text
node REVIEWED_WRANGLER_ENTRY versions deploy ROLLBACK_VERSION@100% -y --name maimai-party-site --message "roll back"
node REVIEWED_WRANGLER_ENTRY deployments status --name maimai-party-site
```

Both this and `wrangler rollback` were rehearsed on a test Worker on 29
November 2026, and the earlier version was being served again within about a
second, measured from one location. Roll back first whichever host answers
`maimai.party`. Neither command touches routes. Like any deploy, it needs the
owner's word.

Existing reports, archived inputs, personal snapshots and the live history
service remain unchanged. This release requires no historical backfill.

### Worker-only driver procedure

The production sequence is `prepare`, `worker-version`, checked version, approval,
`worker-deploy`, checked deployment, retention. `preview` and `production` are
refused before producing a command. The driver also supports the fixed
[staging rehearsal](STAGING_REHEARSAL.md) through its staging adapter.
The both-hosts sequence above remains Pages preview, Worker upload,
approval at `production`, Pages production, Worker deploy, retention; its original
schemas and command arguments remain unchanged. Both-hosts `worker-deploy` refuses
`--approval`; it uses the approval already bound to Pages production.

For the first Worker-only release, select the exact final retained both-hosts
release, obtain the transition acceptance described above, and use its deployed
Worker UUID as `worker.base_version`. Observe the effective Free zone, exact route,
single base version at 100%, and matching live manifest. Use an interface release
without a catalog change first. A requested downgrade, date, or failed Pages call
cannot select Worker-only mode. Do not run this production procedure as a staging
rehearsal during the Pro soak.

The driver JSON specification uses the common source, full commit, base-release,
release, hosting-check, observed-manifest, Node and reviewed Wrangler inputs from
the both-hosts procedure. Set `release_mode` to `worker-only` and `environment` to
`production`; omit `base_deployment` and `preview_branch`. Supply
`transition_acceptance` as the file path. Its `worker` object takes `name`,
`account_id`, `zone_id`, `base_version`, `compatibility_date`, and optionally
`serves_production: true`; false is refused. The driver projects that object onto
the preparation tool's four-field Worker contract. Interface specs require
`base_commit`; catalog specs require `run` and `export_artwork_source`. Actual
account and zone identifiers belong in private operator inputs, never repository
examples. The existing Node/Wrangler hash checks and static-assets configuration
remain in force; no command manages routes.

```text
python -B -m scripts.release_driver prepare --spec PRIVATE_SPEC.json
python -B -m scripts.release_driver status --release RELEASE
python -B -m scripts.release_driver upload-command --release RELEASE --stage worker-version
python -B -m scripts.run_release_command --release RELEASE --stage worker-version --receipt UPLOAD_RECEIPT.json
python -B -m scripts.release_driver record --release RELEASE --stage worker-version --version-id UPLOADED_UUID --receipt UPLOAD_RECEIPT.json --checks VERSION_CHECKS.json --ran-at AWARE_TIME --released-by OPERATOR
python -B -m scripts.release_driver upload-command --release RELEASE --stage worker-deploy --approval APPROVAL.json
python -B -m scripts.run_release_command --release RELEASE --stage worker-deploy --receipt DEPLOY_RECEIPT.json --hosting FRESH_HOSTING.json
python -B -m scripts.release_driver record --release RELEASE --stage worker-deploy --version-id UPLOADED_UUID --receipt DEPLOY_RECEIPT.json --checks LIVE_CHECKS.json --ran-at AWARE_TIME --released-by OPERATOR
python -B -m scripts.release_driver retain --release RELEASE --target NEW_ARCHIVE.zip --root RETENTION_ROOT
```

Receipt paths must be new and outside the release. Replace the time placeholders
with actual timezone-aware times, after each command completes. Preparation,
command generation, recording and status are offline validators; the recorder
runs the generated Wrangler command. Obtain real observations separately using
the account-reading procedure above. Schema 3's plan remains only as reliable as
the account reading copied into it.

Version checks use the existing checks shape: `passed: true`, `manifest_sha256`,
and positive `checks.browser` and `checks.comparison` entries describing browser acceptance and the comparison
of this inventory at the version URL. Deployment checks additionally require
`live_manifest_sha256`, `checks.comparison`, and `checks.deployment_status`.
Observe the intended UUID alone at 100%, compare the production sample and
manifest, and describe sustained convergence under `checks.convergence` (at least
one minute observed, the final 30 seconds stable). This is local acceptance, not
proof of worldwide convergence. No case-set hash contract is added.

The approval is a closed object: `approved_by: "Adam"`, `approved: true`,
`approved_at`, nonempty `evidence`, and these exact bindings:

- `release_mode`, `environment`, absolute `release`, `account_id`, `worker`;
- `driver_sha256`, `preparation_sha256`, `inventory_sha256`, `worker_config_sha256`;
- `base_version`, `worker_version`, `worker_version_sha256`;
- `transition_acceptance_sha256`;
- for catalog releases only, `capacity_review_sha256`.

Use the values from the verified release and checked version record. The approval
time follows the checked upload. There is no `preview_deployment`. The
`upload-command --stage worker-deploy --approval ...` invocation writes
`production-gate.json`, binding the exact promotion command. Repeating it accepts
only identical inputs. The driver retains the transition file and, for catalog
releases, the staged capacity review and evidence. Capacity evidence is checked
for freshness at preparation and not again at deployment.

`worker-version` accepts no `--hosting`: uploading changes no traffic. Its receipt
carries the complete preparation observation and has no `not_before` gate.
`worker-deploy` requires schema 3 no more than 15 minutes old, including the mode,
environment, plan, account, host, zone and exact route, with the base UUID alone
at 100%, or the approved UUID alone at 100% on a repeat. It cannot start before
approval. The recorder rechecks freshness immediately before launch, after file
verification. Schema-2 both-hosts readings keep their existing four-field
observation and freshness behavior; `preview` still takes no `--hosting`.

### Interruption and Worker-only recovery

The recorder preserves each attempt inside the release as `command-NNNN.json`, in
addition to the requested receipt. The initial `started` snapshot exists before
launch and is completed with the outcome. A stopped recorder may leave `started`;
`interrupted`, nonzero, ambiguous output and `not-started` are not successful
publication evidence. Inspect actual account history before repeating. Never
replace the first attempt with the retry. A repeated forward deployment still
needs `first_attempt_replaced` and `checks.repeated_deploy` when the output shows
that it replaced itself, as in the both-hosts procedure.

Rollback uses `worker-rollback` through the same recorder. With a verified
`worker-deployment.json`, its target is that record's `rollback_version`. Without
that record, the first attempt that could have changed the account supplies its
explicitly replaced UUID; attempts recorded as `not-started` are skipped.
A started, interrupted, failed or unreadable attempt requires an explicit history check
and uses the specification's base UUID. The release's uploaded UUID must be live
alone at 100% before a new rollback approval is recorded. An unrelated live UUID,
or the target already live, refuses a new gate. Repeating an existing pending
gate may find its target already live; retain that attempt and check it again.

Rollback and later roll-forward approvals add `stage`, `target_version`,
`current_version`, `target_manifest_sha256`, `source` (record filename and SHA256),
`history_check` (required for both rollback and roll-forward after an interrupted,
failed or unreadable first deploy), and `previous_action_sha256` (null for the
first action) to the forward approval bindings above. The source is the verified
forward deployment or first deploy receipt. For the base target the manifest hash
must equal the preparation's base manifest hash. If the forward deployment
replaced an unexpected UUID, supply that version's retained manifest hash and an
explicit history explanation; neither an unqualified previous version nor a
route deletion is a rollback target. Approval follows the source deployment or
attempt and the preceding completed recovery, and binds the release folder,
account, Worker, target and current version.

`history_check` and an unexpected target's `target_manifest_sha256` are the
owner's own statements, not checks: the former is requested when the first deploy
cannot establish what happened, and both are requested for an unexpected replaced
version. When the candidate changes the manifest (including catalog releases),
a different target UUID cannot use the candidate's own manifest hash. An interface
release that leaves the manifest unchanged may roll back to an unexpected version
with the same manifest. The post-rollback checks must match the attested target hash.

```text
python -B -m scripts.release_driver upload-command --release RELEASE --stage worker-rollback --approval ROLLBACK_APPROVAL.json --hosting FRESH_HOSTING.json
python -B -m scripts.run_release_command --release RELEASE --stage worker-rollback --receipt ROLLBACK_RECEIPT.json --hosting FRESH_HOSTING.json
python -B -m scripts.release_driver record --release RELEASE --stage worker-rollback --version-id TARGET_UUID --receipt ROLLBACK_RECEIPT.json --checks RESTORED_CHECKS.json --ran-at AWARE_TIME --released-by OPERATOR
```

Recovery checks bind the target manifest at both the version and live host and
require positive comparison, deployment-status and convergence results. Gates
are `worker-action-NNNN-gate.json`; checked records are `worker-action-NNNN.json`.
Each gate binds the prior action's hash. They never overwrite forward records.
After a checked rollback, use `worker-deploy` with a new recovery approval and
fresh hosting input to roll forward to the original uploaded version. Another
rollback then gets the next number. If the original forward deployment was never
recorded, a checked roll-forward can establish `worker-deployment.json` with a
`recovery_record` link; the original failed attempt remains intact.

Retain both versions. Tabs opened on an abandoned version can lose assets after
rollback and may require reloads; a no-store 404 cannot supply an absent asset.
Preparation from two different live-content and historical-path bases is not
implemented. Do not claim such a repair release is supported by this procedure.

### Worker-only records and retention

`driver.json` uses `maimai-release-driver-2`; preparation keeps its version-2
schema. `production-gate.json` uses `maimai-worker-production-gate-1`.
Command receipts use `maimai-release-command-receipt-3`, carrying the complete
`preparation_observed` and, for traffic-changing stages, `worker_observed`.
The observation preserves schema, environment, mode, plan, host, zone ID/name,
capacity profile and live-manifest hash as well as hash/time/account/Worker.

`worker-deployment.json` uses `maimai-worker-deployment-2`. It includes source
commit, release kind, inventory/manifest hashes, file count, catalog identity,
next-release base, rollback version and evidence, approval, exact command and
receipt, post-deployment checks, preparation and version-record bindings, and
transition acceptance. Catalog deployments also identify the retained update run.
No Pages deployment field or null deployment identifier is fabricated.

The archiver independently validates that chain in place of `deployment.json`.
`retention.json` uses `maimai-release-retention-2`, binding the archive digest,
Worker deployment digest, latest recovery-record hash and full `release_facts`.
After later recovery, retain again to a new archive; numbered
`retention-NNNN.json` receipts bind the previous receipt's hash and require a newly
recorded recovery action. Status and retention validate every earlier receipt and archive.
Retain public, planner-input,
inventory, approvals, transition/capacity evidence and every attempt/action record;
catalog runs also retain browser, package, registry and candidate receipts. An
unresolved or currently rolled-back release cannot be retained as a successful
forward release. Restore the archive and verify inventory and Worker base
bindings before using it as the next preparation's base. An archived folder may
be used as a base at a new location, but its old driver commands remain bound to
the original release location and must not be replayed from the moved copy.

The fixed staging adapter uses the same recorder and recovery sequence, with
staging baseline validation and approval-bound waivers. Follow
[Staging rehearsal](STAGING_REHEARSAL.md) for its hosting, evidence and retention
requirements. Its implementation tests do not establish live rehearsal acceptance.

## Inspection and eventual Pages retirement

The pilot delivery checker accepts repeated `--origin HTTPS_ORIGIN` arguments;
the older retained-package plus Pages deployment UUID invocation still checks
the preview and production origins. See [pilot inspection](PILOT_INSPECTION.md)
for exact analytics normalization and anonymous-request limits. These pilot
checks do not replace the release driver's full evidence gates.

Keep both-hosts publishing until the downgrade. Once production is permanently
Worker-only, follow the ordered [Pages retirement checklist](PAGES_REMOVAL.md).

# Retiring Pages after permanent Worker-only production

This is a future checklist, not authorization to downgrade, delete a project,
change accounts/routes or publish. Both-hosts stays available until the downgrade.
Keep historical evidence readable; removing new-write paths must not invalidate
retained releases or their restore/verification tools.

## Prerequisites

Retain the last complete both-hosts release, its Pages and Worker records,
public/planner inventories, approvals, capacity and hosting evidence and archive;
verify a restore before dismantling its publishing path. Run and accept a real
production Worker-only interface release first, using the one-time
`maimai-worker-only-transition-1` acceptance from that retained base. Retain its
Worker deployment and recovery/retention chain and verify the next release can
use it without another transition acceptance. The original acceptance file and
its bound digest remain required for every ongoing Worker-only release. Confirm production is served by
the site Worker alone and that the downgrade and retirement of the fallback
are accepted. Staging rehearsal evidence alone is not this acceptance.

## Ordered work, file by file

1. `docs/OWNER_PUBLICATION.md`, `docs/PUBLIC_RELEASE.md`: make Worker-only the
   operational procedure only after the above. Archive the both-hosts procedure,
   Pages rollback instructions and direct Pages command examples as history.
   Keep the last both-hosts restore recipe and transition evidence retrievable.
2. Before removing any publishing code, extract and test a read-only historical
   archive verifier from `scripts/release_driver.py`, `scripts/site_worker.py`
   and `scripts/write_capacity_review.py`. It must verify the retained final
   both-hosts release, older Pages-only receipts, capacity evidence and restore
   records without offering upload/deploy commands. Preserve the readers behind
   `pages_upload`, `preview_record`, `pages_deployment` and `deployment_record`
   and their receipt schemas in that verifier before retiring live dispatch.
3. Change the driver, recorder, retention writer and their tests in one step:
   `scripts/release_driver.py`, `scripts/run_release_command.py`,
   `scripts/retain_release_state.py`, `tests/test_release_tools.py`,
   `tests/test_worker_release.py` and `tests/test_staging_rehearsal.py`.
   Retire new `both-hosts` writes and the Pages-only
   legacy mode; remove `preview` and `production` command/gate stages from new
   releases (`MODE_STAGES`, `PAGES_STAGES`, `upload_argv`, `pages_upload`,
   `preview_record`, `pages_deployment`, `deployment_record`). Remove the
   Pages-preview dependency before Worker upload and Pages-production dependency
   before Worker deploy, Pages UUID/preview-URL approval fields and the old
   both-hosts retention branch, using the already-tested archive verifier for
   historical reads. Do not remove Worker upload previews, approvals,
   fresh observations, version binding, rollback/recovery or retention checks.
   In `run_release_command.py`, remove executable Pages stage dispatch and
   Pages output parsing (`PAGES_LINE`, `observe`) when the driver stops issuing
   those commands. Update `SCHEMA = driver.RECEIPT_SCHEMA`, which defaults to
   the both-hosts `-2` receipt schema. The recorder executes commands and writes
   scrubbed attempt/command receipts using exclusive creation and `os.replace`;
   it has no receipt-verification readers or writer locks. Preserve scrubbing,
   attempt records and Worker command receipts; writer locking remains in
   `store_lock.py`. In `retain_release_state.py`, retire the default
   `release_mode="both-hosts"`, fallback to Pages `deployment.json` and legacy
   un-schema'd retention receipt for new writes; keep historical decoding in
   the verifier. Update the listed tests together: archive both-hosts behavior tests,
   retain refusal tests for unsupported old modes and prove old archives still
   verify. Do not delete the `_headers`/`_redirects` change guards.
4. `scripts/prepare_interface_release.py`, `scripts/prepare_data_release.py`,
   `scripts/site_worker.py`, `scripts/worker_release.py`,
   `scripts/write_capacity_review.py` and `tests/test_site_worker.py`: retire new
   Pages hosting-check schemas `maimai-hosting-check-1` and `-2`, Pro-zone,
   direct-upload, Pages Wrangler and Pages production-deployment requirements.
   Keep schema `-3` Worker-only observations, Workers Paid, production Free-zone
   requirements, fresh manifest/version/inventory bindings and staging isolation.
   Retire only the `both-hosts` branches of `site_worker.transition_acceptance`
   and `worker_base` from new writes. Keep the Worker-only acceptance-file digest
   checks in preparation, `site_worker.py` and `worker_release.py` for **every
   ongoing Worker-only release**: bind the original acceptance to both
   `preparation.transition_acceptance_sha256` and
   `approval.transition_acceptance_sha256`. Do not permit a new transition to
   bypass an established Worker-only base. Correct the two preparation scripts'
   `Per-file Pages limit exceeded` / `Pages file limit for the paid plan exceeded`
   messages for Worker-only. Keep `prepare_interface_release.PAGES_ONLY_FILES`
   (`_worker.js`, `_routes.json`) rejection so stray Pages files cannot be served
   by the Worker. Also update `scripts/prepare_player_import_release.py`'s
   `Pages artifact limits exceeded` wording without dropping its size guards.
5. `src/maimai_intelligence/capacity_policy.py`, `publication_capacity.py`,
   `public_release.py`, `release_composition.py`, `release_assembly.py`,
   `corpus_update.py`: retire selecting `pages-paid-100000` /
   `pages-capacity-review-1` for new publication, preserving archival decoding.
   Keep `workers-paid-100000`, 100,000 files, 25 MiB per file, and the library's
   conservative 20,000 default. The historical `pages-default` receipt label
   needs a versioned compatibility decision, not a casual rename. Update
   `tests/test_publication_capacity.py`, `test_composition_capacity.py`,
   `test_release_composition.py`, `test_release_assembly.py`,
   `test_public_release.py`, `test_catalog_update.py` and
   `test_corpus_diagnostics.py` wherever they exercise the retired profile.
   Review `public_release.HOSTING_PROJECT_HOSTNAME`, the default `"Pages"`
   capacity-error host and the `https://maimai-party.pages.dev/*` noindex rule
   generated in `_headers`. Keep the noindex rule while the Pages project exists.
   Removing it changes served artifact bytes and requires its own reviewed
   release; it is not a documentation-only cleanup. Preserve `_headers` and
   `_redirects` guards and `tests/test_static_public_metadata.py` coverage.
6. `scripts/check_pilot_delivery.mjs`, `pilot_inspection.mjs`,
   `profile_pilot_browser.mjs`, `fetch_hosting_cases.mjs`,
   `scripts/compare_hosting.py` and their tests (`scripts/pilot_inspection.test.mjs`,
   `scripts/fetch_hosting_cases.test.mjs`, `tests/test_pilot_inspection.py`,
   `tests/test_hosting_comparison.py`, `tests/test_cloudflare_analytics.py`):
   retire the legacy Pages UUID/default origin and live Pages hostname
   allowlisting only once no preview/rollback needs them. Preserve Pages
   analytics normalization for historical comparisons. Retain explicit Worker
   origins, the staging hostname, anonymous requests and the full comparison
   tooling. Worker version preview URLs are still needed by the release path.
   Keep `pages-analytics-block` reporting and strict two-tag refusal in
   `compare_hosting.py`; align `docs/HOSTING_COMPARISON.md`,
   `docs/PILOT_INSPECTION.md` and `docs/ANALYTICS.md` with ongoing Worker checks
   and explicitly historical Pages normalization.
7. `.github/workflows/ci.yml`, `usage-worker/package.json`,
   `usage-worker/tsconfig.json`, `usage-worker/test/bridge.test.mjs`: the old Pages Functions test is **already absent**
   in this tree (`usage-worker/test/pages.test.mjs`, `pages/functions/__usage.ts`,
   Pages configuration and bindings are absent too). CI runs `npm test`, whose
   glob now includes the route-Worker bridge tests. Do not delete that CI step
   or the bridge tests. If applying this list to an older branch, remove only
   the old Pages Functions implementation/configuration/type include/test after
   the route Worker passes equivalent privacy and Access acceptance.
8. `scripts/prepare_staging_site.py`, `web/staging-profile.mjs`,
   `web/src/usage-staging.ts`, `usage-worker/staging.ts`, usage/build/browser tests
   and staging docs (`docs/STAGING_REHEARSAL.md`, `usage-worker/README.md`):
   Pages staging host aliases are already absent from these implementation files;
   all use `https://staging.maimai.party`. The old
   `maimai-party-staging.pages.dev` hostname remains only as a negative refusal
   fixture in `usage-worker/test/bridge.test.mjs` and
   `web/tests/staging-bridge.test.mjs`; keep both tests. Continue to
   preserve `staging.maimai.party`, production exclusion, cookie/identity
   stripping and service-binding privacy. Remove old Access applications and
   the Pages staging project only as separately authorized account actions.
9. `scripts/update_catalog.py`: `publish` and `refresh` are already retired;
   keep their actionable refusal until old callers are gone. Do not restore
   an alternate publisher. Retire unused `PROJECT = "maimai-party"`, the
   Pages URL regex in `public_manifest` and its dead `publish_update` default
   argument only with caller/test review (`tests/test_catalog_update.py`).
   Retire the route-deletion rollback-to-Pages operation in
   `scripts/cutover_commands.py`, `tests/test_cutover_commands.py` and
   `docs/HOSTING_CUTOVER.md` when the fallback retires; deleting the route no
   longer restores service after downgrade. Review the remaining Pages-specific deployment,
   custom-domain, rollback and analytics-injection instructions across docs.
   Keep production build-time analytics and ensure native auto-injection is not
   double-counting before retiring its Pages-era instructions.
   Update `AGENTS.md`, `docs/CATALOG_UPDATES.md` and the operational portions of
   `docs/ANALYTICS.md` alongside the owner/publication procedures in step 1.

## Additional tree-search inventory

Searched for `pages.dev`, `Pages`, `pages-` and `PAGES` across the source tree,
including hidden `.github` files and `web` source/tests, excluding Git metadata
and web build output. In addition to the steps above:

- Step 5: `.github/corpus-726/consume-726.py` has a fixed Pages `PUBLIC` origin,
  URL allowlist and `PAGES_ANALYTICS_INSERTION`; its `inputs-726.template.json`
  selects `pages-default`. Preserve the consumer, template and
  `test-consume-726.py` as a historical reproducibility unit. Any future active
  consumer needs separately reviewed Worker inputs and integrity checks;
  replacing the hostname alone would invalidate that evidence contract.
- Step 6: `src/maimai_intelligence/hosting_addresses.py`,
  `tests/test_hosting_addresses.py`, `tests/test_route_recovery.py`,
  `src/maimai_intelligence/browser_bundle.py` and `docs/BROWSER_APPLICATION.md`
  explain Pages redirect/HTML-injection behavior. Retain host-independent URL
  and cache recovery, text transport and tests; contextualize Pages comments
  as history, without changing browser artifact bytes. The synthetic tests in
  `tests/browser/release-transition-server.mjs` and
  `tests/browser/release-transition.spec.js` explicitly disclaim real Pages/DNS
  verification; keep those boundaries.
- Step 9: review operational instructions in `docs/architecture/REVISION.md`,
  `docs/architecture/ROLLOUT_RECOVERY.md`, `docs/DIAGNOSTIC_LOGGING.md`,
  `docs/PLAYER_IMPORT_MERGE_CHECKLIST.md`, `docs/PLAYER_IMPORT_RELEASE_PLAN.md`,
  `docs/STATIC_SITE_METADATA.md`, `docs/stripe-support.md` and
  `docs/stripe-live-activation.md`. Preserve privacy/origin refusals in
  `docs/DIRECT_IMPORTS.md` and `usage-worker/README.md`; these do not authorize
  Pages preview origins. Preserve dated deployment/rollback evidence in
  `docs/MAISHIFT_HOSTED_PILOT_RELEASE.md`,
  `docs/PLAYER_IMPORT_PRODUCTION_RELEASE.md`, `docs/PRODUCTION_RELEASE_20261003.md`,
  the dated parts of the Stripe notes and
  `docs/architecture/handoffs/seo-usage-original.md`; mark superseded instructions
  as historical rather than rewriting old receipts.
- `MAX_WIKI_PAGES` in `catalog_refresh.py` / `catalog_refresh_stages.py`,
  `songPages` / `maimaiSongPages` browser names and usage page enums are not
  Cloudflare Pages dependencies. The `PagesFunction` / `PagesPluginFunction`
  types in generated `usage-worker/worker-configuration.d.ts` are platform
  declarations, not evidence of an active Pages implementation. Leave those
  generated declarations and browser assets alone.

After each code step run the affected release, capacity, staging and architecture
tests and an installed-wheel suite; run a real authorized Worker release and
restore exercise before calling the operational retirement complete. Any change
to served bytes needs its own reviewed build and publication acceptance.

## Audit of the plan's older Pages-assumption list

| Place | Decision in the current tree |
| --- | --- |
| `src/maimai_intelligence/release_assembly.py` | Works unchanged. `_write_file` applies the shared file-size limit; `assemble_release` checks the reviewed `CapacityAuthority` against the plan and writes its receipt. Worker reviews select Workers capacity. `pages-default` is only the unchanged conservative no-review label. |
| `tests/test_release_assembly.py` | Works unchanged: host-independent inventory/byte/integrity tests. `tests/test_composition_capacity.py` already runs actual assembly and receipt checks under both Pages and Workers profiles. |
| `tests/test_public_release.py` | Works unchanged: the Worker review test checks identical assets, Workers receipt identity and both hosts' capacity errors. `_headers` and route assertions concern the shared static tree. |
| `.github/workflows/ci.yml` | The cited Pages Functions step is already gone; current usage CI tests the route bridge. Keep it. Pure pilot-inspection fixtures were added to browser CI. |
| `scripts/build_maishift_pilot.py` | Works unchanged: bounded catalog parts, static file closure, CSP and `_headers` remain applicable to the asset-only Worker. Clarified line 90's old Pages-only size-limit comment; no generated bytes change. Line 148's `href="support.html"` rewrite is an inert no-op: the current creator-support fragment uses `button id="support-open"`, and `/support.html` is covered by `_redirects`. It does not affect Worker-only behavior. |
| `docs/PUBLIC_RELEASE.md` | Misleading historical Pages authorization text corrected to describe both-hosts and the explicitly gated Worker-only path. |
| Pages assertions in `tests/test_release_tools.py` | Dead only after retirement of new both-hosts writes; keep now. They exercise Pages deployment/preview receipts and reject Worker-only hosting schema where a Pages review is required. Separate Worker-only tests cover the replacement path. |
| `_redirects` guard in `tests/test_release_tools.py` | Works unchanged and must survive retirement. `metadata_changes`/`release_redirects` bind exact bytes and require permission for changes; Worker-only preparation uses these same functions. `site_worker.configuration` points static assets at the complete public tree with `auto-trailing-slash`, with no application Worker bypassing asset headers/redirects. |

These decisions are based on the current preparation, configuration and test
contracts, not a fresh hosted verification. `_headers` and `_redirects` stay in
the shared tree; the Worker path does not translate or remove them. Live behavior
still belongs in the authorized staging comparison and release acceptance.

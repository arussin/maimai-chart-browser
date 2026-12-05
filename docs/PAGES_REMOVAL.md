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
use it without another transition acceptance. Confirm production is served by
the site Worker alone and that the downgrade and retirement of the fallback
are accepted. Staging rehearsal evidence alone is not this acceptance.

## Ordered work, file by file

1. `docs/OWNER_PUBLICATION.md`, `docs/PUBLIC_RELEASE.md`: make Worker-only the
   operational procedure only after the above. Archive the both-hosts procedure,
   Pages rollback instructions and direct Pages command examples as history.
   Keep the last both-hosts restore recipe and transition evidence retrievable.
2. `scripts/release_driver.py`: retire new `both-hosts` writes and the Pages-only
   legacy mode; remove `preview` and `production` command/gate stages from new
   releases (`MODE_STAGES`, `PAGES_STAGES`, `upload_argv`, `pages_upload`,
   `preview_record`, `pages_deployment`, `deployment_record`). Remove the
   Pages-preview dependency before Worker upload and Pages-production dependency
   before Worker deploy, Pages UUID/preview-URL approval fields and the old
   both-hosts retention branch. Preserve historical readers or move them to an
   explicit archive verifier; do not remove Worker upload previews, approvals,
   fresh observations, version binding, rollback/recovery or retention checks.
3. `scripts/run_release_command.py`: remove executable Pages stage dispatch and
   Pages output parsing (`PAGES_LINE`, `observe`) when the driver stops issuing
   those commands. Retain receipt schema readers needed to verify old records;
   retain scrubbing, locks, attempt records and the Worker command receipts.
   Update `tests/test_release_tools.py`, `tests/test_worker_release.py` and
   `tests/test_staging_rehearsal.py` together: archive both-hosts behavior tests,
   retain refusal tests for unsupported old modes and prove old archives still
   verify. Do not delete the `_headers`/`_redirects` change guards.
4. `scripts/prepare_interface_release.py`, `scripts/prepare_data_release.py`,
   `scripts/site_worker.py`, `scripts/write_capacity_review.py`: retire new
   Pages hosting-check schemas `maimai-hosting-check-1` and `-2`, Pro-zone,
   direct-upload, Pages Wrangler and Pages production-deployment requirements.
   Keep schema `-3` Worker-only observations, Workers Paid, production Free-zone
   requirements, fresh manifest/version/inventory bindings and staging isolation.
   Keep the first-transition reader for historical bases; after migration do
   not permit another transition to bypass an established Worker-only base.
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
6. `scripts/check_pilot_delivery.mjs`, `pilot_inspection.mjs`,
   `profile_pilot_browser.mjs`, `fetch_hosting_cases.mjs` and their tests:
   retire the legacy Pages UUID/default origin and live Pages hostname
   allowlisting only once no preview/rollback needs them. Preserve Pages
   analytics normalization for historical comparisons. Retain explicit Worker
   origins, the staging hostname, anonymous requests and the full comparison
   tooling. Worker version preview URLs are still needed by the release path.
7. `.github/workflows/ci.yml`, `usage-worker/package.json`, `tsconfig.json`,
   `test/bridge.test.mjs`: the old Pages Functions test is **already absent**
   in this tree (`usage-worker/test/pages.test.mjs`, `pages/functions/__usage.ts`,
   Pages configuration and bindings are absent too). CI runs `npm test`, whose
   glob now includes the route-Worker bridge tests. Do not delete that CI step
   or the bridge tests. If applying this list to an older branch, remove only
   the old Pages Functions implementation/configuration/type include/test after
   the route Worker passes equivalent privacy and Access acceptance.
8. `scripts/prepare_staging_site.py`, `web/staging-profile.mjs`,
   `web/src/usage-staging.ts`, `usage-worker/staging.ts`, usage/build/browser tests
   and staging docs: review old Pages staging host aliases after its retirement;
   preserve `staging.maimai.party`, production exclusion, cookie/identity
   stripping and service-binding privacy. Remove old Access applications and
   the Pages staging project only as separately authorized account actions.
9. `scripts/update_catalog.py`: `publish` and `refresh` are already retired;
   keep their actionable refusal until old callers are gone. Do not restore
   an alternate publisher. Review the remaining Pages-specific deployment,
   custom-domain, rollback and analytics-injection instructions across docs.
   Keep production build-time analytics and ensure native auto-injection is not
   double-counting before retiring its Pages-era instructions.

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
| `scripts/build_maishift_pilot.py` | Works unchanged: bounded catalog parts, static file closure, CSP and `_headers` remain applicable to the asset-only Worker. Clarified the old Pages-only size-limit comment; no generated bytes change. |
| `docs/PUBLIC_RELEASE.md` | Misleading historical Pages authorization text corrected to describe both-hosts and the explicitly gated Worker-only path. |
| Pages assertions in `tests/test_release_tools.py` | Dead only after retirement of new both-hosts writes; keep now. They exercise Pages deployment/preview receipts and reject Worker-only hosting schema where a Pages review is required. Separate Worker-only tests cover the replacement path. |
| `_redirects` guard in `tests/test_release_tools.py` | Works unchanged and must survive retirement. `metadata_changes`/`release_redirects` bind exact bytes and require permission for changes; Worker-only preparation uses these same functions. `site_worker.configuration` points static assets at the complete public tree with `auto-trailing-slash`, with no application Worker bypassing asset headers/redirects. |

These decisions are based on the current preparation, configuration and test
contracts, not a fresh hosted verification. `_headers` and `_redirects` stay in
the shared tree; the Worker path does not translate or remove them. Live behavior
still belongs in the authorized staging comparison and release acceptance.

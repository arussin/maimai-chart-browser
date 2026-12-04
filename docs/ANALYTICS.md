# maimai.party analytics

## First-party daily product counts

The [3 October production release](PRODUCTION_RELEASE_20261003.md) activated the dedicated first-party daily counter and verified read-only owner reports. It preserves the existing Cloudflare Web Analytics and opt-in GA configuration and consumers. See [usage collection and reports](../usage-worker/README.md) for the finite contract, coverage ledger, independent kills and report limits. The historical hosting setup guidance below is not the activation record for this release.

The published site has opt-in GA4 for broad page views. The source also permits
Cloudflare's cookie-free Web Analytics beacon for aggregate traffic, inserted by
Pages or written into the pages at build time.
These are separate systems: refusing Google Analytics does not enable it in a
reduced-data mode, and does not control Cloudflare's separate measurement.

**Cloudflare collection requires a verified tag source and hosting setup.**
The build-time tag is an explicit owner preparation option; the CSP and
visitor disclosures are ready; this repository does not prove that Web Analytics
has been enabled in the account, deployed, or received any live beacons. Follow
the activation and verification checklist below before reporting it as active.

## Google Analytics property and stream

Created on 12 September 2026 under the owner's existing Analytics account:

| Setting | Value |
| --- | --- |
| Property | maimai.party (`553863747`) |
| Web stream | maimai.party web (`15763691369`) |
| Measurement ID | `G-FP9V9NF63J` (public identifier, not a secret) |
| Website | `https://maimai.party` |
| Reporting time zone / currency | New York / USD |
| Enhanced measurement | Off |
| Google signals / user-provided data | Off |
| Granular location and device data | Off |
| Ads personalization | Disallowed in all regions |
| User and event retention | 2 months; reset on new activity off |

Open the [property's web streams](https://analytics.google.com/analytics/web/#/a15384385p553863747/admin/streams/table/)
using the owner's Google account. The existing property for adamrussin.com was
not modified. Retention settings apply to detailed user/event data; standard
aggregated reports are governed by Google's separate retention behavior.

## Google Analytics choice and data boundaries

The shared footer provides **Privacy & analytics** and, on the published domain,
**Analytics settings**. A small notice offers equally accessible **Allow analytics**
and **No thanks** buttons. Google is not contacted until opt-in. This is basic
consent mode, without denied-consent pings or a second tag-manager container.
The notice and settings distinguish this choice from cookie-free Cloudflare
traffic measurement. No application changes were made to `analytics.js` for
Cloudflare support.

Only HTTPS on `maimai.party` and `www.maimai.party` activates the Google integration.
Local previews, other domains and HTTP are excluded before reading or writing
Google analytics preferences. Global Privacy Control and Do Not Track disable
Google collection, including when a device has previously opted in. Do not claim
that these Google-specific controls disable the Cloudflare beacon, whether the host
inserts it or the build writes it.

The local preference `maimai.party.analytics.v1` expires after 180 days. Analytics
cookies expire after 90 days without a rolling refresh. Refusing analytics does
not create Google cookies. Revocation sets Google's documented opt-out flag,
removes this property's analytics cookies and synchronizes the choice between
tabs on the same origin. It preserves imported results and filters. Already
collected data is not retroactively deleted. If local storage is unavailable,
the choice works for the current tab only.

We send manual `page_view` events for exactly four fixed virtual pages:

| Browser view | Analytics page location | Analytics page title |
| --- | --- | --- |
| Charts (including main Explore) | `https://maimai.party/charts` | maimai.party · Charts |
| Pattern dictionary | `https://maimai.party/patterns` | maimai.party · Pattern dictionary |
| Compare charts | `https://maimai.party/compare` | maimai.party · Compare charts |
| About | `https://maimai.party/about` | maimai.party · About |

Actual URLs, query strings, hashes, document titles and referrers are not sent to
Google Analytics. Campaign fields are explicitly blank. Catalog versions, chart
and pattern IDs, searches, file names, player identifiers, attempts, scores and
recommendations never enter the Google Analytics event payload. Filters,
individual charts, comparisons, imports and clearing personal data do not produce
custom analytics events. Repeated selection of the same view is deduplicated.
Navigation through a chart action uses the same view notification as the tabs.

GA4 supplies its standard session, first-visit and engagement measurements from
the consented tag. Google processes requests, including connection IP addresses
and browser information. This setup does not claim anonymous or zero-data
tracking. Advertising consent is denied and ad personalization/signals are off.
No accounts, upload endpoint or personal-data server were added.

## Cloudflare Web Analytics: aggregate traffic

Keep exactly one source of the tag at a time, Pages' insertion or the build-time
tag; do not enable a second source or migrate downstream consumers as part of a
release. The `/__usage`
collector is a separate source of finite daily action counts, not a replacement
for RUM traffic/performance metrics or edge-request analytics. Its GPC/DNT and
no-identifier guarantees apply to that collector, not every analytics service.

Use exactly one collection source: Pages' native insertion for an untagged release,
or the approved build-time tag for a tagged production release. Never hard-code a
site token in source, tests or documentation. Do not add Google Tag Manager, a proxy
collector or a second zone-level automatic insertion. API credentials remain outside
this repository and publication remains owner-controlled.

The production CSP option (`preserve_web_analytics=True`, or the generic CLI's
`--preserve-web-analytics`) alone still adds no script or token. The two owner
preparation tools additionally accept `--web-analytics-token` with an explicit
32-character lowercase hexadecimal value. The library equivalent is
`web_analytics_token=...`, requiring `preserve_web_analytics=True`. This writes the
approved tag immediately before `</body>` on the root and every generated song and
version page, in all five languages, before document hashes are recorded. No Pages
wrapper comments are emitted. The inert `browser-shell.html` template is excluded,
as are support, support-return, `/lab/`, 404, player-import help and recovery pages.
Local and regenerated staging output stays untagged; staging cannot opt into this
permission. Staging with `--allow-base-app-pages` can retain older tagged pages
from its base, recording them separately. Without that option, retained pages
that start the base browser are refused.

Both owner tools inherit the verified base release's choice, including the token,
when no option is given. An unverified tagged base is refused. An explicit token
selects or rotates the tag; `--without-web-analytics` removes it from regenerated
pages. Retained approved pages keep no tag or one approved tag with any valid token;
the record counts untagged pages, chosen-token pages and other-token pages separately.
The preparation record and driver bind the choice and verify the full HTML inventory.
Malformed, doubled, misplaced or out-of-scope tags block preparation; finished HTML
is never patched to force a match.

The selected production browser CSP allows `https://static.cloudflareinsights.com` in
`script-src`. This covers Cloudflare's unversioned and versioned beacon paths.
The token-only tag, whether Pages inserts it or the build writes it, reports to
`https://cloudflareinsights.com/cdn-cgi/rum`, allowed at that exact path in
`connect-src`. Zone-level automatic injection instead uses same-origin
`/cdn-cgi/rum`, already allowed by `'self'`. These injection methods must not be
confused: the token-only tag needs the external collection permission.
No wildcard, `unsafe-inline` script permission or `unsafe-eval` is added. Local builds do not
embed a Cloudflare script; a CSP allowance alone collects nothing. The `/lab/`
redirect in a public release remains script-restricted to `'self'` so that the
redirect page cannot create an extra beacon before the destination loads.

The Cloudflare counter is independent of the Google choice. According to
[Cloudflare's privacy explanation](https://developers.cloudflare.com/web-analytics/about/),
Web Analytics does not use cookies, local storage or fingerprinting to identify
visitors. It still sends traffic/performance measurements and processes network
requests. This is not a promise of zero data processing, nor a determination that
consent is unnecessary in every jurisdiction. No score uploads or custom
interaction events are added by this application.

Cloudflare's beacon is vendor-managed. Its payload is not the four fixed virtual
pages used by Google Analytics. Cloudflare currently says it does not log query
strings; do not equate that statement with proof that every field of every future
beacon is safe. Preserve `Referrer-Policy: no-referrer`, audit the actual request
bodies and headers before activation, and recheck when the vendor changes.

### Owner activation and live verification

Cloudflare states that enabling Pages Web Analytics takes effect on the next
deployment. Its Pages insertion is comment-wrapped; a Worker inserts nothing.
This project has not measured when switching Pages insertion off takes effect,
whether Pages inserts again when a tag is already in the HTML, what an earlier
Pages deployment serves after rollback, or whether switching insertion off keeps
the Web Analytics site and its history.

1. Review the production source choice and region exclusions. The token is the one
   the site already reports with: read it from the `data-cf-beacon` attribute the
   production home page is served with today, or from the Pages project's own site
   under **Cloudflare → Web Analytics**. It is not the token of any other site
   listed there. It is a public value and still an owner input: never commit it.
2. Prepare the first tagged release with `--web-analytics-token` and a
   `--release-date` (the home page's bytes change), and publish it to a Pages
   **preview** first, before Worker cutover. Read the preview's served home page
   and one song page with the [hosting comparison](HOSTING_COMPARISON.md), checked
   against the tagged release's own cases. The bodies must match the release,
   which holds exactly one tag, and there must be no `pages-analytics-block`
   difference. That reading, not an assumed order of settings and deployments,
   says whether Pages still adds its own block beside the tag. If it does, the
   owner switches the Pages setting off, confirms that zone-level automatic
   insertion is off, and the reading is repeated before production. Keep the
   Pages project: it is the fallback while both hosts are kept current.
3. Repeat that reading after **any change to the Pages setting**, after the
   **first tagged production publication** and after **any rollback**, against
   the cases of the release that is then live:
   - A **tagged** release must be served with matching bodies and no
     `pages-analytics-block` difference: one tag. Two tags, or none, stop the
     work; tell the owner.
   - An **untagged** release (an earlier deployment restored by a rollback, or
     the live site read between a setting change and the tagged publication) has
     no tag of its own. With Pages' insertion on it is served with one Pages
     block, reported as a `pages-analytics-block` difference, and collection goes
     on as before. With the insertion off it is served with none and nothing is
     collected until a tagged release is published. Tell the owner which of the
     two was read; do not go on assuming either.
4. Inspect song/version deep links in all five languages for one approved beacon,
   no CSP errors and successful collection requests. Confirm arrival in the intended
   dashboard; a tag or request alone is not acceptance. Check excluded pages and
   repeat collection verification on Workers and after rollback. Do not relax CSP
   or the referrer policy to mask a failed request, or enable Git deployment hooks
   or CI credentials.
5. Before Google opt-in and after **No thanks**, verify no Google tag requests,
   Google collection requests or `_ga` cookies, while the Cloudflare beacon can
   still load. Check opt-in and subsequent withdrawal too; refusal must not become
   Google's advanced/cookieless consent mode. Inspect storage to distinguish the
   local consent preference from cookies used for identifying analytics visitors.
6. Search, change charts, use synthetic query/hash sentinels, and open a synthetic
   personal-results file. Capture the **real Cloudflare beacon's** request headers
   and bodies while preventing synthetic collection from reaching production.
   Check for player IDs, filenames, scores, searches and other private sentinels.
   Test page exit/visibility changes, not just initial loading. If private data is
   transmitted, leave Web Analytics disabled and redesign before activation.
   The stub tests below prove CSP/GA separation, not the vendor's payload safety.
7. View **Cloudflare → Web Analytics**, filter to the actual `maimai.party`
   hostname and desired date range, and verify Visits and Page Views appear.
   Record the deployment ID, date, hostname coverage and any exclusions. Exclude
   preview hosts and account for owner/test visits when evaluating launch traffic.

To stop build-time collection, prepare and publish with `--without-web-analytics`;
changing a host setting does not remove source HTML. Retired approved pages kept
from the base retain their existing tags and are recorded separately. Verify the
served HTML and collection requests for the intended scope. For an interface
rollback, restore the prior release and read the served HTML as step 3 describes
for the release restored, tagged or untagged, before going on; how the Pages
setting behaves across a rollback is unmeasured. Google consent and
accepted catalog data do not need to change.

### Reading the numbers

**Visits** are Cloudflare's traffic metric, not unique humans, registrations or
proof that someone tried a particular feature. **Page Views** count page loads/
SPA navigation according to Cloudflare's rules, not our fixed GA view events.
Refusal no longer removes visitors from this separate counter when it is enabled,
but blockers, disabled JavaScript, failed requests, region exclusions, automated
traffic and repeat visits still affect coverage. Some reporting is sampled; do
not promise complete or exact totals. Cloudflare's Web Analytics cannot backfill
visits from before the beacon was activated. Existing edge/request analytics, if
available, are a different data source and must not be called a people count.

Compare trends within each system. Do not subtract GA **users** from Cloudflare
**visits** to calculate nonconsenters: those metrics have different definitions.
See Cloudflare's [metric definitions](https://developers.cloudflare.com/web-analytics/data-metrics/high-level-metrics/)
and [FAQ, including blockers and sampling](https://developers.cloudflare.com/web-analytics/faq/).

## Build and Google Analytics validation

The existing `site`, `demo` and `lab` commands include the shared Google integration;
there is no new Python dependency. The host must preserve the generated content
security policy. Don't install a duplicate Google tag through a hosting integration
or enable automatic enhanced measurement: either can bypass the event restrictions
or double count.

After deployment, open the HTTPS site in a fresh browser profile, opt in, and
visit Charts, Pattern dictionary, Compare charts and About. Check **Reports → Realtime**
in the property for those broad page views. Then test refusal and withdrawal.
The local development server intentionally cannot validate live collection.
Visitors who decline or block Google Analytics will not appear in GA statistics.

`tests/browser/analytics.spec.js` serves synthetic builds under intercepted HTTPS
origins. All third-party requests are fulfilled locally, including collection
requests, so tests cannot create fake production visitors. The regular suite uses
a stub tag and verifies opt-in, refusal, expiry, storage failure, cross-tab
revocation, privacy signals, cookie removal, personal import isolation, fixed
page fields, keyboard access, accessibility and mobile layout.

`tests/test_cloudflare_analytics.py` checks the default bytes, production tag scope,
CSP requirement, invalid inputs and emitted hashes. Owner preparation, recovery,
sitemap and hosting-comparison tests cover inheritance, exclusions and double insertion.
The production browser fixture contains the real build-time markup with a fictional
token; the test fulfills the vendor script and report requests locally. It checks
one beacon on root and localized deep links, no extra script execution during
navigation, and unchanged Google consent behavior. Only the local-build rejection
test adds a forbidden snippet to demonstrate CSP blocking. These tests are included
in the normal Playwright list. No test contacts an analytics provider.

For an additional Cloudflare audit, download the public vendor script from
`https://static.cloudflareinsights.com/beacon.min.js` into ignored `output/`, set
`CF_SDK_PATH` to its absolute path, and run the browser suite. This checks actual
serialized request bodies and headers after synthetic imports, searches, chart
selection, navigation and page exit, including Google opt-in and withdrawal.
The current vendor code removes URL queries and fragments; this audit does not
prove the contents of future vendor payloads. Recheck on vendor changes.

For an additional local Google audit, download the official public script from
`https://www.googletagmanager.com/gtag/js?id=G-FP9V9NF63J` into ignored `output/`,
set `GA_SDK_PATH` to its absolute path and run the same suite. This executes the
real tag but intercepts every outgoing collection request. It checks serialized
payloads for synthetic private-value sentinels and verifies that withdrawal also
works when the script arrives late. The downloaded vendor script is not bundled,
committed or redistributed with this package. Google may change its script or
property configuration; rerun this audit when changing tracking behavior.

## References

- [Cloudflare Pages activation](https://developers.cloudflare.com/pages/how-to/web-analytics/)
- [Cloudflare beacon origins](https://developers.cloudflare.com/web-analytics/data-metrics/data-origin-and-collection/)
- [Cloudflare CSP and measurement FAQ](https://developers.cloudflare.com/web-analytics/faq/)
- [GA4 configuration fields](https://developers.google.com/analytics/devguides/collection/ga4/reference/config)
- [Google tag privacy controls and opt-out](https://developers.google.com/tag-platform/security/guides/privacy)
- [Consent implementation](https://developers.google.com/tag-platform/security/guides/consent)
- [Enhanced measurement](https://support.google.com/analytics/answer/9216061)
- [Data retention](https://support.google.com/analytics/answer/7667196)
- [Google privacy policy](https://policies.google.com/privacy)

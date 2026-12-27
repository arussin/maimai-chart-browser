# Usage and traffic measurements

The private product dashboard and Cloudflare traffic analytics answer different questions. Keep their units separate.

Best 50 and achievement exports use six explicit counters: opening an exporter,
changing an export option, requesting image creation, an image becoming ready,
image creation failing, and clicking a PNG download. Creation and download details
are limited to Best 50, personal best or recorded play; option changes report only
version or partner. The report's image-export section displays these readable
labels. Download clicks do not prove a file was saved. Earlier days without these
counters are not measured zeroes.

Automatic preference restoration and invalidated or closed renders do not emit
completion or failure counts. No selected version, partner, song, player data,
image, URL or error text is logged. Forget player data retains the single existing
`data_action/clear` counter, labeled **Forget / clear player data** in owner reports.

Kamaitachi, Diving-Fish and LXNS connections add finite counts for initial reads and
manual refreshes. Diving-Fish and LXNS also record explicit connection, disconnect and
cleanup-retry stages. Opening their tracker links uses `resource_opened/diving_fish`
or `resource_opened/lxns`.
Session Report files keep the existing import counters; the six additional file
formats have separate finite method labels. Every method has attempt, preview shown, confirmed, saved locally,
cancelled and failed counters. Saved locally (`import_completed`) means the
browser committed the imported data, before any subsequent connection cleanup.
An authorization or read success alone is not an imported dataset. These
overlapping stage counts are not distinct imports, users or a
linked funnel. Automatic refresh, restored state and background availability,
status and cleanup checks do not create user-action counters. Separate version-2
diagnostics cover operation outcomes, including automatic refresh, storage,
provider cleanup and connector configuration. No account names, grant identifiers,
scores, source URLs or upstream error text enter the report.

GPC/DNT, client and server kill switches, preview suppression and dropped-batch
behavior also apply to the new events. Local validation does not establish hosted
collection. Apply the additive `0002_import_receipts.sql` migration first, release
the matching collector and owner reports/dashboards second, and release the new
browser counters last. An old collector rejects a batch with unknown finite
events, diagnostic sources or reasons, and the new reports require the migrated
columns. Keep production's version-2 diagnostics table and reader support; migration
0003 was released independently and does not imply that 0002 is installed. Record the
actual activation date; older missing counts
are not measured zeroes. The finite event matrix and acceptance boundaries are in
the [usage Worker guide](../usage-worker/README.md#import-and-provider-actions).

The owner dashboard and Markdown report have a dedicated **Imports** section by
service and method, with attempts, previews, confirmations, local commits,
cancellations and failures. Failure detail separates stages and fixed reasons,
including blocked authorization windows, authorization failure, empty scores,
expired connections, tracker agreement requirements and local storage failure.
Raw provider messages and private payloads are never report fields. A cleanup
failure after a local commit appears separately and does not change that commit
into a failed import.

First/latest receipt bounds are nullable ISO UTC values from the collector clock
for each daily aggregate tuple. Separate latest-attempt, latest-local-commit and
latest-failure columns make outcome timing visible. These are known receipt
times, not exact user-event timestamps or a sequence of individual actions.
Historical rows and old file exports without bounds stay unknown; a later receipt
cannot reconstruct the earlier timing. Dashboard filters apply to all these
tables. Today stays partial; the report CLI requires explicit `--include-today`
and otherwise defaults to completed New York days. Counts absent because of
opt-outs, blockers or dropped batches cannot be recovered or counted as zero.

| Source | Meaning | Limits |
|---|---|---|
| Private usage aggregates | Received daily actions by finite page type, event and detail | No unique people, sessions, click sequences, selected filter values or search text; opt-outs and dropped batches are absent; clients that name themselves crawlers are absent once the collector with `automation.ts` is deployed, and present before (18 December 2026 is inflated by one) |
| Cloudflare HTTP visits | Cloudflare visit metric within the selected host/window | Repeat and automated traffic can contribute; not unique humans |
| HTTP requests | All measured requests including assets | Not page views; many JSON/asset requests can serve one interaction |
| RUM page loads | Browser beacon page loads | Different coverage from edge requests; blockers and opt-outs affect it |
| Response codes and edge timing | Network/service health | Sampled estimates can miss sparse failures; do not treat them as complete logs |

Use the rolling 30-day period for traffic comparisons, retain sampling metadata, and label partial days. Successful empty measurements may be zero; unavailable queries or unknown collection coverage are not zero.

The three query templates in cloudflare-dashboard/ require an existing authorized account and a freshly supplied filter restricting the exact public hostname, requestSource=eyeball, and start/end timestamps. They contain no credentials or saved counts. Native RUM charts need their own dataset-specific host filter and must not reuse the HTTP filter shape.

The community badge and Tidbyt traffic Worker share the identified-automation policy in [traffic-policy.mjs](../community-badge/traffic-policy.mjs). It excludes identifiable tests, monitors and crawlers using 50 user-agent patterns and two exact client names. Ordinary or unknown browser identities remain eligible, so the result is not a count of unique humans and cannot reliably remove tests that impersonate normal browsers. The private usage collector applies the same 50 patterns to the request's own client name, without the two exact names, and stores nothing about it; see [its README](../usage-worker/README.md#crawlers-and-other-identified-automation-source-only-owner-deployment-required).

The badge's v6 source also shares the dashboard feed's
[network policy](../community-badge/traffic-networks.mjs). It excludes Tencent
Cloud Hong Kong for **maimai.party only**, using zone-scoped analytics. A security
custom rule on the zone tags that network's requests with the Skip action, which
changes nothing for the visitor, and the query sends `securityAction_neq: "skip"`.
It does not name the network: a Free-plan zone rejects any query that uses the
network field. The tag exists from 2026-11-27T16:00Z, so a window that starts
earlier still counts the network. The dataset keeps one security action for each
request, so nothing else may challenge or block that network, and a count that
rises with no error is the sign the tag has stopped. The user-agent policy is unchanged. Keep both
policy files byte-identical with `C:\Dev\tidbyt-suite\cloudflare\traffic-worker`
and run the badge's `tools/check-policy-sync.mjs` before publishing either Worker.
Send the clause only to a zone that has the tagging rule.
The badge owner must set `CF_ZONE_ID` and grant `CF_ANALYTICS_TOKEN`
**Zone > Analytics > Read** for maimai.party before deploying new code.
V6 cache keys/snapshots include the zone/query policy and cannot reuse account-scoped
v5 figures. Query failures keep a labelled valid v6 cache for under 24 hours in
the current UTC month, otherwise show unavailable. This source work does not
verify current permissions or deploy the badge; see its README for rollout/rollback.

Native dashboard charts labeled **Filtered** use the corresponding exclusions. On the traffic dashboard these cover visit and request totals, their trends, and visit breakdowns by country and device. The companion dashboard includes a filtered HTTP visit counter and whole-site trend. Charts labeled **All traffic** retain operational diagnostics, including errors, cache status, bandwidth and security actions. Charts labeled **Browser beacon** retain their RUM scope and are a separate measurement; neither group should be compared directly with the badge or Tidbyt visit count. The general query templates do not add automation exclusions automatically.

Compare filtered visits using the same exact hostname and start/end timestamps. The badge uses a cached rolling 30-day snapshot, while Tidbyt presents New York calendar-day buckets; the current day is partial. Native dashboard links can select a rolling 30-day window, and changing the window changes the total. Filtering analytics does not block requests or prevent search-engine indexing. No dashboard identifiers, personal-site topology or private verification snapshots are required by this guide.

Diagnostic operation outcomes and delivery limitations are documented in
[DIAGNOSTIC_LOGGING.md](DIAGNOSTIC_LOGGING.md). Existing search counts are search
interactions, not completed searches; chart-open and download-click counts do not
prove evidence loading or a completed file save. Historical unavailable rows
retain their original meaning.

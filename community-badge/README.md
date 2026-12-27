# maimai.party community badge

This source renders the public badge from Cloudflare HTTP visits over the rolling past 30 days. Counts are visits, not unique people. Both reports now use the same maintained user-agent policy to exclude identifiable automated tests, monitors and crawlers, including ClaudeBot, headless browser tests and marked verification clients. The filter applies to every total, country group and daily history bucket. Ordinary and unknown browser identities remain eligible; historical tests that impersonated an ordinary browser cannot be reliably removed. The policy does not block crawlers from accessing or indexing the site. Sampling metadata remains explicit.

The broader policy was deployed October 3, 2026, replacing the October 2 monitor-only filter. Live account- and zone-level queries, public responses and the GitHub profile image were verified. All 25 badge tests passed. Publishing this directory tracks the maintained source; it does not deploy a Worker.

## Build and test

Use Node 24 in a disposable workspace outside canonical source. On Windows, use a current-source copy under C:\DevCache; GitHub Actions uses a copy under its runner temporary directory. No package installation is needed for these commands:

```sh
node tools/build-assets.mjs
node --test tests/*.test.mjs
```

The asset builder uses the committed card picture (artwork/card.jpg, derived from the approved template; see ARTWORK.md), flag images encoded in JSON, and font outlines. It generates ignored assets.mjs. CI builds these assets and runs fictional tests without credentials or deployment.

## Runtime and release

The Worker now expects `CF_ZONE_ID` (the 32-hex maimai.party zone ID) and the
existing `CF_ANALYTICS_TOKEN` secret with **Zone > Analytics > Read**, scoped to
the maimai.party zone. `CF_ACCOUNT_ID` is no longer read by the new code. Configure
settings first through the owner-controlled workflow; never commit credential
values. Private Wrangler configuration and owner tooling stay local. This source
change does not deploy a Worker or change account permissions.

Fresh analytics snapshots are cached for one hour, with five-minute browser caching.
Refresh occurs on a request after expiry. Failure can use a labelled valid snapshot
under 24 hours old in the current UTC month, with five-minute retry backoff.
Invalid/missing configuration, token permission failures or rejected analytics
fields show an HTTP 200 SVG marked `unavailable` if no eligible v6 cache exists;
they never become zero or fall back to an unfiltered/account query. A missing token
can still use that zone's valid v6 cache; a missing/changed zone cannot find it.
Snapshot/cache version **6**, zone ID, scope and both policy versions isolate all
previous account-scoped counts, including v5. A v5 object placed under the new key
is also rejected. Existing downstream image caches can display an earlier response
until their own cache expires; changing the internal key cannot purge those caches.

## Network policy and owner rollout

`traffic-networks.mjs` here and in
`C:\Dev\tidbyt-suite\cloudflare\traffic-worker` must be byte-identical. It excludes
AS132203 by a tag set at the edge, not by network number. One security custom rule
on the maimai.party zone matches the network with the Skip action and logging on;
it changes nothing for the visitor and records the request with security action
`skip`. The query sends `securityAction_neq: "skip"` inside `AND`, alongside the
existing user-agent exclusions. The query uses `viewer.zones`,
`ZoneHttpRequestsAdaptiveGroupsFilter_InputObject`, `CF_ZONE_ID`, the exact
`maimai.party` host and `eyeball` source for both totals and countries. Other
scanner traffic can still contribute.

Why the tag: Cloudflare exposes the network field (`clientAsn`) only to zones on a
paid plan, and a Free zone rejects the whole query that names it. A Free zone
accepted a query that filters on the security action. That a Free zone records the
tag has not been seen: the rule has only run on a paid zone. The earlier policy,
`synthetic-hosting-networks-excluded-20261122`, sent `clientAsn_neq: "132203"`.
Over a full day (November 27 16:00 to November 28 16:00 UTC) both filters gave the
same visits, requests and country order on the live zone.

Limits of the tag:

- The clause goes only to maimai.party, the zone that has the rule. On a zone
  without it the clause hides nothing.
- Requests made before the rule existed (2026-11-27T15:57Z) carry no tag. The
  first tagged reading is from 15:59, so the rolling 30-day window is fully covered
  from 2026-12-27T16:00Z. **Do not deploy the badge from this source before then:**
  the count would include the network's earlier requests, with no error. Nothing in
  the code enforces the date.
- If the zone gets another custom rule, the tagging rule must stay last, and no
  other rule may use Skip, or its requests leave the counts too.
- The dataset keeps one security action for each request. Anything that ends or
  challenges the network's requests records its own action in place of the tag, and
  the network is counted again: rate limiting, a managed rule, an IP access rule,
  Super Bot Fight Mode, or Bot Fight Mode, which a custom rule cannot skip. Keep
  those from acting on the tagged network.
- Nothing fails when the tag stops working. The query succeeds and the count rises.
  After any change of plan or of the zone's security settings, read the zone's raw
  sampled request rows, which carry the network number on every plan, and confirm
  that the network's rows show `skip` and no other network's do.
- Adding a network means adding it to the edge rule and to `AUTOMATION_NETWORKS`,
  which the SVG description lists.

`traffic-policy.mjs` is **untouched** and remains byte-identical to the feed.
`X-Traffic-Policy` is unchanged; `X-Traffic-Network-Policy` identifies the added
policy, matching the dashboard feed. Do not fork network lists or bump the shared
user-agent policy to represent a network change. Before publishing either Worker,
synchronize both policy files and run the byte comparison from the prepared badge
directory (it fails on any difference, missing file, self-comparison or copied
badge directory). `npm test` also exercises the guard with independent fixtures;
the owner must still supply the actual dashboard source for release parity:

```sh
npm run check:policy -- C:/Dev/tidbyt-suite/cloudflare/traffic-worker
node tools/build-assets.mjs
node --test tests/*.test.mjs
```

Owner checklist for the tag policy. The badge it replaces is the zone-scoped v6
build with the network-number policy (seen live on December 11, 2026:
`X-Traffic-Network-Policy: synthetic-hosting-networks-excluded-20261122`), so no
setting, binding or token changes:

1. Not before 2026-12-27T16:00Z. Save the currently deployed badge version.
2. Confirm the tagging rule is enabled, last in order, with Skip and logging, and
   that no other rule on the zone records Skip. Confirm no other security product
   records an action for the network. Verify the zone accepts the exact
   tag-filtered query with the badge's token, and compare one complete 30-day
   window against the network-number filter while the zone can still run it. Do
   not silently remove the filter on an error. Run the policy parity guard.
3. Deploy the badge code, generated assets and all imported policy modules with
   the existing `/badges/community.svg` route and existing logging settings, and
   the dashboard feed with the same `traffic-networks.mjs`. Check
   `X-Badge-State: fresh`, both policy headers on both Workers, the SVG exclusion
   text and the 30-day query window. The internal cache starts cold under the new
   policy name; entries stored under the earlier policy name are not read.
4. On failure, prefer keeping the new code's labelled stale cache while correcting
   the cause. While the zone is on a paid plan, a code rollback restores the saved
   version, which gives the same counts by network number. **Once the zone is on
   the Free plan, do not roll back to it: fix forward.** That version names a field
   a Free zone rejects, so every refresh would fail and the badge would show
   unavailable.
   No static site release is involved.

The SVG embeds artwork, flags and lettering without external asset requests. See ARTWORK.md and artwork/provenance.json for attribution and hashes.

The visible headline retains the approved “freely serving [count] visitors this month” design, using the original Nunito outlines, colors and positioning. The SVG title and description specify that the underlying metric is sampled rolling-30-day visits.

// Synthetic traffic that presents ordinary browser identities, identified by network.
// The user-agent policy in traffic-policy.mjs cannot see it. The list below names the
// networks the edge rule tags; the badge's description lists them. It applies only to
// zone-scoped analytics. Add a network only on measured evidence; hosting networks also
// carry real people on VPNs, so a whole provider is excluded only when its traffic is
// not human.
export const NETWORK_POLICY = 'synthetic-hosting-networks-tagged-20261211';
// The networks below are tagged at the edge, and the query drops the tag. One security
// custom rule on the zone matches them by network number with the Skip action and
// logging on. It changes nothing for the visitor and records each of their requests
// with this security action. Adding a network means adding it to that rule and here.
// If the zone ever gets another custom rule, the tagging rule must stay last, and no
// other rule may use the Skip action: its requests would be dropped from the counts too.
// The dataset keeps one action for each request. A security product that ends the
// request or challenges it (rate limiting, a managed rule, Bot Fight Mode, an IP access
// rule) records its own action in place of the tag, and the network is counted again.
export const NETWORK_TAG_ACTION = 'skip';
// Requests made before the rule existed carry no tag. A query window that starts before
// this time still counts the networks' earlier requests. The first tagged reading is
// from 15:59; treat 16:00 as the start.
export const NETWORK_TAG_SINCE = '2026-11-27T15:57:00Z';
export const AUTOMATION_NETWORKS = Object.freeze([
  // Tencent Cloud, Hong Kong (AS132203). November 13 to 21, 2026: about 1,000 addresses,
  // six Chrome identities in equal shares, desktop only, no referrer, home page only,
  // at a flat rate around the clock. It raised maimai.party from about 500 visits a day
  // to between 3,465 and 6,592.
  '132203',
]);
// The query does not name a network. Cloudflare exposes the network field only to zones
// on a paid plan, and a Free zone rejects the whole query that uses it ("does not have
// access to the field 'clientasn'"). A Free zone accepted a query that filters on the
// security action; a Free zone recording the tag has not been seen yet.
// Keep this list to zones where the tagging rule exists: on any other zone the clause
// would hide nothing, or hide whatever else that zone skips.
export const NETWORK_FILTER_SITES = Object.freeze(['maimai.party']);

export function networkExclusions(site) {
  return NETWORK_FILTER_SITES.includes(site) && AUTOMATION_NETWORKS.length
    ? [{ securityAction_neq: NETWORK_TAG_ACTION }]
    : [];
}

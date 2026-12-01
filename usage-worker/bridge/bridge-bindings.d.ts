// The bridge's one binding, as bridge/wrangler.jsonc declares it. Written by hand: for a
// Worker with an entry module, `wrangler types` also declares that module globally, which
// collides with the collector's generated declarations in this one type-checked program.
interface StagingBridgeEnv {
  USAGE_COLLECTOR: Fetcher /* maimai-private-usage-staging */;
}

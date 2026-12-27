import test from 'node:test';
import assert from 'node:assert/strict';
import {NETWORK_POLICY, NETWORK_TAG_SINCE} from '../traffic-networks.mjs';
import {queryBody, monthPeriod, parseAnalytics, validSnapshot} from '../analytics.mjs';
import {cacheKey} from '../handler.mjs';

test('the badge query sends the tag clause and never the paid network field', () => {
  const env = { CF_ZONE_ID: 'a'.repeat(32) };
  const body = queryBody(env, monthPeriod(new Date('2026-12-28T00:00:00Z')));
  assert.deepEqual(body.variables.filter.AND.at(-1), { securityAction_neq: 'skip' });
  assert.doesNotMatch(JSON.stringify(body), /clientAsn/i);
});

test('the tag covers a whole 30-day window only once the rule is 30 days old', () => {
  const since = Date.parse(NETWORK_TAG_SINCE);
  // The first moment at which the badge's rolling window starts after the rule.
  const covered = new Date(since + 30 * 86400000);
  assert.ok(Date.parse(monthPeriod(covered).start) >= since);
  assert.ok(Date.parse(monthPeriod(new Date(covered.getTime() - 1)).start) < since);
});

test('a snapshot or cache entry from the network-number policy is not reused', () => {
  const now = new Date('2026-12-28T00:00:00Z'), period = monthPeriod(now);
  const payload = { data: { viewer: { zones: [{ total: [{ sum: { visits: 7 }, avg: { sampleInterval: 1 } }], regions: [] }] } } };
  const current = parseAnalytics(payload, period);
  const previous = 'synthetic-hosting-networks-excluded-20261122';
  assert.equal(current.networkPolicy, NETWORK_POLICY);
  assert.notEqual(NETWORK_POLICY, previous);
  assert.equal(validSnapshot(current, now), true);
  assert.equal(validSnapshot({ ...current, networkPolicy: previous }, now), false);
  const env = { CF_ZONE_ID: 'a'.repeat(32) };
  const key = cacheKey(env, period.month, 'https://maimai.party').url;
  assert.ok(key.includes('/' + NETWORK_POLICY + '/'));
  assert.ok(!key.includes(previous));
});

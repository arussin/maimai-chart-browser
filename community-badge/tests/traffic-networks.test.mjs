// Keep this file byte-identical in the badge and the Tidbyt traffic Worker.
import test from 'node:test';
import assert from 'node:assert/strict';
import {networkExclusions, AUTOMATION_NETWORKS, NETWORK_FILTER_SITES, NETWORK_POLICY, NETWORK_TAG_ACTION, NETWORK_TAG_SINCE} from '../traffic-networks.mjs';

test('tagged networks are excluded by their security action, not by network number', () => {
  const filter = networkExclusions('maimai.party');
  assert.deepEqual(filter, [{ securityAction_neq: 'skip' }]);
  assert.equal(NETWORK_TAG_ACTION, 'skip');
  // A Free zone rejects the whole query when it names the network field.
  assert.doesNotMatch(JSON.stringify(filter), /asn/i);
  assert.equal(new Set(AUTOMATION_NETWORKS).size, AUTOMATION_NETWORKS.length);
  for (const asn of AUTOMATION_NETWORKS) assert.match(asn, /^[1-9][0-9]{0,9}$/);
  assert.ok(AUTOMATION_NETWORKS.includes('132203'));
  assert.match(NETWORK_POLICY, /^synthetic-hosting-networks-tagged-\d{8}$/);
});

test('only zones that carry the tagging rule receive the clause', () => {
  assert.deepEqual([...NETWORK_FILTER_SITES], ['maimai.party']);
  // The other zone has no tagging rule: the clause would hide nothing there.
  for (const site of ['adamrussin.com', 'skated.adamrussin.com', 'traffic.maimai.party', '', undefined])
    assert.deepEqual(networkExclusions(site), []);
});

test('ordinary consumer networks are not excluded', () => {
  // Verizon, Comcast, T-Mobile US, Korea Telecom, NTT, China Telecom, China Mobile.
  for (const asn of ['701', '7922', '21928', '4766', '4713', '4134', '9808'])
    assert.equal(AUTOMATION_NETWORKS.includes(asn), false, asn);
});

test('the time the tagging rule began is recorded', () => {
  assert.equal(new Date(Date.parse(NETWORK_TAG_SINCE)).toISOString(), '2026-11-27T15:57:00.000Z');
});

import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {approvedPilotTarget, compareDeliveryBytes, deliveryArguments, withoutInspectionAnalytics} from './pilot_inspection.mjs';

const root = String.raw`C:\DevCache\fixture`;
const token = '0123456789abcdef0123456789abcdef';
const build = `<script defer src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "${token}"}'></script>`;
const pages = `<!-- Cloudflare Pages Analytics -->${build}<!-- Cloudflare Pages Analytics -->`;
const page = tag => Buffer.from(`<html><body>曲${tag}</body></html>`);
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const compare = (actual, expected = page(''), html = true) => compareDeliveryBytes(actual, expected, sha(expected), html);

test('legacy deployment form keeps both origins; explicit origins select only what was supplied', () => {
  const deployment = '01234567-89ab-cdef-0123-456789abcdef';
  assert.deepEqual(deliveryArguments([root, deployment]), {root, deployment, origins: [
    'https://01234567.maimai-party.pages.dev', 'https://maimai.party']});
  assert.deepEqual(deliveryArguments([root, '--origin', 'https://staging.maimai.party/']).origins,
    ['https://staging.maimai.party']);
  assert.equal(deliveryArguments([root, '--origin', 'https://maimai.party', '--origin',
    'https://preview.maimai-party.pages.dev']).origins.length, 2);
});

test('delivery origins reject credentials, paths, queries, fragments, ports and other hosts', () => {
  for (const origin of ['https://user:pass@maimai.party', 'https://maimai.party/?token=x',
    'https://maimai.party/#x', 'https://maimai.party/path', 'https://maimai.party:444',
    'http://maimai.party', 'https://127.0.0.1', 'https://evil.test',
    'https://staging.maimai.party.evil.test', 'https://maimai.party/a/..']) {
    assert.throws(() => deliveryArguments([root, '--origin', origin]), origin);
  }
  for (const args of [[], [root], [root, '--origin'], [root, '--cookie', 'x'],
    [root, '--origin', 'https://maimai.party', '--origin', 'https://maimai.party/']]) {
    assert.throws(() => deliveryArguments(args));
  }
});

test('profile allowlist adds exactly the staging hostname and refuses embedded credentials', () => {
  for (const host of ['maimai.party', 'staging.maimai.party', 'a.maimai-party.pages.dev', '127.0.0.1']) {
    assert.equal(approvedPilotTarget(new URL(`https://${host}/?view=catalog`)), true);
  }
  for (const host of ['localhost', 'maimai-party.pages.dev', 'evil.pages.dev',
    'staging.maimai.party.evil.test', 'maimai-party-site.workers.dev', 'user:pass@maimai.party']) {
    assert.equal(approvedPilotTarget(new URL(`https://${host}/`)), false);
  }
});

test('only the documented Pages block and exact generated build tag are excluded', () => {
  for (const [tag, form] of [[pages, 'pages'], [build, 'build']]) {
    const result = compare(page(tag));
    assert.equal(result.verified, true);
    assert.deepEqual(result.analyticsFormsExcluded, [form]);
    assert.equal(result.analyticsBlocksExcluded, 1);
  }
  assert.equal(compare(page('')).verified, true);
  assert.equal(compare(page(build), page(build)).verified, true);
  assert.equal(compare(page(pages.replaceAll("'", '"'))).verified, true);
});

test('all other byte changes, duplicate tags, missing retained tags and inventory drift fail', () => {
  for (const tag of [build + build, pages + build, pages + pages,
    build.replace(' defer ', ' async '), build.replace(token, token.toUpperCase()),
    build.replace('</script>', 'alert(1)</script>'), build.replace(' defer ', ' defer extra '),
    build.replace('beacon.min.js', 'beacon.min.js?x=1'), build.replace('"token": ', '"token":'),
    build.replace('</script>', '</script>\n'), pages.replace(' Analytics -->', ' analytics -->')]) {
    assert.equal(compare(page(tag)).verified, false, tag);
  }
  assert.equal(compare(page(build).subarray(1)).verified, false);
  assert.equal(compare(page(''), page(build)).verified, false);
  assert.equal(compare(page(build.replace(token, 'a'.repeat(32))), page(build)).verified, false);
  assert.equal(compare(page(build), page(''), false).verified, false);
  assert.equal(compareDeliveryBytes(page(''), page(''), 'bad-inventory', true).verified, false);
  const invalid = Buffer.from([0xff, 0xfe, 0x80]);
  assert.deepEqual(withoutInspectionAnalytics(invalid).bytes, invalid);
});

test('inspection entry points use pure helpers and retain anonymous isolated requests', () => {
  const delivery = readFileSync(new URL('./check_pilot_delivery.mjs', import.meta.url), 'utf8');
  const profile = readFileSync(new URL('./profile_pilot_browser.mjs', import.meta.url), 'utf8');
  assert.match(delivery, /deliveryArguments\(process.argv.slice\(2\)\)/);
  assert.match(delivery, /compareDeliveryBytes\(/);
  assert.match(delivery, /credentials:'omit',redirect:'error',referrerPolicy:'no-referrer'/);
  assert.match(profile, /approvedPilotTarget\(target\)/);
  assert.match(profile, /browser.newContext\(\{viewport:/);
  assert.doesNotMatch(delivery + profile, /httpCredentials|storageState|extraHTTPHeaders|addCookies/);
});

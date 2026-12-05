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

test('inspection preserves the caller buffer when no approved block was removed', () => {
  for (const bytes of [Buffer.alloc(0), page(''), page(build),
    page(pages.replace(' defer ', ' defer onload="changed" ')), Buffer.from([0xff, 0x00])]) {
    const result = withoutInspectionAnalytics(bytes);
    assert.equal(result.pagesBlocks, 0);
    assert.strictEqual(result.bytes, bytes);
  }
  const bytes = page(pages);
  const result = withoutInspectionAnalytics(bytes);
  assert.equal(result.pagesBlocks, 1);
  assert.notStrictEqual(result.bytes, bytes);
  assert.deepEqual(result.bytes, page(''));
});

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

test('only an approved Pages block on an untagged retained page is excluded', () => {
  const result = compare(page(pages));
  assert.equal(result.verified, true);
  assert.deepEqual(result.analyticsFormsExcluded, ['pages']);
  assert.equal(result.analyticsBlocksExcluded, 1);
  assert.equal(result.retainedHasBuildTag, false);
  assert.equal(result.sha256, sha(page('')));
  assert.equal(result.expected, sha(page('')));
  assert.equal(compare(page('')).verified, true);
  assert.equal(compare(page(build)).verified, false);
  assert.equal(compare(page(pages + pages)).verified, false);
  // Change only the src quote delimiters; replacing every quote makes invalid JSON/HTML.
  assert.equal(compare(page(pages.replace("src='https://static.cloudflareinsights.com/beacon.min.js'",
    'src="https://static.cloudflareinsights.com/beacon.min.js"'))).verified, true);
});

test('retained build tags remain at their exact byte offsets and are never excluded', () => {
  const retained = page(build);
  const result = compare(retained, retained);
  assert.equal(result.verified, true);
  assert.equal(result.retainedHasBuildTag, true);
  assert.equal(result.analyticsBlocksExcluded, 0);
  assert.deepEqual(result.analyticsFormsExcluded, []);
  assert.equal(result.sha256, sha(retained));
  assert.equal(result.expected, sha(retained));
  assert.doesNotMatch(JSON.stringify(result), new RegExp(token + '|<script'));
  for (const moved of [`${build}<html><body>曲</body></html>`,
    `<html>${build}<body>曲</body></html>`, `<html><body>${build}曲</body></html>`]) {
    assert.equal(compare(Buffer.from(moved), retained).verified, false);
  }
  assert.equal(compare(page(build + pages), retained).verified, false);
  assert.equal(compare(page(build + build), page(build + build)).verified, false);
  assert.deepEqual(withoutInspectionAnalytics(retained).bytes, retained);
});

test('Pages attribute bypasses stay in the bytes and fail comparison', () => {
  const wrap = script => `<!-- Cloudflare Pages Analytics -->${script}<!-- Cloudflare Pages Analytics -->`;
  for (const script of [
    `<script src="https://evil.example/a.js" data-x="src='https://static.cloudflareinsights.com/beacon.min.js'"></script>`,
    build.replace(' defer ', ' defer src="https://evil.example/a.js" '),
    build.replace(' defer ', ' defer SRC="https://static.cloudflareinsights.com/beacon.min.js" '),
    build.replace(' defer ', ' defer onload="alert(1)" '),
    build.replace(' defer ', ' defer onerror=alert(1) '),
    build.replace("beacon.min.js'", 'beacon.min.js"'),
    build.replace('<script ', '<script-x '),
    build.replace(' defer ', ' defer extra '),
    build.replace(' defer ', ' '),
    build.replace(' defer ', ' defer="" '),
    build.replace(' defer ', ' defer\u00a0'),
    build.replace(' defer ', ' defer\x00'),
    build.replace('</script>', 'alert(1)</script>'),
    build.replace('beacon.min.js', 'beacon.min.js?x=1'),
    build.replace(token, token.toUpperCase()),
    build.replace(token, token + '\\n'),
    build.replace(`{"token": "${token}"}`, `{"token":"${token}","token":"${token}"}`),
    build.replace(`{"token": "${token}"}`, `{"token":"${token}","extra":true}`),
    build.replace(`"${token}"`, '123'),
    build.replace('{"token": ', '{"other": '),
    build.replace('{"token": ', '{"token": invalid '),
  ]) {
    const received = page(wrap(script));
    assert.equal(compare(received).verified, false, script);
    assert.deepEqual(withoutInspectionAnalytics(received).bytes, received, script);
  }
  for (const script of [build.replace('{"token": ', '{"token":'),
    `<script data-cf-beacon='{"token":"${token}"}' src="https://static.cloudflareinsights.com/beacon.min.js" defer ></script>`,
    build.replace('"token"', '"to\\u006ben"')]) {
    assert.equal(compare(page(wrap(script))).verified, true, script);
  }
});

test('preview hosts require one ASCII DNS label of at most 63 characters', () => {
  for (const label of ['a', '0', 'preview-1', 'a'.repeat(63)]) {
    const origin = `https://${label}.maimai-party.pages.dev`;
    assert.equal(approvedPilotTarget(new URL(origin)), true, origin);
    assert.deepEqual(deliveryArguments([root, '--origin', origin]).origins, [origin]);
  }
  for (const label of ['', 'a.b', '-a', 'a-', 'foo_bar', 'a'.repeat(64), 'xn--jrw', '曲']) {
    const origin = `https://${label}.maimai-party.pages.dev`;
    assert.equal(approvedPilotTarget(new URL(origin)), false, origin);
    assert.throws(() => deliveryArguments([root, '--origin', origin]), origin);
  }
});

test('profile remote targets require HTTPS without a nondefault port; loopback permits HTTP(S)', () => {
  for (const host of ['maimai.party', 'staging.maimai.party', 'preview.maimai-party.pages.dev']) {
    for (const url of [`http://${host}/`, `ftp://${host}/`, `https://${host}:8443/`]) {
      assert.equal(approvedPilotTarget(new URL(url)), false, url);
    }
  }
  for (const url of ['http://127.0.0.1/', 'https://127.0.0.1/', 'http://127.0.0.1:8123/',
    'https://127.0.0.1:8443/']) assert.equal(approvedPilotTarget(new URL(url)), true, url);
  for (const url of ['ftp://127.0.0.1/', 'ws://127.0.0.1/', 'http://user:pass@127.0.0.1/']) {
    assert.equal(approvedPilotTarget(new URL(url)), false, url);
  }
});

test('legacy deployment UUID requires lowercase hexadecimal and exact groups', () => {
  for (const deployment of ['________-89ab-cdef-0123-456789abcdef',
    'ABCDEF01-89ab-cdef-0123-456789abcdef', '01234567-89abcdef-0123-4567-89abcdef',
    '01234567----------------------------', '01234567-89ab-cdef-0123-456789abcdef\n']) {
    assert.throws(() => deliveryArguments([root, deployment]), deployment);
  }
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

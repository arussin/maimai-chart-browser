import { test } from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { readFile, readdir } from 'node:fs/promises';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { moduleSource, evaluateModule } from './module.mjs';
import { STAGING_SAME_ORIGIN_SOURCES, STAGING_UNCHANGED_SOURCES } from '../staging-profile.mjs';

const origin = 'https://staging.maimai.party';
for (const staging of [false, true]) {
  test(`public reader ${staging ? 'staging' : 'production'} credentials are erased build literals`, async () => {
    const source = await moduleSource('runtime/verified-data', { staging });
    assert.ok(!source.includes('__MAIMAI_PUBLIC_REQUEST_CREDENTIALS__'));
    const requests = [];
    const bytes = new TextEncoder().encode('{"fictional":true}');
    const { PublicReader, sha256 } = evaluateModule(source, {
      URL,
      Uint8Array,
      TextDecoder,
      crypto: webcrypto,
      // Model an Access session: same-origin sends its cookie; omit does not.
      // Hosted verification separately proves actual Access policy and cookie delivery.
      fetch: async (url, options) => {
        requests.push({ url: String(url), options });
        return options.credentials === 'same-origin'
          ? new Response(bytes)
          : new Response(null, { status: 403 });
      },
      window: { __MAIMAI_PUBLIC_REQUEST_CREDENTIALS__: 'same-origin' },
    });
    const reader = new PublicReader(new URL(origin + '/'));
    const ref = { path: 'catalog.json', bytes: bytes.length, sha256: await sha256(bytes) };
    if (staging)
      assert.equal(new TextDecoder().decode(await reader.verified(ref)), '{"fictional":true}');
    else await assert.rejects(reader.verified(ref), /could not be loaded/);
    assert.equal(requests.length, 1);
    assert.equal(requests[0].options.credentials, staging ? 'same-origin' : 'omit');
    assert.equal(requests[0].options.redirect, 'error');
    assert.equal(requests[0].options.referrerPolicy, 'no-referrer');
    await assert.rejects(reader.read('https://other.invalid/catalog.json', 100), /Invalid public/);
    assert.equal(requests.length, 1, 'cross-origin reference never requests credentials');
    if (staging)
      await assert.rejects(reader.verified({ ...ref, sha256: '0'.repeat(64) }), /integrity/);
  });
}

for (const staging of [false, true]) {
  test(`export artwork request ${staging ? 'staging' : 'production'} credentials are an erased build literal`, async () => {
    // Behind the access gate a request without the session is redirected, which this
    // request refuses: the image then loses every piece of artwork not already cached.
    const source = await moduleSource('views/score-export-canvas', { staging });
    const policies = [...source.matchAll(/credentials:"([a-z-]+)",mode:"same-origin"/g)].map(
      (match) => match[1],
    );
    assert.deepEqual(policies, [staging ? 'same-origin' : 'omit']);
    assert.equal(source.includes('credentials:"omit"'), !staging);
    assert.ok(source.includes('redirect:"error"'));
  });
}

test('every request sent without credentials is classified for staging', async () => {
  // Any quoted `omit` counts, whatever it is the value of, so that a policy held in a
  // variable or passed through a helper is seen as well as one written in the request.
  const sources = fileURLToPath(new URL('../src/', import.meta.url));
  const found = {};
  for (const name of await readdir(sources, { recursive: true })) {
    if (!name.endsWith('.ts')) continue;
    const count = (await readFile(join(sources, name), 'utf8')).match(/['"`]omit['"`]/g)?.length;
    if (count) found['src/' + name.replaceAll('\\', '/')] = count;
  }
  const classified = Object.fromEntries([
    ...STAGING_SAME_ORIGIN_SOURCES.map((path) => [path, 1]),
    ...Object.entries(STAGING_UNCHANGED_SOURCES).map(([path, { requests }]) => [path, requests]),
  ]);
  assert.equal(
    Object.keys(classified).length,
    STAGING_SAME_ORIGIN_SOURCES.length + Object.keys(STAGING_UNCHANGED_SOURCES).length,
    'a source is in one list only',
  );
  assert.deepEqual(found, classified);
  for (const [path, { why }] of Object.entries(STAGING_UNCHANGED_SOURCES))
    assert.ok(why.trim().length > 10, path);
});

test('staging usage passes a cookie-required transport without reading authentication or private data', async () => {
  const source = await moduleSource('usage-staging', { staging: true });
  assert.ok(!source.includes('__MAIMAI_PUBLIC_REQUEST_CREDENTIALS__'));
  const accepted = [],
    attempted = [],
    listeners = [];
  const document = { prerendering: false, addEventListener: (name) => listeners.push(name) };
  Object.defineProperty(document, 'cookie', {
    get() {
      throw Error('No cookie access');
    },
  });
  const api = evaluateModule(source, {
    document,
    location: { origin },
    navigator: {},
    TextEncoder,
    AbortSignal,
    clearTimeout() {},
    window: { setTimeout: () => 1, addEventListener: (name) => listeners.push(name) },
    fetch: async (url, options) => {
      attempted.push(url);
      assert.equal(options.credentials, 'same-origin');
      assert.equal(options.redirect, 'error');
      assert.equal(options.referrerPolicy, 'no-referrer');
      assert.deepEqual(Object.keys(options.headers), ['Content-Type']);
      accepted.push(JSON.parse(options.body));
      return new Response(null, { status: 204 });
    },
  }).createUsage();
  api.activate('song');
  api.emit('search_used', 'charts', 'PRIVATE-SENTINEL');
  await api.flush();
  assert.deepEqual(attempted, ['/__usage']);
  assert.equal(accepted.length, 1);
  assert.equal(accepted[0].events.length, 1);
  assert.equal(accepted[0].events[0].event, 'page_view');
  assert.deepEqual(listeners.sort(), ['pagehide', 'visibilitychange']);
});

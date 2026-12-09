import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { loadModule } from './module.mjs';

const { retryableImport } = await loadModule('runtime/retry-import');
const failing = () => Promise.reject(new Error('not found'));

test('a first import uses the loader, once, and nothing else', async () => {
  const asked = [];
  let calls = 0;
  const load = retryableImport(
    () => ((calls += 1), import('./module.mjs')),
    (address) => (asked.push(address), failing()),
  );
  assert.equal(typeof (await load()).loadModule, 'function');
  await load();
  assert.equal(calls, 1, 'a module that loaded is kept');
  assert.deepEqual(asked, []);
});

test('after a failure the same chunk is asked for under an address not yet tried', async () => {
  const asked = [];
  let calls = 0,
    available = false;
  const load = retryableImport(
    () => ((calls += 1), import('./never-there-AB12CD34.js')),
    (address) => {
      asked.push(address);
      return available ? Promise.resolve({ renderer: true }) : failing();
    },
  );
  await assert.rejects(load(), { code: 'ERR_MODULE_NOT_FOUND' });
  assert.deepEqual(asked, [], 'the first try is the plain import');
  await assert.rejects(load(), /not found/);
  assert.deepEqual(asked, ['./never-there-AB12CD34.js?retry=1']);
  available = true;
  assert.deepEqual(await load(), { renderer: true });
  // A module that loaded is kept: later calls ask for nothing.
  assert.deepEqual(await load(), { renderer: true });
  assert.deepEqual(asked, [
    './never-there-AB12CD34.js?retry=1',
    './never-there-AB12CD34.js?retry=2',
  ]);
  assert.equal(calls, 1, 'the plain import is not made again');
});

test('calls that overlap share one attempt and count one failure', async () => {
  const asked = [];
  let release;
  const load = retryableImport(
    () => import('./never-there-AB12CD34.js'),
    (address) => {
      asked.push(address);
      return new Promise((resolve, reject) => {
        release = { resolve, reject };
      });
    },
  );
  await assert.rejects(load());
  const first = load(),
    second = load();
  assert.equal(first, second);
  await Promise.resolve();
  release.reject(new Error('still not found'));
  await assert.rejects(first, /still not found/);
  const third = load(),
    fourth = load();
  await Promise.resolve();
  release.resolve('renderer');
  assert.deepEqual(await Promise.all([third, fourth]), ['renderer', 'renderer']);
  assert.deepEqual(asked, [
    './never-there-AB12CD34.js?retry=1',
    './never-there-AB12CD34.js?retry=2',
  ]);
});

test('a loader that names no chunk is called again, also after it threw outright', async () => {
  let calls = 0;
  const asked = [];
  const load = retryableImport(
    () => {
      calls += 1;
      if (calls === 1) throw new Error('thrown, not rejected');
      return calls === 2 ? failing() : Promise.resolve('inlined');
    },
    (address) => (asked.push(address), failing()),
  );
  await assert.rejects(load(), /thrown, not rejected/);
  await assert.rejects(load(), /not found/);
  assert.equal(await load(), 'inlined');
  assert.equal(calls, 3);
  assert.deepEqual(asked, []);
});

test('only a chunk beside the importing file is retried', async () => {
  const asked = [];
  let calls = 0;
  for (const loader of [
    () => ((calls += 1), import('https://other.invalid/renderer-AB12CD34.js')),
    () => ((calls += 1), import('../outside/renderer-AB12CD34.js')),
    () => ((calls += 1), import('./renderer-AB12CD34.json')),
  ]) {
    const load = retryableImport(loader, (address) => (asked.push(address), failing()));
    await assert.rejects(load());
    await assert.rejects(load());
  }
  assert.equal(calls, 6, 'each loader was called for both tries');
  assert.deepEqual(asked, []);
});

// The retry takes the chunk's name from the loader's text. If the bundler stops writing it as
// `()=>import("./name-HASH.js")`, or one of these stops going through the retry, its second
// try silently becomes the plain import again.
for (const [what, prefix] of [
  ['the export renderer', 'score-export-canvas-'],
  ['the export jackets', 'export-artwork-'],
  ['the DXRating file metadata', 'import-dxrating-metadata-'],
  ['the provider import', 'import-provider-'],
  ['the image nameplate', 'score-export-afterglow-artwork-'],
  ['the image result artwork', 'score-export-result-artwork-'],
])
  test('the packaged build passes ' + what + ' to the retry in the form it reads', async () => {
    const assets = fileURLToPath(new URL('../../src/maimai_intelligence/assets/', import.meta.url));
    const manifest = JSON.parse(await readFile(assets + 'browser-assets.json', 'utf8'));
    const chunks = Object.keys(manifest.assets).filter((path) =>
      path.startsWith('browser/' + prefix),
    );
    assert.equal(chunks.length, 1);
    const name = chunks[0].slice('browser/'.length);
    const loader = '()=>import("./' + name + '")';
    const holders = [];
    let plain = 0;
    for (const path of Object.keys(manifest.assets)) {
      if (!path.startsWith('browser/') || path.startsWith('browser/browser-offline-')) continue;
      const source = await readFile(assets + path, 'utf8');
      if (source.includes(loader)) holders.push(path);
      // Any mention of the file: a static import of the same chunk elsewhere would evaluate
      // it a second time under its plain address after a retry had loaded it under another.
      plain += source.split('"./' + name + '"').length - 1;
    }
    assert.equal(holders.length, 1, 'one hosted chunk holds the loader');
    assert.equal(plain, 1, 'and nothing else imports the chunk, past the retry or statically');
    const text = await readFile(assets + holders[0], 'utf8');
    // The loader is the argument of one function, and that function is the retry.
    const at = text.indexOf(loader);
    const wrapper = /([\w$]+)\($/.exec(text.slice(0, at))?.[1];
    assert.ok(wrapper, 'the loader is passed straight to a function');
    assert.equal(text[at + loader.length], ')', 'as its only argument');
    // The retry is written in this chunk, or in a shared chunk this one imports it from
    // (once two chunks use it, the build keeps it apart from both).
    const names = (list) => list.split(',').map((name) => name.split(' as '));
    let home = text,
      local = wrapper;
    for (const [, list, file] of text.matchAll(/import\{([^}]*)\}from"\.\/([\w.-]+\.js)"/g)) {
      const exported = names(list).find(([name, alias]) => (alias ?? name) === wrapper)?.[0];
      if (!exported) continue;
      home = await readFile(assets + 'browser/' + file, 'utf8');
      local = names(/export\{([^}]*)\};?\s*$/.exec(home)?.[1] ?? '').find(
        ([name, alias]) => (alias ?? name) === exported,
      )?.[0];
    }
    assert.ok(local, 'the function is defined where it is imported from');
    const defined = home.indexOf('function ' + local + '(');
    assert.notEqual(defined, -1);
    assert.ok(
      home.slice(defined, defined + 400).includes('"?retry="'),
      'the function the loader is passed to is the retry',
    );
    let asked;
    const load = retryableImport(
      new Function('return ' + loader)(),
      (address) => ((asked = address), failing()),
    );
    await assert.rejects(load());
    await assert.rejects(load());
    assert.equal(asked, './' + name + '?retry=1');
  });

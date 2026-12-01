import { build } from 'esbuild';
import { readFile, writeFile, mkdir, readdir, unlink, realpath } from 'node:fs/promises';
import { resolve, dirname, relative, basename, isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { hostedPreloads, validateBrowserAssetSizes } from './build-graph.mjs';
import { stagingBrowserPlugin } from './staging-profile.mjs';
const base = dirname(fileURLToPath(import.meta.url)),
  root = resolve(base, '..'),
  productionAssets = resolve(root, 'src/maimai_intelligence/assets');
const args = process.argv.slice(2);
const checking = args.length === 1 && args[0] === '--check';
const staging = args.length === 2 && args[0] === '--staging-output';
if (args.length && !checking && !staging)
  throw Error('Use --check or --staging-output NEW_EXTERNAL_DIRECTORY');
let assets = productionAssets;
if (staging) {
  const requested = resolve(args[1]);
  assets = resolve(await realpath(dirname(requested)), basename(requested));
  const source = await realpath(root);
  const withinSource = relative(source, assets);
  if (
    !isAbsolute(withinSource) &&
    withinSource !== '..' &&
    !withinSource.startsWith('../') &&
    !withinSource.startsWith('..\\')
  )
    throw Error('Staging output must be outside the source checkout');
  // A staging build never overwrites an accepted bundle or packaged production assets.
  await mkdir(assets);
}
const usageAdapter = staging ? [stagingBrowserPlugin(base)] : [];
let stale = false;
const common = {
  bundle: true,
  write: false,
  target: 'es2022',
  minify: true,
  legalComments: 'none',
  charset: 'utf8',
};
const digest = (bytes) => ({
  sha256: createHash('sha256').update(bytes).digest('hex'),
  bytes: bytes.length,
});
async function output(path, bytes) {
  if (checking) {
    try {
      if (!Buffer.from(bytes).equals(await readFile(path))) stale = true;
    } catch {
      stale = true;
    }
  } else {
    await mkdir(dirname(path), { recursive: true });
    await writeFile(path, bytes);
  }
}
const compatibility = { version: 1, tool: 'esbuild-0.28.2', assets: {} };
for (const name of staging
  ? []
  : [
      'localization',
      'song-search',
      'support-config',
      'support-client',
      'support-stripe',
      'settings-menu',
      'player-data-core',
      'player-maishift',
      'chart-visuals',
      'challenge-matching',
      'chart-overview',
      'analytics',
    ]) {
  const result = await build({
    ...common,
    entryPoints: [resolve(base, 'src/compat', name + '.ts')],
    format: 'iife',
  });
  const bytes = result.outputFiles[0].contents;
  compatibility.assets[name + '.js'] = digest(bytes);
  await output(resolve(assets, name + '.js'), bytes);
}
if (!staging)
  await output(
    resolve(base, 'generated-assets.json'),
    JSON.stringify(compatibility, null, 2) + '\n',
  );
const manifest = {
  version: 1,
  tool: 'esbuild-0.28.2',
  entries: {},
  assets: {},
  replaces: [
    'settings-menu.js',
    'player-import-config.js',
    'player-ranges.js',
    'player-data-core.js',
    'player-maishift.js',
    'player-sources.js',
    'player-storage.js',
    'player-session.js',
    'player-data.js',
    'usage.js',
    'seo-navigation.js',
    'feature-announcements.js',
    'analytics.js',
    'catalog-query.js',
    'view-navigation.js',
    'challenge-review.js',
    'lab-loader.js',
  ],
};
const hosted = await build({
  ...common,
  entryPoints: [resolve(base, 'src/browser-entry.ts')],
  format: 'esm',
  splitting: true,
  plugins: usageAdapter,
  outdir: resolve(assets, 'browser'),
  chunkNames: '[name]-[hash]',
  entryNames: '[name]-[hash]',
  metafile: true,
});
const offline = await build({
  ...common,
  entryPoints: [resolve(base, 'src/browser-offline.ts')],
  format: 'iife',
  outdir: resolve(assets, 'browser'),
  entryNames: '[name]-[hash]',
  metafile: true,
});
for (const [kind, result, source] of [
  ['hosted', hosted, 'browser-entry.ts'],
  ['offline', offline, 'browser-offline.ts'],
]) {
  const expected = resolve(base, 'src', source);
  const entries = Object.entries(result.metafile.outputs).filter(
    ([, value]) => value.entryPoint && resolve(value.entryPoint) === expected,
  );
  if (entries.length !== 1) throw Error('Expected exactly one generated browser entry');
  manifest.entries[kind] = relative(assets, resolve(entries[0][0])).replaceAll('\\', '/');
}
manifest.preloads = hostedPreloads(
  hosted.metafile,
  resolve(assets, manifest.entries.hosted),
  assets,
  [resolve(base, 'src/application.ts')],
);
for (const file of [...hosted.outputFiles, ...offline.outputFiles]) {
  const path = relative(assets, file.path).replaceAll('\\', '/');
  manifest.assets[path] = digest(file.contents);
}
// Recovery embeds this expression inside its hash-bound legacy controller.
// It is never a browser entry, preload or global service.
const recoveryPagination = await build({
  ...common,
  entryPoints: [resolve(base, 'src/domain/catalog-row-selection.ts')],
  format: 'iife',
  globalName: 'rowSelection',
  metafile: true,
});
const recoveryBytes = Buffer.from(
  '(()=>{' +
    recoveryPagination.outputFiles[0].text +
    '\nreturn rowSelection.selectCatalogRows;})()',
);
const recoveryDigest = digest(recoveryBytes);
manifest.recoveryPagination =
  'browser/recovery-pagination-' + recoveryDigest.sha256.slice(0, 16) + '.js';
manifest.assets[manifest.recoveryPagination] = recoveryDigest;
validateBrowserAssetSizes(manifest);
for (const file of [...hosted.outputFiles, ...offline.outputFiles])
  await output(file.path, file.contents);
await output(resolve(assets, manifest.recoveryPagination), recoveryBytes);
// This directory is generated exclusively by this build. Reject or prune stale JS chunks.
const generatedRoot = resolve(assets, 'browser');
for (const name of await readdir(generatedRoot, { recursive: true }).catch(() => [])) {
  const path = resolve(generatedRoot, name);
  if (!path.startsWith(generatedRoot + '/') && !path.startsWith(generatedRoot + '\\'))
    throw Error('Invalid generated output path');
  if (!name.endsWith('.js') || manifest.assets['browser/' + name.replaceAll('\\', '/')]) continue;
  if (checking) stale = true;
  else await unlink(path);
}
await output(resolve(assets, 'browser-assets.json'), JSON.stringify(manifest, null, 2) + '\n');
if (stale)
  throw Error(
    'Generated browser assets are stale; build in the approved workspace, then promote reviewed generated files.',
  );

if (staging) {
  const inputs = Object.keys(hosted.metafile.inputs).map((path) => resolve(path));
  if (
    !inputs.includes(resolve(base, 'src/usage-staging.ts')) ||
    inputs.includes(resolve(base, 'src/usage.ts'))
  )
    throw Error('Staging build did not select its exclusive usage adapter');
  // What this build was made from, for the tool that assembles a site with it: the
  // build's own files, the package and compiler configuration, the dependency lock, and
  // every file of the checkout the compiler read. Dependencies are covered by the lock
  // and are not listed.
  const made = new Map(),
    checkout = await realpath(root);
  for (const path of [
    ...[
      'build.mjs',
      'build-graph.mjs',
      'staging-profile.mjs',
      'package.json',
      'package-lock.json',
      'tsconfig.json',
    ].map((name) => resolve(base, name)),
    ...[hosted, offline, recoveryPagination]
      .flatMap((result) => Object.keys(result.metafile.inputs))
      .map((path) => resolve(path)),
  ]) {
    // Real paths on both sides, so a checkout reached through a link is still inside.
    const name = relative(checkout, await realpath(path)).replaceAll('\\', '/');
    if (name.split('/').includes('node_modules')) continue;
    if (isAbsolute(name) || name === '' || name === '..' || name.startsWith('../'))
      throw Error('Staging build read a file outside the checkout: ' + path);
    made.set(name, digest(await readFile(path)).sha256);
  }
  await output(
    resolve(assets, 'staging-build.json'),
    JSON.stringify(
      {
        schema_version: 'maimai-staging-browser-2',
        usage_origin: 'https://staging.maimai.party',
        production_manifest_sha256: digest(
          await readFile(resolve(productionAssets, 'browser-assets.json')),
        ).sha256,
        staging_manifest_sha256: digest(await readFile(resolve(assets, 'browser-assets.json')))
          .sha256,
        usage_adapter: 'web/src/usage-staging.ts',
        public_request_credentials: 'same-origin',
        offline_request_credentials: 'omit',
        shared_entry: 'web/src/browser-entry.ts',
        inputs: Object.fromEntries([...made].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))),
      },
      null,
      2,
    ) + '\n',
  );
}

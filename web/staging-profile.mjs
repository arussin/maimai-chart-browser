import { readFile } from 'node:fs/promises';
import { dirname, relative, resolve } from 'node:path';

/**
 * The requests the hosted build makes for this site's own files and its own usage path.
 * Staging stands behind an access gate that admits a request only with its session, so on
 * staging each of these is sent with same-origin credentials. Each source holds exactly
 * one such request. Paths are relative to `web`.
 */
export const STAGING_SAME_ORIGIN_SOURCES = Object.freeze([
  'src/usage-client.ts',
  'src/runtime/verified-data.ts',
  'src/views/score-export-canvas.ts',
]);

/**
 * Every other source that sends a request without credentials: how many such requests it
 * holds, and why staging leaves them so. A test counts every quoted `omit` under `src`
 * against these two lists, so a new one fails until it is decided which list it belongs in.
 */
export const STAGING_UNCHANGED_SOURCES = Object.freeze({
  'src/runtime/import-connector-flags.ts': {
    requests: 1,
    why: 'A route of the import service, which staging does not have; the chooser keeps its bundled list.',
  },
  'src/views/player-kamaitachi.ts': { requests: 1, why: 'Another origin.' },
  'src/views/player-sources.ts': {
    requests: 2,
    why: 'An address the player gives for a public report, which never gets a session, and a route of the import service, which staging does not have.',
  },
  'src/views/support-client.ts': {
    requests: 1,
    why: 'A route of the support service, which staging does not have.',
  },
});

const OMITTED = "credentials: 'omit'";

/**
 * The staging form of one source, named relative to `web`: its one credential policy
 * changed. Nothing for a source that staging leaves as it is.
 */
export function stagingSource(name, source) {
  if (!STAGING_SAME_ORIGIN_SOURCES.includes(name)) return undefined;
  if (source.split(OMITTED).length !== 2)
    throw Error('Staging same-origin request must have exactly one credential policy: ' + name);
  return source.replace(OMITTED, "credentials: 'same-origin'");
}

/** Build-only policy: production/offline compiler inputs and fetch literals stay unchanged. */
export function stagingBrowserPlugin(base) {
  const sameOrigin = new Set(STAGING_SAME_ORIGIN_SOURCES.map((path) => resolve(base, path)));
  return {
    name: 'explicit-staging-profile',
    setup(builder) {
      builder.onResolve({ filter: /^\.\/usage$/ }, (argument) =>
        resolve(argument.resolveDir, argument.path) === resolve(base, 'src/usage')
          ? { path: resolve(base, 'src/usage-staging.ts') }
          : undefined,
      );
      builder.onLoad({ filter: /\.ts$/ }, async ({ path }) => {
        if (!sameOrigin.has(path)) return;
        return {
          contents: stagingSource(
            relative(base, path).replaceAll('\\', '/'),
            await readFile(path, 'utf8'),
          ),
          loader: 'ts',
          resolveDir: dirname(path),
        };
      });
    },
  };
}

// A dynamic import that can be tried again.
//
// A browser keeps a failed module address for the life of the page: once `import()` has
// failed, the same call fails again at once and sends no request, whatever the server or
// the browser's own cache now holds. Measured in Chrome on the staging site, December 3,
// 2026: a tab that met a missing export script could not export again until it was
// reloaded, although the script had come back.
//
// The build writes each chunk's file name into the loader's own text, so after a failure
// the same file is asked for under an address this page has not tried: its name and a
// query. A "not found" the browser stored for the plain address does not answer that one
// either. Where the loader's text names no chunk (the offline bundle, unit tests) the
// loader is simply called again.
//
// Calls that overlap share one attempt, and a module that has loaded is kept, so a page
// never evaluates the chunk under two addresses.
//
// Not covered: a chunk whose own static imports failed. Those addresses are remembered
// the same way, and a new address for the importing file does not change them.
const CHUNK = /\bimport\((["'])(\.\/[\w.-]+\.js)\1\)/;

export function retryableImport<T>(
  load: () => Promise<T>,
  // Resolved against this file's own address, which the build keeps beside every chunk.
  again: (address: string) => Promise<T> = (address) => import(address),
): () => Promise<T> {
  let failures = 0,
    attempt: Promise<T> | undefined;
  return () => {
    if (attempt) return attempt;
    const chunk = failures ? CHUNK.exec(String(load))?.[2] : undefined;
    const current = Promise.resolve().then(() =>
      chunk ? again(chunk + '?retry=' + failures) : load(),
    );
    attempt = current;
    // Registered before any caller's own handler, so a caller that tries again from its
    // handler already starts a new attempt.
    current.catch(() => {
      failures += 1;
      attempt = undefined;
    });
    return current;
  };
}

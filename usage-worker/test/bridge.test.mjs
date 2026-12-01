/** Compile the actual bridge Worker and cross a local service binding into a separate D1. */
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  mkdtemp,
  readdir,
  readFile,
  realpath,
  rm,
  writeFile,
} from "node:fs/promises";
import { basename, dirname, join, sep } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";
import { Miniflare, convertV4MiniflareOptions } from "miniflare";

const root = fileURLToPath(new URL("..", import.meta.url));
const wrangler = join(
  dirname(fileURLToPath(import.meta.resolve("wrangler/package.json"))),
  "bin/wrangler.js",
);
const origin = "https://staging.maimai.party";
const body = JSON.stringify({
  version: 1,
  events: [{ event: "page_view", page: "charts", detail: "", count: 1 }],
});
test(
  "compiled private bridge forwards only permitted headers to the existing collector and separate D1",
  { timeout: 30000 },
  async (t) => {
    const directory = await mkdtemp(join(tmpdir(), "maimai-staging-bridge-"));
    const violations = join(directory, "network-violations.txt");
    const commandEnv = {};
    for (const key of [
      "PATH",
      "Path",
      "SystemRoot",
      "SYSTEMROOT",
      "WINDIR",
      "TEMP",
      "TMP",
      "TMPDIR",
    ])
      if (process.env[key] !== undefined) commandEnv[key] = process.env[key];
    Object.assign(commandEnv, {
      CI: "true",
      NO_COLOR: "1",
      WRANGLER_SEND_METRICS: "false",
      WRANGLER_HIDE_BANNER: "true",
      WRANGLER_LOG_PATH: join(directory, "wrangler.log"),
      XDG_CONFIG_HOME: join(directory, "configuration"),
      NODE_OPTIONS: `--require "${join(root, "test/local-network.cjs").replaceAll("\\", "/")}"`,
      MAIMAI_NETWORK_VIOLATIONS: violations,
    });
    let mf,
      passed = false;
    try {
      // The pinned Wrangler bundles the Worker from its real configuration and sends nothing.
      const compiled = spawnSync(
        process.execPath,
        [
          wrangler,
          "deploy",
          "--dry-run",
          "--config",
          join(root, "bridge/wrangler.jsonc"),
          "--outdir",
          join(directory, "bridge-worker"),
        ],
        {
          cwd: directory,
          env: commandEnv,
          encoding: "utf8",
          timeout: 15000,
        },
      );
      await writeFile(
        join(directory, "compile.txt"),
        compiled.stdout + compiled.stderr,
      );
      assert.equal(compiled.status, 0, compiled.stderr);
      await assert.rejects(
        readFile(violations),
        (error) => error.code === "ENOENT",
      );
      // It read the configuration as written: the one binding, and nothing it did not know.
      const report = compiled.stdout + compiled.stderr;
      assert.ok(
        report.includes("env.USAGE_COLLECTOR (maimai-private-usage-staging)"),
        report,
      );
      assert.ok(report.includes("--dry-run: exiting now."), report);
      assert.doesNotMatch(report, /warning|unexpected|deprecat/i);
      const config = JSON.parse(
        await readFile(join(root, "bridge/wrangler.jsonc"), "utf8"),
      );
      const scripts = (await readdir(join(directory, "bridge-worker"))).filter(
        (name) => name.endsWith(".js"),
      );
      assert.deepEqual(scripts, ["bridge.js"]);
      const collector = await build({
        stdin: {
          contents: `import collector from './staging.ts';
        export default {fetch(request, env) {
          // Assert at the receiving service boundary, before invoking unchanged collector logic.
          for (const name of request.headers.keys())
            if (!['content-type', 'origin', 'dnt', 'sec-gpc', 'transfer-encoding', 'content-length'].includes(name)) return new Response(name, {status: 599});
          // The edge's request metadata (place, network, client) must stop at the bridge too:
          // a fresh request carries none at all.
          if (request.cf != null) return new Response('cf', {status: 598});
          return collector.fetch(request, env);
        }}`,
          resolveDir: root,
        },
        bundle: true,
        write: false,
        format: "esm",
        target: "es2022",
      });
      const outboundService = () => {
        throw Error("Private staging fixture forbids external requests");
      };
      mf = new Miniflare(
        convertV4MiniflareOptions({
          resourcePersistencePath: join(directory, "state"),
          workers: [
            {
              name: "bridge",
              compatibilityDate: config.compatibility_date,
              modules: true,
              scriptPath: join(directory, "bridge-worker/bridge.js"),
              modulesRoot: join(directory, "bridge-worker"),
              outboundService,
              serviceBindings: { USAGE_COLLECTOR: "collector" },
            },
            {
              name: "collector",
              compatibilityDate: "2026-09-22",
              modules: true,
              script: collector.outputFiles[0].text,
              outboundService,
              d1Databases: { USAGE_DB: "staging-bridge-test" },
              bindings: { USAGE_ENABLED: "true" },
            },
            {
              // Shows what a Worker on a route is handed, so the check above is not empty.
              name: "probe",
              compatibilityDate: "2026-09-25",
              modules: true,
              routes: ["probe.invalid/*"],
              script: `export default {fetch(request) {
                return new Response(JSON.stringify(request.cf ?? null));
              }}`,
              outboundService,
            },
          ],
        }),
      );
      const db = await mf.getD1Database("USAGE_DB", "collector");
      const schema = (
        await Promise.all(
          ["0001_daily.sql", "0002_import_receipts.sql"].map((name) =>
            readFile(join(root, "migrations", name), "utf8"),
          ),
        )
      ).join("\n");
      for (const sql of schema
        .replace(/--[^\n]*/g, "")
        .split(";")
        .filter((sql) => sql.trim()))
        await db.prepare(sql).run();
      const metadata = {
        city: "PRIVATE-SENTINEL",
        asOrganization: "PRIVATE-SENTINEL",
        botManagement: { ja3Hash: "PRIVATE-SENTINEL" },
      };
      assert.ok(
        (
          await (
            await mf.dispatchFetch("https://probe.invalid/", { cf: metadata })
          ).text()
        ).includes("PRIVATE-SENTINEL"),
        "the fixture hands a routed Worker the request metadata it was given",
      );
      const send = (path = "/__usage", options = {}) =>
        mf.dispatchFetch(origin + path, {
          method: "POST",
          body,
          cf: metadata,
          ...options,
          headers: {
            Origin: origin,
            "Content-Type": "application/json",
            ...options.headers,
          },
        });
      const receiptFloor = Date.now();
      const accepted = await send("/__usage", {
        headers: {
          Cookie: "CF_Authorization=PRIVATE-SENTINEL",
          Authorization: "Bearer PRIVATE-SENTINEL",
          "Cf-Access-Jwt-Assertion": "PRIVATE-SENTINEL",
          "Cf-Access-Authenticated-User-Email": "PRIVATE-SENTINEL",
          "Cf-Connecting-Ip": "192.0.2.1",
          "X-Forwarded-For": "192.0.2.1",
          Referer: "PRIVATE-SENTINEL",
          "User-Agent": "PRIVATE-SENTINEL",
          "Cf-Ray": "PRIVATE-SENTINEL",
        },
      });
      assert.equal(accepted.status, 204, await accepted.text());
      assert.equal(
        (
          await db
            .prepare("SELECT SUM(count) AS count FROM usage_daily")
            .first()
        ).count,
        1,
      );
      for (const headers of [{ DNT: "1" }, { "Sec-GPC": "1" }])
        assert.equal((await send("/__usage", { headers })).status, 204);
      // The zone's exact route keeps these from the bridge; it refuses them all the same.
      for (const path of [
        "/__usage/",
        "/__usage?private=1",
        "/catalogs/fictional.json",
        "/",
      ])
        assert.equal((await send(path)).status, 404);
      assert.equal(
        (
          await send("/__usage", {
            headers: { Origin: "https://maimai.party" },
          })
        ).status,
        400,
      );
      assert.equal(
        (
          await send("/__usage", {
            body: body.replace("page_view", "PRIVATE-SENTINEL"),
          })
        ).status,
        400,
      );
      assert.equal(
        (await send("/__usage", { method: "GET", body: undefined })).status,
        405,
      );
      for (const other of [
        "https://maimai.party",
        "https://maimai-party-staging.pages.dev",
      ])
        assert.equal(
          (
            await mf.dispatchFetch(other + "/__usage", {
              method: "POST",
              body,
              headers: {
                Origin: other,
                "Content-Type": "application/json",
              },
            })
          ).status,
          404,
        );
      assert.equal(
        (
          await db
            .prepare("SELECT SUM(count) AS count FROM usage_daily")
            .first()
        ).count,
        1,
      );
      const rows = (await db.prepare("SELECT * FROM usage_daily").all())
        .results;
      assert.equal(rows.length, 1);
      assert.equal(
        new Date(rows[0].first_received_at).toISOString(),
        rows[0].first_received_at,
      );
      assert.equal(rows[0].last_received_at, rows[0].first_received_at);
      assert(Date.parse(rows[0].first_received_at) >= receiptFloor);
      assert(Date.parse(rows[0].last_received_at) <= Date.now());
      assert.ok(!JSON.stringify(rows).includes("PRIVATE-SENTINEL"));
      passed = true;
    } finally {
      await mf?.dispose();
      if (passed) {
        const resolved = await realpath(directory),
          tempRoot = await realpath(tmpdir());
        assert.ok(
          resolved.startsWith(tempRoot + sep) &&
            basename(resolved).startsWith("maimai-staging-bridge-"),
        );
        await rm(resolved, { recursive: true, force: true });
      } else t.diagnostic("Retained private staging failure: " + directory);
    }
  },
);

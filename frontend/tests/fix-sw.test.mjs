// The service worker, executed: a fake network and fake caches around the real
// file, so these pin what a reader gets rather than what the source looks like.
import test from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import { readFile } from "node:fs/promises";
import { fakeCaches, json } from "./helpers/browser.mjs";

const code = await readFile(new URL("../public/sw.js", import.meta.url), "utf8");
const ORIGIN = "http://web.test";

function boot(network) {
  const handlers = {};
  const caches = fakeCaches();
  globalThis.fetch = network;
  const resolve = (request, init) =>
    network(typeof request === "string" ? new Request(ORIGIN + request, init) : request);
  vm.runInNewContext(code, {
    self: {
      location: { origin: ORIGIN },
      addEventListener: (name, handler) => { handlers[name] = handler; },
      skipWaiting() {},
      clients: { claim() {} },
    },
    caches, fetch: resolve, Response, Request, URL, URLSearchParams, console,
  });
  return {
    caches,
    install: async () => {
      let job;
      handlers.install({ waitUntil: (value) => { job = value; } });
      await job;
    },
    go: async (url, init) => {
      let answer;
      handlers.fetch({ request: new Request(ORIGIN + url, init), respondWith: (value) => { answer = value; } });
      if (!answer) return null; // left to the browser
      const response = await answer;
      // Cache writes happen behind the response.
      await new Promise((done) => setTimeout(done, 3));
      return response;
    },
  };
}
const pathOf = (request) => {
  const url = new URL(typeof request === "string" ? request : request.url, ORIGIN);
  return url.pathname + url.search;
};
const DOC = "/api/reader/doc?path=b&n=1";
const STATE = "/api/reader/state?path=b";
const put = (state) => ({ method: "PUT", body: JSON.stringify({ path: "b", state }) });

test("visiting covers never evicts the app shell (M44)", async () => {
  const worker = boot(async (request) =>
    new Response(pathOf(request) === "/" ? '<script src="/assets/app-1.js"></script>' : "x"));
  await worker.install();
  for (let i = 0; i < 200; i += 1) await worker.go(`/api/books/cover?path=b${i}`);
  const cache = await worker.caches.open("pytb-app-v2");
  assert.ok(await cache.match("/"), "the html is gone");
  assert.ok(await cache.match("/assets/app-1.js"), "the app's JS is gone");
  const covers = (await cache.keys()).filter((key) => key.url.includes("/cover?"));
  assert.ok(covers.length <= 160, `the content budget still holds (${covers.length})`);
});

test("a chapter is current while online and cached when offline (M45)", async () => {
  let text = "old";
  let up = true;
  const worker = boot(async () => {
    if (!up) throw new TypeError("offline");
    return new Response(text);
  });
  await worker.go(DOC);
  text = "new";
  assert.equal(await (await worker.go(DOC)).text(), "new");
  up = false;
  assert.equal(await (await worker.go(DOC)).text(), "new");
});

test("newer text seen online reaches the downloaded copy", async () => {
  let up = true;
  const worker = boot(async () => {
    if (!up) throw new TypeError("offline");
    return new Response("new");
  });
  await (await worker.caches.open("pytb-v2-offline")).put(DOC, new Response("downloaded"));
  await worker.go(DOC);
  up = false;
  assert.equal(await (await worker.go(DOC)).text(), "new");
});

test("refreshing a download is never answered from a copy (M49)", async () => {
  const worker = boot(async () => new Response("x"));
  await worker.go(DOC);
  assert.equal(await worker.go(DOC, { cache: "reload" }), null);
});

test("a new timeline drops the audio it does not describe (M46)", async () => {
  let version = "1";
  const worker = boot(async (request) => new Response(`${pathOf(request).includes("meta") ? "meta" : "audio"}${version}`));
  const audio = "/api/tts/chapter-audio?path=b&n=1";
  await worker.go(`${audio}&meta=1`);
  await worker.go(audio);
  // Unchanged timeline: the cached bytes stay, no second download.
  version = "1";
  await worker.go(`${audio}&meta=1`);
  assert.ok(await (await worker.caches.open("pytb-tts-audio")).match(audio).catch(() => null)
    ?? await worker.caches.match(audio));
  version = "2";
  assert.equal(await (await worker.go(`${audio}&meta=1`)).text(), "meta2");
  assert.equal(await (await worker.go(audio)).text(), "audio2");
});

test("a position saved offline keeps the bookmarks and reaches the server (M47)", async () => {
  let up = true;
  const server = { pos: { ch: 7 }, bookmarks: [{ id: "a" }, { id: "b" }], rev: 3 };
  const writes = [];
  const worker = boot(async (request) => {
    if (!up) throw new TypeError("offline");
    if (request.method === "PUT") {
      const { state } = JSON.parse(await request.text());
      writes.push(state);
      Object.assign(server, state.pos ? { pos: state.pos } : {});
      return json({ ok: true });
    }
    return json(server);
  });
  await worker.go(STATE);
  up = false;
  await worker.go("/api/reader/state", put({ pos: { ch: 8 } }));
  await worker.go("/api/reader/state", put({ bookmarks: [{ id: "c" }] }));
  await worker.go("/api/reader/state", put({ unbookmark: ["a"] }));
  const offline = await (await worker.go(STATE)).json();
  assert.equal(offline.pos.ch, 8);
  assert.deepEqual(offline.bookmarks.map((mark) => mark.id), ["c", "b"]);

  up = true;
  const online = await (await worker.go(STATE)).json();
  assert.equal(online.pos.ch, 8);
  assert.deepEqual(writes, [{ pos: { ch: 8 }, bookmarks: [{ id: "c" }], unbookmark: ["a"] }]);
  await worker.go(STATE);
  assert.equal(writes.length, 1, "sent once");
});

test("an offline position never drags another device backwards (M47)", async () => {
  let up = false;
  const writes = [];
  const worker = boot(async (request) => {
    if (!up) throw new TypeError("offline");
    if (request.method === "PUT") { writes.push(JSON.parse(await request.text()).state); return json({ ok: true }); }
    return json({ pos: { ch: 20 }, rev: 9 });
  });
  await worker.go("/api/reader/state", put({ pos: { ch: 8 }, bookmarks: [{ id: "c" }] }));
  up = true;
  assert.equal((await (await worker.go(STATE)).json()).pos.ch, 20);
  assert.deepEqual(writes, [{ bookmarks: [{ id: "c" }] }]);
});

test("an online save supersedes the queued one (M47)", async () => {
  let up = false;
  const writes = [];
  const worker = boot(async (request) => {
    if (!up) throw new TypeError("offline");
    if (request.method === "PUT") { writes.push(JSON.parse(await request.text()).state); return json({ ok: true }); }
    return json({ pos: { ch: 9 } });
  });
  await worker.go("/api/reader/state", put({ pos: { ch: 8 } }));
  up = true;
  await worker.go("/api/reader/state", put({ pos: { ch: 9 } }));
  await worker.go(STATE);
  assert.deepEqual(writes, [{ pos: { ch: 9 } }]);
});

import assert from "node:assert/strict";
import { test } from "node:test";

import { cachedJson, cachedResponse } from "../src/lib/offlineFallback.mjs";

const URL_ = "http://10.0.2.2:5064/api/reader/chapter?n=340";

function withCaches(store) {
  const original = Object.getOwnPropertyDescriptor(globalThis, "caches");
  Object.defineProperty(globalThis, "caches", {
    configurable: true,
    value: {
      match: async (url) => {
        if (!(url in store)) return undefined;
        return new Response(store[url], { headers: { "Content-Type": "application/json" } });
      },
    },
  });
  return () => {
    if (original) Object.defineProperty(globalThis, "caches", original);
    else delete globalThis.caches;
  };
}

test("a downloaded answer is served when the API cannot be reached", async () => {
  const restore = withCaches({ [URL_]: JSON.stringify({ title: "Chương 340" }) });
  assert.deepEqual(await cachedJson(URL_), { title: "Chương 340" });
  restore();
});

test("nothing cached means nothing invented", async () => {
  const restore = withCaches({});
  assert.equal(await cachedJson(URL_), null);
  assert.equal(await cachedResponse(URL_), null);
  restore();
});

test("a cache that is unusable cannot break an online request", async () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "caches");
  Object.defineProperty(globalThis, "caches", {
    configurable: true,
    value: { match: () => { throw new Error("quota"); } },
  });
  assert.equal(await cachedJson(URL_), null);
  if (original) Object.defineProperty(globalThis, "caches", original);
  else delete globalThis.caches;
});

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  apiBase,
  apiUrl,
  isNative,
  needsServer,
  normalizeBase,
  saveApiBase,
  setApiBase,
} from "../src/lib/apiBase.mjs";

test("no base means same-origin, so the browser build is unchanged", () => {
  setApiBase("");
  assert.equal(apiBase(), "");
  assert.equal(apiUrl("/api/jobs"), "/api/jobs");
});

test("a bare host gets http and no trailing slash", () => {
  assert.equal(normalizeBase("192.168.1.96:5000"), "http://192.168.1.96:5000");
  assert.equal(normalizeBase("http://pc.local:5000/"), "http://pc.local:5000");
  assert.equal(normalizeBase("  https://books.example  "), "https://books.example");
});

test("an unparsable address is ignored instead of breaking every request", () => {
  assert.equal(normalizeBase("::::"), "");
  assert.equal(normalizeBase("http://"), "");
});

test("a configured base prefixes every API path", () => {
  setApiBase("192.168.1.96:5000");
  assert.equal(apiUrl("/api/reader/doc?path=x"), "http://192.168.1.96:5000/api/reader/doc?path=x");
  // non-path input (blob:, data:, absolute) is left alone
  assert.equal(apiUrl("blob:abc"), "blob:abc");
  setApiBase("");
});

test("the saved base is read back when nothing overrides it", () => {
  const store = new Map([["pytb.apiBase", "http://10.0.0.5:5000"]]);
  globalThis.localStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, v),
  };
  setApiBase("");            // an explicit empty override wins
  assert.equal(apiBase(), "");
  saveApiBase("10.0.0.5:5000");
  assert.equal(apiBase(), "http://10.0.0.5:5000");
  assert.equal(store.get("pytb.apiBase"), "http://10.0.0.5:5000");
  delete globalThis.localStorage;
});

test("the app shell asks for a server, the browser never does", () => {
  setApiBase("");
  assert.equal(isNative(), false);
  assert.equal(needsServer(), false);
  globalThis.window = { Capacitor: { isNativePlatform: () => true } };
  assert.equal(isNative(), true);
  assert.equal(needsServer(), true);
  setApiBase("192.168.1.96:5000");
  assert.equal(needsServer(), false);
  setApiBase("");
  delete globalThis.window;
});

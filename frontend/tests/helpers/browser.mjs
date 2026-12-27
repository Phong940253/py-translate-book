// Run the app's real TypeScript modules under node:test, without a browser.
//
// Node strips types by itself; what is missing is bundler-style resolution
// (`./foo` -> `./foo.ts`) and the handful of globals the modules touch. React is
// stubbed because these tests call the plain functions next to the hooks.
import { registerHooks } from "node:module";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

const STUBS = {
  react: "export const useEffect=()=>{},useLayoutEffect=()=>{},useMemo=(f)=>f(),"
    + "useState=(v)=>[v,()=>{}],useRef=(v)=>({current:v}),useCallback=(f)=>f,"
    + "useSyncExternalStore=(_s,g)=>g();"
    + "export default {useEffect,useLayoutEffect,useMemo,useState,useRef,useCallback,"
    + "useSyncExternalStore,useDebugValue(){}};",
};

registerHooks({
  resolve(specifier, context, next) {
    if (STUBS[specifier]) {
      return { url: `data:text/javascript,${encodeURIComponent(STUBS[specifier])}`, shortCircuit: true };
    }
    if (specifier.startsWith(".") && context.parentURL?.startsWith("file:")
      && !/\.(mjs|js|ts|tsx)$/.test(specifier)) {
      const base = new URL(specifier, context.parentURL).href;
      for (const suffix of [".ts", ".tsx", "/index.ts"]) {
        if (existsSync(fileURLToPath(base + suffix))) return { url: base + suffix, shortCircuit: true };
      }
    }
    return next(specifier, context);
  },
});

export const load = (path) => import(new URL(`../../src/${path}`, import.meta.url).href);

const ORIGIN = "http://web.test";

export class FakeCache {
  constructor() { this.map = new Map(); }
  key(request) { return new URL(typeof request === "string" ? request : request.url, ORIGIN).href; }
  async match(request) { return this.map.get(this.key(request))?.clone(); }
  async put(request, response) {
    const key = this.key(request);
    this.map.delete(key);
    this.map.set(key, response);
  }
  async delete(request) { return this.map.delete(this.key(request)); }
  async keys() { return [...this.map.keys()].map((url) => ({ url })); }
  async add(url) {
    const response = await fetch(url);
    if (!response.ok) throw new TypeError("bad response");
    await this.put(url, response);
  }
}

export function fakeCaches() {
  const stores = new Map();
  return {
    stores,
    open: async (name) => {
      if (!stores.has(name)) stores.set(name, new FakeCache());
      return stores.get(name);
    },
    match: async (request) => {
      for (const store of stores.values()) {
        const hit = await store.match(request);
        if (hit) return hit;
      }
      return undefined;
    },
    keys: async () => [...stores.keys()],
    delete: async (name) => stores.delete(name),
  };
}

/** Fresh globals for one test. `native` makes it look like the Android shell. */
export function installBrowser({ native = false } = {}) {
  const values = new Map();
  globalThis.localStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => { values.set(key, String(value)); },
    removeItem: (key) => { values.delete(key); },
  };
  globalThis.window = {
    location: { origin: ORIGIN },
    addEventListener() {},
    removeEventListener() {},
    setTimeout: (...args) => setTimeout(...args),
    clearTimeout: (...args) => clearTimeout(...args),
    setInterval: (...args) => setInterval(...args),
    clearInterval: (...args) => clearInterval(...args),
    localStorage: globalThis.localStorage,
    ...(native ? { Capacitor: { isNativePlatform: () => true } } : {}),
  };
  globalThis.caches = fakeCaches();
  return { caches: globalThis.caches, storage: values };
}

export const json = (value, status = 200) => new Response(JSON.stringify(value), {
  status,
  headers: { "content-type": "application/json" },
});

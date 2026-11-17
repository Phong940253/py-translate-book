// Batch-decode mianhuatang-style chapter payloads with the site's own decoder.
//
// Usage:
//   node tools/mirrors/mht_decode.js <input.json> <output.json> <decoder.js>
//
// input.json  : {"1": "<var c value>", "2": "..."}
// output.json : {"1": "<decoded html fragment>", ...}
//
// The decoder script is the site's /public/js/get20260103.js.  It only needs a
// small DOM/window stub; the real page calls php_decrypt_js(c) after a 10s
// countdown, we call it directly.
const fs = require("fs");
const vm = require("vm");

const [inputFile, outputFile, decoderFile] = process.argv.slice(2);
if (!inputFile || !outputFile || !decoderFile) {
  console.error("usage: node mht_decode.js <input.json> <output.json> <decoder.js>");
  process.exit(2);
}

const payloads = JSON.parse(fs.readFileSync(inputFile, "utf8"));

const fakeEl = () => ({
  innerHTML: "",
  style: {},
  setAttribute() {},
  getAttribute() { return ""; },
  appendChild() {},
});
const documentStub = {
  getElementById: () => fakeEl(),
  querySelector: () => fakeEl(),
  querySelectorAll: () => [],
  createElement: () => fakeEl(),
  addEventListener() {},
  write() {},
  documentElement: { clientWidth: 390, clientHeight: 844 },
  body: fakeEl(),
  head: fakeEl(),
  cookie: "",
  referrer: "",
  title: "",
  readyState: "complete",
};
const windowStub = {
  document: documentStub,
  navigator: {
    userAgent:
      "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 " +
      "(KHTML, like Gecko) Chrome/155.0.0.0 Mobile Safari/537.36",
    platform: "Linux armv8l",
    maxTouchPoints: 5,
  },
  location: {
    href: "https://www.mianhuatang123.com/",
    host: "www.mianhuatang123.com",
    protocol: "https:",
  },
  screen: { width: 390, height: 844 },
  innerWidth: 390,
  outerWidth: 390,
  innerHeight: 844,
  outerHeight: 844,
  addEventListener() {},
  removeEventListener() {},
  setInterval: () => 0,
  clearInterval() {},
  setTimeout: () => 0,
  clearTimeout() {},
  atob: (s) => Buffer.from(s, "base64").toString("binary"),
  btoa: (s) => Buffer.from(s, "binary").toString("base64"),
  console,
  TextDecoder,
  TextEncoder,
  Uint8Array,
  escape,
  unescape,
  decodeURIComponent,
  encodeURIComponent,
};
windowStub.window = windowStub;
windowStub.self = windowStub;
windowStub.globalThis = windowStub;
const jq = () => ({ attr: () => "", on() {}, each() {}, html() {}, text() {} });
windowStub.$ = jq;
windowStub.jQuery = jq;

const ctx = vm.createContext(windowStub);
ctx.window = windowStub;
ctx.document = documentStub;
ctx.navigator = windowStub.navigator;
ctx.location = windowStub.location;
ctx.screen = windowStub.screen;
ctx.innerWidth = 390;
ctx.setInterval = () => 0;
ctx.setTimeout = () => 0;
ctx.clearInterval = () => {};
ctx.clearTimeout = () => {};
ctx.atob = windowStub.atob;
ctx.btoa = windowStub.btoa;
ctx.console = console;
ctx.TextDecoder = TextDecoder;
ctx.Uint8Array = Uint8Array;
ctx.escape = escape;
ctx.unescape = unescape;
ctx.decodeURIComponent = decodeURIComponent;
ctx.encodeURIComponent = encodeURIComponent;

vm.runInContext(fs.readFileSync(decoderFile, "utf8"), ctx, { filename: decoderFile });
if (typeof ctx.php_decrypt_js !== "function") {
  console.error("decoder did not define php_decrypt_js");
  process.exit(3);
}

const out = {};
let failed = 0;
for (const [key, c] of Object.entries(payloads)) {
  try {
    out[key] = ctx.php_decrypt_js(c);
  } catch (e) {
    failed++;
    out[key] = "";
    console.error(`decode failed ${key}: ${e && e.message}`);
  }
}
fs.writeFileSync(outputFile, JSON.stringify(out), "utf8");
console.error(`decoded ${Object.keys(out).length - failed}/${Object.keys(out).length}`);
process.exit(failed ? 1 : 0);

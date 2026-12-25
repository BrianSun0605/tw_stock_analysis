import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { runInNewContext } from "node:vm";

const listeners = {};
const origin = "https://test.invalid";
const cacheData = new Map();
const cache = {
  async addAll(paths) {
    for (const path of paths) {
      const resource = path.split("?")[0];
      if (resource.startsWith("/static/") || resource.startsWith("/picture/")) {
        assert.ok(existsSync(new URL(".." + resource, import.meta.url)), resource);
      }
      cacheData.set(path, path);
    }
  },
  async match(path) { return cacheData.get(path.url ? path.url.slice(origin.length) : path); },
  async put(path, response) { cacheData.set(path, response); },
};
let online = true;
const live = { ok: true, body: "private page" };
const env = {
  URL,
  self: {
    location: { origin },
    addEventListener(type, fn) { listeners[type] = fn; },
    skipWaiting() {},
  },
  caches: { async open() { return cache; } },
  async fetch() {
    if (!online) throw Error("offline");
    return live;
  },
};
runInNewContext(readFileSync(new URL("../static/service-worker.js", import.meta.url), "utf8"), env);
let pending;
listeners.install({ waitUntil(promise) { pending = promise; } });
await pending;
function request(path, mode = "cors", method = "GET") {
  let result;
  listeners.fetch({
    request: { method, mode, url: new URL(path, origin).href },
    respondWith(promise) { result = promise; },
  });
  return result;
}
assert.equal(await request("/", "navigate"), live);
assert.equal(cacheData.has("/"), false);
online = false;
assert.equal(await request("/", "navigate"), "/static/offline.html");
assert.equal(await request("/offline/securities.json"), "/offline/securities.json");
for (const path of ["/static/js/learning.js", "/static/js/learning-curriculum.js",
  "/static/js/offline.js", "/static/js/i18n.js", "/static/js/dom.js"]) {
  assert.equal(await request(path), path);
}
for (const path of ["/", "/task/abc", "/stream/abc", "/download/private.pdf", "/search?q=0050",
  "/shutdown", "/analyze", "/unlisted", "https://other.invalid/static/js/offline.js"]) {
  assert.equal(request(path), undefined);
}
assert.equal(request("/", "navigate", "POST"), undefined);
assert.equal(cacheData.has("/"), false);
console.log("Offline contracts passed");

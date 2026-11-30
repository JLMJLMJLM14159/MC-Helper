// Loads extension/background.js with a fake `browser` and checks the Origin-stripping listener.
// Run: node tests/test_bg_origin.js
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const src = fs.readFileSync(path.join(__dirname, '..', 'extension', 'background.js'), 'utf8');
const manifest = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'extension', 'manifest.json'), 'utf8'));
let listener = null, filter = null, extra = null;
const browser = {
  runtime: { getURL: (p) => 'moz-extension://abc/' + p },
  webRequest: { onBeforeSendHeaders: { addListener: (fn, f, x) => { listener = fn; filter = f; extra = x; } } },
};
const ctx = { browser, fetch: () => new Promise(() => {}), setTimeout, atob, URL, console };
vm.runInNewContext(src, ctx);

assert.ok(listener, 'no onBeforeSendHeaders listener registered');
assert.ok(extra.includes('blocking') && extra.includes('requestHeaders'));
assert.ok(filter.urls.includes('https://login.live.com/*'), 'filter must cover login.live.com');
assert.ok(manifest.permissions.includes('webRequest') && manifest.permissions.includes('webRequestBlocking'));

const headers = [{ name: 'Origin', value: 'moz-extension://abc' }, { name: 'Content-Type', value: 'application/x-www-form-urlencoded' }];
const ours = listener({ originUrl: 'moz-extension://abc/_generated_background_page.html', requestHeaders: headers });
assert.deepStrictEqual(ours.requestHeaders.map((h) => h.name), ['Content-Type'], 'Origin not stripped from our request');

const theirs = listener({ originUrl: 'https://some-site.example/', requestHeaders: headers });
assert.ok(!theirs || !theirs.requestHeaders, 'must not touch other pages\' requests');
console.log('all passed');

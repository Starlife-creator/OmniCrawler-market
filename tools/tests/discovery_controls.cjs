// SPDX-License-Identifier: MIT
// Offline interaction test for the actual inline scripts. No browser, npm module or network.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const data = JSON.parse(fs.readFileSync(0, 'utf8'));

class Control extends EventTarget {
  constructor(attrs = {}) {
    super();
    this.attrs = {...attrs};
    this.dataset = Object.fromEntries(Object.entries(attrs)
      .filter(([key]) => key.startsWith('data-')).map(([key, val]) => [key.slice(5), val]));
    this.classList = {add() {}, remove() {}, toggle() {}};
    this.textContent = '';
    this.value = '';
  }
  emit(type) { this.dispatchEvent(new Event(type)); }
  getAttribute(key) { return this.attrs[key] ?? null; }
  setAttribute(key, val) { this.attrs[key] = val; }
  focus() {}
}

function listPage(search) {
  const cards = data.cards.map(attrs => new Control(attrs));
  const buttons = data.buttons.map(attrs => new Control(attrs));
  const ids = Object.fromEntries(buttons.filter(b => b.attrs.id).map(b => [b.attrs.id, b]));
  for (const id of ['q', 'live', 'nomatch']) ids[id] = new Control();
  for (const [id, values] of Object.entries(data.options)) {
    ids[id] = new Control();
    ids[id].options = values.map(value => ({value}));
    ids[id].value = values[0];
  }
  const groups = ['plugin', 'template', 'component'].map(kind => {
    const grid = {dataset: {}, children: cards.filter(c => c.dataset.kind === kind)};
    const count = new Control();
    return {querySelector: s => s === '.grid' ? grid : count};
  });
  const find = (attr, value) => buttons.find(b => b.getAttribute(attr) === value);
  const document = {
    getElementById: id => ids[id], addEventListener() {},
    querySelectorAll: s => s === 'article.card' ? cards : s.startsWith('section.group') ? groups
      : buttons.filter(b => b.getAttribute(s.slice(1, -1)) !== null),
  };
  const location = {pathname: '/mirror/catalog.html', search, hash: ''};
  const history = {replaceState: (_a, _b, next) => { location.search = new URL(next, 'https://example.invalid').search; }};
  vm.runInNewContext(data.list_js, {document, location, history, window: {history}, URLSearchParams});
  const shown = () => cards.filter(c => !c.hidden).map(c => c.dataset.name).sort();
  const shownLinks = () => data.card_links.filter((_href, i) => !cards[i].hidden).sort();
  return {ids, find, shown, shownLinks, location};
}

const p = listPage('');
if (data.capability_search) {
  for (const [query, targets] of Object.entries(data.capability_search)) {
    p.ids.q.value = query;
    p.ids.q.emit('input');
    const links = p.shownLinks();
    for (const href of targets) assert.ok(links.includes(href), query + ' should find ' + href);
    if (data.exact_results) {
      assert.deepEqual(links, targets.sort());
      assert.deepEqual(listPage(p.location.search).shownLinks(), links);
    }
  }
  return;
}
if (data.inventory) {
  for (const [key, expected] of Object.entries(data.inventory.platforms)) {
    p.find('data-card-platform', key).emit('click');
    assert.deepEqual(p.shown(), expected.sort(), 'platform: ' + key);
    p.ids['reset-filters'].emit('click');
  }
  for (const btn of data.buttons.filter(b => b['data-tag-chip'])) {
    const key = btn['data-tag-chip'];
    p.find('data-tag-chip', key).emit('click');
    assert.deepEqual(p.shown(), data.inventory.tags[key].sort(), 'tag: ' + key);
    p.ids['reset-filters'].emit('click');
  }
  return;
}
const linux = p.find('data-card-platform', 'linux');
linux.emit('click');
assert.deepEqual(p.shown(), ['Gamma OCR 语言包']);
assert.equal(p.ids.kind.value, 'component');
assert.equal(linux.getAttribute('aria-pressed'), 'true');
assert.deepEqual(listPage(p.location.search).shown(), p.shown()); // shared filter in a nested mirror
p.ids.platform.value = 'windows';
p.ids.platform.emit('change');
assert.deepEqual(p.shown(), ['Windows 配方']);
p.find('data-kind-tab', 'all').emit('click'); // scope switches clear the component-only facet
assert.equal(p.ids.platform.value, '');
assert.equal(p.shown().length, 5);
p.find('data-tag-chip', 'linux').emit('click');
assert.deepEqual(p.shown(), ['Beta 学术检索模板']); // tag named like a platform
p.find('data-tag-chip', 'pdf').emit('click');
assert.equal(p.shown().length, 3); // template category "PDF" is not a tag
p.ids.platform.value = 'linux';
p.ids.platform.emit('change'); // intersects, doesn't discard the tag
assert.deepEqual(p.shown(), []);
assert.equal(p.ids.nomatch.hidden, false);
p.ids['reset-filters'].emit('click');
assert.equal(p.location.search, '');
assert.equal(p.shown().length, 5);
assert.equal(listPage('?kind=plugin&platform=linux').ids.platform.disabled, true);
assert.equal(listPage('?platform=undeclared').shown().length, 5);

async function copy(mode) {
  const source = {textContent: data.entry_id}, status = new Control(), btn = new Control({'data-copy': data.entry_id});
  let selected, written;
  const selection = {
    removeAllRanges() { selected = undefined; },
    addRange(range) { selected = range.source; },
    toString() { return selected?.textContent || ''; },
  };
  const document = {
    getElementById: id => ({'entry-id': source, 'copy-status': status})[id],
    querySelectorAll: () => [btn], createRange: () => ({selectNodeContents(node) { this.source = node; }}),
  };
  const navigator = mode === 'ok' || mode === 'denied' ? {
    clipboard: {writeText(value) {
      if (mode === 'denied') return Promise.reject(new Error('denied'));
      written = value; return Promise.resolve();
    }},
  } : {};
  vm.runInNewContext(data.detail_js, {document, navigator, window: {getSelection: () => mode === 'no-selection' ? null : selection}});
  btn.emit('click');
  await Promise.resolve();
  return [status.textContent, written, selection.toString()];
}

(async () => {
  assert.deepEqual(await copy('ok'), ['已复制 ID。', data.entry_id, '']);
  for (const mode of ['absent', 'denied']) {
    assert.deepEqual(await copy(mode), ['已选中 ID，请使用系统的复制操作。', undefined, data.entry_id]);
  }
  assert.deepEqual(await copy('no-selection'), ['未能自动复制，请手动选中上方的 ID 并复制。', undefined, '']);
})().catch(err => { console.error(err); process.exitCode = 1; });

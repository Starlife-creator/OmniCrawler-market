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
  emit(type, attrs = {}) { return this.dispatchEvent(Object.assign(new Event(type, {cancelable: true}), attrs)); }
  getAttribute(key) { return this.attrs[key] ?? null; }
  setAttribute(key, val) { this.attrs[key] = val; }
  focus() {}
}

function listPage(search) {
  const cards = data.cards.map(attrs => new Control(attrs));
  const buttons = data.buttons.map(attrs => {
    const b = new Control(attrs), count = attrs['data-tag-chip'] ? new Control() : null;
    b.querySelector = selector => selector === '.tag-chip-num' ? count : null;
    return b;
  });
  const ids = Object.fromEntries(buttons.filter(b => b.attrs.id).map(b => [b.attrs.id, b]));
  for (const id of ['q', 'live', 'nomatch']) ids[id] = new Control();
  for (const [id, values] of Object.entries(data.options)) {
    const select = ids[id] = new Control();
    const attrs = id === 'cat' ? data.category_options.map(o => o.attrs) : values.map(value => ({value}));
    select.options = attrs.map(a => Object.assign(new Control(a), {value: a.value}));
    select.selectedIndex = 0;
    Object.defineProperty(select, 'value', {
      get() { return this.options[this.selectedIndex]?.value ?? ''; },
      set(value) { this.selectedIndex = this.options.findIndex(o => o.value === value); },
    });
  }
  const groups = ['plugin', 'template', 'component'].map(kind => {
    const grid = {dataset: {}, children: cards.filter(c => c.dataset.kind === kind),
      appendChild(item) { this.children.splice(this.children.indexOf(item), 1); this.children.push(item); }};
    const count = new Control();
    return {querySelector: s => s === '.grid' ? grid : count};
  });
  const find = (attr, value) => buttons.find(b => b.getAttribute(attr) === value);
  const document = Object.assign(new Control(), {
    getElementById: id => ids[id],
    querySelectorAll: s => s === 'article.card' ? cards : s.startsWith('section.group') ? groups
      : buttons.filter(b => b.getAttribute(s.slice(1, -1)) !== null),
  });
  ids.q.focus = () => { document.activeElement = ids.q; };
  const location = {pathname: '/mirror/catalog.html', search, hash: ''};
  const history = {writes: 0, replaceState(_a, _b, next) {
    const url = new URL(next, 'https://example.invalid');
    location.search = url.search; location.hash = url.hash; this.writes++;
  }};
  const window = Object.assign(new Control(), {history});
  const traverse = (search, hash = '') => { Object.assign(location, {search, hash}); window.emit('popstate'); };
  vm.runInNewContext(data.list_js, {document, location, history, window, URLSearchParams});
  const shown = () => cards.filter(c => !c.hidden).map(c => c.dataset.name).sort();
  const shownLinks = () => data.card_links.filter((_href, i) => !cards[i].hidden).sort();
  return {ids, find, shown, shownLinks, location, document, history, traverse};
}

const p = listPage('');
if (data.catalog_history) {
  // A returned entry must agree with opening its URL afresh, not inherit filters from its neighbor.
  const snapshot = page => ({
    filters: ['q', 'kind', 'cat', 'sort', 'platform'].map(id => page.ids[id].value),
    tag: page.find('data-tag-chip', 'pdf').getAttribute('aria-pressed'),
    links: page.shownLinks(), live: page.ids.live.textContent,
  });
  const writes = p.history.writes;
  for (const [search, hash] of [
    ['?q=alpha&kind=plugin&cat=processor&tag=pdf&sort=name', '#main'],
    ['?platform=linux', ''], // existing shorthand: component scope without an explicit kind
    ['?kind=template&cat=utility&tag=old-custom', '#main'], // keep a shared zero-match intersection
    ['?kind=unknown&sort=unknown&platform=unknown', ''],
    ['', ''], ['?platform=linux', '#main'],
  ]) {
    p.traverse(search, hash);
    assert.deepEqual(snapshot(p), snapshot(listPage(search)), search);
    assert.equal(p.location.search, search); assert.equal(p.location.hash, hash);
    assert.equal(p.history.writes, writes); // navigation itself must not rewrite the visited entry
  }
  return;
}
if (data.contextual_tag_counts) {
  function count(page, tag, n, active = false) {
    const chip = page.find('data-tag-chip', tag);
    assert.equal(chip.querySelector('.tag-chip-num').textContent, String(n), tag);
    assert.equal(chip.disabled, n === 0 && !active, tag);
    assert.equal(chip.getAttribute('aria-pressed'), String(active), tag);
    assert.ok(chip.getAttribute('aria-label').includes('匹配 ' + n + ' 个条目'), tag);
  }
  function select(page, id, value) {
    page.ids[id].value = value;
    page.ids[id].emit(id === 'q' ? 'input' : 'change');
  }
  count(p, 'pdf', 3);
  select(p, 'kind', 'plugin');
  p.find('data-tag-chip', '学术').emit('click');
  assert.deepEqual(p.shownLinks(), ['zeta-downloader.html']);
  count(p, '学术', 1, true);
  count(p, 'pdf', 2); // replacements, not the intersection with 学术
  count(p, '抽取', 1);
  count(p, '工具', 0);
  p.find('data-tag-chip', 'pdf').emit('click');
  assert.equal(p.shownLinks().length, 2);
  select(p, 'q', 'alpha');
  count(p, 'pdf', 1, true);
  count(p, '学术', 0);
  select(p, 'q', '');
  select(p, 'cat', 'plugin:utility');
  count(p, 'pdf', 1, true);
  count(p, '抽取', 0);
  p.ids['reset-filters'].emit('click');
  count(p, 'pdf', 3);
  count(p, '工具', 2);
  select(p, 'platform', 'linux');
  count(p, 'pdf', 1);
  count(p, '工具', 1);
  select(p, 'platform', 'windows');
  count(p, 'pdf', 0);
  count(p, '工具', 1);
  // Existing zero-result URLs still keep their tag. It is enabled so one click removes just the tag.
  const legacy = listPage('?platform=windows&tag=pdf');
  assert.deepEqual(legacy.shownLinks(), []);
  assert.equal(new URLSearchParams(legacy.location.search).get('tag'), 'pdf');
  count(legacy, 'pdf', 0, true);
  legacy.find('data-tag-chip', 'pdf').emit('click');
  assert.deepEqual(legacy.shownLinks(), ['win-pack.html']);
  assert.equal(new URLSearchParams(legacy.location.search).get('platform'), 'windows');
  count(legacy, 'pdf', 0);
  return;
}
if (data.result_jump) {
  const q = p.ids.q, jump = p.ids['jump-result'];
  assert.equal(jump.getAttribute('type'), 'button'); // never implicitly submit on IME/Enter
  assert.equal(jump.getAttribute('aria-describedby'), 'live');
  q.focus();
  assert.equal(jump.hidden, false);
  q.value = 'absent-' + 'xyz'.repeat(100);
  q.emit('input');
  assert.equal(p.shownLinks().length, 0);
  assert.equal(jump.hidden, true);
  q.value = '';
  q.emit('input');
  assert.equal(jump.hidden, false);
  assert.equal(p.document.activeElement, q); // updating results never takes focus from the editor
  return;
}
if (data.ime_search) {
  const prefix = '开放', full = '开放数据', draft = prefix + 'shu';
  const scope = 'template';
  const at = query => listPage('?' + new URLSearchParams({kind: scope, q: query}));
  const current = at(prefix), q = current.ids.q;
  const urlQuery = () => new URLSearchParams(current.location.search).get('q');
  const escape = attrs => current.document.emit('keydown', {key: 'Escape', ...attrs});
  const confirmed = at(full).shownLinks();
  q.focus();
  const initial = current.shownLinks(), live = current.ids.live.textContent;
  for (const oldFlags of [false, true]) {
    q.emit('compositionstart');
    q.value = draft;
    q.emit('input', {isComposing: !oldFlags});
    q.emit('change');
    // A second control updating results still must not read the unfinished search text.
    current.ids.kind.emit('change');
    assert.deepEqual(current.shownLinks(), initial);
    assert.equal(current.ids.live.textContent, live);
    assert.equal(urlQuery(), prefix);
    // Returning false also suppresses type=search's native whole-field Escape clear.
    assert.equal(escape({isComposing: !oldFlags}), false);
    assert.equal(q.value, draft);
    q.value = prefix; // the input method cancels just the unfinished candidate
    q.emit('compositionend');
    assert.equal(urlQuery(), prefix);
  }
  // Some engines deliver the boundary keystroke with only the legacy IME marker.
  assert.equal(escape({keyCode: 229}), false);
  assert.equal(q.value, prefix);
  q.emit('compositionstart');
  q.value = full;
  q.emit('input', {isComposing: true});
  assert.equal(urlQuery(), prefix);
  q.emit('compositionend'); // no final input event required
  assert.deepEqual(current.shownLinks(), confirmed);
  assert.equal(urlQuery(), full);
  q.emit('input', {isComposing: false}); // also works if a final input follows the end
  assert.deepEqual(listPage(current.location.search).shownLinks(), confirmed);
  escape({});
  assert.equal(q.value, '');
  assert.equal(urlQuery(), null);
  assert.deepEqual(current.shownLinks(), at('').shownLinks());
  return;
}
if (data.scoped_categories) {
  const group = {plugin: '插件类别', template: '模板类别', component: '组件类别', all: '跨分支类别'};
  for (const [label, branches] of Object.entries(data.scoped_categories)) {
    const all = Object.values(branches).flat().sort();
    // Old unscoped URLs matched the union before scoped controls existed.
    const legacy = listPage('?' + new URLSearchParams({cat: label}));
    assert.deepEqual(legacy.shownLinks(), all);
    assert.equal(legacy.ids.kind.value, 'all');
    const choices = Object.entries(branches);
    if (choices.length > 1) choices.push(['all', all]);
    for (const [kind, links] of choices) {
      // Choose by the visible group and label, not the implementation's option value.
      const index = data.category_options.findIndex(o => o.group === group[kind] && o.label === label);
      assert.notEqual(index, -1, group[kind] + ' / ' + label);
      p.ids.cat.selectedIndex = index;
      p.ids.cat.emit('change');
      const params = new URLSearchParams(p.location.search);
      assert.deepEqual(p.shownLinks(), [...links].sort(), group[kind] + ' / ' + label);
      assert.equal(p.ids.live.textContent, '显示 ' + links.length + ' / ' + data.cards.length);
      assert.equal(p.ids.kind.value, kind);
      assert.equal(p.find('data-kind-tab', kind).getAttribute('aria-selected'), 'true');
      assert.equal(params.get('cat'), label);
      assert.equal(params.get('kind'), kind === 'all' ? null : kind);
      const reopened = listPage(p.location.search);
      assert.deepEqual(reopened.shownLinks(), p.shownLinks());
      assert.equal(reopened.ids.cat.selectedIndex, index);
      if (choices.length > 1 && kind !== 'all') {
        reopened.find('data-kind-tab', 'all').emit('click');
        assert.deepEqual(reopened.shownLinks(), all);
        assert.equal(data.category_options[reopened.ids.cat.selectedIndex].group, group.all);
      }
    }
  }
  const oneBranch = Object.entries(data.scoped_categories).find(([, branches]) => Object.keys(branches).length === 1);
  if (oneBranch) {
    const [label, branches] = oneBranch, kind = Object.keys(branches)[0];
    const other = ['plugin', 'template', 'component'].find(k => k !== kind);
    const scoped = (scope) => listPage('?' + new URLSearchParams({kind: scope, cat: label}));
    assert.deepEqual(scoped(other).shownLinks(), []); // don't widen an explicit old intersection
    const page = scoped(kind);
    page.ids.kind.value = other;
    page.ids.kind.emit('change'); // an intentional scope switch clears an unavailable category
    assert.equal(page.ids.cat.selectedIndex, 0);
    assert.equal(new URLSearchParams(page.location.search).get('cat'), null);
  }
  p.ids['reset-filters'].emit('click');
  assert.equal(p.ids.cat.selectedIndex, 0);
  assert.equal(p.location.search, '');
  assert.equal(p.shown().length, data.cards.length);
  return;
}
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

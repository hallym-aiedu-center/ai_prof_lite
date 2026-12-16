/* Exercise the real list controller and Canvas refresh UI without network calls. */
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const nodes = new Map();
const camel = name => name.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
class Element {
    constructor(tag = 'div', id = '') {
        this.tagName = tag.toUpperCase(); this.id = id; this.dataset = {}; this.children = [];
        this.events = {}; this.attributes = {}; this.hidden = false; this.value = ''; this.textContent = '';
        const classes = new Set();
        this.classList = {toggle(name, on) { on ? classes.add(name) : classes.delete(name); }, contains: name => classes.has(name), add: name => classes.add(name), remove: name => classes.delete(name)};
        if (id) nodes.set(id, this);
    }
    append(...children) { children.forEach(child => {
        if (child.parent) child.parent.children = child.parent.children.filter(node => node !== child);
        child.parent = this; this.children.push(child);
    }); }
    replaceChildren(...children) { this.children.forEach(child => { child.parent = null; }); this.children = []; this.append(...children); }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    emit(name) { (this.events[name] || []).forEach(fn => fn({target: this, preventDefault() {}})); }
    setAttribute(name, value) { this.attributes[name] = String(value); }
    getAttribute(name) { return this.attributes[name]; }
    focus() { document.activeElement = this; }
    scrollIntoView() {}
    querySelectorAll(selector) {
        const key = camel(selector.slice(6, -1));
        const result = [];
        const visit = node => node.children.forEach(child => { if (key in child.dataset) result.push(child); visit(child); });
        visit(this); return result;
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
const document = {activeElement: null, getElementById: id => nodes.get(id), createElement: tag => new Element(tag)};
const context = vm.createContext({document});
vm.runInContext(fs.readFileSync('static/management-list.js', 'utf8'), context);
const {selectPage, kst} = context.ManagementLists;
assert.equal(kst('2026-10-13 07:30:25'), '2026-10-13 16:30:25');
assert.equal(kst('2026-10-13T07:30:25Z'), '2026-10-13 16:30:25');
assert.equal(kst('2026-10-13T16:30:25+09:00'), '2026-10-13 16:30:25');
assert.equal(kst(''), '—'); assert.equal(kst('not-a-date'), '—');
const records = Array.from({length: 24}, (_, i) => ({id: i, title: 'Video ' + i, status: i % 2 ? 'ai' : 'upload', created_at: '2026-10-13 07:30:25'}));
let result = selectPage([...records, records[0]], {page: 99});
assert.equal(result.all.length, 24); assert.equal(result.page, 3); assert.equal(result.visible.length, 4);
result = selectPage(records, {query: 'VIDEO 1', filter: 'ai', page: 9});
assert.equal(result.filtered.length, 6); assert.equal(result.page, 1);
assert.deepEqual(Array.from(result.visible, record => record.id), [1, 11, 13, 15, 17, 19]);
assert.equal(selectPage(records.slice(0, 2), {page: 3}).page, 1);

const root = new Element('div', 'lti-settings');
const container = new Element('div', 'lti-connection-list'); root.append(container);
const prefix = 'lti-connection';
for (const suffix of ['manager', 'search', 'filter', 'clear', 'previous', 'next', 'empty', 'no-results', 'results', 'pagination', 'page-label', 'pages']) new Element('div', prefix + '-' + suffix);
nodes.get(prefix + '-manager').dataset.listI18n = JSON.stringify({results: '{count} results', page_of: '{page}/{pages}', page: 'Page {page}'});
new Element('strong', 'lti-summary-courses');
const cards = Array.from({length: 12}, (_, i) => {
    const card = new Element('article');
    card.dataset = {connectionPlatform: 'canvas', connectionId: String(i), connectionSearch: 'Campus ' + i + ' client-' + i, connectionUpdated: `2026-10-${String(i + 1).padStart(2, '0')} 07:30:25`};
    const status = new Element('span'); status.dataset = {canvasSyncStatus: String(i), connected: String(i % 2 === 0)}; status.hidden = true;
    const count = new Element('span'); count.dataset.connectionCourseCount = '';
    const course = new Element('li'); course.dataset.ltiCourseId = String(i);
    const input = new Element('input'); input.value = 'unsaved LTI configuration';
    const time = new Element('time'); time.dataset.managementKst = ''; time.setAttribute('datetime', '2026-10-13T16:30:25+09:00');
    card.append(status, count, course, input, time); container.append(card);
    return card;
});
vm.runInContext(fs.readFileSync('static/lti-management.js', 'utf8'), context);
const visible = () => container.children.filter(card => !card.hidden);
assert.equal(visible().length, 10);
assert.equal(visible()[0], cards[11]); // Updated order, independent of backend ID order.
assert.equal(nodes.has('lti-summary-connected'), false);
assert.equal(nodes.get('lti-summary-courses').textContent, '12');
assert.equal(cards[0].children[4].textContent, '2026-10-13 16:30:25');
nodes.get(prefix + '-next').emit('click'); assert.equal(visible().length, 2);
assert.equal(visible()[0], cards[1]);
const draft = cards[0].children[3]; draft.value = 'new unsaved value';
nodes.get(prefix + '-filter').value = 'canvas'; nodes.get(prefix + '-filter').emit('change');
assert.equal(visible().length, 10); assert.equal(nodes.get(prefix + '-page-label').textContent, '1/2');
nodes.get(prefix + '-search').value = 'client-0'; nodes.get(prefix + '-search').emit('input');
assert.equal(visible().length, 1); assert.equal(visible()[0], cards[0]);
cards[0].children[0].dataset.connected = 'false'; root.emit('canvas:refreshed');
assert.equal(visible().length, 1, 'API state must not affect the LMS filter');
assert.equal(cards[0].children[0].textContent, '');
assert.equal(cards[0].children[0].hidden, true);
const addedCourse = new Element('li'); addedCourse.dataset.ltiCourseId = 'added-course'; cards[0].append(addedCourse);
root.emit('canvas:refreshed');
assert.equal(cards[0].children[1].textContent, '2');
assert.equal(nodes.get('lti-summary-courses').textContent, '13');
nodes.get(prefix + '-search').value = 'no matching campus'; nodes.get(prefix + '-search').emit('input');
assert.equal(visible().length, 0); assert.equal(nodes.get(prefix + '-no-results').hidden, false);
nodes.get(prefix + '-clear').emit('click'); assert.equal(visible().length, 10);
assert.equal(draft.value, 'new unsaved value'); assert.equal(draft.parent, cards[0]);
// LMS filtering must survive polling without API badges or an API summary.
cards[1].dataset.connectionPlatform = 'moodle';
cards[3].dataset.connectionPlatform = 'blackboard';
root.emit('canvas:refreshed');
assert.ok(cards.every(card => card.querySelector('[data-connection-badge]') === null));
for (const platform of ['moodle', 'blackboard']) {
    nodes.get(prefix + '-filter').value = platform; nodes.get(prefix + '-filter').emit('change');
    assert.equal(visible().length, 1);
    assert.equal(visible()[0].dataset.connectionPlatform, platform);
    root.emit('canvas:refreshed');
    assert.equal(visible().length, 1);
}
nodes.get(prefix + '-filter').value = 'canvas'; nodes.get(prefix + '-filter').emit('change');
assert.equal(visible().length, 10);
assert.ok(visible().every(card => card.dataset.connectionPlatform === 'canvas'));
nodes.get(prefix + '-clear').emit('click');

// List/create navigation operates on the same mounted form, including a draft.
const summary = new Element('section'); summary.dataset.connectionsSummary = ''; root.append(summary);
for (const name of ['connections', 'editor']) {
    const tab = new Element('button'); tab.dataset.ltiTab = name; root.append(tab);
    const panel = new Element('section', name === 'editor' ? 'lti-edit-form' : 'lti-panel-connections');
    panel.dataset.ltiPanel = name; root.append(panel);
}
const create = new Element('a'); create.href = 'https://studio.example.test/settings/lti#lti-edit-form';
create.dataset.ltiCreate = ''; root.append(create);
const input = new Element('input', 'display_name'); input.value = 'My draft connection';
nodes.get('lti-edit-form').append(input);
const drawer = new Element('dialog', 'lti-guide-drawer');
const close = new Element('button'); close.dataset.ltiGuideClose = ''; drawer.append(close);
root.append(drawer, new Element('button', 'lti-guide-trigger'));
document.body = new Element('body');
context.URL = URL;
const location = {href: 'https://studio.example.test/settings/lti', pathname: '/settings/lti', search: '', hash: ''};
context.window = {location, history: {pushState(_state, _title, hash) { location.hash = hash; }}, addEventListener() {}};
vm.runInContext(fs.readFileSync('static/lti-settings-tabs.js', 'utf8'), context);
create.emit('click');
assert.equal(nodes.get('lti-edit-form').hidden, false); assert.equal(summary.hidden, true);
assert.equal(document.activeElement, input); assert.equal(input.value, 'My draft connection');
root.querySelectorAll('[data-lti-tab]').find(tab => tab.dataset.ltiTab === 'connections').emit('click');
assert.equal(nodes.get('lti-edit-form').hidden, true); assert.equal(summary.hidden, false);
assert.equal(input.value, 'My draft connection');
console.log('Management checks passed: search/filter/paging, identity deduplication, UTC/KST, preserved forms and Canvas sync refresh.');

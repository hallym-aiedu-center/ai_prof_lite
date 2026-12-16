const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function setup(initial = 'artifacts', hash = '') {
    const nodes = new Map(), events = {};
    let focused;
    class Element {
        constructor(id, dataset) {
            this.id = id; this.dataset = dataset; this.attrs = {}; this.events = {};
            this.classes = new Set(); this.classList = {toggle: (name, on) => on ? this.classes.add(name) : this.classes.delete(name)};
            nodes.set(id, this);
        }
        getAttribute(name) { return this.attrs[name]; }
        setAttribute(name, value) { this.attrs[name] = value; }
        addEventListener(name, callback) { this.events[name] = callback; }
        click() { this.events.click(); }
        focus() { focused = this; }
        closest() { return this.dataset.lecturePanel ? this : this.parent?.closest(); }
        key(key) {
            let prevented = false;
            this.events.keydown({key, preventDefault() { prevented = true; }});
            return prevented;
        }
    }
    const names = ['artifacts', 'sources', 'slides'];
    const ids = ['artifactSection', 'lecture-web-sources', 'lecture-slide-section'];
    const panels = names.map((name, index) => new Element(ids[index], {lecturePanel: name}));
    const tabs = names.map((name, index) => {
        const tab = new Element(`lecture-tab-${name}`, {lectureTab: name});
        tab.attrs['aria-controls'] = ids[index]; return tab;
    });
    const edit = new Element('slide-1-title', {});
    edit.parent = panels[2]; edit.value = 'Unsaved slide title';
    const root = new Element('lecture-detail', {initialTab: initial});
    root.querySelectorAll = selector => selector === '[data-lecture-tab]' ? tabs : panels;
    root.contains = node => panels.includes(node);
    const window = {location: {hash}, history: {replaceState(_state, _title, value) { window.location.hash = value; }},
        addEventListener(name, callback) { events[name] = callback; }};
    vm.runInNewContext(fs.readFileSync('static/lecture-detail-tabs.js', 'utf8'), {
        document: {getElementById: id => nodes.get(id)}, window,
    });
    const active = name => {
        assert.deepEqual(panels.filter(panel => !panel.hidden).map(panel => panel.dataset.lecturePanel), [name]);
        for (const tab of tabs) {
            const selected = tab.dataset.lectureTab === name;
            assert.equal(tab.attrs['aria-selected'], String(selected));
            assert.equal(tab.tabIndex, selected ? 0 : -1);
            assert.equal(tab.classes.has('is-active'), selected);
        }
    };
    return {tabs, panels, edit, window, active, focused: () => focused, hash(value) {window.location.hash = value; events.hashchange();}};
}

const page = setup();
page.active('artifacts');
page.tabs[1].click(); page.active('sources');
assert.equal(page.window.location.hash, '#lecture-web-sources');
page.tabs[2].click(); page.active('slides');
page.tabs[0].click(); page.tabs[2].click();
assert.equal(page.edit.value, 'Unsaved slide title');
assert.equal(page.tabs[2].key('ArrowRight'), true); page.active('artifacts');
assert.equal(page.focused(), page.tabs[0]);
page.tabs[0].key('ArrowLeft'); page.active('slides');
page.tabs[2].key('Home'); page.active('artifacts');
page.tabs[0].key('End'); page.active('slides');
assert.equal(page.tabs[2].key('Tab'), false);
page.hash('#lecture-web-sources'); page.active('sources');
page.hash('#slide-1-title'); page.active('slides');
page.hash('#unrelated'); page.active('artifacts');
setup('slides').active('slides');
setup('artifacts', '#lecture-slide-section').active('slides');
setup('slides', '#artifactSection').active('artifacts');
console.log('Lecture detail tabs passed: clicks, keyboard, deep links, reload selection, and unsaved edits.');

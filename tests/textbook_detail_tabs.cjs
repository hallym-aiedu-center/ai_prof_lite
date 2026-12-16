const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');

function setup(initialStatus = 'running', initialHash = '') {
    const nodes = new Map(), timers = new Map(), windowEvents = {}, requests = [];
    let sequence = 0, data = {status: initialStatus, version: 1}, tabs, panels;
    class Element {
        constructor(id, dataset = {}) {
            this.id = id; this.dataset = dataset; this.attrs = {}; this.events = {}; this.hidden = false;
            const classes = new Set(); this.classList = {toggle: (name, on) => on ? classes.add(name) : classes.delete(name)};
            if (id) nodes.set(id, this);
        }
        setAttribute(name, value) { this.attrs[name] = value; }
        getAttribute(name) { return this.attrs[name]; }
        addEventListener(name, callback) { (this.events[name] ||= []).push(callback); }
        emit(name, event) { return Promise.all((this.events[name] || []).map(callback => callback(event))); }
        closest(selector) {
            if (selector === '[data-job-tab]' && this.dataset.jobTab) return this;
            if (selector === '[data-job-panel]' && this.dataset.jobPanel) return this;
            return this.parent?.closest(selector);
        }
        focus() { document.activeElement = this; }
        click() { return region.emit('click', {target: this}); }
        querySelectorAll(selector) {
            if (selector === '[data-job-tab]') return tabs;
            if (selector === '[data-job-panel]') return panels;
            return [];
        }
        querySelector(selector) { return selector === '.tb-job-tabs' ? nodes.get('tb-job-tabs') : null; }
        contains(node) { return tabs.includes(node) || panels.includes(node); }
        set innerHTML(_html) { mount(); }
    }
    const app = new Element('app', {page: 'job', jobId: 'b'.repeat(32), jobStatus: initialStatus});
    const region = new Element('tb-job-region');
    new Element('tb-feedback'); new Element('tb-poll-error');
    function mount() {
        const names = ['files', 'settings', 'log'], ids = ['tb-files', 'tb-job-settings', 'tb-job-log'];
        new Element('tb-job-tabs', {initialTab: data.status === 'failed' ? 'log' : 'files'});
        panels = names.map((name, index) => new Element(ids[index], {jobPanel: name}));
        tabs = names.map((name, index) => {
            const tab = new Element('tb-job-tab-' + name, {jobTab: name});
            tab.attrs['aria-controls'] = ids[index]; return tab;
        });
    }
    mount();
    const document = {hidden: false, activeElement: null, querySelector: () => app,
        querySelectorAll: () => [], getElementById: id => nodes.get(id), addEventListener() {}};
    const location = {hash: initialHash};
    const history = {replaceState(_state, _title, hash) {location.hash = hash;}};
    const window = {matchMedia: () => ({matches: true}), addEventListener(name, fn) {windowEvents[name] = fn;}};
    vm.runInNewContext(fs.readFileSync('static/textbooks.js', 'utf8'), {
        document, window, location, history, Intl, AbortController,
        setTimeout(fn, delay) {timers.set(++sequence, {fn, delay}); return sequence;},
        clearTimeout(id) {timers.delete(id);},
        DOMParser: class {parseFromString() {return {getElementById: () => null};}},
        fetch: async url => {
            requests.push(url);
            return {ok: true, redirected: false, headers: {get: () => 'application/json'},
                json: async () => data, text: async () => '<updated job fragment>'};
        },
    });
    function active(name) {
        assert.deepEqual(panels.filter(panel => !panel.hidden).map(panel => panel.dataset.jobPanel), [name]);
        for (const tab of tabs) {
            const selected = tab.dataset.jobTab === name;
            assert.equal(tab.attrs['aria-selected'], String(selected));
            assert.equal(tab.tabIndex, selected ? 0 : -1);
        }
    }
    return {active, requests, app, tabs: () => tabs, focused: () => document.activeElement,
        click: index => tabs[index].click(),
        async key(index, key) {let prevented = false; await region.emit('keydown', {target: tabs[index], key, preventDefault() {prevented = true;}}); return prevented;},
        hash(hash) {location.hash = hash; windowEvents.hashchange();},
        async poll(status = data.status) {
            const entry = [...timers].find(([, timer]) => timer.delay === 4000);
            assert.ok(entry, 'A running job must schedule a poll');
            timers.delete(entry[0]); data = {status, version: data.version + 1}; await entry[1].fn();
        },
        scheduled: () => [...timers.values()].some(timer => timer.delay === 4000)};
}

(async () => {
    const page = setup(); page.active('files');
    await page.click(1); page.active('settings'); page.tabs()[1].focus();
    const oldTab = page.tabs()[1];
    await page.poll(); page.active('settings');
    assert.notEqual(page.tabs()[1], oldTab);
    assert.equal(page.focused(), page.tabs()[1]);
    await page.click(2); page.active('log');
    await page.poll('completed'); page.active('log');
    assert.equal(page.app.dataset.jobStatus, 'completed'); assert.equal(page.scheduled(), false);
    await page.key(2, 'ArrowRight'); page.active('files');
    await page.key(0, 'ArrowLeft'); page.active('log');
    await page.key(2, 'Home'); page.active('files');
    await page.key(0, 'End'); page.active('log');
    assert.equal(await page.key(2, 'Tab'), false);
    page.hash('#tb-files'); page.active('files');
    assert.ok(page.requests.some(url => url.startsWith('/textbooks/api/jobs/')));
    const failed = setup(); await failed.click(1); await failed.poll('failed'); failed.active('settings');
    setup('failed').active('log'); setup('completed', '#tb-job-settings').active('settings');
    console.log('Textbook detail tabs passed: keyboard, links, focus, fragment replacement, completion/failure, and retained selection.');
})().catch(error => {console.error(error); process.exitCode = 1;});

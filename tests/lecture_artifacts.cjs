const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const handlers = {};
const dialogEvents = {};
const title = {textContent: ''};
const message = {textContent: ''};
const dialog = {
    open: false,
    dataset: {
        pendingTitle: 'Pending', pendingMessage: 'Please wait',
        unavailableTitle: 'Missing', unavailableMessage: 'File unavailable',
        errorTitle: 'Error', errorMessage: 'Try again',
    },
    querySelector: (selector) => selector.endsWith('title') ? title : message,
    showModal() { this.open = true; },
    addEventListener(name, fn) { dialogEvents[name] = fn; },
};
const root = {
    dataset: {statusUrl: '/lectures/3/status'},
    querySelector: () => dialog,
    contains: () => true,
    addEventListener(name, fn) { handlers[name] = fn; },
};
const destinations = [];
const link = {
    href: '/lectures/3/download/pptx', dataset: {artifactKind: 'pptx'},
    setAttribute() { this.busy = true; },
    removeAttribute() { this.busy = false; },
    focus() { this.focused = true; },
};
let resolveFetch;
let rejectFetch;
let fetchCount = 0;
const context = {
    document: {getElementById: () => root},
    window: {location: {assign: (url) => destinations.push(url)}},
    fetch: () => {
        fetchCount++;
        return new Promise((resolve, reject) => {
            resolveFetch = resolve; rejectFetch = reject;
        });
    },
};
vm.runInNewContext(fs.readFileSync('static/lecture-artifacts.js', 'utf8'), context);
function click() {
    const evt = {target: {closest: () => link}, prevented: false,
        preventDefault() { this.prevented = true; }};
    const done = handlers.click(evt);
    assert.equal(evt.prevented, true, 'navigation must be prevented synchronously');
    return done;
}
function reply(data) {
    resolveFetch({ok: true, json: async () => data});
}
function close() {
    dialog.open = false;
    dialogEvents.close();
}
(async () => {
    let done = click();
    assert.equal(destinations.length, 0);
    assert.equal(link.busy, true);
    await click();
    assert.equal(fetchCount, 1, 'duplicate click must not create another request');
    reply({artifacts: {pptx: false}});
    await done;
    assert.equal(dialog.open, true);
    assert.equal(title.textContent, 'Pending');
    assert.equal(destinations.length, 0);
    assert.equal(link.busy, false);
    close();
    assert.equal(link.focused, true);

    done = click();
    reply({artifacts: {pptx: false}, completed: true});
    await done;
    assert.equal(title.textContent, 'Missing');
    close();

    done = click();
    rejectFetch(new Error('offline'));
    await done;
    assert.equal(title.textContent, 'Error');
    close();

    done = click();
    reply({artifacts: {pptx: true}});
    await done;
    assert.deepEqual(destinations, [link.href]);
    assert.equal(dialog.open, false);
    console.log('Artifact event regression tests passed');
})().catch((error) => { console.error(error); process.exitCode = 1; });

const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
class Element {
    constructor(dataset = {}) {
        this.dataset = dataset; this.events = {}; this.attrs = {}; this.value = ''; this.hidden = false; this.children = [];
        const classes = new Set();
        this.classList = {toggle(name, on) { on ? classes.add(name) : classes.delete(name); }};
    }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    emit(name, extra = {}) { const event = {preventDefault() { this.prevented = true; }, ...extra}; (this.events[name] || []).forEach(fn => fn(event)); return event; }
    setAttribute(name, value) { this.attrs[name] = String(value); }
    click() { this.emit('click'); }
    focus() { document.activeElement = this; }
    replaceChildren(...children) { this.children = children; }
}
const tabs = ['profile', 'usage', 'connections', 'withdrawal'].map(accountTab => new Element({accountTab}));
const panels = ['profile', 'usage', 'connections', 'withdrawal'].map(accountPanel => new Element({accountPanel}));
const profile = new Element(), secret = new Element(); profile.value = 'Unsaved name'; secret.value = 'Unsaved API key';
const password = new Element(); password.value = 'Unsaved withdrawal password';
const root = new Element({initialTab: 'profile'});
panels[0].children = [profile]; panels[2].children = [secret]; panels[3].children = [password]; root.children = [...tabs, ...panels];
root.querySelectorAll = selector => selector === '[data-account-tab]' ? tabs : selector === '[data-account-panel]' ? panels : [];
const document = {activeElement: null, getElementById: () => root};
const callbacks = {}, location = {href: 'https://app.example.test/settings/profile?saved=1'};
const history = {pushState(_s, _t, url) { location.href = new URL(url, location.href).href; }, replaceState(_s, _t, url) { location.href = new URL(url, location.href).href; }};
const blockedStorage = new Proxy({}, {get() { throw Error('Settings must not touch browser storage'); }});
const window = {location, history, localStorage: blockedStorage, sessionStorage: blockedStorage,
    addEventListener(name, fn) { callbacks[name] = fn; }};
vm.runInNewContext(fs.readFileSync('static/account-settings.js', 'utf8'), {document, window, URL,
    localStorage: blockedStorage, sessionStorage: blockedStorage});
assert.equal(panels[0].hidden, false); assert.equal(panels[1].hidden, true);
tabs[2].click(); assert.equal(panels[2].hidden, false);
assert.equal(new URL(location.href).searchParams.get('tab'), 'connections');
assert.equal(new URL(location.href).searchParams.has('saved'), false);
assert.equal(profile.value, 'Unsaved name'); assert.equal(secret.value, 'Unsaved API key');
assert.equal(panels[0].children[0], profile); assert.equal(panels[2].children[0], secret);
tabs[2].emit('keydown', {key:'ArrowLeft'}); assert.equal(document.activeElement, tabs[1]);
assert.equal(panels[1].hidden, false); assert.equal(tabs[1].attrs['aria-selected'], 'true');
tabs[1].emit('keydown', {key:'Home'}); assert.equal(panels[0].hidden, false);
tabs[1].click(); assert.equal(panels[1].hidden, false);
location.href = 'https://app.example.test/settings/profile?tab=connections'; callbacks.popstate();
assert.equal(panels[2].hidden, false);
const current = location.href; const modified = tabs[0].emit('click', {ctrlKey: true});
assert.equal(location.href, current); assert.equal(modified.prevented, undefined);
assert.equal(profile.value, 'Unsaved name'); assert.equal(secret.value, 'Unsaved API key');
tabs[2].emit('keydown', {key:'ArrowRight'});
assert.equal(document.activeElement, tabs[3]); assert.equal(panels[3].hidden, false);
assert.equal(new URL(location.href).searchParams.get('tab'), 'withdrawal');
assert.equal(panels[3].children[0], password); assert.equal(password.value, 'Unsaved withdrawal password');
tabs[3].emit('keydown', {key:'ArrowRight'}); assert.equal(panels[0].hidden, false);
tabs[0].emit('keydown', {key:'End'}); assert.equal(panels[3].hidden, false);
location.href = 'https://app.example.test/settings/profile?tab=withdrawal&delete_failed=1'; callbacks.popstate();
assert.equal(panels[3].hidden, false);
console.log('Account tabs passed: keyboard/history/navigation and preserved drafts with no storage.');

// The textbook key modal must accept the consolidated redirect while rejecting login/cross-origin pages.
const textbookSource = fs.readFileSync('static/textbooks.js', 'utf8');
const helperStart = textbookSource.indexOf('function credentialsSettingsUrl(response)');
const helperEnd = textbookSource.indexOf('async function legacyConnection()', helperStart);
const compatibility = vm.createContext({URL, window:{location:new URL('https://app.example.test/textbooks?view=create')}, msg:key=>key});
vm.runInContext(textbookSource.slice(helperStart, helperEnd), compatibility);
for(const path of ['/settings/credentials', '/settings/profile?tab=connections', '/settings/profile?tab=connections&saved=openai']){
    assert.equal(compatibility.credentialsSettingsUrl({ok:true,url:'https://app.example.test'+path}).pathname, path.split('?')[0]);
}
for(const url of ['https://app.example.test/login', 'https://app.example.test/settings/profile?tab=usage', 'https://other.example.test/settings/credentials']){
    assert.throws(()=>compatibility.credentialsSettingsUrl({ok:true,url}), /key_check_error/);
}
assert.throws(()=>compatibility.credentialsSettingsUrl({ok:false,url:'https://app.example.test/settings/credentials'}), /key_check_error/);
console.log('Textbook credential fallback accepts the new account tab and rejects unrelated redirects.');

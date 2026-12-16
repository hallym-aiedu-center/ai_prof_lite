/* Exercise actual form actions, validation and undo without an LMS connection. */
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const source = fs.readFileSync('static/lti-address-presets.js', 'utf8');
class Element {
    constructor(value = '') { this.value = value; this.events = {}; this.attributes = {}; this.dataset = {}; this.hidden = false; this.textContent = ''; }
    addEventListener(type, listener) { (this.events[type] ||= []).push(listener); }
    emit(type, properties = {}) {
        const event = {prevented: false, preventDefault() { this.prevented = true; }, ...properties};
        (this.events[type] || []).forEach(listener => listener(event));
        return event;
    }
    dispatchEvent(event) { this.emit(event.type); }
    setAttribute(name, value) { this.attributes[name] = String(value); }
    removeAttribute(name) { delete this.attributes[name]; }
    focus() { this.focused = true; }
}
function setup(overrides = {}) {
    const initial = {
        issuer: 'https://canvas.instructure.com', auth_url: 'https://sso.canvaslms.com/api/lti/authorize_redirect',
        jwks_url: 'https://sso.canvaslms.com/api/lti/security/jwks', ags_token_url: 'https://old.example.edu/login/oauth2/token',
        allowed_frame_ancestors: 'https://old.example.edu https://second.example.edu',
        launch_url: 'https://studio.example.edu/lti/launch', client_id: '123', deployment_ids: 'one,two',
        display_name: 'Existing campus', csrf_token: 'csrf-secret', oauth_client_secret: 'unsaved secret', ...overrides,
    };
    const fields = Object.fromEntries(Object.entries(initial).map(([name, value]) => [name, new Element(value)]));
    const root = new Element(), site = new Element('canvas.example.edu'), apply = new Element(), undo = new Element(), status = new Element(), error = new Element(), note = new Element();
    const environment = new Element('production'), canvasOptions = new Element(), moodleNote = new Element(), blackboardNote = new Element();
    undo.hidden = true;
    root.dataset.presetI18n = JSON.stringify({invalid_url: 'invalid', client_required: 'client required', applied: 'applied', undone: 'undone'});
    const buttons = ['canvas', 'moodle', 'blackboard'].map(name => {
        const button = new Element(); button.dataset.ltiLms = name; return button;
    });
    const nodes = {'#lti-lms-site-url': site, '[data-lti-preset-apply]': apply, '[data-lti-preset-undo]': undo, '[data-lti-preset-status]': status, '#lti-preset-error': error, '[data-lti-self-hosted-note]': note};
    Object.assign(nodes, {'#lti-canvas-environment': environment, '[data-lti-canvas-options]': canvasOptions, '[data-lti-moodle-note]': moodleNote, '[data-lti-blackboard-note]': blackboardNote});
    root.querySelector = selector => nodes[selector];
    root.querySelectorAll = () => buttons;
    root.closest = () => ({elements: {namedItem: name => fields[name]}, submit() { throw new Error('Must not save'); }});
    vm.runInNewContext(source, {document: {querySelector: () => root}, URL, Event});
    return {fields, initial, site, apply, undo, status, error, note, buttons, environment, canvasOptions, moodleNote, blackboardNote,
        select(name) { buttons.find(button => button.dataset.ltiLms === name).emit('click'); },
        selectEnvironment(name) { environment.value = name; environment.emit('change'); }};
}
const snapshot = fields => Object.fromEntries(Object.entries(fields).map(([name, field]) => [name, field.value]));
const protectedNames = ['launch_url', 'client_id', 'deployment_ids', 'display_name', 'csrf_token', 'oauth_client_secret'];
const payloadNames = ['issuer', 'auth_url', 'jwks_url', 'ags_token_url', 'allowed_frame_ancestors', 'launch_url', 'client_id', 'deployment_ids', 'display_name'];
const payloads = [];
const recordPayload = ui => payloads.push(Object.fromEntries(payloadNames.map(name => [name, ui.fields[name].value])));
const endpoints = {
    production: ['https://canvas.instructure.com', 'https://sso.canvaslms.com'],
    beta: ['https://canvas.beta.instructure.com', 'https://sso.beta.canvaslms.com'],
    test: ['https://canvas.test.instructure.com', 'https://sso.test.canvaslms.com'],
    'self-hosted': ['https://canvas.example.edu', 'https://canvas.example.edu'],
};
for (const [preset, [issuer, sso]] of Object.entries(endpoints)) {
    const ui = setup();
    assert.deepEqual(snapshot(ui.fields), ui.initial, 'initial rendering must not mutate fields');
    ui.selectEnvironment(preset);
    assert.deepEqual(snapshot(ui.fields), ui.initial, 'selection must not apply or save');
    ui.apply.emit('click');
    assert.equal(ui.fields.issuer.value, issuer);
    assert.equal(ui.fields.auth_url.value, sso + '/api/lti/authorize_redirect');
    assert.equal(ui.fields.jwks_url.value, sso + '/api/lti/security/jwks');
    assert.equal(ui.fields.ags_token_url.value, 'https://canvas.example.edu/login/oauth2/token');
    assert.equal(ui.fields.allowed_frame_ancestors.value, 'https://canvas.example.edu');
    assert.equal(ui.site.value, 'https://canvas.example.edu');
    protectedNames.forEach(name => assert.equal(ui.fields[name].value, ui.initial[name]));
    assert.equal(ui.buttons.filter(button => button.attributes['aria-pressed'] === 'true').length, 1);
    assert.equal(ui.note.hidden, preset !== 'self-hosted');
    assert.equal(ui.undo.hidden, false);
    recordPayload(ui);
    ui.undo.emit('click');
    assert.deepEqual(snapshot(ui.fields), ui.initial, 'undo must restore all previous addresses and origins');
    assert.equal(ui.status.textContent, 'undone');
    assert.equal(ui.undo.hidden, true);
}
for (const invalid of ['', 'http://canvas.example.edu', 'https://', 'https://user:pass@canvas.example.edu', 'https://canvas.example.edu/courses/1', 'https://canvas.example.edu?x=1', 'https://canvas.example.edu#fragment', 'javascript:alert(1)', 'canvas. example.edu']) {
    const ui = setup(); ui.site.value = invalid; ui.apply.emit('click');
    assert.deepEqual(snapshot(ui.fields), ui.initial, 'invalid site URL must not partially update fields');
    assert.equal(ui.error.hidden, false);
    assert.equal(ui.site.attributes['aria-invalid'], 'true');
    assert.equal(ui.site.focused, true);
    ui.site.emit('input');
    assert.equal(ui.error.hidden, true);
    assert.equal(ui.site.attributes['aria-invalid'], undefined);
}
{
    const ui = setup();
    ui.apply.emit('click');
    ui.fields.auth_url.value = 'https://custom.example.edu/authorize';
    ui.undo.emit('click');
    assert.equal(ui.fields.auth_url.value, 'https://custom.example.edu/authorize', 'undo must preserve subsequent manual corrections');
    assert.equal(ui.fields.allowed_frame_ancestors.value, ui.initial.allowed_frame_ancestors);
    const event = ui.site.emit('keydown', {key: 'Enter'});
    assert.equal(event.prevented, true, 'Enter in the helper must not submit the registration');
    assert.equal(ui.status.textContent, 'applied');
    ui.site.value = 'https://other.example.edu';
    ui.site.emit('keydown', {key: 'Enter', isComposing: true});
    assert.equal(ui.fields.allowed_frame_ancestors.value, 'https://canvas.example.edu');
}
for (const [issuer, auth_url, preset] of [
    ['https://canvas.beta.instructure.com', 'https://sso.beta.canvaslms.com/api/lti/authorize_redirect', 'beta'],
    ['https://canvas.instructure.com', 'https://canvas.instructure.com/api/lti/authorize_redirect', 'production'],
    ['https://private-campus.example.edu', 'https://private-campus.example.edu/api/lti/authorize_redirect', 'self-hosted'],
]) {
    const ui = setup({issuer, auth_url});
    assert.equal(ui.buttons.find(button => button.attributes['aria-pressed'] === 'true').dataset.ltiLms, 'canvas');
    assert.equal(ui.environment.value, preset);
    assert.deepEqual(snapshot(ui.fields), ui.initial);
}
for (const site of ['https://moodle.example.edu', 'https://moodle.example.edu/moodle/']) {
    const ui = setup(); ui.select('moodle'); ui.site.value = site; ui.apply.emit('click');
    const base = site.replace(/\/$/, '');
    assert.equal(ui.fields.issuer.value, base);
    assert.equal(ui.fields.auth_url.value, base + '/mod/lti/auth.php');
    assert.equal(ui.fields.jwks_url.value, base + '/mod/lti/certs.php');
    assert.equal(ui.fields.ags_token_url.value, base + '/mod/lti/token.php');
    assert.equal(ui.fields.allowed_frame_ancestors.value, 'https://moodle.example.edu', 'CSP origin must not contain installation path');
    assert.equal(ui.canvasOptions.hidden, true); assert.equal(ui.moodleNote.hidden, false);
    protectedNames.forEach(name => assert.equal(ui.fields[name].value, ui.initial[name]));
    recordPayload(ui);
}
{
    const id = '01234567-89ab-cdef-0123-456789abcdef';
    const ui = setup({client_id: id}); ui.select('blackboard'); ui.site.value = 'https://campus.blackboard.com'; ui.apply.emit('click');
    assert.equal(ui.fields.issuer.value, 'https://blackboard.com');
    assert.equal(ui.fields.auth_url.value, 'https://developer.blackboard.com/api/v1/gateway/oidcauth');
    assert.equal(ui.fields.jwks_url.value, 'https://developer.blackboard.com/api/v1/management/applications/' + id + '/jwks.json');
    assert.equal(ui.fields.ags_token_url.value, 'https://developer.blackboard.com/api/v1/gateway/oauth2/jwttoken');
    assert.equal(ui.fields.allowed_frame_ancestors.value, 'https://campus.blackboard.com');
    assert.equal(ui.canvasOptions.hidden, true); assert.equal(ui.blackboardNote.hidden, false);
    protectedNames.forEach(name => assert.equal(ui.fields[name].value, ui.initial[name]));
    recordPayload(ui);
}
for (const client_id of ['', 'one/two', 'id with spaces', '<script>']) {
    const ui = setup({client_id}); ui.select('blackboard'); ui.apply.emit('click');
    assert.deepEqual(snapshot(ui.fields), ui.initial, 'missing or invalid Application ID must not partially apply');
    assert.equal(ui.fields.client_id.focused, true); assert.equal(ui.error.textContent, 'client required');
}
for (const [issuer, auth_url, lms] of [
    ['https://moodle.example.edu/moodle', 'https://moodle.example.edu/moodle/mod/lti/auth.php', 'moodle'],
    ['https://blackboard.com', 'https://developer.blackboard.com/api/v1/gateway/oidcauth', 'blackboard'],
]) {
    const ui = setup({issuer, auth_url});
    assert.equal(ui.buttons.find(button => button.attributes['aria-pressed'] === 'true').dataset.ltiLms, lms);
    assert.deepEqual(snapshot(ui.fields), ui.initial);
}
const output = process.argv.includes('--payloads') ? JSON.stringify(payloads) : 'LTI presets: three LMS platforms, four Canvas environments, atomic validation, preserved IDs/credentials, undo and keyboard actions passed.';
console.log(output);

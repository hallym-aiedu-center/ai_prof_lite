/* LMS URL presets only update the current form; saving stays explicit.
 * Canvas: https://developerdocs.instructure.com/services/canvas/external-tools/lti/file.lti_launch_overview
 * Moodle: https://github.com/moodle/moodle/blob/MOODLE_500_STABLE/mod/lti/locallib.php (get_tool_type_config)
 * Blackboard: https://docs.blackboard.com/docs/blackboard/lti/1.3/tutorials/pylti13
 */
(() => {
    const root = document.querySelector('#lti-settings [data-lti-presets]');
    if (!root) return;
    const form = root.closest('form');
    const site = root.querySelector('#lti-lms-site-url');
    const buttons = Array.from(root.querySelectorAll('[data-lti-lms]'));
    const environment = root.querySelector('#lti-canvas-environment');
    const canvasOptions = root.querySelector('[data-lti-canvas-options]');
    const applyButton = root.querySelector('[data-lti-preset-apply]');
    const undoButton = root.querySelector('[data-lti-preset-undo]');
    const status = root.querySelector('[data-lti-preset-status]');
    const error = root.querySelector('#lti-preset-error');
    const selfHostedNote = root.querySelector('[data-lti-self-hosted-note]');
    const moodleNote = root.querySelector('[data-lti-moodle-note]');
    const blackboardNote = root.querySelector('[data-lti-blackboard-note]');
    if (!form || !site || !environment || !canvasOptions || !applyButton || !undoButton || !status || !error || !selfHostedNote || !moodleNote || !blackboardNote) return;
    const messages = JSON.parse(root.dataset.presetI18n || '{}');
    const fields = Object.fromEntries(['issuer', 'auth_url', 'jwks_url', 'ags_token_url', 'allowed_frame_ancestors']
        .map(name => [name, form.elements.namedItem(name)]));
    if (Object.values(fields).some(field => !field)) return;
    const clientId = form.elements.namedItem('client_id');
    if (!clientId) return;

    const hosted = {
        production: {issuer: 'https://canvas.instructure.com', sso: 'https://sso.canvaslms.com'},
        beta: {issuer: 'https://canvas.beta.instructure.com', sso: 'https://sso.beta.canvaslms.com'},
        test: {issuer: 'https://canvas.test.instructure.com', sso: 'https://sso.test.canvaslms.com'},
    };
    let selected = 'canvas';
    let previous = null;
    let invalidField = null;
    const clearError = () => {
        error.hidden = true;
        error.textContent = '';
        if (invalidField) invalidField.removeAttribute('aria-invalid');
        invalidField = null;
    };
    const select = name => {
        if (!['canvas', 'moodle', 'blackboard'].includes(name)) return;
        selected = name;
        buttons.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.ltiLms === name)));
        canvasOptions.hidden = name !== 'canvas';
        selfHostedNote.hidden = name !== 'canvas' || environment.value !== 'self-hosted';
        moodleNote.hidden = name !== 'moodle';
        blackboardNote.hidden = name !== 'blackboard';
        site.placeholder = name === 'moodle' ? 'https://moodle.example.ac.kr/moodle' : name === 'blackboard' ? 'https://learn.example.ac.kr' : 'https://canvas.example.ac.kr';
        clearError();
    };

    // Restore the matching option without overwriting saved or unsaved values.
    const current = Object.entries(hosted).find(([, preset]) =>
        fields.issuer.value.replace(/\/$/, '') === preset.issuer &&
        [preset.sso, preset.issuer].some(base => fields.auth_url.value.startsWith(base + '/')));
    environment.value = current ? current[0] : fields.issuer.value ? 'self-hosted' : 'production';
    select(fields.issuer.value.replace(/\/$/, '') === 'https://blackboard.com' ? 'blackboard'
        : [fields.auth_url.value, fields.jwks_url.value].some(url => url.includes('/mod/lti/')) ? 'moodle' : 'canvas');
    buttons.forEach(button => button.addEventListener('click', () => select(button.dataset.ltiLms)));
    environment.addEventListener('change', () => select(selected));
    site.addEventListener('input', clearError);
    clientId.addEventListener('input', clearError);

    const showError = (field, message) => {
        clearError();
        error.textContent = message;
        error.hidden = false;
        field.setAttribute('aria-invalid', 'true');
        invalidField = field;
        field.focus();
    };

    const apply = () => {
        let origin, siteBase;
        try {
            const raw = site.value.trim();
            if (!raw || raw.length > 2048 || /\s/.test(raw)) throw new Error('Invalid URL');
            const url = new URL(raw.includes('://') ? raw : 'https://' + raw);
            if (url.protocol !== 'https:' || !url.hostname || url.username || url.password ||
                (selected !== 'moodle' && !['', '/'].includes(url.pathname)) || url.search || url.hash) throw new Error('Invalid URL');
            origin = url.origin;
            siteBase = origin + url.pathname.replace(/\/+$/, '');
        } catch {
            showError(site, messages.invalid_url);
            return;
        }
        clearError();
        const preset = hosted[environment.value];
        const endpointBase = preset ? preset.sso : origin;
        let values = {
            issuer: preset ? preset.issuer : origin,
            auth_url: endpointBase + '/api/lti/authorize_redirect',
            jwks_url: endpointBase + '/api/lti/security/jwks',
            ags_token_url: origin + '/login/oauth2/token',
            allowed_frame_ancestors: origin,
        };
        if (selected === 'moodle') {
            values = {
                issuer: siteBase,
                auth_url: siteBase + '/mod/lti/auth.php',
                jwks_url: siteBase + '/mod/lti/certs.php',
                ags_token_url: siteBase + '/mod/lti/token.php',
                allowed_frame_ancestors: origin,
            };
        } else if (selected === 'blackboard') {
            const applicationId = clientId.value.trim();
            if (!/^[a-zA-Z0-9_-]{1,255}$/.test(applicationId)) {
                showError(clientId, messages.client_required);
                return;
            }
            const portal = 'https://developer.blackboard.com';
            values = {
                issuer: 'https://blackboard.com',
                auth_url: portal + '/api/v1/gateway/oidcauth',
                jwks_url: portal + '/api/v1/management/applications/' + encodeURIComponent(applicationId) + '/jwks.json',
                ags_token_url: portal + '/api/v1/gateway/oauth2/jwttoken',
                allowed_frame_ancestors: origin,
            };
        }
        if (Object.values(values).some(value => value.length > 2048)) {
            showError(site, messages.invalid_url);
            return;
        }
        previous = {values, fields: Object.fromEntries(Object.entries(fields).map(([name, field]) => [name, field.value]))};
        Object.entries(values).forEach(([name, value]) => {
            fields[name].value = value;
            fields[name].dispatchEvent(new Event('input', {bubbles: true}));
            fields[name].dispatchEvent(new Event('change', {bubbles: true}));
        });
        site.value = selected === 'moodle' ? siteBase : origin;
        status.textContent = messages.applied;
        undoButton.hidden = false;
    };
    applyButton.addEventListener('click', apply);
    site.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.isComposing) {
            event.preventDefault();
            apply();
        }
    });
    undoButton.addEventListener('click', () => {
        if (!previous) return;
        Object.entries(previous.fields).forEach(([name, value]) => {
            // Preserve any manual corrections made after applying the preset.
            if (fields[name].value !== previous.values[name]) return;
            fields[name].value = value;
            fields[name].dispatchEvent(new Event('input', {bubbles: true}));
            fields[name].dispatchEvent(new Event('change', {bubbles: true}));
        });
        previous = null;
        undoButton.hidden = true;
        status.textContent = messages.undone;
        applyButton.focus();
    });
})();

/* Progressive navigation and durable drafts for the existing textbook endpoints. */
(() => {
    'use strict';
    const app = document.querySelector('.tb-app');
    if (!app) return;
    const messages = Object.fromEntries([...document.querySelectorAll('[data-message]')].map(el => [el.dataset.message, el.textContent]));
    const msg = name => messages[name] || name;
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let feedbackTimer;
    function notify(message, error = false) {
        const el = document.getElementById('tb-feedback');
        clearTimeout(feedbackTimer);
        el.textContent = message;
        el.classList.toggle('is-error', error);
        el.setAttribute('role', error ? 'alert' : 'status');
        el.hidden = false;
        feedbackTimer = setTimeout(() => { el.hidden = true; }, error ? 9000 : 5000);
    }
    async function responseData(response) {
        const type = response.headers.get('content-type') || '';
        const data = type.includes('application/json') ? await response.json() : {};
        if (!response.ok || response.redirected) {
            const detail = data.detail;
            if (Array.isArray(detail)) {
                const field = detail[0]?.loc?.at(-1);
                throw new Error(msg({topic: 'topic_error', chapters: 'chapters_error', audience: 'audience_error', pptx_slide_count: 'slide_count_error', confirm_paid: 'consent_error'}[field] || 'request_failed'));
            }
            throw new Error(typeof detail === 'string' ? detail : msg('request_failed'));
        }
        return data;
    }
    async function fragmentHtml(response, regionId) {
        const html = await response.text();
        // Older handlers ignore the fragment header and return the full page.
        // Extract only the feature region to preserve the shared application shell.
        const doc = new DOMParser().parseFromString(html, 'text/html');
        return doc.getElementById(regionId)?.innerHTML || html;
    }
    function scrollTop() { app.scrollIntoView({behavior: reducedMotion ? 'instant' : 'smooth', block: 'start'}); }
    function formatTimes(root) {
        const formatter = new Intl.DateTimeFormat('en-CA', {timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit',
            day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'});
        root.querySelectorAll('time[data-kst]').forEach(el => {
            let stamp = el.getAttribute('datetime');
            if (!stamp) { el.textContent = '—'; return; }
            // Legacy SQL timestamps are UTC; preserve ISO timestamps' offsets.
            stamp = stamp.replace(' ', 'T');
            if (!/(Z|[+-]\d{2}:?\d{2})$/i.test(stamp)) stamp += 'Z';
            const date = new Date(stamp);
            if (Number.isNaN(date.getTime())) return;
            const parts = Object.fromEntries(formatter.formatToParts(date).map(part => [part.type, part.value]));
            el.textContent = `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}:${parts.second}`;
        });
    }
    formatTimes(app);

    if (app.dataset.page === 'list') {
        const region = document.getElementById('tb-list-region');
        let controller, timer, sequence = 0;
        function schedule() {
            clearTimeout(timer);
            if (Number(region.querySelector('[data-running-count]')?.dataset.runningCount) > 0) timer = setTimeout(poll, 6000);
        }
        async function load(url, {push = false, silent = false} = {}) {
            controller?.abort();
            controller = new AbortController();
            const current = ++sequence;
            region.setAttribute('aria-busy', 'true');
            if (!silent) region.querySelector('.tb-list-loading').hidden = false;
            try {
                const response = await fetch(url, {headers: {'X-Textbooks-Fragment': 'list'}, signal: controller.signal, cache: 'no-store'});
                if (!response.ok || response.redirected) throw new Error(msg('network_error'));
                const html = await fragmentHtml(response, 'tb-list-region');
                if (current !== sequence) return;
                const focusedId = region.contains(document.activeElement) ? document.activeElement.id : '';
                region.innerHTML = html;
                formatTimes(region);
                if (push) history.pushState({}, '', url);
                if (focusedId) document.getElementById(focusedId)?.focus({preventScroll: true});
                if (push) region.scrollIntoView({behavior: reducedMotion ? 'instant' : 'smooth', block: 'start'});
            } catch (error) {
                if (error.name !== 'AbortError' && !silent) notify(error.message || msg('network_error'), true);
            } finally {
                if (current === sequence) {
                    region.setAttribute('aria-busy', 'false');
                    const loading = region.querySelector('.tb-list-loading');
                    if (loading) loading.hidden = true;
                    schedule();
                }
            }
        }
        function poll() {
            if (document.hidden || region.contains(document.activeElement)) { schedule(); return; }
            const url = new URL(location.href);
            url.searchParams.set('snapshot', region.querySelector('[data-list-snapshot]').dataset.listSnapshot);
            load(url.pathname + url.search, {silent: true});
        }
        app.addEventListener('submit', event => {
            if (event.target.id !== 'tb-search-form') return;
            event.preventDefault();
            const params = new URLSearchParams(new FormData(event.target));
            load('/textbooks?' + params, {push: true});
        });
        app.addEventListener('change', event => { if (event.target.id === 'tb-filter') event.target.form.requestSubmit(); });
        app.addEventListener('click', event => {
            const link = event.target.closest('[data-list-page], [data-refresh-list]');
            if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            load(link.getAttribute('href'), {push: true});
        });
        window.addEventListener('popstate', () => load(location.pathname + location.search));
        window.addEventListener('pagehide', () => { controller?.abort(); clearTimeout(timer); });
        window.addEventListener('pageshow', schedule);
        schedule();
    }

    if (app.dataset.page === 'wizard') {
        const form = document.getElementById('textbook-form');
        const next = document.getElementById('tb-next');
        const nextLabel = document.getElementById('tb-next-label');
        const previous = document.getElementById('tb-previous');
        const dialog = document.getElementById('tb-key-dialog');
        const keyForm = document.getElementById('tb-key-form');
        const keyInput = document.getElementById('tb-key-input');
        const openKey = document.getElementById('tb-open-key');
        const keyStatus = document.getElementById('tb-key-status');
        const formError = document.getElementById('tb-form-error');
        const draftKey = 'textbook-draft-v1:' + app.dataset.draftUser;
        const fields = ['topic', 'audience', 'language', 'chapters', 'edition', 'layout', 'images', 'research_depth', 'output_format', 'pptx_slide_count'];
        const panels = [...form.querySelectorAll('[data-panel]')];
        const stepButtons = [...app.querySelectorAll('[data-step]')];
        let step = 1, visited = 1, isSubmitting = false, keyBusy = false, connection = null, draftTimer;
        const field = name => form.elements.namedItem(name);
        const references = field('reference_files');
        const clearReferences = document.getElementById('tb-clear-references');
        const outputFormat = field('output_format');
        const slideCount = field('pptx_slide_count');
        function updateOutputOptions() {
            form.querySelectorAll('[data-docx-options]').forEach(el => { el.hidden = outputFormat.value === 'pptx'; });
            const hasPptx = outputFormat.value !== 'docx';
            form.querySelectorAll('[data-pptx-options]').forEach(el => { el.hidden = !hasPptx; });
            slideCount.disabled = !hasPptx;
            document.getElementById('tb-slide-count-help').textContent = msg(field('edition').value === 'both' ? 'slide_count_help_both' : 'slide_count_help');
            if (!hasPptx) fieldError('pptx_slide_count', '');
        }
        outputFormat.addEventListener('change', updateOutputOptions);
        field('edition').addEventListener('change', updateOutputOptions);
        function referenceNames() { return Array.from(references.files || []).map(file => file.name).join(' · '); }
        function updateReferences() {
            document.getElementById('tb-reference-list').textContent = referenceNames();
            clearReferences.hidden = !references.files.length;
            updateSummary();
        }
        references.addEventListener('change', updateReferences);
        clearReferences.addEventListener('click', () => { references.value = ''; updateReferences(); });
        if (!/^[a-f0-9]{32}$/.test(field('request_id').value)) {
            field('request_id').value = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
        }
        function saveDraft() {
            try {
                const values = Object.fromEntries(fields.map(name => [name, field(name).value]));
                localStorage.setItem(draftKey, JSON.stringify({values, step, visited, requestId: field('request_id').value}));
                if (values.topic) document.getElementById('tb-draft-status').textContent = msg('draft_saved');
            } catch (_) { /* A denied storage quota must not block creation. */ }
        }
        function updateSummary() {
            form.querySelectorAll('[data-summary]').forEach(el => {
                if (el.dataset.summary === 'references') { el.textContent = referenceNames() || msg('references_none'); return; }
                if (el.dataset.summary === 'pptx_slide_count') { el.textContent = slideCount.value.trim() || msg('slide_count_auto'); return; }
                const input = field(el.dataset.summary);
                if (input instanceof HTMLSelectElement) el.textContent = input.selectedOptions[0]?.textContent || input.value;
                else if (el.dataset.summary === 'layout') el.textContent = form.querySelector('input[name="layout"]:checked')?.nextElementSibling.querySelector('strong').textContent || '';
                else el.textContent = input.value.trim() || (el.dataset.summary === 'audience' ? field('audience').defaultValue : '—');
            });
        }
        function setStep(value, {focus = true, persist = true} = {}) {
            step = value;
            visited = Math.max(visited, value);
            panels.forEach(panel => { panel.hidden = Number(panel.dataset.panel) !== step; });
            stepButtons.forEach(button => {
                const number = Number(button.dataset.step);
                const complete = number < visited && number !== step;
                button.disabled = number > visited || isSubmitting;
                button.classList.toggle('is-current', number === step);
                button.classList.toggle('is-completed', complete);
                if (number === step) button.setAttribute('aria-current', 'step'); else button.removeAttribute('aria-current');
                button.querySelector('.tb-step-digit').hidden = complete;
                button.querySelector('.tb-step-check').hidden = !complete;
            });
            previous.hidden = step === 1;
            document.getElementById('tb-return-list').hidden = step !== 1;
            nextLabel.textContent = msg(step === 3 ? 'submit' : 'next');
            next.disabled = isSubmitting || (step === 3 && app.dataset.byok !== 'true');
            next.querySelector('.tb-icon').hidden = step === 3;
            formError.hidden = true;
            updateSummary();
            if (persist) saveDraft();
            if (focus) {
                document.getElementById('tb-step-' + step + '-title').focus({preventScroll: true});
                scrollTop();
            }
        }
        function fieldError(name, message) {
            const input = field(name);
            const error = document.getElementById('tb-error-' + name);
            if (input instanceof HTMLElement) {
                if (message) input.setAttribute('aria-invalid', 'true'); else input.removeAttribute('aria-invalid');
            }
            if (error) { error.textContent = message; error.hidden = !message; }
        }
        function validatePlanning() {
            const topic = field('topic').value.trim();
            const chapters = Number(field('chapters').value);
            const errors = {
                topic: topic.length < 3 || topic.length > 5000 ? msg('topic_error') : '',
                audience: field('audience').value.length > 120 ? msg('audience_error') : '',
                chapters: !Number.isInteger(chapters) || chapters < 1 || chapters > 8 ? msg('chapters_error') : ''
            };
            Object.entries(errors).forEach(([name, text]) => fieldError(name, text));
            const first = Object.keys(errors).find(name => errors[name]);
            if (first) { setStep(1); field(first).focus(); return false; }
            return true;
        }
        function move(target) {
            if (isSubmitting || target > visited || target < 1 || target > 3) return;
            if (target > step && !validatePlanning()) return;
            if (target === 3 && target > step && !validateSlideCount()) return;
            setStep(target);
        }
        function validateSlideCount() {
            const value = slideCount.value.trim();
            const count = Number(value);
            const valid = outputFormat.value === 'docx' || (!slideCount.validity.badInput && (!value || (/^\d+$/.test(value) && Number.isInteger(count) && count >= 2 && count <= 100)));
            fieldError('pptx_slide_count', valid ? '' : msg('slide_count_error'));
            if (!valid) { setStep(2); slideCount.focus(); }
            return valid;
        }
        try {
            const draft = JSON.parse(localStorage.getItem(draftKey) || 'null');
            if (draft?.values && typeof draft.values === 'object') {
                fields.forEach(name => {
                    const value = draft.values[name];
                    if (typeof value !== 'string') return;
                    const input = field(name);
                    if (input instanceof HTMLSelectElement && ![...input.options].some(option => option.value === value)) return;
                    if (name === 'layout' && !['report','coursepack'].includes(value)) return;
                    input.value = value;
                });
                if (/^[a-f0-9]{32}$/.test(draft.requestId)) field('request_id').value = draft.requestId;
                visited = Math.min(3, Math.max(1, Number(draft.visited) || 1));
                step = Math.min(visited, Math.max(1, Number(draft.step) || 1));
                if (field('topic').value) notify(msg('draft_restored'));
            }
        } catch (_) { /* Malformed or unavailable drafts are ignored. */ }
        updateOutputOptions();
        setStep(step, {focus: false, persist: false});
        form.addEventListener('input', event => {
            if (isSubmitting) return;
            if (event.target.name) fieldError(event.target.name, '');
            formError.hidden = true;
            clearTimeout(draftTimer);
            draftTimer = setTimeout(saveDraft, 250);
        });
        form.addEventListener('change', () => { if (!isSubmitting) saveDraft(); });
        stepButtons.forEach(button => button.addEventListener('click', () => move(Number(button.dataset.step))));
        form.querySelectorAll('[data-edit-step]').forEach(button => button.addEventListener('click', () => move(Number(button.dataset.editStep))));
        previous.addEventListener('click', () => move(step - 1));
        function connectionLabel(data) {
            if (!data) return msg('key_loading');
            if (!data.available) return msg('key_unavailable');
            if (!data.configured) return msg('key_required');
            return msg({verified: 'key_verified', failed: 'key_failed', unverified: 'key_unverified'}[data.validation_status] || 'key_unverified');
        }
        function renderConnection() {
            const label = connectionLabel(connection);
            keyStatus.textContent = label;
            document.getElementById('tb-dialog-key-status').textContent = label;
            document.getElementById('tb-key-checked').textContent = connection?.checked_at && connection.checked_at !== '—' ? connection.checked_at + ' (KST)' : '';
            openKey.disabled = app.dataset.byok !== 'true' || isSubmitting;
            document.getElementById('tb-test-key').hidden = Boolean(connection?.legacy && keyInput.value.trim());
        }
        function credentialsSettingsUrl(response) {
            const url = new URL(response.url, window.location.href);
            const settingsPage = url.pathname === '/settings/credentials' ||
                (url.pathname === '/settings/profile' && url.searchParams.get('tab') === 'connections');
            if (!response.ok || url.origin !== window.location.origin || !settingsPage) throw new Error(msg('key_check_error'));
            return url;
        }
        async function legacyConnection() {
            const response = await fetch('/settings/credentials', {cache: 'no-store'});
            credentialsSettingsUrl(response);
            const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
            return {
                configured: Boolean(doc.querySelector('form[action="/settings/credentials/openai/remove"]')),
                available: Boolean(doc.querySelector('form[action="/settings/credentials/openai"]')),
                validation_status: 'unverified', checked_at: '', legacy: true
            };
        }
        async function loadConnection() {
            try {
                const response = await fetch('/textbooks/api/credentials', {cache: 'no-store'});
                connection = response.status === 404 ? await legacyConnection() : await responseData(response);
                renderConnection();
                return connection;
            } catch (error) {
                keyStatus.textContent = msg('key_check_error');
                document.getElementById('tb-dialog-key-status').textContent = msg('key_check_error');
                return null;
            }
        }
        function closeDialog() {
            if (keyBusy) return;
            keyInput.value = '';
            dialog.close();
            openKey.focus({preventScroll: true});
        }
        openKey.addEventListener('click', () => {
            if (isSubmitting) return;
            document.getElementById('tb-key-error').hidden = true;
            document.getElementById('tb-key-success').hidden = true;
            keyInput.value = '';
            dialog.showModal();
            keyInput.focus();
            loadConnection();
        });
        dialog.querySelectorAll('[data-close-dialog]').forEach(button => button.addEventListener('click', closeDialog));
        dialog.addEventListener('cancel', event => { event.preventDefault(); closeDialog(); });
        dialog.addEventListener('click', event => {
            if (event.target !== dialog) return;
            const rect = dialog.getBoundingClientRect();
            if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) closeDialog();
        });
        keyInput.addEventListener('input', () => {
            document.getElementById('tb-key-error').hidden = true;
            document.getElementById('tb-key-success').hidden = true;
            renderConnection();
        });
        async function saveKey(action) {
            if (keyBusy) return;
            const errorEl = document.getElementById('tb-key-error');
            const successEl = document.getElementById('tb-key-success');
            errorEl.hidden = true;
            successEl.hidden = true;
            const data = new FormData(keyForm);
            data.set('action', action);
            keyBusy = true;
            const controls = [...keyForm.querySelectorAll('button,input:not([type="hidden"])')];
            controls.forEach(control => { control.disabled = true; });
            const saveButton = document.getElementById('tb-save-key');
            saveButton.querySelector('.tb-spinner').hidden = false;
            saveButton.querySelector('span:last-child').textContent = msg(action === 'save' ? 'saving' : 'testing');
            try {
                let result;
                if (connection?.legacy) {
                    // The existing settings API already verifies before saving.
                    // Testing a saved key resubmits it unchanged; a candidate
                    // key is only sent through the explicit Save action.
                    if (action === 'test' && data.get('secret')?.trim()) throw new Error(msg('key_test_new'));
                    const response = await fetch('/settings/credentials/openai', {method: 'POST', body: data});
                    const url = credentialsSettingsUrl(response);
                    if (url.searchParams.get('saved') !== 'openai') throw new Error(msg('key_check_error'));
                    result = {configured: true, available: true, validation_status: 'verified', checked_at: '', legacy: true};
                } else {
                    const response = await fetch('/textbooks/api/credentials', {method: 'POST', body: data, headers: {'Accept': 'application/json'}});
                    result = await responseData(response);
                }
                connection = result;
                renderConnection();
                if (action === 'save') {
                    keyInput.value = '';
                    keyBusy = false;
                    closeDialog();
                    notify(msg('saved'));
                } else {
                    successEl.textContent = msg(data.get('secret')?.trim() ? 'key_test_new' : 'key_test_saved');
                    successEl.hidden = false;
                }
            } catch (error) {
                errorEl.textContent = error.message || msg('network_error');
                errorEl.hidden = false;
                keyInput.setAttribute('aria-invalid', 'true');
                await loadConnection();
            } finally {
                keyBusy = false;
                controls.forEach(control => { control.disabled = false; });
                saveButton.querySelector('.tb-spinner').hidden = true;
                saveButton.querySelector('span:last-child').textContent = msg('save_key');
                keyInput.removeAttribute('aria-invalid');
            }
        }
        document.getElementById('tb-test-key').addEventListener('click', () => saveKey('test'));
        keyForm.addEventListener('submit', event => { event.preventDefault(); saveKey('save'); });
        form.addEventListener('submit', async event => {
            event.preventDefault();
            if (isSubmitting || keyBusy) return;
            if (!validatePlanning()) return;
            if (step >= 2 && !validateSlideCount()) return;
            if (step < 3) { setStep(step + 1); return; }
            if (!field('confirm_paid').checked) {
                fieldError('confirm_paid', msg('consent_error'));
                field('confirm_paid').focus();
                return;
            }
            if (app.dataset.byok !== 'true') return;
            isSubmitting = true;
            saveDraft();
            const data = new FormData(form);
            const controls = [...form.querySelectorAll('button,input,select,textarea'), ...stepButtons];
            const disabled = controls.map(control => control.disabled);
            controls.forEach(control => { control.disabled = true; });
            document.getElementById('tb-return-list').setAttribute('aria-disabled', 'true');
            next.querySelector('.tb-spinner').hidden = false;
            nextLabel.textContent = msg('submitting');
            formError.hidden = true;
            try {
                const state = await loadConnection();
                if (!state) throw new Error(msg('key_check_error'));
                if (!state.configured) throw new Error(msg('key_required'));
                if (state.validation_status === 'failed') throw new Error(msg('key_failed'));
                // The original worker supports the existing single-column
                // classic layout. Keep it usable until Python code is reloaded.
                if (state.legacy && data.get('layout') === 'report') data.set('layout', 'classic');
                const response = await fetch('/textbooks', {method: 'POST', body: data, headers: {'Accept': 'application/json'}});
                let jobId;
                // The original API returns a 303 to the job page. Newer workers
                // can return JSON; both responses lead to the same durable job.
                const redirectedJob = response.redirected && response.ok
                    ? new URL(response.url).pathname.match(/^\/textbooks\/([a-f0-9]{32})$/) : null;
                if (redirectedJob) jobId = redirectedJob[1];
                else jobId = (await responseData(response)).id;
                if (!/^[a-f0-9]{32}$/.test(jobId)) throw new Error(msg('request_failed'));
                try { localStorage.removeItem(draftKey); } catch (_) { /* optional storage */ }
                clearTimeout(draftTimer);
                notify(msg('request_accepted'));
                location.assign('/textbooks/' + jobId);
            } catch (error) {
                isSubmitting = false;
                controls.forEach((control, index) => { control.disabled = disabled[index]; });
                document.getElementById('tb-return-list').removeAttribute('aria-disabled');
                next.querySelector('.tb-spinner').hidden = true;
                nextLabel.textContent = msg('submit');
                formError.textContent = error.message || msg('network_error');
                formError.hidden = false;
                notify(formError.textContent, true);
                next.focus({preventScroll: true});
            }
        });
        window.addEventListener('pagehide', () => { keyInput.value = ''; if (!isSubmitting) { clearTimeout(draftTimer); saveDraft(); } });
        window.addEventListener('pageshow', event => { if (event.persisted) { isSubmitting = false; controlsReset(); loadConnection(); } });
        function controlsReset() {
            form.querySelectorAll('button,input,select,textarea').forEach(el => { el.disabled = false; });
            next.querySelector('.tb-spinner').hidden = true;
            setStep(step, {focus: false});
        }
        loadConnection();
    }

    if (app.dataset.page === 'job') {
        const jobId = app.dataset.jobId;
        const region = document.getElementById('tb-job-region');
        let timer, controller, lastView = '', busy = false, activeTab;
        function showTab(name) {
            const tabs = [...region.querySelectorAll('[data-job-tab]')];
            if (!tabs.some(tab => tab.dataset.jobTab === name)) return;
            activeTab = name;
            tabs.forEach(tab => {
                const selected = tab.dataset.jobTab === name;
                tab.classList.toggle('is-active', selected);
                tab.setAttribute('aria-selected', String(selected));
                tab.tabIndex = selected ? 0 : -1;
            });
            region.querySelectorAll('[data-job-panel]').forEach(panel => {
                panel.hidden = panel.dataset.jobPanel !== name;
            });
        }
        function applyTabLocation() {
            const target = document.getElementById(location.hash.slice(1));
            const panel = target?.closest('[data-job-panel]');
            showTab(panel && region.contains(panel) ? panel.dataset.jobPanel
                : region.querySelector('.tb-job-tabs').dataset.initialTab);
        }
        applyTabLocation();
        window.addEventListener('hashchange', applyTabLocation);
        region.addEventListener('click', event => {
            const tab = event.target.closest('[data-job-tab]');
            if (!tab) return;
            showTab(tab.dataset.jobTab);
            history.replaceState(null, '', '#' + tab.getAttribute('aria-controls'));
        });
        region.addEventListener('keydown', event => {
            const tab = event.target.closest('[data-job-tab]');
            if (!tab) return;
            const tabs = [...region.querySelectorAll('[data-job-tab]')];
            const index = tabs.indexOf(tab);
            let next;
            if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
            else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
            else if (event.key === 'Home') next = 0;
            else if (event.key === 'End') next = tabs.length - 1;
            else return;
            event.preventDefault();
            tabs[next].focus();
            tabs[next].click();
        });
        const running = () => ['queued','running'].includes(app.dataset.jobStatus);
        function schedule() { clearTimeout(timer); if (running()) timer = setTimeout(poll, 4000); }
        async function poll() {
            if (document.hidden || busy) { schedule(); return; }
            busy = true;
            controller = new AbortController();
            try {
                const response = await fetch('/textbooks/api/jobs/' + jobId, {cache: 'no-store', signal: controller.signal});
                const data = await responseData(response);
                const signature = JSON.stringify(data);
                if (signature !== lastView) {
                    const fragment = await fetch('/textbooks/' + jobId, {headers: {'X-Textbooks-Fragment': 'job'}, cache: 'no-store', signal: controller.signal});
                    if (!fragment.ok || fragment.redirected) throw new Error(msg('poll_error'));
                    const html = await fragmentHtml(fragment, 'tb-job-region');
                    const previousState = app.dataset.jobStatus;
                    const focusId = region.contains(document.activeElement) ? document.activeElement.id : '';
                    region.innerHTML = html;
                    formatTimes(region);
                    showTab(activeTab);
                    const terminal = !['queued','running'].includes(data.status);
                    app.dataset.jobStatus = data.status;
                    if (focusId) document.getElementById(focusId)?.focus({preventScroll: true});
                    if (terminal && previousState !== data.status) notify(msg('status.' + data.status), data.status === 'failed');
                    lastView = signature;
                }
                document.getElementById('tb-poll-error').hidden = true;
            } catch (error) {
                if (error.name !== 'AbortError') document.getElementById('tb-poll-error').hidden = false;
            } finally { busy = false; schedule(); }
        }
        const activeDownloads = new Set();
        region.addEventListener('click', async event => {
            const link = event.target.closest('[data-download]');
            if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            if (activeDownloads.has(link.href)) return;
            activeDownloads.add(link.href);
            link.setAttribute('aria-busy', 'true');
            link.setAttribute('aria-disabled', 'true');
            try {
                const response = await fetch(link.href, {cache: 'no-store'});
                if (!response.ok || response.redirected) throw new Error(msg('download_error'));
                const blob = await response.blob();
                const objectUrl = URL.createObjectURL(blob);
                const download = document.createElement('a');
                download.href = objectUrl;
                download.download = link.dataset.download;
                document.body.append(download);
                download.click();
                download.remove();
                setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
            } catch (error) { notify(msg('download_error'), true); }
            finally { activeDownloads.delete(link.href); link.removeAttribute('aria-busy'); link.removeAttribute('aria-disabled'); }
        });
        document.addEventListener('visibilitychange', () => { if (!document.hidden && running()) { clearTimeout(timer); poll(); } });
        window.addEventListener('pagehide', () => { controller?.abort(); clearTimeout(timer); });
        window.addEventListener('pageshow', schedule);
        schedule();
    }
})();

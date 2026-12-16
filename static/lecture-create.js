/* Lecture wizard: keeps the existing multipart submission and Moodle APIs. */
(() => {
    'use strict';
    const app = document.querySelector('.lecture-wizard');
    if (!app) return;
    const form = document.getElementById('lectureForm');
    const messages = Object.fromEntries([...app.querySelectorAll('[data-lecture-message]')].map(el => [el.dataset.lectureMessage, el.textContent]));
    const msg = key => messages[key] || key;
    const field = name => form.elements.namedItem(name);
    const button = document.getElementById('submitLectureButton');
    const label = document.getElementById('lectureSubmitLabel');
    const status = document.getElementById('lectureSubmitState');
    const stepButtons = [...app.querySelectorAll('[data-lecture-step]')];
    const course = document.getElementById('moodleCourse');
    const section = document.getElementById('moodleSection');
    const tracker = document.getElementById('moodleVideoTracker');
    const draftKey = 'lecture-draft-v1:' + app.dataset.draftUser;
    const savedFields = ['title','topic','target_duration_minutes','target_slide_count','reference_mode','web_search_enabled','text_model','image_model','tts_model','tts_voice','generate_images','review_before_video','upload_to_moodle','moodle_course_id','moodle_section_num','moodle_deploy_mode','moodle_videotracker_cmid'];
    const remoteFields = new Set(['moodle_course_id','moodle_section_num','moodle_videotracker_cmid']);
    const errorIds = {title:'Title',topic:'Topic',portrait:'Portrait',moodle_course_id:'Course',moodle_section_num:'Section',moodle_videotracker_cmid:'Tracker'};
    const referenceInput = document.getElementById('referenceFiles');
    const portraitInput = document.getElementById('portraitInput');
    let step = 1, visited = 1, submitting = false, draftTimer, restored = {}, coursesLoaded = false, coursesLoading = false;
    let courseController, sectionController, trackerController, portraitUrl;
    let previousReferences = [], previousPortrait = '';
    let submissionControls = [], submissionDisabled = [];
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    function feedback(type, text) {
        status.hidden = false;
        status.classList.toggle('tb-notice--error', type === 'error');
        status.classList.toggle('tb-notice--success', type === 'success');
        status.setAttribute('role', type === 'error' ? 'alert' : 'status');
        status.textContent = text;
    }
    function clearError(name) {
        const input = field(name);
        if (input instanceof HTMLElement) input.removeAttribute('aria-invalid');
        const el = document.getElementById('lectureError' + errorIds[name]);
        if (el) el.hidden = true;
    }
    function error(name, text, targetStep) {
        showStep(targetStep);
        const input = field(name);
        input.setAttribute('aria-invalid', 'true');
        const el = document.getElementById('lectureError' + errorIds[name]);
        el.textContent = text;
        el.hidden = false;
        input.focus({preventScroll: true});
        return false;
    }
    function validatePlanning() {
        if (!field('title').value.trim() || field('title').value.length > 200) return error('title', msg('title_error'), 1);
        if (!field('topic').value.trim() || field('topic').value.length > 20000) return error('topic', msg('topic_error'), 1);
        const badFile = [...referenceInput.files].some(file => !/\.(pdf|txt|md|docx|pptx)$/i.test(file.name));
        if (badFile) { showStep(1); feedback('error', msg('file_type_error')); referenceInput.focus(); return false; }
        return true;
    }
    function validateProduction() {
        const file = portraitInput.files[0];
        if (!file || !/\.(png|jpe?g|webp)$/i.test(file.name)) return error('portrait', msg('portrait_error'), 2);
        return true;
    }
    function validatePublish() {
        if (!field('upload_to_moodle').checked) return true;
        if (course.disabled || !course.value) return error('moodle_course_id', msg('course_error'), 3);
        if (field('moodle_deploy_mode').value === 'create') {
            if (section.disabled || section.value === '') return error('moodle_section_num', msg('section_error'), 3);
        } else if (tracker.disabled || !tracker.value) return error('moodle_videotracker_cmid', msg('tracker_error'), 3);
        return true;
    }
    function updateSummary() {
        app.querySelectorAll('[data-lecture-summary]').forEach(el => {
            const name = el.dataset.lectureSummary;
            const input = field(name);
            if (input instanceof HTMLSelectElement) el.textContent = input.selectedOptions[0]?.textContent || msg('none');
            else if (name === 'portrait' || name === 'reference_files') el.textContent = [...input.files].map(file => file.name).join(', ') || msg('none');
            else if (input instanceof HTMLInputElement && input.type === 'checkbox') el.textContent = msg(input.checked ? 'enabled' : 'disabled');
            else if (name === 'web_search_enabled') el.textContent = msg(input.value === 'true' ? 'search_web' : 'search_knowledge');
            else if (name === 'reference_mode') el.textContent = form.querySelector('input[name="reference_mode"]:checked').nextElementSibling.querySelector('strong').textContent;
            else el.textContent = input.value.trim() || msg('none');
        });
    }
    function saveDraft() {
        try {
            const values = Object.fromEntries(savedFields.map(name => {
                const input = field(name);
                if (input instanceof HTMLInputElement && input.type === 'checkbox') return [name, input.checked];
                return [name, remoteFields.has(name) && input.disabled ? restored[name] || '' : input.value];
            }));
            const references = [...referenceInput.files].map(file => file.name);
            const portrait = portraitInput.files[0]?.name;
            localStorage.setItem(draftKey, JSON.stringify({values, step, visited, references: references.length ? references : previousReferences, portrait: portrait || previousPortrait}));
            if (values.title || values.topic) document.getElementById('lectureDraftStatus').textContent = msg('draft_saved');
        } catch (_) { /* Storage is optional; file bytes and secrets are never persisted. */ }
    }
    function showStep(value, focus = true, persist = true) {
        step = value;
        visited = Math.max(value, visited);
        app.querySelectorAll('[data-lecture-panel]').forEach(panel => { panel.hidden = Number(panel.dataset.lecturePanel) !== step; });
        stepButtons.forEach(el => {
            const number = Number(el.dataset.lectureStep);
            const complete = number < visited && number !== step;
            el.classList.toggle('is-current', number === step);
            el.classList.toggle('is-completed', complete);
            el.disabled = number > visited || submitting;
            if (number === step) el.setAttribute('aria-current','step'); else el.removeAttribute('aria-current');
            el.querySelector('.tb-step-digit').hidden = complete;
            el.querySelector('.tb-step-check').hidden = !complete;
        });
        document.getElementById('lecturePrevious').hidden = step === 1;
        document.getElementById('lectureReturnList').hidden = step !== 1;
        label.textContent = msg(step === 3 ? 'submit' : 'next');
        button.querySelector('.tb-icon').hidden = step === 3;
        status.hidden = true;
        updateSummary();
        if (persist) saveDraft();
        if (step === 3 && field('upload_to_moodle').checked && !coursesLoaded && !coursesLoading) loadCourses();
        if (focus) {
            document.getElementById('lectureStep' + step + 'Title').focus({preventScroll: true});
            app.scrollIntoView({behavior: reducedMotion ? 'instant' : 'smooth', block: 'start'});
        }
    }
    function move(target) {
        if (submitting || target < 1 || target > visited) return;
        if (target > step && (!validatePlanning() || (target === 3 && !validateProduction()))) return;
        showStep(target);
    }
    try {
        const draft = JSON.parse(localStorage.getItem(draftKey) || 'null');
        if (draft?.values) {
            restored = draft.values;
            savedFields.forEach(name => {
                if (remoteFields.has(name)) return;
                const input = field(name), value = restored[name];
                if (input instanceof HTMLInputElement && input.type === 'checkbox') { if (typeof value === 'boolean') input.checked = value; return; }
                if (typeof value !== 'string') return;
                if (input instanceof HTMLSelectElement && ![...input.options].some(option => option.value === value)) return;
                if (name === 'web_search_enabled' && !['true','false'].includes(value)) return;
                if (name === 'reference_mode' && !['rag','full'].includes(value)) return;
                if (name === 'moodle_deploy_mode' && !['create','existing'].includes(value)) return;
                input.value = value;
            });
            visited = Math.min(3, Math.max(1, Number(draft.visited) || 1));
            step = Math.min(visited, Math.max(1, Number(draft.step) || 1));
            previousReferences = Array.isArray(draft.references) ? draft.references.filter(x => typeof x === 'string') : [];
            previousPortrait = typeof draft.portrait === 'string' ? draft.portrait : '';
        }
    } catch (_) { /* Ignore unavailable or malformed local drafts. */ }
    if (app.dataset.requestedCourse) restored.moodle_course_id = app.dataset.requestedCourse;
    showStep(step, false, false);
    if (field('title').value || field('topic').value) {
        document.getElementById('lectureDraftStatus').textContent = msg('draft_restored');
        if (previousReferences.length || previousPortrait) feedback('info', msg('files_reselect'));
    }
    stepButtons.forEach(el => el.addEventListener('click', () => move(Number(el.dataset.lectureStep))));
    app.querySelectorAll('[data-lecture-edit]').forEach(el => el.addEventListener('click', () => move(Number(el.dataset.lectureEdit))));
    document.getElementById('lecturePrevious').addEventListener('click', () => move(step - 1));
    form.addEventListener('input', event => {
        if (submitting) return;
        clearError(event.target.name);
        status.hidden = true;
        clearTimeout(draftTimer);
        draftTimer = setTimeout(saveDraft, 250);
    });
    form.addEventListener('change', () => { if (!submitting) { updateSummary(); saveDraft(); } });
    function updateSearch() {
        document.getElementById('lectureSearchHint').textContent = msg(field('web_search_enabled').value === 'true' ? 'search_enabled_help' : 'search_help');
    }
    form.querySelectorAll('[name="web_search_enabled"]').forEach(input => input.addEventListener('change', updateSearch));
    updateSearch();
    function updateFormat() {
        const minutes = Number(field('target_duration_minutes').value);
        const slides = Number(field('target_slide_count').value);
        document.getElementById('lectureFormatHint').textContent = `${msg('selected')} ${slides}${msg('slide_unit')} · ${minutes}${msg('minute_unit')} ${msg('average')} ${(minutes/slides).toFixed(1)}${msg('per_slide_tail')}`;
    }
    field('target_duration_minutes').addEventListener('change', updateFormat);
    field('target_slide_count').addEventListener('change', updateFormat);
    updateFormat();
    referenceInput.addEventListener('change', () => {
        previousReferences = [];
        const names = [...referenceInput.files].map(file => file.name);
        document.getElementById('referenceFilesHint').textContent = names.length ? names.length + msg('files_selected') + ' ' + names.join(', ') : msg('reference_limit');
    });
    portraitInput.addEventListener('change', () => {
        previousPortrait = '';
        if (portraitUrl) URL.revokeObjectURL(portraitUrl);
        const file = portraitInput.files[0];
        const preview = document.getElementById('portraitPreview');
        preview.hidden = !file;
        document.getElementById('portraitPlaceholder').hidden = Boolean(file);
        if (!file) { preview.removeAttribute('src'); return; }
        portraitUrl = URL.createObjectURL(file);
        preview.src = portraitUrl;
    });
    function connectionState(error, text) {
        const el = document.getElementById('moodleConnectionState');
        el.hidden = false;
        el.classList.toggle('tb-notice--error', error);
        el.classList.toggle('tb-notice--success', !error);
        el.textContent = text;
    }
    function option(select, value, text) { select.add(new Option(text, String(value))); }
    function placeholder(select, text) { select.replaceChildren(new Option(text, '')); select.disabled = true; }
    async function data(url, controller, failure) {
        const response = await fetch(url, {cache:'no-store', headers:{Accept:'application/json'}, signal:controller.signal});
        const body = await response.json();
        if (!response.ok || response.redirected) throw new Error(typeof body.message === 'string' ? body.message : typeof body.detail === 'string' ? body.detail : msg(failure));
        return body;
    }
    async function loadCourses() {
        if (submitting) return;
        courseController?.abort();
        courseController = new AbortController();
        const controller = courseController;
        const desired = course.value || restored.moodle_course_id || '';
        coursesLoading = true;
        placeholder(course, msg('moodle_check'));
        try {
            const result = await data('/api/moodle/courses', controller, 'course_load_failed');
            if (controller.signal.aborted) return;
            course.replaceChildren(new Option(msg('select_course'), ''));
            (result.courses || []).forEach(item => option(course, item.id, `${item.displayname || item.fullname} (${item.shortname || item.id})`));
            course.disabled = false;
            coursesLoaded = true;
            document.getElementById('courseStatus').textContent = (result.courses || []).length + msg('courses_loaded');
            connectionState(false, msg('moodle_ok'));
            if ([...course.options].some(item => item.value === desired)) { course.value = desired; if (desired) await courseChanged(false); }
        } catch (error) {
            if (error.name !== 'AbortError') { placeholder(course, msg('moodle_check')); connectionState(true, error.message || msg('moodle_failed')); }
        } finally { if (controller === courseController) coursesLoading = false; }
    }
    async function loadSections(courseId) {
        sectionController?.abort();
        sectionController = new AbortController();
        const controller = sectionController;
        placeholder(section, courseId ? msg('sections_loading') : msg('select_course_first'));
        if (!courseId) return;
        try {
            const result = await data(`/api/moodle/courses/${encodeURIComponent(courseId)}/sections`, controller, 'sections_failed');
            if (controller.signal.aborted || course.value !== courseId) return;
            section.replaceChildren();
            (result.sections || []).forEach(item => option(section, item.section, `${item.section}. ${item.name}`));
            section.disabled = !(result.sections || []).length;
            if ([...section.options].some(item => item.value === restored.moodle_section_num)) section.value = restored.moodle_section_num;
            document.getElementById('sectionStatus').textContent = (result.sections || []).length + msg('sections_loaded');
        } catch (error) { if (error.name !== 'AbortError') document.getElementById('sectionStatus').textContent = error.message || msg('sections_failed'); }
    }
    async function loadTrackers(courseId) {
        trackerController?.abort();
        trackerController = new AbortController();
        const controller = trackerController;
        placeholder(tracker, courseId ? msg('trackers_loading') : msg('select_course_first'));
        if (!courseId) return;
        try {
            const result = await data(`/api/moodle/courses/${encodeURIComponent(courseId)}/videotrackers`, controller, 'trackers_failed');
            if (controller.signal.aborted || course.value !== courseId) return;
            tracker.replaceChildren(new Option(msg('select_tracker'), ''));
            (result.videotrackers || []).forEach(item => option(tracker, item.cmid, `${item.name} · CMID ${item.cmid}`));
            tracker.disabled = !(result.videotrackers || []).length;
            if ([...tracker.options].some(item => item.value === restored.moodle_videotracker_cmid)) tracker.value = restored.moodle_videotracker_cmid;
            document.getElementById('trackerStatus').textContent = (result.videotrackers || []).length ? result.videotrackers.length + msg('trackers_count') : msg('no_trackers');
        } catch (error) { if (error.name !== 'AbortError') document.getElementById('trackerStatus').textContent = error.message || msg('trackers_failed'); }
    }
    async function courseChanged(clear = true) {
        if (clear) { restored.moodle_section_num = ''; restored.moodle_videotracker_cmid = ''; }
        trackerController?.abort();
        placeholder(tracker, msg('select_course_first'));
        const id = course.value;
        await Promise.allSettled([loadSections(id), field('moodle_deploy_mode').value === 'existing' ? loadTrackers(id) : Promise.resolve()]);
        if (!submitting) saveDraft();
    }
    course.addEventListener('change', () => courseChanged());
    document.getElementById('reloadCourses').addEventListener('click', loadCourses);
    function updateDeployMode() {
        const existing = field('moodle_deploy_mode').value === 'existing';
        document.getElementById('existingTrackerArea').hidden = !existing;
        if (existing && course.value) loadTrackers(course.value);
    }
    form.querySelectorAll('[name="moodle_deploy_mode"]').forEach(input => input.addEventListener('change', updateDeployMode));
    function updatePublish() {
        document.getElementById('lectureMoodleFields').hidden = !field('upload_to_moodle').checked;
        if (step === 3 && field('upload_to_moodle').checked && !coursesLoaded && !coursesLoading) loadCourses();
    }
    field('upload_to_moodle').addEventListener('change', updatePublish);
    updatePublish();
    updateDeployMode();
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (submitting || !validatePlanning()) return;
        if (step === 1) { showStep(2); return; }
        if (!validateProduction()) return;
        if (step === 2) { showStep(3); return; }
        if (!validatePublish()) return;
        const body = new FormData(form);
        submitting = true;
        saveDraft();
        const controls = [...form.querySelectorAll('button,input,select,textarea'), ...stepButtons];
        const disabled = controls.map(input => input.disabled);
        submissionControls = controls;
        submissionDisabled = disabled;
        courseController?.abort(); sectionController?.abort(); trackerController?.abort();
        controls.forEach(input => { input.disabled = true; });
        button.querySelector('.tb-spinner').hidden = false;
        label.textContent = msg('submitting');
        feedback('working', msg('preparing'));
        try {
            const response = await fetch('/lectures?ajax=1', {method:'POST', body, headers:{Accept:'application/json'}});
            let result = {};
            try { result = await response.json(); } catch (_) { /* Report a generic HTTP error. */ }
            if (!response.ok || response.redirected) throw new Error(typeof result.detail === 'string' ? result.detail : result.error || msg('submit_failed'));
            if (!Number.isInteger(result.id) || result.id < 1) throw new Error(msg('submit_failed'));
            clearTimeout(draftTimer);
            try { localStorage.removeItem(draftKey); } catch (_) { /* optional storage */ }
            feedback('success', `“${result.title}” ${msg('started_tail')}`);
            location.assign('/lectures/' + result.id);
        } catch (error) {
            submitting = false;
            controls.forEach((input, index) => { input.disabled = disabled[index]; });
            button.querySelector('.tb-spinner').hidden = true;
            label.textContent = msg('submit');
            feedback('error', error.message || msg('submit_failed'));
            button.focus({preventScroll: true});
        }
    });
    window.addEventListener('pagehide', () => {
        if (portraitUrl) URL.revokeObjectURL(portraitUrl);
        courseController?.abort(); sectionController?.abort(); trackerController?.abort();
        if (!submitting) { clearTimeout(draftTimer); saveDraft(); }
    });
    window.addEventListener('pageshow', event => {
        if (!event.persisted) return;
        submitting = false;
        submissionControls.forEach((input, index) => { input.disabled = submissionDisabled[index]; });
        button.querySelector('.tb-spinner').hidden = true;
        showStep(step, false, false);
        const file = portraitInput.files[0];
        if (file) {
            portraitUrl = URL.createObjectURL(file);
            document.getElementById('portraitPreview').src = portraitUrl;
        }
        coursesLoading = false;
        if (step === 3 && field('upload_to_moodle').checked && !coursesLoaded) loadCourses();
    });
})();

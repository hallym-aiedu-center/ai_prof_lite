/* Switch mounted account panels; credentials never enter browser storage. */
(() => {
    'use strict';
    const root = document.getElementById('account-settings');
    if (!root) return;
    const tabs = Array.from(root.querySelectorAll('[data-account-tab]'));
    const panels = Array.from(root.querySelectorAll('[data-account-panel]'));
    const valid = name => tabs.some(tab => tab.dataset.accountTab === name);
    const show = name => {
        name = valid(name) ? name : 'profile';
        tabs.forEach(tab => {
            const active = tab.dataset.accountTab === name;
            tab.classList.toggle('is-active', active);
            tab.setAttribute('aria-selected', String(active));
            tab.tabIndex = active ? 0 : -1;
        });
        panels.forEach(panel => { panel.hidden = panel.dataset.accountPanel !== name; });
    };
    const updateLocation = (name, push = true) => {
        const url = new URL(window.location.href);
        url.pathname = '/settings/profile';
        url.searchParams.set('tab', name);
        if (push) ['saved', 'removed', 'delete_failed'].forEach(key => url.searchParams.delete(key));
        url.hash = '';
        window.history[push ? 'pushState' : 'replaceState'](null, '', url.pathname + url.search);
    };
    const navigate = (event, name) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0) return;
        event.preventDefault();
        show(name);
        updateLocation(name);
    };
    tabs.forEach((tab, index) => {
        tab.addEventListener('click', event => navigate(event, tab.dataset.accountTab));
        tab.addEventListener('keydown', event => {
            let next = index;
            if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
            else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
            else if (event.key === 'Home') next = 0;
            else if (event.key === 'End') next = tabs.length - 1;
            else if (event.key === ' ') { event.preventDefault(); tab.click(); return; }
            else return;
            event.preventDefault();
            tabs[next].focus();
            tabs[next].click();
        });
    });
    const initial = valid(root.dataset.initialTab) ? root.dataset.initialTab : 'profile';
    show(initial);
    // Failed credential submissions render this same centre at the old POST URL.
    updateLocation(initial, false);
    window.addEventListener('popstate', () => show(new URL(window.location.href).searchParams.get('tab')));
})();

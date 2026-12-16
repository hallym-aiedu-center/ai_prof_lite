/* Lecture outputs, web sources, and slide review stay mounted between tabs. */
(() => {
    const root = document.getElementById('lecture-detail');
    if (!root) return;

    const tabs = Array.from(root.querySelectorAll('[data-lecture-tab]'));
    const panels = Array.from(root.querySelectorAll('[data-lecture-panel]'));
    if (!tabs.length || !panels.length) return;

    const showTab = (name) => {
        if (!tabs.some(tab => tab.dataset.lectureTab === name)) return;
        tabs.forEach(tab => {
            const active = tab.dataset.lectureTab === name;
            tab.classList.toggle('is-active', active);
            tab.setAttribute('aria-selected', String(active));
            tab.tabIndex = active ? 0 : -1;
        });
        panels.forEach(panel => {
            panel.hidden = panel.dataset.lecturePanel !== name;
        });
    };

    const applyLocation = () => {
        const target = document.getElementById(window.location.hash.slice(1));
        const panel = target?.closest('[data-lecture-panel]');
        showTab(panel && root.contains(panel) ? panel.dataset.lecturePanel : root.dataset.initialTab);
    };
    applyLocation();
    window.addEventListener('hashchange', applyLocation);

    tabs.forEach((tab, index) => {
        tab.addEventListener('click', () => {
            showTab(tab.dataset.lectureTab);
            const panelId = tab.getAttribute('aria-controls');
            window.history.replaceState(null, '', `#${panelId}`);
        });
        tab.addEventListener('keydown', event => {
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
    });
})();

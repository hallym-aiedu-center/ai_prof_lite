/* Canvas connection views and setup guide drawer; existing forms stay mounted. */
(() => {
    const root = document.getElementById("lti-settings");
    if (!root) return;

    const tabs = Array.from(root.querySelectorAll("[data-lti-tab]"));
    const panels = Array.from(root.querySelectorAll("[data-lti-panel]"));
    const drawer = document.getElementById("lti-guide-drawer");
    const guideTrigger = document.getElementById("lti-guide-trigger");
    if (tabs.length !== 2 || panels.length !== 2 || !drawer || !guideTrigger) return;

    const showView = (name) => {
        tabs.forEach((tab) => {
            const active = tab.dataset.ltiTab === name;
            tab.classList.toggle("is-active", active);
            tab.setAttribute("aria-selected", String(active));
            tab.tabIndex = active ? 0 : -1;
        });
        panels.forEach((panel) => {
            panel.hidden = panel.dataset.ltiPanel !== name;
        });
        const summary = root.querySelector('[data-connections-summary]');
        if (summary) summary.hidden = name !== 'connections';
    };

    // Preserve creation/edit links and the server's validation-error view.
    const applyLocation = () => {
        const name = window.location.hash === "#lti-edit-form" ? "editor"
            : window.location.hash === "#lti-panel-connections" ? "connections"
            : root.dataset.initialTab === "editor" ? "editor" : "connections";
        showView(name);
    };
    applyLocation();
    root.classList.add("is-enhanced");
    root.querySelectorAll('[data-lti-create]').forEach(link => link.addEventListener('click', event => {
        const destination = new URL(link.href, window.location.href);
        if (destination.search !== window.location.search || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0) return;
        event.preventDefault();
        window.history.pushState(null, '', '#lti-edit-form');
        showView('editor');
        document.getElementById('display_name').focus();
    }));
    window.addEventListener("hashchange", applyLocation);
    window.addEventListener("popstate", applyLocation);
    tabs.forEach((tab, index) => {
        tab.addEventListener("click", (event) => {
            if (tab.tagName === "A") {
                const destination = new URL(tab.href, window.location.href);
                // From an edit URL, use the existing link to load a fresh creation form.
                if (destination.pathname !== window.location.pathname ||
                    destination.search !== window.location.search ||
                    event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0) return;
                event.preventDefault();
            }
            const name = tab.dataset.ltiTab;
            const hash = name === "editor" ? "#lti-edit-form" : "#lti-panel-connections";
            if (window.location.hash !== hash) window.history.pushState(null, "", hash);
            showView(name);
        });
        tab.addEventListener("keydown", (event) => {
            let next = index;
            if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
            else if (event.key === "ArrowLeft") next = (index + tabs.length - 1) % tabs.length;
            else if (event.key === "Home") next = 0;
            else if (event.key === "End") next = tabs.length - 1;
            else if (event.key === " " && tab.tagName === "A") {
                event.preventDefault();
                tab.click();
                return;
            } else return;
            event.preventDefault();
            tabs[next].focus();
            tabs[next].click();
        });
    });

    let returnFocus = null;
    guideTrigger.addEventListener("click", () => {
        if (drawer.open) return;
        returnFocus = document.activeElement;
        drawer.showModal();
        guideTrigger.setAttribute("aria-expanded", "true");
        document.body.classList.add("lti-guide-open");
    });
    drawer.querySelector("[data-lti-guide-close]").addEventListener("click", () => drawer.close());
    drawer.addEventListener("click", (event) => {
        if (event.target !== drawer) return;
        const bounds = drawer.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right ||
            event.clientY < bounds.top || event.clientY > bounds.bottom) drawer.close();
    });
    // Native dialog supplies Escape, focus trapping and an inert background.
    drawer.addEventListener("close", () => {
        guideTrigger.setAttribute("aria-expanded", "false");
        document.body.classList.remove("lti-guide-open");
        if (returnFocus instanceof HTMLElement && returnFocus.isConnected) returnFocus.focus();
    });
})();

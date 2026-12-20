/* Always cancel link navigation before the asynchronous availability check. */
(() => {
    const root = document.getElementById('lecture-detail');
    if (!root) return;
    const dialog = root.querySelector('#artifact-alert');
    if (!dialog) return;
    const title = dialog.querySelector('#artifact-alert-title');
    const message = dialog.querySelector('#artifact-alert-message');
    let checking = false;
    let trigger = null;

    function showNotice(kind, link) {
        const heading = dialog.dataset[kind + 'Title'];
        const description = dialog.dataset[kind + 'Message'];
        title.textContent = heading;
        message.textContent = description;
        trigger = link;
        if (typeof dialog.showModal === 'function') {
            if (!dialog.open) dialog.showModal();
        } else {
            window.alert(heading + '\n' + description);
            link.focus();
        }
    }

    dialog.addEventListener('close', () => {
        if (trigger) trigger.focus();
        trigger = null;
    });

    root.addEventListener('click', async (event) => {
        const link = event.target.closest('a[data-artifact-kind]');
        if (!link || !root.contains(link)) return;
        event.preventDefault();
        if (checking || dialog.open) return;
        checking = true;
        link.setAttribute('aria-busy', 'true');
        try {
            const response = await fetch(root.dataset.statusUrl, {
                cache: 'no-store',
                credentials: 'same-origin',
                headers: {Accept: 'application/json'},
                ...(typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function'
                    ? {signal: AbortSignal.timeout(10000)} : {}),
            });
            if (!response.ok) throw new Error('Status unavailable');
            const status = await response.json();
            if (!status.artifacts || typeof status.artifacts[link.dataset.artifactKind] !== 'boolean') {
                throw new Error('Invalid artifact status');
            }
            if (status.artifacts[link.dataset.artifactKind]) {
                // The server sends the attachment; no download is attempted for missing files.
                window.location.assign(link.href);
            } else {
                const terminal = status.completed || status.failed || status.cancelled;
                showNotice(terminal ? 'unavailable' : 'pending', link);
            }
        } catch (_) {
            showNotice('error', link);
        } finally {
            checking = false;
            link.removeAttribute('aria-busy');
        }
    });
})();

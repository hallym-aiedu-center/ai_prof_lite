/* Refresh only auto-discovered link/status panels; leave forms and tabs mounted. */
(() => {
    const root = document.getElementById("lti-settings");
    if (!root?.dataset.canvasSyncUrl) return;
    let timer;
    let busy = false;
    let stopped = false;
    const schedule = () => {
        clearTimeout(timer);
        if (!stopped && root.querySelector('[data-canvas-sync-status][data-connected="true"]')) {
            timer = setTimeout(refresh, 10000);
        }
    };
    const refresh = async () => {
        const panel = document.getElementById("lti-panel-connections");
        if (busy || document.hidden || panel?.hidden) { schedule(); return; }
        busy = true;
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
            const response = await fetch(root.dataset.canvasSyncUrl, {
                credentials: "same-origin", cache: "no-store", signal: controller.signal,
            });
            if (response.status === 401) { stopped = true; return; }
            if (!response.ok) return;
            const fragment = new DOMParser().parseFromString(await response.text(), "text/html");
            for (const selector of ["[data-canvas-sync-status]", "[data-canvas-courses]"]) {
                const attribute = selector.slice(1, -1);
                fragment.querySelectorAll(selector).forEach((replacement) => {
                    const existing = Array.from(root.querySelectorAll(selector)).find(
                        (node) => node.getAttribute(attribute) === replacement.getAttribute(attribute));
                    if (!existing || existing.outerHTML === replacement.outerHTML || existing.contains(document.activeElement)) return;
                    const scroll = existing.querySelector(".lti-linked-course-list")?.scrollTop;
                    const closed = new Set(Array.from(existing.querySelectorAll("[data-lti-course-id]")).filter(
                        (node) => !node.querySelector("details")?.open).map((node) => node.dataset.ltiCourseId));
                    replacement.querySelectorAll("[data-lti-course-id]").forEach((node) => {
                        if (closed.has(node.dataset.ltiCourseId)) node.querySelector("details").open = false;
                    });
                    existing.replaceWith(replacement);
                    const list = replacement.querySelector(".lti-linked-course-list");
                    if (list && scroll !== undefined) list.scrollTop = scroll;
                });
            }
            root.dispatchEvent(new Event('canvas:refreshed'));
        } catch (_) {
            // Retry after a temporary connection error; retain the displayed data.
        } finally {
            clearTimeout(timeout);
            busy = false;
            schedule();
        }
    };
    document.addEventListener("visibilitychange", () => { if (!document.hidden) schedule(); });
    window.addEventListener("pagehide", () => clearTimeout(timer));
    window.addEventListener("pageshow", schedule);
    schedule();
})();

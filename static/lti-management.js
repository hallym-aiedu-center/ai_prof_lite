/* Manage the existing connection rows; authentication and forms remain intact. */
(() => {
    'use strict';
    const root = document.getElementById('lti-settings');
    const container = document.getElementById('lti-connection-list');
    if (!root || !container) return;
    const items = Array.from(container.children);
    const list = new ManagementLists.List({prefix: 'lti-connection',
        key: item => item.dataset.connectionId,
        searchValue: item => item.dataset.connectionSearch,
        dateValue: item => item.dataset.connectionUpdated,
        filterValue: item => item.dataset.connectionPlatform || 'canvas',
    });
    const refresh = () => {
        let courses = 0;
        items.forEach(item => {
            const count = item.querySelectorAll('[data-lti-course-id]').length;
            item.querySelector('[data-connection-course-count]').textContent = String(count);
            courses += count;
        });
        document.getElementById('lti-summary-courses').textContent = String(courses);
        list.setItems(items);
    };
    root.querySelectorAll('[data-management-kst]').forEach(node => {
        node.textContent = ManagementLists.kst(node.getAttribute('datetime'));
    });
    root.addEventListener('canvas:refreshed', refresh);
    refresh();
})();

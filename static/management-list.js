/* Shared, local filtering/paging of existing management data. No API mutations. */
(() => {
    'use strict';
    const normalize = value => String(value ?? '').trim().toLocaleLowerCase();
    // SQLite CURRENT_TIMESTAMP is UTC. Explicit offsets are respected as supplied.
    const timestamp = value => {
        let raw = String(value ?? '').trim().replace(' ', 'T');
        if (!raw) return NaN;
        if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) raw += 'T00:00:00';
        if (!/(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) raw += 'Z';
        return Date.parse(raw);
    };
    const formatter = new Intl.DateTimeFormat('sv-SE', {
        timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
    });
    const kst = value => {
        const date = timestamp(value);
        return Number.isFinite(date) ? formatter.format(date) : '—';
    };
    function selectPage(items, {query = '', filter = '', page = 1, pageSize = 10,
        key = item => item.id, searchValue = item => item.title,
        filterValue = item => item.status, dateValue = item => item.created_at} = {}) {
        const unique = Array.from(new Map(items.map(item => [String(key(item)), item])).values());
        // Stable ties retain the API order; refreshing never duplicates identities.
        unique.sort((a, b) => (timestamp(dateValue(b)) || 0) - (timestamp(dateValue(a)) || 0));
        const term = normalize(query);
        const filtered = unique.filter(item => (!term || normalize(searchValue(item)).includes(term)) &&
            (!filter || String(filterValue(item)) === filter));
        const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
        const current = Math.min(pages, Math.max(1, Number(page) || 1));
        return {all: unique, filtered, pages, page: current,
            visible: filtered.slice((current - 1) * pageSize, current * pageSize)};
    }
    class List {
        constructor(options) {
            this.options = options;
            this.prefix = options.prefix;
            this.items = [];
            this.page = 1;
            this.visible = [];
            this.node = suffix => document.getElementById(this.prefix + '-' + suffix);
            this.search = this.node('search');
            this.filter = this.node('filter');
            this.container = this.node('list');
            this.root = this.node('manager');
            this.i18n = JSON.parse(this.root?.dataset.listI18n || '{}');
            this.search?.addEventListener('input', () => { this.page = 1; this.render(); });
            this.filter?.addEventListener('change', () => { this.page = 1; this.render(); });
            this.node('clear')?.addEventListener('click', () => {
                if (this.search) this.search.value = '';
                if (this.filter) this.filter.value = '';
                this.page = 1;
                this.render();
                this.search?.focus();
            });
            this.node('previous')?.addEventListener('click', () => this.go(this.page - 1));
            this.node('next')?.addEventListener('click', () => this.go(this.page + 1));
        }
        translate(key, values = {}) {
            return Object.entries(values).reduce((s, [name, value]) => s.replaceAll('{' + name + '}', String(value)), this.i18n[key] || key);
        }
        setItems(items, {reset = false} = {}) {
            this.items = items;
            if (reset) this.page = 1;
            this.setLoading(false);
            this.render();
        }
        setLoading(loading) {
            this.root?.setAttribute('aria-busy', String(loading));
            const node = this.node('loading');
            if (node) node.hidden = !loading;
            if (loading) {
                for (const suffix of ['empty', 'no-results']) {
                    const empty = this.node(suffix);
                    if (empty) empty.hidden = true;
                }
            }
        }
        go(page) {
            this.page = page;
            this.render();
            this.container.scrollIntoView({block: 'nearest', behavior: 'smooth'});
        }
        render() {
            const result = selectPage(this.items, {...this.options, page: this.page,
                query: this.search?.value || '', filter: this.filter?.value || ''});
            this.page = result.page;
            this.visible = result.visible;
            if (this.options.renderItem) {
                this.container.replaceChildren(...this.visible.map(this.options.renderItem));
            } else {
                // Keep connection forms mounted so paging and filters preserve edits.
                if (result.all.some((item, index) => this.container.children[index] !== item)) {
                    result.all.forEach(item => this.container.append(item));
                }
                const visible = new Set(this.visible);
                this.items.forEach(item => { item.hidden = !visible.has(item); });
            }
            const empty = this.node('empty'), noResults = this.node('no-results');
            if (empty) empty.hidden = result.all.length !== 0;
            if (noResults) noResults.hidden = !result.all.length || result.filtered.length !== 0;
            const results = this.node('results');
            if (results) results.textContent = this.translate('results', {count: result.filtered.length});
            const pagination = this.node('pagination');
            if (pagination) pagination.hidden = result.pages <= 1;
            const label = this.node('page-label');
            if (label) label.textContent = this.translate('page_of', {page: this.page, pages: result.pages});
            if (this.node('previous')) this.node('previous').disabled = this.page <= 1;
            if (this.node('next')) this.node('next').disabled = this.page >= result.pages;
            const numbers = this.node('pages');
            if (numbers) {
                const start = Math.max(1, Math.min(this.page - 2, result.pages - 4));
                const pages = new Set([1, ...Array.from({length: Math.min(5, result.pages)}, (_, i) => start + i), result.pages]);
                numbers.replaceChildren(...Array.from(pages).sort((a, b) => a - b).map(page => {
                    const button = document.createElement('button');
                    button.type = 'button'; button.textContent = String(page);
                    button.className = 'mg-page' + (page === this.page ? ' is-current' : '');
                    if (page === this.page) button.setAttribute('aria-current', 'page');
                    button.setAttribute('aria-label', this.translate('page', {page}));
                    button.addEventListener('click', () => {
                        this.go(page);
                        // Rendering replaced the clicked button; restore keyboard focus.
                        const current = Array.from(numbers.children).find(node => node.textContent === String(page));
                        current?.focus();
                    });
                    return button;
                }));
            }
            this.options.onRender?.(result);
        }
    }
    globalThis.ManagementLists = {List, selectPage, kst, timestamp};
})();

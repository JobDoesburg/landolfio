(function () {
    'use strict';

    const {element, joinNumber, onSettle} = window.landolfio;

    /* Status forms */

    function updateStatusForm(form) {
        const select = form.querySelector('[name=new_status]');
        if (!select) return;
        const option = select.options ? select.options[select.selectedIndex] : select;
        const location = form.querySelector('[data-status-location]');
        const moneybird = form.querySelector('[data-status-moneybird]');
        if (location) {
            location.hidden = option.dataset.hasLocation === 'false';
            location.querySelectorAll('select, input').forEach(input => {
                input.disabled = location.hidden;
            });
        }
        if (moneybird) {
            moneybird.hidden = option.dataset.isDisposal !== 'true';
            moneybird.querySelector('input').disabled = moneybird.hidden;
        }
    }

    function initStatusForms() {
        const updateAll = () => document.querySelectorAll('[data-status-form]').forEach(updateStatusForm);
        document.addEventListener('change', event => {
            const form = event.target.name === 'new_status' && event.target.closest('[data-status-form]');
            if (form) updateStatusForm(form);
        });
        onSettle(updateAll);
        updateAll();
    }

    /* Panels that can be edited */

    document.addEventListener('click', event => {
        const button = event.target.closest('[data-edit-toggle]');
        if (!button) return;
        const panel = button.closest('.panel');
        if (panel.dataset.changed) {
            window.location.reload();
            return;
        }
        const icon = button.querySelector('i');
        const label = button.querySelector('span');
        button.dataset.edit = button.dataset.edit || label.textContent;
        button.dataset.icon = button.dataset.icon || icon.className;
        const editing = panel.classList.toggle('is-editing');
        label.textContent = editing ? button.dataset.done : button.dataset.edit;
        icon.className = editing ? 'fas fa-check me-2' : button.dataset.icon;
    });

    /* Find within a page */

    function initRowFilter(input) {
        const root = document.querySelector(input.dataset.filterRows);
        const rows = Array.from(root.querySelectorAll('[data-filter-text]'))
            .map(node => ({node: node, text: node.dataset.filterText.toLowerCase()}));
        const empty = root.querySelector('[data-filter-empty]');

        function update() {
            const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
            const number = joinNumber(input.value);
            rows.forEach(row => {
                row.node.hidden = !(number && row.text.includes(number)) && !words.every(word => row.text.includes(word));
            });
            const groups = Array.from(root.querySelectorAll('[data-filter-group]'));
            groups.forEach(group => {
                const count = group.querySelectorAll('[data-filter-text]:not([hidden])').length;
                group.hidden = count === 0;
                group.querySelector('[data-filter-count]').textContent = count;
                group.dataset.open = group.dataset.open || String(group.open);
                group.open = words.length > 0 || group.dataset.open === 'true';
            });
            empty.hidden = groups.length === 0 || groups.some(group => !group.hidden);
        }

        input.addEventListener('input', update);
        window.addEventListener('pageshow', update);
    }

    /* Photos */

    function initLightbox() {
        if (!window.Fancybox) return;
        Fancybox.bind('[data-fancybox]', {
            Hash: false,
            Toolbar: {
                display: {
                    left: ['infobar'],
                    middle: [],
                    right: ['iterateZoom', 'download', 'thumbs', 'close'],
                },
            },
        });
    }

    /* Requests */

    function initRequests() {
        document.body.addEventListener('htmx:beforeSwap', event => {
            const url = event.detail.xhr.responseURL;
            if (url && new URL(url).pathname !== event.detail.requestConfig.path.split('?')[0]) {
                event.detail.shouldSwap = false;
                window.location.reload();
            }
        });
        ['htmx:responseError', 'htmx:sendError', 'htmx:timeout'].forEach(name => {
            document.body.addEventListener(name, event => {
                const target = event.detail.elt.closest('[data-request-error]')
                    || event.detail.target.closest('[data-request-error]');
                if (!target) return;
                target.querySelectorAll('[data-loading], .request-error').forEach(node => node.remove());
                target.prepend(element('div', 'alert alert-warning request-error', target.dataset.requestError));
            });
        });
    }

    function initSubmits() {
        document.addEventListener('submit', event => {
            const form = event.target;
            if (event.defaultPrevented) return;
            if (form.dataset.confirm && !confirm(form.dataset.confirm)) {
                event.preventDefault();
                return;
            }
            if (form.method !== 'post' || form.target) return;
            if (form.dataset.submitted) {
                event.preventDefault();
                return;
            }
            form.dataset.submitted = 'true';
        });
        window.addEventListener('pageshow', () => {
            document.querySelectorAll('form[data-submitted]').forEach(form => delete form.dataset.submitted);
        });
    }

    /* Going back in the browser */

    function initMode() {
        const key = 'mode';
        const mode = document.body.dataset.mode;
        window.addEventListener('pageshow', event => {
            const [navigation] = performance.getEntriesByType('navigation');
            const isOld = event.persisted || (navigation && navigation.type === 'back_forward');
            if (isOld && localStorage.getItem(key) !== mode) {
                document.body.hidden = true;
                window.location.reload();
            } else {
                localStorage.setItem(key, mode);
            }
        });
    }

    /* Small things */

    function initKeyboard() {
        document.addEventListener('keydown', event => {
            if (event.target.closest('input, textarea, select, .modal') || event.ctrlKey || event.metaKey || event.altKey) return;
            if (event.key === '/') {
                event.preventDefault();
                document.querySelector('.app-search input').focus();
            }
            const direction = {ArrowLeft: 'prev', ArrowRight: 'next'}[event.key];
            const link = direction && !document.querySelector('.fancybox__container, .modal.show')
                && document.querySelector(`a[rel=${direction}][data-list-nav]`);
            if (link) link.click();
        });
    }

    document.addEventListener('focusin', event => {
        if (event.target.matches('[data-select-text]')) event.target.select();
    });
    document.addEventListener('click', event => {
        const button = event.target.closest('[data-copy]');
        if (!button) return;
        navigator.clipboard.writeText(button.dataset.copy).then(() => {
            button.querySelector('span').textContent = button.dataset.copied;
        });
    });
    document.addEventListener('change', event => {
        if (event.target.matches('[data-submit-on-change]')) event.target.form.requestSubmit();
    });

    initMode();
    document.addEventListener('DOMContentLoaded', () => {
        initStatusForms();
        initLightbox();
        initRequests();
        initSubmits();
        initKeyboard();
        const filter = document.querySelector('[data-filter-rows]');
        if (filter) initRowFilter(filter);
        const code = document.getElementById('scan-code');
        if (code) code.focus();
    });
})();

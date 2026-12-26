(function () {
    'use strict';

    const csrfToken = () => JSON.parse(document.body.getAttribute('hx-headers'))['X-CSRFToken'];

    function post(url, body) {
        return fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken()},
            body: body,
        }).then(response => {
            if (!response.ok) throw new Error(response.statusText);
            return response;
        });
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function onSettle(callback) {
        let timeout = null;
        document.body.addEventListener('htmx:afterSettle', () => {
            clearTimeout(timeout);
            timeout = setTimeout(callback, 0);
        });
    }

    /* Autocomplete */

    function renderSuggestionPhoto(suggestion) {
        if (suggestion.photo) {
            const image = element('img', 'suggestion-photo');
            image.src = suggestion.photo;
            image.alt = '';
            return image;
        }
        const placeholder = element('span', 'suggestion-photo photo-placeholder');
        placeholder.append(element('i', 'fas fa-image'));
        return placeholder;
    }

    function renderSuggestion(suggestion, showPhoto) {
        const row = element('div', 'suggestion');
        row.setAttribute('role', 'option');
        if (showPhoto) row.append(renderSuggestionPhoto(suggestion));
        const text = element('div', 'flex-grow-1');
        const name = element('div', 'fw-semibold', suggestion.name);
        if (suggestion.ownership) {
            const label = element('span', `ownership-label is-${suggestion.ownership.kind} ms-2`);
            label.append(element('i', `fas ${suggestion.ownership.icon}`), suggestion.ownership.label);
            name.append(label);
        }
        text.append(name);
        if (suggestion.description) {
            text.append(element('div', 'small text-secondary', suggestion.description));
        }
        row.append(text);
        if (suggestion.status) {
            const status = element('span', 'small text-secondary d-flex align-items-center gap-2');
            const dot = element('span', 'status-dot');
            dot.style.backgroundColor = suggestion.color;
            status.append(dot, suggestion.status);
            row.append(status);
        }
        return row;
    }

    function addPicked(input, suggestion) {
        const picker = input.closest('[data-picker]');
        const list = picker.querySelector('[data-picked]');
        input.value = '';
        input.setCustomValidity('');
        if (Array.from(list.querySelectorAll('input')).some(item => item.value === suggestion.id)) return;
        const chip = picker.querySelector('template').content.cloneNode(true);
        chip.querySelector('[data-name]').textContent = suggestion.name;
        chip.querySelector('input').value = suggestion.id;
        const photo = chip.querySelector('[data-photo]');
        if (photo) photo.append(renderSuggestionPhoto(suggestion));
        const description = chip.querySelector('[data-description]');
        if (description) {
            description.textContent = [suggestion.description, suggestion.status].filter(Boolean).join(' · ');
        }
        const price = chip.querySelector('[data-price]');
        if (price && 'pickPrice' in input.dataset) price.value = suggestion.price || '';
        list.append(chip);
        updatePicker(picker);
    }

    function updatePicker(picker) {
        const count = picker.querySelector('[data-picked]').children.length;
        const input = picker.querySelector('[data-next-placeholder]');
        if (input) input.placeholder = count ? input.dataset.nextPlaceholder : input.dataset.placeholder;
        const counter = picker.closest('form').querySelector('[data-picked-count]');
        if (counter) counter.textContent = count ? ` (${count})` : '';
        picker.dispatchEvent(new Event('picked', {bubbles: true}));
    }

    function initAutocomplete(input) {
        if (input.dataset.autocompleteReady) return;
        input.dataset.autocompleteReady = 'true';

        const kind = input.dataset.autocomplete;
        const url = document.body.dataset[kind + 'AutocompleteUrl'];
        const idInput = kind === 'contact'
            ? input.form.querySelector('[name=contact_id], [name=holder]')
            : null;
        const wrapper = input.parentElement;
        if (getComputedStyle(wrapper).position === 'static') wrapper.style.position = 'relative';
        let box = null;
        let suggestions = [];
        let selected = -1;
        let timeout = null;
        let requestId = 0;
        let enterPressed = false;
        let withoutResults = null;

        function close() {
            if (box) box.remove();
            box = null;
            suggestions = [];
            selected = -1;
        }

        function choose(suggestion) {
            close();
            if (kind === 'asset') {
                if (input.dataset.pick === 'add') {
                    addPicked(input, suggestion);
                } else if (input.dataset.pick === 'fill') {
                    input.value = suggestion.name;
                } else if (input.dataset.pick === 'submit') {
                    input.value = suggestion.name;
                    input.form.requestSubmit();
                } else {
                    window.location = suggestion.url;
                }
                return;
            }
            input.value = suggestion.name;
            input.setCustomValidity('');
            if (idInput) {
                idInput.value = suggestion.id;
                idInput.dispatchEvent(new Event('change', {bubbles: true}));
            }
        }

        function select(index) {
            if (!box) return;
            selected = (index + suggestions.length) % suggestions.length;
            Array.from(box.children).forEach((row, i) => {
                row.setAttribute('aria-selected', i === selected);
                if (i === selected) row.scrollIntoView({block: 'nearest'});
            });
        }

        function pickTyped() {
            const typed = input.value.trim().toLowerCase();
            const match = suggestions[selected]
                || suggestions.find(suggestion => suggestion.name.toLowerCase() === typed)
                || (suggestions.length === 1 && suggestions[0]);
            if (match) choose(match);
        }

        function show(results) {
            close();
            withoutResults = results.length ? null : input.value;
            if (!results.length && enterPressed && 'enterSubmits' in input.dataset) {
                input.form.requestSubmit();
            }
            if (!results.length || document.activeElement !== input) return;
            suggestions = results;
            box = element('div', 'suggestions');
            box.setAttribute('role', 'listbox');
            results.forEach(suggestion => {
                const row = renderSuggestion(suggestion, kind === 'asset');
                row.addEventListener('mousedown', event => {
                    event.preventDefault();
                    choose(suggestion);
                });
                box.append(row);
            });
            wrapper.append(box);
            if (enterPressed) pickTyped();
            enterPressed = false;
        }

        input.addEventListener('input', () => {
            enterPressed = false;
            if (idInput) idInput.value = '';
            if (input.dataset.invalid) {
                input.setCustomValidity(input.value.trim() ? input.dataset.invalid : '');
            }
            clearTimeout(timeout);
            const query = input.value.trim();
            const current = ++requestId;
            if (query.length < (kind === 'property' ? 1 : 2)) {
                close();
                return;
            }
            timeout = setTimeout(() => {
                const params = new URLSearchParams({q: query});
                if (input.dataset.propertyId) params.set('property_id', input.dataset.propertyId);
                fetch(url + '?' + params)
                    .then(response => response.json())
                    .then(results => {
                        if (current === requestId) show(results);
                    })
                    .catch(close);
            }, 200);
        });

        input.addEventListener('keydown', event => {
            if (event.key === 'Enter' && input.dataset.pick === 'add') {
                event.preventDefault();
                if ('enterSubmits' in input.dataset && (!input.value.trim() || input.value === withoutResults)) {
                    input.form.requestSubmit();
                    return;
                }
                enterPressed = !box;
                if (box) pickTyped();
                return;
            }
            if (!box) return;
            if (event.key === 'ArrowDown') {
                event.preventDefault();
                select(selected + 1);
            } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                select(selected - 1);
            } else if (event.key === 'Enter' && selected >= 0) {
                event.preventDefault();
                choose(suggestions[selected]);
            } else if (event.key === 'Escape') {
                close();
            }
        });

        input.addEventListener('blur', close);
        input.form.addEventListener('submit', () => {
            clearTimeout(timeout);
            requestId++;
            close();
        });
    }

    /* List filters */

    function initFilters(form) {
        const holderName = form.querySelector('[data-autocomplete=contact]');

        document.body.addEventListener('htmx:configRequest', event => {
            if (!event.detail.path.startsWith(form.getAttribute('hx-get'))) return;
            const data = event.detail.formData;
            new Set(Array.from(data.keys())).forEach(name => {
                const values = data.getAll(name).filter(Boolean);
                data.delete(name);
                values.forEach(value => data.append(name, value));
            });
        });

        if (holderName) {
            holderName.addEventListener('change', event => event.stopPropagation());
            holderName.addEventListener('input', () => {
                const holder = form.querySelector('[name=holder]');
                if (!holderName.value) holder.dispatchEvent(new Event('change', {bubbles: true}));
            });
        }

        document.addEventListener('click', event => {
            const chip = event.target.closest('.chip[data-name]');
            if (!chip) return;
            const inputs = Array.from(form.elements).filter(i => i.name === chip.dataset.name);
            const input = inputs.find(i => i.type !== 'checkbox' || i.value === chip.dataset.value);
            if (!input) return;
            event.preventDefault();
            if (input.type === 'checkbox') {
                input.checked = false;
            } else {
                input.value = '';
                if (input.name === 'holder' && holderName) holderName.value = '';
                if (input.name === 'q') document.querySelector('.app-search input').value = '';
            }
            input.dispatchEvent(new Event('change', {bubbles: true}));
        });
    }

    /* Selection */

    function initSelection(bar) {
        const key = 'selected-assets';
        const read = () => JSON.parse(sessionStorage.getItem(key) || '{}');
        const write = selection => sessionStorage.setItem(key, JSON.stringify(selection));

        if (bar.dataset.clear === 'true') sessionStorage.removeItem(key);

        function update() {
            const selection = read();
            const names = Object.values(selection);
            bar.hidden = names.length === 0;
            bar.querySelector('[data-selection-count]').textContent = names.length;
            document.querySelectorAll('[data-selection-names]').forEach(node => {
                node.textContent = names.slice(0, 30).join(', ') + (names.length > 30 ? ', …' : '');
            });
            document.querySelectorAll('[name=asset_ids]').forEach(input => {
                input.value = JSON.stringify(Object.keys(selection));
            });
            document.querySelectorAll('.select-asset').forEach(box => {
                box.checked = box.value in selection;
            });
        }

        document.addEventListener('change', event => {
            const target = event.target;
            if (!target.matches('.select-asset')) return;
            const selection = read();
            if (target.checked) {
                selection[target.value] = target.dataset.name;
            } else {
                delete selection[target.value];
            }
            write(selection);
            update();
        });

        document.addEventListener('click', event => {
            if (event.target.closest('[data-clear-selection]')) {
                sessionStorage.removeItem(key);
                update();
            }
            const all = event.target.closest('[data-select-all]');
            if (all) {
                fetch(all.dataset.selectAll)
                    .then(response => response.json())
                    .then(assets => {
                        write(Object.assign(read(), assets));
                        update();
                    });
            }
        });

        document.addEventListener('submit', event => {
            const next = event.target.querySelector('[name=next][data-current-url]');
            if (next) next.value = window.location.pathname + window.location.search;
        });

        onSettle(update);
        window.addEventListener('pageshow', update);
        update();
    }

    /* Endless list */

    function initList(list) {
        const toTop = () => list.parentElement.querySelector('[data-to-top]');
        const cards = () => Array.from(list.querySelectorAll('[data-page]'));
        const topOf = node => node.getBoundingClientRect().top;
        const scrollBy = distance => window.scrollBy({top: distance, behavior: 'instant'});
        const startsHere = () => !document.getElementById('list-previous');
        let timeout = null;
        let replaced = null;

        function firstVisible() {
            const top = document.querySelector('.app-nav').getBoundingClientRect().bottom;
            return cards().find(card => card.getBoundingClientRect().bottom > top);
        }

        function remember() {
            clearTimeout(timeout);
            timeout = null;
            const card = firstVisible();
            if (!card) return;
            const url = new URL(window.location);
            url.hash = '';
            url.searchParams.delete('page');
            if (card.dataset.page !== '1') url.searchParams.set('page', card.dataset.page);
            history.replaceState({...history.state, card: card.id, top: topOf(card)}, '', url);
        }

        function restore() {
            const card = history.state && document.getElementById(history.state.card);
            const linked = document.getElementById(window.location.hash.slice(1));
            if (card) {
                scrollBy(topOf(card) - history.state.top);
            } else if (linked) {
                linked.scrollIntoView({block: 'center', behavior: 'instant'});
            }
        }

        function removeDuplicates() {
            const seen = new Set();
            cards().forEach(card => {
                if (seen.has(card.id)) card.remove();
                seen.add(card.id);
            });
        }

        const observer = new IntersectionObserver(entries => {
            entries.filter(entry => entry.isIntersecting)
                .forEach(entry => window.htmx.trigger(entry.target, 'more'));
        }, {rootMargin: '1000px 0px'});
        const observe = () => list.querySelectorAll('[data-list-more] a')
            .forEach(link => observer.observe(link));

        function updateToTop() {
            const button = toTop();
            if (button) button.hidden = window.scrollY < window.innerHeight;
        }

        document.body.addEventListener('htmx:beforeSwap', event => {
            const card = firstVisible();
            replaced = {id: event.detail.target.id, card: card, top: card && topOf(card)};
        });
        document.body.addEventListener('htmx:afterSwap', () => {
            if (!replaced) return;
            const {id, card, top} = replaced;
            replaced = null;
            if (id === 'list-previous' && card) scrollBy(topOf(card) - top);
            if (id === 'list-results') window.scrollTo({top: 0, behavior: 'instant'});
            removeDuplicates();
        });
        onSettle(() => {
            observe();
            updateToTop();
        });

        window.addEventListener('scroll', () => {
            updateToTop();
            clearTimeout(timeout);
            timeout = setTimeout(remember, 200);
        }, {passive: true});
        document.addEventListener('click', event => {
            if (timeout) remember();
            if (event.target.closest('[data-to-top]') && startsHere()) {
                event.preventDefault();
                window.scrollTo({top: 0});
            }
        }, true);

        history.scrollRestoration = 'manual';
        restore();
        observe();
        updateToTop();
    }

    /* Status forms */

    function initStatusForm(form) {
        const select = form.querySelector('[name=new_status]');
        if (!select) return;

        function update() {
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

        select.addEventListener('change', update);
        update();
    }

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

    /* Photos and other attachments */

    function initGallery(gallery) {
        const messages = gallery.dataset;
        const items = () => Array.from(gallery.querySelectorAll('[data-attachment-id]'));
        const download = document.getElementById('download-attachments');
        const markChanged = () => { gallery.closest('.panel').dataset.changed = 'true'; };

        if (window.Sortable) {
            new Sortable(gallery, {
                animation: 150,
                handle: '.drag-handle',
                draggable: '.gallery-item',
                onEnd: event => {
                    if (event.oldIndex === event.newIndex) return;
                    const ids = items().map(item => item.dataset.attachmentId);
                    post(messages.reorderUrl, JSON.stringify({attachment_ids: ids}))
                        .then(markChanged)
                        .catch(() => window.location.reload());
                },
            });
        }

        function updateDownload() {
            if (download) {
                download.hidden = !gallery.querySelector('.select-attachment:checked');
            }
        }

        gallery.addEventListener('change', updateDownload);
        updateDownload();

        gallery.addEventListener('click', event => {
            const button = event.target.closest('[data-delete-url]');
            if (!button || !confirm(messages.confirmDelete)) return;
            post(button.dataset.deleteUrl)
                .then(() => {
                    button.closest('.gallery-item').remove();
                    markChanged();
                    updateDownload();
                })
                .catch(() => alert(messages.error));
        });

        if (download) {
            download.addEventListener('click', () => {
                const ids = Array.from(gallery.querySelectorAll('.select-attachment:checked'))
                    .map(box => box.value);
                post(messages.downloadUrl, JSON.stringify({attachment_ids: ids}))
                    .then(response => {
                        const header = response.headers.get('Content-Disposition');
                        if (!header) throw new Error('No file received');
                        const match = header.match(/filename="?([^";]+)"?/);
                        return response.blob().then(blob => ({blob, name: match ? match[1] : 'download'}));
                    })
                    .then(({blob, name}) => {
                        const link = document.createElement('a');
                        link.href = URL.createObjectURL(blob);
                        link.download = name;
                        link.click();
                        URL.revokeObjectURL(link.href);
                    })
                    .catch(() => alert(messages.error));
            });
        }
    }

    function initUpload(input) {
        if (!window.FilePond) return;
        const labels = JSON.parse(document.getElementById('upload-labels').textContent);
        const button = document.getElementById('upload-submit');
        const processed = 5;

        const pond = FilePond.create(input, Object.assign({
            allowMultiple: true,
            credits: false,
            server: {
                headers: {'X-CSRFToken': csrfToken()},
                url: '/fp',
                process: '/process/',
                patch: '/patch/',
                revert: '/revert/',
                load: '/load/',
            },
        }, labels));

        function update() {
            const files = pond.getFiles();
            button.hidden = files.length === 0;
            button.disabled = !files.every(file => file.status === processed);
        }

        ['addfile', 'removefile', 'processfilestart', 'processfile', 'processfiles'].forEach(name => {
            pond.on(name, () => setTimeout(update, 0));
        });
        pond.on('processfiles', () => {
            setTimeout(() => {
                if (pond.getFiles().every(file => file.status === processed)) {
                    button.form.requestSubmit(button);
                }
            }, 0);
        });
    }

    /* Workshop */

    function initBoard(board) {
        if (!window.Sortable) return;
        board.querySelectorAll('[data-status]').forEach(column => {
            new Sortable(column, {
                group: 'workshop',
                animation: 150,
                draggable: '.board-card',
                filter: 'a, select, button',
                preventOnFilter: false,
                delay: 150,
                delayOnTouchOnly: true,
                sort: false,
                onAdd: event => {
                    const body = new FormData();
                    body.append('asset', event.item.dataset.asset);
                    body.append('status', event.to.dataset.status);
                    post(board.dataset.moveUrl, body).finally(() => window.location.reload());
                },
            });
        });
    }

    /* Find within a page */

    function initRowFilter(input) {
        const root = document.querySelector(input.dataset.filterRows);
        const rows = Array.from(root.querySelectorAll('[data-filter-text]'))
            .map(node => ({node: node, text: node.dataset.filterText.toLowerCase()}));
        const empty = root.querySelector('[data-filter-empty]');

        function update() {
            const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
            rows.forEach(row => {
                row.node.hidden = !words.every(word => row.text.includes(word));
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

    function init(root) {
        root.querySelectorAll('[data-autocomplete]').forEach(initAutocomplete);
        root.querySelectorAll('[data-status-form]').forEach(initStatusForm);
    }

    document.addEventListener('DOMContentLoaded', () => {
        init(document);
        initLightbox();
        initRequests();
        initSubmits();
        const once = (selector, callback) => {
            const node = document.querySelector(selector);
            if (node) callback(node);
        };
        once('#filter-form', initFilters);
        once('#selection-bar', initSelection);
        once('[data-list]', initList);
        once('#gallery', initGallery);
        once('#attachment-upload', initUpload);
        once('#board', initBoard);
        once('[data-filter-rows]', initRowFilter);
        once('#scan-code', input => input.focus());

        onSettle(() => init(document));
        document.addEventListener('click', event => {
            const button = event.target.closest('[data-unpick]');
            if (!button) return;
            const picker = button.closest('[data-picker]');
            button.parentElement.remove();
            updatePicker(picker);
        });
        document.addEventListener('focusin', event => {
            if (event.target.matches('[data-select-all]')) event.target.select();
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
    });
})();

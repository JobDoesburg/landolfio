(function () {
    'use strict';

    const csrfToken = () => JSON.parse(document.body.getAttribute('hx-headers'))['X-CSRFToken'];

    function post(url, body, options) {
        return fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken()},
            body: body,
            ...options,
        }).then(response => {
            if (!response.ok && response.type !== 'opaqueredirect') throw new Error(response.statusText);
            return response;
        });
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    const joinNumber = text => text.toLowerCase().replace(/[\s-]+/g, '');

    function onSettle(callback) {
        let timeout = null;
        document.body.addEventListener('htmx:afterSettle', () => {
            clearTimeout(timeout);
            timeout = setTimeout(callback, 0);
        });
    }

    /* Autocomplete */

    function renderPhotoPlaceholder() {
        const placeholder = element('span', 'suggestion-photo photo-placeholder');
        placeholder.append(element('i', 'fas fa-image'));
        return placeholder;
    }

    function renderSuggestionPhoto(suggestion) {
        if (!suggestion.photo) return renderPhotoPlaceholder();
        const image = element('img', 'suggestion-photo');
        image.addEventListener('error', () => image.replaceWith(renderPhotoPlaceholder()));
        image.src = suggestion.photo;
        image.alt = '';
        return image;
    }

    function renderSuggestion(suggestion, showPhoto, isLink) {
        const row = element(isLink ? 'a' : 'div', `suggestion ${suggestion.tint || ''}`);
        row.setAttribute('role', 'option');
        if (isLink) {
            row.href = suggestion.url;
            row.tabIndex = -1;
        }
        if (showPhoto) row.append(renderSuggestionPhoto(suggestion));
        const text = element('div', 'suggestion-text');
        const name = element('div', 'suggestion-name', suggestion.name);
        for (const { icon, kind, label } of suggestion.markers || []) {
            const marker = element('i', `${icon} marker-icon is-${kind} ms-2`);
            marker.title = label;
            marker.setAttribute('role', 'img');
            marker.setAttribute('aria-label', label);
            name.append(marker);
        }
        text.append(name);
        if (suggestion.description) text.append(element('div', '', suggestion.description));
        if (suggestion.status) {
            const status = element('div', 'status-name');
            const dot = element('span', 'status-dot');
            dot.style.backgroundColor = suggestion.color;
            status.append(dot, element('span', 'first-upper d-inline-block', suggestion.status));
            text.append(status);
        }
        if (suggestion.match) {
            const match = element('div', 'suggestion-match');
            match.append(element('i', `fas ${suggestion.match.icon} fa-fw me-1`), suggestion.match.text);
            text.append(match);
        }
        row.append(text);
        return row;
    }

    function renderSuggestionMessage(icon, text) {
        const row = element('div', 'suggestion-message');
        row.setAttribute('role', 'status');
        row.append(element('i', `fas ${icon} fa-fw me-2`), text);
        return row;
    }

    function renderAllResults(total) {
        const button = element('button', 'suggestion-all');
        button.type = 'submit';
        button.tabIndex = -1;
        const text = document.body.dataset.textAllResults.replace('{count}', total);
        button.append(element('i', 'fas fa-list me-2'), text);
        return button;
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
        const opensAsset = kind === 'asset' && !input.dataset.pick;
        const wrapper = input.parentElement;
        if (getComputedStyle(wrapper).position === 'static') wrapper.style.position = 'relative';
        let box = null;
        let opened = null;
        let suggestions = [];
        let selected = -1;
        let timeout = null;
        let slow = null;
        let requestId = 0;
        let enterPressed = false;
        let withoutResults = null;

        function close() {
            if (!box) return;
            box.remove();
            opened.abort();
            box = null;
            suggestions = [];
            selected = -1;
        }

        function fit() {
            const viewport = window.visualViewport;
            const bottom = input.getBoundingClientRect().bottom;
            const space = viewport.offsetTop + viewport.height - bottom;
            box.style.setProperty('--input-bottom', `${bottom}px`);
            box.style.setProperty('--space-below', `${space}px`);
        }

        function open(rows) {
            close();
            box = element('div', 'suggestions');
            box.setAttribute('role', 'listbox');
            box.append(...rows);
            box.addEventListener('mousedown', event => event.preventDefault());
            wrapper.append(box);
            fit();
            opened = new AbortController();
            const options = {signal: opened.signal};
            document.addEventListener('pointerup', event => {
                if (event.target !== input && !box.contains(event.target)) close();
            }, options);
            window.visualViewport.addEventListener('resize', fit, options);
            window.visualViewport.addEventListener('scroll', fit, options);
        }

        function setSearching(searching) {
            clearTimeout(slow);
            wrapper.classList.remove('is-searching');
            if (searching) slow = setTimeout(() => wrapper.classList.add('is-searching'), 300);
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
            if (!suggestions.length) return;
            selected = (index + suggestions.length) % suggestions.length;
            box.querySelectorAll('.suggestion').forEach((row, i) => {
                row.setAttribute('aria-selected', i === selected);
                if (i === selected) row.scrollIntoView({block: 'nearest'});
            });
        }

        function pickTyped() {
            const typed = joinNumber(input.value);
            const match = suggestions[selected]
                || suggestions.find(suggestion => joinNumber(suggestion.name) === typed)
                || (suggestions.length === 1 && suggestions[0]);
            if (match) choose(match);
        }

        function show(results, total) {
            close();
            withoutResults = results.length ? null : input.value;
            if (!results.length && enterPressed && 'enterSubmits' in input.dataset) {
                input.form.requestSubmit();
                return;
            }
            if (document.activeElement !== input) return;
            if (!results.length) {
                if (kind !== 'property') {
                    open([renderSuggestionMessage('fa-circle-question', document.body.dataset.textNoResults)]);
                }
                return;
            }
            const rows = results.map(suggestion => {
                const row = renderSuggestion(suggestion, kind === 'asset', opensAsset);
                if (!opensAsset) row.addEventListener('click', () => choose(suggestion));
                return row;
            });
            if (opensAsset && total > results.length) rows.push(renderAllResults(total));
            open(rows);
            suggestions = results;
            if (enterPressed) pickTyped();
            enterPressed = false;
        }

        function search(delay) {
            clearTimeout(timeout);
            setSearching(false);
            const query = input.value.trim();
            const current = ++requestId;
            if (query.length < (kind === 'property' ? 1 : 2)) {
                close();
                return;
            }
            timeout = setTimeout(() => {
                const params = new URLSearchParams({q: query});
                if (input.dataset.propertyId) params.set('property_id', input.dataset.propertyId);
                setSearching(true);
                fetch(url + '?' + params)
                    .then(response => Promise.all([response.json(), response.headers.get('X-Total-Count')]))
                    .then(([results, total]) => {
                        if (current !== requestId) return;
                        setSearching(false);
                        show(results, Number(total));
                    })
                    .catch(() => {
                        if (current !== requestId) return;
                        setSearching(false);
                        open([renderSuggestionMessage('fa-triangle-exclamation', document.body.dataset.textSearchFailed)]);
                    });
            }, delay);
        }

        input.addEventListener('input', () => {
            enterPressed = false;
            if (idInput) idInput.value = '';
            if (input.dataset.invalid) {
                input.setCustomValidity(input.value.trim() ? input.dataset.invalid : '');
            }
            search(200);
        });

        if (opensAsset) {
            input.addEventListener('click', () => {
                if (!box) search(0);
            });
        }

        input.addEventListener('keydown', event => {
            if (event.key === 'Enter' && input.dataset.pick === 'add') {
                event.preventDefault();
                if ('enterSubmits' in input.dataset && (!input.value.trim() || input.value === withoutResults)) {
                    input.form.requestSubmit();
                    return;
                }
                enterPressed = !suggestions.length;
                if (suggestions.length) pickTyped();
                return;
            }
            if (!box) return;
            if (event.key === 'ArrowDown') {
                event.preventDefault();
                select(selected + 1);
            } else if (event.key === 'ArrowUp') {
                event.preventDefault();
                select(Math.max(selected, 0) - 1);
            } else if (event.key === 'Enter' && selected >= 0) {
                event.preventDefault();
                choose(suggestions[selected]);
            } else if (event.key === 'Escape') {
                close();
            }
        });

        input.addEventListener('blur', event => {
            if (event.relatedTarget) close();
        });
        input.form.addEventListener('submit', () => {
            clearTimeout(timeout);
            setSearching(false);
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

    function initPhotoPanel() {
        if (!window.photoUploads) return;
        const panel = () => document.getElementById('photo-panel');

        photoUploads.onChange(upload => {
            const current = panel();
            if (upload.asset !== current.dataset.uploadAsset || photoUploads.isBusyWith(upload.asset)) return;
            if (current.classList.contains('is-editing')) {
                current.dataset.changed = 'true';
                return;
            }
            htmx.ajax('GET', window.location.pathname + window.location.search, {target: '#photo-panel', select: '#photo-panel', swap: 'outerHTML'});
        });

        document.body.addEventListener('htmx:afterSettle', event => {
            if (event.target !== panel()) return;
            const gallery = document.getElementById('gallery');
            if (gallery) initGallery(gallery);
            photoUploads.showTiles();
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
                    post(board.dataset.moveUrl, body, {redirect: 'manual'})
                        .catch(() => alert(board.dataset.error))
                        .then(() => window.location.reload());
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
        once('#photo-panel', initPhotoPanel);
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

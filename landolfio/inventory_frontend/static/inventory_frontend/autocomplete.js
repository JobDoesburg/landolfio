(function () {
    'use strict';

    const {element, findByNumber, onSettle} = window.landolfio;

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
        const hints = kind === 'contact' ? input.form.querySelector('[data-contact-hints]') : null;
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

        function showHint(name, details = '') {
            if (!hints) return;
            hints.querySelectorAll('[data-hint]').forEach(hint => {
                hint.hidden = hint.dataset.hint !== name;
            });
            hints.querySelector('[data-hint-details]').textContent = details && ` · ${details}`;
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
            showHint(suggestion.on_moneybird ? 'known' : 'local', suggestion.description);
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
            const match = suggestions[selected]
                || findByNumber(suggestions, input.value)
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
            showHint(results.length ? 'choose' : 'new');
            if (document.activeElement !== input) return;
            if (!results.length) {
                if (!hints && kind !== 'property') {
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
            if (idInput) {
                if (idInput.value || input.value.trim().length < 2) showHint(null);
                idInput.value = '';
            }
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

    const initAll = () => document.querySelectorAll('[data-autocomplete]').forEach(initAutocomplete);

    document.addEventListener('DOMContentLoaded', () => {
        initAll();
        onSettle(initAll);
    });
    document.addEventListener('click', event => {
        const button = event.target.closest('[data-unpick]');
        if (!button) return;
        const picker = button.closest('[data-picker]');
        button.parentElement.remove();
        updatePicker(picker);
    });
})();

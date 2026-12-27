(function () {
    'use strict';

    const {onSettle} = window.landolfio;

    /* A group is chosen when everything in it is. */
    function updateGroups(form, changed) {
        const boxes = Array.from(form.querySelectorAll('[data-group]'));
        form.querySelectorAll('[data-is-group]').forEach(group => {
            const members = boxes.filter(box => box.dataset.group === group.value);
            if (group === changed) members.forEach(box => { box.checked = group.checked; });
            const count = members.filter(box => box.checked).length;
            group.checked = count === members.length;
            group.indeterminate = count > 0 && !group.checked;
        });
    }

    function getValuesOfChosenGroups(form, name) {
        const groups = Array.from(form.querySelectorAll('[data-is-group]'))
            .filter(group => group.name === name && group.checked)
            .map(group => group.value);
        return Array.from(form.querySelectorAll('[data-group]'))
            .filter(box => groups.includes(box.dataset.group))
            .map(box => box.value);
    }

    function initFilters(form) {
        const holderName = form.querySelector('[data-autocomplete=contact]');

        form.addEventListener('change', event => updateGroups(form, event.target));
        updateGroups(form);

        document.body.addEventListener('htmx:configRequest', event => {
            if (!event.detail.path.startsWith(form.getAttribute('hx-get'))) return;
            const data = event.detail.formData;
            new Set(Array.from(data.keys())).forEach(name => {
                const implied = getValuesOfChosenGroups(form, name);
                const values = data.getAll(name).filter(value => value && !implied.includes(value));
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

    document.addEventListener('DOMContentLoaded', () => {
        const form = document.getElementById('filter-form');
        if (form) initFilters(form);
        const bar = document.getElementById('selection-bar');
        if (bar) initSelection(bar);
    });
})();

(function () {
    'use strict';

    const fetchJSON = (url, params) => fetch(url + '?' + new URLSearchParams(params)).then(response => response.json());

    function numberOn(form, button) {
        const first = button.closest('[data-number-field]').querySelector('[data-number]');
        const start = first.value.trim();
        if (!start) {
            first.focus();
            return;
        }
        const same = Array.from(form.querySelectorAll(`[data-number="${first.dataset.number}"]`));
        const empty = same.slice(same.indexOf(first) + 1).filter(input => !input.value.trim());
        if (!empty.length) return;
        fetchJSON(form.dataset.numbers, {start: start, count: empty.length + 1}).then(numbers => {
            if (numbers[0] === start.toUpperCase()) numbers.shift();
            empty.forEach((input, index) => { input.value = numbers[index] || ''; });
        });
    }

    function initNumbers(form) {
        form.addEventListener('click', event => {
            const button = event.target.closest('[data-number-on]');
            if (button) numberOn(form, button);
        });
    }

    function initSuggestions(box) {
        const form = box.closest('form');
        const template = box.querySelector('template');
        const fields = ['category', 'size', 'collection'].map(name => form.elements[name]);
        let request = 0;

        function update() {
            const current = ++request;
            const params = {};
            fields.forEach(field => { params[field.name] = field.value; });
            fetchJSON(box.dataset.suggestions, params).then(suggestions => {
                if (current !== request) return;
                box.querySelectorAll('button').forEach(button => button.remove());
                suggestions.forEach(suggestion => {
                    const button = template.content.firstElementChild.cloneNode(true);
                    button.dataset.suggestion = suggestion.number;
                    button.querySelector('[data-next]').textContent = suggestion.number;
                    button.querySelector('[data-last]').textContent = suggestion.last;
                    box.append(button);
                });
            });
        }

        fields.forEach(field => field.addEventListener('change', update));
        update();
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('form[data-numbers]').forEach(initNumbers);
        document.querySelectorAll('[data-suggestions]').forEach(initSuggestions);
        document.addEventListener('click', event => {
            const button = event.target.closest('[data-suggestion]');
            if (!button) return;
            const input = button.closest('[data-number-field]').querySelector('[data-number]');
            input.value = button.dataset.suggestion;
            input.focus();
        });
    });
})();

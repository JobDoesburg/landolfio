(function () {
    'use strict';

    const form = document.querySelector('[data-registration]');
    const check = document.querySelector('[data-check-url]');

    form.addEventListener('submit', event => {
        if (form.dataset.submitted) event.preventDefault();
        form.dataset.submitted = 'true';
    });
    window.addEventListener('pageshow', () => delete form.dataset.submitted);

    form.addEventListener('invalid', event => {
        const details = event.target.closest('details');
        if (details) details.open = true;
    }, true);

    if (!check) return;

    const input = form.querySelector('[name=instrument_numbers]');
    let timeout = null;
    let requestId = 0;

    function line(icon, color, name, text) {
        const node = document.createElement('div');
        const symbol = document.createElement('i');
        const strong = document.createElement('strong');
        symbol.className = `fas ${icon} fa-fw ${color} me-2`;
        strong.textContent = name;
        node.append(symbol, strong, ' ', text);
        return node;
    }

    function update() {
        const current = ++requestId;
        const numbers = input.value.trim();
        if (!numbers) {
            check.replaceChildren();
            return;
        }
        fetch(check.dataset.checkUrl + '?' + new URLSearchParams({numbers: numbers}))
            .then(response => response.json())
            .then(result => {
                if (current !== requestId) return;
                check.replaceChildren(
                    ...result.found.map(item => line('fa-circle-check', 'text-success', item.name, item.description)),
                    ...result.unknown.map(name => line('fa-circle-question', 'text-warning', name, check.dataset.unknown)),
                );
            })
            .catch(() => check.replaceChildren());
    }

    input.addEventListener('input', () => {
        clearTimeout(timeout);
        timeout = setTimeout(update, 400);
    });
    update();
})();

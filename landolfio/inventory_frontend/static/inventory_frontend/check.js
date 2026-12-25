(function () {
    'use strict';

    const page = document.getElementById('check-page');
    const button = page.querySelector('[data-scan]');
    if (!button) return;

    const form = document.getElementById('check-form');
    form.addEventListener('htmx:afterRequest', event => {
        if (event.target !== form || !event.detail.successful) return;
        form.reset();
        document.getElementById('scan-code').focus();
    });

    const texts = page.dataset;
    const scanner = createScanner(document.getElementById('check-camera'), texts);
    const label = button.querySelector('span');
    const startLabel = label.textContent;

    let queue = Promise.resolve();

    function updateButton() {
        label.textContent = scanner.isScanning() ? button.dataset.stopLabel : startLabel;
    }

    function send(code) {
        queue = queue.then(() => htmx.ajax('POST', window.location.pathname + window.location.search, {
            target: '#check-content',
            values: {action: 'scan', code: code},
        })).then(() => {
            const result = document.querySelector('#check-content [data-scan-result]');
            if (scanner.isScanning()) {
                scanner.showMessage(result ? result.textContent : texts.error, result ? result.dataset.scanResult : 'unknown');
            }
        });
    }

    button.addEventListener('click', () => {
        if (scanner.isScanning()) {
            scanner.stop();
        } else {
            scanner.scan(send).then(updateButton);
        }
        updateButton();
    });
})();

(function () {
    'use strict';

    const RETRY_DELAYS = [2000, 6000];
    const PARALLEL_UPLOADS = 2;

    const page = document.getElementById('photo-page');
    const texts = page.dataset;
    const content = document.getElementById('photo-content');
    const camera = document.getElementById('photo-camera');
    const scanner = createScanner(camera, texts);
    const status = document.getElementById('photo-status');
    const isTouch = window.matchMedia('(pointer: coarse)').matches;
    const csrfToken = JSON.parse(document.body.getAttribute('hx-headers'))['X-CSRFToken'];

    let lastCode = null;

    const session = () => content.querySelector('[data-photo-session]');
    const wait = delay => new Promise(resolve => setTimeout(resolve, delay));

    /* Camera */

    function takeFrame() {
        const canvas = scanner.drawFrame();
        return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.92));
    }

    function takeFullPhoto() {
        const frame = takeFrame();
        return Promise.race([
            new ImageCapture(scanner.track()).takePhoto(),
            wait(4000).then(() => frame),
        ]).catch(() => frame);
    }

    function openSession() {
        return scanner.start().then(started => {
            if (!session()) return;
            scanner.showMessage(started ? '' : texts.noCamera);
            camera.hidden = !started && isTouch;
            updateButtons();
        });
    }

    /* Scanning */

    function scan(ignoredCode) {
        scanner.scan(code => {
            lastCode = code;
            scanner.pause();
            htmx.ajax('GET', texts.pickerUrl + '?' + new URLSearchParams({code: code}), '#photo-content');
        }, ignoredCode).then(updateButtons);
        updateButtons();
    }

    function stopScanning() {
        lastCode = null;
        scanner.stop();
        updateButtons();
    }

    /* Uploads */

    const uploads = [];

    function updateStatus() {
        const count = (...states) => uploads.filter(upload => states.includes(upload.state)).length;
        const pending = count('waiting', 'busy');
        const retryable = count('failed');
        const failed = retryable + count('rejected');
        const number = pending || failed || count('saved');
        let text = number === 1 ? texts.savedOne : texts.saved;
        if (pending) text = number === 1 ? texts.savingOne : texts.saving;
        else if (retryable) text = number === 1 ? texts.failedOne : texts.failed;
        else if (failed) text = uploads.find(upload => upload.state === 'rejected').error;
        status.hidden = uploads.length === 0;
        status.dataset.state = pending ? 'busy' : failed ? 'failed' : 'saved';
        status.querySelector('i').className = 'fas ' + (pending ? 'fa-spinner fa-spin' : failed ? 'fa-exclamation-triangle' : 'fa-check');
        status.querySelector('span').textContent = text.replace('#', number);
        status.querySelector('[data-retry]').hidden = pending > 0 || retryable === 0;
    }

    function setState(upload, state) {
        upload.state = state;
        upload.tile.dataset.state = state;
        updateStatus();
    }

    async function send(upload) {
        setState(upload, 'busy');
        for (let attempt = 0; ; attempt++) {
            const body = new FormData();
            body.append('photo', upload.file, upload.name);
            const response = await fetch(upload.url, {
                method: 'POST',
                headers: {'X-CSRFToken': csrfToken},
                body: body,
            }).catch(() => null);
            if (response && response.status === 201) {
                upload.deleteUrl = (await response.json()).delete_url;
                upload.file = null;
                setState(upload, 'saved');
                return;
            }
            if (response && response.status === 400) {
                upload.error = (await response.json().catch(() => ({}))).error || texts.error;
                setState(upload, 'rejected');
                return;
            }
            const temporary = !response || response.status >= 500;
            if (!temporary || attempt >= RETRY_DELAYS.length) {
                setState(upload, 'failed');
                return;
            }
            await wait(RETRY_DELAYS[attempt]);
        }
    }

    function sendNext() {
        const busy = uploads.filter(upload => upload.state === 'busy').length;
        uploads.filter(upload => upload.state === 'waiting')
            .slice(0, PARALLEL_UPLOADS - busy)
            .forEach(upload => send(upload).then(sendNext));
        updateStatus();
    }

    function remove(upload) {
        const forget = () => {
            uploads.splice(uploads.indexOf(upload), 1);
            URL.revokeObjectURL(upload.preview);
            upload.tile.remove();
            updateStatus();
        };
        if (upload.state === 'failed' || upload.state === 'rejected') {
            forget();
        } else if (upload.state === 'saved' && confirm(texts.confirmDelete)) {
            fetch(upload.deleteUrl, {method: 'POST', headers: {'X-CSRFToken': csrfToken}})
                .then(response => {
                    if (!response.ok) throw new Error(response.statusText);
                    forget();
                })
                .catch(() => alert(texts.error));
        }
    }

    function photoName(blob) {
        const pad = number => String(number).padStart(2, '0');
        const now = new Date();
        const day = [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join('-');
        const time = [pad(now.getHours()), pad(now.getMinutes()), pad(now.getSeconds())].join('');
        return `foto-${day}-${time}.${blob.type === 'image/png' ? 'png' : 'jpg'}`;
    }

    function add(file, name, current) {
        const tile = document.createElement('div');
        const image = document.createElement('img');
        const button = document.createElement('button');
        const icon = document.createElement('i');
        const preview = URL.createObjectURL(file);
        tile.className = 'photo-tile';
        image.src = preview;
        image.alt = '';
        button.type = 'button';
        icon.className = 'fas fa-trash me-1';
        button.append(icon, texts.remove);
        tile.append(image, button);
        current.querySelector('[data-photo-tiles]').prepend(tile);
        const upload = {file: file, name: name, url: current.dataset.uploadUrl, tile: tile, preview: preview, state: 'waiting'};
        button.addEventListener('click', () => remove(upload));
        uploads.push(upload);
        tile.dataset.state = 'waiting';
        sendNext();
    }

    function addFiles(files) {
        const current = session();
        if (current) Array.from(files).forEach(file => add(file, file.name, current));
    }

    /* Buttons */

    function updateButtons() {
        const shoot = content.querySelector('[data-shoot]');
        if (shoot) {
            const label = shoot.querySelector('span');
            shoot.dataset.label = shoot.dataset.label || label.textContent;
            const ready = scanner.isLive() || (scanner.hasFailed() && isTouch);
            label.textContent = ready ? shoot.dataset.label : shoot.dataset.openLabel;
        }
        const scanButton = content.querySelector('[data-scan]');
        if (scanButton) {
            const label = scanButton.querySelector('span');
            scanButton.dataset.label = scanButton.dataset.label || label.textContent;
            label.textContent = scanner.isScanning() ? scanButton.dataset.stopLabel : scanButton.dataset.label;
        }
    }

    function shoot(button) {
        if (!scanner.isLive()) {
            if (scanner.hasFailed() && isTouch) {
                content.querySelector('[data-native-camera]').click();
            } else {
                openSession();
            }
            return;
        }
        const current = session();
        const canTakeFullPhoto = 'ImageCapture' in window;
        const photo = canTakeFullPhoto ? takeFullPhoto() : takeFrame();
        camera.classList.add('is-taking');
        button.disabled = canTakeFullPhoto;
        Promise.all([canTakeFullPhoto ? photo : null, wait(120)]).then(() => {
            button.disabled = false;
            camera.classList.remove('is-taking');
        });
        photo.then(blob => {
            if (blob) add(blob, photoName(blob), current);
        });
    }

    page.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.matches('[data-shoot]')) shoot(button);
        if (button.matches('[data-scan]')) scanner.isScanning() ? stopScanning() : scan(null);
        if (button.matches('[data-retry]')) {
            uploads.filter(upload => upload.state === 'failed').forEach(upload => setState(upload, 'waiting'));
            sendNext();
        }
    });

    page.addEventListener('change', event => {
        if (!event.target.matches('[data-choose], [data-native-camera]')) return;
        addFiles(event.target.files);
        event.target.value = '';
    });

    page.addEventListener('keydown', event => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const label = event.target.closest('label[tabindex]');
        if (!label) return;
        event.preventDefault();
        label.querySelector('input').click();
    });

    document.addEventListener('dragover', event => {
        if (session()) event.preventDefault();
    });

    document.addEventListener('drop', event => {
        if (!session() || !event.dataTransfer.files.length) return;
        event.preventDefault();
        addFiles(event.dataTransfer.files);
    });

    function update() {
        scanner.pause();
        updateButtons();
        if (session()) {
            if (isTouch || scanner.isLive()) openSession();
        } else if (lastCode && scanner.isLive()) {
            scan(lastCode);
        } else {
            camera.hidden = true;
        }
    }

    content.addEventListener('htmx:afterSettle', event => {
        if (event.detail.target !== content) return;
        update();
        window.scrollTo(0, 0);
    });

    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible' && scanner.track() && !scanner.isLive() && session()) openSession();
    });

    window.addEventListener('online', () => {
        uploads.filter(upload => upload.state === 'failed').forEach(upload => setState(upload, 'waiting'));
        sendNext();
    });

    window.addEventListener('beforeunload', event => {
        if (uploads.some(upload => ['waiting', 'busy', 'failed'].includes(upload.state))) event.preventDefault();
    });

    update();
})();

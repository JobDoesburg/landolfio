(function () {
    'use strict';

    const page = document.getElementById('photo-page');
    const texts = page.dataset;
    const content = document.getElementById('photo-content');
    const camera = document.getElementById('photo-camera');
    const scanner = createScanner(camera, texts);
    const isTouch = window.matchMedia('(pointer: coarse)').matches;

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

    /* Photos */

    function photoName(blob) {
        const pad = number => String(number).padStart(2, '0');
        const now = new Date();
        const day = [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join('-');
        const time = [pad(now.getHours()), pad(now.getMinutes()), pad(now.getSeconds())].join('');
        return `foto-${day}-${time}.${blob.type === 'image/png' ? 'png' : 'jpg'}`;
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
        photoUploads.hold(photo.then(blob => {
            if (blob) photoUploads.add(blob, photoName(blob), current);
        }));
    }

    page.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button) return;
        if (button.matches('[data-shoot]')) shoot(button);
        if (button.matches('[data-scan]')) scanner.isScanning() ? stopScanning() : scan(null);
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
        photoUploads.showTiles();
        update();
        window.scrollTo(0, 0);
    });

    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible' && scanner.track() && !scanner.isLive() && session()) openSession();
    });

    update();
})();

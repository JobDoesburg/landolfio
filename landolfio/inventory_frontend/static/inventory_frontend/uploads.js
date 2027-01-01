(function () {
    'use strict';

    const HIDE_DELAY = 10000;
    const PENDING = ['waiting', 'busy'];
    const ICONS = {
        waiting: 'fa-hourglass-half',
        busy: 'fa-spinner fa-spin',
        saved: 'fa-check-circle',
        failed: 'fa-exclamation-triangle',
        rejected: 'fa-exclamation-triangle',
        idle: 'fa-cloud-arrow-up',
    };

    const status = document.getElementById('upload-status');
    const texts = status.dataset;
    const csrfToken = JSON.parse(document.body.getAttribute('hx-headers'))['X-CSRFToken'];
    const listeners = [];
    const tiles = new Map();
    const batch = new Set();
    let startedAt = null;
    let hiding = null;

    const queue = createUploadQueue(csrfToken, upload => {
        updateTile(upload);
        updateStatus();
        listeners.forEach(listener => listener(upload));
    });

    const withState = (...states) => queue.uploads.filter(upload => states.includes(upload.state));

    function setText(node, text) {
        if (node.textContent !== text) node.textContent = text;
    }

    function setIcon(node, state) {
        const icon = `fas ${ICONS[state]}`;
        if (node.className !== icon) node.className = icon;
    }

    /* Status */

    function getProgress(pending) {
        if (startedAt === null) startedAt = Date.now();
        pending.forEach(upload => batch.add(upload));
        const uploads = Array.from(batch).filter(upload => upload.progress !== undefined);
        const progress = uploads.reduce((sum, upload) => sum + upload.progress, 0) / uploads.length;
        const elapsed = (Date.now() - startedAt) / 1000;
        return {
            saved: uploads.filter(upload => upload.state === 'saved').length,
            total: uploads.length,
            progress: progress,
            secondsLeft: progress > 0.05 && elapsed > 1 ? elapsed * (1 - progress) / progress : null,
        };
    }

    function describeTimeLeft(seconds) {
        if (seconds === null) return '';
        if (seconds < 5) return texts.fewSecondsLeft;
        if (seconds < 50) return texts.secondsLeft.replace('#', Math.ceil(seconds / 5) * 5);
        const minutes = Math.ceil(seconds / 60);
        return minutes === 1 ? texts.minuteLeft : texts.minutesLeft.replace('#', minutes);
    }

    function showStatus(state, text, detail) {
        status.dataset.state = state;
        setIcon(status.querySelector('i'), state);
        setText(status.querySelector('[data-text]'), text);
        setText(status.querySelector('[data-detail]'), detail || '');
    }

    function updateStatus() {
        const pending = withState(...PENDING);
        const failed = withState('failed');
        const rejected = withState('rejected')[0];
        const hasSession = document.querySelector('[data-photo-session]') !== null;
        clearTimeout(hiding);
        status.hidden = queue.uploads.length === 0 && !hasSession;
        status.querySelector('[data-retry]').hidden = pending.length > 0 || failed.length === 0;
        if (pending.length) {
            const {saved, total, progress, secondsLeft} = getProgress(pending);
            const text = total === 1 ? texts.savingOne : texts.saving.replace('#', saved).replace('#', total);
            showStatus('busy', text, navigator.onLine ? describeTimeLeft(secondsLeft) : texts.offline);
            status.querySelector('[data-bar]').style.width = `${Math.round(progress * 100)}%`;
            return;
        }
        startedAt = null;
        batch.clear();
        if (failed.length) {
            const isKept = failed.every(upload => upload.isStored !== false);
            showStatus('failed', texts.failed.replace('#', failed.length), isKept ? texts.kept : texts.keepOpen);
        } else if (rejected) {
            showStatus('rejected', rejected.error || (rejected.isTooLarge ? texts.tooLarge : texts.error), rejected.name);
        } else if (queue.uploads.length) {
            showStatus('saved', texts.saved.replace('#', withState('saved').length));
            if (!hasSession) hiding = setTimeout(() => { status.hidden = true; }, HIDE_DELAY);
        } else {
            showStatus('idle', texts.idle);
        }
    }

    setInterval(() => {
        if (startedAt !== null) updateStatus();
    }, 1000);

    status.querySelector('[data-retry]').addEventListener('click', () => queue.retry());

    /* Tiles */

    function createTile(upload) {
        const tile = document.getElementById('upload-tile').content.firstElementChild.cloneNode(true);
        const image = tile.querySelector('img');
        const url = URL.createObjectURL(upload.file);
        tile.querySelector('[data-name]').textContent = upload.name;
        image.alt = upload.name;
        image.onload = () => URL.revokeObjectURL(url);
        image.onerror = () => {
            URL.revokeObjectURL(url);
            image.hidden = true;
            tile.querySelector('.photo-placeholder').hidden = false;
        };
        image.src = url;
        tile.querySelector('button').addEventListener('click', () => {
            if (upload.state !== 'rejected' && !confirm(texts.confirmDelete)) return;
            queue.remove(upload).catch(() => alert(texts.error));
        });
        return tile;
    }

    function updateTile(upload) {
        if (upload.state === 'removed') {
            if (tiles.has(upload)) tiles.get(upload).remove();
            tiles.delete(upload);
            return;
        }
        if (upload.file && !tiles.has(upload)) {
            const container = document.querySelector(`[data-upload-tiles="${upload.asset}"]`);
            if (!container) return;
            tiles.set(upload, createTile(upload));
            if ('newestFirst' in container.dataset) container.prepend(tiles.get(upload));
            else container.append(tiles.get(upload));
        }
        const tile = tiles.get(upload);
        if (!tile) return;
        const labels = {waiting: texts.tileWaiting, saved: texts.tileSaved, failed: texts.tileFailed, rejected: texts.tileFailed};
        tile.dataset.state = upload.state;
        setIcon(tile.querySelector('[data-state-icon]'), upload.state);
        setText(tile.querySelector('[data-state-text]'), labels[upload.state] || `${Math.round(upload.progress * 100)}%`);
        tile.querySelector('[data-bar]').style.width = `${Math.round((upload.progress || 0) * 100)}%`;
        tile.querySelector('button').hidden = PENDING.includes(upload.state) || (upload.state === 'saved' && !upload.deleteUrl);
    }

    function showTiles() {
        tiles.clear();
        queue.uploads.forEach(updateTile);
        updateStatus();
    }

    /* Choosing files */

    const target = element => element.closest('[data-upload-url]');

    function addFiles(files, element) {
        Array.from(files).forEach(file => queue.add(file, file.name, element.dataset.uploadAsset, element.dataset.uploadUrl));
    }

    document.addEventListener('change', event => {
        if (!event.target.matches('[data-upload-input]')) return;
        addFiles(event.target.files, target(event.target));
        event.target.value = '';
    });

    document.addEventListener('keydown', event => {
        if (event.key !== 'Enter' && event.key !== ' ') return;
        const label = event.target.closest('label[tabindex]');
        if (!label) return;
        event.preventDefault();
        label.querySelector('input').click();
    });

    let isOwnDrag = false;
    const isFileDrag = event => !isOwnDrag && event.dataTransfer && Array.from(event.dataTransfer.types).includes('Files');

    document.addEventListener('dragstart', () => { isOwnDrag = true; });
    document.addEventListener('dragend', () => { isOwnDrag = false; });

    document.addEventListener('dragover', event => {
        if (isFileDrag(event) && document.querySelector('[data-upload-url]')) event.preventDefault();
    });

    document.addEventListener('drop', event => {
        const element = document.querySelector('[data-upload-url]');
        if (!element || !isFileDrag(event)) return;
        event.preventDefault();
        addFiles(event.dataTransfer.files, element);
    });

    /* Do not leave the page while a photo is not in a safe place yet */

    function waitUntilReady(event, proceed) {
        if (queue.isReady()) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        queue.whenReady().then(proceed);
    }

    document.addEventListener('click', event => {
        const link = event.target.closest('a[href]');
        if (link && link.target !== '_blank' && !link.dataset.fancybox) waitUntilReady(event, () => link.click());
    }, true);

    document.addEventListener('submit', event => {
        waitUntilReady(event, () => event.target.requestSubmit(event.submitter));
    }, true);

    window.addEventListener('beforeunload', event => {
        if (!queue.isSafe()) event.preventDefault();
    });

    updateStatus();

    window.photoUploads = {
        add: (blob, name, element) => queue.add(blob, name, element.dataset.uploadAsset, element.dataset.uploadUrl),
        hold: queue.hold,
        isSafe: queue.isSafe,
        showTiles: showTiles,
        isBusyWith: asset => queue.uploads.some(upload => upload.asset === asset && upload.state !== 'saved'),
        onChange: listener => listeners.push(listener),
    };
})();

(function () {
    'use strict';

    const DATABASE = 'landolfio-uploads';
    const STORE = 'files';
    const PARALLEL_UPLOADS = 3;
    const RETRY_DELAYS = [2000, 6000];
    const RETRY_FAILED_DELAY = 20000;
    const STALLED_DELAY = 45000;
    const MAX_SIDE = 3000;
    const LARGE_PHOTO = 1.5 * 1024 * 1024;
    const PHOTO_NAME = /\.(jpe?g|heic|heif)$/i;
    const SENT = 0.85;

    const wait = delay => new Promise(resolve => setTimeout(resolve, delay));

    let lastTime = 0;

    function createId() {
        lastTime = Math.max(Date.now(), lastTime + 1);
        const time = lastTime.toString(16).padStart(12, '0');
        const random = crypto.randomUUID();
        return `${time.slice(0, 8)}-${time.slice(8)}-7${random.slice(15)}`;
    }

    function openDatabase() {
        return new Promise((resolve, reject) => {
            const request = indexedDB.open(DATABASE, 1);
            request.onupgradeneeded = () => request.result.createObjectStore(STORE, {keyPath: 'id'});
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
    }

    async function shrink(file, name) {
        const original = {file: file, name: name};
        if (file.size < LARGE_PHOTO || !PHOTO_NAME.test(name)) return original;
        const url = URL.createObjectURL(file);
        const canvas = document.createElement('canvas');
        try {
            const image = new Image();
            image.src = url;
            await image.decode();
            const scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight));
            canvas.width = Math.round(image.naturalWidth * scale);
            canvas.height = Math.round(image.naturalHeight * scale);
            canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
            const small = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.85));
            if (!small || small.size >= file.size) return original;
            return {file: small, name: name.replace(PHOTO_NAME, '.jpg')};
        } catch (error) {
            return original;
        } finally {
            canvas.width = canvas.height = 0;
            URL.revokeObjectURL(url);
        }
    }

    function post(url, csrfToken, body, onProgress) {
        return new Promise(resolve => {
            const request = new XMLHttpRequest();
            let stalled = null;
            const expectProgress = () => {
                clearTimeout(stalled);
                stalled = setTimeout(() => request.abort(), STALLED_DELAY);
            };
            request.open('POST', url);
            request.setRequestHeader('X-CSRFToken', csrfToken);
            request.responseType = 'json';
            request.upload.onprogress = event => {
                expectProgress();
                onProgress(event.loaded / event.total);
            };
            request.onloadend = () => {
                clearTimeout(stalled);
                resolve({status: request.status, data: request.response || {}});
            };
            expectProgress();
            request.send(body);
        });
    }

    window.createUploadQueue = function (csrfToken, onChange) {
        const uploads = [];
        const unsafe = new Set();
        const database = openDatabase();
        database.catch(() => null);
        let active = 0;
        let shrinking = Promise.resolve();
        let retrying = null;

        function access(mode, action) {
            return database.then(db => new Promise((resolve, reject) => {
                const transaction = db.transaction(STORE, mode);
                const request = action(transaction.objectStore(STORE));
                transaction.oncomplete = () => resolve(request.result);
                transaction.onerror = () => reject(transaction.error);
                transaction.onabort = () => reject(transaction.error);
            }));
        }

        function hold(promise) {
            const settled = Promise.resolve(promise).catch(() => null).then(() => { unsafe.delete(settled); });
            unsafe.add(settled);
            return promise;
        }

        async function whenReady() {
            while (unsafe.size) await Promise.all(unsafe);
        }

        function isSafe() {
            return unsafe.size === 0 && !uploads.some(upload => upload.state === 'failed' && upload.isStored === false);
        }

        function setState(upload, state) {
            upload.state = state;
            upload.progress = {waiting: 0, busy: 0, saved: 1}[state];
            onChange(upload);
        }

        function setProgress(upload, progress) {
            upload.progress = progress;
            onChange(upload);
        }

        function forget(upload) {
            upload.file = null;
            upload.finish();
            return access('readwrite', store => store.delete(upload.id)).catch(() => null);
        }

        function fail(upload) {
            upload.finish();
            setState(upload, 'failed');
            clearTimeout(retrying);
            retrying = setTimeout(retry, RETRY_FAILED_DELAY);
        }

        async function postWithRetries(upload) {
            shrinking = shrinking.then(() => shrink(upload.file, upload.name));
            const small = await shrinking;
            const content = new Blob([await small.file.arrayBuffer()], {type: small.file.type});
            for (let attempt = 0; ; attempt++) {
                const body = new FormData();
                body.append('upload_id', upload.id);
                body.append('file', content, small.name);
                const response = await post(upload.url, csrfToken, body, sent => setProgress(upload, sent * SENT));
                const isTemporary = response.status === 0 || response.status === 429 || response.status >= 500;
                if (!isTemporary || attempt >= RETRY_DELAYS.length) return response;
                setProgress(upload, 0);
                await wait(RETRY_DELAYS[attempt]);
            }
        }

        async function send(upload) {
            const isStored = await upload.stored;
            if (isStored && !(await access('readonly', store => store.getKey(upload.id)))) {
                upload.file = null;
                setState(upload, 'saved');
                return;
            }
            const response = await postWithRetries(upload);
            if (response.status === 201) {
                upload.deleteUrl = response.data.delete_url;
                await forget(upload);
                setState(upload, 'saved');
            } else if (response.status === 413 || (response.status < 500 && response.data.error)) {
                upload.error = response.data.error;
                upload.isTooLarge = response.status === 413;
                await forget(upload);
                setState(upload, 'rejected');
            } else {
                fail(upload);
            }
        }

        function sendOnce(upload) {
            if (!navigator.locks) return send(upload);
            return navigator.locks.request(`upload-${upload.id}`, () => send(upload));
        }

        function run() {
            while (active < PARALLEL_UPLOADS) {
                const next = uploads.find(upload => upload.state === 'waiting');
                if (!next) return;
                active++;
                setState(next, 'busy');
                sendOnce(next).catch(() => fail(next)).then(() => {
                    active--;
                    run();
                });
            }
        }

        function append(item, stored) {
            const upload = Object.assign({stored: stored}, item);
            upload.finished = new Promise(resolve => { upload.finish = resolve; });
            uploads.push(upload);
            setState(upload, 'waiting');
            return upload;
        }

        function add(file, name, asset, url) {
            const item = {id: createId(), name: name, asset: asset, url: url};
            const stored = file.arrayBuffer()
                .then(content => access('readwrite', store => store.put({...item, content: content, type: file.type})))
                .then(() => true, () => false);
            const upload = append({...item, file: file}, stored);
            hold(stored.then(isStored => {
                upload.isStored = isStored;
                return isStored ? null : upload.finished;
            }));
            run();
        }

        function retry() {
            uploads.filter(upload => upload.state === 'failed').forEach(upload => setState(upload, 'waiting'));
            run();
        }

        async function remove(upload) {
            if (upload.state === 'saved') {
                const response = await fetch(upload.deleteUrl, {method: 'POST', headers: {'X-CSRFToken': csrfToken}});
                if (!response.ok) throw new Error(response.statusText);
            } else {
                await forget(upload);
            }
            uploads.splice(uploads.indexOf(upload), 1);
            setState(upload, 'removed');
        }

        async function restore() {
            const items = await access('readonly', store => store.getAll()).catch(() => []);
            items.filter(item => !uploads.some(upload => upload.id === item.id))
                .forEach(({content, type, ...item}) => {
                    append({...item, file: new Blob([content], {type: type})}, Promise.resolve(true));
                });
            run();
        }

        window.addEventListener('online', retry);
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'visible') retry();
        });
        restore();

        return {uploads, add, retry, remove, hold, whenReady, isSafe, isReady: () => unsafe.size === 0};
    };
})();

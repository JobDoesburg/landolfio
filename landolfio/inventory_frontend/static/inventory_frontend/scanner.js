(function () {
    'use strict';

    const QR_LIBRARY = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.min.js';
    const REPEAT_DELAY = 3000;

    const wait = delay => new Promise(resolve => setTimeout(resolve, delay));

    let readCode = null;

    function loadCodeReader() {
        if (readCode) return Promise.resolve();
        const formats = 'BarcodeDetector' in window
            ? BarcodeDetector.getSupportedFormats().catch(() => [])
            : Promise.resolve([]);
        return formats.then(supported => {
            if (supported.includes('qr_code')) {
                const detector = new BarcodeDetector({formats: ['qr_code']});
                readCode = canvas => detector.detect(canvas).then(codes => codes.length ? codes[0].rawValue : null);
                return null;
            }
            return new Promise((resolve, reject) => {
                const script = document.createElement('script');
                script.src = QR_LIBRARY;
                script.onload = resolve;
                script.onerror = reject;
                document.head.append(script);
            }).then(() => {
                readCode = canvas => {
                    const image = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height);
                    const code = jsQR(image.data, image.width, image.height, {inversionAttempts: 'dontInvert'});
                    return Promise.resolve(code ? code.data : null);
                };
            });
        });
    }

    window.createScanner = function (element, texts) {
        const video = element.querySelector('video');
        const message = element.querySelector('[data-camera-message]');

        let stream = null;
        let starting = null;
        let failed = false;
        let run = 0;
        let scanning = false;

        const track = () => (stream ? stream.getVideoTracks()[0] : null);
        const isLive = () => track() !== null && track().readyState === 'live';

        function showMessage(text, state) {
            message.textContent = text || '';
            message.dataset.state = state || '';
            message.hidden = !text;
        }

        function start() {
            element.hidden = false;
            if (isLive()) return Promise.resolve(true);
            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
                failed = true;
                return Promise.resolve(false);
            }
            if (!starting) {
                showMessage(texts.loading);
                starting = navigator.mediaDevices.getUserMedia({
                    audio: false,
                    video: {
                        facingMode: {ideal: 'environment'},
                        width: {ideal: 4096},
                        height: {ideal: 3072},
                    },
                }).then(result => {
                    stream = result;
                    video.srcObject = result;
                    return video.play().then(() => true, () => true);
                }).catch(() => false).then(started => {
                    failed = !started;
                    return started;
                }).finally(() => {
                    starting = null;
                });
            }
            return starting;
        }

        function pause() {
            scanning = false;
            run++;
        }

        function stop() {
            pause();
            if (stream) stream.getTracks().forEach(item => item.stop());
            stream = null;
            video.srcObject = null;
            element.hidden = true;
        }

        function drawFrame(maxSize) {
            const scale = Math.min(1, (maxSize || Infinity) / Math.max(video.videoWidth, video.videoHeight));
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(video.videoWidth * scale);
            canvas.height = Math.round(video.videoHeight * scale);
            canvas.getContext('2d', {willReadFrequently: Boolean(maxSize)})
                .drawImage(video, 0, 0, canvas.width, canvas.height);
            return canvas;
        }

        async function scan(onCode, ignoredCode) {
            const current = ++run;
            let previous = ignoredCode || null;
            let seen = Date.now();
            scanning = true;
            element.hidden = false;
            element.scrollIntoView({block: 'center'});
            const ready = await Promise.all([start(), loadCodeReader()]).then(([started]) => started, () => false);
            if (current !== run) return;
            if (!ready) {
                stop();
                element.hidden = false;
                showMessage(texts.noScan);
                return;
            }
            showMessage(texts.scanHint);
            while (current === run && isLive()) {
                const code = video.videoWidth ? await readCode(drawFrame(800)).catch(() => null) : null;
                if (current !== run) return;
                if (code && code !== previous) {
                    if (navigator.vibrate) navigator.vibrate(80);
                    onCode(code);
                }
                if (code) {
                    previous = code;
                    seen = Date.now();
                } else if (Date.now() - seen > REPEAT_DELAY) {
                    previous = null;
                }
                await wait(150);
            }
        }

        return {start, stop, pause, scan, drawFrame, showMessage, track, isLive, hasFailed: () => failed, isScanning: () => scanning};
    };
})();

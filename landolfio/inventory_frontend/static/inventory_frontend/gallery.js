(function () {
    'use strict';

    const {post} = window.landolfio;

    function initGallery(gallery) {
        const messages = gallery.dataset;
        const items = () => Array.from(gallery.querySelectorAll('[data-attachment-id]'));
        const download = document.getElementById('download-attachments');
        const markChanged = () => { gallery.closest('.panel').dataset.changed = 'true'; };

        if (window.Sortable) {
            new Sortable(gallery, {
                animation: 150,
                handle: '.drag-handle',
                draggable: '.gallery-item',
                onEnd: event => {
                    if (event.oldIndex === event.newIndex) return;
                    const ids = items().map(item => item.dataset.attachmentId);
                    post(messages.reorderUrl, JSON.stringify({attachment_ids: ids}))
                        .then(markChanged)
                        .catch(() => window.location.reload());
                },
            });
        }

        function updateDownload() {
            if (download) {
                download.hidden = !gallery.querySelector('.select-attachment:checked');
            }
        }

        gallery.addEventListener('change', updateDownload);
        updateDownload();

        gallery.addEventListener('click', event => {
            const button = event.target.closest('[data-delete-url]');
            if (!button || !confirm(messages.confirmDelete)) return;
            post(button.dataset.deleteUrl)
                .then(() => {
                    button.closest('.gallery-item').remove();
                    markChanged();
                    updateDownload();
                })
                .catch(() => alert(messages.error));
        });

        if (download) {
            download.addEventListener('click', () => {
                const ids = Array.from(gallery.querySelectorAll('.select-attachment:checked'))
                    .map(box => box.value);
                post(messages.downloadUrl, JSON.stringify({attachment_ids: ids}))
                    .then(response => {
                        const header = response.headers.get('Content-Disposition');
                        if (!header) throw new Error('No file received');
                        const match = header.match(/filename="?([^";]+)"?/);
                        return response.blob().then(blob => ({blob, name: match ? match[1] : 'download'}));
                    })
                    .then(({blob, name}) => {
                        const link = document.createElement('a');
                        link.href = URL.createObjectURL(blob);
                        link.download = name;
                        link.click();
                        URL.revokeObjectURL(link.href);
                    })
                    .catch(() => alert(messages.error));
            });
        }
    }

    function initPhotoPanel() {
        if (!window.photoUploads) return;
        const panel = () => document.getElementById('photo-panel');

        photoUploads.onChange(upload => {
            const current = panel();
            if (upload.asset !== current.dataset.uploadAsset || photoUploads.isBusyWith(upload.asset)) return;
            if (current.classList.contains('is-editing')) {
                current.dataset.changed = 'true';
                return;
            }
            htmx.ajax('GET', window.location.pathname + window.location.search, {target: '#photo-panel', select: '#photo-panel', swap: 'outerHTML'});
        });

        document.body.addEventListener('htmx:afterSettle', event => {
            if (event.target !== panel()) return;
            const gallery = document.getElementById('gallery');
            if (gallery) initGallery(gallery);
            photoUploads.showTiles();
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        const gallery = document.getElementById('gallery');
        if (gallery) initGallery(gallery);
        if (document.getElementById('photo-panel')) initPhotoPanel();
    });
})();

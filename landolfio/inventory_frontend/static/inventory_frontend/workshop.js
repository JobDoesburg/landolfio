(function () {
    'use strict';

    const {post} = window.landolfio;

    function initBoard(board) {
        board.querySelectorAll('[data-status]').forEach(column => {
            new Sortable(column, {
                group: 'workshop',
                animation: 150,
                draggable: '.board-card',
                filter: 'a, select, button',
                preventOnFilter: false,
                delay: 150,
                delayOnTouchOnly: true,
                sort: false,
                onAdd: event => {
                    const body = new FormData();
                    body.append('asset', event.item.dataset.asset);
                    body.append('status', event.to.dataset.status);
                    post(board.dataset.moveUrl, body, {redirect: 'manual'})
                        .catch(() => alert(board.dataset.error))
                        .then(() => window.location.reload());
                },
            });
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        const node = document.querySelector('#board');
        if (node) initBoard(node);
    });
})();

(function () {
    'use strict';

    const csrfToken = () => JSON.parse(document.body.getAttribute('hx-headers'))['X-CSRFToken'];

    function post(url, body, options) {
        return fetch(url, {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken()},
            body: body,
            ...options,
        }).then(response => {
            if (!response.ok && response.type !== 'opaqueredirect') throw new Error(response.statusText);
            return response;
        });
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    const joinNumber = text => text.toLowerCase().replace(/[\s-]+/g, '');

    const findByNumber = (assets, text) => assets.find(asset => joinNumber(asset.name) === joinNumber(text));

    function onSettle(callback) {
        let timeout = null;
        document.body.addEventListener('htmx:afterSettle', () => {
            clearTimeout(timeout);
            timeout = setTimeout(callback, 0);
        });
    }

    window.landolfio = {post, element, joinNumber, findByNumber, onSettle};
})();

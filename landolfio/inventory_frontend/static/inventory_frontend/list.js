(function () {
    'use strict';

    const {onSettle} = window.landolfio;

    function initList(list) {
        const toTop = () => list.parentElement.querySelector('[data-to-top]');
        const cards = () => Array.from(list.querySelectorAll('[data-page]'));
        const topOf = node => node.getBoundingClientRect().top;
        const scrollBy = distance => window.scrollBy({top: distance, behavior: 'instant'});
        const startsHere = () => !document.getElementById('list-previous');
        let timeout = null;
        let replaced = null;

        function firstVisible() {
            const top = document.querySelector('.app-nav').getBoundingClientRect().bottom;
            return cards().find(card => card.getBoundingClientRect().bottom > top);
        }

        function remember() {
            clearTimeout(timeout);
            timeout = null;
            const card = firstVisible();
            if (!card) return;
            const url = new URL(window.location);
            url.hash = '';
            url.searchParams.delete('page');
            if (card.dataset.page !== '1') url.searchParams.set('page', card.dataset.page);
            history.replaceState({...history.state, card: card.id, top: topOf(card)}, '', url);
        }

        function restore() {
            const card = history.state && document.getElementById(history.state.card);
            const linked = document.getElementById(window.location.hash.slice(1));
            if (card) {
                scrollBy(topOf(card) - history.state.top);
            } else if (linked) {
                linked.scrollIntoView({block: 'center', behavior: 'instant'});
            }
        }

        function removeDuplicates() {
            const seen = new Set();
            cards().forEach(card => {
                if (seen.has(card.id)) card.remove();
                seen.add(card.id);
            });
        }

        const observer = new IntersectionObserver(entries => {
            entries.filter(entry => entry.isIntersecting)
                .forEach(entry => window.htmx.trigger(entry.target, 'more'));
        }, {rootMargin: '1000px 0px'});
        const observe = () => list.querySelectorAll('[data-list-more] a')
            .forEach(link => observer.observe(link));

        function updateToTop() {
            const button = toTop();
            if (button) button.hidden = window.scrollY < window.innerHeight;
        }

        document.body.addEventListener('htmx:beforeSwap', event => {
            const card = firstVisible();
            replaced = {id: event.detail.target.id, card: card, top: card && topOf(card)};
        });
        document.body.addEventListener('htmx:afterSwap', () => {
            if (!replaced) return;
            const {id, card, top} = replaced;
            replaced = null;
            if (id === 'list-previous' && card) scrollBy(topOf(card) - top);
            if (id === 'list-results') window.scrollTo({top: 0, behavior: 'instant'});
            removeDuplicates();
        });
        onSettle(() => {
            observe();
            updateToTop();
        });

        window.addEventListener('scroll', () => {
            updateToTop();
            clearTimeout(timeout);
            timeout = setTimeout(remember, 200);
        }, {passive: true});
        document.addEventListener('click', event => {
            if (timeout) remember();
            if (event.target.closest('[data-to-top]') && startsHere()) {
                event.preventDefault();
                window.scrollTo({top: 0});
            }
        }, true);

        history.scrollRestoration = 'manual';
        restore();
        observe();
        updateToTop();
    }

    document.addEventListener('DOMContentLoaded', () => {
        const node = document.querySelector('[data-list]');
        if (node) initList(node);
    });
})();

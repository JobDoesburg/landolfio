(function () {
    'use strict';

    const panel = document.getElementById('assistant');
    const button = document.querySelector('[data-assistant-open]');
    const conversation = document.getElementById('assistant-conversation');
    const failed = panel.querySelector('[data-assistant-failed]');
    const fullButton = panel.querySelector('[data-assistant-full]');
    const wide = window.matchMedia('(min-width: 992px)');
    const OPEN = 'assistant-open';
    const FULL = 'assistant-full';
    const DRAFT = 'assistant-draft';
    let isFull = false;
    let question = JSON.parse(sessionStorage.getItem(DRAFT));
    let position = null;
    let hasUnsavedInput = false;
    let isOutdated = false;

    const currentPage = () => location.pathname + location.search;

    const getMessages = () => conversation.querySelector('[data-assistant-messages]');

    const isAtEnd = messages => messages.scrollHeight - messages.clientHeight - messages.scrollTop < 40;

    function fitAboveKeyboard() {
        const view = window.visualViewport;
        const hasKeyboard = view.scale === 1 && window.innerHeight - view.height > 100;
        const messages = getMessages();
        const wasAtEnd = messages && isAtEnd(messages);
        panel.style.top = hasKeyboard ? `${view.offsetTop}px` : '';
        panel.style.bottom = hasKeyboard ? 'auto' : '';
        panel.style.height = hasKeyboard ? `${view.height}px` : '';
        if (wasAtEnd) messages.scrollTop = messages.scrollHeight;
    }

    function canScroll(element, isVertical) {
        for (; element && element !== panel; element = element.parentElement) {
            const style = getComputedStyle(element);
            const overflow = isVertical ? style.overflowY : style.overflowX;
            const size = isVertical
                ? element.scrollHeight - element.clientHeight
                : element.scrollWidth - element.clientWidth;
            if (size > 0 && ['auto', 'scroll'].includes(overflow)) return true;
        }
        return false;
    }

    function load() {
        failed.hidden = true;
        return htmx.ajax('GET', panel.dataset.url, {
            target: conversation, swap: 'innerHTML', values: {page: currentPage()},
        });
    }

    function showFull() {
        const isShown = isFull && !panel.hidden && wide.matches;
        document.body.classList.toggle('has-full-assistant', isShown);
        fullButton.setAttribute('aria-pressed', isShown);
        fullButton.querySelector('i').className = isShown ? 'fas fa-compress' : 'fas fa-expand';
        for (const element of document.body.children) {
            if (element !== panel) element.inert = isShown;
        }
    }

    function setFull(value) {
        isFull = value;
        if (isFull) sessionStorage.setItem(FULL, currentPage());
        else sessionStorage.removeItem(FULL);
        showFull();
    }

    function open() {
        if (!panel.hidden) return Promise.resolve();
        panel.hidden = false;
        button.setAttribute('aria-expanded', 'true');
        document.body.classList.add('has-assistant');
        sessionStorage.setItem(OPEN, 'true');
        return load();
    }

    function close() {
        panel.hidden = true;
        button.setAttribute('aria-expanded', 'false');
        document.body.classList.remove('has-assistant');
        sessionStorage.removeItem(OPEN);
        setFull(false);
        button.focus();
        if (isOutdated && !isBusy() && !isInUse()) refresh();
    }

    function ask(text) {
        const form = conversation.querySelector('[data-assistant-form]');
        if (!form || form.querySelector('[type=submit]').disabled) return;
        form.elements.text.value = text;
        form.requestSubmit();
    }

    function showRequirements() {
        const start = conversation.querySelector('[data-assistant-start]');
        if (!start) return;
        start.querySelectorAll('[data-from-page]').forEach(item => item.remove());
        const list = start.querySelector('ul');
        document.querySelectorAll('main [data-requirement]:not([data-state="done"])').forEach(requirement => {
            const item = window.landolfio.element('li');
            item.dataset.fromPage = '';
            const icon = requirement.querySelector('i').cloneNode();
            icon.classList.replace('mt-1', 'fa-fw');
            const text = window.landolfio.element('span', '', `${requirement.dataset.requirement}: `);
            text.append(requirement.querySelector('span').cloneNode(true));
            item.append(icon, text);
            list.append(item);
        });
        list.parentElement.hidden = !list.children.length;
    }

    const isBusy = () => Boolean(conversation.querySelector('.assistant-busy'));

    const isInUse = () => hasUnsavedInput
        || Boolean(document.querySelector('main .is-invalid, .modal.show, .offcanvas-lg.show, .fancybox__container'))
        || window.photoUploads?.isSafe() === false;

    function refresh() {
        const text = conversation.querySelector('textarea');
        if (text) {
            sessionStorage.setItem(DRAFT, JSON.stringify({
                value: text.value, focused: panel.contains(document.activeElement),
            }));
        }
        location.reload();
    }

    function showChanges() {
        if (!isInUse()) {
            refresh();
            return;
        }
        const refreshButton = window.landolfio.element('button', 'btn btn-light', panel.dataset.textRefresh);
        refreshButton.type = 'button';
        refreshButton.addEventListener('click', refresh);
        const messages = getMessages();
        messages.append(refreshButton);
        messages.scrollTop = messages.scrollHeight;
    }

    function showPage(url) {
        if (url === currentPage()) {
            setFull(false);
            if (isOutdated) showChanges();
            return;
        }
        if (!hasUnsavedInput && wide.matches) {
            location.assign(url);
            return;
        }
        const link = window.landolfio.element('a', 'btn btn-primary', panel.dataset.textOpen);
        link.href = url;
        link.addEventListener('click', () => {
            if (!wide.matches) sessionStorage.removeItem(OPEN);
        });
        getMessages().append(link);
    }

    button.addEventListener('click', () => open().then(() => conversation.querySelector('textarea')?.focus()));
    panel.querySelector('[data-assistant-close]').addEventListener('click', close);
    fullButton.addEventListener('click', () => setFull(!isFull));
    wide.addEventListener('change', showFull);
    panel.querySelector('[data-assistant-reload]').addEventListener('click', load);

    document.addEventListener('click', event => {
        const example = event.target.closest('[data-assistant-example]');
        if (example) ask(example.textContent);
        const problem = event.target.closest('[data-assistant-ask]');
        if (problem) open().then(() => ask(problem.dataset.assistantAsk));
    });

    document.querySelector('main').addEventListener('input', event => {
        const form = event.target.closest('form');
        if (form && form.method === 'post') hasUnsavedInput = true;
    });

    panel.addEventListener('click', event => {
        if (event.target.closest('a[href]:not([target])')) sessionStorage.removeItem(FULL);
    });

    let touch = null;
    panel.addEventListener('touchstart', event => {
        touch = event.touches[0];
    }, {passive: true});

    panel.addEventListener('touchmove', event => {
        if (event.touches.length > 1 || !event.cancelable) return;
        const {clientX, clientY} = event.touches[0];
        const isVertical = Math.abs(clientY - touch.clientY) >= Math.abs(clientX - touch.clientX);
        if (!canScroll(event.target, isVertical)) event.preventDefault();
    }, {passive: false});

    if (window.visualViewport) {
        ['resize', 'scroll'].forEach(name => window.visualViewport.addEventListener(name, fitAboveKeyboard));
    }

    panel.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            if (document.body.classList.contains('has-full-assistant')) setFull(false);
            else close();
        }
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.target.matches('textarea')) {
            event.preventDefault();
            if (!event.target.form.querySelector('[type=submit]').disabled) event.target.form.requestSubmit();
        }
    });

    document.querySelector('main').addEventListener('htmx:afterSettle', showRequirements);

    panel.addEventListener('htmx:configRequest', event => {
        event.detail.parameters.page = currentPage();
    });

    panel.addEventListener('htmx:beforeSwap', () => {
        const text = conversation.querySelector('textarea');
        if (!text) return;
        const isSent = text.form.classList.contains('htmx-request');
        question = {value: isSent ? '' : text.value, focused: panel.contains(document.activeElement)};
        const messages = getMessages();
        position = isSent || isAtEnd(messages) ? null : messages.scrollTop;
    });

    panel.addEventListener('htmx:afterSwap', () => {
        failed.hidden = true;
        htmx.process(conversation.querySelector('[data-assistant-form]'));
        const text = conversation.querySelector('textarea');
        if (text && question) {
            text.value = question.value;
            if (question.focused) text.focus();
        }
        conversation.querySelectorAll('a[href]').forEach(link => {
            if (link.host === location.host) return;
            link.target = '_blank';
            link.rel = 'noopener';
        });
        showRequirements();
        const messages = getMessages();
        messages.scrollTop = position ?? messages.scrollHeight;
        if ('pageChanged' in messages.dataset) isOutdated = true;
        if (messages.dataset.pageToOpen) showPage(messages.dataset.pageToOpen);
        else if (isOutdated && !isBusy()) showChanges();
    });

    ['htmx:responseError', 'htmx:sendError'].forEach(name => {
        panel.addEventListener(name, () => {
            failed.hidden = false;
        });
    });

    sessionStorage.removeItem(DRAFT);

    document.addEventListener('DOMContentLoaded', () => {
        if (!sessionStorage.getItem(OPEN)) return;
        open();
        setFull(sessionStorage.getItem(FULL) === currentPage());
    });
})();

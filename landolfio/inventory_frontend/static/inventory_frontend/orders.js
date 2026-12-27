(function () {
    'use strict';

    const VAT_PERCENTAGE = 21;

    const readJSON = id => JSON.parse(document.getElementById(id).textContent);
    const toCents = value => Math.round((Number(value) || 0) * 100);

    function formatAmount(cents, symbol) {
        const amount = (Math.abs(cents) / 100).toLocaleString(
            document.documentElement.lang, {minimumFractionDigits: 2, maximumFractionDigits: 2}
        );
        return (cents < 0 ? '− ' : '') + symbol + amount;
    }

    function getSymbol(form) {
        const currency = form.querySelector('[data-currency]');
        return currency ? readJSON('currency-symbols')[currency.value] : form.dataset.symbol || '€';
    }

    function getQuantity(line) {
        const quantity = line && line.querySelector('[data-quantity]');
        return quantity ? Number(quantity.value) || 0 : 1;
    }

    function isFilledIn(line) {
        const category = line.querySelector('[data-category]');
        return !category || Array.from(line.querySelectorAll('[data-category], [data-size], input:not([data-quantity])'))
            .some(input => input.value.trim());
    }

    function sumPrices(scope) {
        let cents = 0;
        scope.querySelectorAll('[data-price]').forEach(input => {
            const line = input.closest('[data-line]');
            const priceFor = line && line.querySelector('[data-price-for]');
            const times = priceFor && priceFor.value === 'together' ? 1 : getQuantity(line);
            const subtracted = input.closest('[data-subtract]');
            const sign = subtracted && !subtracted.contains(scope) ? -1 : 1;
            cents += sign * times * toCents(input.value);
        });
        return cents;
    }

    function getVat(form) {
        const kind = form.querySelector('[name="kind"]:checked');
        const vat = form.querySelector('[name="vat"]:checked');
        if (!vat) return form.dataset.vat || '';
        return !kind || kind.value === 'vat' ? vat.value : '';
    }

    function updateVat(form, symbol) {
        const vat = getVat(form);
        const total = sumPrices(form);
        const added = Math.round(total * VAT_PERCENTAGE / 100);
        form.querySelectorAll('[data-for-vat]').forEach(node => {
            node.hidden = !node.dataset.forVat.split(' ').includes(vat);
        });
        form.querySelectorAll('[data-total-vat]').forEach(node => { node.textContent = formatAmount(added, symbol); });
        form.querySelectorAll('[data-total-with-vat]').forEach(node => { node.textContent = formatAmount(total + added, symbol); });
    }

    function chooseVatForCurrency(form) {
        const vat = getSymbol(form) === '€' ? 'included' : 'none';
        const input = form.querySelector(`[name="vat"][value="${vat}"]`);
        if (input) input.checked = true;
    }

    function updateTotals(form) {
        const symbol = getSymbol(form);
        const lines = Array.from(form.querySelectorAll('[data-line]')).filter(isFilledIn);
        const count = lines.reduce((total, line) => total + getQuantity(line), 0);
        form.querySelectorAll('[data-count]').forEach(node => { node.textContent = count; });
        form.querySelectorAll('[data-total]').forEach(node => {
            node.textContent = formatAmount(sumPrices(node.closest('[data-sum]') || form), symbol);
        });
        form.querySelectorAll('[data-symbol]').forEach(node => { node.textContent = symbol; });
        form.querySelectorAll('[data-foreign]').forEach(node => { node.hidden = symbol === '€'; });
        updateVat(form, symbol);
    }

    function updateSizes(line) {
        const sizes = line.querySelector('[data-size]');
        const category = line.querySelector('[data-category]').value;
        const categories = readJSON('size-categories');
        Array.from(sizes.options).forEach(option => {
            const fits = !option.value || !category || categories[option.value].includes(Number(category));
            option.hidden = option.disabled = !fits;
            if (!fits && option.selected) sizes.value = '';
        });
    }

    function updatePriceFor(line) {
        const priceFor = line.querySelector('[data-price-for]');
        if (priceFor) priceFor.hidden = getQuantity(line) < 2;
    }

    function updateLine(line) {
        if (line.querySelector('[data-category]')) updateSizes(line);
        updatePriceFor(line);
    }

    function addLine(section) {
        const lines = section.querySelector('[data-lines]');
        const line = section.querySelector('[data-line-template]').content.firstElementChild.cloneNode(true);
        const previous = lines.querySelector('[data-line]:last-child [data-category]');
        if (previous) line.querySelector('[data-category]').value = previous.value;
        lines.append(line);
        updateLine(line);
        const first = line.querySelector('input, select');
        first.focus();
        if (first.select) first.select();
    }

    function getSamePrices(button) {
        const form = button.closest('form');
        const key = button.dataset.samePrice || button.dataset.dividePrice;
        return Array.from(form.querySelectorAll(`[data-same="${key}"]`));
    }

    function dividePrice(inputs) {
        const total = toCents(inputs[0].value);
        inputs.forEach((input, index) => {
            const part = Math.round(total * (index + 1) / inputs.length) - Math.round(total * index / inputs.length);
            input.value = (part / 100).toFixed(2);
        });
    }

    function hideSavedCosts(form) {
        form.querySelectorAll('[data-saved-cost]').forEach(node => { node.hidden = true; });
    }

    function initOrder(form) {
        form.querySelectorAll('[data-line]').forEach(updateLine);
        form.addEventListener('click', event => {
            const button = event.target.closest('button');
            if (!button) return;
            if ('addLine' in button.dataset) addLine(button.closest('[data-line-section]'));
            if ('removeLine' in button.dataset) button.closest('[data-line]').remove();
            if ('samePrice' in button.dataset) {
                const inputs = getSamePrices(button);
                inputs.forEach(input => { input.value = inputs[0].value; });
            }
            if ('dividePrice' in button.dataset) dividePrice(getSamePrices(button));
            if ('samePrice' in button.dataset || 'dividePrice' in button.dataset) hideSavedCosts(form);
            updateTotals(form);
        });
        form.addEventListener('input', event => {
            const line = event.target.closest('[data-line]');
            if (line && event.target.matches('[data-category], [data-quantity]')) updateLine(line);
            if (event.target.matches('[data-currency]')) chooseVatForCurrency(form);
            hideSavedCosts(form);
            updateTotals(form);
        });
        form.addEventListener('picked', () => updateTotals(form));
        updateTotals(form);
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('form[data-order]').forEach(initOrder);
    });
})();

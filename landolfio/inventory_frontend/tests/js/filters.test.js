'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {runScript} = require('./browser');

function createBox(value, dataset = {}, checked = false) {
    return {name: 'status', value, dataset, checked, indeterminate: false};
}

function openFilters(boxes) {
    const listeners = {};
    const start = [];
    const form = {
        elements: boxes,
        getAttribute: () => '/list/',
        querySelector: () => null,
        querySelectorAll: selector => boxes.filter(
            box => (selector === '[data-group]' ? 'group' : 'isGroup') in box.dataset
        ),
        addEventListener: (name, listener) => { listeners[name] = listener; },
    };
    runScript('filters.js', {
        landolfio: {onSettle() {}},
        document: {
            addEventListener: (name, listener) => { if (name === 'DOMContentLoaded') start.push(listener); },
            getElementById: id => (id === 'filter-form' ? form : null),
            body: {addEventListener: (name, listener) => { listeners[name] = listener; }},
        },
    });
    start.forEach(listener => listener());
    return {
        click(box) {
            box.checked = !box.checked;
            listeners.change({target: box});
        },
        getStatuses() {
            const formData = new FormData();
            boxes.filter(box => box.checked).forEach(box => formData.append('status', box.value));
            listeners['htmx:configRequest']({detail: {path: '/list/', formData}});
            return formData.getAll('status');
        },
    };
}

test('a group and what is in it are chosen together', () => {
    const [issued, rent, loan, available] = [
        createBox('issued', {isGroup: ''}),
        createBox('issued_rent', {group: 'issued'}),
        createBox('issued_loan', {group: 'issued'}),
        createBox('available'),
    ];
    const filters = openFilters([issued, rent, loan, available]);

    filters.click(issued);
    assert.ok(rent.checked && loan.checked && !available.checked);
    assert.deepEqual(filters.getStatuses(), ['issued']);

    filters.click(loan);
    assert.ok(!issued.checked && issued.indeterminate);
    assert.deepEqual(filters.getStatuses(), ['issued_rent']);

    filters.click(available);
    filters.click(loan);
    assert.ok(issued.checked && !issued.indeterminate);
    assert.deepEqual(filters.getStatuses(), ['issued', 'available']);

    filters.click(issued);
    assert.deepEqual(filters.getStatuses(), ['available']);
});

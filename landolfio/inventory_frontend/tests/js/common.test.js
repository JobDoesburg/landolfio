'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {runScript} = require('./browser');

const {joinNumber, findByNumber, post} = runScript('common.js', {
    document: {body: {getAttribute: () => '{"X-CSRFToken": "token"}'}},
    fetch: async url => ({ok: url === '/ok/', type: url === '/redirect/' ? 'opaqueredirect' : 'basic'}),
}).landolfio;

test('a number can be typed in every way', () => {
    for (const text of ['C12', 'c 12', 'C-12', ' c12 ']) assert.equal(joinNumber(text), 'c12');
});

test('only the whole number is a match', () => {
    const assets = [{name: 'C121'}, {name: 'C-12'}, {name: 'VLA 28'}];
    assert.equal(findByNumber(assets, 'c 12'), assets[1]);
    assert.equal(findByNumber(assets, 'vla28'), assets[2]);
    assert.equal(findByNumber(assets, 'c1'), undefined);
});

test('an error of the server is not mistaken for success', async () => {
    await post('/ok/');
    await post('/redirect/', null, {redirect: 'manual'});
    await assert.rejects(post('/error/'));
});

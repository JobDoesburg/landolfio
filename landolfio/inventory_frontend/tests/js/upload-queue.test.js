'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {runScript, createDatabase, createRequests} = require('./browser');

const SAVED = {status: 201, data: {delete_url: '/delete/'}};

/* A queue in which waiting takes no time, except before failed photos are sent again. */
function createQueue({answer, database = createDatabase(), locks}) {
    const changes = [];
    let retry = null;
    const context = runScript('upload-queue.js', {
        document: {addEventListener() {}, visibilityState: 'visible'},
        navigator: {locks},
        indexedDB: database,
        XMLHttpRequest: createRequests(answer),
        Blob, FormData, crypto,
        fetch: async () => ({ok: true}),
        setTimeout: (callback, delay) => {
            if (delay === 20000) retry = callback;
            else if (delay !== 45000) return setImmediate(callback);
            return null;
        },
        clearTimeout() {},
    });
    const queue = context.createUploadQueue('token', upload => changes.push(upload.state));
    const until = async state => {
        for (let i = 0; i < 500; i++) {
            if (queue.uploads.length && queue.uploads.every(upload => upload.state === state)) return;
            await new Promise(setImmediate);
        }
        assert.fail(`${queue.uploads.map(upload => upload.state)} instead of ${state}`);
    };
    return {queue, database, changes, until, retry: () => retry()};
}

const add = (queue, name = 'foto.png') => queue.add(new Blob(['photo']), name, 'V1', '/upload/');

test('a photo is kept until the server has it', async () => {
    let filesDuringUpload = null;
    const database = createDatabase();
    const {queue, until} = createQueue({
        database,
        answer: () => {
            filesDuringUpload = database.files.size;
            return SAVED;
        },
    });
    add(queue);
    await until('saved');
    assert.equal(filesDuringUpload, 1);
    assert.equal(database.files.size, 0);
    assert.equal(queue.uploads[0].deleteUrl, '/delete/');
});

test('a photo that could not be sent is sent again with the same id', async () => {
    const ids = [];
    let isDown = true;
    const {queue, database, until, retry} = createQueue({
        answer: (_url, body) => {
            ids.push(body.get('upload_id'));
            return isDown ? {status: 503} : SAVED;
        },
    });
    add(queue);
    await until('failed');
    assert.equal(ids.length, 3);
    assert.equal(database.files.size, 1);
    isDown = false;
    retry();
    await until('saved');
    assert.equal(new Set(ids).size, 1);
    assert.equal(database.files.size, 0);
});

test('only what can never be saved is dropped', async () => {
    const cases = [
        [{status: 400, data: {error: 'Empty'}}, 'rejected', 0],
        [{status: 404, data: {error: 'Gone'}}, 'rejected', 0],
        [{status: 413}, 'rejected', 0],
        [{status: 403}, 'failed', 1],
        [{status: 404}, 'failed', 1],
        [{status: 200}, 'failed', 1],
        [{status: 0}, 'failed', 1],
    ];
    for (const [response, state, kept] of cases) {
        const {queue, database, until} = createQueue({answer: () => response});
        add(queue);
        await until(state);
        assert.equal(database.files.size, kept, `status ${response.status}`);
    }
});

test('what was not sent yet is sent when the page is opened again', async () => {
    const database = createDatabase();
    const first = createQueue({database, answer: () => ({status: 0})});
    add(first.queue, 'een.png');
    add(first.queue, 'twee.png');
    await first.until('failed');
    const names = [];
    const second = createQueue({
        database,
        answer: (_url, body) => {
            names.push(body.get('file').name);
            return SAVED;
        },
    });
    await second.until('saved');
    assert.deepEqual(names.sort(), ['een.png', 'twee.png']);
    assert.equal(database.files.size, 0);
});

test('a photo that another tab already sent is not sent again', async () => {
    let requests = 0;
    const database = createDatabase();
    const locks = {
        request: async (_name, callback) => {
            while (!database.files.size) await new Promise(setImmediate);
            database.files.clear();
            return callback();
        },
    };
    const {queue, until} = createQueue({
        database,
        locks,
        answer: () => {
            requests++;
            return SAVED;
        },
    });
    add(queue);
    await until('saved');
    assert.equal(requests, 0);
});

test('at most three photos are sent at the same time', async () => {
    let active = 0;
    let most = 0;
    const {queue, until} = createQueue({
        answer: async () => {
            most = Math.max(most, ++active);
            await new Promise(setImmediate);
            active--;
            return SAVED;
        },
    });
    for (let i = 0; i < 8; i++) add(queue, `${i}.png`);
    await until('saved');
    assert.equal(most, 3);
});

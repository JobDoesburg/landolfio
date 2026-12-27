'use strict';

const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SCRIPTS = path.join(__dirname, '../../static/inventory_frontend');

/* Run one of our scripts with only the given parts of a browser. */
function runScript(name, browser) {
    const context = vm.createContext({console, setTimeout, clearTimeout, ...browser});
    context.window = Object.assign(context, {addEventListener() {}});
    vm.runInContext(fs.readFileSync(path.join(SCRIPTS, name), 'utf8'), context, {filename: name});
    return context;
}

/* An IndexedDB with one store, that can be kept to imitate opening the page again. */
function createDatabase(files = new Map()) {
    const store = {
        put: item => { files.set(item.id, item); },
        delete: id => { files.delete(id); },
        getKey: id => (files.has(id) ? id : undefined),
        getAll: () => Array.from(files.values()),
    };
    const transaction = () => {
        const current = {
            objectStore: () => Object.fromEntries(Object.entries(store).map(
                ([name, action]) => [name, value => ({result: action(value)})]
            )),
        };
        setImmediate(() => current.oncomplete());
        return current;
    };
    const open = () => {
        const request = {result: {transaction}};
        setImmediate(() => request.onsuccess());
        return request;
    };
    return {files, open};
}

/* Requests that are answered by a function, which can also be asynchronous. */
function createRequests(answer) {
    return class {
        constructor() {
            this.upload = {};
        }

        open(method, url) {
            this.url = url;
        }

        setRequestHeader() {}

        abort() {
            this.finish({status: 0});
        }

        async send(body) {
            this.finish(await answer(this.url, body));
        }

        finish({status, data}) {
            Object.assign(this, {status, response: data});
            this.onloadend();
        }
    };
}

module.exports = {runScript, createDatabase, createRequests};

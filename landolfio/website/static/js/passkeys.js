(() => {
    const supported = Boolean(
        window.PublicKeyCredential
        && PublicKeyCredential.parseCreationOptionsFromJSON
        && PublicKeyCredential.parseRequestOptionsFromJSON
    );

    async function post(url, body) {
        const headers = {
            Accept: 'application/json',
            'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]').value,
        };
        if (body && !(body instanceof FormData)) {
            headers['Content-Type'] = 'application/json';
            body = JSON.stringify(body);
        }
        const response = await fetch(url, {method: 'POST', headers, body});
        const isJson = (response.headers.get('Content-Type') || '').includes('application/json');
        const data = isJson ? await response.json() : {};
        if (!response.ok || !isJson) throw Object.assign(new Error(url), {name: data.code || 'other'});
        return data;
    }

    function showError(container, error) {
        const alerts = Array.from(container.querySelectorAll('[data-passkey-error]'));
        const name = error && (error.name === 'AbortError' ? 'NotAllowedError' : error.name);
        const match = error && (alerts.find(alert => alert.dataset.passkeyError === name)
            || alerts.find(alert => alert.dataset.passkeyError === 'other'));
        alerts.forEach(alert => { alert.hidden = alert !== match; });
        if (error) console.error(error);
    }

    function initLogin(container) {
        const button = container.querySelector('button');
        const username = document.getElementById('id_username');
        const next = document.querySelector('#login-form [name=next]');
        let begun = Promise.resolve();
        let controller = null;

        async function ask(mediation) {
            if (controller) controller.abort();
            controller = new AbortController();
            const {signal} = controller;
            begun = begun.catch(() => {}).then(() => post(container.dataset.begin));
            const publicKey = PublicKeyCredential.parseRequestOptionsFromJSON(await begun);
            return navigator.credentials.get({publicKey, mediation, signal});
        }

        async function logIn(credential) {
            const query = new URLSearchParams({next: next.value});
            const data = await post(`${container.dataset.complete}?${query}`, credential);
            window.location.assign(data.redirect_url);
        }

        async function suggest() {
            if (!PublicKeyCredential.isConditionalMediationAvailable) return;
            if (!await PublicKeyCredential.isConditionalMediationAvailable()) return;
            username.autocomplete = 'username webauthn';
            const credential = await ask('conditional').catch(() => null);
            if (credential) await logIn(credential).catch(error => showError(container, error));
        }

        button.addEventListener('click', async () => {
            button.disabled = true;
            showError(container, null);
            try {
                await logIn(await ask('optional'));
            } catch (error) {
                showError(container, error);
                button.disabled = false;
            }
        });
        container.hidden = false;
        suggest();
    }

    function initAdd(form) {
        const button = form.querySelector('[type=submit]');
        form.addEventListener('submit', async event => {
            event.preventDefault();
            button.disabled = true;
            showError(form, null);
            try {
                const options = await post(form.dataset.begin, new FormData(form));
                const publicKey = PublicKeyCredential.parseCreationOptionsFromJSON(options);
                await post(form.dataset.complete, await navigator.credentials.create({publicKey}));
                window.location.reload();
            } catch (error) {
                showError(form, error);
                button.disabled = false;
            }
        });
        form.hidden = false;
    }

    document.querySelectorAll('form[data-confirm]').forEach(form => {
        form.addEventListener('submit', event => {
            if (!confirm(form.dataset.confirm)) event.preventDefault();
        });
    });
    if (supported) {
        document.querySelectorAll('[data-passkey-login]').forEach(initLogin);
        document.querySelectorAll('form[data-passkey-add]').forEach(initAdd);
    } else {
        document.querySelectorAll('[data-passkey-unsupported]').forEach(node => { node.hidden = false; });
    }
})();

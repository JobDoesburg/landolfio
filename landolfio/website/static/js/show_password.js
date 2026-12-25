document.querySelectorAll('[data-show-password]').forEach(wrapper => {
    const checkbox = wrapper.querySelector('input');
    const fields = wrapper.closest('form').querySelectorAll('input[type=password]');
    wrapper.hidden = false;
    checkbox.checked = false;
    checkbox.addEventListener('change', () => {
        fields.forEach(field => { field.type = checkbox.checked ? 'text' : 'password'; });
    });
    wrapper.closest('form').addEventListener('submit', () => {
        fields.forEach(field => { field.type = 'password'; });
    });
});

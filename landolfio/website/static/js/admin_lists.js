document.addEventListener('DOMContentLoaded', () => {
    const list = document.getElementById('result_list');
    if (!list) return;
    const labels = Array.from(list.querySelectorAll('thead th'), header => {
        const text = header.querySelector('.text');
        return text ? text.textContent.trim() : '';
    });
    const toggle = document.getElementById('action-toggle');
    if (toggle) toggle.closest('th').dataset.label = toggle.getAttribute('aria-label') || '';
    list.querySelectorAll('tbody tr').forEach(row => {
        Array.from(row.children).forEach((cell, index) => {
            cell.dataset.label = labels[index] || '';
            const text = cell.textContent.trim();
            if ((text === '' || text === '-') && !cell.querySelector('img, input, select')) cell.classList.add('is-empty');
        });
    });
});

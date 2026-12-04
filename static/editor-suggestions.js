/**
 * Right-click menu for selected text in the Quill editors: "shorter", "longer",
 * "more detail", ... The AI returns several versions; clicking one replaces the
 * selection. Shift + right-click opens the browser's own menu (e.g. spell-check).
 */
(function () {
    const ACTIONS = [
        ['shorter', 'bi-arrows-collapse', 'Shorter'],
        ['longer', 'bi-arrows-expand', 'Longer'],
        ['detailed', 'bi-zoom-in', 'More detailed'],
        ['vivid', 'bi-brush', 'More vivid'],
        ['simpler', 'bi-text-paragraph', 'Simpler'],
        ['dialogue', 'bi-chat-quote', 'As dialogue'],
        ['tension', 'bi-lightning', 'More tension'],
        ['emotion', 'bi-heart', 'More emotion'],
        ['rephrase', 'bi-arrow-repeat', 'Rephrase'],
        ['polish', 'bi-spellcheck', 'Fix grammar and style'],
    ];
    const COUNT = 3;

    let menu = null;      // the open menu element
    let state = null;     // {quill, range, text, request, abort}

    const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    const words = s => ((s || '').match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu) || []).length;
    // The editor shows formatted text, so drop markdown emphasis the model may add
    const plain = s => s.replace(/\*\*(.+?)\*\*/gs, '$1').replace(/(^|[^\w*])\*(\S(?:.*?\S)?)\*(?![\w*])/gs, '$1$2');

    function close() {
        if (state && state.abort) state.abort.abort();
        if (menu) menu.remove();
        menu = null;
        state = null;
    }

    function place(x, y) {
        const pad = 8;
        const r = menu.getBoundingClientRect();
        menu.style.left = Math.max(pad, Math.min(x, window.innerWidth - r.width - pad)) + 'px';
        menu.style.top = Math.max(pad, Math.min(y, window.innerHeight - r.height - pad)) + 'px';
    }

    function render(html) {
        const x = parseFloat(menu.style.left) || 0, y = parseFloat(menu.style.top) || 0;
        menu.innerHTML = html;
        place(x, y);
    }

    function showActions() {
        const items = ACTIONS.map(([key, icon, label]) =>
            `<button type="button" class="dropdown-item" data-action="${key}"><i class="bi ${icon} me-2"></i>${esc(t(label))}</button>`
        ).join('');
        render(`
            <h6 class="dropdown-header">${esc(t('Rewrite the selection'))} · ${words(state.text)} ${esc(t('words'))}</h6>
            ${items}
            <div class="dropdown-divider"></div>
            <form class="px-3 pb-2 suggest-custom">
                <div class="input-group input-group-sm">
                    <input type="text" class="form-control" name="instruction" placeholder="${esc(t('Own instruction, e.g. from her point of view'))}">
                    <button class="btn btn-primary" type="submit" title="${esc(t('Get suggestions'))}"><i class="bi bi-send"></i></button>
                </div>
            </form>
            <div class="px-3 small text-muted">${esc(t('Shift + right-click: browser menu'))}</div>`);
        menu.querySelectorAll('[data-action]').forEach(b =>
            b.addEventListener('click', () => request({ action: b.dataset.action, label: b.textContent.trim() })));
        menu.querySelector('.suggest-custom').addEventListener('submit', e => {
            e.preventDefault();
            const instruction = e.target.instruction.value.trim();
            if (instruction) request({ action: 'custom', instruction, label: instruction });
        });
    }

    async function request(req) {
        state.request = req;
        render(`
            <h6 class="dropdown-header">${esc(req.label)}</h6>
            <div class="px-3 py-2 d-flex align-items-center gap-2">
                <span class="spinner-border spinner-border-sm"></span>
                <span>${esc(t('Generating suggestions…'))}</span>
            </div>
            <div class="px-3 pb-1"><button type="button" class="btn btn-sm btn-outline-secondary suggest-cancel">${esc(t('Cancel'))}</button></div>`);
        menu.querySelector('.suggest-cancel').addEventListener('click', close);

        const { quill, range, text } = state;
        state.abort = new AbortController();
        try {
            const response = await fetch('/inline_suggestions', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: state.abort.signal,
                body: JSON.stringify({
                    text,
                    action: req.action,
                    instruction: req.instruction || '',
                    count: COUNT,
                    before: quill.getText(Math.max(0, range.index - 2000), Math.min(range.index, 2000)),
                    after: quill.getText(range.index + range.length, 2000),
                }),
            });
            const data = await response.json();
            if (!menu) return;
            if (!response.ok || data.error) throw new Error(data.error || response.statusText);
            showSuggestions(data.suggestions.map(plain));
        } catch (err) {
            if (err.name === 'AbortError' || !menu) return;
            render(`
                <h6 class="dropdown-header">${esc(req.label)}</h6>
                <div class="px-3 py-2 text-danger small suggest-error"></div>
                <div class="px-3 pb-1 d-flex gap-2">
                    <button type="button" class="btn btn-sm btn-primary suggest-retry">${esc(t('Try again'))}</button>
                    <button type="button" class="btn btn-sm btn-outline-secondary suggest-back">${esc(t('Back'))}</button>
                </div>`);
            menu.querySelector('.suggest-error').textContent = err.message;
            menu.querySelector('.suggest-retry').addEventListener('click', () => request(req));
            menu.querySelector('.suggest-back').addEventListener('click', showActions);
        }
    }

    function showSuggestions(suggestions) {
        const before = words(state.text);
        const cards = suggestions.map((s, i) => {
            const n = words(s);
            const diff = n - before;
            return `<button type="button" class="suggestion-option" data-index="${i}">
                        <span class="suggestion-meta">${esc(t('Suggestion'))} ${i + 1} · ${n} ${esc(t('words'))} (${diff >= 0 ? '+' : ''}${diff})</span>
                        <span class="suggestion-text">${esc(s)}</span>
                    </button>`;
        }).join('');
        render(`
            <h6 class="dropdown-header">${esc(state.request.label)} · ${esc(t('click a suggestion to use it'))}</h6>
            <div class="suggestion-list px-2">${cards}</div>
            <div class="px-3 pt-1 pb-1 d-flex gap-2">
                <button type="button" class="btn btn-sm btn-outline-primary suggest-again"><i class="bi bi-arrow-repeat"></i> ${esc(t('New suggestions'))}</button>
                <button type="button" class="btn btn-sm btn-outline-secondary suggest-back">${esc(t('Back'))}</button>
            </div>`);
        menu.querySelectorAll('.suggestion-option').forEach(b =>
            b.addEventListener('click', () => apply(suggestions[+b.dataset.index])));
        menu.querySelector('.suggest-again').addEventListener('click', () => request(state.request));
        menu.querySelector('.suggest-back').addEventListener('click', showActions);
    }

    function apply(replacement) {
        const { quill, range, text } = state;
        // The text may have moved if the editor changed meanwhile: find the selection again.
        let index = range.index;
        if (quill.getText(index, range.length) !== text) {
            index = quill.getText().indexOf(text);
            if (index < 0) {
                alert(t('The selected text has changed in the meantime. Select it again.'));
                close();
                return;
            }
        }
        quill.deleteText(index, text.length, Quill.sources.USER);
        quill.insertText(index, replacement, Quill.sources.USER);
        quill.setSelection(index, replacement.length, Quill.sources.USER);
        close();
    }

    document.addEventListener('contextmenu', e => {
        if (e.shiftKey) return;
        const root = e.target.closest && e.target.closest('.ql-editor');
        const editorEl = root && root.closest('.quill-editor');
        const quill = editorEl && editorEl.quill;
        if (!quill || !quill.isEnabled()) return;
        const range = quill.getSelection();
        if (!range || range.length === 0) return;
        const text = quill.getText(range.index, range.length);
        if (!text.trim()) return;

        e.preventDefault();
        close();
        state = { quill, range: { ...range }, text };
        menu = document.createElement('div');
        menu.className = 'dropdown-menu show shadow suggestion-menu';
        menu.style.left = e.clientX + 'px';
        menu.style.top = e.clientY + 'px';
        document.body.appendChild(menu);
        showActions();
    });

    document.addEventListener('mousedown', e => {
        if (menu && !menu.contains(e.target)) close();
    });
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape' && menu) close();
    });
    window.addEventListener('resize', close);
})();

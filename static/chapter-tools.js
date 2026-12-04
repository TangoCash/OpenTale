/** Live word count and version history for chapter editors (see includes/chapter_tools.html). */
(function () {
    function countWords(text) {
        const m = (text || '').match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu);
        return m ? m.length : 0;
    }

    function setup(tools) {
        const chapter = tools.dataset.chapter;
        const kind = tools.dataset.kind || '';
        const minWords = parseInt(tools.dataset.minWords, 10) || 0;
        const editorEl = document.getElementById(tools.dataset.editor);
        const badge = tools.querySelector('.word-count-badge');
        const modalEl = tools.nextElementSibling;
        const list = modalEl.querySelector('.history-list');
        const preview = modalEl.querySelector('.history-preview');
        const restoreBtn = modalEl.querySelector('.history-restore-btn');
        let selected = null;

        function updateCount() {
            const handler = editorEl && editorEl.quillHandler;
            if (!handler) return;
            const words = countWords(handler.quill.getText());
            badge.textContent = minWords ? `${words.toLocaleString()} / ${minWords.toLocaleString()} ${t('words')}` : `${words.toLocaleString()} ${t('words')}`;
            badge.className = 'badge word-count-badge ' + (!minWords ? 'bg-secondary' : words >= minWords ? 'bg-success' : words >= minWords * 0.8 ? 'bg-warning text-dark' : 'bg-danger');
        }

        // The Quill editor is created by its own script; wait for it.
        const wait = setInterval(() => {
            if (editorEl && editorEl.quillHandler) {
                clearInterval(wait);
                editorEl.quillHandler.quill.on('text-change', updateCount);
                updateCount();
            }
        }, 200);

        tools.querySelector('.history-btn').addEventListener('click', () => {
            selected = null;
            restoreBtn.disabled = true;
            preview.classList.add('d-none');
            list.textContent = t('Loading…');
            bootstrap.Modal.getOrCreateInstance(modalEl).show();
            fetch(`/chapter_history/${chapter}?kind=${kind}`).then(r => r.json()).then(versions => {
                list.textContent = '';
                if (!versions.length) {
                    list.textContent = t('No earlier versions yet.');
                    return;
                }
                versions.forEach(v => {
                    const item = document.createElement('button');
                    item.type = 'button';
                    item.className = 'list-group-item list-group-item-action';
                    const head = document.createElement('div');
                    head.className = 'd-flex justify-content-between';
                    const when = document.createElement('strong');
                    when.textContent = v.time;
                    const words = document.createElement('span');
                    words.className = 'small text-muted';
                    words.textContent = `${v.words.toLocaleString()} ${t('words')}`;
                    head.append(when, words);
                    const text = document.createElement('div');
                    text.className = 'small text-muted text-truncate';
                    text.textContent = v.preview;
                    item.append(head, text);
                    item.addEventListener('click', () => {
                        list.querySelectorAll('.active').forEach(el => el.classList.remove('active'));
                        item.classList.add('active');
                        fetch(`/chapter_history/${chapter}/${v.id}?kind=${kind}`).then(r => r.json()).then(d => {
                            selected = v.id;
                            preview.textContent = d.content || '';
                            preview.classList.remove('d-none');
                            restoreBtn.disabled = false;
                        });
                    });
                    list.appendChild(item);
                });
            });
        });

        restoreBtn.addEventListener('click', () => {
            if (!selected || !confirm(t('Replace the current text with this version? The current text is kept in the history.'))) return;
            fetch(`/chapter_restore/${chapter}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ kind: kind, version_id: selected }),
            }).then(r => r.json()).then(d => {
                if (!d.success) { alert(d.error || t('Restore failed.')); return; }
                if (editorEl && editorEl.quillHandler) editorEl.quillHandler.updateEditorWithMarkdown(d.content);
                bootstrap.Modal.getOrCreateInstance(modalEl).hide();
            });
        });
    }

    document.addEventListener('DOMContentLoaded', () => document.querySelectorAll('.chapter-tools').forEach(setup));
})();

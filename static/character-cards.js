/*
 * Character cards: shows the character document as one card per character, with
 * "regenerate" and "delete" on each card and "add character" below. The document
 * itself stays the source: every action rewrites it in the editor and saves it.
 */
(function () {
    'use strict';

    const HEADER_RES = [
        /^\s*\[([^\]\n]{1,80})\]\s*:?\s*$/,          // [Name]:
        /^\s*#{1,4}\s+(.{1,80}?)\s*:?\s*$/,          // ### Name
        /^\s*\*\*([^*\n]{1,80})\*\*\s*:?\s*$/        // **Name**
    ];
    const FIELD_RE = /^\s*[-*•+]\s+\**([^:*\n]{1,40}?)\**\s*:\s*\**\s*(.*)$/;
    const ROLE_RE = /^(role|rolle|rôle|rol|ruolo|papel|função|funcion|función)$/i;

    // Turndown escapes markdown characters ("\[Name\]:"); undo that for parsing.
    function unescapeMd(line) {
        return line.replace(/\\([\\\[\]*_\-#>.!`+])/g, '$1');
    }

    function escapeHtml(text) {
        return String(text)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function headerName(line) {
        const plain = unescapeMd(line);
        if (FIELD_RE.test(plain)) return null;
        for (const re of HEADER_RES) {
            const m = plain.match(re);
            if (m) {
                const name = m[1].replace(/\*\*/g, '').replace(/^\[|\]$/g, '').trim();
                if (name && !/^CHARACTER_PROFILES$/i.test(name)) return name;
            }
        }
        return null;
    }

    function parseFields(lines) {
        const fields = [];
        lines.forEach(function (line) {
            const plain = unescapeMd(line);
            const m = plain.match(FIELD_RE);
            if (m) {
                fields.push({ label: m[1].trim(), value: m[2].replace(/\*\*/g, '').trim() });
            } else if (plain.trim() && fields.length) {
                fields[fields.length - 1].value += ' ' + plain.replace(/\*\*/g, '').trim();
            }
        });
        return fields;
    }

    function parse(markdown) {
        const preamble = [];
        const blocks = [];
        let current = null;
        (markdown || '').split('\n').forEach(function (line) {
            const name = headerName(line);
            const plain = unescapeMd(line);
            if (name) {
                current = { name: name, lines: [plain] };
                blocks.push(current);
            } else if (current) {
                current.lines.push(plain);
            } else {
                preamble.push(plain);
            }
        });
        return {
            preamble: preamble.join('\n').trim(),
            blocks: blocks.map(function (b) {
                return { name: b.name, text: b.lines.join('\n').trim(), fields: parseFields(b.lines.slice(1)) };
            })
        };
    }

    function join(doc) {
        return [doc.preamble].concat(doc.blocks.map(function (b) { return b.text; }))
            .filter(function (part) { return part && part.trim(); })
            .join('\n\n') + '\n';
    }

    function init() {
        const container = document.getElementById('characterCards');
        const editorEl = document.getElementById('charactersEditor');
        if (!container || !editorEl) return;
        if (!editorEl.quillHandler) {           // the editor is created on DOM ready
            setTimeout(init, 100);
            return;
        }
        const handler = editorEl.quillHandler;
        const textEditor = document.getElementById('charactersTextEditor');
        const open = new Set();
        let doc = parse(handler.hiddenInput.value);
        let busy = false;

        // Saved as plain markdown: the editor's own export escapes brackets and
        // underscores ("\[Name\]"), which would end up in the AI prompts.
        function save(markdown) {
            $.post('/save_characters', { characters: markdown })
                .fail(function () { alert(t('Error saving characters. Please try again.')); });
        }

        function setDocument(newDoc) {
            doc = newDoc;
            const markdown = join(doc);
            handler.updateEditorWithMarkdown(markdown);
            render();
            save(markdown);
        }

        function others(index) {
            return doc.blocks.filter(function (_, i) { return i !== index; })
                .map(function (b) { return b.text; }).join('\n\n');
        }

        function request(profile, othersText, instruction) {
            return fetch('/regenerate_character', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ profile: profile, others: othersText, instruction: instruction })
            }).then(function (r) {
                return r.json().then(function (data) {
                    if (!r.ok || !data.success) throw new Error(data.error || r.statusText);
                    return data.profile;
                });
            });
        }

        function setBusy(on, card) {
            busy = on;
            container.querySelectorAll('button').forEach(function (b) { b.disabled = on; });
            const add = document.getElementById('addCharacterBtn');
            if (add) add.disabled = on;
            if (card) card.classList.toggle('opacity-50', on);
            const spinner = document.getElementById('characterCardsBusy');
            if (spinner) spinner.classList.toggle('d-none', !on);
        }

        function regenerate(index, card) {
            const wish = prompt(t('What should change? (optional)'), '');
            if (wish === null) return;
            setBusy(true, card);
            request(doc.blocks[index].text, others(index), wish)
                .then(function (profile) {
                    const replacement = parse(profile).blocks;
                    const newDoc = { preamble: doc.preamble, blocks: doc.blocks.slice() };
                    if (replacement.length) {
                        newDoc.blocks.splice(index, 1, replacement[0]);
                    } else {
                        newDoc.blocks[index] = { name: doc.blocks[index].name, text: profile.trim(), fields: parseFields(profile.split('\n')) };
                    }
                    setBusy(false, card);
                    setDocument(newDoc);
                })
                .catch(function (e) {
                    setBusy(false, card);
                    alert(t('Error') + ': ' + e.message);
                });
        }

        function remove(index) {
            const name = doc.blocks[index].name;
            if (!confirm(t('Delete this character?') + '\n\n' + name)) return;
            const newDoc = { preamble: doc.preamble, blocks: doc.blocks.slice() };
            newDoc.blocks.splice(index, 1);
            setDocument(newDoc);
        }

        function add() {
            const wish = prompt(t('Which character is missing? (optional, e.g. "the harbour master, an old friend of the keeper")'), '');
            if (wish === null) return;
            setBusy(true, null);
            request('', doc.blocks.map(function (b) { return b.text; }).join('\n\n'), wish)
                .then(function (profile) {
                    const added = parse(profile).blocks;
                    const newDoc = { preamble: doc.preamble || 'CHARACTER_PROFILES:', blocks: doc.blocks.concat(added.length ? added : [{ name: '?', text: profile.trim(), fields: [] }]) };
                    setBusy(false, null);
                    setDocument(newDoc);
                })
                .catch(function (e) {
                    setBusy(false, null);
                    alert(t('Error') + ': ' + e.message);
                });
        }

        function render() {
            if (!doc.blocks.length) {
                container.innerHTML = '';
                // Nothing recognisable: show the text editor instead
                if (textEditor && handler.hiddenInput.value.trim()) textEditor.classList.add('show');
                return;
            }
            container.innerHTML = doc.blocks.map(function (b, i) {
                const roleField = b.fields.find(function (f) { return ROLE_RE.test(f.label); });
                const role = roleField ? roleField.value : '';
                const details = b.fields.filter(function (f) { return f !== roleField; });
                const id = 'charDetails' + i;
                const shown = open.has(b.name);
                return '<div class="col-md-6 col-xl-4">' +
                    '<div class="card h-100 character-card" data-index="' + i + '">' +
                    '<div class="card-body d-flex flex-column">' +
                    '<h4 class="h6 mb-1"><i class="bi bi-person-circle"></i> ' + escapeHtml(b.name) + '</h4>' +
                    (role ? '<div class="text-body-secondary character-role mb-2">' + escapeHtml(role) + '</div>' : '') +
                    '<div class="collapse character-details' + (shown ? ' show' : '') + '" id="' + id + '">' +
                    (details.length
                        ? '<dl class="mb-2">' + details.map(function (f) {
                            return '<dt class="small">' + escapeHtml(t(f.label)) + '</dt><dd class="mb-2">' + escapeHtml(f.value) + '</dd>';
                        }).join('') + '</dl>'
                        : '<pre class="small mb-2" style="white-space: pre-wrap;">' + escapeHtml(b.text) + '</pre>') +
                    '</div>' +
                    '<div class="mt-auto d-flex flex-wrap gap-1">' +
                    '<button type="button" class="btn btn-sm btn-outline-secondary" data-action="toggle" data-bs-toggle="collapse" data-bs-target="#' + id + '">' +
                    '<i class="bi bi-card-text"></i> ' + escapeHtml(t('Details')) + '</button>' +
                    '<button type="button" class="btn btn-sm btn-outline-primary" data-action="regenerate" title="' + escapeHtml(t('Let the AI rewrite this character')) + '">' +
                    '<i class="bi bi-arrow-repeat"></i> ' + escapeHtml(t('Regenerate')) + '</button>' +
                    '<button type="button" class="btn btn-sm btn-outline-danger" data-action="delete" title="' + escapeHtml(t('Delete')) + '">' +
                    '<i class="bi bi-trash"></i></button>' +
                    '</div></div></div></div>';
            }).join('');
            if (busy) container.querySelectorAll('button').forEach(function (b) { b.disabled = true; });
        }

        container.addEventListener('click', function (e) {
            const button = e.target.closest('button[data-action]');
            if (!button) return;
            const card = button.closest('.character-card');
            const index = parseInt(card.dataset.index, 10);
            const action = button.dataset.action;
            if (action === 'toggle') {
                const name = doc.blocks[index].name;
                if (open.has(name)) open.delete(name); else open.add(name);
            } else if (action === 'regenerate') {
                regenerate(index, card);
            } else if (action === 'delete') {
                remove(index);
            }
        });

        const addBtn = document.getElementById('addCharacterBtn');
        if (addBtn) addBtn.addEventListener('click', add);

        // Follow the editor: typing, streaming from the AI, loading
        let timer = null;
        handler.quill.on('text-change', function () {
            clearTimeout(timer);
            timer = setTimeout(function () {
                const parsed = parse(handler.hiddenInput.value);
                if (join(parsed) !== join(doc) || parsed.blocks.length !== doc.blocks.length) {
                    doc = parsed;
                    render();
                }
            }, 300);
        });

        render();
    }

    document.addEventListener('DOMContentLoaded', init);
})();

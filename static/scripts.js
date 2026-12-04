/**
 * OpenTale - Common JS functions
 */

/** Translate a UI string (window.I18N is set by base.html for the chosen interface language). */
function t(text) {
    return (window.I18N && window.I18N[text]) || text;
}

// Check if document is ready
document.addEventListener('DOMContentLoaded', function() {
    // Enable Bootstrap tooltips
    var tooltipTriggerList = [].slice.call(document.querySelectorAll('[data-bs-toggle="tooltip"]'));
    var tooltipList = tooltipTriggerList.map(function(tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl);
    });

    // Auto-resize textareas
    document.querySelectorAll('textarea.auto-resize').forEach(function(textarea) {
        textarea.addEventListener('input', autoResizeTextarea);
        // Initial resize
        autoResizeTextarea.call(textarea);
    });

    // Handle active navigation links
    highlightActiveNav();

    // Handle chapter pagination
    handleChapterPagination();
});

/**
 * Auto-resize a textarea based on its content
 */
function autoResizeTextarea() {
    this.style.height = 'auto';
    this.style.height = (this.scrollHeight) + 'px';
}

/**
 * Highlight the active navigation link based on the current page
 */
function highlightActiveNav() {
    const currentPath = window.location.pathname;
    document.querySelectorAll('.nav-link').forEach(function(link) {
        if (link.getAttribute('href') === currentPath) {
            link.classList.add('active');
        }
    });
}

/**
 * Show a toast notification
 * @param {string} message - The message to display
 * @param {string} type - The type of notification (success, error, warning, info)
 */
function showNotification(message, type = 'info') {
    // Create toast element if it doesn't exist
    let toastContainer = document.querySelector('.toast-container');
    
    if (!toastContainer) {
        toastContainer = document.createElement('div');
        toastContainer.className = 'toast-container position-fixed bottom-0 end-0 p-3';
        document.body.appendChild(toastContainer);
    }
    
    // Create the toast
    const toastId = 'toast-' + Date.now();
    const toast = document.createElement('div');
    toast.className = `toast align-items-center text-white bg-${type} border-0`;
    toast.id = toastId;
    toast.setAttribute('role', 'alert');
    toast.setAttribute('aria-live', 'assertive');
    toast.setAttribute('aria-atomic', 'true');
    
    toast.innerHTML = `
        <div class="d-flex">
            <div class="toast-body">
                ${message}
            </div>
            <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
        </div>
    `;
    
    toastContainer.appendChild(toast);
    
    // Show the toast
    const bsToast = new bootstrap.Toast(toast, {
        animation: true,
        autohide: true,
        delay: 3000
    });
    
    bsToast.show();
    
    // Remove the toast after it's hidden
    toast.addEventListener('hidden.bs.toast', function() {
        toast.remove();
    });
}

/**
 * Copy text to clipboard
 * @param {string} text - The text to copy
 * @returns {boolean} - Whether the copy was successful
 */
async function copyToClipboard(text) {
    if (!navigator.clipboard) {
        showNotification(t('Clipboard API not available'), 'error');
        return false;
    }
    try {
        await navigator.clipboard.writeText(text);
        showNotification(t('Copied to clipboard!'), 'success');
        return true;
    } catch (err) {
        console.error('Failed to copy text: ', err);
        showNotification(t('Failed to copy to clipboard'), 'error');
        return false;
    }
}

/**
 * Save form data to local storage
 * @param {string} formId - The ID of the form to save
 * @param {string} storageKey - The key to use in localStorage
 */
function saveFormToLocalStorage(formId, storageKey) {
    const form = document.getElementById(formId);
    if (!form) return;
    
    const formData = {};
    const formElements = form.elements;
    
    for (let i = 0; i < formElements.length; i++) {
        const element = formElements[i];
        if (element.name && element.type !== 'submit' && element.type !== 'button') {
            formData[element.name] = element.value;
        }
    }
    
    localStorage.setItem(storageKey, JSON.stringify(formData));
}

/**
 * Load form data from local storage
 * @param {string} formId - The ID of the form to populate
 * @param {string} storageKey - The key to use in localStorage
 */
function loadFormFromLocalStorage(formId, storageKey) {
    const savedData = localStorage.getItem(storageKey);
    if (!savedData) return;
    
    const form = document.getElementById(formId);
    if (!form) return;
    
    const formData = JSON.parse(savedData);
    const formElements = form.elements;
    
    for (let i = 0; i < formElements.length; i++) {
        const element = formElements[i];
        if (element.name && formData[element.name] !== undefined) {
            element.value = formData[element.name];
        }
    }
} 


/**
 * Handle chapter navigation pagination
 */
function handleChapterPagination() {
    const chaptersPerPageSelect = document.getElementById('chaptersPerPage');
    const prevPageBtn = document.getElementById('prevPageBtn');
    const nextPageBtn = document.getElementById('nextPageBtn');
    const firstChapterBtn = document.getElementById('firstChapterBtn');
    const lastChapterBtn = document.getElementById('lastChapterBtn');
    const chapterNavContainer = document.querySelector('.list-group[data-total-chapters]');

    if (!chaptersPerPageSelect && !prevPageBtn && !nextPageBtn && !firstChapterBtn && !lastChapterBtn) {
        return; // Exit if no pagination controls are on this page
    }

    const url = new URL(window.location.href);
    const currentPage = parseInt(url.searchParams.get('page') || '1', 10);
    const perPage = parseInt(url.searchParams.get('per_page') || '10', 10);

    if (chaptersPerPageSelect) {
        chaptersPerPageSelect.value = perPage;
        chaptersPerPageSelect.addEventListener('change', (e) => {
            const newPerPage = e.target.value;
            url.searchParams.set('per_page', newPerPage);
            url.searchParams.set('page', '1'); // Reset to first page
            window.location.href = url.toString();
        });
    }

    if (prevPageBtn) {
        prevPageBtn.addEventListener('click', () => {
            if (currentPage > 1) {
                url.searchParams.set('page', currentPage - 1);
                window.location.href = url.toString();
            }
        });
    }

    if (nextPageBtn) {
        nextPageBtn.addEventListener('click', () => {
            url.searchParams.set('page', currentPage + 1);
            window.location.href = url.toString();
        });
    }

    const updateChapterView = (newChapterNumber) => {
        const currentPath = window.location.pathname;
        const pathParts = currentPath.split('/').filter(p => p); // filter out empty strings
        if (pathParts.length >= 2) {
            const view = pathParts[0];
            url.pathname = `/${view}/${newChapterNumber}`;
            window.location.href = url.toString();
        }
    };

    if (firstChapterBtn) {
        firstChapterBtn.addEventListener('click', () => {
            url.searchParams.set('page', '1');
            updateChapterView(1);
        });
    }

    if (lastChapterBtn && chapterNavContainer) {
        lastChapterBtn.addEventListener('click', () => {
            const totalChapters = parseInt(chapterNavContainer.dataset.totalChapters, 10);
            if (totalChapters) {
                const totalPages = Math.ceil(totalChapters / perPage);
                url.searchParams.set('page', totalPages);
                updateChapterView(totalChapters);
            }
        });
    }
}

/**
 * Shows a Bootstrap modal with a title and pre-formatted content.
 * @param {string} title The title of the modal.
 * @param {string} content The pre-formatted content to display.
 */
function showModalWithContent(title, content) {
    // Remove any existing modals
    const existingModal = document.getElementById('dynamicModal');
    if (existingModal) {
        existingModal.remove();
    }

    // Create modal elements
    const modal = document.createElement('div');
    modal.className = 'modal fade';
    modal.id = 'dynamicModal';
    modal.tabIndex = -1;
    modal.innerHTML = `
        <div class="modal-dialog modal-xl modal-fullscreen-lg-down">
            <div class="modal-content">
                <div class="modal-header">
                    <h5 class="modal-title">${title}</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body modal-body-scrollable">
                    <div class="d-flex justify-content-end">
                        <button type="button" class="btn btn-link btn-sm copy-icon" id="copyModalContent" data-bs-toggle="tooltip" data-bs-placement="bottom" title="Copy to Clipboard">
                            <i class="bi bi-clipboard"></i>
                        </button>
                    </div>
                    <pre><code id="modalContent">${content.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</code></pre>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Close</button>
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(modal);

    const bsModal = new bootstrap.Modal(modal);

    // Handle copy button clicks
    document.getElementById('copyModalContent').addEventListener('click', function() {
        copyToClipboard(content);
    });

    // Initialize tooltips within the new modal
    const tooltipTriggerList = [].slice.call(modal.querySelectorAll('[data-bs-toggle="tooltip"]'));
    tooltipTriggerList.map(function (tooltipTriggerEl) {
        return new bootstrap.Tooltip(tooltipTriggerEl);
    });

    // Clean up after modal is hidden
    modal.addEventListener('hidden.bs.modal', function() {
        modal.remove();
    });

    bsModal.show();
}

/**
 * Shows a Bootstrap modal with two tabs, each containing pre-formatted content and a copy-to-clipboard button.
 * @param {string} title The title of the modal.
 * @param {string} tab1Title The title of the first tab.
 * @param {string} tab1Content The pre-formatted content for the first tab.
 * @param {string} tab2Title The title of the second tab.
 * @param {string} tab2Content The pre-formatted content for the second tab.
 */
function showDualContentModal(title, tab1Title, tab1Content, tab2Title, tab2Content) {
    // Remove any existing modals
    const existingModal = document.getElementById('dualContentModal');
    if (existingModal) {
        existingModal.remove();
    }

    // Create modal elements
    const modal = document.createElement('div');
    modal.className = 'modal fade';
    modal.id = 'dualContentModal';
    modal.tabIndex = -1;
    modal.style.zIndex = 1050; /* Ensure modal is on top */
    modal.innerHTML = `
        <div class="modal-dialog modal-xl modal-fullscreen-lg-down">
            <div class="modal-content">
                <div class="modal-header">
                    <h5 class="modal-title">${title}</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="Close"></button>
                </div>
                <div class="modal-body modal-body-scrollable">
                    <ul class="nav nav-tabs" id="myTab" role="tablist">
                        <li class="nav-item" role="presentation">
                            <button class="nav-link active" id="tab1-tab" data-bs-toggle="tab" data-bs-target="#tab1-pane" type="button" role="tab" aria-controls="tab1-pane" aria-selected="true">${tab1Title}</button>
                        </li>
                        <li class="nav-item" role="presentation">
                            <button class="nav-link" id="tab2-tab" data-bs-toggle="tab" data-bs-target="#tab2-pane" type="button" role="tab" aria-controls="tab2-pane" aria-selected="false">${tab2Title}</button>
                        </li>
                    </ul>
                    <div class="tab-content" id="myTabContent">
                        <div class="tab-pane fade show active" id="tab1-pane" role="tabpanel" aria-labelledby="tab1-tab" tabindex="0">
                            <div class="d-flex justify-content-end mt-2">
                                <button type="button" class="btn btn-link btn-sm copy-icon" id="copyTab1Content" data-bs-toggle="tooltip" data-bs-placement="bottom" title="Copy to Clipboard">
                                    <i class="bi bi-clipboard"></i>
                                </button>
                            </div>
                            <pre><code id="tab1Content">${tab1Content.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</code></pre>
                        </div>
                        <div class="tab-pane fade" id="tab2-pane" role="tabpanel" aria-labelledby="tab2-tab" tabindex="0">
                            <div class="d-flex justify-content-end mt-2">
                                <button type="button" class="btn btn-link btn-sm copy-icon" id="copyTab2Content" data-bs-toggle="tooltip" data-bs-placement="bottom" title="Copy to Clipboard">
                                    <i class="bi bi-clipboard"></i>
                                </button>
                            </div>
                            <pre><code id="tab2Content">${tab2Content.replace(/</g, '&lt;').replace(/>/g, '&gt;')}</code></pre>
                        </div>
                    </div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Close</button>
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(modal);

    const bsModal = new bootstrap.Modal(modal);

    // Handle copy button clicks
    document.getElementById('copyTab1Content').addEventListener('click', function() {
        copyToClipboard(tab1Content);
    });
    document.getElementById('copyTab2Content').addEventListener('click', function() {
        copyToClipboard(tab2Content);
    });

    // Clean up after modal is hidden
    modal.addEventListener('hidden.bs.modal', function() {
        modal.remove();
    });

    bsModal.show();
}

/**
 * Streamed AI responses end with {"error": "..."} when the model call fails
 * (the server then saves nothing). Show it once per page load burst.
 */
let _lastStreamError = { text: '', at: 0 };
function showStreamError(message) {
    const now = Date.now();
    if (message === _lastStreamError.text && now - _lastStreamError.at < 2000) return;
    _lastStreamError = { text: message, at: now };
    console.error('AI stream error:', message);
    alert('Generation failed — nothing was saved.\n\n' + message);
}

/** Non-fatal notes sent at the end of a stream, e.g. {"warning": "..."} from the outline parser. */
function showStreamWarning(message) {
    console.warn('AI stream warning:', message);
    alert('Note:\n\n' + message);
}

/** Handle the error/warning parts of one parsed stream event. Returns true if it was an error. */
function handleStreamNotice(data) {
    if (data && data.job_id && window.registerOwnJob) window.registerOwnJob(data.job_id);
    if (data && data.warning) showStreamWarning(data.warning);
    // Progress of preparation steps (e.g. summarising earlier chapters); pages show it in
    // any element with data-stream-stage. Returns false so pages can handle stages too.
    if (data && data.stage && data.label) {
        const step = data.total ? ` (${data.index}/${data.total})` : '';
        document.querySelectorAll('[data-stream-stage]').forEach(el => {
            el.textContent = data.label + step;
            el.classList.remove('d-none');
        });
    }
    if (data && data.error) { showStreamError(data.error); return true; }
    return false;
}

// Word-level diff of two texts as HTML: removed words in <del>, added words in <ins>.
// Used by the continuity fix cards. Falls back to "everything changed" for very long texts.
function wordDiffHtml(oldText, newText) {
    const esc = s => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const a = (oldText || '').split(/(\s+)/).filter(Boolean);
    const b = (newText || '').split(/(\s+)/).filter(Boolean);
    if (a.length * b.length > 4000000) {
        return '<del>' + esc(oldText) + '</del> <ins>' + esc(newText) + '</ins>';
    }
    // Longest common subsequence table, filled from the end
    const n = a.length, m = b.length;
    const lcs = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
    for (let i = n - 1; i >= 0; i--) {
        for (let j = m - 1; j >= 0; j--) {
            lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
        }
    }
    const out = [];
    const push = (type, text) => {
        const last = out[out.length - 1];
        if (last && last.type === type) last.text += text; else out.push({ type, text });
    };
    let i = 0, j = 0;
    while (i < n && j < m) {
        if (a[i] === b[j]) { push('same', a[i]); i++; j++; }
        else if (lcs[i + 1][j] >= lcs[i][j + 1]) { push('del', a[i]); i++; }
        else { push('ins', b[j]); j++; }
    }
    while (i < n) push('del', a[i++]);
    while (j < m) push('ins', b[j++]);
    return out.map(p => p.type === 'same' ? esc(p.text)
        : `<${p.type}>${esc(p.text)}</${p.type}>`).join('');
}

// Chat replies: escape HTML, then render the model's markdown (bold, lists, headings).
const _chatConverter = (typeof showdown !== 'undefined')
    ? new showdown.Converter({ simpleLineBreaks: true, strikethrough: true, tables: true, openLinksInNewWindow: true })
    : null;
function chatMarkdown(text) {
    const escaped = String(text || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    if (!_chatConverter) return escaped.replace(/\n/g, '<br>');
    return '<div class="chat-markdown">' + _chatConverter.makeHtml(escaped) + '</div>';
}

/* ---------------------------------------------------------------------------
 * "Next step" links (class next-step-btn, data-editor = id of the step's editor):
 * not usable while the editor is empty or the AI is still writing, and they ask
 * before leaving unsaved edits behind.
 * ------------------------------------------------------------------------- */
(function () {
    const dirty = new Set();

    function editorHandler(id) {
        const el = id && document.getElementById(id);
        return el && el.quillHandler;
    }

    function aiBusy() {
        const indicator = document.getElementById('chatTypingIndicator');
        return !!(indicator && !indicator.classList.contains('d-none'));
    }

    function state(btn) {
        const handler = editorHandler(btn.dataset.editor);
        if (aiBusy()) return 'busy';
        if (handler && !handler.quill.getText().trim()) return 'empty';
        return 'ok';
    }

    function refresh() {
        document.querySelectorAll('a.next-step-btn').forEach(function (btn) {
            const s = state(btn);
            btn.classList.toggle('disabled', s !== 'ok');
            btn.setAttribute('aria-disabled', s !== 'ok' ? 'true' : 'false');
            btn.title = s === 'busy' ? t('Please wait until the AI has finished.')
                : s === 'empty' ? t('Create or write this step first.') : '';
        });
    }

    function watchEditors() {
        const ids = new Set();
        document.querySelectorAll('a.next-step-btn[data-editor]').forEach(function (b) { ids.add(b.dataset.editor); });
        let pending = false;
        ids.forEach(function (id) {
            const handler = editorHandler(id);
            if (!handler) { pending = true; return; }
            if (handler._nextStepWatched) return;
            handler._nextStepWatched = true;
            handler.quill.on('text-change', function (delta, old, source) {
                if (source === 'user') dirty.add(id);
                refresh();
            });
        });
        if (pending) setTimeout(watchEditors, 200);
        refresh();
    }

    document.addEventListener('DOMContentLoaded', function () {
        if (!document.querySelector('a.next-step-btn')) return;
        watchEditors();
        // The typing indicator has no event of its own
        setInterval(refresh, 700);
        if (window.jQuery) {
            jQuery(document).ajaxSuccess(function (event, xhr, settings) {
                if ((settings.url || '').indexOf('/save_') === 0) dirty.clear();
            });
        }
        document.addEventListener('click', function (e) {
            const btn = e.target.closest('a.next-step-btn');
            if (!btn) return;
            const s = state(btn);
            if (s !== 'ok') {
                e.preventDefault();
                alert(btn.title);
                return;
            }
            if (dirty.has(btn.dataset.editor) &&
                !confirm(t('You have unsaved changes. Leave without saving?'))) {
                e.preventDefault();
            }
        });
    });
})();

/* ---------------------------------------------------------------------------
 * Ctrl+S / Cmd+S saves the page's main form instead of saving the web page.
 * ------------------------------------------------------------------------- */
(function () {
    const FORMS = ['saveChapterForm', 'saveCharactersForm', 'saveOutlineForm', 'saveSynopsisForm',
                   'saveWorldForm', 'saveActionBeatsForm'];

    function visible(el) {
        return !!(el && el.getClientRects().length);
    }

    document.addEventListener('keydown', function (e) {
        if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || (e.key || '').toLowerCase() !== 's') return;
        if (e.defaultPrevented) return;     // an editor handled it (see the save-content listener below)
        const focused = document.activeElement && document.activeElement.closest('form[id^="save"]');
        let form = focused;
        if (!form) {
            form = FORMS.map(function (id) { return document.getElementById(id); })
                .find(function (f) { return f && visible(f.querySelector('[type="submit"]') || f); });
        }
        if (!form) return;
        e.preventDefault();
        const submit = form.querySelector('[type="submit"]');
        if (submit && submit.disabled) return;
        if (window.jQuery) jQuery(form).trigger('submit');
        else if (form.requestSubmit) form.requestSubmit();
    });

    // Ctrl+S inside an editor arrives as "save-content". The chapter pages handle it
    // themselves; elsewhere save the form the editor belongs to.
    document.addEventListener('save-content', function (e) {
        if (document.getElementById('saveChapterForm')) return;
        const form = e.target.closest && e.target.closest('form[id^="save"]');
        if (!form) return;
        const submit = form.querySelector('[type="submit"]');
        if (submit && submit.disabled) return;
        if (window.jQuery) jQuery(form).trigger('submit');
    });
})();

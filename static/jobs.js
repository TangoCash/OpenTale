/**
 * Background AI jobs: generations run on the server and keep going when a page is
 * closed or reloaded. This shows jobs that were not started by the current page
 * (e.g. a chapter still being written after a reload) and tells you when they finish.
 */
(function () {
    const ownJobs = new Set();      // jobs started by this page (they show their own progress)
    const announced = new Set();    // finished jobs already reported
    let seenRunning = new Set();    // jobs seen running from this page
    let timer = null;

    // Called by handleStreamNotice() when a stream reports its job id.
    window.registerOwnJob = function (jobId) { if (jobId) ownJobs.add(jobId); };

    function box() {
        let el = document.getElementById('jobNotices');
        if (!el) {
            el = document.createElement('div');
            el.id = 'jobNotices';
            el.className = 'job-notices';
            document.body.appendChild(el);
        }
        return el;
    }

    function render(jobs) {
        const el = box();
        el.innerHTML = '';
        jobs.forEach(job => {
            const card = document.createElement('div');
            card.className = 'alert shadow-sm py-2 px-3 mb-2 small ' + (
                job.status === 'running' ? 'alert-info' : job.status === 'done' ? 'alert-success' : 'alert-warning');
            const title = document.createElement('strong');
            title.textContent = job.label;
            card.appendChild(title);
            if (job.project) {
                const project = document.createElement('span');
                project.className = 'text-muted';
                project.textContent = ' · ' + job.project;
                card.appendChild(project);
            }
            const line = document.createElement('div');
            if (job.status === 'running') {
                line.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status"></span>';
                line.appendChild(document.createTextNode(t('Still running on the server…')));
                const cancel = document.createElement('button');
                cancel.className = 'btn btn-link btn-sm p-0 ms-2';
                cancel.textContent = t('Cancel');
                cancel.onclick = () => fetch('/jobs/' + job.id + '/cancel', { method: 'POST' }).then(poll);
                line.appendChild(cancel);
            } else if (job.status === 'done') {
                line.appendChild(document.createTextNode(t('Finished and saved.') + ' '));
                const reload = document.createElement('a');
                reload.href = '#';
                reload.textContent = t('Reload page');
                reload.onclick = (e) => { e.preventDefault(); location.reload(); };
                line.appendChild(reload);
            } else {
                line.textContent = job.error || job.status;
            }
            card.appendChild(line);
            if (job.status !== 'running') {
                const close = document.createElement('button');
                close.className = 'btn-close btn-sm float-end';
                close.style.marginTop = '-1.6rem';
                close.onclick = () => { announced.add(job.id); card.remove(); };
                card.appendChild(close);
            }
            el.appendChild(card);
        });
    }

    function poll() {
        fetch('/jobs').then(r => r.json()).then(jobs => {
            const visible = jobs.filter(j => !ownJobs.has(j.id) && !announced.has(j.id) &&
                (j.status === 'running' || seenRunning.has(j.id)));
            jobs.filter(j => j.status === 'running').forEach(j => seenRunning.add(j.id));
            render(visible);
            const anyRunning = visible.some(j => j.status === 'running');
            clearTimeout(timer);
            if (anyRunning) timer = setTimeout(poll, 3000);
        }).catch(() => {});
    }

    document.addEventListener('DOMContentLoaded', poll);
})();

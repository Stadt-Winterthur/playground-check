/* Per-tab, per-account inspection drafts and navigation protection. No external storage. */
(() => {
  'use strict';
  const t = window.spkT || ((source, parameters = {}) => source.replace(/\{(\w+)\}/g, (match, key) => parameters[key] ?? match));
  const imageFallback = image => {
    if (!(image instanceof HTMLImageElement) || !image.dataset.fallbackSrc) return;
    const fallback = image.dataset.fallbackSrc;
    delete image.dataset.fallbackSrc;
    image.src = fallback;
  };
  document.addEventListener('error', event => imageFallback(event.target), true);
  document.querySelectorAll('img[data-fallback-src]').forEach(image => {
    if (image.complete && !image.naturalWidth) imageFallback(image);
  });
  // Make the common server-rendered error visible to keyboard and assistive
  // technology users. Do not navigate away or reset any form field. HTMX may
  // insert a new fragment without reloading the page.
  const focusFormError = root => {
    const selector = '.app-form-error, .app-inline-error';
    const target = root?.matches?.(selector) ? root : root?.querySelector?.(selector);
    if (target && target.isConnected && !target.hasAttribute('hidden')) {
      if (!target.matches('.app-inline-error') && window.spkErrorDialog?.fromElement(target)) return;
      target.focus({preventScroll: true});
      target.scrollIntoView({block: 'nearest', behavior: 'instant'});
    }
  };
  focusFormError(document);
  document.addEventListener('htmx:afterSwap', event => focusFormError(event.detail?.target));
  const prefixKey = 'spk-inspection-draft:';
  const forms = [...document.querySelectorAll('form[data-inspection-draft],form[data-protect-changes]')];
  let loggingOut = false;
  const now = () => Date.now();
  const expireMs = 4 * 60 * 60 * 1000;
  const getKey = form => prefixKey + JSON.stringify([document.body.dataset.userFid || '',
    new URL(form.action).pathname, form.elements.namedItem('name')?.value || '',
    form.elements.namedItem('inspectiontype')?.value || '']);
  const storage = {
    get(key) { try { return JSON.parse(sessionStorage.getItem(key)); } catch (_) { return null; } },
    set(key, value) { try { sessionStorage.setItem(key, JSON.stringify(value)); return true; } catch (_) { return false; } },
    remove(key) { try { sessionStorage.removeItem(key); } catch (_) {} }
  };
  const fields = form => [...form.querySelectorAll('input,textarea')].filter(el =>
    /^(inspection_done_|maintenance_done_|comment_|maintenance_comment_)/.test(el.name));
  forms.forEach(form => {
    if (form.hasAttribute('data-defect-edit')) {
      // The edit fields are associated by HTML's form attribute. Photo, mail
      // and assignment forms remain independent and must never submit edits.
      const page = form.closest('.defect-workflow');
      const bar = page.querySelector('[data-defect-save-bar]');
      const save = bar.querySelector('button');
      const status = bar.querySelector('[data-defect-save-status]');
      const priority = form.elements.namedItem('priority');
      const person = form.elements.namedItem('person_id');
      const snapshot = () => JSON.stringify([...new FormData(form)]);
      const initial = snapshot();
      const body = form.elements.namedItem('body_id');
      const savedPerson = Number(person.dataset.savedPerson) > 0 ? person.dataset.savedPerson : '-1';
      const savedBody = ['1','2','3'].includes(body.dataset.savedBody) ? body.dataset.savedBody : '-1';
      const savedAssignee = page.querySelector('[data-saved-assignee]');
      const nextSaved = page.querySelector('[data-next-step-saved]');
      const nextDirty = page.querySelector('[data-next-step-dirty]');
      const failed = form.dataset.formError === 'true';
      let dirty = failed;
      let submitting = false;
      const refresh = () => {
        dirty = failed || snapshot() !== initial;
        save.disabled = !dirty;
        save.textContent = dirty ? bar.dataset.dirtyButton : bar.dataset.cleanButton;
        bar.dataset.state = dirty ? 'dirty' : 'clean';
        status.textContent = dirty ? bar.dataset.dirty : bar.dataset.clean;
        if (savedAssignee) savedAssignee.hidden = person.value === savedPerson && body.value === savedBody;
        if (nextSaved && nextDirty) {
          nextSaved.hidden = dirty;
          nextDirty.hidden = !dirty;
        }
        page.querySelector('[data-priority-hint]').hidden = priority.value !== '2';
        page.querySelector('[data-assignee-hint]').hidden = person.value === savedPerson;
      };
      const changed = event => { if (event.target.form === form) refresh(); };
      document.addEventListener('input', changed);
      document.addEventListener('change', changed);
      // Re-evaluate restored values on history navigation (bfcache).
      window.addEventListener('pageshow', () => { submitting = false; refresh(); });
      form.addEventListener('submit', () => { submitting = true; });
      page.addEventListener('submit', event => {
        if (!event.target.hasAttribute('data-defect-independent') || !dirty) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        // A file chosen for a blocked automatic upload must be selectable again.
        const picker = event.target.querySelector('input[type=file]');
        if (picker) picker.value = '';
        bar.dataset.state = 'blocked';
        status.textContent = bar.dataset.blocked;
        status.focus({preventScroll: true});
        status.scrollIntoView({block: 'nearest', behavior: 'instant'});
      }, true);
      window.addEventListener('beforeunload', event => {
        if (dirty && !submitting && !loggingOut) { event.preventDefault(); event.returnValue = ''; }
      });
      refresh();
      return;
    }
    let dirty = form.dataset.formError === 'true';
    const draft = form.hasAttribute('data-inspection-draft');
    const key = draft ? getKey(form) : null;
    const schema = [...form.querySelectorAll('[data-inspection-device]')].map(panel =>
      panel.dataset.inspectionDevice + ':' + [...panel.querySelectorAll('input[name^="inspection_done_"],.inspection-instruction')].map(el => el.name || el.textContent.trim()).join('\n')).join('\n');
    let status;
    if (draft) {
      status = document.createElement('p'); status.className = 'form-draft-status';
      status.setAttribute('role', 'status');
      status.textContent = t("Ein Entwurf wird in diesem Browsertab bis zu vier Stunden gesichert.");
      form.before(status);
      const saved = storage.get(key);
      if (saved && saved.schema === schema && now() - saved.time < expireMs && form.dataset.formError !== 'true' && form.dataset.serverValues !== 'true') {
        fields(form).forEach(el => {
          if (Object.hasOwn(saved.values || {}, el.name)) {
            if (el.type === 'checkbox') el.checked = saved.values[el.name] === true;
            else el.value = saved.values[el.name];
          }
        });
        dirty = true; status.textContent = t("Ihr Entwurf aus diesem Browsertab wurde wiederhergestellt. Bitte Prüfkriterien vor dem Abschluss kontrollieren.");
        // The workflow script is deferred too and may initialise after this script.
        setTimeout(() => form.dispatchEvent(new Event('draft-restored')), 0);
      } else if (saved && (saved.schema !== schema || now() - saved.time >= expireMs)) {
        storage.remove(key);
        status.textContent = t("Ein früherer Entwurf ist abgelaufen oder die Prüfkriterien haben sich geändert. Bitte die Kontrolle neu bearbeiten.");
      }
    }
    const changed = () => {
      dirty = true;
      if (draft) {
        const values = Object.fromEntries(fields(form).map(el => [el.name, el.type === 'checkbox' ? el.checked : el.value]));
        const ok = storage.set(key, {time: now(), schema, values});
        status.textContent = ok ? t("Entwurf in diesem Browsertab gesichert. Der Bericht ist noch nicht eingereicht.") :
          t("Der Entwurf konnte nicht gesichert werden. Bitte diese Seite bis zum Abschluss geöffnet lassen.");
      }
    };
    form.addEventListener('input', changed); form.addEventListener('change', changed);
    form.addEventListener('submit', () => { dirty = false; });
    window.addEventListener('beforeunload', event => { if (dirty && !loggingOut) { event.preventDefault(); event.returnValue = ''; } });
  });
  const success = document.querySelector('[data-inspection-saved]');
  if (success) storage.remove(prefixKey + JSON.stringify([document.body.dataset.userFid || '',
    success.dataset.action, success.dataset.name, success.dataset.kind]));
  document.querySelectorAll('form[data-logout]').forEach(form => form.addEventListener('submit', () => {
    loggingOut = true;
    try { Object.keys(sessionStorage).filter(k => k.startsWith(prefixKey)).forEach(k => sessionStorage.removeItem(k)); } catch (_) {}
  }));
})();

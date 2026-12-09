/* Progressive enhancement: keep the form and its values on request failure. */
(() => {
  'use strict';
  const form = document.querySelector('form[data-async-renovation]');
  const status = document.getElementById('renovation-save-status');
  const errors = window.spkErrorDialog;
  let timer;
  const hideLater = () => {
    clearTimeout(timer);
    timer = window.setTimeout(() => { status.hidden = true; }, 3000);
  };
  if (status && !status.hidden) hideLater();
  if (!form || !status || !errors || !window.fetch || !window.AbortController) return;
  let pending = false;
  form.addEventListener('submit', async event => {
    if (event.defaultPrevented) return;
    event.preventDefault();
    if (pending) return;
    pending = true;
    const body = new URLSearchParams(new FormData(form));
    const button = form.querySelector('button[type="submit"]');
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 30000);
    form.setAttribute('aria-busy', 'true');
    form.inert = true;
    status.hidden = true;
    try {
      const response = await fetch(form.action, {
        method: 'POST', body, credentials: 'same-origin', mode: 'same-origin',
        cache: 'no-store', signal: controller.signal, headers: {'Accept': 'text/html'}
      });
      const type = response.headers.get('Content-Type') || '';
      const html = type.includes('text/html') ? await response.text() : '';
      const fragment = document.createElement('template');
      fragment.innerHTML = html;
      // Both the original response and the PRG GET use this success marker.
      // A login page, a proxy page or an unexpected 200 is not success.
      if (response.ok && !response.headers.get('X-UI-Outcome') &&
          fragment.content.querySelector('[data-renovation-saved]:not([hidden])')) {
        document.querySelectorAll('.app-form-error').forEach(element => { element.hidden = true; });
        status.hidden = false;
        hideLater();
      } else if (!response.ok || response.headers.get('X-UI-Outcome') === 'error' ||
                 fragment.content.querySelector('.app-form-error')) {
        const original = Number(response.headers.get('X-UI-Original-Status'));
        const statusCode = original >= 400 && original < 600 ? original : response.status;
        errors.responseError(html, statusCode, type, errors.uncertain());
      } else {
        errors.show(errors.communication(), errors.uncertain());
      }
    } catch (_) {
      errors.show(errors.communication(), errors.uncertain());
    } finally {
      window.clearTimeout(timeout);
      form.inert = false;
      form.removeAttribute('aria-busy');
      pending = false;
      // The modal handles focus while open; otherwise return to the submitter.
      if (!document.getElementById('app-error-dialog')?.open) button?.focus();
    }
  });
})();

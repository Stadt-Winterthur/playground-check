/* One dialog for trusted application errors and client-side request failures. */
(() => {
  'use strict';
  const dialog = document.getElementById('app-error-dialog');
  if (!dialog || typeof dialog.showModal !== 'function') return;
  const t = window.spkT || (source => source);
  const message = document.getElementById('app-error-message');
  const guidance = document.getElementById('app-error-guidance');
  const seen = new WeakSet();
  let previousFocus;
  const technical = () => t('Ein technischer Fehler ist aufgetreten. Bitte versuchen Sie es später erneut.');
  const communication = () => t('Die Verbindung zum Server ist unterbrochen.');
  const uncertain = () => t('Ob die Aktion abgeschlossen wurde, ist unklar. Bitte prüfen Sie den aktuellen Stand, bevor Sie die Aktion wiederholen.');
  const show = (text, help = '') => {
    if (!text) return false;
    // Keep the first actionable error visible; concurrent failed requests must
    // not replace it or open multiple dialogs.
    if (dialog.open) return true;
    previousFocus = document.activeElement;
    message.textContent = text;
    guidance.textContent = help;
    guidance.hidden = !help;
    try { dialog.showModal(); } catch (_) { return false; }
    return dialog.open;
  };
  const parts = element => ({
    text: element?.querySelector('p:not(.app-error-guidance)')?.textContent.trim(),
    help: element?.querySelector('.app-error-guidance')?.textContent.trim()
  });
  const fromElement = element => {
    if (!element || seen.has(element)) return Boolean(element);
    const {text, help} = parts(element);
    if (!text) return false;
    if (dialog.open && (message.textContent !== text || guidance.textContent !== (help || ''))) return false;
    if (show(text, help)) {
      seen.add(element);
      element.hidden = true;
      if (!previousFocus || previousFocus === document.body || element.contains(previousFocus)) {
        const form = element.closest('form') || element.parentElement?.querySelector('form');
        previousFocus = form?.querySelector('input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])');
      }
      return true;
    }
    return false;
  };
  dialog.querySelector('[data-error-close]').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => {
    if (previousFocus?.isConnected && previousFocus !== document.body) previousFocus.focus({preventScroll: true});
    previousFocus = null;
  });
  // Only extract text from the application's own marked error response.
  // Never insert response HTML, exception messages or proxy error content.
  const responseError = (html, status, contentType = '', fallbackHelp = '') => {
    if (contentType.includes('text/html') && html) {
      const fragment = document.createElement('template');
      fragment.innerHTML = html;
      const {text, help} = parts(fragment.content.querySelector('.app-form-error[data-ui-outcome="error"]'));
      if (text) return show(text, help);
    }
    if (status === 401) return show(t('Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.'));
    if (status === 403) return show(t('Keine Berechtigung.'));
    return show(technical(), fallbackHelp);
  };
  window.spkErrorDialog = {show, fromElement, responseError, communication, uncertain};
  document.addEventListener('htmx:responseError', event => {
    const xhr = event.detail?.xhr;
    responseError(xhr?.responseText, xhr?.status, xhr?.getResponseHeader('Content-Type') || '');
  });
  document.addEventListener('htmx:sendError', () => show(communication()));
  document.addEventListener('htmx:timeout', () => show(t('Der Server antwortet nicht rechtzeitig. Bitte versuchen Sie es später erneut.')));
  document.addEventListener('htmx:swapError', () => show(technical()));
  window.addEventListener('offline', () => show(communication(), document.querySelector('form[aria-busy="true"]') ? uncertain() : ''));
  // Native forms still work without JavaScript. When the browser already knows
  // it is offline, block navigation before it discards the current document.
  document.addEventListener('submit', event => {
    if (navigator.onLine === false) {
      event.preventDefault();
      event.stopImmediatePropagation();
      show(communication());
    }
  }, true);
})();

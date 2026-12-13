/* Shared accessible status-region renderer for the vanilla-JS backoffice pages. */
(() => {
  function setMessage(element, message, options = {}) {
    if (!element) throw new TypeError('A status region element is required.');
    const text = String(message ?? '');
    element.textContent = text;
    if (options.hiddenWhenEmpty) element.hidden = text.length === 0;
    if (options.role) element.setAttribute('role', options.role);
    if (options.classes) {
      const variant = options.kind === 'error' ? 'error' : 'success';
      element.className = [options.classes.base, options.classes[variant]].filter(Boolean).join(' ');
    }
  }

  window.NexovaUIStatus = Object.freeze({ setMessage });
})();

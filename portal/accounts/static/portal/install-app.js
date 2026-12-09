(() => {
  const controls = document.querySelector('[data-app-install]');
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register(controls.dataset.appWorker).catch(() => {
      // Installation guidance remains available if the browser blocks service workers.
    });
  }
  const standalone = window.matchMedia('(display-mode: standalone)');
  if (standalone.matches || navigator.standalone === true) {
    controls.hidden = true;
    return;
  }

  const button = controls.querySelector('[data-app-install-button]');
  const help = controls.querySelector('[data-app-install-help]');
  let installPrompt;

  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    installPrompt = event;
    help.hidden = true;
    button.hidden = false;
  });

  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    controls.hidden = true;
  });

  button.addEventListener('click', async () => {
    if (!installPrompt) return;
    const prompt = installPrompt;
    installPrompt = null;
    button.disabled = true;

    try {
      await prompt.prompt();
      const choice = await prompt.userChoice;
      if (choice.outcome === 'accepted') controls.hidden = true;
    } catch {
      help.open = true;
    } finally {
      button.disabled = false;
      button.hidden = !installPrompt;
      help.hidden = Boolean(installPrompt);
      if (!controls.hidden && !help.hidden) help.querySelector('summary').focus();
    }
  });
})();

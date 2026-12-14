/* Only the installed application or the authenticated Hub can supply a return address. */
(() => {
  const header = document.querySelector('.hub-top');
  const app = header.dataset.app;
  const account = header.querySelector('.hub-account');
  const summary = account.querySelector('summary');
  const panel = account.querySelector('.account-panel');
  const back = header.querySelector('.app-hub-back');
  const locale = new URLSearchParams(location.search).get('lang');
  const browser = /^da\b/i.test(navigator.language) ? 'da' : 'en';
  const language = ['da', 'en'].includes(locale) ? locale : browser;
  const label = (da, en) => language === 'da' ? da : en;

  function returnToHub(origin) {
    if (origin && !back.hidden && (back.href === origin || back.href === origin + '/')) return;
    back.hidden = true;
    back.removeAttribute('href');
    if (!origin) return;
    let url;
    try { url = new URL(origin); } catch { return; }
    if (url.protocol !== 'https:' || url.username || url.password ||
        url.pathname !== '/' || url.search || url.hash) return;
    back.href = url.href;
    back.hidden = false;
  }

  function identify(name, da) {
    const title = da ? 'Konto og navigation' : 'Account and navigation';
    summary.setAttribute('aria-label', title);
    summary.title = title;
    summary.querySelector('.account-label').textContent = da ? 'Konto' : 'Account';
    summary.querySelector('.avatar').textContent = name.slice(0, 1).toUpperCase();
    panel.querySelector('strong').textContent = name;
    document.querySelector('.hub-caption').textContent = da
      ? 'Selvhostet · Dine medier, din kontrol' : 'Self-hosted · Your media, your control';
  }

  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && account.open) {
      account.open = false;
      summary.focus();
    }
  });
  document.addEventListener('click', event => {
    if (!account.contains(event.target) || event.target.closest('a')) account.open = false;
  });
  account.addEventListener('focusout', event => {
    if (event.relatedTarget && !account.contains(event.relatedTarget)) account.open = false;
  });

  if (app === 'vpn') {
    const update = identity => {
      const da = document.documentElement.lang === 'da';
      identify(identity?.username || (da ? 'Lokal konto' : 'Local account'), da);
      panel.append(document.querySelector('#logout'));
    };
    window.addEventListener('mediahub-identity', event => update(event.detail));
    update(globalThis.MediaAppIdentity);
    return;
  }

  const da = language === 'da';
  header.lang = language;
  document.querySelector('.hub-foot').lang = language;
  back.setAttribute('aria-label', label('Tilbage til MediaHub','Back to MediaHub'));
  back.title = back.getAttribute('aria-label');
  back.querySelector('.return-label').textContent = label('Tilbage til', 'Back to');
  document.querySelectorAll('[data-frame-en]').forEach(node => {
    if (!da) node.textContent = node.dataset.frameEn;
  });

  if (app === 'gpu') {
    document.querySelector('#plex-link').title = label('Åbn Plex i en ny fane', 'Open Plex in a new tab');
    identify(label('Lokal visning uden login', 'Local view without sign-in'), da);
    window.addEventListener('dashboard-ready', event => returnToHub(event.detail));
  }
  if (app === 'upload') {
    document.querySelector('[data-frame-nav]').setAttribute('aria-label', label('Uploadforløb', 'Upload steps'));
    const tools = document.querySelector('#tools-panel');
    panel.querySelector('a').addEventListener('click', () => { tools.open = true; });
    const picker = header.querySelector('.upload-theme-picker');
    if (picker) {
      picker.firstChild.nodeValue = label('Tema ', 'Theme ');
      picker.querySelector('select').setAttribute('aria-label', label('Tema', 'Theme'));
      panel.append(picker);
    }
    identify(label('Login via gateway', 'Gateway sign-in'), da);
    window.addEventListener('upload-ready', ({detail}) => {
      identify(detail.username || label('Login via gateway', 'Gateway sign-in'), da);
      returnToHub(detail.home);
      document.querySelector('[data-version]').textContent = detail.version || '…';
    });
  }
  if (app === 'video') {
    const picker = header.querySelector('.appearance-choice');
    picker.querySelector('label').textContent = label('Tema', 'Theme');
    picker.querySelector('#logout').textContent = label('Log ud', 'Sign out');
    panel.append(picker);
    identify(label('Lokal konto', 'Local account'), da);
    window.addEventListener('video-ready', ({detail}) => {
      account.hidden = false;
      returnToHub(detail.home);
    });
  }
})();

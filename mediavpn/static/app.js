const {t, setLanguage, locale} = globalThis.MediaAppI18n;
let csrf = '';
let needsSetup = false;
let appRole = 'administrator';
let busy = false;
let vpnTab = "connection";
let refreshing = null;
let gatewayRefresh = null;
const expandedProfiles = new Set();
const routeEvidence = new Map();
let selectedProfile = null;
function selectProfile(id) {
  selectedProfile = id;
  for (const card of document.querySelectorAll('#profiles [data-profile-id].profile')) {
    card.dataset.selected = String(card.dataset.profileId === id);
  }
}
function drawProof(id, target) {
  const receipt = routeEvidence.get(id);
  const title = node('span', t('Latest WireGuard handshake'));
  const time = stamp => new Date(stamp * 1000).toLocaleString(locale());
  const value = node('strong', receipt?.handshakeAt ? time(receipt.handshakeAt) : t('Not measured'));
  target.replaceChildren(title, value);
  if (!receipt) return;
  const messages = {
    tun0: 'MediaSeed · route through tun0 confirmed',
    unavailable: 'MediaSeed · check the client and the forwarded port',
    unexpected: 'MediaSeed · the route did not use tun0. Check the VPN binding before downloading.',
    unassigned: 'MediaSeed is not assigned to this profile'
  };
  target.append(node('span', t(messages[receipt.mediaSeed] || messages.unavailable)),
    node('small', t('Last route check · {0}', {0: time(receipt.checkedAt)})));
}
function rememberProfile(card) {
  card.dataset.selected = String(card.dataset.profileId === selectedProfile);
  card.addEventListener('focusin', () => selectProfile(card.dataset.profileId));
  card.addEventListener('click', () => selectProfile(card.dataset.profileId));
}
function installCheck(profile, details, controls) {
  const receipt = node('div', undefined, 'route-receipt');
  receipt.setAttribute('role','status');
  if (!profile.healthy) routeEvidence.delete(profile.id);
  drawProof(profile.id, receipt);
  details.append(receipt);
  if (appRole !== 'administrator' || !profile.healthy) return;
  const check = control(t('Check route and handshake'), async () => {
    selectProfile(profile.id);
    routeEvidence.delete(profile.id);
    receipt.textContent = t('Checking the MediaSeed route and handshake…');
    try {
      const result = await api('profiles/' + profile.id + '/check-route', {});
      routeEvidence.set(profile.id, result);
      if (result.mediaSeed === 'unexpected') notice(t('MediaSeed · the route did not use tun0. Check the VPN binding before downloading.'));
      else notice(t('Route check complete'), 'success');
    } finally { drawProof(profile.id, receipt); }
  });
  controls.append(check);
}
function profileImpact(profile) {
  const names = (latestAssignments?.apps || []).filter(app =>
    app.profileId === profile.id && (app.enabled || app.pending)).map(app => app.name);
  return names.length ? t("Interrupting this connection affects {0}. Continue?", {0: names.join(', ')})
    : t("This interrupts traffic on this profile. Continue?");
}

let noticeTimer;
const message = document.querySelector('#message');
const dialog = document.querySelector('#profile-dialog');
function scheduleNotice() { clearTimeout(noticeTimer); if (message.textContent && !message.matches(':hover') && document.activeElement !== message) noticeTimer = setTimeout(() => { message.textContent = ''; }, 6000); }
function notice(text, tone = 'danger') { message.textContent = t(text); message.dataset.tone = tone; scheduleNotice(); }
message.addEventListener('mouseenter', () => clearTimeout(noticeTimer));
message.addEventListener('focus', () => clearTimeout(noticeTimer));
message.addEventListener('mouseleave', scheduleNotice);
message.addEventListener('blur', scheduleNotice);
async function api(path, body, method) {
  const response = await fetch('/api/' + path, {method:method || (body ? 'POST' : 'GET'), headers:{'Accept':'application/json','Content-Type':'application/json','X-MediaVPN-CSRF':csrf}, ...(body ? {body:JSON.stringify(body)} : {})});
  let result;
  const contentType = response.headers.get('Content-Type') || '';
  try {
    if (!/\bapplication\/(?:[\w.-]+\+)?json\b/i.test(contentType)) throw new Error('content-type');
    result = await response.json();
  } catch {
    const error = new Error(t('The server returned an invalid API response for {0} (HTTP {1}). Please try again.', {0: '/api/' + path, 1: response.status}));
    error.status = response.status;
    throw error;
  }
  if (!response.ok) { const error = new Error(typeof result.detail === 'string' ? result.detail : t("The action could not be completed.")); error.status = response.status; throw error; }
  return result;
}
globalThis.MediaAppTheme.setOverrideHandler(themeOverride => api('auth/preferences', {themeOverride}, 'PUT'));
window.addEventListener('mediahub-theme-error', event => notice(event.detail));
function node(tag, text, className) { const element = document.createElement(tag); if (text !== undefined) element.textContent = text; if (className) element.className = className; return element; }
async function action(button, handler) { if (busy) return; busy = true; button.disabled = true; try { await handler(); } catch(error) { notice(error.message); } finally { busy = false; button.disabled = false; } }
function control(text, handler, className) { const button = node('button',text,className); button.type = 'button'; button.onclick = () => action(button,handler); return button; }
const statusNames = {disabled:t("Runtime not enabled"),stopped:t("Stopped"),connected:t("Connected"),unverified:t("Unverified"),starting:t("Starting"),unavailable:t("Runtime unavailable")};
function countryCode(country) {
  if (typeof country !== 'string' || !country.trim()) return null;
  const name = country.trim();
  if (/^[A-Za-z]{2}$/.test(name)) {
    try { return new Intl.Locale('und-' + name.toUpperCase()).region; } catch { return name.toUpperCase(); }
  }
  const aliases = {
    'bosnia and herzegovina': 'BA', 'brunei darussalam': 'BN', "cote d'ivoire": 'CI',
    'czech republic': 'CZ', 'democratic republic of the congo': 'CD', 'hong kong': 'HK',
    'korea': 'KR', "lao people's democratic republic": 'LA', 'macao': 'MO',
    'palestine, state of': 'PS', 'russian federation': 'RU', 'syrian arab republic': 'SY', 'turkey': 'TR',
  };
  const normalized = name.toLocaleLowerCase('en');
  if (aliases[normalized]) return aliases[normalized];
  try {
    if (!countryCode.names) {
      const names = new Map();
      const english = new Intl.DisplayNames(['en'], {type: 'region'});
      const danish = new Intl.DisplayNames(['da'], {type: 'region'});
      for (let first = 65; first <= 90; first++) for (let second = 65; second <= 90; second++) {
        const code = String.fromCharCode(first, second);
        // Historical aliases (DD, CS, VD, YD, RH) can share modern names.
        // Only map canonical codes to the actual bundled flag filenames.
        if (new Intl.Locale('und-' + code).region !== code) continue;
        for (const display of [english.of(code), danish.of(code)]) {
          if (display !== code) names.set(display.toLocaleLowerCase('en'), code);
        }
      }
      countryCode.names = names;
    }
    return countryCode.names.get(normalized) || null;
  } catch { return null; }
}
function countryFlag(country) {
  const code = countryCode(country);
  if (!code) return null;
  const flag = node('img', undefined, 'country-flag');
  flag.src = `/static/flags/${code.toLowerCase()}.svg`;
  flag.alt = ''; flag.width = 20; flag.height = 15;
  flag.onerror = () => { flag.hidden = true; };
  return flag;
}
function countryLabel(country) {
  if (!country) return t("Country unknown");
  const code = countryCode(country);
  try { if (code) return new Intl.DisplayNames([locale()], {type: 'region'}).of(code); } catch {}
  return country;
}
let serverProfile;
let serverDialogCycle = 0;
let serverMeasurementCycle = 0;
const serverDialog = document.querySelector('#server-dialog');
function setServerChoice(value) {
  document.querySelector('#server-country').value = value;
  document.querySelector('#server-selected').textContent = value === '*' ? t("Selected: Automatic · all countries") : value ? t("Selected: {0}", {0: countryLabel(value)}) : t("Selected: Server from my configuration");
  for (const button of document.querySelectorAll('#server-dialog [data-server-choice]')) button.setAttribute('aria-pressed', String(button.dataset.serverChoice === value));
}
function serverChoice(text, value) {
  const button = node('button', text);
  button.type = 'button'; button.dataset.serverChoice = value;
  button.onclick = () => setServerChoice(value);
  return button;
}
async function chooseServer(profile) {
  const cycle = ++serverDialogCycle;
  serverProfile = profile.id;
  document.querySelector('#server-choices').replaceChildren(serverChoice(t("Automatic · all countries"), '*'), serverChoice(t("Use the server from my configuration"), ''));
  const countries = document.querySelector('#server-countries'); countries.replaceChildren();
  document.querySelector('#server-country-search').value = '';
  setServerChoice(profile.auto_country || '');
  document.querySelector('#server-recommendations').replaceChildren();
  document.querySelector('#server-measurement').textContent = t("Measuring recommended countries from your server…");
  document.querySelector('#save-server').disabled = true;
  serverDialog.showModal();
  try {
    const result = await api('proton/countries');
    if (cycle !== serverDialogCycle || !serverDialog.open) return;
    for (const country of result.countries) {
      const button = serverChoice(countryLabel(country), country);
      const flag = countryFlag(country); if (flag) button.append(flag);
      countries.append(button);
    }
    setServerChoice(document.querySelector('#server-country').value);
  } catch (error) { notice(error.message); }
  finally { document.querySelector('#save-server').disabled = false; }
  void loadRecommendations(cycle);
}
async function loadRecommendations(cycle, force = false) {
  const measurement = ++serverMeasurementCycle;
  try {
    const result = force ? await api('proton/recommendations/refresh', {}) : await api('proton/recommendations');
    if (measurement !== serverMeasurementCycle || cycle !== serverDialogCycle || !serverDialog.open) return;
    document.querySelector('#server-measurement').textContent = t("Sample: {0} measured candidates{1} · {2} · {3}. The measurement may be up to one minute old.", {0: result.tested, 1: result.totalCountries ? t(" · responses from {0} of {1} countries", {0: result.recommendations.length, 1: result.totalCountries}) : '', 2: new Date(result.measuredAt * 1000).toLocaleTimeString(locale()), 3: result.loadAvailable ? t("lowest load first, then latency") : t("recommended by measured latency")});
    if (!result.loadAvailable) document.querySelector('#server-measurement').textContent += result.loadStatus === 'authorization_required' ? t(" Proton requires API authentication for load data. The WireGuard configuration does not grant API access; automatic selection therefore uses latency only.") : t(" Load data could not be retrieved; automatic selection therefore uses measured latency only.");
    const table = node('table');
    const head = node('thead'); const heading = node('tr'); heading.append(node('th', t("Country")), node('th', t("Load")), node('th', t("Latency")), node('th', t("Measured server"))); head.append(heading);
    const body = node('tbody');
    for (const row of result.recommendations.slice(0, 6)) {
      const line = node('tr'); const country = node('td');
      const choose = serverChoice(countryLabel(row.country), row.country);
      const flag = countryFlag(row.country); if (flag) choose.append(flag);
      country.append(choose); line.append(country, node('td', row.loadPercent == null ? t("Unknown") : `${row.loadPercent} %`), node('td', `${row.latencyMs} ms`), node('td', row.server)); body.append(line);
    }
    table.append(head, body); document.querySelector('#server-recommendations').replaceChildren(table);
    setServerChoice(document.querySelector('#server-country').value);
  } catch (error) {
    if (measurement === serverMeasurementCycle && cycle === serverDialogCycle && serverDialog.open) {
      document.querySelector('#server-measurement').textContent = t("Recommendations could not be measured. You can still choose a country; latency is measured at startup.");
      notice(error.status === 401 ? t("Your login session expired. Open MediaVPN again from MediaHub.") : error.message || t("The MediaVPN connection was interrupted. Try refreshing recommendations again."));
    }
  }
}
document.querySelector('#server-country-search').oninput = event => {
  const query = event.target.value.trim().toLocaleLowerCase(locale());
  for (const button of document.querySelectorAll('#server-countries button')) button.hidden = !`${button.textContent} ${button.dataset.serverChoice}`.toLocaleLowerCase(locale()).includes(query);
};
document.querySelector('#refresh-servers').onclick = event => action(event.currentTarget, async () => { document.querySelector('#server-measurement').textContent = t("Fetching fresh data and measuring servers…"); await loadRecommendations(serverDialogCycle, true); });
document.querySelector('#close-server').onclick = () => serverDialog.close();
document.querySelector('#server-form').onsubmit = async event => {
  event.preventDefault();
  await action(document.querySelector('#save-server'), async () => {

    const current = [...document.querySelectorAll('#profiles .profile')].find(item => item.dataset.profileId === serverProfile);
    if (current?.querySelector('.status.connected') && !confirm(profileImpact({id:serverProfile}))) return;
    const result = await api(`profiles/${serverProfile}/server-selection`, {country: document.querySelector('#server-country').value || null}, 'PUT');
    serverDialog.close(); await refresh(); notice(result.reconnecting ? t("Server selection saved. VPN reconnects automatically; connected apps await the newly verified port.") : t("Server selection saved. The profile stays stopped until you press Start."), 'success');
  });
};
function selectVPNTab(value, focus = false) {
  if (!['connection', 'cloudflare'].includes(value)) return;
  const returning = value === 'connection' && vpnTab === 'cloudflare';
  vpnTab = value;
  for (const button of document.querySelectorAll('[data-vpn-tab]')) {
    (button.querySelector('.app-nav-label') || button).textContent = t(button.dataset.vpnTab === 'connection' ? 'Connection' : button.dataset.vpnTab === 'apps' ? 'Apps and domains' : 'Cloudflare');
    const selected = button.dataset.vpnTab === value;
    button.setAttribute('aria-selected', String(selected)); button.tabIndex = selected ? 0 : -1;
    document.querySelector('#panel-' + button.dataset.vpnTab).hidden = !selected;
    if (selected && focus) button.focus();
  }
  document.querySelector('#add').hidden = value !== 'connection' || appRole !== 'administrator';
  globalThis.MediaVPNGateway?.setTab(value);
  if (returning && selectedProfile) {
    const card = [...document.querySelectorAll('#profiles .profile')].find(item => item.dataset.profileId === selectedProfile);
    if (card) card.scrollIntoView({block:'nearest',behavior:'instant'});
  }
  if (value === 'cloudflare' && appRole === 'administrator') void refresh();

}
for (const button of document.querySelectorAll('[data-vpn-tab]')) {
  (button.querySelector('.app-nav-label') || button).textContent = t(button.dataset.vpnTab === 'connection' ? 'Connection' : button.dataset.vpnTab === 'apps' ? 'Apps and domains' : 'Cloudflare');
  button.onclick = () => selectVPNTab(button.dataset.vpnTab);
  button.onkeydown = event => {
    const tabs = ['connection', 'cloudflare']; const index = tabs.indexOf(button.dataset.vpnTab);
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) {
      event.preventDefault(); selectVPNTab(event.key === 'Home' ? tabs[0] : event.key === 'End' ? tabs[tabs.length - 1] : tabs[(index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length], true);
    }
  };
}
async function refresh() {
  if (refreshing) return refreshing;
  refreshing = refreshProfiles().finally(() => { refreshing = null; });
  return refreshing;
}
// Keep keyboard position and disclosures when a refreshed list replaces its rows.
function preserveListInteraction(target, key) {
  const controls = 'button, summary, a, input, select';
  const active = document.activeElement;
  const rows = [...target.children];
  const focusedRow = rows.find(row => row.contains(active));
  const focusedKey = focusedRow?.dataset[key];
  const focusIndex = focusedRow ? [...focusedRow.querySelectorAll(controls)].indexOf(active) : -1;
  const opened = new Set(rows.filter(row => row.querySelector('details[open]')).map(row => row.dataset[key]));
  return () => {
    for (const row of target.children) {
      if (opened.has(row.dataset[key])) { const details = row.querySelector('details'); if (details) details.open = true; }
      if (focusIndex >= 0 && row.dataset[key] === focusedKey) row.querySelectorAll(controls)[focusIndex]?.focus({preventScroll: true});
    }
  };
}

let latestAssignments = null, assignmentRequest = null, profileRenderKey = null;
async function refreshProfiles() {
  const [runtime, profiles] = await Promise.all([api('runtime'),api('profiles')]);
  const assignments = latestAssignments;
  if (appRole === 'administrator' && !assignmentRequest) {
    assignmentRequest = api('hub-apps').then(value => {
      latestAssignments = value;
      for (const profile of profiles) {
        const slot = document.querySelector(`[data-profile-id="${profile.id}"] .assignment-slot`);
        if (slot && !slot.contains(document.activeElement)) {
          const key = JSON.stringify([value.apps, value.error, profile.id, document.documentElement.lang]);
          if (slot.dataset.observation !== key) {
            slot.replaceChildren(profileApps(profile, profiles, value, runtime.enabled));
            slot.dataset.observation = key;
          }
        }
      }
      document.querySelector('#reset-app-assignments').hidden = !value.apps?.some(app => app.enabled !== false || app.pending);
    }).catch(() => {
      latestAssignments = null;
      for (const slot of document.querySelectorAll('.assignment-slot')) {
        delete slot.dataset.observation;
        slot.replaceChildren(node('p',t('App status unavailable · retrying'), 'muted'));
      }
    }).finally(() => { assignmentRequest = null; });
  }
  document.querySelector('#runtime-state').textContent = runtime.enabled ? t("VPN runtime enabled · status checked now") : t("Preview · tunnel startup is blocked. No traffic uses the VPN yet.");
  if (vpnTab === 'cloudflare' && !gatewayRefresh) {
    gatewayRefresh = refreshSharedApps(profiles).catch(error => notice(error.message)).finally(() => { gatewayRefresh = null; });
  }
  const activeProfile = profiles.find(profile => profile.healthy) || profiles.find(profile => profile.state === 'starting');
  if (activeProfile) document.querySelector('#runtime-state').textContent = [activeProfile.name, t(statusNames[activeProfile.state]), countryLabel(activeProfile.country), activeProfile.publicIp].filter(Boolean).join(' \u00b7 ');
  const seed=runtime.seedbox;
  const renderKey=JSON.stringify([seed?.profileId,seed?.ready,seed?.dedicatedPort,seed?.forwardedPort,profiles.map(({checkedAt,...profile})=>profile),runtime.enabled,appRole,document.documentElement.lang]);
  if(renderKey===profileRenderKey)return;profileRenderKey=renderKey;
  const target = document.querySelector('#profiles'); const restoreInteraction = preserveListInteraction(target, 'profileId'); target.replaceChildren();
  if (!profiles.length) {
    const empty = node('div', undefined, 'empty');
    empty.append(node('div', '◇', 'empty-orbit'), node('h2', t("No connections yet.")), node('p', t("Create your first VPN connection."), 'muted'));
    if (appRole !== 'viewer') empty.append(control(t("New connection"), () => dialog.showModal(), 'primary'));
    target.append(empty);
  }
  for (const profile of profiles) {
    const ownPort=seed?.enabled && seed.profileId===profile.id && seed.ready && seed.dedicatedPort && profile.portPending && profile.healthy && seed.publicIp===profile.publicIp;
    const item = node('article',undefined,'profile'); item.dataset.profileId = profile.id; rememberProfile(item); const details = node('div');
    details.append(node('h2',profile.name),node('span',t(statusNames[profile.state]) || t("Unknown"),'status ' + (profile.healthy ? 'connected' : '')),node('p',`WireGuard · ${profile.endpoint}:${profile.port}`),node('p',t("Exit IP · {0}", {0: profile.healthy && profile.publicIp || t("Unverified")})),
      node('p', ownPort ? t("MediaSeed · separate Proton port {0}",{0:seed.forwardedPort}) : t("Forwarded port · {0}", {0: profile.healthy && profile.forwardedPort || t(profile.port_forwarding ? "Waiting for port" : "Disabled")})));
    const controls = node('div',undefined,'actions');
    const country = node('p', t("Country: {0}", {0: countryLabel(profile.country)}), 'country-label');
    const flag = countryFlag(profile.country); if (flag) country.append(flag);
    details.append(country);
    details.append(node('p', profile.auto_country ? t("Automatic server selection · {0}{1}", {0: profile.auto_country === '*' ? t("across countries") : profile.auto_country, 1: profile.selectedServer ? ' · ' + profile.selectedServer + ' · ' + profile.latencyMs + t(" ms at selection") : t(" · selected at startup")}) : t("Server from your configuration")));
    controls.append(control(t("Server selection"), () => chooseServer(profile)));
    const start = control('Start',async()=>{await api(`profiles/${profile.id}/start`,{}); await refresh(); notice(t("Start requested. Checking the connection."),'success');},'primary'); start.disabled = !runtime.enabled;
    const stop = control('Stop',async()=>{if (profile.healthy && !confirm(profileImpact(profile))) return;await api(`profiles/${profile.id}/stop`,{}); await refresh(); notice(t("The connection has stopped."),'success');}); stop.disabled = !runtime.enabled;
    const forwarding = node('label'); const toggle = node('input'); toggle.type = 'checkbox'; toggle.checked = profile.port_forwarding === true; toggle.disabled = !runtime.enabled;
    forwarding.append(toggle, node('span', t("Proton port forwarding (NAT-PMP)")));
    toggle.onchange = () => action(toggle, async () => { if (!confirm(t("This stops the tunnel. Only enable it with a Proton profile created with NAT-PMP. Start the profile again after changing it."))) { toggle.checked = !toggle.checked; return; } await api(`profiles/${profile.id}/forwarding`, {enabled: toggle.checked}, 'PUT'); await refresh(); notice(t("Port forwarding setting saved. The profile has stopped; start it again."), 'success'); });
    forwarding.hidden = appRole !== 'administrator';
    controls.hidden = appRole !== 'administrator';
    details.append(forwarding);
    controls.append(start,stop,control(t("Remove"),async()=>{if (!confirm(t("Stop and remove {0}? The profile's private key will be deleted.", {0: profile.name}))) return; await api('profiles/'+profile.id,undefined,'DELETE'); await refresh(); notice(t("The connection has been removed."),'success');},'danger'));
    const more = node('details', undefined, 'profile-more'); more.dataset.profileId = profile.id; more.open = expandedProfiles.has(profile.id);
    more.append(node('summary', t('Show details')));
    const endpoint = details.querySelector('p'); if (endpoint) more.append(endpoint);
    const serverInfo = country.nextElementSibling; if (serverInfo) more.append(serverInfo);
    more.append(forwarding);
    const remove = controls.querySelector('.danger'); if (remove) more.append(remove);
    more.ontoggle = () => { if (!more.isConnected) return; if (more.open) expandedProfiles.add(profile.id); else expandedProfiles.delete(profile.id); };
    if (ownPort) details.append(node('p',t('MediaSeed is using a separately verified port while the main port is unavailable.'),'muted'));
    else if (seed?.enabled && seed.profileId===profile.id && !seed.ready && profile.healthy && profile.portPending && profile.port_forwarding)
      details.append(node('p',t('The VPN is connected. MediaSeed waits for a verified port before starting the torrent client.'),'muted'));
    installCheck(profile, details, controls);
    details.append(more);
    if (appRole === 'administrator') { const slot = node('div', undefined, 'assignment-slot'); slot.append(assignments ? profileApps(profile, profiles, assignments, runtime.enabled) : node('p',t('Loading app status…'),'muted')); details.append(slot); }
    if(appRole==='administrator')controls.append(control(t('Domains and gateway'),()=>{MediaVPNGateway.openProfile(profile.id);selectVPNTab('cloudflare');}));
    item.append(details,controls); target.append(item);
  }
  const reset = document.querySelector('#reset-app-assignments');
  reset.hidden = appRole !== 'administrator' || !assignments?.apps?.some(app => app.enabled !== false || app.pending);
  reset.onclick = () => action(reset, async () => {
    if (!confirm(t('Remove all app VPN assignments? MediaSeed stops; Plex and Jellyfin return to their normal network. VPN profiles and domains are kept.'))) return;
    const latest = await api('hub-apps');
    const failures = [];
    for (const app of latest.apps || []) {
      if (app.enabled == null) { failures.push(app.name + ': ' + t('Status unavailable')); continue; }
      if (app.enabled !== true && !app.pending) continue;
      try { await api('hub-apps/' + app.id, {enabled: false, profileId: app.profileId || null}, 'PUT'); }
      catch (error) { failures.push(app.name + ': ' + error.message); }
    }
    await refresh();
    notice(failures.length ? failures.join(' · ') : t('App assignments removed. Choose apps on each connection.'), failures.length ? 'danger' : 'success');
  });
  restoreInteraction();
}

function profileApps(profile, profiles, assignments, runtimeEnabled) {
  const box = node('fieldset', undefined, 'profile-apps');
  box.append(node('legend', t('Apps on this connection')));
  if (assignments.error) { box.append(node('p', assignments.error, 'muted')); return box; }
  if (!assignments.apps?.length) { box.append(node('p', t('Install an app in MediaHub to assign it here.'), 'muted')); return box; }
  for (const app of assignments.apps) {
    const label = node('label', undefined, 'profile-app-choice');
    const input = node('input'); input.type = 'checkbox';
    input.checked = (app.enabled === true || app.pending) && app.profileId === profile.id;
    input.disabled = !runtimeEnabled || app.enabled == null || (app.id === 'mediaseed' && !profile.port_forwarding);
    const description = node('span'); description.append(node('strong', app.name));
    const other = (app.enabled || app.pending) && app.profileId !== profile.id;
    const status = app.enabled == null ? t('Status unavailable') : app.id === 'mediaseed' && !profile.port_forwarding ? t('Enable NAT-PMP in profile details first.') : other ? t('Uses {0}', {0: profiles.find(item => item.id === app.profileId)?.name || t('another connection')}) : input.checked ? t(app.ready ? 'Connected' : 'Waiting for verified VPN') : t('Not assigned');
    description.append(node('small', status)); label.append(input, description); box.append(label);
    if (['mediaseed','plex','jellyfin'].includes(app.id)) {
      const domain = control(t('Domain for {0}', {0: app.name}), () => {
        selectProfile(profile.id);
        MediaVPNGateway.openProfile(profile.id, 'org.mediahub.' + app.id);
        selectVPNTab('cloudflare', true);
      }, 'domain-link');
      box.append(domain);
    }
    if (app.pending && app.profileId === profile.id) {
      description.append(node('small', t('Assignment not confirmed. Retry or remove it.')));
      box.append(control(t('Retry assignment'), async () => { await api('hub-apps/' + app.id, {enabled: true, profileId: profile.id}, 'PUT'); await refresh(); }));
    }
    input.onchange = () => action(input, async () => {
      const enabled = input.checked;
      if (enabled && other && !confirm(t('Move {0} to {1}? Its connection will briefly restart.', {0: app.name, 1: profile.name}))) { input.checked = false; return; }
      try {
        await api('hub-apps/' + app.id, {enabled, profileId: profile.id}, 'PUT');
        notice(t('App connection saved.'), 'success');
      } finally { await refresh(); }
    });
  }
  return box;
}
async function refreshSharedApps(profiles) {
  if (globalThis.MediaVPNGateway) return globalThis.MediaVPNGateway.refresh(profiles);
  let target = document.querySelector('#shared-apps');
  if (!target) {
    target = node('section', undefined, 'secondary app-connections');
    target.id = 'shared-apps';
    document.querySelector('#panel-apps').replaceChildren(target);
  }
  target.replaceChildren(node('h2', t('Shared VPN gateway')));
  if (appRole !== 'administrator') { target.hidden = true; return; }
  target.hidden = false;
  try {
    const data = await api('hub-apps');
    target.append(node('p', t('One Proton connection shared by selected installed apps. Internet access is blocked if the VPN fails.')));
    const select = node('select'); select.setAttribute('aria-label', t('VPN profile'));
    for (const profile of data.gateway.profiles) {
      const option = node('option', profile.name); option.value = profile.id;
      option.selected = profile.id === data.gateway.profileId; select.append(option);
    }
    const enable = control(t('Enable shared VPN'), async () => {
      await api('hub-gateway', {enabled: true, profileId: select.value}, 'PUT'); await refresh();
    }, 'primary'); enable.disabled = !data.gateway.profiles.length;
    const stop = control(t('Stop shared VPN'), async () => {
      await api('hub-gateway', {enabled: false, profileId: data.gateway.profileId}, 'PUT'); await refresh();
    }); stop.disabled = !data.gateway.enabled;
    const controls = node('div', undefined, 'actions'); controls.append(select, enable, stop);
    target.append(controls, node('p', t(data.gateway.ready ? 'Shared VPN verified' : 'Shared VPN not verified')));
    if (data.gateway.message) target.append(node('p', t(data.gateway.message), 'muted'));
    for (const app of data.apps) {
      if (app.id === "mediaseed") {
        target.append(node("p", t("Select MediaSeed's VPN profile in MediaSeed. It can use a different profile from Plex and this gateway."), "muted"));
        continue;
      }
      const label = node('label'); const toggle = node('input'); toggle.type = 'checkbox';
      toggle.checked = app.enabled === true;
      toggle.disabled = app.enabled === null || (!app.enabled && !data.gateway.ready);
      toggle.onchange = () => action(toggle, async () => {
        try { await api('hub-apps/' + app.id, {enabled: toggle.checked}, 'PUT'); }
        finally { await refreshSharedApps(); }
      });
      label.append(toggle, node('span', app.name + ' · ' + t(app.ready ? 'Connected' : app.phase === 'unavailable' ? 'Status unavailable' : 'Not connected')));
      target.append(label);
      if (app.message) target.append(node('p', t(app.message), 'muted'));
    }
    if (!data.apps.length) target.append(node('p', t('Install a supported app in MediaHub to share this connection.')));
  } catch (error) {
    target.append(node('p', error.message, 'muted'));
  }
}
async function workspace() { selectVPNTab(vpnTab); document.querySelector('#add').hidden = appRole !== 'administrator'; document.querySelector('#session-loading').hidden = true; document.querySelector('#identity').hidden = true; document.querySelector('.topbar').hidden = false; document.querySelector('#workspace').hidden = false; try { await refresh(); } catch(error) { notice(error.message); } }
document.querySelector('#login').onsubmit = async event => { event.preventDefault(); const button = document.querySelector('#login-submit'); await action(button,async()=>{const body = Object.fromEntries(new FormData(event.target)); if (needsSetup) { await api('auth/setup',body); needsSetup = false; } csrf = (await api('auth/login',body)).csrf; const identity = await api('auth/me'); setLanguage(identity.language || 'en'); globalThis.MediaAppTheme.applyIdentity(identity); event.target.reset(); await workspace();}); };
document.querySelector('#logout').onclick = event => action(event.target,async()=>{await api('auth/logout',{}); location.reload();});
document.querySelector('#add').onclick = () => dialog.showModal();
document.querySelector('#close-dialog').onclick = () => dialog.close();
document.querySelector('#refresh').onclick = event => action(event.target,refresh);
document.querySelector('#profile-form').onsubmit = async event => {event.preventDefault(); const form = event.target; await action(form.querySelector('button[type="submit"]'),async()=>{const file = document.querySelector('#configuration').files[0]; if (!file || file.size > 16384) throw new Error(t("Choose a WireGuard file no larger than 16 KiB.")); await api('profiles',{name:form.elements.namedItem('name').value,configuration:await file.text(),port_forwarding:form.elements.namedItem('port_forwarding').checked}); form.reset(); dialog.close(); await refresh(); notice(t("The connection is saved and has not started."),'success');});};
async function initializeLogin() {
  try {
    const status = await api('auth/status'); needsSetup = status.needsSetup;
    if (status.managed) {
      document.querySelector('#login').hidden = true;
      try { const identity = await api('auth/me'); setLanguage(identity.language || 'en'); globalThis.MediaAppTheme.applyIdentity(identity); selectVPNTab(vpnTab); csrf = identity.csrf; appRole = identity.role; await workspace(); }
      catch (error) { if (error.status === 401) location.replace(status.loginUrl); else notice(error.message); }
      return;
    }
    document.querySelector('#session-loading').hidden = true; document.querySelector('#identity').hidden = false;
    document.querySelector('#identity-title').textContent = needsSetup ? t("A fresh start.") : t("Welcome back.");
    document.querySelector('#login-submit').textContent = needsSetup ? t("Create administrator") : t("Sign in");
    try { const identity = await api('auth/me'); setLanguage(identity.language || 'en'); globalThis.MediaAppTheme.applyIdentity(identity); selectVPNTab(vpnTab); csrf = identity.csrf; appRole = identity.role || 'administrator'; await workspace(); } catch {}
  } catch(error) { notice(error.message); }
}
void initializeLogin();
let refreshingStatus = false;
async function refreshStatus() {
  if (refreshingStatus || document.hidden || document.querySelector('#workspace').hidden || busy) return;
  refreshingStatus = true;
  try { await refresh(); } catch {
    document.querySelector('#runtime-state').textContent = t('Connection lost · showing the last response. Check the server and retry.');
    for (const row of document.querySelectorAll('#profiles .status.connected')) {
      row.classList.remove('connected'); row.textContent = t('Last known status');
    }
    profileRenderKey = null;
  } finally { refreshingStatus = false; }
}
setInterval(() => { void refreshStatus(); }, 5000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) void refreshStatus(); });
window.addEventListener('focus', () => { void refreshStatus(); });

const accountLanguage = document.querySelector('#account-language');
if (accountLanguage) { accountLanguage.onchange = () => setLanguage(accountLanguage.value); setLanguage(accountLanguage.value || 'en'); }

let refreshingPreferences = false;
async function refreshAccountPreferences() {
  if (refreshingPreferences || document.hidden || document.querySelector('#workspace').hidden) return;
  refreshingPreferences = true;
  try { const identity = await api('auth/me'); setLanguage(identity.language || 'en'); globalThis.MediaAppTheme.applyIdentity(identity); } catch {} finally { refreshingPreferences = false; }
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) void refreshAccountPreferences(); });
window.addEventListener('focus', () => { void refreshAccountPreferences(); });
setInterval(() => { void refreshAccountPreferences(); }, 60000);

async function displayAppVersion() {
  try {
    const response = await fetch('/healthz', {cache: 'no-store'});
    if (!response.ok) return;
    const {version} = await response.json();
    if (typeof version !== 'string') return;
    for (const label of document.querySelectorAll('[data-app-version]')) {
      label.textContent = 'MediaVPN ' + version;
    }
  } catch {
    // Keep the product name visible while the version is unavailable.
  }
}
void displayAppVersion();

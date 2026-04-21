/* ═══════════════════════════════════════════════════════
   SigNal — Frontend Application
   Vanilla JS SPA — routing, API calls, SSE progress
   ═══════════════════════════════════════════════════════ */

const API = '';  // Same origin

// ─── SPA Router ──────────────────────────────────────────

const navItems = document.querySelectorAll('.nav-item');
const pages = document.querySelectorAll('.page');

function navigateTo(pageName) {
  pages.forEach(p => p.classList.remove('active'));
  navItems.forEach(n => n.classList.remove('active'));

  const page = document.getElementById(`page-${pageName}`);
  const nav = document.querySelector(`[data-page="${pageName}"]`);
  if (page) page.classList.add('active');
  if (nav) nav.classList.add('active');

  window.location.hash = pageName;

  // Load data for the page
  if (pageName === 'dashboard') loadDashboard();
  if (pageName === 'instagram') loadInstagramNativeStatus();
  if (pageName === 'providers') loadProviders();
  if (pageName === 'settings') loadSettings();
}

navItems.forEach(item => {
  item.addEventListener('click', () => navigateTo(item.dataset.page));
});

// Init from hash
const initPage = window.location.hash.slice(1) || 'dashboard';
navigateTo(initPage);

window.addEventListener('hashchange', () => {
  const page = window.location.hash.slice(1);
  if (page) navigateTo(page);
});


// ─── Toast Notifications ─────────────────────────────────

function showToast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  const toast = document.createElement('div');
  toast.className = `toast toast-${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(8px)';
    toast.style.transition = 'all 0.3s ease';
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}


// ─── API Helpers ─────────────────────────────────────────

async function apiGet(endpoint) {
  const res = await fetch(`${API}${endpoint}`);
  if (!res.ok) throw new Error(`API error: ${res.status}`);
  return res.json();
}

async function apiPost(endpoint, body) {
  const res = await fetch(`${API}${endpoint}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `API error: ${res.status}`);
  }
  return res.json();
}


// ─── Dashboard ───────────────────────────────────────────

async function loadDashboard() {
  try {
    const stats = await apiGet('/api/stats');
    document.getElementById('stat-notes').textContent = stats.total_notes;
    document.getElementById('stat-categories').textContent = Object.keys(stats.by_category || {}).length;
    document.getElementById('stat-index').textContent = stats.index_entries;

    // Load recent notes
    if (stats.recent_notes && stats.recent_notes.length > 0) {
      const noteList = document.getElementById('recent-notes');
      noteList.innerHTML = stats.recent_notes.map(note => renderNoteItem(note)).join('');
    }
  } catch (e) {
    console.warn('Dashboard load failed:', e);
  }
}

function renderNoteItem(note) {
  const categoryColors = {
    'AI Tool': 'cyan', 'GitHub Repo': 'purple', 'Workflow': 'green',
    'Platform': 'amber', 'Guide': 'cyan', 'Resource': 'purple'
  };
  const color = categoryColors[note.category] || 'cyan';
  const score = Math.round((note.quality_score || 0) * 100);

  return `
    <div class="note-item">
      <div class="note-info">
        <div class="note-title">${escapeHtml(note.title)}</div>
        <div class="note-meta">
          <span class="badge badge-${color}">${note.category}</span>
          ${note.discovered_from ? `<span>from ${escapeHtml(note.discovered_from)}</span>` : ''}
        </div>
      </div>
      <div class="note-score">
        <div class="score-label">${score}%</div>
        <div class="progress-bar"><div class="fill" style="width:${score}%"></div></div>
      </div>
    </div>`;
}


// ─── Extract ─────────────────────────────────────────────

async function quickExtract() {
  const url = document.getElementById('quick-url').value.trim();
  if (!url) { showToast('Please enter a URL', 'error'); return; }
  if (isInstagramUrl(url)) {
    navigateTo('instagram');
    document.getElementById('instagram-native-url').value = url;
    showToast('Instagram URLs now use the dedicated native-app page', 'info');
    return;
  }
  navigateTo('extract');
  document.getElementById('extract-url').value = url;
  runExtract();
}

async function runExtract() {
  const url = document.getElementById('extract-url').value.trim();
  if (!url) { showToast('Please enter a URL', 'error'); return; }
  if (isInstagramUrl(url)) {
    showToast('Use the Instagram page for reel extraction', 'info');
    navigateTo('instagram');
    document.getElementById('instagram-native-url').value = url;
    return;
  }

  const btn = document.getElementById('extract-btn');
  btn.disabled = true;
  document.getElementById('extract-btn-text').textContent = 'Extracting...';
  document.getElementById('extract-btn-spinner').style.display = 'inline-block';

  const progressSection = document.getElementById('extract-progress-section');
  const resultSection = document.getElementById('extract-result-section');
  const consoleEl = document.getElementById('extract-console');

  progressSection.style.display = 'block';
  resultSection.style.display = 'none';
  consoleEl.innerHTML = '';

  appendLog(consoleEl, `Starting extraction: ${url}`, 'info');

  try {
    const data = await apiPost('/api/extract', { url });

    if (data.note) {
      appendLog(consoleEl, '✓ Content extracted and analyzed', 'success');
      appendLog(consoleEl, `✓ Saved: ${data.note.title}`, 'success');
      showNotePreview(data.note, 'extract-result');
      resultSection.style.display = 'block';
      showToast(`Note created: ${data.note.title}`, 'success');
      addActivity(`Extracted: ${data.note.title}`, '🔗');
      loadDashboard();
    } else {
      appendLog(consoleEl, data.message || 'No note created', 'warn');
      showToast(data.message || 'No note created — content may be low quality', 'info');
    }
  } catch (e) {
    appendLog(consoleEl, `Error: ${e.message}`, 'error');
    showToast(`Extraction failed: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
    document.getElementById('extract-btn-text').textContent = 'Extract';
    document.getElementById('extract-btn-spinner').style.display = 'none';
  }
}


// ─── Instagram Native ───────────────────────────────────

async function loadInstagramNativeStatus() {
  const summary = document.getElementById('instagram-native-status-summary');
  const grid = document.getElementById('instagram-native-stack-grid');
  const checklist = document.getElementById('instagram-native-checklist');
  const references = document.getElementById('instagram-native-references');
  if (!summary || !grid || !checklist || !references) return;

  summary.className = 'status-banner status-pending';
  summary.textContent = 'Loading native automation status...';
  grid.innerHTML = '';
  checklist.innerHTML = '';
  references.innerHTML = '';

  try {
    const status = await apiGet('/api/instagram/native/status');
    const ready = !!status.ready;
    summary.className = `status-banner ${ready ? 'status-ready' : 'status-warning'}`;
    summary.textContent = ready
      ? `Ready for native extraction via ${status.strategy}.`
      : (status.issues?.[0] || 'Native pipeline needs setup before it can run.');

    const cards = [
      ['Enabled', status.enabled ? 'Yes' : 'No'],
      ['Strategy', status.strategy || '—'],
      ['Runtime', status.use_emulator ? 'Android Emulator' : 'Android Device'],
      ['Device', status.device_serial || 'Not connected'],
      ['ADB', status.adb_path || 'Missing'],
      ['Emulator', status.emulator_path || 'Missing'],
      ['Appium CLI', status.appium_path || (status.appium_server_reachable ? 'Server reachable' : 'Missing')],
      ['Appium Python', status.appium_python_client ? 'Installed' : 'Missing'],
      ['Instagram App', status.instagram_installed === true ? 'Installed' : (status.instagram_installed === false ? 'Missing' : 'Unknown')],
      ['AVD', status.avd_name || '—'],
      ['Server URL', status.appium_server_url || '—'],
    ];

    grid.innerHTML = cards.map(([label, value]) => `
      <div class="stack-card">
        <div class="stack-label">${escapeHtml(label)}</div>
        <div class="stack-value">${escapeHtml(value)}</div>
      </div>
    `).join('');

    const issues = status.issues || [];
    const steps = status.next_steps || [];
    checklist.innerHTML = [
      ...issues.map(item => `<div class="check-item check-issue">• ${escapeHtml(item)}</div>`),
      ...steps.map(item => `<div class="check-item">• ${escapeHtml(item)}</div>`),
    ].join('') || '<div class="check-item">No checklist items yet.</div>';

    references.innerHTML = (status.references || []).map(ref => `
      <a class="reference-item" href="${escapeHtml(ref.url)}" target="_blank" rel="noreferrer">
        <span>${escapeHtml(ref.name)}</span>
        <span>↗</span>
      </a>
    `).join('') || '<div class="check-item">No references available.</div>';
  } catch (e) {
    summary.className = 'status-banner status-warning';
    summary.textContent = `Failed to load native status: ${e.message}`;
    checklist.innerHTML = `<div class="check-item check-issue">• ${escapeHtml(e.message)}</div>`;
  }
}

async function runInstagramNativeExtract() {
  const url = document.getElementById('instagram-native-url').value.trim();
  if (!url) { showToast('Enter an Instagram reel URL', 'error'); return; }
  if (!isInstagramUrl(url)) { showToast('Enter a valid Instagram reel or post URL', 'error'); return; }

  const btn = document.getElementById('instagram-native-btn');
  btn.disabled = true;
  document.getElementById('instagram-native-btn-text').textContent = 'Running...';
  document.getElementById('instagram-native-btn-spinner').style.display = 'inline-block';

  const progressSection = document.getElementById('instagram-native-progress-section');
  const resultSection = document.getElementById('instagram-native-result-section');
  const consoleEl = document.getElementById('instagram-native-console');

  progressSection.style.display = 'block';
  resultSection.style.display = 'none';
  consoleEl.innerHTML = '';

  appendLog(consoleEl, `Starting native Instagram extraction: ${url}`, 'info');
  appendLog(consoleEl, 'Checking Android/Appium stack...', 'info');

  try {
    const status = await apiGet('/api/instagram/native/status');
    if (!status.ready) {
      throw new Error(status.issues?.[0] || 'Native Instagram stack is not ready');
    }

    appendLog(consoleEl, '✓ Native stack is ready', 'success');
    appendLog(consoleEl, 'Launching Android/Appium workflow...', 'info');

    const data = await apiPost('/api/instagram/native/extract', { url });
    if (data.note) {
      appendLog(consoleEl, '✓ Native content extracted and analyzed', 'success');
      appendLog(consoleEl, `✓ Saved: ${data.note.title}`, 'success');
      showNotePreview(data.note, 'instagram-native-result');
      resultSection.style.display = 'block';
      showToast(`Native Instagram note created: ${data.note.title}`, 'success');
      addActivity(`Instagram native extract: ${data.note.title}`, '📱');
      loadDashboard();
    } else {
      appendLog(consoleEl, data.message || 'No note created', 'warn');
      showToast(data.message || 'Native extraction completed without a saved note', 'info');
    }
  } catch (e) {
    appendLog(consoleEl, `Error: ${e.message}`, 'error');
    showToast(`Instagram native extraction failed: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
    document.getElementById('instagram-native-btn-text').textContent = 'Run Native Extract';
    document.getElementById('instagram-native-btn-spinner').style.display = 'none';
    loadInstagramNativeStatus();
  }
}


// ─── Discover ────────────────────────────────────────────

async function runDiscover() {
  const input = document.getElementById('discover-creators').value.trim();
  if (!input) { showToast('Enter at least one Instagram handle', 'error'); return; }

  const creators = input.split(/[,\s]+/).filter(Boolean).map(c => c.startsWith('@') ? c : '@' + c);

  const btn = document.getElementById('discover-btn');
  btn.disabled = true;
  document.getElementById('discover-btn-text').textContent = 'Discovering...';
  document.getElementById('discover-btn-spinner').style.display = 'inline-block';

  const progressSection = document.getElementById('discover-progress-section');
  const resultSection = document.getElementById('discover-result-section');
  const consoleEl = document.getElementById('discover-console');

  progressSection.style.display = 'block';
  resultSection.style.display = 'none';
  consoleEl.innerHTML = '';

  appendLog(consoleEl, `Discovering: ${creators.join(', ')}`, 'info');

  try {
    const data = await apiPost('/api/discover', { creators });

    appendLog(consoleEl, `✓ Scanned ${data.report?.targets_scanned || 0} targets`, 'success');
    appendLog(consoleEl, `✓ Discovered ${data.report?.posts_discovered || 0} posts`, 'success');
    appendLog(consoleEl, `✓ Created ${data.report?.notes_created || 0} notes`, 'success');

    if (data.report?.notes_created > 0) {
      document.getElementById('discover-result-title').textContent =
        `✅ Discovery Complete — ${data.report.notes_created} notes created`;
      const resultsEl = document.getElementById('discover-results');
      resultsEl.innerHTML = (data.notes || []).map(note => renderNoteItem(note)).join('');
      resultSection.style.display = 'block';
      showToast(`Created ${data.report.notes_created} notes`, 'success');
    } else {
      showToast('No notes created this session', 'info');
    }

    addActivity(`Discovered ${creators.length} creators → ${data.report?.notes_created || 0} notes`, '🔍');
    loadDashboard();
  } catch (e) {
    appendLog(consoleEl, `Error: ${e.message}`, 'error');
    showToast(`Discovery failed: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
    document.getElementById('discover-btn-text').textContent = 'Discover';
    document.getElementById('discover-btn-spinner').style.display = 'none';
  }
}


// ─── Session ─────────────────────────────────────────────

async function runSession() {
  const creatorsInput = document.getElementById('session-creators').value.trim();
  const urlsInput = document.getElementById('session-urls').value.trim();

  const creators = creatorsInput ? creatorsInput.split(/[,\s]+/).filter(Boolean) : null;
  const urls = urlsInput ? urlsInput.split('\n').map(u => u.trim()).filter(Boolean) : null;

  if (!creators && !urls) { showToast('Enter at least one creator or URL', 'error'); return; }

  const btn = document.getElementById('session-btn');
  btn.disabled = true;
  document.getElementById('session-btn-text').textContent = 'Running...';
  document.getElementById('session-btn-spinner').style.display = 'inline-block';

  const progressSection = document.getElementById('session-progress-section');
  const resultSection = document.getElementById('session-result-section');
  const consoleEl = document.getElementById('session-console');

  progressSection.style.display = 'block';
  resultSection.style.display = 'none';
  consoleEl.innerHTML = '';

  appendLog(consoleEl, 'Starting research session...', 'info');
  if (creators) appendLog(consoleEl, `Creators: ${creators.join(', ')}`, 'info');
  if (urls) appendLog(consoleEl, `URLs: ${urls.length} target(s)`, 'info');

  try {
    const data = await apiPost('/api/session', { creators, urls });
    const report = data.report || {};

    appendLog(consoleEl, `✓ Session complete`, 'success');
    appendLog(consoleEl, `  Targets: ${report.targets_scanned || 0}`, 'info');
    appendLog(consoleEl, `  Posts discovered: ${report.posts_discovered || 0}`, 'info');
    appendLog(consoleEl, `  Notes created: ${report.notes_created || 0}`, 'success');
    appendLog(consoleEl, `  Skipped (dup): ${report.notes_skipped_duplicate || 0}`, 'warn');
    appendLog(consoleEl, `  Skipped (quality): ${report.notes_skipped_quality || 0}`, 'warn');

    if (report.notes_created > 0) {
      document.getElementById('session-result-title').textContent =
        `✅ Session Complete — ${report.notes_created} notes created`;
      const resultsEl = document.getElementById('session-results');
      resultsEl.innerHTML = `<div class="note-list">${(data.notes || []).map(note => renderNoteItem(note)).join('')}</div>`;
      resultSection.style.display = 'block';
      showToast(`Session complete — ${report.notes_created} notes`, 'success');
    } else {
      showToast('Session complete — no new notes created', 'info');
    }

    addActivity(`Session: ${report.notes_created || 0} notes from ${report.targets_scanned || 0} targets`, '🚀');
    loadDashboard();
  } catch (e) {
    appendLog(consoleEl, `Error: ${e.message}`, 'error');
    showToast(`Session failed: ${e.message}`, 'error');
  } finally {
    btn.disabled = false;
    document.getElementById('session-btn-text').textContent = '🚀 Start Session';
    document.getElementById('session-btn-spinner').style.display = 'none';
  }
}


// ─── Providers ───────────────────────────────────────────

async function loadProviders() {
  try {
    const data = await apiGet('/api/providers');
    const grid = document.getElementById('provider-grid');

    grid.innerHTML = data.providers.map(p => {
      const isActive = p.name === data.active_provider;
      const statusBadge = isActive
        ? '<span class="badge badge-green">● Active</span>'
        : (p.available ? '<span class="badge badge-cyan">✓ Ready</span>' : '<span class="badge" style="background:rgba(255,255,255,0.04);color:var(--text-muted);">○ Not Set</span>');

      return `
        <div class="card provider-card ${isActive ? 'is-active' : ''}">
          <div class="provider-header">
            <span class="provider-name">${p.name}</span>
            ${statusBadge}
          </div>
          <div class="provider-desc">${escapeHtml(p.description)}</div>
          <div class="provider-models">
            ${p.key_env ? `<div style="margin-bottom:4px; color:var(--text-muted);">Key: ${p.key_env}</div>` : ''}
            ${p.models.length ? p.models.slice(0, 3).join(', ') + (p.models.length > 3 ? ` (+${p.models.length-3})` : '') : 'auto-detect'}
          </div>
        </div>`;
    }).join('');

    // Update sidebar footer
    document.getElementById('provider-status-label').textContent =
      `${data.active_provider} / ${data.active_model}`;
    const dot = document.getElementById('provider-status-dot');
    dot.style.background = data.provider_validated ? 'var(--green)' : 'var(--amber)';
    dot.style.boxShadow = data.provider_validated ? '0 0 6px var(--green)' : '0 0 6px var(--amber)';

  } catch (e) {
    console.warn('Providers load failed:', e);
  }
}


// ─── Settings ────────────────────────────────────────────

async function loadSettings() {
  try {
    const data = await apiGet('/api/settings');
    document.getElementById('setting-provider').value = data.provider || 'nvidia';
    document.getElementById('setting-model').value = data.model || '';
    document.getElementById('setting-threshold').value = data.quality_threshold || 0.6;
    document.getElementById('threshold-value').textContent = data.quality_threshold || 0.6;
    document.getElementById('setting-rate-limit').value = data.rate_limit_seconds || 3;
    document.getElementById('setting-vault-path').value = data.vault_path || '~/SigNal-Vault';
    document.getElementById('setting-mode').value = data.mode || 'safe';
    document.getElementById('setting-instagram-native-enabled').value = String(!!data.instagram_native_enabled);
    document.getElementById('setting-instagram-native-avd-name').value = data.instagram_native_avd_name || 'Pixel_8_API_34';
    document.getElementById('setting-instagram-native-appium-server-url').value =
      data.instagram_native_appium_server_url || 'http://127.0.0.1:4723';
  } catch (e) {
    console.warn('Settings load failed:', e);
  }
}

async function saveSettings() {
  const settings = {
    provider: document.getElementById('setting-provider').value,
    model: document.getElementById('setting-model').value,
    quality_threshold: parseFloat(document.getElementById('setting-threshold').value),
    rate_limit_seconds: parseInt(document.getElementById('setting-rate-limit').value),
    vault_path: document.getElementById('setting-vault-path').value,
    mode: document.getElementById('setting-mode').value,
    instagram_native_enabled: document.getElementById('setting-instagram-native-enabled').value === 'true',
    instagram_native_avd_name: document.getElementById('setting-instagram-native-avd-name').value,
    instagram_native_appium_server_url: document.getElementById('setting-instagram-native-appium-server-url').value,
  };

  try {
    await apiPost('/api/settings', settings);
    showToast('Settings saved', 'success');
    loadProviders(); // Refresh provider status
    loadInstagramNativeStatus();
  } catch (e) {
    showToast(`Failed to save: ${e.message}`, 'error');
  }
}


// ─── Helpers ─────────────────────────────────────────────

function appendLog(consoleEl, text, type = '') {
  const line = document.createElement('div');
  line.className = `log-line ${type ? 'log-' + type : ''}`;
  line.textContent = `${new Date().toLocaleTimeString()} │ ${text}`;
  consoleEl.appendChild(line);
  consoleEl.scrollTop = consoleEl.scrollHeight;
}

function showNotePreview(note, containerId) {
  const el = document.getElementById(containerId);
  el.innerHTML = `
    <h3>${escapeHtml(note.title)}</h3>
    <div style="display:flex; gap:8px; margin-bottom:12px; flex-wrap:wrap;">
      <span class="badge badge-purple">${note.category}</span>
      <span class="badge badge-cyan">Quality: ${Math.round(note.quality_score * 100)}%</span>
      <span class="badge badge-green">${note.setup_difficulty}</span>
    </div>
    ${previewSection('What It Is', note.what_it_is)}
    ${previewSection('Problem It Solves', note.problem_it_solves)}
    ${previewSection('Why It Matters', note.why_it_matters)}
    ${note.key_features?.length ? `
      <div class="preview-section">
        <h4>Key Features</h4>
        <ul>${note.key_features.map(f => `<li>${escapeHtml(f)}</li>`).join('')}</ul>
      </div>` : ''}
    ${note.source_url ? `
      <div class="preview-section">
        <h4>Source</h4>
        <p><a href="${escapeHtml(note.source_url)}" target="_blank">${escapeHtml(note.source_url)}</a></p>
      </div>` : ''}
    ${note.tags?.length ? `
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:8px;">
        ${note.tags.map(t => `<span class="badge badge-cyan">#${escapeHtml(t)}</span>`).join('')}
      </div>` : ''}
  `;
}

function previewSection(title, content) {
  if (!content) return '';
  return `<div class="preview-section"><h4>${title}</h4><p>${escapeHtml(content)}</p></div>`;
}

function escapeHtml(str) {
  if (!str) return '';
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}

function isInstagramUrl(url) {
  return /instagram\.com\/(reels?|p)\//i.test(url || '');
}

// Simple activity log (in-memory)
const activities = [];

function addActivity(text, icon = '📌') {
  activities.unshift({ text, icon, time: new Date() });
  if (activities.length > 20) activities.pop();
  renderActivities();
}

function renderActivities() {
  const feed = document.getElementById('activity-feed');
  if (!activities.length) return;
  feed.innerHTML = activities.slice(0, 8).map(a => `
    <div class="activity-item">
      <div class="activity-icon" style="background:var(--cyan-dim);">${a.icon}</div>
      <div class="activity-text">${escapeHtml(a.text)}</div>
      <div class="activity-time">${timeAgo(a.time)}</div>
    </div>`
  ).join('');
}

function timeAgo(date) {
  const seconds = Math.floor((new Date() - date) / 1000);
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
  return `${Math.floor(seconds / 86400)}d ago`;
}

// ─── Init ────────────────────────────────────────────────

loadDashboard();
loadProviders();

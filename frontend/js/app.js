/**
 * Audio Segmentation – Main Application
 */
const api = new APIClient();

// ── State ────────────────────────────────────────────────────────────
let currentView = 'upload';
let currentUser = null;
let lastUploadedFileId = null;
let mixerTracks = [];
let ws = null;

// ── Init ─────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  if (!api.getToken()) {
    window.location.href = '/login.html';
    return;
  }

  try {
    currentUser = await api.get('/api/v1/auth/me');
    document.getElementById('username-display').textContent = currentUser.username;
  } catch {
    window.location.href = '/login.html';
    return;
  }

  setupNavigation();
  setupUpload();
  setupGeneration();
  setupMixer();
  setupLibrary();
  setupSessions();
  setupWebSocket();
  refreshJobs();
});

// ── Navigation ───────────────────────────────────────────────────────
function setupNavigation() {
  document.querySelectorAll('.nav-item[data-view]').forEach(item => {
    item.addEventListener('click', () => switchView(item.dataset.view));
  });

  document.getElementById('logout-btn').addEventListener('click', () => {
    api.clearToken();
    window.location.href = '/login.html';
  });
}

function switchView(view) {
  currentView = view;

  // Update nav
  document.querySelectorAll('.nav-item[data-view]').forEach(el => {
    el.classList.toggle('active', el.dataset.view === view);
  });

  // Show/hide sections
  document.querySelectorAll('.main-content > section').forEach(s => {
    s.classList.toggle('hidden', s.id !== `view-${view}`);
  });

  // Refresh data when switching views
  if (view === 'library') refreshLibrary();
  if (view === 'jobs') refreshJobs();
  if (view === 'sessions') refreshSessions();
}

// ── Upload & Separation ──────────────────────────────────────────────
function setupUpload() {
  const zone = document.getElementById('upload-zone');
  const input = document.getElementById('file-input');

  zone.addEventListener('click', () => input.click());

  zone.addEventListener('dragover', (e) => {
    e.preventDefault();
    zone.classList.add('drag-over');
  });

  zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));

  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    if (e.dataTransfer.files.length) handleFileUpload(e.dataTransfer.files[0]);
  });

  input.addEventListener('change', () => {
    if (input.files.length) handleFileUpload(input.files[0]);
    input.value = '';
  });

  document.getElementById('start-separation-btn').addEventListener('click', startSeparation);
}

async function handleFileUpload(file) {
  toast('Uploading...', 'info');
  try {
    const result = await api.upload('/api/v1/upload/file', file);
    lastUploadedFileId = result.id;
    toast('File uploaded', 'success');

    // Show uploaded file card
    const card = document.getElementById('uploaded-file-card');
    card.classList.remove('hidden');
    document.getElementById('uploaded-file-info').innerHTML = `
      <div class="file-row">
        <span class="file-type-badge">${result.file_type}</span>
        <span class="file-name">${result.original_filename}</span>
        <span class="file-meta">${formatSize(result.file_size)}${result.duration_seconds ? ` &middot; ${result.duration_seconds.toFixed(1)}s` : ''}</span>
      </div>
    `;

    // Hide results
    document.getElementById('separation-results-card').classList.add('hidden');
  } catch (err) {
    toast(err.message, 'error');
  }
}

async function startSeparation() {
  if (!lastUploadedFileId) return;
  toast('Starting separation...', 'info');
  try {
    const job = await api.post('/api/v1/separation/start', { file_id: lastUploadedFileId });
    toast('Separation job queued', 'success');
    pollJob(job.id, displayStemResults);
  } catch (err) {
    toast(err.message, 'error');
  }
}

function displayStemResults(job) {
  if (!job.output_data?.stems) return;

  const card = document.getElementById('separation-results-card');
  card.classList.remove('hidden');

  const grid = document.getElementById('stems-grid');
  grid.innerHTML = job.output_data.stems.map(s => `
    <div class="stem-card">
      <div class="stem-name">${s.stem_name}</div>
      <audio controls src="${api.downloadUrl(s.file_id)}"></audio>
      <a class="btn btn-sm btn-secondary mt-16" href="${api.downloadUrl(s.file_id)}" download="${s.stem_name}.mp3">Download</a>
    </div>
  `).join('');
}

// ── Generation ───────────────────────────────────────────────────────
function setupGeneration() {
  // Tab switching
  document.querySelectorAll('[data-gen-tab]').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('[data-gen-tab]').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');

      document.getElementById('gen-tts-panel').classList.toggle('hidden', tab.dataset.genTab !== 'tts');
      document.getElementById('gen-stable-panel').classList.toggle('hidden', tab.dataset.genTab !== 'stable');
    });
  });

  document.getElementById('gen-tts-btn').addEventListener('click', async () => {
    const text = document.getElementById('tts-text').value.trim();
    if (!text) { toast('Enter some text', 'error'); return; }

    toast('Generating speech...', 'info');
    try {
      const job = await api.post('/api/v1/generation/tts', {
        text,
        voice_id: document.getElementById('tts-voice').value,
        speed: parseFloat(document.getElementById('tts-speed').value) || 1.0,
      });
      toast('TTS job queued', 'success');
      pollJob(job.id, (j) => {
        if (j.output_data?.file_id) {
          toast('Speech generated! Check Library.', 'success');
        }
      });
    } catch (err) { toast(err.message, 'error'); }
  });

  document.getElementById('gen-stable-btn').addEventListener('click', async () => {
    const prompt = document.getElementById('stable-prompt').value.trim();
    if (!prompt) { toast('Enter a prompt', 'error'); return; }

    toast('Generating audio...', 'info');
    try {
      const job = await api.post('/api/v1/generation/stable-audio', {
        prompt,
        seconds_total: parseInt(document.getElementById('stable-duration').value) || 10,
        steps: parseInt(document.getElementById('stable-steps').value) || 100,
      });
      toast('Audio generation job queued', 'success');
      pollJob(job.id, (j) => {
        if (j.output_data?.file_id) {
          toast('Audio generated! Check Library.', 'success');
        }
      });
    } catch (err) { toast(err.message, 'error'); }
  });
}

// ── Mixer ────────────────────────────────────────────────────────────
function setupMixer() {
  document.getElementById('add-track-btn').addEventListener('click', () => addMixerTrack());
  document.getElementById('start-mix-btn').addEventListener('click', startMix);
}

function addMixerTrack(fileId = null, fileName = null) {
  const id = Date.now();
  mixerTracks.push({ id, fileId, volume: 1.0 });
  renderMixerTracks();

  if (!fileId) openFilePicker((file) => {
    const track = mixerTracks.find(t => t.id === id);
    if (track) {
      track.fileId = file.id;
      track.fileName = file.original_filename;
      renderMixerTracks();
    }
  });
}

function renderMixerTracks() {
  const container = document.getElementById('mixer-tracks');
  container.innerHTML = mixerTracks.map((t, i) => `
    <div class="mixer-track" data-track-id="${t.id}">
      <span class="track-name">${t.fileName || '(Select file)'}</span>
      <input type="range" min="0" max="1.5" step="0.05" value="${t.volume}"
             onchange="updateTrackVolume(${t.id}, this.value)">
      <span class="volume-value">${(t.volume * 100).toFixed(0)}%</span>
      <button class="btn btn-sm btn-secondary" onclick="removeMixerTrack(${t.id})">X</button>
    </div>
  `).join('');
}

window.updateTrackVolume = (id, val) => {
  const track = mixerTracks.find(t => t.id === id);
  if (track) {
    track.volume = parseFloat(val);
    renderMixerTracks();
  }
};

window.removeMixerTrack = (id) => {
  mixerTracks = mixerTracks.filter(t => t.id !== id);
  renderMixerTracks();
};

async function startMix() {
  const validTracks = mixerTracks.filter(t => t.fileId);
  if (validTracks.length < 2) { toast('Add at least 2 tracks', 'error'); return; }

  toast('Starting mix...', 'info');
  try {
    const job = await api.post('/api/v1/mixing/start', {
      files: validTracks.map(t => ({ file_id: t.fileId, volume: t.volume })),
      output_duration: parseInt(document.getElementById('mix-duration').value) || 15,
    });
    toast('Mix job queued', 'success');
    pollJob(job.id, (j) => {
      if (j.output_data?.file_id) {
        toast('Mix complete! Check Library.', 'success');
      }
    });
  } catch (err) { toast(err.message, 'error'); }
}

// ── File Picker Modal ────────────────────────────────────────────────
let filePickerCallback = null;

function openFilePicker(onSelect) {
  filePickerCallback = onSelect;
  const modal = document.getElementById('file-picker-modal');
  modal.classList.remove('hidden');

  api.get('/api/v1/library/files?limit=100').then(files => {
    const list = document.getElementById('file-picker-list');
    list.innerHTML = files.map(f => `
      <div class="file-row" onclick="pickFile(${f.id}, '${f.original_filename.replace(/'/g, "\\'")}')">
        <span class="file-type-badge">${f.file_type}</span>
        <span class="file-name">${f.original_filename}</span>
        <span class="file-meta">${formatSize(f.file_size)}</span>
      </div>
    `).join('') || '<div class="empty-state">No files available</div>';
  });

  document.getElementById('file-picker-cancel').onclick = () => modal.classList.add('hidden');
}

window.pickFile = (id, name) => {
  document.getElementById('file-picker-modal').classList.add('hidden');
  if (filePickerCallback) filePickerCallback({ id, original_filename: name });
};

// ── File Library ─────────────────────────────────────────────────────
function setupLibrary() {
  document.getElementById('library-filter').addEventListener('change', refreshLibrary);
  document.getElementById('library-search').addEventListener('input', debounce(refreshLibrary, 300));
}

async function refreshLibrary() {
  const type = document.getElementById('library-filter').value;
  const search = document.getElementById('library-search').value.trim();

  let url = '/api/v1/library/files?limit=100';
  if (type) url += `&file_type=${type}`;
  if (search) url += `&search=${encodeURIComponent(search)}`;

  try {
    const files = await api.get(url);
    const list = document.getElementById('file-list');
    const empty = document.getElementById('library-empty');

    if (!files.length) {
      list.innerHTML = '';
      empty.classList.remove('hidden');
      return;
    }

    empty.classList.add('hidden');
    list.innerHTML = files.map(f => `
      <div class="file-row">
        <span class="file-type-badge">${f.file_type}</span>
        <span class="file-name">${f.original_filename}</span>
        <span class="file-meta">${formatSize(f.file_size)}${f.duration_seconds ? ` &middot; ${f.duration_seconds.toFixed(1)}s` : ''}</span>
        <audio controls src="${api.downloadUrl(f.id)}" style="height: 32px;"></audio>
        <button class="btn btn-sm btn-primary" onclick="separateFile(${f.id})">Separate</button>
        <a class="btn btn-sm btn-secondary" href="${api.downloadUrl(f.id)}" download="${f.original_filename}">DL</a>
        <button class="btn btn-sm btn-danger" onclick="deleteFile(${f.id})">Del</button>
      </div>
    `).join('');
  } catch (err) { toast(err.message, 'error'); }
}

window.separateFile = async (id) => {
  toast('Starting separation...', 'info');
  try {
    const job = await api.post('/api/v1/separation/start', { file_id: id });
    toast('Separation job queued', 'success');
    pollJob(job.id, displayStemResults);
  } catch (err) { toast(err.message, 'error'); }
};

window.deleteFile = async (id) => {
  if (!confirm('Delete this file?')) return;
  try {
    await api.delete(`/api/v1/library/files/${id}`);
    toast('File deleted', 'success');
    refreshLibrary();
  } catch (err) { toast(err.message, 'error'); }
};

// ── Job Queue ────────────────────────────────────────────────────────
async function refreshJobs() {
  try {
    const jobs = await api.get('/api/v1/jobs/list?limit=50');
    const list = document.getElementById('job-list');
    const empty = document.getElementById('jobs-empty');

    if (!jobs.length) {
      list.innerHTML = '';
      empty.classList.remove('hidden');
      return;
    }

    empty.classList.add('hidden');
    list.innerHTML = jobs.map(j => `
      <div class="job-item" data-job-id="${j.id}">
        <span class="job-type ${j.job_type}">${j.job_type}</span>
        <div class="job-info">
          <div class="job-name">Job #${j.id}</div>
          <div class="job-status">${j.status}${j.error_message ? ' – ' + j.error_message : ''}</div>
        </div>
        <div class="progress-bar">
          <div class="fill ${j.status}" style="width: ${j.progress_percent}%"></div>
        </div>
        <span class="text-dim text-sm">${j.progress_percent}%</span>
        ${j.status === 'pending' || j.status === 'processing' ?
          `<button class="btn btn-sm btn-danger" onclick="cancelJob(${j.id})">Cancel</button>` : ''}
      </div>
    `).join('');
  } catch (err) { toast(err.message, 'error'); }
}

window.cancelJob = async (id) => {
  try {
    await api.post(`/api/v1/jobs/${id}/cancel`);
    toast('Job cancelled', 'success');
    refreshJobs();
  } catch (err) { toast(err.message, 'error'); }
};

// ── Sessions ─────────────────────────────────────────────────────────
function setupSessions() {
  document.getElementById('new-session-btn').addEventListener('click', () => {
    document.getElementById('session-modal').classList.remove('hidden');
  });
  document.getElementById('session-modal-cancel').addEventListener('click', () => {
    document.getElementById('session-modal').classList.add('hidden');
  });
  document.getElementById('session-modal-save').addEventListener('click', async () => {
    const name = document.getElementById('session-name').value.trim();
    if (!name) { toast('Enter a name', 'error'); return; }
    try {
      await api.post('/api/v1/sessions/create', {
        name,
        description: document.getElementById('session-desc').value.trim() || null,
      });
      document.getElementById('session-modal').classList.add('hidden');
      document.getElementById('session-name').value = '';
      document.getElementById('session-desc').value = '';
      toast('Session created', 'success');
      refreshSessions();
    } catch (err) { toast(err.message, 'error'); }
  });
}

async function refreshSessions() {
  try {
    const sessions = await api.get('/api/v1/sessions/list');
    const list = document.getElementById('session-list');
    const empty = document.getElementById('sessions-empty');

    if (!sessions.length) {
      list.innerHTML = '';
      empty.classList.remove('hidden');
      return;
    }

    empty.classList.add('hidden');
    list.innerHTML = sessions.map(s => `
      <div class="file-row">
        <span class="file-name">${s.name}</span>
        <span class="file-meta">${s.description || ''}</span>
        <span class="text-dim text-sm">${new Date(s.created_at).toLocaleDateString()}</span>
        <button class="btn btn-sm btn-danger" onclick="deleteSession(${s.id})">Del</button>
      </div>
    `).join('');
  } catch (err) { toast(err.message, 'error'); }
}

window.deleteSession = async (id) => {
  if (!confirm('Delete this session?')) return;
  try {
    await api.delete(`/api/v1/sessions/${id}`);
    toast('Session deleted', 'success');
    refreshSessions();
  } catch (err) { toast(err.message, 'error'); }
};

// ── WebSocket ────────────────────────────────────────────────────────
function setupWebSocket() {
  const protocol = location.protocol === 'https:' ? 'wss' : 'ws';
  const host = location.host;
  const token = api.getToken();
  if (!token) return;

  ws = new WebSocket(`${protocol}://${host}/ws/jobs?token=${token}`);

  ws.onmessage = (event) => {
    const data = JSON.parse(event.data);
    if (data.type === 'job_update') {
      updateJobInUI(data);
      if (data.status === 'completed') {
        toast(`Job #${data.job_id} completed!`, 'success');
        refreshJobs();
        if (currentView === 'library') refreshLibrary();
      } else if (data.status === 'failed') {
        toast(`Job #${data.job_id} failed`, 'error');
        refreshJobs();
      }
    }
  };

  ws.onclose = () => {
    setTimeout(setupWebSocket, 5000);
  };
}

function updateJobInUI(data) {
  const el = document.querySelector(`[data-job-id="${data.job_id}"]`);
  if (!el) return;
  const fill = el.querySelector('.fill');
  if (fill) {
    fill.style.width = `${data.progress_percent}%`;
    fill.className = `fill ${data.status}`;
  }
  const statusEl = el.querySelector('.job-status');
  if (statusEl) statusEl.textContent = data.status;
}

// ── Job Polling (fallback for no-WebSocket) ──────────────────────────
function pollJob(jobId, onComplete, interval = 3000) {
  const timer = setInterval(async () => {
    try {
      const job = await api.get(`/api/v1/jobs/${jobId}`);
      updateJobInUI({
        job_id: jobId,
        status: job.status,
        progress_percent: job.progress_percent,
      });

      if (job.status === 'completed') {
        clearInterval(timer);
        onComplete(job);
        refreshJobs();
      } else if (job.status === 'failed') {
        clearInterval(timer);
        toast(`Job #${jobId} failed: ${job.error_message || 'Unknown error'}`, 'error');
        refreshJobs();
      }
    } catch {
      clearInterval(timer);
    }
  }, interval);
}

// ── Toast Notifications ──────────────────────────────────────────────
function toast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);

  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity 0.3s';
    setTimeout(() => el.remove(), 300);
  }, 4000);
}

// ── Helpers ──────────────────────────────────────────────────────────
function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / (1024 * 1024)).toFixed(1) + ' MB';
}

function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

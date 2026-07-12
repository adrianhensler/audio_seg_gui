/**
 * Audio Segmentation – Main Application
 */
const api = new APIClient();

// ── State ────────────────────────────────────────────────────────────
let currentView = 'upload';
let currentUser = null;
let lastUploadedFileId = null;
let lastUploadedImageFileId = null;
let lastImageClickX = null;
let lastImageClickY = null;
let mixerTracks = [];
let ws = null;
let samAudioAvailable = false;

// ── Status Message Map ───────────────────────────────────────────────
const JOB_STATUS_MESSAGES = {
  separation: {
    demucs: {
      0: 'Queued...', 10: 'Starting separation...', 20: 'Uploading audio...',
      30: 'Running Demucs model...', 70: 'Downloading separated stems...', 100: 'Separation complete!',
    },
    sam_audio: {
      0: 'Queued...', 10: 'Starting SAM Audio separation...', 20: 'Encoding audio...',
      30: 'Waiting for SAM Audio model (cold start may take a few minutes)...',
      70: 'Saving separated audio...', 100: 'Separation complete!',
    },
  },
  tts: {
    _default: {
      0: 'Queued...', 10: 'Starting speech generation...', 30: 'Generating speech...',
      70: 'Downloading generated audio...', 100: 'Speech generated!',
    },
  },
  stable_audio: {
    _default: {
      0: 'Queued...', 10: 'Starting audio generation...', 30: 'Generating audio...',
      70: 'Downloading generated audio...', 100: 'Audio generated!',
    },
  },
  mixing: {
    _default: {
      0: 'Queued...', 10: 'Starting mix...', 30: 'Resolving audio files...',
      80: 'Mixing audio tracks...', 100: 'Mix complete!',
    },
  },
  transcription: {
    _default: {
      0: 'Queued...', 10: 'Starting transcription...', 20: 'Uploading audio...',
      40: 'Running Whisper model...', 80: 'Processing results...', 100: 'Transcription complete!',
    },
  },
  image_editing: {
    bg_removal: {
      0: 'Queued...', 10: 'Starting...', 30: 'Uploading image...',
      50: 'Removing background...', 70: 'Saving result...', 100: 'Done!',
    },
    upscale: {
      0: 'Queued...', 10: 'Starting...', 30: 'Uploading image...',
      50: 'Upscaling...', 70: 'Saving result...', 100: 'Done!',
    },
    colorize: {
      0: 'Queued...', 10: 'Starting...', 30: 'Uploading image...',
      50: 'Colorizing...', 70: 'Saving result...', 100: 'Done!',
    },
    face_restore: {
      0: 'Queued...', 10: 'Starting...', 30: 'Uploading image...',
      50: 'Restoring faces...', 70: 'Saving result...', 100: 'Done!',
    },
    person_removal: {
      0: 'Queued...', 10: 'Starting...', 25: 'Uploading image...',
      40: 'Segmenting...', 65: 'Inpainting removed areas...', 85: 'Saving result...', 100: 'Done!',
    },
  },
};

function getStatusMessage(jobType, engine, progressPercent, status) {
  if (status === 'failed') return 'Failed';
  if (status === 'pending') return 'Queued...';
  const typeMap = JOB_STATUS_MESSAGES[jobType];
  if (!typeMap) return `${progressPercent}%`;
  const engineMap = typeMap[engine] || typeMap._default;
  if (!engineMap) return `${progressPercent}%`;
  const milestones = Object.keys(engineMap).map(Number).sort((a, b) => a - b);
  let msg = engineMap[milestones[0]];
  for (const m of milestones) {
    if (m <= progressPercent) msg = engineMap[m];
    else break;
  }
  return msg;
}

function setButtonLoading(btn, loading) {
  if (!btn) return;
  if (loading) {
    btn.dataset.originalText = btn.textContent;
    btn.classList.add('loading');
    btn.disabled = true;
  } else {
    btn.classList.remove('loading');
    btn.disabled = false;
    if (btn.dataset.originalText) btn.textContent = btn.dataset.originalText;
  }
}

function createInlineProgress(containerId, jobId, jobType, engine) {
  const container = document.getElementById(containerId);
  if (!container) return null;
  const existing = container.querySelector('.job-progress-inline');
  if (existing) existing.remove();
  const el = document.createElement('div');
  el.className = 'job-progress-inline';
  el.id = `inline-progress-${jobId}`;
  el.dataset.jobType = jobType;
  el.dataset.engine = engine || '_default';
  el.innerHTML = `
    <div class="progress-bar"><div class="fill" style="width: 0%"></div></div>
    <span class="progress-message">Queued...</span>
    <span class="progress-percent">0%</span>
  `;
  container.appendChild(el);
  return el;
}

function updateInlineProgress(jobId, progressPercent, jobType, engine, status) {
  const el = document.getElementById(`inline-progress-${jobId}`);
  if (!el) return;
  const fill = el.querySelector('.fill');
  const pctEl = el.querySelector('.progress-percent');
  const msgEl = el.querySelector('.progress-message');
  const resolvedEngine = engine || el.dataset.engine || '_default';
  const resolvedType = jobType || el.dataset.jobType;
  if (fill) {
    fill.style.width = `${progressPercent}%`;
    fill.className = `fill ${status}`;
  }
  if (pctEl) pctEl.textContent = `${progressPercent}%`;
  if (msgEl) msgEl.textContent = getStatusMessage(resolvedType, resolvedEngine, progressPercent, status);
  // Cold start pulsing for SAM Audio waiting on model
  if (resolvedEngine === 'sam_audio' && progressPercent >= 30 && progressPercent < 70 && status === 'processing') {
    el.classList.add('cold-start');
  } else {
    el.classList.remove('cold-start');
  }
  if (status === 'completed' || status === 'failed') {
    setTimeout(() => el.remove(), 3000);
  }
}

// ── Init ─────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  // SSO redemption is in flight — the head script will reload on success
  // or redirect on failure. Do nothing here to avoid a premature redirect.
  if (window.__ssoRedemptionPending) return;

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
  setupSeparationOptions();
  setupGeneration();
  setupMixer();
  setupLibrary();
  setupSessions();
  setupSepModal();
  setupImageEdit();
  setupWebSocket();
  refreshJobs();
  loadSeparationConfig();
});

// ── Separation Config (check if SAM Audio is available) ──────────────
async function loadSeparationConfig() {
  try {
    const config = await api.get('/api/v1/separation/config');
    samAudioAvailable = config.engines.includes('sam_audio');
    if (samAudioAvailable) {
      document.getElementById('sam-audio-radio').classList.remove('hidden');
      document.getElementById('sep-modal-sam-radio').classList.remove('hidden');
    }
  } catch {
    // SAM Audio stays hidden if config endpoint fails
  }
}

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

// ── Separation Options (engine/mode switching) ───────────────────────
function setupSeparationOptions() {
  // Engine radio toggle
  document.querySelectorAll('input[name="sep-engine"]').forEach(radio => {
    radio.addEventListener('change', () => {
      const isSam = radio.value === 'sam_audio';
      document.getElementById('sam-audio-options').classList.toggle('hidden', !isSam);
    });
  });

  // SAM Audio mode tabs
  document.querySelectorAll('#sam-mode-tabs .tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#sam-mode-tabs .tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      const mode = tab.dataset.samMode;
      document.getElementById('sam-text-group').classList.toggle('hidden', mode !== 'text');
      document.getElementById('sam-span-group').classList.toggle('hidden', mode !== 'span');
    });
  });
}

function getSelectedSepParams(prefix = '') {
  // prefix is '' for upload view, 'sep-modal-' for library modal
  const engineRadio = document.querySelector(`input[name="${prefix ? 'sep-modal-engine' : 'sep-engine'}"]:checked`);
  const engine = engineRadio ? engineRadio.value : 'demucs';

  const params = { engine };

  if (engine === 'sam_audio') {
    const modeTabSelector = prefix ? '#sep-modal-mode-tabs .tab.active' : '#sam-mode-tabs .tab.active';
    const activeTab = document.querySelector(modeTabSelector);
    const mode = activeTab ? (activeTab.dataset.samMode || activeTab.dataset.sepModalMode || 'stems') : 'stems';
    params.mode = mode;

    if (mode === 'text') {
      params.text_prompt = document.getElementById(prefix ? 'sep-modal-text-prompt' : 'sam-text-prompt').value.trim();
    } else if (mode === 'span') {
      params.span_start = parseFloat(document.getElementById(prefix ? 'sep-modal-span-start' : 'sam-span-start').value) || 0;
      params.span_end = parseFloat(document.getElementById(prefix ? 'sep-modal-span-end' : 'sam-span-end').value) || 5;
    }
  }

  return params;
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

  const sepParams = getSelectedSepParams();

  // Validate text mode
  if (sepParams.engine === 'sam_audio' && sepParams.mode === 'text' && !sepParams.text_prompt) {
    toast('Enter a text prompt describing what to extract', 'error');
    return;
  }

  const btn = document.getElementById('start-separation-btn');
  setButtonLoading(btn, true);
  try {
    const body = { file_id: lastUploadedFileId, ...sepParams };
    const job = await api.post('/api/v1/separation/start', body);
    toast('Separation job queued', 'success');
    createInlineProgress('uploaded-file-card', job.id, 'separation', sepParams.engine);
    pollJob(job.id, (j) => {
      setButtonLoading(btn, false);
      displayStemResults(j);
    }, {
      onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'separation', sepParams.engine, j.status),
      onError: () => setButtonLoading(btn, false),
    });
  } catch (err) {
    setButtonLoading(btn, false);
    toast(err.message, 'error');
  }
}

function displayStemResults(job) {
  if (!job.output_data?.stems) return;

  const card = document.getElementById('separation-results-card');
  card.classList.remove('hidden');

  const mode = job.output_data.mode;
  const grid = document.getElementById('stems-grid');

  grid.innerHTML = job.output_data.stems.map(s => {
    const displayName = s.label || s.stem_name;
    const ext = (mode === 'text' || mode === 'span') ? 'wav' : 'mp3';
    return `
      <div class="stem-card">
        <div class="stem-name">${displayName}</div>
        <audio controls src="${api.downloadUrl(s.file_id)}"></audio>
        <a class="btn btn-sm btn-secondary mt-16" href="${api.downloadUrl(s.file_id)}" download="${displayName}.${ext}">Download</a>
      </div>
    `;
  }).join('');
}

// ── Separation Modal (for library "Separate" button) ─────────────────
function setupSepModal() {
  // Engine radio toggle
  document.querySelectorAll('input[name="sep-modal-engine"]').forEach(radio => {
    radio.addEventListener('change', () => {
      const isSam = radio.value === 'sam_audio';
      document.getElementById('sep-modal-sam-options').classList.toggle('hidden', !isSam);
    });
  });

  // Mode tabs
  document.querySelectorAll('#sep-modal-mode-tabs .tab').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('#sep-modal-mode-tabs .tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      const mode = tab.dataset.sepModalMode;
      document.getElementById('sep-modal-text-group').classList.toggle('hidden', mode !== 'text');
      document.getElementById('sep-modal-span-group').classList.toggle('hidden', mode !== 'span');
    });
  });

  document.getElementById('sep-modal-cancel').addEventListener('click', () => {
    document.getElementById('sep-modal').classList.add('hidden');
  });

  document.getElementById('sep-modal-start').addEventListener('click', async () => {
    const fileId = parseInt(document.getElementById('sep-modal-file-id').value);
    if (!fileId) return;

    const sepParams = getSelectedSepParams('sep-modal-');

    if (sepParams.engine === 'sam_audio' && sepParams.mode === 'text' && !sepParams.text_prompt) {
      toast('Enter a text prompt describing what to extract', 'error');
      return;
    }

    const btn = document.getElementById('sep-modal-start');
    setButtonLoading(btn, true);
    document.getElementById('sep-modal').classList.add('hidden');
    try {
      const body = { file_id: fileId, ...sepParams };
      const job = await api.post('/api/v1/separation/start', body);
      toast('Separation job queued', 'success');
      setButtonLoading(btn, false);
      createInlineProgress('view-library', job.id, 'separation', sepParams.engine);
      pollJob(job.id, (j) => {
        displayStemResults(j);
        refreshLibrary();
      }, {
        onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'separation', sepParams.engine, j.status),
      });
    } catch (err) {
      setButtonLoading(btn, false);
      toast(err.message, 'error');
    }
  });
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

    const btn = document.getElementById('gen-tts-btn');
    setButtonLoading(btn, true);
    try {
      const job = await api.post('/api/v1/generation/tts', {
        text,
        voice_id: document.getElementById('tts-voice').value,
        speed: parseFloat(document.getElementById('tts-speed').value) || 1.0,
      });
      toast('TTS job queued', 'success');
      createInlineProgress('gen-tts-panel', job.id, 'tts', null);
      pollJob(job.id, (j) => {
        setButtonLoading(btn, false);
        if (j.output_data?.file_id) {
          toast('Speech generated!', 'success');
          refreshLibrary();
        }
      }, {
        onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'tts', null, j.status),
        onError: () => setButtonLoading(btn, false),
      });
    } catch (err) {
      setButtonLoading(btn, false);
      toast(err.message, 'error');
    }
  });

  document.getElementById('gen-stable-btn').addEventListener('click', async () => {
    const prompt = document.getElementById('stable-prompt').value.trim();
    if (!prompt) { toast('Enter a prompt', 'error'); return; }

    const btn = document.getElementById('gen-stable-btn');
    setButtonLoading(btn, true);
    try {
      const job = await api.post('/api/v1/generation/stable-audio', {
        prompt,
        seconds_total: parseInt(document.getElementById('stable-duration').value) || 10,
        steps: parseInt(document.getElementById('stable-steps').value) || 100,
      });
      toast('Audio generation job queued', 'success');
      createInlineProgress('gen-stable-panel', job.id, 'stable_audio', null);
      pollJob(job.id, (j) => {
        setButtonLoading(btn, false);
        if (j.output_data?.file_id) {
          toast('Audio generated!', 'success');
          refreshLibrary();
        }
      }, {
        onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'stable_audio', null, j.status),
        onError: () => setButtonLoading(btn, false),
      });
    } catch (err) {
      setButtonLoading(btn, false);
      toast(err.message, 'error');
    }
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

  const btn = document.getElementById('start-mix-btn');
  setButtonLoading(btn, true);
  try {
    const job = await api.post('/api/v1/mixing/start', {
      files: validTracks.map(t => ({ file_id: t.fileId, volume: t.volume })),
      output_duration: parseInt(document.getElementById('mix-duration').value) || 15,
    });
    toast('Mix job queued', 'success');
    createInlineProgress('view-mix', job.id, 'mixing', null);
    pollJob(job.id, (j) => {
      setButtonLoading(btn, false);
      if (j.output_data?.file_id) {
        toast('Mix complete! Check Library.', 'success');
        refreshLibrary();
      }
    }, {
      onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'mixing', null, j.status),
      onError: () => setButtonLoading(btn, false),
    });
  } catch (err) {
    setButtonLoading(btn, false);
    toast(err.message, 'error');
  }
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
        <button class="btn btn-sm btn-secondary" onclick="transcribeFile(${f.id})">STT</button>
        <a class="btn btn-sm btn-secondary" href="${api.downloadUrl(f.id)}" download="${f.original_filename}">DL</a>
        <button class="btn btn-sm btn-danger" onclick="deleteFile(${f.id})">Del</button>
      </div>
    `).join('');
  } catch (err) { toast(err.message, 'error'); }
}

window.separateFile = (id) => {
  // Open the separation modal so user can choose engine/mode
  document.getElementById('sep-modal-file-id').value = id;

  // Reset modal state
  document.querySelector('input[name="sep-modal-engine"][value="demucs"]').checked = true;
  document.getElementById('sep-modal-sam-options').classList.add('hidden');
  document.querySelectorAll('#sep-modal-mode-tabs .tab').forEach((t, i) => t.classList.toggle('active', i === 0));
  document.getElementById('sep-modal-text-group').classList.add('hidden');
  document.getElementById('sep-modal-span-group').classList.add('hidden');

  document.getElementById('sep-modal').classList.remove('hidden');
};

window.transcribeFile = async (id) => {
  toast('Starting transcription...', 'info');
  try {
    const job = await api.post('/api/v1/transcription/start', { file_id: id });
    toast('Transcription job queued', 'success');
    createInlineProgress('view-library', job.id, 'transcription', null);
    pollJob(job.id, (j) => {
      if (j.output_data?.transcription) {
        showTranscription(j.output_data);
      }
    }, {
      onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'transcription', null, j.status),
    });
  } catch (err) { toast(err.message, 'error'); }
};

function showTranscription(data) {
  const modal = document.getElementById('transcription-modal');
  const text = document.getElementById('transcription-text');
  const lang = document.getElementById('transcription-lang');

  text.textContent = data.transcription || '(No transcription returned)';
  lang.textContent = data.detected_language ? `Detected language: ${data.detected_language}` : '';
  modal.classList.remove('hidden');
}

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
    list.innerHTML = jobs.map(j => {
      const engineLabel = j.input_data?.engine === 'sam_audio' ? ' (SAM Audio)' : '';
      return `
        <div class="job-item" data-job-id="${j.id}">
          <span class="job-type ${j.job_type}">${j.job_type}${engineLabel}</span>
          <div class="job-info">
            <div class="job-name">Job #${j.id}</div>
            <div class="job-status">${j.status}${j.error_message ? ' – ' + j.error_message : ''}</div>
          </div>
          <div class="progress-bar">
            <div class="fill ${j.status}" style="width: ${j.progress_percent}%"></div>
          </div>
          <span class="text-dim text-sm">${getStatusMessage(j.job_type, j.input_data?.engine, j.progress_percent, j.status)}</span>
          ${j.status === 'pending' || j.status === 'processing' ?
            `<button class="btn btn-sm btn-danger" onclick="cancelJob(${j.id})">Cancel</button>` : ''}
          ${j.status === 'completed' && j.output_data?.transcription ?
            `<button class="btn btn-sm btn-secondary" onclick="viewTranscription(${j.id})">View</button>` : ''}
        </div>
      `;
    }).join('');
  } catch (err) { toast(err.message, 'error'); }
}

window.viewTranscription = async (id) => {
  try {
    const job = await api.get(`/api/v1/jobs/${id}`);
    if (job.output_data?.transcription) {
      showTranscription(job.output_data);
    }
  } catch (err) { toast(err.message, 'error'); }
};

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
      updateInlineProgress(data.job_id, data.progress_percent, data.job_type, null, data.status);
      if (data.status === 'completed') {
        toast(`Job #${data.job_id} completed!`, 'success');
        refreshJobs();
        refreshLibrary();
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
function pollJob(jobId, onComplete, options = {}) {
  if (typeof options === 'number') options = { interval: options };
  const { interval = 3000, onProgress = null, onError = null } = options;
  const timer = setInterval(async () => {
    try {
      const job = await api.get(`/api/v1/jobs/${jobId}`);
      updateJobInUI({
        job_id: jobId,
        status: job.status,
        progress_percent: job.progress_percent,
      });
      if (onProgress) onProgress(job);

      if (job.status === 'completed') {
        clearInterval(timer);
        onComplete(job);
        refreshJobs();
      } else if (job.status === 'failed') {
        clearInterval(timer);
        if (onError) onError(job);
        toast(`Job #${jobId} failed: ${job.error_message || 'Unknown error'}`, 'error');
        refreshJobs();
      }
    } catch {
      clearInterval(timer);
      if (onError) onError();
    }
  }, interval);
}

// ── Image Editor ─────────────────────────────────────────────────────
function setupImageEdit() {
  const zone = document.getElementById('img-upload-zone');
  const input = document.getElementById('img-file-input');

  zone.addEventListener('click', () => input.click());
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('drag-over'); });
  zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
  zone.addEventListener('drop', (e) => {
    e.preventDefault();
    zone.classList.remove('drag-over');
    if (e.dataTransfer.files.length) handleImageUpload(e.dataTransfer.files[0]);
  });
  input.addEventListener('change', () => {
    if (input.files.length) handleImageUpload(input.files[0]);
    input.value = '';
  });

  // Tab switching
  document.querySelectorAll('[data-img-tab]').forEach(tab => {
    tab.addEventListener('click', () => {
      document.querySelectorAll('[data-img-tab]').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      document.querySelectorAll('.img-tab-panel').forEach(p => p.classList.add('hidden'));
      document.getElementById(`img-panel-${tab.dataset.imgTab}`).classList.remove('hidden');
    });
  });

  // Colorize range live value
  const factorRange = document.getElementById('colorize-factor');
  factorRange.addEventListener('input', () => {
    document.getElementById('colorize-factor-val').textContent = factorRange.value;
  });

  // Person removal mode switching
  document.querySelectorAll('input[name="person-mode"]').forEach(radio => {
    radio.addEventListener('change', () => {
      const mode = radio.value;
      document.getElementById('person-click-ui').classList.toggle('hidden', mode !== 'click');
      document.getElementById('person-text-ui').classList.toggle('hidden', mode !== 'text');
    });
  });

  // Click-to-select for person removal
  document.getElementById('image-click-target').addEventListener('click', (e) => {
    const img = document.getElementById('image-click-preview');
    const rect = img.getBoundingClientRect();
    lastImageClickX = (e.clientX - rect.left) / rect.width;
    lastImageClickY = (e.clientY - rect.top) / rect.height;
    const marker = document.getElementById('click-marker');
    marker.style.left = `${lastImageClickX * 100}%`;
    marker.style.top = `${lastImageClickY * 100}%`;
    marker.classList.remove('hidden');
    document.getElementById('click-coords-display').textContent =
      `Selected at (${(lastImageClickX * 100).toFixed(1)}%, ${(lastImageClickY * 100).toFixed(1)}%)`;
  });

  // Operation buttons
  document.getElementById('btn-bg-removal').addEventListener('click', () => startImageOp('bg-removal'));
  document.getElementById('btn-upscale').addEventListener('click', () => startImageOp('upscale'));
  document.getElementById('btn-colorize').addEventListener('click', () => startImageOp('colorize'));
  document.getElementById('btn-face-restore').addEventListener('click', () => startImageOp('face-restore'));
  document.getElementById('btn-person-removal').addEventListener('click', () => startImageOp('person-removal'));
}

async function handleImageUpload(file) {
  toast('Uploading image...', 'info');
  try {
    const result = await api.upload('/api/v1/upload/image', file);
    lastUploadedImageFileId = result.id;
    toast('Image uploaded', 'success');

    // Show thumbnail
    document.getElementById('img-uploaded-card').classList.remove('hidden');
    document.getElementById('img-upload-thumb').src = api.downloadUrl(result.id);
    document.getElementById('img-upload-name').textContent = result.original_filename;
    document.getElementById('img-upload-size').textContent = formatSize(result.file_size);

    // Update click-preview image (for person removal click mode)
    document.getElementById('image-click-preview').src = api.downloadUrl(result.id);
    document.getElementById('click-marker').classList.add('hidden');
    lastImageClickX = null;
    lastImageClickY = null;

    // Show operations card
    document.getElementById('img-operations-card').classList.remove('hidden');

    // Hide previous results
    document.getElementById('img-results-card').classList.add('hidden');
  } catch (err) {
    toast(err.message, 'error');
  }
}

async function startImageOp(operation) {
  if (!lastUploadedImageFileId) {
    toast('Upload an image first', 'error');
    return;
  }

  let endpoint;
  let body = { file_id: lastUploadedImageFileId };

  if (operation === 'bg-removal') {
    endpoint = '/api/v1/image-editing/bg-removal/start';

  } else if (operation === 'upscale') {
    endpoint = '/api/v1/image-editing/upscale/start';
    body.scale = parseInt(document.getElementById('upscale-scale').value) || 2;
    body.face_enhance = document.getElementById('upscale-face-enhance').checked;

  } else if (operation === 'colorize') {
    endpoint = '/api/v1/image-editing/colorize/start';
    body.render_factor = parseInt(document.getElementById('colorize-factor').value) || 35;

  } else if (operation === 'face-restore') {
    endpoint = '/api/v1/image-editing/face-restore/start';
    body.scale = parseInt(document.getElementById('face-scale').value) || 2;

  } else if (operation === 'person-removal') {
    endpoint = '/api/v1/image-editing/person-removal/start';
    body.mode = document.querySelector('input[name="person-mode"]:checked')?.value || 'all';
    if (body.mode === 'click') {
      if (lastImageClickX === null) { toast('Click the person to keep first', 'error'); return; }
      body.click_x = lastImageClickX;
      body.click_y = lastImageClickY;
    } else if (body.mode === 'text') {
      body.subject_description = document.getElementById('person-text-prompt').value.trim();
      if (!body.subject_description) { toast('Describe the subject to keep', 'error'); return; }
    }
  }

  // Derive operation key for status messages (bg-removal → bg_removal)
  const opKey = operation.replace(/-/g, '_');
  const btnId = `btn-${operation}`;
  const btn = document.getElementById(btnId);
  setButtonLoading(btn, true);

  try {
    const job = await api.post(endpoint, body);
    toast('Job queued', 'success');
    createInlineProgress('img-operations-card', job.id, 'image_editing', opKey);
    pollJob(job.id, (j) => {
      setButtonLoading(btn, false);
      displayImageResult(j);
    }, {
      onProgress: (j) => updateInlineProgress(j.id, j.progress_percent, 'image_editing', opKey, j.status),
      onError: () => setButtonLoading(btn, false),
    });
  } catch (err) {
    setButtonLoading(btn, false);
    toast(err.message, 'error');
  }
}

function displayImageResult(job) {
  if (!job.output_data?.result_file_id) return;
  const { result_file_id, operation } = job.output_data;
  const opLabel = (operation || '').replace(/_/g, ' ');

  document.getElementById('img-results-card').classList.remove('hidden');
  document.getElementById('img-results-grid').innerHTML = `
    <div class="ba-panel">
      <div class="ba-label">Before</div>
      <img src="${api.downloadUrl(lastUploadedImageFileId)}" alt="Original">
    </div>
    <div class="ba-panel">
      <div class="ba-label">After &mdash; ${opLabel}</div>
      <img src="${api.downloadUrl(result_file_id)}" alt="Result">
      <a class="btn btn-sm btn-secondary" href="${api.downloadUrl(result_file_id)}" download>
        Download Result
      </a>
    </div>
  `;

  // Scroll results into view
  document.getElementById('img-results-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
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

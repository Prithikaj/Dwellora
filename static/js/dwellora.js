/**
 * dwellora — Global JavaScript
 * Production-grade shared utilities for all portals.
 */

/* =========================================================
   1. CSRF — global fetch() interceptor
   Automatically adds X-CSRFToken + Content-Type to every
   POST/PATCH/PUT/DELETE request so CSRF is never an issue.
   ========================================================= */
(function () {
  const _orig = window.fetch;
  window.fetch = function (url, options) {
    options = Object.assign({}, options || {});
    const method = (options.method || 'GET').toUpperCase();
    if (['POST', 'PATCH', 'PUT', 'DELETE'].includes(method)) {
      options.headers = Object.assign({}, options.headers || {});
      // Always send CSRF token
      const meta = document.querySelector('meta[name="csrf-token"]');
      if (meta) options.headers['X-CSRFToken'] = meta.getAttribute('content');
      // Auto-add Content-Type for JSON bodies
      if (options.body && typeof options.body === 'string' &&
          !options.headers['Content-Type'] && !options.headers['content-type']) {
        options.headers['Content-Type'] = 'application/json';
      }
    }
    return _orig(url, options);
  };
})();


/* =========================================================
   2. SOUND NOTIFICATIONS
   Web Audio API — no external dependency.
   ========================================================= */
window.DWSounds = (function () {
  function _play(freq1, freq2, duration) {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.frequency.setValueAtTime(freq1, ctx.currentTime);
      osc.frequency.setValueAtTime(freq2, ctx.currentTime + duration / 2000);
      gain.gain.setValueAtTime(0.3, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + duration / 1000);
      osc.start(ctx.currentTime);
      osc.stop(ctx.currentTime + duration / 1000);
    } catch (e) { /* audio not supported */ }
  }
  return {
    success:  () => _play(880, 1100, 300),
    error:    () => _play(300, 200, 400),
    notify:   () => _play(660, 880, 250),
    alert:    () => { _play(440, 440, 150); setTimeout(() => _play(440, 440, 150), 200); },
  };
})();


/* =========================================================
   3. TOAST NOTIFICATIONS
   Show non-blocking feedback messages.
   ========================================================= */
window.DWToast = (function () {
  function _ensureContainer() {
    let c = document.getElementById('dw-toast-container');
    if (!c) {
      c = document.createElement('div');
      c.id = 'dw-toast-container';
      c.style.cssText = `
        position: fixed; top: 1.25rem; right: 1.25rem; z-index: 10000;
        display: flex; flex-direction: column; gap: .5rem; min-width: 280px;
      `;
      document.body.appendChild(c);
    }
    return c;
  }

  function show(message, type = 'info', duration = 4000) {
    const icons = { success: 'bi-check-circle-fill', error: 'bi-exclamation-octagon-fill',
                    warning: 'bi-exclamation-triangle-fill', info: 'bi-info-circle-fill' };
    const colors = { success: '#16a34a', error: '#dc2626', warning: '#d97706', info: '#2563eb' };
    const container = _ensureContainer();

    const toast = document.createElement('div');
    toast.style.cssText = `
      background: #fff; border: 1px solid #e2e8f0; border-radius: .6rem;
      padding: .85rem 1rem; display: flex; align-items: flex-start; gap: .6rem;
      box-shadow: 0 8px 25px rgba(0,0,0,.12); animation: dw-toast-in .25s ease;
      border-left: 4px solid ${colors[type] || colors.info};
    `;
    toast.innerHTML = `
      <i class="bi ${icons[type] || icons.info}" style="color:${colors[type]};font-size:1rem;flex-shrink:0;margin-top:1px"></i>
      <span style="font-size:.85rem;color:#1e293b;line-height:1.4">${message}</span>
      <button onclick="this.parentElement.remove()" style="background:none;border:none;padding:0;margin-left:auto;color:#94a3b8;cursor:pointer;font-size:1rem;line-height:1">&times;</button>
    `;
    container.appendChild(toast);
    if (type === 'success') DWSounds.success();
    else if (type === 'error') DWSounds.error();
    else DWSounds.notify();
    setTimeout(() => { toast.style.opacity = '0'; toast.style.transition = 'opacity .3s'; setTimeout(() => toast.remove(), 300); }, duration);
  }

  return { show, success: m => show(m, 'success'), error: m => show(m, 'error'),
           warning: m => show(m, 'warning'), info: m => show(m, 'info') };
})();

// CSS for toast animation
(function () {
  if (!document.getElementById('dw-toast-css')) {
    const s = document.createElement('style');
    s.id = 'dw-toast-css';
    s.textContent = `
      @keyframes dw-toast-in { from { transform: translateX(100%); opacity: 0; } to { transform: none; opacity: 1; } }
    `;
    document.head.appendChild(s);
  }
})();


/* =========================================================
   4. ALLOCATION MODAL — reusable, searches unallocated employees
   Call: DWAllocModal.open(bedId, bedLabel, checkin, checkout, onSuccess)
   ========================================================= */
window.DWAllocModal = (function () {
  let _modal = null;
  let _onSuccess = null;

  function _build() {
    const div = document.createElement('div');
    div.innerHTML = `
    <div class="modal fade" id="dw-alloc-modal" tabindex="-1">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <div class="modal-header">
            <h5 class="modal-title fw-bold">
              <i class="bi bi-plus-circle-fill text-success me-2"></i>Create Allocation
            </h5>
            <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
          </div>
          <div class="modal-body">
            <div id="dw-am-error" class="alert alert-danger d-none small mb-3"></div>
            <div id="dw-am-success" class="alert alert-success d-none small mb-3"></div>
            <div class="alert alert-primary py-2 small mb-3" id="dw-am-bed-label"></div>
            <input type="hidden" id="dw-am-bed-id">

            <div class="mb-3 position-relative">
              <label class="form-label small fw-semibold required-star">Select Employee</label>
              <div class="text-muted" style="font-size:.74rem;margin-bottom:.4rem">
                Only employees without an active allocation are shown.
              </div>
              <input type="text" id="dw-am-emp-search" class="form-control form-control-sm"
                     placeholder="Search by name, code or department..." autocomplete="off">
              <div id="dw-am-emp-dd"
                   style="position:absolute;left:0;right:0;z-index:1060;background:#fff;border:1px solid #e2e8f0;
                          border-radius:.5rem;box-shadow:0 8px 20px rgba(0,0,0,.1);
                          max-height:200px;overflow-y:auto"
                   class="d-none mt-1"></div>
              <input type="hidden" id="dw-am-emp-id">
              <div id="dw-am-emp-chosen" class="mt-1 d-none">
                <span class="badge bg-success-subtle text-success border border-success-subtle px-2 py-1">
                  <i class="bi bi-check-circle me-1"></i><span id="dw-am-emp-name"></span>
                </span>
              </div>
            </div>

            <div class="row g-2">
              <div class="col-6">
                <label class="form-label small fw-semibold required-star">Check-in Date</label>
                <input type="date" id="dw-am-checkin" class="form-control form-control-sm">
              </div>
              <div class="col-6">
                <label class="form-label small fw-semibold">Check-out Date</label>
                <input type="date" id="dw-am-checkout" class="form-control form-control-sm">
              </div>
            </div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-outline-secondary btn-sm" data-bs-dismiss="modal">Cancel</button>
            <button type="button" class="btn btn-success btn-sm fw-semibold" id="dw-am-confirm">
              <i class="bi bi-check2-circle me-1"></i>Confirm Allocation
            </button>
          </div>
        </div>
      </div>
    </div>`;
    document.body.appendChild(div);

    let _empTimer;
    async function _loadEmployees(q) {
      const dd = document.getElementById('dw-am-emp-dd');
      const ci = document.getElementById('dw-am-checkin')?.value || '';
      const co = document.getElementById('dw-am-checkout')?.value || '';
      const qs = new URLSearchParams({ search: q, per_page: '10' });
      if (ci) qs.set('check_in', ci);
      if (co) qs.set('check_out', co);
      try {
        const r = await fetch(`/api/employees/unallocated?${qs}`);
        const data = await r.json();
        if (!r.ok) {
          dd.innerHTML = `<div class="p-3 text-danger small text-center">${DWUtil.esc(data.error || 'Failed to load employees')}</div>`;
          dd.classList.remove('d-none');
          return;
        }
        const emps = data.employees || [];
        if (!emps.length) {
          dd.innerHTML = `<div class="p-3 text-muted small text-center">
            <i class="bi bi-info-circle me-1"></i>No unallocated employees found${q ? ` for "${DWUtil.esc(q)}"` : ''}
          </div>`;
        } else {
          dd.innerHTML = emps.map(emp => {
            const lbl = `${emp.full_name} (${emp.employee_code})`;
            return `
            <div class="p-2 hover-bg dw-emp-opt" style="cursor:pointer;border-bottom:1px solid #f1f5f9"
                 data-emp-id="${emp.id}" data-emp-label="${DWUtil.esc(lbl).replace(/"/g, '&quot;')}">
              <div class="small fw-semibold">${DWUtil.esc(emp.full_name)}</div>
              <div style="font-size:.73rem;color:#64748b">
                ${DWUtil.esc(emp.employee_code)}${emp.department ? ' &bull; ' + DWUtil.esc(emp.department) : ''}
              </div>
            </div>`;
          }).join('');
          dd.querySelectorAll('.dw-emp-opt').forEach(opt => {
            opt.addEventListener('mousedown', ev => {
              ev.preventDefault();
              DWAllocModal._pick(opt.dataset.empId, opt.dataset.empLabel);
            });
          });
        }
        dd.classList.remove('d-none');
      } catch (err) {
        dd.innerHTML = `<div class="p-3 text-danger small text-center">Network error loading employees.</div>`;
        dd.classList.remove('d-none');
      }
    }

    const searchInput = document.getElementById('dw-am-emp-search');
    searchInput.addEventListener('focus', () => {
      if (!document.getElementById('dw-am-emp-id').value) {
        _loadEmployees(searchInput.value.trim());
      }
    });
    searchInput.addEventListener('input', e => {
      clearTimeout(_empTimer);
      const q = e.target.value.trim();
      document.getElementById('dw-am-emp-id').value = '';
      document.getElementById('dw-am-emp-chosen').classList.add('d-none');
      _empTimer = setTimeout(() => _loadEmployees(q), 220);
    });

    searchInput.addEventListener('blur', () => {
      setTimeout(() => document.getElementById('dw-am-emp-dd').classList.add('d-none'), 200);
    });
    ['dw-am-checkin', 'dw-am-checkout'].forEach(id => {
      document.getElementById(id)?.addEventListener('change', () => {
        if (!document.getElementById('dw-am-emp-id').value) {
          _loadEmployees(searchInput.value.trim());
        }
      });
    });

    document.getElementById('dw-am-confirm').addEventListener('click', async () => {
      const bedId = document.getElementById('dw-am-bed-id').value;
      const empId = document.getElementById('dw-am-emp-id').value;
      const ci    = document.getElementById('dw-am-checkin').value;
      const co    = document.getElementById('dw-am-checkout').value;
      const errBox = document.getElementById('dw-am-error');
      const sucBox = document.getElementById('dw-am-success');
      errBox.classList.add('d-none');
      sucBox.classList.add('d-none');

      if (!empId) {
        errBox.innerHTML = '<i class="bi bi-exclamation-triangle me-1"></i>Please search and select an employee.';
        errBox.classList.remove('d-none'); return;
      }
      if (!ci) {
        errBox.innerHTML = '<i class="bi bi-exclamation-triangle me-1"></i>Check-in date is required.';
        errBox.classList.remove('d-none'); return;
      }

      const btn = document.getElementById('dw-am-confirm');
      btn.disabled = true;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Allocating...';

      try {
        const r = await fetch('/api/allocations', {
          method: 'POST',
          body: JSON.stringify({
            employee_id: parseInt(empId),
            bed_id: parseInt(bedId),
            check_in_date: ci,
            check_out_date: co || null,
          }),
        });
        const data = await r.json();
        if (r.ok) {
          sucBox.innerHTML = `<i class="bi bi-check-circle-fill me-1"></i>Allocation <strong>#${data.id}</strong> created successfully!`;
          sucBox.classList.remove('d-none');
          DWSounds.success();
          DWToast.success(`Allocation #${data.id} created for ${document.getElementById('dw-am-emp-name').textContent}`);
          setTimeout(() => {
            bootstrap.Modal.getInstance(document.getElementById('dw-alloc-modal'))?.hide();
            if (typeof _onSuccess === 'function') _onSuccess(data);
            else window.location.href = '/allocations/' + data.id;
          }, 1000);
        } else {
          errBox.innerHTML = `<i class="bi bi-exclamation-octagon me-1"></i>${data.error || 'Failed to create allocation.'}`;
          errBox.classList.remove('d-none');
          DWSounds.error();
        }
      } catch (e) {
        errBox.innerHTML = '<i class="bi bi-wifi-off me-1"></i>Network error. Please try again.';
        errBox.classList.remove('d-none');
        DWSounds.error();
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="bi bi-check2-circle me-1"></i>Confirm Allocation';
      }
    });

    return document.getElementById('dw-alloc-modal');
  }

  return {
    open(bedId, bedLabel, checkin, checkout, onSuccess) {
      if (!document.getElementById('dw-alloc-modal')) _build();
      _onSuccess = onSuccess || null;
      document.getElementById('dw-am-bed-id').value = bedId;
      document.getElementById('dw-am-bed-label').textContent = bedLabel || `Bed ID: ${bedId}`;
      document.getElementById('dw-am-emp-search').value = '';
      document.getElementById('dw-am-emp-id').value = '';
      document.getElementById('dw-am-emp-chosen').classList.add('d-none');
      document.getElementById('dw-am-emp-dd').classList.add('d-none');
      document.getElementById('dw-am-error').classList.add('d-none');
      document.getElementById('dw-am-success').classList.add('d-none');
      document.getElementById('dw-am-checkin').value = checkin || new Date().toISOString().split('T')[0];
      document.getElementById('dw-am-checkout').value = checkout || '';
      bootstrap.Modal.getOrCreateInstance(document.getElementById('dw-alloc-modal')).show();
    },
    _pick(id, name) {
      document.getElementById('dw-am-emp-id').value = id;
      document.getElementById('dw-am-emp-search').value = name;
      document.getElementById('dw-am-emp-name').textContent = name;
      document.getElementById('dw-am-emp-chosen').classList.remove('d-none');
      document.getElementById('dw-am-emp-dd').classList.add('d-none');
    },
  };
})();


/* =========================================================
   5. REAL-TIME NOTIFICATION POLLING
   Polls /api/notifications/count every 30s.
   Plays a sound and shows a toast when new notifications arrive.
   ========================================================= */
(function () {
  let _lastCount = null;

  async function _poll() {
    try {
      const r = await fetch('/api/notifications/count');
      if (!r.ok) return;
      const data = await r.json();
      const current = data.unread || 0;

      if (_lastCount !== null && current > _lastCount) {
        const diff = current - _lastCount;
        DWSounds.alert();
        DWToast.info(`You have ${diff} new notification${diff > 1 ? 's' : ''}.`);
        // Update badge in sidebar
        document.querySelectorAll('.dw-notif-badge').forEach(el => {
          el.textContent = current;
          el.classList.toggle('d-none', current === 0);
        });
      }
      _lastCount = current;

      // Update all badge elements
      document.querySelectorAll('.dw-notif-badge').forEach(el => {
        el.textContent = current;
        el.classList.toggle('d-none', current === 0);
      });
    } catch (e) { /* silent fail */ }
  }

  // Start polling when page is fully loaded
  document.addEventListener('DOMContentLoaded', () => {
    // Only poll if the notifications API exists (logged-in pages)
    const el = document.querySelector('.dw-sidebar');
    if (!el) return;
    _poll();
    setInterval(_poll, 30000);
  });
})();


/* =========================================================
   6. AI AUTO-SUGGEST helper
   When a manager opens the assign/approve modal, automatically
   call the AI to suggest the best technician or bed.
   ========================================================= */
window.DWAISuggest = {
  async recommendTechnician(category, targetSelectId) {
    try {
      const r = await fetch(`/api/maintenance/recommend-technician?category=${encodeURIComponent(category)}`);
      const data = await r.json();
      if (data.technician && data.technician.id) {
        const sel = document.getElementById(targetSelectId);
        if (sel) {
          sel.value = data.technician.id;
          DWToast.info(`AI suggests: ${data.technician.full_name} (${data.technician.active_jobs} active jobs)`);
        }
        return data.technician;
      }
    } catch (e) { /* silent */ }
    return null;
  },

  async recommendBed(employeeId, checkin, checkout, targetContainer) {
    if (!employeeId || !checkin) return;
    try {
      const r = await fetch('/api/ai/recommend-bed', {
        method: 'POST',
        body: JSON.stringify({
          employee_id: parseInt(employeeId),
          check_in: checkin,
          check_out: checkout || null,
          top_n: 3,
        }),
      });
      if (!r.ok) return;
      const data = await r.json();
      const recs = data.recommendations || [];
      const container = targetContainer ? document.getElementById(targetContainer) : null;
      if (!recs.length || !container) return;

      const html = `
        <div class="mt-2 p-2 rounded" style="background:#eff6ff;border:1px solid #bfdbfe">
          <div class="small fw-semibold text-primary mb-1">
            <i class="bi bi-stars me-1"></i>AI Recommendations
          </div>
          ${recs.slice(0,3).map(rec => {
            const lbl = `Bed ${rec.bed_number}, Room ${rec.room_number}, ${rec.building_name}`;
            return `
            <div class="d-flex justify-content-between align-items-center py-1 border-bottom hover-bg dw-ai-rec"
                 style="cursor:pointer;font-size:.78rem"
                 data-bed-id="${rec.bed_id}"
                 data-label="${DWUtil.esc(lbl).replace(/"/g, '&quot;')}">
              <span>
                <strong>Bed ${DWUtil.esc(rec.bed_number)}</strong> — ${DWUtil.esc(rec.room_number)}, ${DWUtil.esc(rec.building_name)}
                <span class="badge bg-primary-subtle text-primary ms-1" style="font-size:.6rem">Score ${rec.score}</span>
              </span>
              <span class="text-muted">${DWUtil.esc(rec.monthly_rent)}/mo</span>
            </div>`;
          }).join('')}
        </div>`;
      container.innerHTML = html;
      container.querySelectorAll('.dw-ai-rec').forEach(row => {
        row.addEventListener('mousedown', ev => {
          ev.preventDefault();
          DWAISuggest._selectRec(parseInt(row.dataset.bedId, 10), row.dataset.label);
        });
      });
    } catch (e) { /* silent */ }
  },

  _selectRec(bedId, label) {
    // Used by approve modal
    if (window._approveSelectBed) window._approveSelectBed(bedId, label);
  },
};


/* =========================================================
   7. GENERAL UTILITIES
   ========================================================= */
window.DWUtil = {
  esc(s) {
    return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  },

  // Format date as "13 Dec 2026"
  fmtDate(iso) {
    if (!iso) return '—';
    return new Date(iso).toLocaleDateString('en-GB', {day:'numeric',month:'short',year:'numeric'});
  },

  // Show/hide loading state on a button
  btnLoad(btn, loading, originalHTML) {
    if (loading) {
      btn.disabled = true;
      btn._orig = btn.innerHTML;
      btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Please wait...';
    } else {
      btn.disabled = false;
      btn.innerHTML = originalHTML || btn._orig || 'Submit';
    }
  },
};

/* Global mobile sidebar toggles (always available even if extra_js is overridden) */
window.toggleManagerSidebar = function () {
  document.getElementById('managerSidebar')?.classList.toggle('dw-sidebar-open');
};
window.toggleResidentSidebar = function () {
  document.getElementById('residentSidebar')?.classList.toggle('dw-sidebar-open');
};
window.toggleSidebar = function () {
  document.getElementById('adminSidebar')?.classList.toggle('dw-sidebar-open');
};

/* =========================================================
   8. VOICE DICTATION HELPER (Web Speech API)
   Attaches push-to-talk / toggle dictation to any textarea.
   ========================================================= */
window.DWVoiceInput = (function () {
  function getCtor() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function attach(opts) {
    const btn = document.getElementById(opts.buttonId);
    const target = document.getElementById(opts.targetId);
    const statusEl = opts.statusId ? document.getElementById(opts.statusId) : null;
    const langEl = opts.langSelectId ? document.getElementById(opts.langSelectId) : null;
    if (!btn || !target) return null;

    const SpeechRec = getCtor();
    let recognition = null;
    let listening = false;
    let baseText = '';
    let finalText = '';

    const defaultLabel = btn.innerHTML;

    function setStatus(msg, isActive) {
      if (!statusEl) return;
      statusEl.textContent = msg || '';
      statusEl.classList.toggle('is-listening', Boolean(isActive));
      statusEl.classList.toggle('d-none', !msg);
    }

    function stop() {
      if (recognition && listening) {
        try { recognition.stop(); } catch (_) { /* ignore */ }
      }
      listening = false;
      btn.classList.remove('is-listening');
      btn.innerHTML = defaultLabel;
      btn.setAttribute('aria-pressed', 'false');
    }

    if (!SpeechRec) {
      btn.title = 'Voice dictation requires Chrome, Edge, or Safari';
      btn.addEventListener('click', () => {
        setStatus('Voice input is not supported in this browser. Please use Chrome, Edge, or Safari, or type your request.', false);
        if (window.DWToast) DWToast.warning('Voice dictation requires Chrome, Edge, or Safari.');
      });
      return { stop, isSupported: () => false };
    }

    btn.addEventListener('click', () => {
      if (listening) {
        stop();
        return;
      }

      recognition = new SpeechRec();
      recognition.lang = (langEl && langEl.value) ? langEl.value : (opts.lang || 'en-US');
      recognition.continuous = true;
      recognition.interimResults = true;

      baseText = target.value.trimEnd();
      finalText = '';
      listening = true;

      btn.classList.add('is-listening');
      btn.innerHTML = '<i class="bi bi-stop-circle-fill"></i><span>Stop Listening</span>';
      btn.setAttribute('aria-pressed', 'true');
      setStatus('Listening... speak clearly into your microphone.', true);
      if (window.DWSounds) DWSounds.notify();

      recognition.onresult = (event) => {
        let interim = '';
        finalText = '';
        for (let i = 0; i < event.results.length; i++) {
          const transcript = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            finalText += transcript + ' ';
          } else {
            interim += transcript;
          }
        }
        const combined = [baseText, (finalText + interim).trim()].filter(Boolean).join(baseText ? ' ' : '');
        target.value = combined;
        target.dispatchEvent(new Event('input', { bubbles: true }));
        if (interim) {
          setStatus(`Hearing: "${interim.trim()}"`, true);
        } else if (finalText) {
          setStatus('Voice captured — continue speaking or click Stop Listening.', true);
        }
      };

      recognition.onerror = (event) => {
        let msg = 'Voice input stopped.';
        if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
          msg = 'Microphone permission was denied. Please allow mic access in your browser.';
        } else if (event.error === 'audio-capture') {
          msg = 'No microphone detected. Check your audio input device.';
        } else if (event.error === 'no-speech') {
          msg = 'No speech detected. Click Voice Input and try again.';
        } else if (event.error === 'network') {
          msg = 'Speech service unavailable (network error).';
        }
        stop();
        setStatus(msg, false);
        if (window.DWToast && event.error !== 'aborted') DWToast.warning(msg);
      };

      recognition.onend = () => {
        const currentVal = (target.value || '').trim();
        const hadText = Boolean(finalText.trim()) || (Boolean(currentVal) && currentVal !== baseText.trim());
        stop();
        if (hadText) {
          setStatus('Voice transcript added. You can edit it before submitting.', false);
          if (typeof opts.onTranscriptEnd === 'function') {
            opts.onTranscriptEnd(target.value);
          }
        } else if (statusEl && statusEl.classList.contains('is-listening')) {
          setStatus('', false);
        }
      };

      try {
        recognition.start();
      } catch (err) {
        stop();
        setStatus('Could not start microphone. Please try again.', false);
      }
    });

    return { stop, isSupported: () => true };
  }

  function speak(text, onDone) {
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      if (typeof onDone === 'function') onDone();
    };
    try {
      if (!window.speechSynthesis || typeof window.SpeechSynthesisUtterance !== 'function') {
        done();
        return;
      }
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.rate = 1.04;
      utter.lang = 'en-US';
      const timer = setTimeout(done, 6500);
      utter.onend = () => { clearTimeout(timer); done(); };
      utter.onerror = () => { clearTimeout(timer); done(); };
      window.speechSynthesis.speak(utter);
    } catch (_) {
      done();
    }
  }

  function listenOnce(opts) {
    const SpeechRec = getCtor();
    if (!SpeechRec) {
      if (typeof opts.onError === 'function') opts.onError('unsupported');
      return { stop: () => {}, isSupported: () => false };
    }
    const langEl = opts.langSelectId ? document.getElementById(opts.langSelectId) : null;
    const rec = new SpeechRec();
    rec.lang = (langEl && langEl.value) ? langEl.value : (opts.lang || 'en-US');
    rec.continuous = false;
    rec.interimResults = false;
    let active = true;
    let gotResult = false;

    rec.onresult = (event) => {
      const t = event.results?.[0]?.[0]?.transcript || '';
      gotResult = true;
      active = false;
      if (typeof opts.onTranscript === 'function') opts.onTranscript(t);
    };
    rec.onerror = (event) => {
      active = false;
      if (typeof opts.onError === 'function') opts.onError(event.error || 'error');
    };
    rec.onend = () => {
      active = false;
      if (typeof opts.onEnd === 'function') opts.onEnd(gotResult);
    };

    try {
      rec.start();
    } catch (_) {
      active = false;
      if (typeof opts.onError === 'function') opts.onError('start-failed');
    }

    return {
      isSupported: () => true,
      stop() {
        if (!active) return;
        active = false;
        try { rec.stop(); } catch (_) { /* ignore */ }
      },
    };
  }

  function parsePriority(text) {
    const t = String(text || '').toLowerCase();
    if (/\b(urgent|emergency|critical|asap|immediately|right now|4|four)\b/.test(t)) return 'urgent';
    if (/\b(high|important|major|serious|severe|3|three)\b/.test(t)) return 'high';
    if (/\b(low|minor|small|not urgent|whenever|1|one)\b/.test(t)) return 'low';
    if (/\b(medium|normal|moderate|standard|regular|2|two)\b/.test(t)) return 'medium';
    return null;
  }

  return { attach, speak, listenOnce, parsePriority, isSupported: () => Boolean(getCtor()) };
})();


/* =========================================================
   9. GLOBAL ROLE-AWARE VOICE NAVIGATOR
   Available everywhere inside Admin, Manager, and Resident
   portals to jump directly to any allowed page by voice.
   ========================================================= */
window.DWVoiceNavigator = (function () {
  const ROUTES = {
    admin: [
      { label: 'Admin Dashboard', url: '/admin/dashboard', keys: ['admin dashboard', 'dashboard', 'home', 'overview'] },
      { label: 'Manager Dashboard', url: '/manager/dashboard', keys: ['manager dashboard', 'operations dashboard'] },
      { label: 'System Analytics', url: '/admin/analytics', keys: ['system analytics', 'analytics', 'charts', 'reports'] },
      { label: 'Occupancy Forecast', url: '/analytics/forecast', keys: ['occupancy forecast', 'forecast', 'projection', '3 month', 'hiring plan'] },
      { label: 'Users & Roles', url: '/admin/users', keys: ['users and roles', 'users', 'roles', 'accounts', 'user list'] },
      { label: 'Create User', url: '/admin/users/create', keys: ['create user', 'add user', 'new user', 'invite user'] },
      { label: 'Employees', url: '/employees', keys: ['employees', 'employee list', 'residents list', 'staff'] },
      { label: 'Bulk Import', url: '/admin/employees/import', keys: ['bulk import', 'excel', 'import residents', 'upload excel'] },
      { label: 'Buildings & Rooms', url: '/admin/buildings', keys: ['buildings and rooms', 'buildings', 'rooms', 'floors', 'property'] },
      { label: 'Space Explorer', url: '/explorer', keys: ['space explorer', 'explorer', 'floor explorer', 'bed map', 'occupancy map'] },
      { label: 'Find Beds', url: '/beds/search', keys: ['find beds', 'find a bed', 'vacant beds', 'available beds', 'search beds'] },
      { label: 'Allocations', url: '/allocations', keys: ['allocations', 'allocation list', 'check in', 'check out', 'handover', 'transfer'] },
      { label: 'Allocation Requests', url: '/allocation-requests', keys: ['allocation requests', 'requests', 'pending requests', 'approve request'] },
      { label: 'Maintenance', url: '/maintenance', keys: ['maintenance', 'repairs', 'tickets', 'technician'] },
      { label: 'Billing', url: '/billing', keys: ['billing', 'rent', 'charges', 'deductions', 'statements', 'invoices'] },
      { label: 'Room QR Codes', url: '/maintenance/rooms/qr', keys: ['qr codes', 'room qr', 'qr code', 'scan'] },
      { label: 'AI Search', url: '/search', keys: ['ai search', 'natural language search', 'smart search', 'nl search'] },
      { label: 'AI Assistant', url: '/assistant', keys: ['ai assistant', 'assistant', 'chat', 'copilot'] },
      { label: 'Expiry Alerts', url: '/admin/expiry', keys: ['expiry alerts', 'visa expiry', 'document expiry', 'documents', 'alerts'] },
      { label: 'Notifications', url: '/manager/notifications', keys: ['notifications', 'inbox', 'messages', 'announcement', 'announcements', 'send announcement', 'broadcast'] },
      { label: 'Change Password', url: '/auth/change-password', keys: ['change password', 'password', 'security'] },
      { label: 'Sign Out', url: '/auth/logout', keys: ['sign out', 'logout', 'log out'] },
    ],
    manager: [
      { label: 'Manager Dashboard', url: '/manager/dashboard', keys: ['dashboard', 'manager dashboard', 'home', 'overview'] },
      { label: 'Analytics', url: '/manager/analytics', keys: ['analytics', 'charts', 'reports'] },
      { label: 'Occupancy Forecast', url: '/analytics/forecast', keys: ['occupancy forecast', 'forecast', 'projection', '3 month', 'hiring plan'] },
      { label: 'Employees', url: '/employees', keys: ['employees', 'employee list', 'residents', 'staff'] },
      { label: 'Space Explorer', url: '/explorer', keys: ['space explorer', 'explorer', 'floors', 'buildings', 'bed map'] },
      { label: 'Find Beds', url: '/beds/search', keys: ['find beds', 'find a bed', 'vacant beds', 'available beds', 'search beds'] },
      { label: 'Allocations', url: '/allocations', keys: ['allocations', 'check in', 'check out', 'handover', 'transfer'] },
      { label: 'Allocation Requests', url: '/allocation-requests', keys: ['allocation requests', 'requests', 'pending requests', 'approve'] },
      { label: 'Maintenance', url: '/maintenance', keys: ['maintenance', 'repairs', 'tickets', 'technician'] },
      { label: 'Billing', url: '/billing', keys: ['billing', 'rent', 'charges', 'deductions', 'statements'] },
      { label: 'Room QR Codes', url: '/maintenance/rooms/qr', keys: ['qr codes', 'room qr', 'qr code'] },
      { label: 'AI Search', url: '/search', keys: ['ai search', 'natural language search', 'smart search'] },
      { label: 'AI Assistant', url: '/assistant', keys: ['ai assistant', 'assistant', 'chat'] },
      { label: 'Notifications', url: '/manager/notifications', keys: ['notifications', 'alerts', 'messages', 'announcement', 'announcements', 'send announcement', 'broadcast'] },
      { label: 'Change Password', url: '/auth/change-password', keys: ['change password', 'password'] },
      { label: 'Sign Out', url: '/auth/logout', keys: ['sign out', 'logout', 'log out'] },
    ],
    resident: [
      { label: 'Resident Dashboard', url: '/resident/dashboard', keys: ['dashboard', 'home', 'overview', 'my portal'] },
      { label: 'My Room', url: '/resident/my-allocation', keys: ['my room', 'my allocation', 'room', 'allocation', 'handover', 'keys'] },
      { label: 'My Requests', url: '/resident/my-requests', keys: ['my requests', 'bed requests', 'accommodation requests'] },
      { label: 'Find a Bed', url: '/beds/search', keys: ['find a bed', 'find beds', 'search beds', 'available beds', 'request bed', 'new bed'] },
      { label: 'Raise Maintenance', url: '/resident/maintenance/new', keys: ['raise maintenance', 'new maintenance', 'report issue', 'raise request', 'repair', 'broken', 'complaint'] },
      { label: 'My Maintenance', url: '/resident/maintenance', keys: ['maintenance', 'maintenance list', 'my tickets', 'tickets'] },
      { label: 'Monthly Statements', url: '/resident/statements', keys: ['statements', 'monthly statements', 'billing', 'rent', 'deductions', 'charges'] },
      { label: 'My Documents', url: '/resident/documents', keys: ['documents', 'my documents', 'visa', 'id', 'expiry', 'passport'] },
      { label: 'My Profile', url: '/resident/profile', keys: ['profile', 'my profile', 'contract', 'department', 'details'] },
      { label: 'Notifications', url: '/resident/notifications', keys: ['notifications', 'alerts', 'messages'] },
      { label: 'Change Password', url: '/auth/change-password', keys: ['change password', 'password'] },
      { label: 'Sign Out', url: '/auth/logout', keys: ['sign out', 'logout', 'log out'] },
    ],
  };

  const RESTRICTED_BY_ROLE = {
    resident: ['users', 'create user', 'bulk import', 'excel', 'admin dashboard', 'manager dashboard', 'forecast', 'system analytics', 'qr code', 'ai search', 'ai assistant', 'buildings and rooms', 'space explorer'],
    manager: ['users', 'create user', 'bulk import', 'admin dashboard', 'buildings and rooms', 'expiry alerts', 'system analytics'],
    admin: [],
  };

  const EXAMPLES = {
    admin: ['Space Explorer', 'Occupancy Forecast', 'Bulk Import', 'Users & Roles'],
    manager: ['Space Explorer', 'Maintenance', 'AI Search', 'Billing'],
    resident: ['Raise Maintenance', 'My Room', 'Find a Bed', 'Statements'],
  };

  function resolveCommand(role, rawText) {
    const allowed = ROUTES[role] || [];
    const cleaned = String(rawText || '')
      .toLowerCase()
      .replace(/^(please|hey|dwellora|can you|could you|take me to|go to|open|show me|navigate to|switch to|i want to)\s+/g, '')
      .replace(/[?.!,]+$/g, '')
      .trim();

    if (!cleaned) return { match: null, restricted: false };

    let best = null;
    let bestScore = 0;

    for (const item of allowed) {
      let score = 0;
      for (const k of item.keys) {
        if (cleaned === k) score = Math.max(score, 100 + k.length);
        else if (cleaned.includes(k)) score = Math.max(score, 50 + k.length);
        else if (k.includes(cleaned) && cleaned.length >= 4) score = Math.max(score, 30 + cleaned.length);
      }
      if (score > bestScore) {
        bestScore = score;
        best = item;
      }
    }

    if (best) return { match: best, restricted: false };

    const restrictedWords = RESTRICTED_BY_ROLE[role] || [];
    if (restrictedWords.some(w => cleaned.includes(w))) {
      return {
        match: null,
        restricted: true,
        message: `That section is not available for the ${role} role.`,
      };
    }

    return { match: null, restricted: false };
  }

  function mount(role) {
    if (!role || !ROUTES[role] || document.getElementById('dw-vnav-wrap')) return;

    const chips = (EXAMPLES[role] || []).map(lbl =>
      `<button type="button" class="dw-vnav-chip" data-cmd="${DWUtil.esc(lbl)}">${DWUtil.esc(lbl)}</button>`
    ).join('');

    const wrap = document.createElement('div');
    wrap.id = 'dw-vnav-wrap';
    wrap.className = 'dw-vnav-wrap';
    wrap.innerHTML = `
      <div id="dw-vnav-panel" class="dw-vnav-panel d-none" role="dialog" aria-label="Voice Navigation Assistant">
        <div class="dw-vnav-header">
          <div class="d-flex align-items-center gap-2">
            <i class="bi bi-mic-fill text-info"></i>
            <span class="fw-bold small">Voice Navigator</span>
            <span class="badge bg-info-subtle text-info text-capitalize" style="font-size:.65rem">${DWUtil.esc(role)}</span>
          </div>
          <button type="button" class="btn-close btn-close-white btn-sm" id="dw-vnav-close" aria-label="Close"></button>
        </div>
        <div class="p-3">
          <button type="button" class="btn btn-info btn-sm w-100 fw-semibold mb-2 text-dark" id="dw-vnav-mic">
            <i class="bi bi-mic-fill me-1"></i>Speak Page or Action
          </button>
          <div class="input-group input-group-sm mb-2">
            <input type="text" id="dw-vnav-input" class="form-control bg-dark text-white border-secondary"
                   placeholder="Or type e.g. 'Open billing'">
            <button type="button" class="btn btn-outline-info" id="dw-vnav-go" title="Go">
              <i class="bi bi-arrow-right"></i>
            </button>
          </div>
          <div class="d-flex flex-wrap gap-1 mb-2">${chips}</div>
          <div id="dw-vnav-status" class="small text-white-50" style="min-height:1.1rem;font-size:.75rem">
            Say a page name inside your ${DWUtil.esc(role)} portal.
          </div>
        </div>
      </div>
      <button type="button" id="dw-vnav-fab" class="dw-vnav-fab" title="Voice Assistant — go to any page">
        <i class="bi bi-mic-fill text-info"></i>
        <span>Voice Go</span>
      </button>
    `;
    document.body.appendChild(wrap);

    const panel = document.getElementById('dw-vnav-panel');
    const fab = document.getElementById('dw-vnav-fab');
    const micBtn = document.getElementById('dw-vnav-mic');
    const inp = document.getElementById('dw-vnav-input');
    const status = document.getElementById('dw-vnav-status');
    let listener = null;

    function stopListen() {
      if (listener) {
        listener.stop();
        listener = null;
      }
      fab.classList.remove('is-listening');
      micBtn.innerHTML = '<i class="bi bi-mic-fill me-1"></i>Speak Page or Action';
    }

    function execute(cmdText) {
      const res = resolveCommand(role, cmdText);
      if (res.match) {
        status.textContent = `Opening ${res.match.label}...`;
        status.className = 'small text-info';
        if (window.DWSounds) DWSounds.success();
        window.DWVoiceInput.speak(`Opening ${res.match.label}`, () => {
          window.location.href = res.match.url;
        });
        return true;
      }
      if (res.restricted) {
        status.textContent = res.message;
        status.className = 'small text-warning';
        if (window.DWSounds) DWSounds.error();
        return false;
      }
      status.textContent = `Did not match a page for "${cmdText}". Try: ${(EXAMPLES[role] || []).join(', ')}.`;
      status.className = 'small text-warning';
      return false;
    }

    fab.addEventListener('click', () => {
      const opening = panel.classList.contains('d-none');
      panel.classList.toggle('d-none');
      if (opening) inp.focus();
      else stopListen();
    });

    document.getElementById('dw-vnav-close').addEventListener('click', () => {
      stopListen();
      panel.classList.add('d-none');
    });

    micBtn.addEventListener('click', () => {
      if (fab.classList.contains('is-listening')) {
        stopListen();
        status.textContent = 'Stopped listening.';
        return;
      }
      if (!window.DWVoiceInput.isSupported()) {
        status.textContent = 'Speech recognition requires Chrome, Edge, or Safari. Type a page name above.';
        status.className = 'small text-warning';
        return;
      }
      fab.classList.add('is-listening');
      micBtn.innerHTML = '<i class="bi bi-stop-circle-fill me-1"></i>Listening...';
      status.textContent = 'Listening — say where you want to go...';
      status.className = 'small text-info';
      listener = window.DWVoiceInput.listenOnce({
        onTranscript(spoken) {
          stopListen();
          inp.value = spoken;
          execute(spoken);
        },
        onError(err) {
          stopListen();
          status.textContent = err === 'not-allowed'
            ? 'Microphone blocked. Allow mic permission or type below.'
            : 'Could not hear command. Try again or type above.';
          status.className = 'small text-warning';
        },
        onEnd(got) {
          if (!got) stopListen();
        },
      });
    });

    document.getElementById('dw-vnav-go').addEventListener('click', () => execute(inp.value));
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') execute(inp.value);
    });
    wrap.querySelectorAll('.dw-vnav-chip').forEach(ch => {
      ch.addEventListener('click', () => {
        inp.value = ch.dataset.cmd;
        execute(ch.dataset.cmd);
      });
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    const shell = document.querySelector('.dw-portal-layout[data-dw-role]');
    if (shell) mount(shell.getAttribute('data-dw-role'));
  });

  return { ROUTES, resolveCommand, mount };
})();

/* =========================================================
   9. FIXED SIDEBAR SCROLL PRESERVATION
   Keep the sidebar nav scroll position stable across clicks.
   ========================================================= */
(function () {
  document.addEventListener('DOMContentLoaded', () => {
    const nav = document.querySelector('.dw-sidebar-nav');
    const shell = document.querySelector('.dw-portal-layout[data-dw-role]');
    if (!nav) return;
    const role = shell?.getAttribute('data-dw-role') || 'portal';
    const key = `dwSidebarScroll_${role}`;
    const saved = sessionStorage.getItem(key);
    if (saved !== null) {
      nav.scrollTop = parseInt(saved, 10) || 0;
    }
    nav.querySelectorAll('.dw-sidebar-link').forEach(link => {
      link.addEventListener('click', () => {
        sessionStorage.setItem(key, String(nav.scrollTop));
      });
    });
  });
})();

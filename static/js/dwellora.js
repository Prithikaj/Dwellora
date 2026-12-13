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

            <div class="mb-3">
              <label class="form-label small fw-semibold required-star">Select Employee</label>
              <div class="text-muted" style="font-size:.74rem;margin-bottom:.4rem">
                Only employees without an active allocation are shown.
              </div>
              <input type="text" id="dw-am-emp-search" class="form-control form-control-sm"
                     placeholder="Search by name, code or department..." autocomplete="off">
              <div id="dw-am-emp-dd"
                   style="position:absolute;z-index:9999;background:#fff;border:1px solid #e2e8f0;
                          border-radius:.5rem;box-shadow:0 8px 20px rgba(0,0,0,.1);
                          max-height:200px;overflow-y:auto;width:calc(100% - 3rem)"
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
    document.getElementById('dw-am-emp-search').addEventListener('input', e => {
      clearTimeout(_empTimer);
      const q = e.target.value.trim();
      document.getElementById('dw-am-emp-id').value = '';
      document.getElementById('dw-am-emp-chosen').classList.add('d-none');
      const dd = document.getElementById('dw-am-emp-dd');
      if (q.length < 1) { dd.classList.add('d-none'); return; }
      _empTimer = setTimeout(async () => {
        // Search UNALLOCATED employees only
        const r = await fetch(`/api/employees/unallocated?search=${encodeURIComponent(q)}&per_page=10`);
        const data = await r.json();
        const emps = data.employees || [];
        if (!emps.length) {
          dd.innerHTML = `<div class="p-3 text-muted small text-center">
            <i class="bi bi-info-circle me-1"></i>No unallocated employees found for "${q}"
          </div>`;
        } else {
          dd.innerHTML = emps.map(emp => `
            <div class="p-2 hover-bg" style="cursor:pointer;border-bottom:1px solid #f1f5f9"
                 onmousedown="DWAllocModal._pick(${emp.id},'${(emp.full_name+' ('+emp.employee_code+')').replace(/'/g,"\\'")}')">
              <div class="small fw-semibold">${emp.full_name}</div>
              <div style="font-size:.73rem;color:#64748b">
                ${emp.employee_code}${emp.department ? ' &bull; ' + emp.department : ''}
              </div>
            </div>`).join('');
        }
        dd.classList.remove('d-none');
      }, 250);
    });

    document.getElementById('dw-am-emp-search').addEventListener('blur', () => {
      setTimeout(() => document.getElementById('dw-am-emp-dd').classList.add('d-none'), 200);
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
            if (typeof _onSuccess === 'function') _onSuccess(data);
            else window.location.href = '/allocations/' + data.id;
          }, 1200);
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
      new bootstrap.Modal(document.getElementById('dw-alloc-modal')).show();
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
      const data = await r.json();
      const recs = data.recommendations || [];
      if (!recs.length || !targetContainer) return;

      const html = `
        <div class="mt-2 p-2 rounded" style="background:#eff6ff;border:1px solid #bfdbfe">
          <div class="small fw-semibold text-primary mb-1">
            <i class="bi bi-stars me-1"></i>AI Recommendations
          </div>
          ${recs.slice(0,3).map(rec => `
            <div class="d-flex justify-content-between align-items-center py-1 border-bottom hover-bg"
                 style="cursor:pointer;font-size:.78rem"
                 onmousedown="DWAISuggest._selectRec('${rec.bed_id}','Bed ${rec.bed_number}, Room ${rec.room_number}, ${rec.building_name}')">
              <span>
                <strong>Bed ${rec.bed_number}</strong> — ${rec.room_number}, ${rec.building_name}
                <span class="badge bg-primary-subtle text-primary ms-1" style="font-size:.6rem">Score ${rec.score}</span>
              </span>
              <span class="text-muted">${rec.monthly_rent}/mo</span>
            </div>`).join('')}
        </div>`;
      document.getElementById(targetContainer).innerHTML = html;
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

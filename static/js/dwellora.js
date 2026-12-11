/**
 * dwellora — Global JavaScript
 * Smart Accommodation. Seamless Operations. Intelligent Decisions.
 */

'use strict';

/* ------------------------------------------------------------------ */
/* Flash message auto-dismiss                                           */
/* ------------------------------------------------------------------ */
(function () {
  const AUTO_DISMISS_MS = 6000;

  document.addEventListener('DOMContentLoaded', function () {
    const alerts = document.querySelectorAll('#dw-flash-container .alert');
    alerts.forEach(function (alert) {
      setTimeout(function () {
        const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
        bsAlert.close();
      }, AUTO_DISMISS_MS);
    });
  });
})();

/* ------------------------------------------------------------------ */
/* Active nav-link highlighting                                         */
/* ------------------------------------------------------------------ */
(function () {
  document.addEventListener('DOMContentLoaded', function () {
    const currentPath = window.location.pathname;
    document.querySelectorAll('.dw-navbar .nav-link').forEach(function (link) {
      if (link.getAttribute('href') === currentPath) {
        link.classList.add('active');
        link.setAttribute('aria-current', 'page');
      }
    });
  });
})();

/* ------------------------------------------------------------------ */
/* Confirm dialog helper (used by delete / critical action buttons)    */
/* ------------------------------------------------------------------ */
function dwConfirm(message, callback) {
  if (window.confirm(message || 'Are you sure?')) {
    callback();
  }
}

/* ------------------------------------------------------------------ */
/* Toast helper — programmatic Bootstrap toasts                        */
/* ------------------------------------------------------------------ */
function dwToast(message, type) {
  type = type || 'info';
  const container = document.getElementById('dw-toast-container') ||
    (function () {
      const el = document.createElement('div');
      el.id = 'dw-toast-container';
      el.className = 'toast-container position-fixed bottom-0 end-0 p-3';
      el.style.zIndex = '9999';
      document.body.appendChild(el);
      return el;
    })();

  const iconMap = {
    success: 'check-circle-fill',
    danger:  'exclamation-octagon-fill',
    warning: 'exclamation-triangle-fill',
    info:    'info-circle-fill',
  };

  const toast = document.createElement('div');
  toast.className = 'toast align-items-center text-bg-' + type + ' border-0 show';
  toast.setAttribute('role', 'alert');
  toast.setAttribute('aria-live', 'assertive');
  toast.innerHTML =
    '<div class="d-flex">' +
    '  <div class="toast-body">' +
    '    <i class="bi bi-' + (iconMap[type] || 'info-circle-fill') + ' me-2"></i>' +
    message +
    '  </div>' +
    '  <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>' +
    '</div>';

  container.appendChild(toast);
  const bsToast = new bootstrap.Toast(toast, { delay: 5000 });
  bsToast.show();
  toast.addEventListener('hidden.bs.toast', function () { toast.remove(); });
}

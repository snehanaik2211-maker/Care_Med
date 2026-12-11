(function () {
  const sidebar = document.getElementById('sidebar');
  const overlay = document.getElementById('sidebarOverlay');
  const menuBtn = document.getElementById('mobileMenuBtn');

  if (menuBtn && sidebar && overlay) {
    menuBtn.addEventListener('click', () => {
      sidebar.classList.toggle('open');
      overlay.classList.toggle('open');
    });
    overlay.addEventListener('click', () => {
      sidebar.classList.remove('open');
      overlay.classList.remove('open');
    });
  }

  // Modal helpers
  window.openModal = function (id) {
    const el = document.getElementById(id);
    if (el) el.classList.add('open');
  };

  window.closeModal = function (id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove('open');
  };

  document.addEventListener('click', (e) => {
    if (e.target.classList && e.target.classList.contains('modal-backdrop')) {
      e.target.classList.remove('open');
    }
  });

  // Gentle medical chime via Web Audio API (works reliably offline)
  window.playCareMedChime = function () {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const notes = [587.33, 880.0];
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.001, ctx.currentTime + idx * 0.16);
        gain.gain.exponentialRampToValueAtTime(0.14, ctx.currentTime + idx * 0.16 + 0.04);
        gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + idx * 0.16 + 0.45);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + idx * 0.16);
        osc.stop(ctx.currentTime + idx * 0.16 + 0.46);
      });
    } catch (err) {
      // AudioContext may require user interaction first
    }
  };

  // Notification bell dropdown & live polling
  const bellBtn = document.getElementById('notifBellBtn');
  const dropdown = document.getElementById('notifDropdown');
  const badge = document.getElementById('notifBadge');
  const listEl = document.getElementById('notifDropdownList');
  const toastContainer = document.getElementById('toastContainer');
  const enablePopupBtn = document.getElementById('enablePopupBtn');

  if (bellBtn && dropdown) {
    bellBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      dropdown.classList.toggle('open');
    });
    document.addEventListener('click', (e) => {
      if (!dropdown.contains(e.target) && e.target !== bellBtn) {
        dropdown.classList.remove('open');
      }
    });
  }

  let popupsEnabled = enablePopupBtn
    ? enablePopupBtn.getAttribute('data-popups-enabled') !== '0'
    : true;

  function syncPopupUI() {
    const prefCheck = document.getElementById('prefPopupsEnabled');
    if (prefCheck) prefCheck.checked = popupsEnabled;
    if (!enablePopupBtn) return;

    enablePopupBtn.classList.remove('btn-success', 'btn-outline');
    if (!popupsEnabled) {
      enablePopupBtn.textContent = 'Popups Off';
      enablePopupBtn.classList.add('btn-outline');
      enablePopupBtn.title = 'Pop-up alerts are disabled. Click to enable.';
    } else if ('Notification' in window && Notification.permission === 'default') {
      enablePopupBtn.textContent = 'Enable Popups';
      enablePopupBtn.classList.add('btn-outline');
      enablePopupBtn.title = 'Click to enable browser pop-up alerts (or click again later to disable).';
    } else {
      enablePopupBtn.textContent = 'Popups On';
      enablePopupBtn.classList.add('btn-success');
      enablePopupBtn.title = 'Pop-up alerts are active. Click to disable.';
    }
  }

  if (enablePopupBtn) {
    syncPopupUI();
    enablePopupBtn.addEventListener('click', async () => {
      if (!popupsEnabled) {
        popupsEnabled = true;
        if ('Notification' in window && Notification.permission === 'default') {
          const perm = await Notification.requestPermission();
          if (perm === 'granted') {
            new Notification('CARE_MED Alerts Enabled', {
              body: 'You will now receive pop-up alerts for medication schedules and inventory.',
            });
          }
        }
      } else if ('Notification' in window && Notification.permission === 'default') {
        const perm = await Notification.requestPermission();
        if (perm === 'granted') {
          new Notification('CARE_MED Alerts Enabled', {
            body: 'You will now receive pop-up alerts for medication schedules and inventory.',
          });
        }
      } else {
        popupsEnabled = false;
      }

      await fetch('/api/preferences', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ popups_enabled: popupsEnabled }),
      });
      syncPopupUI();
    });
  }

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str || '';
    return div.innerHTML;
  }

  function showToast(notif) {
    if (!toastContainer) return;
    const isUrgent = ['medication_due', 'missed_medication', 'expired_medicine', 'low_stock'].includes(
      notif.notification_type
    );
    const toast = document.createElement('div');
    toast.className = 'toast' + (isUrgent ? ' urgent' : '');
    toast.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:start;gap:0.5rem;">
        <strong style="font-size:0.88rem;color:#0a3d44;">${escapeHtml(notif.title)}</strong>
        <button type="button" style="border:none;background:none;cursor:pointer;font-size:1rem;color:#52717d;" onclick="this.closest('.toast').remove()">&times;</button>
      </div>
      <div style="font-size:0.82rem;color:#52717d;margin-top:0.25rem;">${escapeHtml(notif.message)}</div>
    `;
    toastContainer.appendChild(toast);
    setTimeout(() => {
      if (toast.parentNode) toast.remove();
    }, 9000);
  }

  async function pollNotifications() {
    if (!badge || !listEl) return;
    try {
      const res = await fetch('/api/notifications/poll', { credentials: 'same-origin' });
      if (!res.ok) return;
      const data = await res.json();

      if (data.unread_count > 0) {
        badge.textContent = data.unread_count > 99 ? '99+' : data.unread_count;
        badge.classList.remove('hidden');
      } else {
        badge.classList.add('hidden');
      }

      if (data.recent && data.recent.length > 0) {
        listEl.innerHTML = data.recent
          .map(
            (n) => `
          <div class="notif-item ${n.is_read ? '' : 'unread'}" onclick="markNotifRead(${n.notification_id})">
            <div class="notif-item-title">${escapeHtml(n.title)}</div>
            <div class="notif-item-msg">${escapeHtml(n.message)}</div>
            <div class="notif-item-time">${escapeHtml(n.created_at)}</div>
          </div>`
          )
          .join('');
      } else {
        listEl.innerHTML = '<div class="empty-state" style="padding:1.5rem;">No notifications yet.</div>';
      }

      if (typeof data.popups_enabled === 'boolean') {
        popupsEnabled = data.popups_enabled;
        syncPopupUI();
      }

      if (popupsEnabled && data.popups && data.popups.length > 0) {
        if (data.sound_enabled) {
          window.playCareMedChime();
        }
        data.popups.forEach((p) => {
          showToast(p);
          if ('Notification' in window && Notification.permission === 'granted') {
            new Notification(p.title, { body: p.message });
          }
        });
      }
    } catch (err) {
      // Ignore transient polling failures
    }
  }

  window.markNotifRead = async function (id) {
    await fetch(`/api/notifications/${id}/read`, { method: 'POST', credentials: 'same-origin' });
    pollNotifications();
  };

  window.markAllNotifsRead = async function () {
    await fetch('/api/notifications/read-all', { method: 'POST', credentials: 'same-origin' });
    pollNotifications();
  };

  window.saveReminderPreferences = async function () {
    const advEl = document.getElementById('prefAdvanceMinutes');
    const soundEl = document.getElementById('prefSoundEnabled');
    const popupsEl = document.getElementById('prefPopupsEnabled');
    if (!advEl || !soundEl) return;
    if (popupsEl) {
      popupsEnabled = popupsEl.checked;
    }
    await fetch('/api/preferences', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        advance_reminder_minutes: parseInt(advEl.value, 10),
        sound_enabled: soundEl.checked,
        popups_enabled: popupsEnabled,
      }),
    });
    syncPopupUI();
  };

  if (badge && listEl) {
    pollNotifications();
    setInterval(pollNotifications, 20000);
  }
})();

(() => {
  const badge = document.querySelector('[data-notification-count]');
  if (!badge) return;

  let latestId = Number(badge.dataset.latestId || 0);
  let polling = false;

  const showToast = (notification) => {
    const toast = document.createElement('div');
    toast.setAttribute('role', 'status');
    toast.setAttribute('aria-live', 'polite');
    toast.style.cssText = 'position:fixed;right:20px;bottom:20px;z-index:1000;max-width:360px;padding:16px;background:#171a1d;color:#fff;border:1px solid #ed1b2f;border-radius:8px;box-shadow:0 8px 30px #0008';

    const link = document.createElement('a');
    link.href = '/bildirimler';
    link.style.color = 'inherit';
    link.textContent = notification.title;
    toast.appendChild(link);

    const message = document.createElement('p');
    message.style.cssText = 'margin:8px 0 0;color:#c4c8cc;font-size:13px';
    message.textContent = notification.message;
    toast.appendChild(message);
    document.body.appendChild(toast);
    window.setTimeout(() => toast.remove(), 8000);
  };

  const refreshNotifications = async () => {
    if (polling) return;
    polling = true;
    try {
      const response = await fetch('/api/bildirimler/ozet', {
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'application/json' },
      });
      if (!response.ok) {
        console.error('Bildirim durumu alınamadı. HTTP', response.status);
        return;
      }
      const summary = await response.json();
      badge.textContent = String(summary.unread_count);
      badge.dataset.count = String(summary.unread_count);
      badge.hidden = summary.unread_count === 0;

      const latest = summary.latest_notification;
      if (latest && Number(latest.id) > latestId) {
        latestId = Number(latest.id);
        badge.dataset.latestId = String(latestId);
        showToast(latest);
      }
    } catch (error) {
      console.error('Bildirim durumu alınamadı.', error);
    } finally {
      polling = false;
    }
  };

  window.setInterval(refreshNotifications, 15000);
})();

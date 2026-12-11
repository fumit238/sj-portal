(() => {
  function focusSummary() {
    const summary = document.querySelector('[data-form-summary]');
    if (summary) summary.focus();
  }

  /* ---------- 勤務希望：保存しないで離れるときの確認・2つの表示の同期 ---------- */
  function protectShiftChanges() {
    const shiftForm = document.querySelector('[data-confirm-unsaved]');
    if (!shiftForm) return;
    const checkboxes = [...shiftForm.querySelectorAll('input[type="checkbox"][name="slots"]')];
    const warnOnLeave = (event) => {
      event.preventDefault();
      event.returnValue = true;
    };
    const watchChanges = () => {
      // 「先月と同じ曜日で入力」で入れた直後は、まだ保存していないので確認を出す
      const prefilled = shiftForm.hasAttribute('data-prefilled');
      if (prefilled || checkboxes.some((box) => box.checked !== box.defaultChecked)) {
        window.addEventListener('beforeunload', warnOnLeave);
      } else {
        window.removeEventListener('beforeunload', warnOnLeave);
      }
    };
    // PC用の表とスマートフォン用の表で、同じ枠のチェックをそろえる
    shiftForm.addEventListener('change', (event) => {
      const box = event.target;
      if (box.name === 'slots') {
        checkboxes.forEach((other) => { if (other !== box && other.value === box.value) other.checked = box.checked; });
      }
      watchChanges();
    });
    shiftForm.addEventListener('submit', () => {
      window.removeEventListener('beforeunload', warnOnLeave);
      // 見えていない方の表は送らない（同じ枠が二重に送られないように）
      checkboxes.forEach((box) => { if (box.offsetParent === null) box.disabled = true; });
    });
    window.addEventListener('pageshow', () => {
      checkboxes.forEach((box) => { box.disabled = false; });
      watchChanges();
    });
  }

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const menu = event.target.closest('.portal-menu[open], .portal-update[open]');
    if (!menu) return;
    menu.open = false;
    menu.querySelector('summary').focus();
  });

  // 右上の「更新」の小窓は、外を押したら閉じる
  document.addEventListener('click', (event) => {
    document.querySelectorAll('.portal-update[open]').forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });

  function enablePrintButtons() {
    document.querySelectorAll('[data-print]').forEach((button) => {
      button.addEventListener('click', () => window.print());
    });
  }

  /* ---------- 日報の書きかけを、このブラウザーに一時保存する ---------- */
  const DRAFT_PREFIX = 'sjp-draft:';
  const DRAFT_DAYS = 7;

  function storage() {
    try {
      const store = window.localStorage;
      store.getItem('sjp-test');
      return store;
    } catch (error) {
      return null;
    }
  }

  function clearOldDrafts(store) {
    const limit = Date.now() - DRAFT_DAYS * 24 * 60 * 60 * 1000;
    for (let index = store.length - 1; index >= 0; index -= 1) {
      const key = store.key(index);
      if (!key || !key.startsWith(DRAFT_PREFIX)) continue;
      try {
        if (JSON.parse(store.getItem(key)).saved < limit) store.removeItem(key);
      } catch (error) {
        store.removeItem(key);
      }
    }
  }

  function formatTime(stamp) {
    const date = new Date(stamp);
    const pad = (value) => String(value).padStart(2, '0');
    return `${date.getMonth() + 1}月${date.getDate()}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function readDraft(store, key) {
    try { return JSON.parse(store.getItem(key)); } catch (error) { return null; }
  }

  function removeDraft(store, key) {
    store.removeItem(key);
    const dated = key.match(/^(.*:new):(\d{4}-\d{2}-\d{2})$/);
    // 旧版の書きかけも、出勤日が一致するときだけ消す
    if (dated && readDraft(store, dated[1])?.values?.work_date === dated[2]) store.removeItem(dated[1]);
  }

  function keepDrafts() {
    const store = storage();
    if (!store) return;
    clearOldDrafts(store);

    // 登録できたら、その書きかけを消す
    document.querySelectorAll('[data-draft-clear]').forEach((marker) => {
      removeDraft(store, DRAFT_PREFIX + marker.dataset.draftClear);
    });

    const form = document.querySelector('form[data-draft]');
    if (!form || !form.dataset.draft) return;
    const baseKey = DRAFT_PREFIX + form.dataset.draft;
    const day = baseKey.endsWith(':new') ? form.elements.namedItem('work_date') : null;
    const revision = form.elements.namedItem('revision_no')?.value;
    const draftKey = () => day ? (day.value ? `${baseKey}:${day.value}` : null) : baseKey;
    const getDraft = (key) => {
      if (!key) return null;
      const saved = readDraft(store, key);
      if (saved || !day?.value) return saved;
      const legacy = readDraft(store, baseKey);
      return legacy?.values?.work_date === day.value ? legacy : null;
    };
    const fields = [...form.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea')]
      .filter((field) => field.name && !field.name.startsWith('progress-'));
    const textFields = fields.filter((field) => field.tagName === 'TEXTAREA');
    const status = form.querySelector('[data-draft-status]');
    const initialStatus = status?.textContent;
    const restored = form.querySelector('[data-draft-restored]');
    const hasText = () => textFields.some((field) => field.value.trim());

    const restore = (saved, dateChanged = false) => {
      fields.forEach((field) => {
        if (field !== day && Object.prototype.hasOwnProperty.call(saved.values, field.name)) field.value = saved.values[field.name];
        if (dateChanged && field.type === 'time') field.dispatchEvent(new Event('input'));
      });
      if (restored) {
        restored.hidden = false;
        restored.querySelector('[data-draft-time]').textContent = formatTime(saved.saved);
      }
    };
    const saved = getDraft(draftKey());
    const sameRevision = revision ? saved?.revision === revision : !hasText();
    if (saved?.values && sameRevision && !form.hasAttribute('data-draft-bound')) {
      restore(saved);
    }

    let timer;
    let pending;
    const save = () => {
      window.clearTimeout(timer);
      if (!pending) return;
      const { key, values } = pending;
      pending = null;
      try {
        const stamp = Date.now();
        store.setItem(key, JSON.stringify({ saved: stamp, values, revision }));
        if (status && key === draftKey()) status.textContent = `書きかけを保存しました（${formatTime(stamp)}）。`;
      } catch (error) { /* 保存できなくても入力は続けられる */ }
    };
    const queueSave = (key) => {
      window.clearTimeout(timer);
      pending = null;
      if (!key || !hasText()) return;
      pending = { key, values: Object.fromEntries(fields.map((field) => [field.name, field.value])) };
      timer = window.setTimeout(save, 600);
    };
    form.addEventListener('input', (event) => {
      if (event.target === day) save();
      else if (fields.includes(event.target)) queueSave(draftKey());
    });
    if (day) form.addEventListener('change', (event) => {
      if (event.target !== day) return;
      if (restored) restored.hidden = true;
      if (status) status.textContent = initialStatus;
      const key = draftKey();
      const dateDraft = getDraft(key);
      // 入力中の文章と、その日に保存済みの下書きは日付を変えただけでは上書きしない
      if (dateDraft?.values) {
        if (!hasText()) restore(dateDraft, true);
      } else {
        queueSave(key);
      }
    });
    window.addEventListener('pagehide', save);
    document.addEventListener('submit', (event) => {
      if (event.target.matches('form[data-logout]')) {
        window.clearTimeout(timer);
        pending = null;
      }
    }, { capture: true });

    const discard = form.querySelector('[data-draft-discard]');
    if (discard) {
      discard.addEventListener('click', () => {
        window.clearTimeout(timer);
        pending = null;
        removeDraft(store, draftKey());
        fields.forEach((field) => {
          if (field !== day) field.value = day ? '' : field.defaultValue;
        });
        if (day) day.dispatchEvent(new Event('change'));
        restored.hidden = true;
        const first = fields.find((field) => field.tagName === 'TEXTAREA');
        if (first) first.focus();
      });
    }
  }

  // 自分でログアウトするときは、共用のパソコンに書きかけを残さない
  function clearDraftsOnLogout() {
    document.querySelectorAll('form[data-logout]').forEach((form) => {
      form.addEventListener('submit', () => {
        const store = storage();
        if (!store) return;
        for (let index = store.length - 1; index >= 0; index -= 1) {
          const key = store.key(index);
          if (key && key.startsWith(DRAFT_PREFIX)) store.removeItem(key);
        }
      });
    });
  }

  /* ---------- ポータルが新しい版になったら、開いたままの画面に知らせる ---------- */
  function noticeNewVersion(version) {
    const current = document.body.dataset.appVersion;
    const button = document.querySelector('[data-version-reload]');
    if (!button || !version || !current || version === current || !button.hidden) return;
    const text = `ポータルが新しい版（${version}）になりました。押すと新しい画面に切り替わります（日報の書きかけは消えません）`;
    button.setAttribute('aria-label', text);
    button.title = text;
    // 書きかけの日報は自動保存されているので、そのまま読み込み直してよい
    button.onclick = () => window.location.reload();
    // 同じ場所に出ている「本体の更新」の知らせは、もう済んだので隠す
    document.querySelectorAll('[data-update-menu]').forEach((menu) => { menu.hidden = true; });
    button.hidden = false;
  }

  /* ---------- 通知の数を、画面を開いたままでも新しくする ---------- */
  function refreshNotifications() {
    const bell = document.querySelector('.portal-bell[data-count-url]');
    if (!bell) return;
    const baseTitle = document.title.replace(/^\(\d+\)\s*/, '');
    const live = document.querySelector('[data-live-notice]');
    const initialBadge = bell.querySelector('.portal-badge');
    let lastCount = initialBadge ? Number(initialBadge.textContent) || 0 : 0;
    let lastDelivery = null;
    let firstCheck = true;
    let checking = false;
    const showLive = (title, text, url) => {
      if (!live) return;
      live.querySelector('[data-live-title]').textContent = title;
      live.querySelector('[data-live-text]').textContent = text;
      live.querySelector('[data-live-link]').href = url;
      live.hidden = false;
    };
    if (live) live.querySelector('[data-live-close]').addEventListener('click', () => { live.hidden = true; });
    const announce = (data) => {
      const latest = data.latest_announcement;
      const delivery = latest?.delivered_at ? `${latest.delivered_at}/${latest.id}` : null;
      if (firstCheck) {
        // 最初の確認では、今ある分を覚えるだけ（ページを開いた時点で見えているため）
        firstCheck = false;
        lastDelivery = delivery;
        lastCount = data.unread;
        return;
      }
      // 既読になると最新の未読が古いお知らせに戻るので、最後に確認した配信より後だけを知らせる
      if (delivery && (!lastDelivery || delivery > lastDelivery)) {
        lastDelivery = delivery;
        showLive('新しいお知らせが届きました', latest.title, latest.url);
      } else if (data.unread > lastCount) {
        showLive('新しい通知が届きました', `未読の通知が ${data.unread} 件あります。`, bell.getAttribute('href'));
      }
      lastCount = data.unread;
    };
    const apply = (count) => {
      let badge = bell.querySelector('.portal-badge');
      if (count > 0) {
        if (!badge) {
          badge = document.createElement('span');
          badge.className = 'portal-badge';
          badge.setAttribute('aria-hidden', 'true');
          bell.appendChild(badge);
        }
        badge.textContent = count;
        bell.setAttribute('aria-label', `通知（新着 ${count} 件）`);
        document.title = `(${count}) ${baseTitle}`;
      } else {
        if (badge) badge.remove();
        bell.setAttribute('aria-label', '通知（新着なし）');
        document.title = baseTitle;
      }
    };
    const check = () => {
      if (checking || document.visibilityState !== 'visible') return;
      checking = true;
      fetch(bell.dataset.countUrl, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
        .then((response) => (response.ok ? response.json() : null))
        .then((data) => {
          if (data && data.signed_in === false) {
            const box = document.querySelector('[data-session-warning]');
            if (box && box.hidden) {
              box.querySelector('.session-warning-title').textContent = '自動でログアウトしました';
              box.querySelector('#session-warning-text').textContent = '続けるには、もう一度ログインしてください。日報の書きかけは保存されています。';
              const button = box.querySelector('[data-session-continue]');
              button.textContent = 'ログイン画面へ';
              button.onclick = () => window.location.reload();
              box.hidden = false;
            }
            return;
          }
          if (data) noticeNewVersion(data.version);
          if (data && Number.isInteger(data.unread)) {
            apply(data.unread);
            announce(data);
          }
        })
        .catch(() => {})
        .finally(() => { checking = false; });
    };
    window.setInterval(check, 60 * 1000);
    check();
    document.addEventListener('visibilitychange', check);
  }

  function focusFinish() {
    const title = document.getElementById('finish-title');
    if (title) title.focus({ preventScroll: true });
  }

  /* ---------- 別の人の書きかけは消す（共用のパソコンで、前の人の文章が残らないように） ---------- */
  function clearOtherUsersDrafts() {
    const form = document.querySelector('form[data-draft]');
    const store = storage();
    if (!form || !store || !form.dataset.draft) return;
    const owner = form.dataset.draft.split(':')[1];
    for (let index = store.length - 1; index >= 0; index -= 1) {
      const key = store.key(index);
      if (key && key.startsWith(`${DRAFT_PREFIX}report:`) && key.split(':')[2] !== owner) store.removeItem(key);
    }
  }

  /* ---------- 日報：シフトの時限から出勤・退勤の時刻を入れる ---------- */
  function fillShiftTimes() {
    const data = document.getElementById('shift-times');
    const form = document.querySelector('form.report-form');
    if (!data || !form) return;
    let times = {};
    try { times = JSON.parse(data.textContent); } catch (error) { return; }
    const day = form.querySelector('input[name="work_date"]');
    const start = form.querySelector('input[name="start_time"]');
    const end = form.querySelector('input[name="end_time"]');
    const note = form.querySelector('[data-shift-time-note]');
    if (!day || !start || !end) return;
    let filled = false;
    const apply = () => {
      const entry = times[day.value];
      if (!filled && (start.value || end.value)) return;
      if (!entry) {
        if (filled) start.value = end.value = '';
        filled = false;
        if (note) note.hidden = true;
        return;
      }
      start.value = entry.start;
      end.value = entry.end;
      filled = true;
      if (note) {
        note.textContent = `シフト（${entry.periods}）から ${entry.start}〜${entry.end} を入れました。実際の時刻に合わせて直せます。`;
        note.hidden = false;
      }
    };
    [start, end].forEach((field) => field.addEventListener('input', () => {
      filled = false;
      if (note) note.hidden = true;
    }));
    day.addEventListener('change', apply);
    apply();
  }

  /* ---------- 日報：よく書く業務を1行で入れる ---------- */
  function insertUsualLines() {
    const box = document.querySelector('[data-usual-lines]');
    const area = document.querySelector('textarea[name="work_summary"]');
    if (!box || !area) return;
    box.addEventListener('click', (event) => {
      const chip = event.target.closest('[data-insert]');
      if (!chip) return;
      const line = `・${chip.dataset.insert}`;
      area.value = area.value.trim() ? `${area.value.replace(/\s+$/, '')}\n${line}` : line;
      area.dispatchEvent(new Event('input', { bubbles: true }));
      chip.classList.add('is-added');
      window.setTimeout(() => chip.classList.remove('is-added'), 700);
      area.focus();
      area.setSelectionRange(area.value.length, area.value.length);
    });
  }

  /* ---------- 送信中の表示（二度押しを防ぐ） ---------- */
  function showSending() {
    document.addEventListener('submit', (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || (form.method || '').toLowerCase() !== 'post') return;
      if (event.defaultPrevented) return;
      const submitter = event.submitter;
      // 押したボタンの name/value は、ボタンを押せなくすると送られなくなるので、隠し欄に写す
      if (submitter && submitter.name) {
        const copy = document.createElement('input');
        copy.type = 'hidden';
        copy.name = submitter.name;
        copy.value = submitter.value;
        copy.dataset.sendingCopy = '';
        form.appendChild(copy);
      }
      window.setTimeout(() => {
        form.querySelectorAll('button[type="submit"], button:not([type])').forEach((button) => {
          button.dataset.label = button.innerHTML;
          button.disabled = true;
          if (button === submitter) button.textContent = '送信中…';
        });
      }, 0);
    });
    window.addEventListener('pageshow', () => {
      document.querySelectorAll('[data-sending-copy]').forEach((copy) => copy.remove());
      document.querySelectorAll('button[data-label]').forEach((button) => {
        button.innerHTML = button.dataset.label;
        button.disabled = false;
        delete button.dataset.label;
      });
    });
  }

  /* ---------- 保存などの知らせを、画面の下にも少しの間だけ出す ---------- */
  function showToast() {
    const toast = document.querySelector('[data-toast]');
    const status = document.querySelector('.portal-page p[role="status"]:not(.search-count)');
    if (!toast || !status || document.querySelector('.finish-panel')) return;
    toast.textContent = status.textContent.trim();
    toast.hidden = false;
    window.requestAnimationFrame(() => toast.classList.add('is-shown'));
    window.setTimeout(() => {
      toast.classList.remove('is-shown');
      window.setTimeout(() => { toast.hidden = true; }, 400);
    }, 4500);
    toast.addEventListener('click', () => { toast.hidden = true; });
  }

  /* ---------- 自動ログアウトの予告 ---------- */
  function warnBeforeLogout() {
    const seconds = Number(document.body.dataset.sessionSeconds || 0);
    const box = document.querySelector('[data-session-warning]');
    if (!seconds || !box) return;
    const left = box.querySelector('[data-session-left]');
    const button = box.querySelector('[data-session-continue]');
    const warnBefore = Math.min(5 * 60, seconds / 4) * 1000;
    let deadline = Date.now() + seconds * 1000;
    let lastFocus = null;
    const hide = () => {
      box.hidden = true;
      if (lastFocus) lastFocus.focus();
    };
    const tick = () => {
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        box.querySelector('.session-warning-title').textContent = '自動でログアウトしました';
        box.querySelector('#session-warning-text').textContent = '続けるには、もう一度ログインしてください。日報の書きかけは保存されています。';
        button.textContent = 'ログイン画面へ';
        button.onclick = () => window.location.reload();
        box.hidden = false;
        return;
      }
      if (remaining <= warnBefore) {
        const minutes = Math.ceil(remaining / 60000);
        left.textContent = `${minutes}分`;
        if (box.hidden) {
          lastFocus = document.activeElement;
          box.hidden = false;
          button.focus();
        }
      }
      window.setTimeout(tick, 15000);
    };
    button.addEventListener('click', () => {
      const token = document.querySelector('input[name="csrfmiddlewaretoken"]');
      const cookie = document.cookie.split('; ').find((item) => item.startsWith('csrftoken='));
      const csrf = token ? token.value : (cookie ? cookie.split('=')[1] : '');
      fetch(document.body.dataset.keepAliveUrl, {
        method: 'POST', credentials: 'same-origin', headers: { 'X-CSRFToken': csrf, Accept: 'application/json' },
      }).then((response) => {
        if (response.ok) {
          deadline = Date.now() + seconds * 1000;
          hide();
        } else {
          window.location.reload();
        }
      }).catch(() => {});
    });
    box.addEventListener('keydown', (event) => { if (event.key === 'Escape' && deadline > Date.now()) hide(); });
    window.setTimeout(tick, Math.max(0, seconds * 1000 - warnBefore));
  }

  /* ---------- 文字の大きさ ---------- */
  function textSize() {
    const root = document.documentElement;
    const store = storage();
    const update = () => {
      const large = root.classList.contains('text-large');
      document.querySelectorAll('[data-size]').forEach((button) => {
        button.setAttribute('aria-pressed', String((button.dataset.size === 'large') === large));
      });
    };
    document.querySelectorAll('[data-text-size]').forEach((box) => { box.hidden = false; });
    document.querySelectorAll('[data-size]').forEach((button) => {
      button.addEventListener('click', () => {
        const large = button.dataset.size === 'large';
        root.classList.toggle('text-large', large);
        try { if (store) store.setItem('sjp-text-size', large ? 'large' : 'normal'); } catch (error) { /* 保存できなくても切り替えは効く */ }
        update();
      });
    });
    update();
  }

  /* ---------- 画面の色（ダーク・ライト） ---------- */
  function themeSwitch() {
    const root = document.documentElement;
    const store = storage();
    const meta = document.querySelector('meta[name=theme-color]');
    const update = () => {
      const light = root.classList.contains('theme-light');
      document.querySelectorAll('[data-theme]').forEach((button) => {
        button.setAttribute('aria-pressed', String((button.dataset.theme === 'light') === light));
      });
      if (meta) meta.content = light ? '#f6f7f9' : '#0b0c0f';
    };
    document.querySelectorAll('[data-theme-switch]').forEach((box) => { box.hidden = false; });
    document.querySelectorAll('[data-theme]').forEach((button) => {
      button.addEventListener('click', () => {
        const light = button.dataset.theme === 'light';
        root.classList.toggle('theme-light', light);
        try { if (store) store.setItem('sjp-theme', light ? 'light' : 'dark'); } catch (error) { /* 保存できなくても切り替えは効く */ }
        update();
      });
    });
    update();
  }

  /* ---------- 「ありがとう」を押したときの小さな動き ---------- */
  function thanksPop() {
    document.querySelectorAll('.thanks-button').forEach((button) => {
      button.addEventListener('click', () => button.classList.add('is-popping'));
    });
  }

  /* ---------- ポータルの更新：始める前の確認と、終わるまでの進み具合 ---------- */
  function watchPortalUpdate() {
    document.querySelectorAll('form[data-confirm-message]').forEach((form) => {
      // 送信中の表示（showSending）より先に確かめる
      form.addEventListener('submit', (event) => {
        if (!window.confirm(form.dataset.confirmMessage)) event.preventDefault();
      }, { capture: true });
    });
    const box = document.querySelector('[data-update-status]');
    if (!box || box.dataset.updateRunning !== '1') return;
    const label = box.querySelector('[data-update-label]');
    let message = box.querySelector('[data-update-message]');
    const setText = (text, note) => {
      label.textContent = text;
      if (!message) {
        message = document.createElement('p');
        message.className = 'update-progress-message';
        label.after(message);
      }
      message.textContent = note || '';
    };
    const check = () => {
      fetch(box.dataset.updateStatus, { credentials: 'same-origin', headers: { Accept: 'application/json' }, cache: 'no-store' })
        .then((response) => (response.ok ? response.json() : Promise.reject(response.status)))
        .then((data) => {
          if (data.running) {
            setText(data.label, data.message);
            window.setTimeout(check, 3000);
          } else {
            // 終わった（または元に戻した）ので、新しい版の画面で結果を表示する
            window.location.reload();
          }
        })
        .catch(() => {
          // 入れ替えの間はポータルが止まっているので、つながらないのはふつう
          setText('新しい版に入れ替えています（この間、ポータルは開けません）', 'まもなく再開します。この画面は開いたままにしてください。');
          window.setTimeout(check, 5000);
        });
    };
    window.setTimeout(check, 2000);
  }

  function initialize() {
    focusSummary();
    watchPortalUpdate();
    protectShiftChanges();
    enablePrintButtons();
    keepDrafts();
    clearDraftsOnLogout();
    refreshNotifications();
    focusFinish();
    clearOtherUsersDrafts();
    fillShiftTimes();
    insertUsualLines();
    showSending();
    showToast();
    warnBeforeLogout();
    textSize();
    themeSwitch();
    thanksPop();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initialize, { once: true });
  } else {
    initialize();
  }
})();

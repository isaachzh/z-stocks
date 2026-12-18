/* Z-Stocks local note drafts.
 *
 * Keeps unsaved note text in this browser's localStorage so Android Chrome can
 * reload the page (or kill the tab while YouTube is open) and the text is still
 * there when the editor reopens. Nothing here touches the server: a note is only
 * sent when the page's own Save button fires.
 *
 * Design rules:
 *   - Writes are throttled (~400ms) while typing, and flushed synchronously on
 *     pagehide / visibilitychange-hidden / window blur, so an app switch cannot
 *     lose the buffer.
 *   - A tracker returns undefined from getValue() while its editor is closed.
 *     That stops hidden editors from creating a draft of their unchanged text.
 *   - clear() is deliberate: Save, Cancel and Delete call it. Nothing else does.
 *
 * Public API (window.NoteDrafts):
 *   read(key)              -> {value, saved_at, label, v} | null
 *   meta(key)              -> {saved_at, age_ms, label} | null
 *   store(key, value,label)-> boolean
 *   clear(key)             -> void
 *   list(prefix)           -> newest-first [{key, value, saved_at, age_ms, label}]
 *   track(key, options)    -> controller {flush, clear, stop, schedule, key}
 *   flush(key) / flushAll()
 *   ageText(meta)          -> "just now" / "3 minutes ago" ...
 */
(() => {
  'use strict';

  const PREFIX = 'zs_note_draft_v1::';
  const DEFAULT_DELAY = 400;
  const tracked = new Map();
  let lifecycleBound = false;

  function fullKey(key) { return PREFIX + key; }

  function parse(raw) {
    if (!raw) return null;
    try {
      const data = JSON.parse(raw);
      if (!data || typeof data !== 'object' || !('value' in data)) return null;
      return data;
    } catch (error) {
      return null;
    }
  }

  function read(key) {
    try { return parse(localStorage.getItem(fullKey(key))); }
    catch (error) { return null; }
  }

  function meta(key) {
    const data = read(key);
    if (!data) return null;
    const stamp = Date.parse(data.saved_at || '');
    return {
      saved_at: data.saved_at || '',
      age_ms: Number.isFinite(stamp) ? Math.max(0, Date.now() - stamp) : null,
      label: data.label || ''
    };
  }

  function store(key, value, label) {
    try {
      localStorage.setItem(fullKey(key), JSON.stringify({
        v: 1,
        saved_at: new Date().toISOString(),
        label: label || '',
        value
      }));
      return true;
    } catch (error) {
      return false;
    }
  }

  function clear(key) {
    try { localStorage.removeItem(fullKey(key)); }
    catch (error) { /* storage unavailable */ }
  }

  function list(prefix = '') {
    const rows = [];
    try {
      for (let index = 0; index < localStorage.length; index += 1) {
        const storageKey = localStorage.key(index);
        if (!storageKey || !storageKey.startsWith(PREFIX)) continue;
        const key = storageKey.slice(PREFIX.length);
        if (prefix && !key.startsWith(prefix)) continue;
        const data = parse(localStorage.getItem(storageKey));
        if (!data) continue;
        const stamp = Date.parse(data.saved_at || '');
        rows.push({
          key,
          value: data.value,
          saved_at: data.saved_at || '',
          age_ms: Number.isFinite(stamp) ? Math.max(0, Date.now() - stamp) : null,
          label: data.label || ''
        });
      }
    } catch (error) { /* storage unavailable */ }
    return rows.sort((a, b) => (Date.parse(b.saved_at) || 0) - (Date.parse(a.saved_at) || 0));
  }

  function isBlank(value) {
    if (value === null || value === undefined) return true;
    if (typeof value === 'string') return !value.trim();
    if (typeof value === 'object') {
      return Object.keys(value).every(name => {
        const item = value[name];
        return item === null || item === undefined || (typeof item === 'string' && !item.trim());
      });
    }
    return false;
  }

  function ageText(metaValue) {
    if (!metaValue) return '';
    const ms = Number(metaValue.age_ms);
    if (!Number.isFinite(ms)) return 'earlier';
    const seconds = Math.max(0, Math.round(ms / 1000));
    if (seconds < 10) return 'just now';
    if (seconds < 60) return seconds + ' seconds ago';
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return minutes + ' minute' + (minutes === 1 ? '' : 's') + ' ago';
    const hours = Math.round(minutes / 60);
    if (hours < 24) return hours + ' hour' + (hours === 1 ? '' : 's') + ' ago';
    const days = Math.round(hours / 24);
    return days + ' day' + (days === 1 ? '' : 's') + ' ago';
  }

  function flushAll() {
    for (const key of [...tracked.keys()]) {
      const controller = tracked.get(key);
      if (!controller) continue;
      try { controller.flush(); }
      catch (error) { /* never block a page unload on a draft write */ }
    }
  }

  function flush(key) {
    const controller = tracked.get(key);
    if (controller) {
      try { controller.flush(); }
      catch (error) { /* ignore */ }
    }
  }

  function stop(key) {
    const controller = tracked.get(key);
    if (!controller) return;
    controller.stop();
  }

  function bindLifecycle() {
    if (lifecycleBound) return;
    lifecycleBound = true;
    const flushHidden = () => {
      if (document.visibilityState === 'hidden') flushAll();
    };
    window.addEventListener('pagehide', flushAll);
    window.addEventListener('beforeunload', flushAll);
    window.addEventListener('blur', flushAll);
    document.addEventListener('visibilitychange', flushHidden);
    document.addEventListener('freeze', flushAll);
  }

  function track(key, options = {}) {
    stop(key);
    bindLifecycle();

    const delay = Number(options.delay) > 0 ? Number(options.delay) : DEFAULT_DELAY;
    const getValue = typeof options.getValue === 'function' ? options.getValue : () => undefined;
    const blank = typeof options.isEmpty === 'function' ? options.isEmpty : isBlank;
    const unchanged = typeof options.isUnchanged === 'function' ? options.isUnchanged : () => false;
    const label = options.label || '';
    let timer = null;
    let active = true;
    let last = null;
    const existing = read(key);
    if (existing) {
      try { last = JSON.stringify(existing.value); }
      catch (error) { last = null; }
    }

    const write = force => {
      if (!active) return;
      clearTimeout(timer);
      timer = null;
      let value;
      try { value = getValue(); }
      catch (error) { return; }
      if (value === undefined) return;
      if (blank(value)) {
        clear(key);
        last = null;
        if (options.onSaved) options.onSaved(null);
        return;
      }
      if (unchanged(value)) {
        clear(key);
        last = null;
        if (options.onSaved) options.onSaved(null);
        return;
      }
      let serialized;
      try { serialized = JSON.stringify(value); }
      catch (error) { return; }
      if (!force && serialized === last) return;
      if (!store(key, value, label)) {
        if (options.onError) options.onError();
        return;
      }
      last = serialized;
      if (options.onSaved) options.onSaved(meta(key));
    };

    const schedule = () => {
      if (!active || timer) return;
      timer = setTimeout(() => { timer = null; write(false); }, delay);
    };

    const controller = {
      key,
      schedule,
      flush: () => write(true),
      clear: () => {
        clearTimeout(timer);
        timer = null;
        clear(key);
        last = null;
        if (options.onSaved) options.onSaved(null);
      },
      stop: () => {
        active = false;
        clearTimeout(timer);
        timer = null;
        if (tracked.get(key) === controller) tracked.delete(key);
      }
    };

    (options.elements || []).forEach(element => {
      if (!element) return;
      element.addEventListener('input', schedule);
      element.addEventListener('blur', () => write(true));
    });

    tracked.set(key, controller);
    return controller;
  }

  window.NoteDrafts = {
    read,
    meta,
    store,
    clear,
    list,
    track,
    flush,
    flushAll,
    stop,
    ageText,
    prefix: PREFIX
  };
})();

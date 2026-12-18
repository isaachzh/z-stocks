(() => {
  const el = id => document.getElementById(id);
  const file = el('csvFile'), panel = el('csvPreview'), info = el('csvInfo');
  const apply = el('csvApply'), cancel = el('csvCancel'), rows = el('csvRows');
  let generation = 0;
  let preview = null;
  function clear() {
    generation++;
    preview = null;
    apply.disabled = true;
    rows.replaceChildren();
    file.value = '';
    panel.hidden = true;
  }
  async function request(action, data) {
    const res = await fetch('/api/imported-portfolio/' + action, {
      method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(data)
    });
    const json = await res.json();
    if (!res.ok || json.error) throw new Error(json.error || 'Import failed. Please check your CSV.');
    return json;
  }
  function showChanges(result) {
    const {added, updated, removed, unchanged} = result.changes;
    info.textContent = [
      ...result.errors.map(e => 'Line ' + e.line + ' · ' + e.message),
      result.errors.length ? 'Fix the errors and choose your file again.' :
        added.length+' new · '+updated.length+' changed · '+removed.length+' removed · '+unchanged+' unchanged',
      result.skipped_zero_count ? result.skipped_zero_count + ' zero-quantity rows skipped' : '',
      !result.errors.length && !result.positions.length ? 'This export will clear all positions.' : '',
      'Your plan, watchlists, notes and deposit log stay unchanged.'
    ].filter(Boolean).join('\n');
    if (result.errors.length) return;
    const table = document.createElement('table');
    table.className = 'alloc';
    const labels = ['Ticker','Change','Currency','Quantity','Avg cost','Price','Value','Weight'];
    const header = table.createTHead().insertRow();
    labels.forEach(label => header.appendChild(document.createElement('th')).textContent = label);
    const body = table.createTBody();
    function addRow(p, state, old) {
      const tr = body.insertRow();
      const fmt = (v, key) => v == null ? '—' : v + (key === 'weight_pct' ? '%' : '');
      const values = ['quantity','average_cost','current_price','market_value','weight_pct'].map(key =>
        (old && old[key] !== p[key] ? fmt(old[key], key)+' → ' : '') + fmt(p[key], key));
      [p.symbol+' '+(p.name || ''),state,p.currency,...values].forEach((value,i) => {
        const td = tr.insertCell();
        td.dataset.l = labels[i];
        td.textContent = value;
      });
    }
    const key = p => p.symbol.toUpperCase()+' '+p.currency;
    const fresh = new Set(added.map(key));
    const changed = new Map(updated.map(pair => [key(pair.current), pair.previous]));
    removed.forEach(p => addRow(p, 'Remove'));
    for (const p of result.positions) {
      const old = changed.get(key(p));
      addRow(p, old ? 'Update' : fresh.has(key(p)) ? 'Add' : 'Unchanged', old);
    }
    rows.replaceChildren(table);
  }
  cancel.onclick = clear;
  file.onchange = async () => {
    const source = file.files[0];
    if (!source) return;
    clear();
    const id = generation;
    panel.hidden = false;
    info.textContent = 'Reading your positions…';
    try {
      if (source.size > 512*1024) throw new Error('Choose a file up to 512 KiB.');
      const csv = new TextDecoder('utf-8', {fatal:true}).decode(await source.arrayBuffer());
      const result = await request('preview', {csv});
      if (generation !== id) return;
      showChanges(result);
      if (result.errors.length) return;
      preview = {csv,expected_revision:result.revision};
      apply.disabled = false;
    } catch (err) {
      if (generation === id) info.textContent = err.message;
    }
  };
  apply.onclick = async () => {
    if (!preview) return;
    if (anyDirty()) {
      info.textContent = 'Save or discard your allocation edits before applying this import.';
      return;
    }
    file.disabled = cancel.disabled = apply.disabled = true;
    try {
      await request('commit', preview);
      location.reload();
    } catch (err) {
      info.textContent = err.message;
      file.disabled = cancel.disabled = false;
    }
  };
})();

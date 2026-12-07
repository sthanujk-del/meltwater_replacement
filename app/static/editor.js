// Boolean search editor: syntax highlight overlay, debounced live validation, diff, save.
(function(){
  const ta = document.getElementById('q'), hl = document.getElementById('hl');
  const statusEl = document.getElementById('status'), diffEl = document.getElementById('diff');
  const prevEl = document.getElementById('preview'), diffPrev = document.getElementById('diffpreview');
  const saveBtn = document.getElementById('save'), savedEl = document.getElementById('saved');
  let marks = {err: null, warns: []}, timer = null, seq = 0;

  // Server positions count Unicode code points; JS strings index UTF-16 units (emoji take two).
  const cpTo16 = (text, cp) => { let i = 0, n = 0; while (n < cp && i < text.length){ const c = text.charCodeAt(i); i += (c >= 0xD800 && c <= 0xDBFF) ? 2 : 1; n++; } return i; };
  const esc = s => s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  const TOKEN = /(!![\s\S]*?!!)|("[^"\n]*"|[“”][^"“”\n]*["“”])|\b(caseSensitive|country|sourceID|language):|\b(AND|OR|NOT)\b|\b(NEAR\/\d+)\b|([()])/gi;

  function highlight(text){
    // Build per-character class list for error / warning marks, then tokenise.
    let out = '', last = 0, m;
    const warnAt = new Set(marks.warns), errAt = marks.err;
    const wrapMarks = (chunk, offset) => {
      if (errAt == null && !warnAt.size) return esc(chunk);
      let s = '';
      for (let i = 0; i < chunk.length; i++){
        const pos = offset + i, ch = esc(chunk[i]);
        if (pos === errAt) s += `<span class="hl-err">${ch}</span>`;
        else s += ch;
      }
      return s;
    };
    TOKEN.lastIndex = 0;
    while ((m = TOKEN.exec(text))){
      out += wrapMarks(text.slice(last, m.index), last);
      const t = m[0];
      let cls = m[1] ? 'hl-cm' : m[2] ? 'hl-ph' : m[3] ? 'hl-field' : m[4] ? 'hl-op' : m[5] ? 'hl-near' : 'hl-paren';
      const extra = (warnAt.has(m.index) ? ' hl-warn' : '') + (m.index === errAt ? ' hl-err' : '');
      out += `<span class="${cls}${extra}">${esc(t)}</span>`;
      last = m.index + t.length;
    }
    out += wrapMarks(text.slice(last), last);
    hl.innerHTML = out + '\n';
  }

  function sync(){ hl.scrollTop = ta.scrollTop; hl.scrollLeft = ta.scrollLeft; }
  ta.addEventListener('scroll', sync);

  function jumpTo(pos){ ta.focus(); ta.setSelectionRange(pos, pos + 1);
    const before = ta.value.slice(0, pos).split('\n').length; ta.scrollTop = Math.max(0, (before - 5) * 20); sync(); }

  function li(r){ return `<li><a href="${r.url}" target="_blank">${esc(r.title || '(untitled)')}</a> <span class="muted">· ${esc(r.outlet || '')} · ${r.date}${r.platform !== 'web' ? ' · ' + r.platform : ''}${r.sample ? ' · <span class="pill sample">SAMPLE</span>' : ''}</span></li>`; }

  async function check(){
    const my = ++seq, text = ta.value;
    statusEl.className = 'status'; statusEl.textContent = 'Checking…';
    const t0 = performance.now();
    const res = await fetch(`/searches/${SEARCH_ID}/check`, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({query_text: text})});
    if (my !== seq) return;
    const d = await res.json();
    const ms = Math.round(performance.now() - t0);
    marks = {err: d.error ? cpTo16(text, d.error.position) : null, warns: d.warnings.map(w => cpTo16(text, w.position))};
    highlight(text);
    if (!d.ok){
      statusEl.className = 'status err';
      statusEl.innerHTML = `<b>Syntax error:</b> ${esc(d.error.message)} <a href="#" data-pos="${d.error.position}">(character ${d.error.position})</a>`;
      saveBtn.disabled = true; diffEl.textContent = '–'; prevEl.innerHTML = ''; diffPrev.innerHTML = '';
    } else {
      statusEl.className = 'status ok';
      let html = `<b>Valid.</b> Matches <b>${d.count}</b> stored items <span class="muted small">(${ms} ms)</span>`;
      if (d.warnings.length){
        html += `<div class="small" style="margin-top:6px"><b>${d.warnings.length} warning${d.warnings.length > 1 ? 's' : ''}</b> (click to jump)</div><ul class="warnlist">` +
          d.warnings.map(w => `<li data-pos="${w.position}">${esc(w.message)} <span class="muted">@${w.position}</span></li>`).join('') + '</ul>';
      }
      statusEl.innerHTML = html;
      const changed = text !== SAVED;
      saveBtn.disabled = !changed;
      diffEl.innerHTML = changed
        ? `<span class="diff-add">+${d.added} added</span> · <span class="diff-rem">−${d.removed} removed</span> <span class="muted">(${d.saved_count} → ${d.count})</span>`
        : '<span class="muted">No unsaved changes.</span>';
      diffPrev.innerHTML = changed ? d.added_preview.map(r => li(r).replace('<li>', '<li><span class="diff-add">+</span> ')).join('') +
        d.removed_preview.map(r => li(r).replace('<li>', '<li><span class="diff-rem">−</span> ')).join('') : '';
      prevEl.innerHTML = d.preview.map(li).join('') || '<li class="muted">No matches.</li>';
    }
  }

  statusEl.addEventListener('click', e => { const p = e.target.closest('[data-pos]'); if (p){ e.preventDefault(); jumpTo(cpTo16(ta.value, +p.dataset.pos)); } });
  ta.addEventListener('input', () => { highlight(ta.value); clearTimeout(timer); timer = setTimeout(check, 400); });
  ta.addEventListener('keydown', e => { if (e.key === 'Tab'){ e.preventDefault(); document.execCommand('insertText', false, '  '); } });
  document.getElementById('reset').addEventListener('click', () => { ta.value = SAVED; highlight(SAVED); check(); });
  saveBtn.addEventListener('click', async () => {
    saveBtn.disabled = true; saveBtn.textContent = 'Saving…';
    const res = await fetch(`/searches/${SEARCH_ID}/save`, {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({query_text: ta.value, note: document.getElementById('note').value})});
    const d = await res.json();
    if (d.ok){ savedEl.innerHTML = `<span class="diff-add">Saved v${d.version}: +${d.added} added, −${d.removed} removed.</span> Reloading…`; setTimeout(() => location.reload(), 900); }
    else { savedEl.innerHTML = `<span class="diff-rem">${esc(d.error.message)}</span>`; saveBtn.disabled = false; saveBtn.textContent = 'Save'; }
  });
  highlight(ta.value); check();
})();

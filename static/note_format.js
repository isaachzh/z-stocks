(() => {
  const colors = {
    red: '#B42318', orange: '#B54708', green: '#067647', blue: '#175CD3', purple: '#6941C6'
  };
  let savedRange = null;

  function makeCheckbox(checked) {
    const box = document.createElement('span');
    box.textContent = checked ? '☑ ' : '☐ ';
    box.setAttribute('data-note-checkbox', '');
    box.contentEditable = 'false';
    return box;
  }

  function richEditor(toolbar) {
    const next = toolbar?.nextElementSibling;
    return next?.matches('[contenteditable="true"]') ? next : null;
  }

  function splitTableRow(line) {
    let text = line.trim();
    if (text.startsWith('|')) text = text.slice(1);
    if (text.endsWith('|') && !text.endsWith('\\|')) text = text.slice(0, -1);
    const cells = [];
    let cell = '';
    for (let i = 0; i < text.length; i++) {
      if (text[i] === '\\' && text[i + 1] === '|') { cell += '|'; i++; }
      else if (text[i] === '|') { cells.push(cell.trim()); cell = ''; }
      else cell += text[i];
    }
    cells.push(cell.trim());
    return cells;
  }

  function tableDivider(line) {
    const cells = splitTableRow(line);
    return cells.length >= 2 && cells.every(cell => /^:?-{3,}:?$/.test(cell))
      ? cells.map(cell => cell.startsWith(':') && cell.endsWith(':') ? 'center'
        : cell.endsWith(':') ? 'right' : cell.startsWith(':') ? 'left' : '')
      : null;
  }

  function makeTable(headers, alignments, rows) {
    const table = document.createElement('table');
    table.dataset.noteTable = '1';
    const head = table.createTHead().insertRow();
    headers.forEach((value, index) => {
      const header = document.createElement('th');
      head.append(header);
      if (alignments[index]) header.style.textAlign = alignments[index];
      appendInline(header, value);
    });
    const body = table.createTBody();
    rows.forEach(values => {
      const row = body.insertRow();
      headers.forEach((_, index) => {
        const cell = row.insertCell();
        if (alignments[index]) cell.style.textAlign = alignments[index];
        appendInline(cell, values[index] || '');
      });
    });
    if (!rows.length) {
      const row = body.insertRow();
      headers.forEach((_, index) => {
        const cell = row.insertCell();
        if (alignments[index]) cell.style.textAlign = alignments[index];
      });
    }
    return table;
  }

  function appendInline(parent, source) {
    const token = /(\*\*|==|\[\[(?:red|orange|green|blue|purple|u)\]\]|\[\[\/(?:color|u)\]\])/g;
    const stack = [{node: parent, kind: ''}];
    let cursor = 0;
    // A marker only opens when its closer comes later; otherwise it is literal text. Before
    // 2026-11-26 "EPS == 3" opened a highlight and every save appended a stray "==".
    const matches = [...source.matchAll(token)];
    const closerOf = marker => marker === '**' || marker === '==' ? marker
      : marker === '[[u]]' ? '[[/u]]' : marker.startsWith('[[/') ? null : '[[/color]]';
    const hasCloser = (k, marker) => matches.slice(k + 1).some(m => m[0] === closerOf(marker));
    for (const [k, match] of matches.entries()) {
      if (match.index > cursor) stack.at(-1).node.append(document.createTextNode(source.slice(cursor, match.index)));
      const marker = match[0];
      const top = stack.at(-1);
      const closes = (marker === '**' && top.kind === 'bold') || (marker === '==' && top.kind === 'highlight') || (marker === '[[/color]]' && top.kind === 'color') || (marker === '[[/u]]' && top.kind === 'underline');
      if (closes) stack.pop();
      else if (!hasCloser(k, marker)) top.node.append(document.createTextNode(marker));
      else {
        const node = marker === '**' ? document.createElement('strong')
          : marker === '==' ? document.createElement('mark')
          : marker === '[[/color]]' || marker === '[[/u]]' ? null
          : marker === '[[u]]' ? document.createElement('u')
          : document.createElement('span');
        if (node) {
          let kind;
          if (marker === '**') kind = 'bold';
          else if (marker === '==') kind = 'highlight';
          else if (marker === '[[u]]') kind = 'underline';
          else {
            kind = 'color';
            const color = marker.slice(2, -2);
            node.className = `note-color-${color}`;
          }
          top.node.append(node);
          stack.push({node, kind});
        } else top.node.append(document.createTextNode(marker));
      }
      cursor = match.index + marker.length;
    }
    if (cursor < source.length) stack.at(-1).node.append(document.createTextNode(source.slice(cursor)));
  }

  function fromStoredText(editor, source) {
    editor.replaceChildren();
    const lines = String(source || '').split('\n');
    let listStack = [];
    for (let index = 0; index < lines.length; index++) {
      const line = lines[index];
      const divider = lines[index + 1] ? tableDivider(lines[index + 1]) : null;
      if (line.includes('|') && divider) {
        const headers = splitTableRow(line);
        if (headers.length === divider.length) {
          listStack = [];
          const rows = [];
          let rowIndex = index + 2;
          while (rowIndex < lines.length && lines[rowIndex].includes('|')) {
            const row = splitTableRow(lines[rowIndex]);
            if (row.length !== headers.length) break;
            rows.push(row);
            rowIndex++;
          }
          editor.append(makeTable(headers, divider, rows));
          index = rowIndex - 1;
          continue;
        }
      }
      const heading = line.match(/^\s{0,3}(#{1,6})\s+(.*)$/);
      if (heading) {
        listStack = [];
        const node = document.createElement('h4');
        node.dataset.noteHeadingLevel = String(heading[1].length);
        appendInline(node, heading[2]);
        editor.append(node);
        continue;
      }
      const match = line.match(/^(\s*)(?:(-\s+\[([ xX])\])|(\d+\.)|([-*]))\s+(.*)$/);
      if (match) {
        const indent = match[1].replace(/\t/g, '    ').length;
        const kind = match[4] ? 'ol' : 'ul';
        while (listStack.length && indent < listStack.at(-1).indent) listStack.pop();
        if (listStack.length && indent === listStack.at(-1).indent && kind !== listStack.at(-1).kind) listStack.pop();
        let current = listStack.at(-1);
        if (!current || indent > current.indent) {
          const list = document.createElement(kind);
          if (kind === 'ol' && parseInt(match[4], 10) > 1) list.start = parseInt(match[4], 10);
          if (current?.lastItem) current.lastItem.append(list);
          else editor.append(list);
          current = {indent, kind, list, lastItem:null};
          listStack.push(current);
        }
        const item = document.createElement('li');
        const body = match[6] || '';
        if (match[2]) {
          item.append(makeCheckbox(match[3].toLowerCase() === 'x'));
        }
        appendInline(item, body);
        current.list.append(item);
        current.lastItem = item;
      } else {
        listStack = [];
        const paragraph = document.createElement('div');
        appendInline(paragraph, line);
        editor.append(paragraph);
      }
    }
    if (!editor.childNodes.length) editor.append(document.createElement('div'));
  }

  function inlineText(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName;
    const body = [...node.childNodes].map(inlineText).join('');
    if (tag === 'BR') return '\n';
    if (tag === 'DIV' || tag === 'P') return body + '\n';
    if (tag === 'MARK') return body.trim() ? `==${body}==` : '';
    if (tag === 'U') return body.trim() ? `[[u]]${body}[[/u]]` : '';
    if (tag === 'SPAN' || tag === 'FONT') {
      const colorClass = [...node.classList].find(name => name.startsWith('note-color-'));
      if (colorClass && Object.hasOwn(colors, colorClass.slice(11))) {
        return body.trim() ? `[[${colorClass.slice(11)}]]${body}[[/color]]` : '';
      }
    }
    const color = (node.style?.color || node.getAttribute('color') || '').toLowerCase();
    const colorName = Object.entries(colors).find(([, hex]) => hex.toLowerCase() === color)?.[0];
    let formatted = colorName ? `[[${colorName}]]${body}[[/color]]` : body;
    const background = (node.style?.backgroundColor || '').toLowerCase();
    if (background === 'rgb(254, 240, 199)' || background === '#fef0c7') formatted = `==${formatted}==`;
    if ((tag === 'B' || tag === 'STRONG') && formatted.trim()) formatted = `**${formatted}**`;
    return formatted;
  }

  function serializeList(list, indent = 0) {
    const lines = [];
    const ordered = list.tagName === 'OL';
    let index = -1;
    [...list.children].forEach(item => {
      if (item.tagName === 'UL' || item.tagName === 'OL') { lines.push(...serializeList(item, indent + 2)); return; }
      if (item.tagName !== 'LI') return;
      index++;
      const checkbox = [...item.children].find(child => child.hasAttribute('data-note-checkbox'));
      const nested = [...item.children].filter(child => child.tagName === 'UL' || child.tagName === 'OL');
      const body = [...item.childNodes]
        .filter(node => node !== checkbox && !(node.nodeType === Node.ELEMENT_NODE && ['UL','OL'].includes(node.tagName)))
        .map(inlineText).join('').replace(/\n+$/, '');
      const prefix = checkbox
        ? `- [${checkbox.textContent.includes('☑') ? 'x' : ' '}] `
        : ordered ? `${(list.start || 1) + index}. ` : '- ';
      lines.push(`${' '.repeat(indent)}${prefix}${body}`);
      nested.forEach(child => lines.push(...serializeList(child, indent + 2)));
    });
    return lines;
  }

  function serializeBlock(node) {
    if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    const tag = node.tagName;
    if (tag === 'TABLE') {
      const rows = [...node.rows];
      if (!rows.length) return '';
      const cells = row => [...row.cells].map(cell => inlineText(cell).replace(/\n+$/, '').replace(/\|/g, '\\|'));
      const headers = cells(rows[0]);
      const align = [...rows[0].cells].map(cell => cell.style.textAlign || '');
      const divider = align.map(value => value === 'center' ? ':---:' : value === 'right' ? '---:' : value === 'left' ? ':---' : '---');
      const format = values => `| ${values.join(' | ')} |`;
      return [format(headers), format(divider), ...rows.slice(1).map(row => format(cells(row)))].join('\n');
    }
    if (tag === 'UL' || tag === 'OL') return serializeList(node).join('\n');
    if (/^H[1-6]$/.test(tag)) {
      const level = Math.max(1, Math.min(6, Number(node.dataset.noteHeadingLevel) || Number(tag[1])));
      return `${'#'.repeat(level)} ${inlineText(node).replace(/\n+$/, '')}`;
    }
    if (tag === 'DIV' || tag === 'P') {
      const blocks = [];
      let inline = [];
      const flushInline = () => {
        if (!inline.length) return;
        const value = inline.map(inlineText).join('').replace(/\n+$/, '');
        if (value.trim()) blocks.push(value);
        inline = [];
      };
      for (const child of node.childNodes) {
        if (child.nodeType === Node.ELEMENT_NODE
            && (child.tagName === 'DIV' || child.tagName === 'P'
                || child.tagName === 'UL' || child.tagName === 'OL' || child.tagName === 'TABLE'
                || /^H[1-6]$/.test(child.tagName))) {
          flushInline();
          blocks.push(serializeBlock(child));
        } else inline.push(child);
      }
      flushInline();
      return blocks.join('\n');
    }
    return inlineText(node).replace(/\n+$/, '');
  }

  function serialize(editor) {
    return [...editor.childNodes].map(serializeBlock).join('\n').trimEnd();
  }

  function initEditor(editor, source) {
    if (!editor || editor.dataset.noteReady) return;
    editor.dataset.noteReady = '1';
    fromStoredText(editor, source);
    editor.addEventListener('input', () => {
      const form = editor.closest('form');
      form?.dispatchEvent(new Event('notecontentchange', {bubbles: true}));
    });
    editor.addEventListener('paste', event => pasteClean(editor, event));
    editor.addEventListener('input', event => markdownShortcut(editor, event));
    editor.addEventListener('keydown', event => {
      // Italic can't be stored in a note, so don't show it (it used to vanish on save).
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'i') { event.preventDefault(); return; }
      if (event.key !== 'Tab') return;
      const anchor = window.getSelection()?.anchorNode;
      const from = anchor?.nodeType === Node.ELEMENT_NODE ? anchor : anchor?.parentElement;
      const cell = from?.closest('td,th');
      if (!cell || !editor.contains(cell)) {
        // Notion-style: Tab / Shift+Tab nests a list item; elsewhere Tab keeps its normal job.
        const item = from?.closest('li');
        if (item && editor.contains(item)) {
          event.preventDefault();
          document.execCommand(event.shiftKey ? 'outdent' : 'indent');
          editor.dispatchEvent(new Event('input', {bubbles: true}));
        }
        return;
      }
      const table = cell.closest('table');
      const cells = [...table.querySelectorAll('th,td')];
      let next = cells.indexOf(cell) + (event.shiftKey ? -1 : 1);
      if (!event.shiftKey && next >= cells.length) {
        const row = table.tBodies[0]?.insertRow();
        if (!row) return;
        const columns = table.tHead.rows[0].cells.length;
        for (let i = 0; i < columns; i++) row.insertCell();
        next = cells.length;
      } else if (next < 0) return;
      event.preventDefault();
      const targetCell = table.querySelectorAll('th,td')[next];
      targetCell.focus?.();
      const range = document.createRange();
      range.selectNodeContents(targetCell);
      range.collapse(false);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    });
  }

  // ── Paste (2026-11-26): everything pasted becomes the formatting a note can store, so what you
  // see is what saves. Before, pasted italic/links/fonts/colours showed up and then silently
  // vanished on save, and pasted **markdown** stayed raw until a reload.
  const BLOCK_TAGS = /^(SECTION|ARTICLE|BLOCKQUOTE|MAIN|HEADER|FOOTER|FIGURE|FIGCAPTION|PRE|ASIDE|NAV|ADDRESS|DD|DT|DL|CENTER|LI)$/;

  function htmlToNoteText(html) {
    const body = new DOMParser().parseFromString(html, 'text/html').body;
    body.querySelectorAll('script,style,meta,link,title,img,picture,svg,video,audio,iframe,object,canvas,button,select,textarea,input:not([type=checkbox])')
      .forEach(node => node.remove());
    body.querySelectorAll('input[type=checkbox]').forEach(box => {
      box.replaceWith(makeCheckbox(box.checked));
    });
    [...body.querySelectorAll('*')].forEach(node => {
      const weight = node.style?.fontWeight;
      const heavy = weight === 'bold' || weight === 'bolder' || Number(weight) >= 600;
      const light = weight === 'normal' || weight === 'lighter' || (Number(weight) > 0 && Number(weight) < 600);
      let swap = null;
      if ((node.tagName === 'B' || node.tagName === 'STRONG') && light) swap = 'span';   // Google Docs wraps all in <b style=normal>
      else if (node.tagName === 'SPAN' && heavy) swap = 'strong';
      else if (BLOCK_TAGS.test(node.tagName) && !(node.tagName === 'LI' && node.parentElement?.closest('ul,ol'))) swap = 'div';
      if (swap) {
        const copy = document.createElement(swap);
        if (swap !== 'div') copy.style.cssText = node.style.cssText.replace(/font-weight:[^;]*;?/i, '');
        copy.className = node.className;
        copy.append(...node.childNodes);
        node.replaceWith(copy);
      }
    });
    // HTML whitespace is not text: collapse runs, drop indentation between blocks.
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    texts.forEach(text => {
      if (!text.nodeValue.trim() && /\n/.test(text.nodeValue)) text.remove();
      else text.nodeValue = text.nodeValue.replace(/[\s ]+/g, ' ');
    });
    const wrapper = document.createElement('div');
    wrapper.append(...body.childNodes);
    return serializeBlock(wrapper).split('\n')
      .map(line => line.replace(/^ (?=\S)/, '').replace(/ +$/, '')).join('\n');
  }

  function pasteClean(editor, event) {
    const data = event.clipboardData;
    if (!data) return;
    const html = data.getData('text/html');
    const plain = data.getData('text/plain');
    event.preventDefault();                       // images/files: nothing a note can keep
    const text = (html ? htmlToNoteText(html) : plain.replace(/\r\n?/g, '\n')).replace(/^\n+|\n+$/g, '');
    if (!text.trim()) return;
    const host = document.createElement('div');
    fromStoredText(host, text);
    const only = host.childNodes.length === 1 && host.firstChild.tagName === 'DIV' ? host.firstChild : null;
    // One line pastes inline (mid-sentence stays one line); insertHTML keeps Ctrl+Z working.
    if (!document.execCommand('insertHTML', false, only ? only.innerHTML : host.innerHTML)) {
      const selection = window.getSelection();
      const range = selection?.rangeCount ? selection.getRangeAt(0) : null;
      if (!range || !editor.contains(range.commonAncestorContainer)) editor.append(...host.childNodes);
      else {
        range.deleteContents();
        const fragment = document.createDocumentFragment();
        fragment.append(...(only ? only.childNodes : host.childNodes));
        const last = fragment.lastChild;
        range.insertNode(fragment);
        if (last) { range.setStartAfter(last); range.collapse(true); selection.removeAllRanges(); selection.addRange(range); }
      }
    }
    editor.dispatchEvent(new Event('input', {bubbles: true}));
  }

  // ── Notion-style shortcuts: at the start of a line, "- " or "* " = bullet, "1. " = numbered,
  // "[] " = checkbox, "# " / "## " / "### " = heading. Uses the input event, so it also works on
  // Android keyboards (their keydown says "Unidentified").
  function markdownShortcut(editor, event) {
    if (event.inputType !== 'insertText' || event.data !== ' ') return;
    const selection = window.getSelection();
    if (!selection?.isCollapsed || !selection.anchorNode) return;
    let block = selection.anchorNode;
    if (block.nodeType === Node.TEXT_NODE && block.parentNode === editor) {   // typed straight into the editor
      const line = document.createElement('div');
      block.replaceWith(line);
      line.append(block);
    }
    block = (block.nodeType === Node.ELEMENT_NODE ? block : block.parentElement)?.closest('div,li,td,th,h1,h2,h3,h4,h5,h6');
    if (!block || block === editor || !editor.contains(block) || block.tagName !== 'DIV') return;
    const trigger = block.textContent.replace(/ /g, ' ').match(/^(-|\*|1\.|\[ ?\]|#{1,3}) $/);
    if (!trigger) return;
    block.replaceChildren(document.createElement('br'));
    const caret = document.createRange();
    caret.setStart(block, 0);
    caret.collapse(true);
    selection.removeAllRanges();
    selection.addRange(caret);
    const kind = trigger[1];
    const at = () => {
      const node = window.getSelection()?.anchorNode;
      return node?.nodeType === Node.ELEMENT_NODE ? node : node?.parentElement;
    };
    if (kind.startsWith('#')) {
      document.execCommand('formatBlock', false, 'h4');
      const h4 = at()?.closest('h4');
      if (h4) h4.dataset.noteHeadingLevel = String(kind.length);
    } else if (kind === '1.') document.execCommand('insertOrderedList');
    else {
      document.execCommand('insertUnorderedList');
      const item = kind.startsWith('[') ? at()?.closest('li') : null;
      if (item && !item.querySelector('[data-note-checkbox]')) {
        const box = makeCheckbox(false);
        item.prepend(box);
        const after = document.createRange();
        after.setStartAfter(box);
        after.collapse(true);
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(after);
      }
    }
    editor.dispatchEvent(new Event('input', {bubbles: true}));
  }

  function setValue(editor, source) {
    if (!editor) return;
    editor.dataset.noteReady = '1';
    fromStoredText(editor, source);
  }
  function getValue(editor) { return serialize(editor); }
  function getHtml(source) {
    const temporary = document.createElement('div');
    fromStoredText(temporary, source);
    return temporary.innerHTML;
  }

  function insertTable(editor) {
    const table = makeTable(['Column 1', 'Column 2', 'Column 3'], ['', '', ''], [['', '', '']]);
    if (!editor.textContent.trim() && !editor.querySelector('table')) {
      editor.replaceChildren();
      savedRange = null;
    }
    const selection = window.getSelection();
    let range = selection?.rangeCount ? selection.getRangeAt(0) : null;
    if (!range || !editor.contains(range.commonAncestorContainer)) {
      range = document.createRange();
      range.selectNodeContents(editor);
      range.collapse(false);
    }
    range.deleteContents();
    range.insertNode(table);
    if (!table.nextSibling) {
      const paragraph = document.createElement('div');
      paragraph.append(document.createElement('br'));
      table.after(paragraph);
    }
    const firstCell = table.tBodies[0].rows[0].cells[0];
    const caret = document.createRange();
    caret.selectNodeContents(firstCell);
    caret.collapse(true);
    selection.removeAllRanges();
    selection.addRange(caret);
    editor.dispatchEvent(new Event('input', {bubbles: true}));
  }

  function cleanEmptyBoldArtifacts() {
    let previousArtifact = false;
    document.querySelectorAll('.thesis-readable p').forEach(paragraph => {
      if (paragraph.textContent.trim() === '****') {
        if (previousArtifact) paragraph.remove();
        else {
          paragraph.classList.add('note-spacer');
          paragraph.replaceChildren(document.createElement('br'));
        }
        previousArtifact = true;
      } else previousArtifact = false;
    });
  }

  function enhanceRenderedTables() {
    document.querySelectorAll('.thesis-readable').forEach(container => {
      const nodes = [...container.children];
      for (let index = 0; index < nodes.length - 1; index++) {
        if (nodes[index].tagName !== 'P' || nodes[index + 1].tagName !== 'P') continue;
        const header = nodes[index].textContent;
        const alignments = tableDivider(nodes[index + 1].textContent);
        const headers = splitTableRow(header);
        if (!header.includes('|') || !alignments || headers.length !== alignments.length) continue;
        const markdown = [header, nodes[index + 1].textContent];
        let end = index + 2;
        while (end < nodes.length && nodes[end].tagName === 'P' && nodes[end].textContent.includes('|')) {
          const row = splitTableRow(nodes[end].textContent);
          if (row.length !== headers.length) break;
          markdown.push(nodes[end].textContent);
          end++;
        }
        const parsed = document.createElement('div');
        fromStoredText(parsed, markdown.join('\n'));
        const table = parsed.firstElementChild;
        if (!table?.matches('table')) continue;
        const wrapper = document.createElement('div');
        wrapper.className = 'note-table-wrap';
        table.className = 'note-table';
        wrapper.append(table);
        nodes[index].replaceWith(wrapper);
        nodes.slice(index + 1, end).forEach(node => node.remove());
        index = end - 1;
      }
    });
  }
  enhanceRenderedTables();
  cleanEmptyBoldArtifacts();

  document.addEventListener('pointerdown', event => {
    const button = event.target.closest('[data-note-format]');
    const toolbar = button?.closest('.note-format-toolbar');
    const editor = richEditor(toolbar);
    const selection = window.getSelection();
    if (editor && selection?.rangeCount && editor.contains(selection.getRangeAt(0).commonAncestorContainer)) {
      savedRange = selection.getRangeAt(0).cloneRange();
    } else savedRange = null;
  });
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-note-format]');
    if (!button) return;
    const editor = richEditor(button.closest('.note-format-toolbar'));
    if (!editor) return;
    editor.focus();
    const selection = window.getSelection();
    if (savedRange) {
      selection.removeAllRanges();
      selection.addRange(savedRange);
      savedRange = null;
    }
    const kind = button.dataset.noteFormat;
    if (kind === 'table') insertTable(editor);
    else if (kind === 'bold') document.execCommand('bold');
    else if (kind === 'underline') document.execCommand('underline');
    else if (kind === 'highlight') document.execCommand('hiliteColor', false, '#FEF0C7');
    else if (kind === 'color' && Object.hasOwn(colors, button.dataset.color)) document.execCommand('foreColor', false, colors[button.dataset.color]);
    else if (kind === 'bullet') document.execCommand('insertUnorderedList');
    else if (kind === 'number') document.execCommand('insertOrderedList');
    else if (kind === 'check') {
      document.execCommand('insertUnorderedList');
      const current = window.getSelection()?.anchorNode?.parentElement?.closest('li');
      if (current && !current.querySelector('[data-note-checkbox]')) {
        current.prepend(makeCheckbox(false));
      }
    }
    editor.dispatchEvent(new Event('input', {bubbles: true}));
  });

  window.NoteFormat = {initEditor, setValue, getValue, getHtml};
})();

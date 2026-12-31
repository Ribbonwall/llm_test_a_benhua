const $ = selector => document.querySelector(selector);
const form = $('#parse'), file = $('#file'), submit = $('#submit');
const photo = $('#photo'), viewport = $('#viewport'), cards = $('#cards');
const dialog = $('dialog'), jsonCode = $('dialog code'), statusLine = $('#status');
const model = $('#model'), effort = $('#effort');
const pipeline = $('#pipeline'), hybrid = $('#hybrid'), teach = $('#teach');
const questionBox = $('#questionBox'), questionNav = $('#questionNav');
const paddleLabels = new Map([
  ['paddle-layout', 'Paddle · 版面分析 + OCR'],
  ['paddle-cpu', 'Paddle · 文字基线'],
]);
const effortLabels = {low: '低 · Low', medium: '中 · Medium', high: '高 · High', xhigh: '超高 · XHigh', ultra: '极高 · Ultra'};
let paddleBeforeHybrid = '';
let efforts = {}, defaultModel = '', upload = null, busy = false, zoom = 1;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function actionButton(className, text, onClick) {
  const element = node('button', className, text);
  element.type = 'button';
  element.onclick = onClick;
  return element;
}

function defaultEffort(name) {
  const levels = efforts[name] || [];
  return name === 'gpt-6.3-astra' && levels.includes('high') ? 'high' : levels.at(-1);
}

function completionSettings() {
  if (paddleLabels.has(model.value)) return {model: defaultModel, effort: defaultEffort(defaultModel)};
  return {model: model.value, effort: effort.value};
}

function updateControls() {
  const paddle = paddleLabels.has(model.value);
  hybrid.disabled = busy || pipeline.hidden;
  $('#teaching').hidden = !hybrid.checked;
  teach.disabled = busy || !hybrid.checked;
  submit.disabled = busy || !upload || !model.value;
  model.disabled = busy || !model.value;
  effort.disabled = $('fieldset').disabled = busy || paddle || !model.value;
  const settings = completionSettings();
  for (const label of document.querySelectorAll('.completion-settings')) {
    label.textContent = settings.model ? `联网补全 · ${settings.model} / ${settings.effort} · 另计费` : '补全模型暂不可用';
  }
  for (const action of document.querySelectorAll('#cards button, #cards select, #questionNav button')) {
    action.disabled = busy || (action.classList.contains('enrich') && !settings.model);
  }
}

function resetEffort() {
  const paddle = paddleLabels.has(model.value);
  const levels = paddle ? ['low'] : efforts[model.value] || [];
  effort.replaceChildren();
  for (const level of levels) {
    const option = node('option', '', paddle ? '不适用' : effortLabels[level] || level);
    option.value = level;
    effort.append(option);
  }
  effort.value = paddle ? 'low' : defaultEffort(model.value) || '';
  updateControls();
}
model.onchange = () => {
  paddleBeforeHybrid = '';
  if (paddleLabels.has(model.value)) hybrid.checked = false;
  resetEffort();
};
hybrid.onchange = () => {
  if (hybrid.checked && paddleLabels.has(model.value)) {
    paddleBeforeHybrid = model.value;
    model.value = defaultModel || model.children[0].value;
    resetEffort();
  } else if (!hybrid.checked && paddleBeforeHybrid) {
    model.value = paddleBeforeHybrid;
    paddleBeforeHybrid = '';
    resetEffort();
  } else updateControls();
};
effort.onchange = updateControls;

async function methods() {
  paddleBeforeHybrid = '';
  pipeline.hidden = true;
  hybrid.checked = false;
  teach.checked = true;
  try {
    const response = await fetch('/api/methods');
    if (!response.ok) throw new Error();
    const data = await response.json();
    efforts = data.efforts || {};
    const names = data.models.filter(name => efforts[name]?.length);
    pipeline.hidden = data.hybrid !== true || !names.length;
    if (data.layout) names.push('paddle-layout');
    if (data.cpu) names.push('paddle-cpu');
    if (!names.length) throw new Error();
    defaultModel = efforts[data.default_model]?.length ? data.default_model : '';
    model.replaceChildren();
    for (const name of names) {
      const option = node('option', '', paddleLabels.get(name) || name);
      option.value = name;
      model.append(option);
    }
    model.value = names.includes(defaultModel) ? defaultModel : names[0];
  } catch {
    const option = node('option', '', '读取失败，请刷新');
    option.value = '';
    model.replaceChildren(option);
  }
  resetEffort();
}

function fit(scale) {
  zoom = scale;
  const width = Math.min(viewport.clientWidth - 40,
    (viewport.clientHeight - 40) * photo.naturalWidth / photo.naturalHeight);
  photo.style.width = `${width * zoom}px`;
  $('#fit').textContent = zoom === 1 ? '适应' : `${zoom * 100}%`;
  $('#minus').disabled = zoom <= 0.5;
  $('#plus').disabled = zoom >= 4;
  if (!crop) centerQuestion();
}
new ResizeObserver(() => { if (!viewport.hidden) fit(zoom); }).observe(viewport);
$('#minus').onclick = () => fit(zoom - 0.5);
$('#plus').onclick = () => fit(zoom + 0.5);
$('#fit').onclick = () => fit(1);

function lock(value) {
  busy = value;
  updateControls();
  file.disabled = $('#change').disabled = busy;
  for (const button of $('#samples').children) button.disabled = busy;
}

function note(text, kind = '') {
  statusLine.textContent = text;
  statusLine.className = kind;
}

const formulaWidths = new ResizeObserver(entries => {
  for (const {target} of entries) {
    if (target.scrollWidth > target.clientWidth) target.tabIndex = 0;
    else target.removeAttribute('tabindex');
  }
});

function reset(title, help) {
  formulaWidths.disconnect();
  cards.replaceChildren();
  questionNav.replaceChildren();
  questionNav.hidden = questionBox.hidden = true;
  cards.hidden = $('#json').disabled = true;
  $('#blank').hidden = false;
  $('#title').textContent = title;
  $('#help').textContent = help;
  jsonCode.textContent = '';
  $('#usage').hidden = true;
  $('#usageDetails').open = false;
  $('#usageItems').replaceChildren();
  $('#usageTotal').textContent = $('#usageHistory').textContent = '';
  note('');
}

function formulaPreview(tex, displayMode) {
  if (!window.katex || !window.MathMLElement) return null;
  const span = document.createElement('span');
  span.className = displayMode ? 'formula display' : 'formula';
  try {
    katex.render(tex, span, {
      output: 'mathml', displayMode, trust: false, throwOnError: true, maxSize: 10, maxExpand: 200,
      errorColor: '#cc0000',
    });
  } catch {
    return null;
  }
  // KaTeX marks blocked commands in its error color instead of throwing.
  if (span.querySelector('mstyle[mathcolor="#cc0000"]')) return null;
  formulaWidths.observe(span);
  return span;
}

const figureMarker = /\{\{fig:([1-9]\d*)\}\}/g;
const marker = number => `{{fig:${number}}}`;

// A display field may place existing crops, never supply new content or URLs.
function validLayout(fields, originals, figures, requireAll) {
  if (fields.length !== originals.length) return false;
  const seen = new Set();
  for (const [i, field] of fields.entries()) {
    if (typeof field !== 'string' ||
        field.replace(figureMarker, '').replace(/\s/g, '') !== originals[i].replace(/\s/g, '')) return false;
    if (!requireAll) seen.clear(); // Answer and explanation can each refer back to the same crop.
    for (const [, number] of field.matchAll(figureMarker)) {
      if (seen.has(number) || !validBox(figures[number - 1]?.bbox)) return false;
      seen.add(number);
    }
  }
  return !requireAll || seen.size === figures.length;
}

function questionLayout({stem, options, display, figures}) {
  figures ??= [];
  // Literal marker-like text in legacy OCR must not become a second image reference.
  const originals = [stem, ...options].map(text => text.replace(figureMarker, '&#123;{fig:$1}}'));
  if (['vlm', 'paddle', 'fallback'].includes(display?.source) && Array.isArray(display.options_md)) {
    const fields = [display.stem_md, ...display.options_md];
    if (validLayout(fields, originals, figures, true)) return fields;
  }
  const refs = figures.map((_, i) => marker(i + 1)).join(' ');
  if (refs) originals[0] += `\n\n${refs}`;
  return originals;
}

function figureRow(numbers, figures) {
  const row = node('span', 'figure-row');
  for (const number of numbers) {
    const figure = figures[number - 1];
    const label = `配图 ${number}${figure.caption ? ` · ${figure.caption}` : ''}`;
    row.append(cropCanvas(figure.bbox, label) || `配图 ${number} 选区无效`);
  }
  return row;
}

// Read TeX before Markdown can consume its escapes or emphasis markers.
function questionInline(state, silent) {
  const {src, pos, posMax} = state;
  if (state.env.withFigures && src.startsWith('{{fig:', pos)) {
    const group = /^\{\{fig:[1-9]\d*\}\}(?:[\t\p{Zs}]*\{\{fig:[1-9]\d*\}\})*/u.exec(src.slice(pos, posMax));
    if (!group) return false;
    if (!silent) state.push('figures', '', 0).content = group[0];
    state.pos += group[0].length;
    return true;
  }
  if (src.startsWith('____', pos)) {
    let end = pos + 4;
    while (src[end] === '_') end++;
    if (!silent) state.pending += src.slice(pos, end);
    state.pos = end;
    return true;
  }
  if (src[pos] !== '$') return false;
  const marker = src[pos + 1] === '$' ? '$$' : '$';
  const start = pos + marker.length;
  for (let end = start; end < posMax; end++) {
    if (src[end] === '`' || (marker === '$' && src[end] === '\n')) break;
    if (src[end] === '\\' && src[end + 1] !== '\n') {
      end++;
      continue;
    }
    if (!src.startsWith(marker, end)) continue;
    const content = src.slice(start, end);
    if (!content.trim()) break;
    if (!silent) {
      const token = state.push('math', '', 0);
      token.markup = marker;
      token.content = content;
    }
    state.pos = end + marker.length;
    return true;
  }
  // Keep an unmatched $$ together rather than retrying its second dollar as inline math.
  if (!silent) state.pending += marker;
  state.pos = start;
  return true;
}

// Protect multiline display math from block rules such as lists ("- x").
function questionMathBlock(state, start, end, silent) {
  const line = i => state.src.slice(state.bMarks[i] + state.tShift[i], state.eMarks[i]).trimEnd();
  const first = line(start);
  if (!first.startsWith('$$') || first.includes('$$', 2)) return false;
  for (let i = start + 1; i < end; i++) {
    const body = line(i);
    if (body.startsWith('```') || body.startsWith('~~~')) return false;
    const close = body.indexOf('$$');
    if (close < 0) continue;
    if (close !== body.length - 2) return false;
    const content = state.getLines(start, i + 1, state.blkIndent, false).trim().slice(2, -2);
    if (!content.trim()) return false;
    if (silent) return true;
    const token = state.push('math', '', 0);
    token.markup = '$$';
    token.content = content;
    state.line = i + 1;
    return true;
  }
  return false;
}

// A lone signed expression is arithmetic, not a one-item Markdown list.
function questionArithmetic(state, start, end, silent) {
  const line = i => state.src.slice(state.bMarks[i] + state.tShift[i], state.eMarks[i]).trimEnd();
  const text = line(start);
  if (!/^[-+]\s+\S/.test(text)) return false;
  const next = start + 1 < end ? line(start + 1) : '';
  if (next[0] === text[0] && /\s/.test(next[1])) return false;
  if (silent) return true;
  state.push('paragraph_open', 'p', 1);
  const token = state.push('inline', '', 0);
  token.content = text;
  token.children = [];
  state.push('paragraph_close', 'p', -1);
  state.line = start + 1;
  return true;
}

const markdown = window.markdownit?.({html: false, linkify: false});
if (markdown) {
  // Underscore-only lines are answer blanks, not horizontal rules.
  markdown.disable(['hr', 'reference', 'link', 'image', 'autolink']);
  markdown.block.ruler.before('list', 'arithmetic', questionArithmetic);
  markdown.block.ruler.before('paragraph', 'math', questionMathBlock, {alt: ['paragraph']});
  markdown.inline.ruler.before('escape', 'question', questionInline);
}

const markdownTags = new Set(['p', 'strong', 'em', 's', 'blockquote', 'ul', 'ol', 'li',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6']);

function renderQuestionText(target, text, figures) {
  let parent = target, failed = false;
  try {
    const tokens = markdown.parse(text, {withFigures: !!figures}).flatMap(t => t.type === 'inline' ? t.children : t);
    // A marker swallowed by a code fence, escape or TeX cannot safely be rendered there.
    if (figures && tokens.filter(t => t.type === 'figures').map(t => t.content).join('').replace(/\s/g, '') !==
        (text.match(figureMarker) || []).join('')) throw new Error('Invalid figure position');
    for (const token of tokens) {
      if (token.hidden) continue;
      const {type, tag, content, markup} = token;
      if (type === 'text') parent.append(content);
      else if (type === 'figures') parent.append(figureRow(Array.from(content.matchAll(figureMarker), m => m[1]), figures));
      else if (type === 'softbreak' || type === 'hardbreak') parent.append(document.createElement('br'));
      else if (type === 'math') {
        const formula = formulaPreview(content, markup === '$$');
        if (!formula) failed = true;
        parent.append(formula || markup + content + markup);
      } else if (type === 'code_inline' || type === 'code_block' || type === 'fence') {
        const code = document.createElement('code');
        code.textContent = content;
        if (type === 'code_inline') parent.append(code);
        else {
          const pre = document.createElement('pre');
          pre.append(code);
          parent.append(pre);
        }
      } else if (token.nesting === -1) parent = parent.parentNode;
      else if (token.nesting === 1 && markdownTags.has(tag)) {
        // Nest Markdown headings under the card's h3. Never copy arbitrary attributes.
        const name = type === 'heading_open' ? `h${Math.min(6, Number(tag[1]) + 3)}` : tag;
        const element = document.createElement(name);
        if (tag === 'ol') element.start = Number(token.attrGet('start') ?? 1);
        parent.append(element);
        parent = element;
      } else throw new Error('Unsupported Markdown token');
    }
    return failed;
  } catch {
    target.replaceChildren();
    if (figures && text.match(figureMarker)) {
      renderQuestionText(target, text.replace(figureMarker, ''));
      target.append(figureRow(Array.from(text.matchAll(figureMarker), m => m[1]), figures));
    } else target.textContent = text;
    return true;
  }
}

function syncJson(row) {
  jsonCode.textContent = JSON.stringify(row, null, 2);
}

const selection = $('#selection'), promptBar = $('#cropPrompt');
let crop = null, drag = null;

function startCrop(title, action, save, target = '配图') {
  if (busy) return;
  lock(true);
  crop = {action, save};
  $('#cropHint').textContent = `${title} · 在原图上拖动框选${target}，可先放大`;
  promptBar.hidden = false;
  photo.className = 'drawing';
  $('#cancelCrop').focus({preventScroll: true});
  $('#original').scrollIntoView({block: 'nearest'});
}

function cancelDrag() {
  drag = null;
  selection.hidden = true;
}

function finishCrop() {
  if (!crop) return;
  cancelDrag();
  promptBar.hidden = true;
  photo.className = '';
  lock(false);
  crop.action.focus();
  crop = null;
}
$('#cancelCrop').onclick = finishCrop;
document.onkeydown = event => { if (event.key === 'Escape' && !dialog.open) finishCrop(); };

function point(event) {
  // Measure the rendered image, not its scroll container, at the current zoom.
  const rect = photo.getBoundingClientRect();
  const unit = f => Math.round(Math.max(0, Math.min(1, f)) * 1000);
  return [unit((event.clientX - rect.left) / rect.width), unit((event.clientY - rect.top) / rect.height)];
}

photo.onpointerdown = event => {
  if (!crop || drag || event.button !== 0) return;
  event.preventDefault();
  photo.setPointerCapture(event.pointerId);
  drag = {id: event.pointerId, start: point(event)};
};
photo.onpointermove = event => {
  if (!drag || drag.id !== event.pointerId) return;
  const [x, y] = point(event), [a, b] = drag.start;
  const x1 = Math.min(x, a), y1 = Math.min(y, b), w = Math.abs(x - a), h = Math.abs(y - b);
  drag.bbox = [x1, y1, x1 + w, y1 + h];
  showBox(selection, drag.bbox);
};
photo.onpointerup = event => {
  if (!drag || drag.id !== event.pointerId) return;
  photo.onpointermove(event);
  const [x1, y1, x2, y2] = drag.bbox;
  if (x2 - x1 < 3 || y2 - y1 < 3) {
    $('#cropHint').textContent = '选区过小，请重新拖动框选';
    cancelDrag();
    return;
  }
  crop.save(drag.bbox);
  finishCrop();
};
photo.onlostpointercapture = photo.onpointercancel = event => {
  if (drag?.id === event.pointerId) cancelDrag();
};

function validBox(box) {
  return Array.isArray(box) && box.length === 4 && box.every(n => Number.isFinite(n) && n >= 0 && n <= 1000)
    && box[0] < box[2] && box[1] < box[3];
}

// Both overlays are children of the image-sized sheet, not the scrolling viewport.
function showBox(overlay, box) {
  overlay.hidden = !validBox(box);
  if (overlay.hidden) return;
  const [x1, y1, x2, y2] = box;
  Object.assign(overlay.style, {left: `${x1 / 10}%`, top: `${y1 / 10}%`,
    width: `${(x2 - x1) / 10}%`, height: `${(y2 - y1) / 10}%`});
}

function centerQuestion() {
  if (questionBox.hidden) return;
  const frame = viewport.getBoundingClientRect(), box = questionBox.getBoundingClientRect();
  viewport.scrollLeft += box.left - frame.left - Math.max(12, (viewport.clientWidth - box.width) / 2);
  viewport.scrollTop += box.top - frame.top - Math.max(12, (viewport.clientHeight - box.height) / 2);
}

function cropCanvas(bbox, label) {
  if (!validBox(bbox)) return null;
  const [x1, y1, x2, y2] = bbox;
  const w = photo.naturalWidth, h = photo.naturalHeight;
  const left = Math.floor(x1 * w / 1000), top = Math.floor(y1 * h / 1000);
  const canvas = node('canvas');
  canvas.width = Math.ceil(x2 * w / 1000) - left;
  canvas.height = Math.ceil(y2 * h / 1000) - top;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', label);
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  ctx.drawImage(photo, left, top, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
  return canvas;
}

function downloadPng(canvas, name, activate) {
  activate({onlyIfChanged: true});
  canvas.toBlob(blob => {
    if (!blob) return;
    const link = node('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }, 'image/png');
}

function slicePanel(question, row, title, activate) {
  const panel = node('details', 'slice'), summary = node('summary');
  const preview = node('div', 'slice-preview'), tools = node('div', 'slice-tools');
  const edit = actionButton('slice-edit', '', () => {
    if (busy) return;
    activate();
    startCrop(title, edit, bbox => {
      // Whole-question crops are local previews, not inputs to answer generation.
      question.bbox = bbox;
      syncJson(row);
      describe('手动框选');
      draw();
      activate();
    }, '整题（含选项和配图）');
  });
  function describe(source) {
    summary.textContent = `整题切片 · ${source}`;
    edit.textContent = validBox(question.bbox) ? '重新框选' : '补框';
  }
  function draw() {
    preview.replaceChildren();
    tools.replaceChildren(edit);
    if (!panel.open || !validBox(question.bbox)) return;
    const canvas = cropCanvas(question.bbox, `${title}整题切片`);
    preview.append(canvas || '无法生成切片');
    if (canvas) {
      const download = actionButton('slice-download', '下载 PNG', () => downloadPng(canvas, `${title}-整题.png`, activate));
      download.disabled = busy;
      tools.append(download);
    }
  }
  describe(validBox(question.bbox) ? '自动切分' : '暂无题框');
  panel.append(summary, preview, tools);
  panel.ontoggle = () => {
    if (panel.open && !busy) activate();
    draw();
  };
  return panel;
}

function figurePanel(question, row, title, onEdit, activate) {
  // Keep local edit state out of the strict {bbox, caption} API payload.
  const manual = new WeakSet();
  const panel = node('details', 'figures'), summary = node('summary'), items = node('div', 'figure-items');
  panel.setAttribute('aria-label', `${title}配图管理`);
  const action = actionButton('crop', '框选配图', () => {
    if (busy) return;
    activate();
    startCrop(title, action, bbox => {
      const fields = questionLayout(question);
      const figure = {bbox, caption: ''};
      manual.add(figure);
      (question.figures ??= []).push(figure);
      fields[0] += `\n\n${marker(question.figures.length)}`;
      changed(fields);
    });
  });
  function changed([stem_md, ...options_md]) {
    question.display = {stem_md, options_md, source: 'fallback'};
    onEdit();
    draw();
    syncJson(row);
  }
  function placement(i, fields) {
    const select = node('select', 'figure-position');
    select.setAttribute('aria-label', `配图 ${i + 1} 放置位置`);
    const ref = marker(i + 1);
    const field = fields.findIndex(text => text.includes(ref));
    const [before, after] = fields[0].split(ref);
    const position = field > 0 ? String(field) : !before.replace(figureMarker, '').trim() ? 'start' :
      after?.replace(figureMarker, '').trim() ? 'middle' : 'end';
    const choices = [['start', '题干前'], ['end', '题干后']];
    if (position === 'middle') choices.push(['middle', '题干中（原位）']);
    question.options.forEach((_, j) => choices.push([String(j + 1),
      `选项 ${question.option_labels?.[j] || (j < 26 ? String.fromCharCode(65 + j) : j + 1)}`]));
    for (const [value, label] of choices) {
      const option = node('option', '', label);
      option.value = value;
      select.append(option);
    }
    select.value = position;
    select.onchange = () => {
      if (busy || select.value === position) return;
      activate({onlyIfChanged: true});
      fields[field] = fields[field].replace(ref, '');
      if (select.value === 'start') fields[0] = `${ref}\n\n${fields[0]}`;
      else fields[Number(select.value) || 0] += `\n\n${ref}`;
      changed(fields);
      items.querySelectorAll('select')[i]?.focus();
    };
    return select;
  }
  function draw() {
    const figures = question.figures || [];
    summary.textContent = `配图管理 · ${figures.length} 张 · 框选与排版`;
    items.replaceChildren();
    if (!panel.open) return;
    const fields = questionLayout(question);
    for (const [i, figure] of figures.entries()) {
      const item = node('figure');
      const source = manual.has(figure) ? '手工补图' : '自动配图';
      const label = `${source} ${i + 1}${figure.caption ? ` · ${figure.caption}` : ''}`;
      const canvas = cropCanvas(figure.bbox, label);
      const info = node('figcaption', '', label);
      info.append(placement(i, fields));
      if (canvas) info.append(actionButton('download', '下载 PNG', () => downloadPng(canvas, `${title}-配图${i + 1}.png`, activate)));
      info.append(actionButton('remove', '删除', () => {
        if (busy) return;
        activate({onlyIfChanged: true});
        figures.splice(i, 1);
        // Only references after the removed crop change their one-based index.
        changed(fields.map(text => text.replace(figureMarker, (ref, n) =>
          Number(n) === i + 1 ? '' : Number(n) > i + 1 ? marker(n - 1) : ref)));
        action.focus();
      }));
      item.append(canvas || '选区无效，请重新框选', info);
      items.append(item);
    }
    for (const control of items.querySelectorAll('button, select')) control.disabled = busy;
  }
  panel.append(summary, action, items);
  panel.ontoggle = draw;
  draw();
  return panel;
}

function base64(image) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(image);
  });
}

// Hybrid calls already include automatic enrichment; question copies and page totals are not extra calls.
function pageUsage(row, replay) {
  const {meta = {}, questions, usage} = row;
  let calls = [];
  if (replay && Array.isArray(usage?.current) && Array.isArray(usage.history)) {
    calls = [...usage.history, ...usage.current];
  } else if (meta.pipeline === 'hybrid') {
    calls = meta.calls;
  } else {
    if (!paddleLabels.has(meta.model) && meta.profile !== 'cpu') {
      calls.push({...meta, stage: 'parse', status: row.status});
    }
    questions.forEach((q, i) => {
      if (q.enrichment) calls.push({...q.enrichment.meta, stage: 'enrich', order: i + 1, status: q.enrichment.status});
    });
  }
  return replay ? {history: calls, current: []} : {history: [], current: [...calls]};
}

function usageText(calls) {
  let count = 0, unconfirmed = false;
  const records = [];
  for (const call of calls) {
    if (call.unconfirmed) {
      unconfirmed = true;
      records.push(null);
    } else if (Array.isArray(call.attempt_usage)) {
      count += call.attempt_usage.length;
      records.push(...call.attempt_usage);
    } else {
      count += call.attempts ?? 1;
      if (call.attempts !== 0) records.push(call);
    }
  }
  function amount(key, prefix = '') {
    const values = records.map(record => record?.[key]).filter(value => Number.isFinite(value) && value >= 0);
    if (!values.length && records.length) return '未知';
    const sum = values.reduce((a, b) => a + b, 0);
    const formatted = prefix + Number(sum.toPrecision(12));
    return values.length === records.length ? formatted : `${formatted}（部分未知）`;
  }
  const times = unconfirmed ? (count ? `${count} 次（部分未知）` : '未知') : `${count} 次`;
  return `调用 ${times} · Token 输入 / 输出 ${amount('input_tokens')} / ${amount('output_tokens')} · 预估 USD ${amount('cost_usd', '$')}`;
}

function showUsage({current, history}, replay) {
  $('#usage').hidden = false;
  $('#usageTotal').textContent = `${replay ? '本次新增' : '本次'} · ${usageText(current)}`;
  $('#usageHistory').hidden = !replay;
  if (replay) $('#usageHistory').textContent = `回放历史（不计入本次） · ${usageText(history)}`;
  const list = $('#usageItems');
  list.replaceChildren();
  const stages = {parse: '整页识别', transcribe: '转录', enrich: '教学解析', manual: '手动补全'};
  for (const [period, calls] of [['历史', history], ['本次', current]]) {
    for (const call of calls) {
      const title = [period, call.order ? `第 ${call.order} 题` : '', stages[call.stage],
        call.status === 'error' || call.error_type ? '失败' : ''].filter(Boolean).join(' · ');
      list.append(node('p', '', `${title} · ${usageText([call])}`));
    }
  }
  if (!list.children.length) list.append(node('p', '', '无 VLM 调用'));
}

function billing(meta = {}) {
  return node('p', 'billing', [
    '补全费用', usageText([meta]), `${meta.model || '—'} / ${meta.effort || '—'}`, `${meta.elapsed_ms ?? '—'} ms`,
    `追踪号 ${meta.trace_id || '—'}`,
  ].join(' · '));
}

function generated(result, figures = [], includeBilling = true) {
  const block = node('section', 'generated');
  block.append(node('h4', '', result.status === 'review' ? 'AI 生成 · 需要复核' : 'AI 生成 · 请核对'));
  if (result.notice) block.append(node('p', 'notice', result.notice));
  const tags = [result.subject, result.question_type].filter(Boolean);
  if (tags.length) block.append(node('p', 'tags', tags.join(' · ')));
  const original = [result.answer || '', result.explanation || ''];
  const display = [result.display?.answer_md, result.display?.explanation_md];
  const valid = ['vlm', 'fallback'].includes(result.display?.source) && validLayout(display, original, figures || [], false);
  for (const [i, label] of ['答案', '解析'].entries()) {
    const text = valid ? display[i] : original[i];
    const content = node('div', 'solution');
    const failed = renderQuestionText(content, text || '—', valid ? figures : undefined);
    block.append(node('h5', '', failed ? `${label} · 部分内容按原文显示` : label), content);
  }
  block.append(node('p', '', `考点：${result.knowledge_points?.join('、') || '—'}`),
    node('p', '', `难度：${result.difficulty ?? '—'} · ${result.difficulty_reason || '暂无理由'}`));
  if (includeBilling) block.append(billing(result.meta ?? {}));
  return block;
}

function completionPanel(question, row, title, replay, image, activate) {
  const panel = node('section', 'completion'), message = node('div', 'feedback');
  const output = node('div');
  const warning = node('p', 'notice');
  message.setAttribute('role', 'status');
  panel.append(message, warning, output);
  function replaceOutput(...blocks) {
    for (const formula of output.querySelectorAll('.formula')) formulaWidths.unobserve(formula);
    output.replaceChildren(...blocks);
  }
  function figuresChanged() {
    if (!question.enrichment) return;
    delete question.enrichment;
    replaceOutput();
    message.textContent = '';
    warning.textContent = '配图已更改，原补全结果已清除，请重新补全。';
    action.textContent = '补答案与解析';
  }
  if (question.enrichment?.status === 'error') {
    message.textContent = `教学解析失败 · ${question.enrichment.notice || '请核对原题。'}`;
  } else if (question.enrichment) {
    // Existing charges are itemized under 本页用量, separate from new manual completions.
    output.append(generated(question.enrichment, question.figures, false));
  }
  const action = actionButton('enrich', question.enrichment ? '重新补全' : '补答案与解析', async () => {
    const settings = completionSettings();
    if (busy || !settings.model) return;
    activate({onlyIfChanged: true});
    const source = replay ? '离线回放将额外联网' : '将联网';
    if (!window.confirm(`${title} · ${settings.model} / ${settings.effort}\n${source}发送整张原图和本题内容，单独计费。确认补全答案与解析？`)) return;
    lock(true);
    action.textContent = '补全中…';
    message.textContent = `${title} · 正在生成答案与解析…`;
    let pending = false;
    try {
      const {question_id, order, stem, options, figures = []} = question;
      const data = await base64(image);
      pending = true;
      const response = await fetch('/api/enrich', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({image: data, image_sha256: row.meta.image_sha256,
          question: {question_id, order, stem, options,
            figures: (figures || []).map(({bbox, caption}) => ({bbox, caption}))}, ...settings}),
      });
      const result = await response.json();
      const failed = !response.ok || !['ok', 'review'].includes(result.status);
      if (result.meta) {
        row.usage.current.push({...result.meta, order, stage: 'manual', status: failed ? 'error' : result.status});
        pending = false;
      }
      if (failed) {
        message.textContent = result.notice || '补全失败，请重试。';
        if (result.meta) message.append(billing(result.meta));
        action.textContent = '重试补全';
        return;
      }
      const block = generated(result, question.figures);
      replaceOutput(block);
      question.enrichment = result;
      message.textContent = warning.textContent = '';
      action.textContent = '重新补全';
      block.scrollIntoView({block: 'nearest'});
    } catch {
      message.textContent = question.enrichment ? '补全失败，已保留原结果。请检查服务后重试。' : '补全失败，请检查服务后重试。';
      action.textContent = '重试补全';
    } finally {
      if (pending) {
        row.usage.current.push({order: question.order, stage: 'manual', unconfirmed: true});
        message.append(' 未收到用量，费用待核实。');
      }
      showUsage(row.usage, replay);
      syncJson(row);
      lock(false);
      if (message.textContent) message.scrollIntoView({block: 'nearest'});
    }
  });
  return {panel, action, figuresChanged};
}

function render(row, replay, image = upload) {
  const {status, questions, meta = {}} = row;
  row.usage = pageUsage(row, replay);
  const labels = {ok: '识别完成', review: '需要复核', rejected: '已拒识', error: '识别异常'};
  const source = replay ? '离线回放' : '实时识别';
  const paddle = paddleLabels.get(meta.model);
  const profile = paddle ? null : {full: '完整', small: '精简'}[meta.profile];
  let previewFailed = false;
  questionNav.hidden = questions.length < 2;
  let current;
  for (const [i, question] of questions.entries()) {
    if (replay && row.id) {
      question.question_id ??= `${row.id}#${i + 1}`;
      question.order ??= i + 1;
    }
    const card = document.createElement('article');
    const heading = node('div', 'question-head');
    const title = `第 ${i + 1} 题`;
    const completion = completionPanel(question, row, title, replay, image, activate);
    const jump = actionButton('jump', `${i + 1}`, () => {
      activate();
      card.scrollIntoView({block: 'start'});
    });
    jump.setAttribute('aria-label', title);
    questionNav.append(jump);
    function activate({onlyIfChanged = false} = {}) {
      if (onlyIfChanged && current?.card === card) return;
      current?.card.setAttribute('aria-current', 'false');
      current?.jump.setAttribute('aria-current', 'false');
      current = {card, jump};
      card.setAttribute('aria-current', 'true');
      jump.setAttribute('aria-current', 'true');
      if (!questionNav.hidden) {
        questionNav.scrollLeft = jump.offsetLeft - (questionNav.clientWidth - jump.offsetWidth) / 2;
      }
      showBox(questionBox, question.bbox);
      centerQuestion();
    }
    const slice = slicePanel(question, row, title, activate);
    const number = actionButton('question-number', title, () => {
      activate();
      if (questionBox.hidden) slice.open = true;
      else $('#original').scrollIntoView({block: 'nearest'});
    });
    number.title = '在原图核对题框，无框时展开补框';
    const h3 = node('h3');
    h3.append(number);
    heading.append(h3, completion.action);
    if (!i) activate();
    card.append(heading, node('p', 'completion-settings'));
    if (question.transcription) {
      const {source, status, notice} = question.transcription;
      const state = {ok: '转录完成', review: '转录需复核', fallback: '转录失败，已回退', skipped: '已跳过转录'}[status];
      const detail = notice === state || notice === `${state}。` ? '' : notice;
      card.append(node('p', status === 'ok' ? 'transcription' : 'transcription notice',
        [source === 'vlm' ? 'VLM' : 'Paddle', state, detail].filter(Boolean).join(' · ')));
    }
    const stem = node('div', 'stem'), options = node('ol', 'options');
    options.type = 'A';
    function drawQuestion() {
      for (const formula of card.querySelectorAll('.stem .formula, .options .formula')) formulaWidths.unobserve(formula);
      stem.replaceChildren();
      options.replaceChildren();
      const [text, ...choices] = questionLayout(question);
      if (renderQuestionText(stem, text, question.figures)) previewFailed = true;
      for (const [index, choice] of choices.entries()) {
        const li = node('li');
        // The parser prefixes image-only options with the list label to keep v1 text nonempty.
        const label = question.option_labels?.[index] ?? String.fromCharCode(65 + index);
        const body = choice.slice(label.length).trimStart();
        const placeholder = question.options[index] === label && choice.startsWith(label) && body.startsWith('{{fig:');
        if (renderQuestionText(li, placeholder ? body : choice, question.figures)) previewFailed = true;
        options.append(li);
      }
    }
    drawQuestion();
    const figures = figurePanel(question, row, title, () => {
      completion.figuresChanged();
      drawQuestion();
    }, activate);
    card.append(stem);
    if (question.options.length) card.append(options);
    card.append(slice, figures, completion.panel);
    cards.append(card);
  }
  $('#blank').hidden = questions.length > 0;
  cards.hidden = !questions.length;
  cards.scrollTop = 0;
  $('#title').textContent = status === 'rejected' ? '未发现完整题目' : '未能完成识别';
  $('#help').textContent = replay ? '这是已保存的结果，回放不会发起识别。' :
    status === 'rejected' || meta.error_type === 'invalid_image' ? '请更换题图后再试。' : '保留了原图，可点击「重试识别」。';
  $('#action').textContent = !replay && status === 'error' ? '重试识别' : replay ? '开始识别' : '重新识别';
  const message = status === 'ok' ? `共 ${questions.length} 题` : row.notice;
  const warning = previewFailed ? '部分内容无法预览，已显示原文。' : '';
  const reasoning = meta.effort && !paddle ? `思考强度 ${meta.effort}` : '';
  note([source, meta.pipeline === 'hybrid' ? 'Paddle 切题 → VLM' : '', paddle || meta.model, profile, reasoning,
    labels[status], message, warning].filter(Boolean).join(' · '), status);
  showUsage(row.usage, replay);
  $('#elapsed').textContent = meta.elapsed_ms == null ? '—' : `${(meta.elapsed_ms / 1000).toFixed(2)} s`;
  $('#trace').textContent = meta.trace_id ?? '—';
  syncJson(row);
  updateControls();
  $('#json').disabled = false;
}

async function select(image, id = null) {
  if (busy) return;
  lock(true);
  upload = null;
  reset('等待录入', '识别后可预览图文排版，在题下管理配图、按题补答案与解析。');
  $('#action').textContent = '开始识别';
  for (const button of $('#samples').children) button.setAttribute('aria-pressed', button.textContent === id);
  if (photo.src) URL.revokeObjectURL(photo.src);
  photo.removeAttribute('src');
  viewport.hidden = $('#tools').hidden = $('#change').hidden = true;
  $('#drop').hidden = false;
  try {
    let row;
    if (id) {
      note('正在读取离线回放…');
      const url = `/api/replays/${encodeURIComponent(id)}`;
      const [prediction, png] = await Promise.all([fetch(url), fetch(`${url}.png`)]);
      if (!prediction.ok || !png.ok) throw new Error();
      row = await prediction.json();
      image = await png.blob();
    } else if (!image || !['image/png', 'image/jpeg', 'image/webp'].includes(image.type) || image.size > 10 * 1024 * 1024) {
      note('请选择一张不超过 10 MB 的 PNG、JPG 或 WebP 图片。', 'error');
      return;
    }
    photo.src = URL.createObjectURL(image);
    await photo.decode();
    $('#filename').textContent = id ? `回放 · ${id}.png` : image.name;
    $('#drop').hidden = true;
    viewport.hidden = $('#tools').hidden = $('#change').hidden = false;
    fit(1);
    if (id) render(row, true, image);
    else {
      upload = image;
      reset('题图已就绪', '选择识别方法，再点击「开始识别」。VLM 会联网发送题图。');
      note('已选择图片 · 待识别');
    }
  } catch {
    reset('无法打开', '请重新选择图片或样例。');
    note(id ? '离线回放读取失败' : '无法读取这张图片', 'error');
  } finally {
    lock(false);
    if (id) $('#samples [aria-pressed=true]').focus();
    else (upload ? submit : file).focus();
    showMobileResult();
  }
}

function showMobileResult() {
  if (!cards.hidden && window.matchMedia('(max-width: 800px)').matches) {
    $('#result').scrollIntoView({block: 'start'});
  }
}

class HybridError extends Error {}

async function readHybrid(response) {
  if (response.status !== 200) throw new HybridError(`串联请求失败 · HTTP ${response.status}`);
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  const stages = {layout: 'Paddle 切题与配图', transcribe: 'VLM 转录题干与公式', enrich: '生成教学解析'};
  let buffer = '';
  try {
    while (true) {
      const {done, value} = await reader.read();
      buffer += decoder.decode(value, {stream: !done});
      const lines = buffer.split('\n');
      buffer = done ? '' : lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const {stage, order, total, result, notice} = JSON.parse(line);
        if (stage === 'error') throw new HybridError(notice || '串联识别失败');
        if (stage === 'done') {
          if (result?.meta?.pipeline !== 'hybrid' || !Array.isArray(result.meta.calls)) throw new Error();
          return result;
        }
        if (!Object.hasOwn(stages, stage)) throw new Error();
        const position = order ? `第 ${order} 题${total ? ` / 共 ${total} 题` : ''}` : total ? `共 ${total} 题` : '';
        note([stages[stage], position].filter(Boolean).join(' · '));
      }
      if (done) throw new Error();
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

form.onsubmit = async event => {
  event.preventDefault();
  if (!upload || busy || !model.value) return;
  const chained = !pipeline.hidden && hybrid.checked && !paddleLabels.has(model.value);
  if (chained && !window.confirm(`Paddle 切题 → ${model.value} / ${effort.value}\n` +
    '最多 12 题，联网仅发送题目切片，切分错误可能包含相邻内容。每题转录单独计费，遇到 429 可能重试一次。\n' +
    (teach.checked ? '已开启自动教学解析，每题解析另计费。' : '已关闭自动教学解析，仅转录。') + '确认开始识别？')) return;
  lock(true);
  reset('正在识别…', '请稍候，正在整理题干和选项。');
  $('progress').hidden = false;
  try {
    const query = new URLSearchParams({
      profile: form.elements.profile.value, model: model.value,
      effort: paddleLabels.has(model.value) ? 'low' : effort.value,
    });
    if (chained) {
      query.set('teach', teach.checked ? '1' : '0');
      note('等待 Paddle 切题与配图…');
      if (window.matchMedia('(max-width: 800px)').matches) $('#result').scrollIntoView({block: 'start'});
    }
    const response = await fetch(`/api/${chained ? 'hybrid' : 'parse'}?${query}`, {method: 'POST', body: upload});
    if (!chained && !response.ok) throw new Error();
    render(chained ? await readHybrid(response) : await response.json(), false);
  } catch (error) {
    reset('识别未完成', chained ? '原图已保留。可能已产生费用，用量未知，请先核实再决定是否重新识别。' : '请检查本地服务后，点击「重试识别」。');
    note(error instanceof HybridError ? error.message : chained ? '串联响应异常或中断' : '请求异常 · 原图已保留', 'error');
    $('#action').textContent = chained ? '重新识别' : '重试识别';
  } finally {
    $('progress').hidden = true;
    lock(false);
    if (document.activeElement === document.body) submit.focus({preventScroll: chained});
    showMobileResult();
  }
};

file.onchange = () => {
  if (file.files.length) select(file.files[0]);
  file.value = '';
};
$('#change').onclick = () => file.click();
document.ondragover = event => {
  event.preventDefault();
  if (!busy) $('#original').classList.add('over');
};
document.ondragleave = event => { if (!event.relatedTarget) $('#original').classList.remove('over'); };
document.ondrop = event => {
  event.preventDefault();
  $('#original').classList.remove('over');
  if (event.dataTransfer.files.length) select(event.dataTransfer.files[0]);
};
$('#json').onclick = () => {
  $('#copied').textContent = '';
  dialog.showModal();
};
$('#copy').onclick = async () => {
  try {
    await navigator.clipboard.writeText(jsonCode.textContent);
    $('#copied').textContent = 'JSON 已复制';
  } catch {
    window.getSelection().selectAllChildren(jsonCode);
    $('#copied').textContent = '已选中 JSON，请手动复制。';
  }
};

async function samples() {
  const response = await fetch('/api/replays');
  const ids = await response.json();
  for (const id of ids) {
    const button = actionButton('', id, () => select(null, id));
    button.disabled = busy;
    button.setAttribute('aria-pressed', 'false');
    $('#samples').append(button);
  }
  $('.replays').hidden = !ids.length;
}
methods();
samples().catch(() => { $('.replays').hidden = true; });

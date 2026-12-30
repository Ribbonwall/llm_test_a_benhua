const $ = selector => document.querySelector(selector);
const form = $('#parse'), file = $('#file'), submit = $('#submit');
const photo = $('#photo'), viewport = $('#viewport'), cards = $('#cards');
const dialog = $('dialog'), jsonCode = $('dialog code'), statusLine = $('#status');
const model = $('#model'), effort = $('#effort');
const questionBox = $('#questionBox'), questionNav = $('#questionNav');
const paddleLabels = new Map([
  ['paddle-layout', 'Paddle · 版面分析 + OCR'],
  ['paddle-cpu', 'Paddle · 文字基线'],
]);
const effortLabels = {low: '低 · Low', medium: '中 · Medium', high: '高 · High', xhigh: '超高 · XHigh', ultra: '极高 · Ultra'};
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

function completionSettings() {
  if (paddleLabels.has(model.value)) return {model: defaultModel, effort: efforts[defaultModel]?.at(-1)};
  return {model: model.value, effort: effort.value};
}

function updateControls() {
  const paddle = paddleLabels.has(model.value);
  submit.disabled = busy || !upload || !model.value;
  model.disabled = busy || !model.value;
  effort.disabled = $('fieldset').disabled = busy || paddle || !model.value;
  const settings = completionSettings();
  for (const label of document.querySelectorAll('.completion-settings')) {
    label.textContent = settings.model ? `联网补全 · ${settings.model} / ${settings.effort} · 另计费` : '补全模型暂不可用';
  }
  for (const action of document.querySelectorAll('#cards button, #questionNav button')) {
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
  effort.value = levels.at(-1) || '';
  updateControls();
}
model.onchange = resetEffort;
effort.onchange = updateControls;

async function methods() {
  try {
    const response = await fetch('/api/methods');
    if (!response.ok) throw new Error();
    const data = await response.json();
    efforts = data.efforts || {};
    const names = data.models.filter(name => efforts[name]?.length);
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
  for (const field of document.querySelectorAll('dd')) field.textContent = '—';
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

// Read TeX before Markdown can consume its escapes or emphasis markers.
function questionInline(state, silent) {
  const {src, pos, posMax} = state;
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

function renderQuestionText(target, text) {
  let parent = target, failed = false;
  try {
    const tokens = markdown.parse(text, {});
    for (const token of tokens.flatMap(t => t.type === 'inline' ? t.children : t)) {
      if (token.hidden) continue;
      const {type, tag, content, markup} = token;
      if (type === 'text') parent.append(content);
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
    target.textContent = text;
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
  // Keep the API's strict {bbox, caption} figure shape intact.
  const manual = new WeakSet();
  const panel = node('section', 'figures');
  panel.setAttribute('aria-label', `${title}配图`);
  const action = actionButton('crop', '框选配图', () => {
    if (busy) return;
    activate();
    startCrop(title, action, bbox => {
      const figure = {bbox, caption: ''};
      manual.add(figure);
      (question.figures ??= []).push(figure);
      changed();
      panel.scrollLeft = panel.scrollWidth;
    });
  });
  function changed() {
    draw();
    onEdit();
    syncJson(row);
  }
  function draw() {
    panel.replaceChildren();
    if (!question.figures?.length) panel.append(node('p', '', '暂无配图 · 可从原图框选'));
    for (const [i, figure] of (question.figures || []).entries()) {
      const item = node('figure');
      const source = manual.has(figure) ? '手工补图' : '自动配图';
      const label = `${source} ${i + 1}${figure.caption ? ` · ${figure.caption}` : ''}`;
      const canvas = cropCanvas(figure.bbox, label);
      const info = node('figcaption', '', label);
      if (canvas) info.append(actionButton('download', '下载 PNG', () => downloadPng(canvas, `${title}-配图${i + 1}.png`, activate)));
      info.append(actionButton('remove', '删除', () => {
        if (busy) return;
        activate({onlyIfChanged: true});
        question.figures.splice(i, 1);
        changed();
        action.focus();
      }));
      item.append(canvas || '选区无效，请重新框选', info);
      panel.append(item);
    }
  }
  draw();
  return {panel, action};
}

function base64(image) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(',')[1]);
    reader.onerror = reject;
    reader.readAsDataURL(image);
  });
}

function billing(meta = {}) {
  const cost = meta.cost_usd == null ? '—' : `$${meta.cost_usd}`;
  return node('p', 'billing', [
    `补全费用 ${cost}`, `${meta.model || '—'} / ${meta.effort || '—'}`, `${meta.elapsed_ms ?? '—'} ms`,
    `Token 输入 / 输出 ${meta.input_tokens ?? '—'} / ${meta.output_tokens ?? '—'}`, `追踪号 ${meta.trace_id || '—'}`,
  ].join(' · '));
}

function generated(result) {
  const block = node('section', 'generated');
  block.append(node('h4', '', result.status === 'review' ? 'AI 生成 · 需要复核' : 'AI 生成 · 请核对'));
  if (result.notice) block.append(node('p', 'notice', result.notice));
  const tags = [result.subject, result.question_type].filter(Boolean);
  if (tags.length) block.append(node('p', 'tags', tags.join(' · ')));
  for (const [label, text] of [['答案', result.answer], ['解析', result.explanation]]) {
    const content = node('div', 'solution');
    const failed = renderQuestionText(content, text || '—');
    block.append(node('h5', '', failed ? `${label} · 部分内容按原文显示` : label), content);
  }
  block.append(node('p', '', `考点：${result.knowledge_points?.join('、') || '—'}`),
    node('p', '', `难度：${result.difficulty ?? '—'} · ${result.difficulty_reason || '暂无理由'}`), billing(result.meta));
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
  if (question.enrichment) output.append(generated(question.enrichment));
  const action = actionButton('enrich', question.enrichment ? '重新补全' : '补答案与解析', async () => {
    const settings = completionSettings();
    if (busy || !settings.model) return;
    activate({onlyIfChanged: true});
    const source = replay ? '离线回放将额外联网' : '将联网';
    if (!window.confirm(`${title} · ${settings.model} / ${settings.effort}\n${source}发送整张原图和本题内容，单独计费。确认补全答案与解析？`)) return;
    lock(true);
    action.textContent = '补全中…';
    message.textContent = `${title} · 正在生成答案与解析…`;
    try {
      const {question_id, order, stem, options, figures = []} = question;
      const response = await fetch('/api/enrich', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({image: await base64(image), image_sha256: row.meta.image_sha256,
          question: {question_id, order, stem, options, figures}, ...settings}),
      });
      const result = await response.json();
      if (!response.ok || !['ok', 'review'].includes(result.status)) {
        message.textContent = result.notice || '补全失败，请重试。';
        if (result.meta) message.append(billing(result.meta));
        action.textContent = '重试补全';
        return;
      }
      const block = generated(result);
      replaceOutput(block);
      question.enrichment = result;
      syncJson(row);
      message.textContent = warning.textContent = '';
      action.textContent = '重新补全';
      block.scrollIntoView({block: 'nearest'});
    } catch {
      message.textContent = question.enrichment ? '补全失败，已保留原结果。请检查服务后重试。' : '补全失败，请检查服务后重试。';
      action.textContent = '重试补全';
    } finally {
      lock(false);
      if (message.textContent) message.scrollIntoView({block: 'nearest'});
    }
  });
  return {panel, action, figuresChanged};
}

function render(row, replay, image = upload) {
  const {status, questions, meta = {}} = row;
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
    const figures = figurePanel(question, row, title, completion.figuresChanged, activate);
    heading.append(h3, figures.action, completion.action);
    if (!i) activate();
    const stem = node('div', 'stem');
    if (renderQuestionText(stem, question.stem)) previewFailed = true;
    card.append(heading, node('p', 'completion-settings'), slice, figures.panel, stem);
    if (question.options.length) {
      const options = document.createElement('ol');
      options.type = 'A';
      for (const option of question.options) {
        const li = document.createElement('li');
        if (renderQuestionText(li, option)) previewFailed = true;
        options.append(li);
      }
      card.append(options);
    }
    card.append(completion.panel);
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
  note([source, paddle || meta.model, profile, reasoning, labels[status], message, warning].filter(Boolean).join(' · '), status);
  if (meta.elapsed_ms != null) $('#elapsed').textContent = `${(meta.elapsed_ms / 1000).toFixed(2)} s`;
  if (meta.cost_usd != null) $('#cost').textContent = `$${meta.cost_usd.toLocaleString('en-US', {maximumSignificantDigits: 5})}`;
  $('#tokens').textContent = `${meta.input_tokens ?? '—'} / ${meta.output_tokens ?? '—'}`;
  $('#trace').textContent = meta.trace_id ?? '—';
  syncJson(row);
  updateControls();
  $('#json').disabled = false;
}

async function select(image, id = null) {
  if (busy) return;
  lock(true);
  upload = null;
  reset('等待录入', '识别后可查看整题切片、核对配图，按题补答案与解析。');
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
      reset('题图已就绪', '选择识别方法，再点击「开始识别」。非 CPU 方法将联网发送原图。');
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

form.onsubmit = async event => {
  event.preventDefault();
  if (!upload || busy || !model.value) return;
  lock(true);
  reset('正在识别…', '请稍候，正在整理题干和选项。');
  $('progress').hidden = false;
  try {
    const query = new URLSearchParams({
      profile: form.elements.profile.value, model: model.value,
      effort: paddleLabels.has(model.value) ? 'low' : effort.value,
    });
    const response = await fetch(`/api/parse?${query}`, {method: 'POST', body: upload});
    if (!response.ok) throw new Error();
    render(await response.json(), false);
  } catch {
    reset('识别未完成', '请检查本地服务后，点击「重试识别」。');
    note('请求异常 · 原图已保留', 'error');
    $('#action').textContent = '重试识别';
  } finally {
    $('progress').hidden = true;
    lock(false);
    if (document.activeElement === document.body) submit.focus();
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

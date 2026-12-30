const $ = selector => document.querySelector(selector);
const form = $('#parse'), file = $('#file'), submit = $('#submit');
const photo = $('#photo'), viewport = $('#viewport'), cards = $('#cards');
const dialog = $('dialog'), jsonCode = $('dialog code'), statusLine = $('#status');
let upload = null, busy = false, zoom = 1;

function fit(scale) {
  zoom = scale;
  const width = Math.min(viewport.clientWidth - 40,
    (viewport.clientHeight - 40) * photo.naturalWidth / photo.naturalHeight);
  photo.style.width = `${width * zoom}px`;
  $('#fit').textContent = zoom === 1 ? '适应' : `${zoom * 100}%`;
  $('#minus').disabled = zoom <= 0.5;
  $('#plus').disabled = zoom >= 4;
}
new ResizeObserver(() => { if (!viewport.hidden) fit(zoom); }).observe(viewport);
$('#minus').onclick = () => fit(zoom - 0.5);
$('#plus').onclick = () => fit(zoom + 0.5);
$('#fit').onclick = () => fit(1);

function lock(value) {
  busy = value;
  submit.disabled = busy || !upload;
  file.disabled = $('#change').disabled = $('fieldset').disabled = busy;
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
  if (!/^[-+*]\s[\dA-Za-zπ√()（）.\s+−×÷*/=^_%-]+$/.test(text) || /[a-z]{2}/i.test(text)) return false;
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

function render(row, replay) {
  const {status, questions, meta = {}} = row;
  const labels = {ok: '识别完成', review: '需要复核', rejected: '已拒识', error: '识别异常'};
  const source = replay ? '离线回放' : '实时识别';
  const profile = {full: '完整', small: '精简'}[meta.profile];
  let previewFailed = false;
  for (const [i, question] of questions.entries()) {
    const card = document.createElement('article');
    const heading = document.createElement('h3');
    heading.textContent = `第 ${i + 1} 题`;
    const stem = document.createElement('div');
    if (renderQuestionText(stem, question.stem)) previewFailed = true;
    card.append(heading, stem);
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
  note([source, profile, labels[status], message, warning].filter(Boolean).join(' · '), status);
  if (meta.elapsed_ms != null) $('#elapsed').textContent = `${(meta.elapsed_ms / 1000).toFixed(2)} s`;
  if (meta.cost_usd != null) $('#cost').textContent = `$${meta.cost_usd.toLocaleString('en-US', {maximumSignificantDigits: 5})}`;
  $('#tokens').textContent = `${meta.input_tokens ?? '—'} / ${meta.output_tokens ?? '—'}`;
  $('#trace').textContent = meta.trace_id ?? '—';
  jsonCode.textContent = JSON.stringify(row, null, 2);
  $('#json').disabled = false;
}

async function select(image, id = null) {
  if (busy) return;
  lock(true);
  upload = null;
  reset('等待录入', '识别后，在这里逐题核对题干和选项。');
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
    if (id) render(row, true);
    else {
      upload = image;
      reset('题图已就绪', '选择识别模式，点击「开始识别」将题图发送至模型服务。');
      note('已选择图片 · 待识别');
    }
  } catch {
    reset('无法打开', '请重新选择图片或样例。');
    note(id ? '离线回放读取失败' : '无法读取这张图片', 'error');
  } finally {
    lock(false);
    if (id) $('#samples [aria-pressed=true]').focus();
    else (upload ? submit : file).focus();
  }
}

form.onsubmit = async event => {
  event.preventDefault();
  if (!upload || busy) return;
  lock(true);
  reset('正在识别…', '请稍候，正在整理题干和选项。');
  $('progress').hidden = false;
  try {
    const response = await fetch(`/api/parse?profile=${form.elements.profile.value}`, {method: 'POST', body: upload});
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
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = id;
    button.setAttribute('aria-pressed', 'false');
    button.onclick = () => select(null, id);
    $('#samples').append(button);
  }
  $('.replays').hidden = !ids.length;
}
samples().catch(() => { $('.replays').hidden = true; });

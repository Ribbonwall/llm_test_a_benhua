const $ = selector => document.querySelector(selector);
const form = $('#parse'), file = $('#file'), submit = $('#submit');
const photo = $('#photo'), viewport = $('#viewport'), cards = $('#cards');
const dialog = $('dialog'), statusLine = $('#status');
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
  $('code').textContent = '';
  for (const field of document.querySelectorAll('dd')) field.textContent = '—';
  note('');
}

function formulaPreview(tex) {
  if (!window.katex || !window.MathMLElement) return null;
  const span = document.createElement('span');
  span.className = 'formula';
  try {
    katex.render(tex, span, {
      output: 'mathml', trust: false, throwOnError: true, maxSize: 10, maxExpand: 200,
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

function renderQuestionText(target, text) {
  let start = -1, cursor = 0, failed = false;
  // Consume escaped characters together. Never pair across a newline or a run of dollars.
  for (const match of text.matchAll(/\\[^\r\n]|\$+|[\r\n]/g)) {
    if (match[0].startsWith('\\')) continue;
    if (match[0] !== '$') {
      start = -1;
      continue;
    }
    if (start < 0) {
      start = match.index;
      continue;
    }
    const tex = text.slice(start + 1, match.index);
    if (tex.trim()) {
      const formula = formulaPreview(tex);
      if (formula) {
        target.append(text.slice(cursor, start), formula);
        cursor = match.index + 1;
      } else {
        failed = true;
      }
    }
    start = -1;
  }
  target.append(text.slice(cursor));
  return failed;
}

function render(row, replay) {
  const {status, questions, meta = {}} = row;
  const labels = {ok: '识别完成', review: '需要复核', rejected: '已拒识', error: '识别异常'};
  const source = replay ? '离线回放' : '实时识别';
  const profile = {full: '完整', small: '精简'}[meta.profile];
  let formulaFailed = false;
  for (const [i, question] of questions.entries()) {
    const card = document.createElement('article');
    const heading = document.createElement('h3');
    heading.textContent = `第 ${i + 1} 题`;
    const stem = document.createElement('p');
    if (renderQuestionText(stem, question.stem)) formulaFailed = true;
    card.append(heading, stem);
    if (question.options.length) {
      const options = document.createElement('ol');
      options.type = 'A';
      for (const option of question.options) {
        const li = document.createElement('li');
        if (renderQuestionText(li, option)) formulaFailed = true;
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
  const warning = formulaFailed ? '部分公式无法预览，已显示原文。' : '';
  note([source, profile, labels[status], message, warning].filter(Boolean).join(' · '), status);
  if (meta.elapsed_ms != null) $('#elapsed').textContent = `${(meta.elapsed_ms / 1000).toFixed(2)} s`;
  if (meta.cost_usd != null) $('#cost').textContent = `$${meta.cost_usd.toLocaleString('en-US', {maximumSignificantDigits: 5})}`;
  $('#tokens').textContent = `${meta.input_tokens ?? '—'} / ${meta.output_tokens ?? '—'}`;
  $('#trace').textContent = meta.trace_id ?? '—';
  $('code').textContent = JSON.stringify(row, null, 2);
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
    await navigator.clipboard.writeText($('code').textContent);
    $('#copied').textContent = 'JSON 已复制';
  } catch {
    window.getSelection().selectAllChildren($('code'));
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

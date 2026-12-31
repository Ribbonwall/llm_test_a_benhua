const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Only the DOM operations needed by the page and KaTeX's MathML output.
class Element {
  constructor(tag) {
    this.tag = tag;
    this.style = {};
    this.children = [];
  }
  append(...nodes) {
    for (const node of nodes) {
      if (typeof node !== 'string') node.parentNode = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  querySelectorAll() { return []; }
  scrollIntoView() { this.scrolled = true; }
  toBlob(callback, type) { callback({type}); }
  click() { downloads.push(this.download); }
  focus() {}
  setPointerCapture() {}
  getContext() { return {drawImage: (...args) => { this.drawn = args; }}; }
  appendChild(node) { this.append(node); }
  setAttribute(name, value) { this[name] = value; }
  set textContent(text) { this.children = [text]; }
  get textContent() { return this.children.map(n => n.textContent ?? n).join(''); }
  all(tag) {
    return this.children.flatMap(n => typeof n === 'string' ? [] :
      [...(n.tag === tag ? [n] : []), ...n.all(tag)]);
  }
  querySelector() { return this.all('mstyle').find(n => n.mathcolor === '#cc0000'); }
}
const downloads = [];
const page = new Map();
function select(selector) {
  if (!page.has(selector)) page.set(selector, new Element(selector));
  return page.get(selector);
}
const context = {
  MathMLElement: class {},
  URLSearchParams, TextDecoder,
  matchMedia: () => ({matches: false}),
  URL: {
    createObjectURL(blob) { assert.equal(blob.type, 'image/png'); return 'blob:stub'; },
    revokeObjectURL() {},
  },
  setTimeout: callback => callback(),
  fetch: async path => ({ok: true, json: async () => path === '/api/methods' ?
    {models: ['glm', 'gpt'], default_model: 'gpt', cpu: true, layout: true,
      efforts: {glm: ['low', 'medium', 'high'], gpt: ['low', 'medium', 'high', 'xhigh', 'ultra']}} : []}),
  FileReader: class {
    readAsDataURL(image) { this.result = 'data:image/png;base64,' + image; this.onload(); }
  },
  ResizeObserver: class { observe() {} disconnect() {} },
  document: {
    querySelectorAll: () => [], compatMode: 'CSS1Compat', querySelector: select, createElement: tag => new Element(tag),
    createTextNode: text => text, createElementNS: (ns, tag) => new Element(tag),
  },
};
context.window = context;
for (const file of ['vendor/katex/katex.min.js', 'vendor/markdown-it/markdown-it.umd.min.js', 'app.js']) {
  vm.runInNewContext(fs.readFileSync(file, 'utf8'), context);
}
function preview(text, failed = false) {
  const target = new Element('div');
  assert.equal(context.renderQuestionText(target, text), failed, text);
  return target;
}

const row = {status: 'ok', questions: [{
  stem: '# 标题\n**看** *这里*\n`$code$`\n\n> * $\\sqrt{2}$\n\n3. 继续',
  options: ['**一** $a_1$$b_2$', '*二* $$\\frac{1}{2}$$', '- 3', '+ 3'],
}]};
const json = JSON.stringify({...row, usage: {history: [{stage: 'parse', status: 'ok'}], current: []}}, null, 2);
context.render(row, true);
const card = select('#cards').all('article')[0];
const stem = card.children.find(n => n.className === 'stem');
for (const tag of ['h4', 'strong', 'em', 'br', 'blockquote', 'ul', 'msqrt']) {
  assert.equal(stem.all(tag).length, 1, tag);
}
assert.equal(card.all('ol')[0].start, 3);
const options = card.children.find(n => n.tag === 'ol');
assert.equal(options.type, 'A');
assert.equal(options.children[0].all('strong')[0].textContent, '一');
assert.equal(options.children[0].all('msub').length, 2);
assert.equal(options.children[1].all('em')[0].textContent, '二');
assert.equal(options.children[1].all('mfrac').length, 1);
assert.equal(options.children[1].all('math')[0].display, 'block');
assert.deepEqual(options.children.slice(2).map(n => n.textContent), ['- 3', '+ 3']);
assert.equal(options.all('ul').length, 0);
assert.equal(select('dialog code').textContent, json);
assert.equal(card.all('code')[0].textContent, '$code$');

assert.equal(preview('计算：\n- 3 + 2\n+ x_1').textContent, '计算：- 3 + 2+ x_1');
for (const text of ['- 3 cm', '+ 3 cm', '- 30°']) {
  assert.equal(preview(text).textContent, text);
}
for (const sign of ['-', '+']) {
  const signed = preview(`${sign} $3$`);
  assert.equal(signed.textContent.slice(0, 2), `${sign} `);
  assert.equal(signed.all('math')[0].all('mn')[0].textContent, '3');
}
assert.equal(preview('- 甲\n- 乙').all('li').length, 2);
assert.equal(preview('- 1\n- 2').all('li').length, 2);
assert.equal(preview('```\n- 3\n```').all('code')[0].textContent, '- 3\n');
const table = preview('| A | B |\n|---|---|\n| **甲** | $x$ |');
assert.equal(table.all('td').length, 2);
assert.equal(table.all('table')[0].all('math').length, 1);
const blocks = preview('求值\n$$\na_1\n- b_2\n$$\n\n$$x$$$$y$$');
assert.equal(blocks.all('math').length, 3);
assert.equal(blocks.all('msub').length, 2);
assert.equal(preview('`$x$`\n\n```tex\n$$y$$\n```\n\n    $z$').all('math').length, 0);
assert.equal(preview('____\n填 ____ 和 ____。').textContent, '____填 ____ 和 ____。');
const unsafe = '<img onerror="x"> [链接](https://example.org) ![图](https://example.org) <https://example.org>';
const literal = preview(unsafe);
assert.equal(literal.textContent, unsafe);
for (const tag of ['img', 'a']) assert.equal(literal.all(tag).length, 0);
assert.equal(preview('$$open$').textContent, '$$open$');
assert.equal(preview('$$a\n+ b$$').all('math').length, 1);
assert.equal(preview('$x$$$y$$$z$').all('math').length, 3);
assert.equal(preview('\\$5 $open\nend$').all('math').length, 0);
const tex = String.raw`\{x_1, x_2\} \quad \$`;
assert.equal(preview(`**$${tex}$**`).all('annotation')[0].textContent, tex);
const invalid = String.raw`$\unknown$ $$\href{https://example.org}{x}$$`;
assert.equal(preview(invalid, true).textContent, invalid);
async function workflow() {
  await context.methods();
  const model = select('#model'), effort = select('#effort');
  assert.equal(select('#pipeline').hidden, true);
  assert.equal(model.value, 'gpt');
  assert.equal(model.children.at(-1).value, 'paddle-cpu');
  assert.match(model.children.at(-1).textContent, /文字基线/);
  assert.equal(model.children.at(-2).value, 'paddle-layout');
  assert.equal(model.children.at(-2).textContent, 'Paddle · 版面分析 + OCR');
  assert.deepEqual(effort.children.map(option => option.value), ['low', 'medium', 'high', 'xhigh', 'ultra']);
  assert.equal(effort.value, 'ultra');
  assert.equal(context.completionSettings().effort, 'ultra');
  effort.value = 'high';
  effort.onchange();
  assert.equal(context.completionSettings().effort, 'high');
  model.value = 'paddle-cpu';
  model.onchange();
  assert.equal(effort.value, 'low');
  assert.ok(effort.disabled && select('fieldset').disabled);
  const photo = select('#photo');
  photo.naturalWidth = 800;
  photo.naturalHeight = 600;
  photo.getBoundingClientRect = () => ({left: -100, top: 40, width: 400, height: 300});
  context.reset('', '');
  const frame = select('#viewport'), box = select('#questionBox'), nav = select('#questionNav');
  Object.assign(frame, {clientWidth: 400, clientHeight: 300, scrollTop: 30, scrollLeft: 50});
  frame.getBoundingClientRect = () => ({left: 10, top: 20});
  box.getBoundingClientRect = () => ({left: 250, top: 420, width: 200, height: 100});
  const first = {question_id: 'existing', order: 1, stem: '题一', options: [], bbox: [100, 100, 950, 400],
    figures: [{bbox: [110, 110, 230, 240], caption: '图甲'}, {bbox: [310, 120, 450, 260], caption: ''}]};
  const question = {stem: '求值', options: []};
  const replay = {id: 'old', status: 'ok', questions: [first, question],
    meta: {image_sha256: 'digest', cost_usd: 1.2, input_tokens: 5, output_tokens: 7}};
  context.render(replay, true, 'original');
  assert.doesNotMatch(select('#status').textContent, /思考强度|ultra|low/);
  assert.match(select('#usageHistory').textContent, /回放历史.*5 \/ 7.*\$1.2/);
  assert.match(select('#usageTotal').textContent, /本次新增.*调用 0 次/);
  assert.equal(first.question_id, 'existing');
  const [one, article] = select('#cards').all('article');
  assert.equal(nav.children.length, 2);
  assert.equal(nav.hidden, false);
  assert.equal(frame.scrollLeft, 190);
  assert.equal(frame.scrollTop, 330);
  assert.equal(box.hidden, false);
  assert.equal(box.style.width, '85%');
  select('#plus').onclick();
  assert.equal(box.style.height, '30%');
  assert.equal(one.all('canvas').length, 2);
  const manager = one.all('details')[1];
  assert.equal(manager.className, 'figures');
  assert.ok(!manager.open && !manager.all('canvas').length);
  manager.open = true;
  manager.ontoggle();
  assert.match(one.textContent, /自动配图 1 · 图甲.*自动配图 2/);
  const slice = one.all('details')[0];
  slice.open = true;
  slice.ontoggle();
  assert.match(slice.textContent, /整题切片 · 自动切分.*重新框选/);
  assert.deepEqual(slice.all('canvas')[0].drawn.slice(1), [80, 60, 680, 180, 0, 0, 680, 180]);
  nav.children[1].onclick();
  slice.all('button').find(n => n.className === 'slice-download').onclick();
  assert.equal(box.hidden, false);
  assert.equal(nav.children[0]['aria-current'], 'true');
  nav.children[1].onclick();
  one.all('button').filter(n => n.className === 'download')[1].onclick();
  assert.equal(box.hidden, false);
  assert.equal(nav.children[0]['aria-current'], 'true');
  assert.deepEqual(downloads, ['第 1 题-整题.png', '第 1 题-配图2.png']);
  nav.children[1].onclick();
  assert.equal(article.scrolled, true);
  assert.equal(box.hidden, true);
  assert.equal(nav.children[0]['aria-current'], 'false');
  assert.equal(nav.children[1]['aria-current'], 'true');
  one.all('button').find(n => n.className === 'question-number').onclick();
  assert.equal(box.hidden, false);
  assert.equal(select('#original').scrolled, true);
  const action = name => article.all('button').find(n => n.className === name).onclick();
  action('question-number');
  const missing = article.all('details')[0];
  assert.equal(missing.open, true);
  missing.ontoggle();
  assert.match(missing.textContent, /暂无题框.*补框/);
  assert.equal(missing.all('canvas').length, 0);
  action('slice-edit');
  assert.match(select('#cropHint').textContent, /整题/);
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 5, clientX: -200, clientY: 100});
  photo.onpointerup({pointerId: 5, clientX: 400, clientY: 310});
  assert.deepEqual(Array.from(question.bbox), [0, 200, 1000, 900]);
  assert.equal(box.style.top, '20%');
  assert.equal(box.hidden, false);
  assert.match(missing.textContent, /手动框选.*重新框选/);
  assert.equal(select('dialog code').textContent, JSON.stringify(replay, null, 2));
  missing.open = false;
  missing.ontoggle();
  const editor = article.all('details')[1];
  editor.open = true;
  editor.ontoggle();
  action('crop');
  select('#cancelCrop').onclick();
  assert.ok(select('#cropPrompt').hidden);
  action('crop');
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 1, clientX: 200, clientY: 190});
  photo.onpointerup({pointerId: 1, clientX: 0, clientY: 70});
  assert.deepEqual(Array.from(question.figures[0].bbox), [250, 100, 750, 500]);
  assert.deepEqual(article.all('canvas')[0].drawn.slice(1), [200, 60, 400, 240, 0, 0, 400, 240]);
  assert.match(article.textContent, /手工补图 1/);
  assert.match(question.display.stem_md, /求值\s+\{\{fig:1\}\}/);
  const calls = [];
  const answer = {status: 'review', answer: '**答**', explanation: '$x$', knowledge_points: ['代数'], meta: {cost_usd: 0.1}};
  context.fetch = async (path, init) => {
    calls.push([path, init]);
    if (path.startsWith('/api/parse?')) {
      return {ok: true, json: async () => ({status: 'ok', questions: [], meta: {effort: 'medium'}})};
    }
    if (calls.length === 4) throw new Error('offline');
    return {ok: true, json: async () => calls.length !== 2 ? answer :
      {status: 'error', notice: '失败', meta: {cost_usd: 0.02, input_tokens: 5, output_tokens: null}}};
  };
  nav.children[0].onclick();
  article.scrolled = false;
  context.confirm = () => false;
  await action('enrich');
  assert.equal(calls.length, 0);
  assert.equal(box.style.top, '20%');
  assert.equal(article['aria-current'], 'true');
  assert.equal(nav.children[1]['aria-current'], 'true');
  assert.equal(article.scrolled, false);
  nav.children[0].onclick();
  context.confirm = text => text.includes('额外联网');
  await Promise.all([action('enrich'), action('enrich')]);
  assert.equal(calls.length, 1);
  assert.equal(box.style.top, '20%');
  assert.equal(nav.children[1]['aria-current'], 'true');
  assert.equal(calls[0][0], '/api/enrich');
  assert.deepEqual(JSON.parse(calls[0][1].body), {image: 'original', image_sha256: 'digest', model: 'gpt', effort: 'ultra',
    question: {question_id: 'old#2', order: 2, stem: '求值', options: [], figures: [{bbox: [250, 100, 750, 500], caption: ''}]}});
  assert.equal(article.all('math').length, 1);
  assert.match(article.textContent, /补全费用.*\$0.1/);
  missing.open = true;
  missing.ontoggle();
  action('slice-edit');
  select('#cancelCrop').onclick();
  assert.deepEqual(Array.from(question.bbox), [0, 200, 1000, 900]);
  action('slice-edit');
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 6, clientX: -100, clientY: 40});
  photo.onpointerup({pointerId: 6, clientX: 300, clientY: 310});
  assert.deepEqual(Array.from(question.bbox), [0, 0, 1000, 900]);
  assert.equal(question.enrichment, answer);
  assert.equal(select('dialog code').textContent, JSON.stringify(replay, null, 2));
  missing.open = false;
  missing.ontoggle();
  frame.scrollTop = 70;
  await action('enrich');
  assert.equal(frame.scrollTop, 70);
  assert.equal(question.enrichment, answer);
  assert.match(article.textContent, /重试补全/);
  assert.match(select('#usageTotal').textContent, /调用 2 次.*5（部分未知） \/ 未知.*\$0.12/);
  assert.match(select('#usageItems').textContent, /第 2 题 · 手动补全 · 失败/);
  assert.equal(JSON.parse(select('dialog code').textContent).usage.current[1].cost_usd, 0.02);
  nav.children[0].onclick();
  action('remove');
  assert.equal(box.style.top, '0%');
  assert.equal(one['aria-current'], 'false');
  assert.equal(nav.children[1]['aria-current'], 'true');
  assert.equal(article.scrolled, false);
  assert.equal(article.all('canvas').length, 0);
  function assertCleared() {
    assert.ok(!('enrichment' in question));
    assert.equal(select('dialog code').textContent, JSON.stringify(replay, null, 2));
    assert.equal(article.all('math').length, 0);
    assert.doesNotMatch(article.textContent, /AI 生成|补全费用|失败|重试补全/);
    assert.match(article.textContent, /配图已更改.*请重新补全/);
    assert.match(article.textContent, /补答案与解析/);
  }
  assertCleared();
  await action('enrich');
  assert.equal(question.enrichment, answer);
  assert.doesNotMatch(article.textContent, /配图已更改/);
  action('crop');
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 2, clientX: 200, clientY: 190});
  photo.onpointerup({pointerId: 2, clientX: 0, clientY: 70});
  assert.equal(question.figures.length, 1);
  assertCleared();
  assert.equal(replay.usage.current.length, 3);
  assert.match(select('#usageTotal').textContent, /调用 3 次.*\$0.22/);
  assert.match(select('#usageHistory').textContent, /\$1.2/);
  model.value = 'glm';
  model.onchange();
  assert.equal(effort.disabled, false);
  assert.deepEqual(effort.children.map(option => option.value), ['low', 'medium', 'high']);
  assert.equal(effort.value, 'high');
  assert.equal(context.completionSettings().effort, 'high');
  effort.value = 'low';
  effort.onchange();
  await action('enrich');
  assert.equal(JSON.parse(calls.at(-1)[1].body).effort, 'low');
  assert.match(article.textContent, /请重新补全/);
  assert.doesNotMatch(article.textContent, /已保留原结果/);
  assert.match(article.textContent, /未收到用量/);
  assert.match(select('#usageTotal').textContent, /调用 3 次（部分未知）.*\$0.22（部分未知）/);
  assert.equal(JSON.parse(select('dialog code').textContent).usage.current.at(-1).unconfirmed, true);
  select('#parse').elements = {profile: {value: 'small'}};
  vm.runInNewContext('upload = "image"', context);
  await select('#parse').onsubmit({preventDefault() {}});
  assert.equal(calls.at(-1)[0], '/api/parse?profile=small&model=glm&effort=low');
  assert.equal(calls.at(-1)[1].body, 'image');
  assert.equal(select('#cards').children.length, 0);
  assert.match(select('#status').textContent, /思考强度 medium/);
  assert.match(select('#usageTotal').textContent, /调用 1 次.*未知 \/ 未知.*USD 未知/);
  assert.equal(select('#usageHistory').hidden, true);
  assert.equal(effort.value, 'low');
  model.value = 'gpt';
  model.onchange();
  assert.equal(effort.value, 'ultra');
  await select('#parse').onsubmit({preventDefault() {}});
  assert.equal(calls.at(-1)[0], '/api/parse?profile=small&model=gpt&effort=ultra');
  model.value = 'paddle-cpu';
  model.onchange();
  await select('#parse').onsubmit({preventDefault() {}});
  assert.equal(calls.at(-1)[0], '/api/parse?profile=small&model=paddle-cpu&effort=low');
  assert.ok(box.hidden && nav.hidden && !nav.children.length);
  model.value = 'paddle-layout';
  model.onchange();
  assert.equal(effort.value, 'low');
  assert.ok(effort.disabled && select('fieldset').disabled);
  assert.equal(context.completionSettings().model, 'gpt');
  assert.equal(context.completionSettings().effort, 'ultra');
  await select('#parse').onsubmit({preventDefault() {}});
  assert.equal(calls.at(-1)[0], '/api/parse?profile=small&model=paddle-layout&effort=low');
  for (const bbox of [null, [0, 0, 1001, 90], [100, 20, 90, 40]]) {
    context.reset('', '');
    context.render({status: 'ok', questions: [{stem: '无框', options: [], bbox}],
      meta: {model: 'paddle-layout', profile: 'small', effort: 'low'}});
    assert.ok(box.hidden && nav.hidden);
    assert.match(select('#cards').textContent, /暂无题框/);
    assert.match(select('#usageTotal').textContent, /调用 0 次.*0 \/ 0.*\$0/);
    assert.doesNotMatch(select('#status').textContent, /思考强度|精简/);
  }
  figureWorkflow();
  await hybridWorkflow();
  context.fetch = async () => ({ok: true, json: async () => ({models: [], cpu: true})});
  await context.methods();
  assert.deepEqual(model.children.map(option => option.value), ['paddle-cpu']);
  assert.equal(context.completionSettings().model, '');
}
workflow().then(() => {
  context.katex = undefined;
  assert.equal(preview('保持 $x$', true).textContent, '保持 $x$');
  vm.runInNewContext('markdown.parse = () => { throw new Error() }', context);
  assert.equal(preview('**保留** <b>', true).textContent, '**保留** <b>');
}).catch(error => { console.error(error); process.exitCode = 1; });

async function hybridWorkflow() {
  const model = select('#model'), effort = select('#effort'), hybrid = select('#hybrid'), teach = select('#teach');
  const form = select('#parse'), submit = () => form.onsubmit({preventDefault() {}});
  form.elements.profile.value = 'full';
  context.fetch = async () => ({ok: true, json: async () => ({
    layout: true, cpu: true, hybrid: true, default_model: 'gpt-6.3-astra', models: ['glm', 'gpt-6.3-astra'],
    efforts: {glm: ['low', 'high'], 'gpt-6.3-astra': ['high', 'ultra']},
  })});
  await context.methods();
  assert.equal(select('#pipeline').hidden, false);
  assert.equal(effort.value, 'high');
  assert.equal(hybrid.checked, false);
  const localRequests = [];
  context.fetch = async url => {
    localRequests.push(url);
    return {ok: true, json: async () => row};
  };
  context.confirm = () => assert.fail('本地识别不应请求串联确认');
  for (const local of ['paddle-layout', 'paddle-cpu']) {
    model.value = local;
    model.onchange();
    assert.equal(context.completionSettings().model, 'gpt-6.3-astra');
    assert.equal(context.completionSettings().effort, 'high');
    hybrid.checked = true;
    hybrid.onchange();
    assert.equal(model.value, 'gpt-6.3-astra');
    hybrid.checked = false;
    hybrid.onchange();
    assert.equal(model.value, local);
    assert.ok(effort.disabled && select('fieldset').disabled && teach.disabled);
    await submit();
    assert.deepEqual(localRequests.splice(0), [`/api/parse?profile=full&model=${local}&effort=low`]);
  }
  hybrid.checked = true;
  hybrid.onchange();
  model.value = 'glm';
  model.onchange();
  hybrid.checked = false;
  hybrid.onchange();
  assert.equal(model.value, 'glm');
  assert.equal(effort.value, 'high');
  model.value = 'paddle-layout';
  model.onchange();
  hybrid.checked = true;
  hybrid.onchange();
  assert.equal(model.value, 'gpt-6.3-astra');
  assert.equal(effort.value, 'high');
  assert.ok(effort.children.some(option => option.value === 'ultra'));
  effort.value = 'ultra';
  effort.onchange();
  assert.equal(context.completionSettings().effort, 'ultra');
  assert.ok(teach.checked && !teach.disabled && !select('fieldset').disabled);
  const calls = [], status = [];
  let response;
  context.fetch = async (url, init) => { calls.push({url, init: {...init}}); return response; };
  context.confirm = text => {
    assert.match(text, /最多 12 题.*仅发送题目切片，切分错误可能包含相邻内容.*转录.*计费.*429.*重试一次.*\n.*解析另计费/);
    return false;
  };
  await submit();
  assert.equal(calls.length, 0);
  context.confirm = () => true;
  const usage = {input_tokens: 20, output_tokens: 10, cost_usd: 0.04};
  const result = {
    status: 'review', questions: [
      {question_id: 'live#1', order: 1, stem: '$x$', options: [], bbox: [0, 0, 500, 300], figures: [],
        transcription: {source: 'vlm', status: 'review', notice: '复核公式', meta: usage},
        enrichment: {status: 'ok', answer: '答案甲', meta: usage}},
      {question_id: 'live#2', order: 2, stem: '题二', options: [],
        transcription: {source: 'paddle', status: 'fallback', notice: '<img>限流', meta: usage},
        enrichment: {status: 'error', notice: '暂时不可用', meta: usage}},
    ],
    meta: {pipeline: 'hybrid', model: 'gpt-6.3-astra', profile: 'full', effort: 'ultra', ...usage,
      calls: [
        {stage: 'transcribe', order: 1, ...usage, attempts: 9, attempt_usage: [{}, usage]},
        {stage: 'enrich', order: 1, ...usage},
        {stage: 'transcribe', order: 2, attempts: 2, error_type: 'rate_limit'},
        {stage: 'enrich', order: 2, error_type: 'invalid_response', ...usage},
      ]},
  };
  function stream(...rows) {
    // Split inside UTF-8 characters and omit the trailing newline.
    const bytes = Buffer.from(rows.map(row => JSON.stringify(row)).join('\r\n'));
    let offset = 0;
    return {status: 200, body: {getReader: () => ({
      async read() {
        status.push(select('#status').textContent);
        if (offset >= bytes.length) return {done: true};
        return {done: false, value: bytes.subarray(offset, offset += 5)};
      },
      async cancel() {},
    })}};
  }
  response = stream({stage: 'layout', order: 0, total: 0}, {stage: 'transcribe', order: 1, total: 2},
    {stage: 'enrich', order: 2, total: 2}, {stage: 'done', result});
  await submit();
  assert.deepEqual(calls[0], {url: '/api/hybrid?profile=full&model=gpt-6.3-astra&effort=ultra&teach=1',
    init: {method: 'POST', body: 'image'}});
  assert.match(status.join(''), /Paddle 切题.*转录.*第 1 题.*共 2 题.*教学解析.*第 2 题/);
  const cards = select('#cards');
  assert.match(cards.textContent, /VLM · 转录需复核 · 复核公式.*答案甲.*Paddle · 转录失败.*<img>限流.*教学解析失败 · 暂时不可用/);
  assert.equal(cards.all('img').length, 0);
  assert.doesNotMatch(cards.textContent, /补全费用/);
  assert.equal(cards.all('math').length, 1);
  assert.match(select('#usageTotal').textContent, /调用 6 次.*60（部分未知） \/ 30（部分未知）.*\$0.12（部分未知）/);
  assert.match(select('#usageItems').textContent, /第 1 题 · 转录.*第 2 题 · 教学解析 · 失败/);
  assert.deepEqual(JSON.parse(select('dialog code').textContent).usage.current, result.meta.calls);
  response = {ok: true, json: async () => ({status: 'ok', answer: '答案乙', meta: usage})};
  await cards.all('button').find(button => button.className === 'enrich').onclick();
  assert.match(select('#usageTotal').textContent, /调用 7 次.*\$0.16/);
  const saved = JSON.parse(select('dialog code').textContent);
  context.reset('', '');
  context.render(saved, true, 'original');
  assert.match(select('#usageTotal').textContent, /本次新增.*调用 0 次/);
  assert.match(select('#usageHistory').textContent, /历史.*调用 7 次.*\$0.16/);
  teach.checked = false;
  model.value = 'glm';
  model.onchange();
  form.elements.profile.value = 'small';
  context.confirm = text => text.includes('已关闭自动教学解析');
  for (const [bad, expected] of [
    [stream({stage: 'error', notice: '切题失败'}), /切题失败/],
    [stream({stage: 'layout'}), /中断/], [{status: 503}, /503/],
    [stream({stage: 'done', result: {}}), /异常/],
  ]) {
    response = bad;
    const before = calls.length;
    await submit();
    assert.equal(calls.length, before + 1);
    assert.equal(calls.at(-1).url, '/api/hybrid?profile=small&model=glm&effort=high&teach=0');
    assert.match(select('#status').textContent, expected);
    assert.match(select('#help').textContent, /费用.*未知/);
    assert.ok(select('#usage').hidden && !select('#submit').disabled);
  }
  model.value = 'paddle-layout';
  model.onchange();
  assert.ok(!hybrid.checked && teach.disabled);
}

function figureWorkflow() {
  const figures = [1, 2, 3, 4].map(i => ({bbox: [i * 100, 0, i * 100 + 50, 100], caption: ''}));
  const stem = '**看图**求值', options = ['甲', '$x$'];
  const question = {stem, options, figures, display: {source: 'vlm',
    stem_md: '{{fig:4}}**看图**{{fig:1}} {{fig:3}}求值', options_md: ['甲', '$x$ {{fig:2}}']},
    enrichment: {status: 'ok', answer: '乙', explanation: '见图', display: {
      source: 'vlm', answer_md: '{{fig:2}}乙', explanation_md: '见图{{fig:2}}'}}};
  function show(q) {
    context.reset('', '');
    context.render({status: 'ok', questions: [q]}, true, 'original');
    return select('#cards').all('article')[0];
  }
  const positions = target => target.all('canvas').map(n => n.drawn[1]);
  const rows = target => target.all('span').filter(n => n.className === 'figure-row').map(positions);
  const spaced = {stem: '选图', options: ['A', 'B + 1'], figures: figures.slice(0, 2),
    transcription: {source: 'vlm', status: 'ok', notice: '转录完成。'},
    display: {source: 'vlm', stem_md: '选图', options_md: ['A {{fig:1}}', 'B {{fig:2}} + 1']}};
  const spacedCard = show(spaced);
  assert.equal(spacedCard.children.find(n => n.className === 'transcription').textContent, 'VLM · 转录完成');
  const spacedItems = spacedCard.children.find(n => n.className === 'options').children;
  assert.equal(spacedItems[0].textContent, '');
  assert.deepEqual(rows(spacedItems[0]), [[80]]);
  assert.equal(spacedItems[1].textContent, 'B  + 1');
  assert.deepEqual(rows(spacedItems[1]), [[160]]);
  assert.equal(spaced.display.options_md[0], 'A {{fig:1}}');
  const mixed = {stem: '题干\n后文', options: ['B', 'B', '$C$', 'D', 'E + 1'],
    option_labels: ['A', 'B', 'C', 'D', 'E'], figures: [...figures, {bbox: [500, 0, 550, 100], caption: ''}],
    display: {source: 'vlm', stem_md: '题干\n{{fig:1}}\n{{fig:2}}\n后文',
      options_md: ['B{{fig:3}}', 'B{{fig:5}}', '$C${{fig:4}}', 'D', 'E + 1']},
    enrichment: {status: 'ok', answer: '答', explanation: '解', display: {source: 'vlm',
      answer_md: '答{{fig:2}}\r\n{{fig:1}}', explanation_md: '解{{fig:4}}{{fig:3}}\t {{fig:2}}\n\n{{fig:5}}'}}};
  const mixedCard = show(mixed), mixedStem = mixedCard.children.find(n => n.className === 'stem');
  const items = mixedCard.children.find(n => n.className === 'options').children;
  assert.deepEqual(rows(mixedStem), [[80], [160]]);
  assert.equal(items[0].textContent, 'B');
  assert.equal(items[1].textContent, '');
  assert.deepEqual(rows(items[1]), [[400]]);
  assert.equal(items[2].all('annotation')[0].textContent, 'C');
  assert.equal(items[3].textContent, 'D');
  assert.equal(items[4].textContent, 'E + 1');
  assert.equal(mixed.options[1], 'B');
  assert.equal(mixed.display.options_md[1], 'B{{fig:5}}');
  const solutions = mixedCard.all('div').filter(n => n.className === 'solution');
  assert.deepEqual(rows(solutions[0]), [[160], [80]]);
  assert.deepEqual(rows(solutions[1]), [[320, 240, 160], [400]]);
  const manager = mixedCard.all('details')[1];
  manager.open = true;
  manager.ontoggle();
  const change = manager.all('select')[0];
  change.onchange();
  assert.ok(mixed.enrichment);
  change.value = 'end';
  change.onchange();
  assert.deepEqual(rows(mixedStem), [[160], [80]]);
  assert.equal(mixedCard.all('div').filter(n => n.className === 'solution').length, 0);
  assert.ok(!mixed.enrichment);
  assert.equal(mixed.display.options_md[1], 'B{{fig:5}}');
  assert.deepEqual(mixed.figures.map(f => f.bbox[0]), [100, 200, 300, 400, 500]);

  const article = show(question);
  const body = article.children.find(n => n.className === 'stem');
  const choices = article.children.find(n => n.className === 'options');
  assert.deepEqual(positions(body), [320, 80, 240]);
  assert.deepEqual(body.all('span').map(n => n.all('canvas').length), [1, 2]);
  assert.equal(body.all('p')[0].children[0].className, 'figure-row');
  assert.equal(body.all('strong')[0].textContent, '看图');
  assert.equal(body.all('p')[0].children.at(-1), '求值');
  assert.deepEqual(positions(choices.children[1]), [160]);
  assert.equal(choices.all('math').length, 1);
  assert.deepEqual(positions(article), [320, 80, 240, 160, 160, 160]);
  assert.doesNotMatch(article.textContent, /\{\{fig:/);
  assert.match(article.textContent, /AI 生成/);
  const panel = article.all('details')[1];
  panel.open = true;
  panel.ontoggle();
  const move = panel.all('select')[0];
  assert.equal(move.value, 'middle');
  move.value = '1';
  move.onchange();
  assert.ok(!question.enrichment);
  assert.deepEqual(positions(body), [320, 240]);
  assert.deepEqual(positions(choices), [80, 160]);
  panel.all('button').find(n => n.className === 'remove').onclick();
  assert.deepEqual(positions(body), [320, 240]);
  assert.deepEqual(positions(choices), [160]);
  assert.equal(question.display.stem_md, '{{fig:3}}**看图** {{fig:2}}求值');
  assert.equal(question.display.options_md[1], '$x$ {{fig:1}}');
  assert.equal(question.stem, stem);
  assert.deepEqual(question.options, ['甲', '$x$']);
  assert.deepEqual(JSON.parse(select('dialog code').textContent).questions[0], JSON.parse(JSON.stringify(question)));
  panel.all('button').find(n => n.className === 'crop').onclick();
  const photo = select('#photo');
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 7, clientX: 0, clientY: 70});
  photo.onpointerup({pointerId: 7, clientX: 200, clientY: 190});
  assert.deepEqual(positions(body), [320, 240, 200]);
  assert.deepEqual(positions(choices), [160]);
  for (const where of ['start', 'end']) {
    const moveAgain = panel.all('select')[3];
    moveAgain.value = where;
    moveAgain.onchange();
    assert.equal(panel.all('select')[3].value, where);
    assert.deepEqual(positions(body), where === 'start' ? [200, 320, 240] : [320, 240, 200]);
    assert.deepEqual(positions(choices), [160]);
  }
  const legacy = show({stem: '题{{fig:99}}', options: ['甲'], figures: figures.slice(0, 1),
    enrichment: {answer: '乙', explanation: '见图'}});
  assert.deepEqual(positions(legacy), [160]);
  assert.match(legacy.textContent, /题\{\{fig:99\}\}/);
  const inMath = show({stem: '$x$', options: [], figures: figures.slice(0, 1),
    display: {source: 'paddle', stem_md: '$x{{fig:1}}$', options_md: []}});
  assert.equal(inMath.all('math').length, 1);
  assert.deepEqual(positions(inMath), [160]);
  for (const stem_md of ['假文字', '题{{fig:1}}{{fig:1}}', '题{{fig:5}}', '题', null]) {
    const invalid = show({stem: '题', options: ['甲'], figures: figures.slice(0, 1),
      display: {source: 'vlm', stem_md, options_md: ['甲']},
      enrichment: {answer: '乙', explanation: '见图', display: {
        source: 'vlm', answer_md: '假文字', explanation_md: '见图{{fig:99}}'}}});
    assert.deepEqual(positions(invalid), [160]);
    assert.doesNotMatch(invalid.textContent, /假文字|\{\{fig:/);
    assert.match(invalid.textContent, /题甲.*答案乙解析见图/);
  }
}

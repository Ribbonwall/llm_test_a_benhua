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
  URLSearchParams,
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
const json = JSON.stringify(row, null, 2);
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
  const replay = {id: 'old', status: 'ok', questions: [first, question], meta: {image_sha256: 'digest'}};
  context.render(replay, true, 'original');
  assert.doesNotMatch(select('#status').textContent, /思考强度|ultra|low/);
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
  assert.match(one.textContent, /自动配图 1 · 图甲.*自动配图 2/);
  assert.equal(one.all('canvas').length, 2);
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
  action('crop');
  select('#cancelCrop').onclick();
  assert.ok(select('#cropPrompt').hidden);
  action('crop');
  photo.onpointerdown({button: 0, preventDefault() {}, pointerId: 1, clientX: 200, clientY: 190});
  photo.onpointerup({pointerId: 1, clientX: 0, clientY: 70});
  assert.deepEqual(Array.from(question.figures[0].bbox), [250, 100, 750, 500]);
  assert.deepEqual(article.all('canvas')[0].drawn.slice(1), [200, 60, 400, 240, 0, 0, 400, 240]);
  assert.match(article.textContent, /手工补图 1/);
  const calls = [];
  const answer = {status: 'review', answer: '**答**', explanation: '$x$', knowledge_points: ['代数'], meta: {cost_usd: 0.1}};
  context.fetch = async (path, init) => {
    calls.push([path, init]);
    if (path.startsWith('/api/parse?')) {
      return {ok: true, json: async () => ({status: 'ok', questions: [], meta: {effort: 'medium'}})};
    }
    if (calls.length === 4) throw new Error('offline');
    return {ok: true, json: async () => calls.length !== 2 ? answer : {status: 'error', notice: '失败'}};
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
  assert.match(article.textContent, /补全费用 \$0.1/);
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
  select('#parse').elements = {profile: {value: 'small'}};
  vm.runInNewContext('upload = "image"', context);
  await select('#parse').onsubmit({preventDefault() {}});
  assert.equal(calls.at(-1)[0], '/api/parse?profile=small&model=glm&effort=low');
  assert.equal(calls.at(-1)[1].body, 'image');
  assert.equal(select('#cards').children.length, 0);
  assert.match(select('#status').textContent, /思考强度 medium/);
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
    assert.doesNotMatch(select('#status').textContent, /思考强度|精简/);
  }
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

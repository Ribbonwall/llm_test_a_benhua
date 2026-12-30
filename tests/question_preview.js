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
const page = new Map();
function select(selector) {
  if (!page.has(selector)) page.set(selector, new Element(selector));
  return page.get(selector);
}
const context = {
  MathMLElement: class {},
  ResizeObserver: class { observe() {} },
  document: {
    compatMode: 'CSS1Compat', querySelector: select, createElement: tag => new Element(tag),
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
for (const tag of ['h4', 'strong', 'em', 'br', 'blockquote', 'ul', 'msqrt']) {
  assert.equal(card.children[1].all(tag).length, 1, tag);
}
assert.equal(card.all('ol')[0].start, 3);
const options = card.children[2];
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
context.katex = undefined;
assert.equal(preview('保持 $x$', true).textContent, '保持 $x$');
vm.runInNewContext('markdown.parse = () => { throw new Error() }', context);
assert.equal(preview('**保留** <b>', true).textContent, '**保留** <b>');

import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { normalizeMarkdown, applyPreset } from './presets.js'

const get = id => document.getElementById(id)
const doc = get('doc')
const host = window.chrome.webview
const headings = 'h1,h2,h3,h4,h5,h6,h7,h8,h9'
// Feishu also accepts H7–H9. Tokenize each line separately, but leave
// fenced code to the standard block lexer.
marked.use({extensions: [{
  name: 'deepHeading',
  level: 'block',
  start(src) { return src.search(/^ {0,3}#{7,9}[ \t]+/m) },
  tokenizer(src) {
    const match = /^ {0,3}(#{7,9})[ \t]+([^\n]+)(?:\n|$)/.exec(src)
    if (match) return {type: 'deepHeading', raw: match[0], rank: match[1].length,
      tokens: this.lexer.inline(match[2])}
  },
  renderer(token) {
    return '<h' + token.rank + '>' + this.parser.parseInline(token.tokens) + '</h' + token.rank + '>\n'
  }
}]})
const allowed = {
  ALLOWED_TAGS: 'p div br span b i u s sub sup em strong del a h1 h2 h3 h4 h5 h6 h7 h8 h9 blockquote code pre ol ul li table thead tbody tfoot tr th td hr'.split(' '),
  ALLOWED_ATTR: ['href', 'start', 'rowspan','colspan'],
  ADD_URI_SAFE_ATTR: ['start','rowspan','colspan'],
  ALLOWED_URI_REGEXP: /^(https?:|mailto:)/i,
  ALLOW_DATA_ATTR: false
}
function sanitize(raw, keepImageDescriptions = true) {
  const template = document.createElement('template')
  template.innerHTML = raw
  // Recover explicit heading semantics before removing Office/ARIA attributes.
  for (const block of template.content.querySelectorAll('p,div,span[role="heading"]')) {
    const rank = block.getAttribute('role') === 'heading'
      ? block.getAttribute('aria-level')
      : block.className.match(/(?:^|\s)MsoHeading([1-6])(?:\s|$)/i)?.[1]
        || block.getAttribute('style')?.match(/(?:^|;)\s*mso-outline-level:\s*([1-6])\s*(?:;|$)/i)?.[1]
    if (!/^[1-6]$/.test(rank) || block.closest('h1,h2,h3,h4,h5,h6')) continue
    const heading = document.createElement('h' + rank)
    heading.append(...block.childNodes)
    block.replaceWith(heading)
  }
  for (const image of template.content.querySelectorAll('img')) {
    if (keepImageDescriptions) {
      image.replaceWith(document.createTextNode(image.alt || '〔图片〕'))
    } else {
      image.remove()
    }
  }
  return DOMPurify.sanitize(template.innerHTML, allowed)
}
function plain(text) {
  const node = document.createElement('div')
  node.textContent = text
  return node.innerHTML.replace(/\r?\n/g, '<br>')
}
function status() {
  get('status').textContent = doc.innerText.trim().length + ' 字'
}
function formatFeishu(text, html) {
  const template = document.createElement('template')
  template.innerHTML = sanitize(html || '') || sanitize(marked.parse(normalizeMarkdown(text)))
  if (!html?.startsWith('<!--FlowDeck:edited-->')) applyPreset(template.content)
  return template.content.textContent.trim() ? template.innerHTML : plain(text)
}
function perform(cmd, arg) {
  doc.focus()
  document.execCommand(cmd,false,arg)
}
for (const button of document.querySelectorAll('[data-cmd]')) {
  button.onmousedown = event=>event.preventDefault()
  button.onclick = ()=>perform(button.dataset.cmd)
}
for (let i=1;i<=9;i++) {
  get('asBold').add(new Option('全部 H' + i + ' 转加粗正文', String(i)))
  if (i>6) get('level').add(new Option('标题 ' + i, 'h'+i))
}
get('asBold').onchange = e => {
  if (e.target.value) shiftAll(0, Number(e.target.value))
  e.target.value = ''
}
get('level').onchange = e => {
  const tag = e.target.value
  const node = getSelection().anchorNode
  const current = (node?.nodeType === 1 ? node : node?.parentElement)?.closest(headings + ',p,div')
  if (current && doc.contains(current) && (current.matches('h7,h8,h9') || /^h[789]$/.test(tag))) {
    const draft = doc.cloneNode(true)
    const index = [...doc.querySelectorAll('*')].indexOf(current)
    const old = draft.querySelectorAll('*')[index]
    const block = document.createElement(tag)
    block.append(...old.childNodes)
    old.replaceWith(block)
    replaceDraft(draft)
    const target = doc.querySelectorAll('*')[index]
    if (target) getSelection().collapse(target,0)
  } else perform('formatBlock',tag)
}
function listItem() {
  const sel = getSelection()
  if (!sel.rangeCount) return null
  const node = sel.getRangeAt(0).startContainer
  const item = (node.nodeType === 1 ? node : node.parentElement)?.closest('li')
  return item && doc.contains(item) ? item : null
}
function cleanListWhitespace(root) {
  // Keep renderer newlines from becoming empty lists during insertHTML.
  for (const container of [root, ...root.querySelectorAll('ol,ul')]) {
    for (const node of [...container.childNodes]) {
      if (node.nodeType === 3 && /^\s*\n\s*$/.test(node.data)
          && (container !== root || node.previousSibling?.matches?.('ol,ul') || node.nextSibling?.matches?.('ol,ul'))) node.remove()
    }
  }
}
function replaceDraft(draft) {
  // One undo step, with a guard against Chromium inheriting the first heading.
  const guard = document.createElement('div')
  guard.contentEditable = 'false'
  guard.dataset.guard = ''
  doc.prepend(guard)
  perform('selectAll')
  perform('insertHTML', draft.innerHTML)
  guard.remove()
}
function shiftAll(delta, boldLevel = 0) {
  const draft = doc.cloneNode(true)
  const pane = doc.parentElement
  const scroll = pane.scrollTop
  const sel = getSelection()
  const caret = sel.anchorNode && doc.contains(sel.anchorNode) ? sel.anchorNode : null
  const offset = sel.anchorOffset
  const path = []
  for (let n = caret; n && n !== doc; n = n.parentNode)
    path.unshift([...n.parentNode.childNodes].indexOf(n))
  let count = 0
  for (const node of draft.querySelectorAll(headings + ',p')) {
    if (node.closest('pre,code')) continue
    const deep = node.localName === 'p' && node.firstChild?.nodeType === 3
      && node.firstChild.data.match(/^(#{7,})\s+/)
    const marker = node.localName === 'p' && node.firstChild?.localName === 'strong'
      && node.firstChild.textContent.match(/^\[H(\d{1,3})\](?:\s+(.+))?$/)
    if (node.localName === 'p' && !deep && !marker) continue
    const level = deep ? deep[1].length : marker ? Number(marker[1]) : Number(node.localName.slice(1))
    const next = Math.max(1, level + delta)
    if (boldLevel ? level !== boldLevel : next === level) continue
    if (deep) node.firstChild.deleteData(0,deep[0].length)
    if (marker) {
      const label = node.firstChild
      if (label.nextSibling?.nodeType === 3) label.nextSibling.data = label.nextSibling.data.trimStart()
      label.replaceWith(marker[2] || '')
    }
    const block = document.createElement(boldLevel || next > 9 ? 'p' : 'h' + next)
    if (boldLevel) block.append(document.createElement('strong'))
    if (next > 9) block.append('#'.repeat(next) + ' ')
    const target = boldLevel ? block.firstChild : block
    target.append(...node.childNodes)
    node.replaceWith(block)
    count++
  }
  if (!count) {
    get('status').textContent = '没有可调整的标题'
    return
  }
  replaceDraft(draft)
  const restored = path.reduce((n,i)=>n?.childNodes[i], doc)
  if (caret && restored) sel.collapse(restored, Math.min(offset, restored.length ?? restored.childNodes.length))
  pane.scrollTop = scroll
  get('status').textContent = '已调整 ' + count + ' 个标题 · Ctrl+Z 撤销'
}
for (const id of ['shiftUp','shiftDown']) {
  get(id).onmousedown = e => e.preventDefault()
  get(id).onclick = () => shiftAll(id === 'shiftUp' ? -1 : 1)
}
function changeLevel(up) {
  const item = listItem()
  if (!item) {
    get('status').textContent = '先选中列表项，或点击「编号」'
    return
  }
  const selection = getSelection()
  const range = selection.getRangeAt(0)
  const list = item.parentElement
  const parent = list.parentElement
  if (up && !parent.matches('li')) {
    get('status').textContent = '已是最外层'
    return
  }
  if (!up && !item.previousElementSibling?.matches('li')) {
    get('status').textContent = '首项没有可归入的上一项'
    return
  }
  // Move entire subtrees. Native indent/outdent may flatten nested items.
  const rows = [...list.querySelectorAll(':scope > li')]
  const from = rows.indexOf(item)
  const selected = rows.slice(from).filter(row => range.intersectsNode(row))
  if (!selected.length || !list.contains(range.endContainer)) {
    get('status').textContent = '请在同一列表内选择'
    return
  }
  const index = [...doc.querySelectorAll('li')].indexOf(item)
  const draft = doc.cloneNode(true)
  cleanListWhitespace(draft)
  const first = draft.querySelectorAll('li')[index]
  const source = first.parentElement
  const children = [...source.querySelectorAll(':scope > li')]
  const moving = children.slice(from, from + selected.length)
  function nest(under, items) {
    let sub = under.lastElementChild
    if (sub?.tagName !== source.tagName) {
      sub = document.createElement(source.localName)
      under.append(sub)
    }
    sub.append(...items)
  }
  if (up) {
    const rest = children.slice(from + moving.length)
    if (rest.length) nest(moving.at(-1), rest)
    source.parentElement.after(...moving)
    if (!source.children.length) source.remove()
  } else {
    nest(children[from-1], moving)
  }
  // One undo step. Replacing just the list can absorb the next paragraph.
  const offset = range.startOffset
  replaceDraft(draft)
  const restored = doc.querySelectorAll('li')[index]
  if (restored) {
    if (moving.length > 1) {
      const last = restored.parentElement.querySelectorAll(':scope > li')
      const end = last[[...last].indexOf(restored) + moving.length - 1] || restored
      selection.setBaseAndExtent(restored, 0, end, end.childNodes.length)
    } else {
      const node = document.createTreeWalker(restored, NodeFilter.SHOW_TEXT).nextNode()
      selection.collapse(node || restored, node ? Math.min(offset, node.length) : 0)
    }
  }
  status()
}
for (const id of ['promote','demote']) {
  get(id).onmousedown = e => e.preventDefault()
  get(id).onclick = () => changeLevel(id === 'promote')
}
doc.onkeydown = e => {
  if (e.key !== 'Tab' || e.ctrlKey || e.altKey || e.metaKey || e.isComposing || !listItem()) return
  e.preventDefault()
  changeLevel(e.shiftKey)
}
document.onselectionchange = ()=>{
  const node = getSelection().anchorNode
  const element = node?.nodeType === 1 ? node : node?.parentElement
  if (doc.contains(element)) get('level').value = element.closest(headings)?.localName || 'p'
}
doc.oninput = () => {
  doc.querySelector(':scope > [data-guard]')?.remove()
  status()
}
doc.ondrop = event=>event.preventDefault()
doc.onpaste = event=>{
  event.preventDefault()
  const html = event.clipboardData.getData('text/html')
  const text = event.clipboardData.getData('text/plain')
  perform('insertHTML', formatFeishu(text, html))
}
doc.onclick = e=>{ if(e.target.closest('a')) e.preventDefault() }
get('clean').onclick = () => {
  const open = get('cleanup').hidden
  get('cleanup').hidden = !open
  get('clean').setAttribute('aria-expanded', String(open))
}
for (const id of ['trim','blank','join']) {
  get(id).onclick = ()=>{
    if (id==='join' && !confirm('合为一行会转为纯文本，继续吗？')) return
    const clone = doc.cloneNode(true)
    if(id==='trim') {
      for(const block of clone.querySelectorAll('p,div,h1,h2,h3,li,td,th')) {
        if(block.firstChild?.nodeType===3) block.firstChild.data=block.firstChild.data.trimStart()
        if(block.lastChild?.nodeType===3) block.lastChild.data=block.lastChild.data.trimEnd()
      }
    } else if(id==='blank') {
      for(const block of clone.querySelectorAll('p,div')) if(!block.textContent.trim()) block.remove()
      for(const br of clone.querySelectorAll('br+br')) br.remove()
    }
    const value = id==='join' ? plain(doc.innerText.split(/\n+/).map(t=>t.trim()).filter(Boolean).join(' ')) : clone.innerHTML
    perform('selectAll')
    perform('insertHTML',sanitize(value))
  }
}
function send(action) {
  if (!doc.innerText.trim()) {get('status').textContent='请输入正文';return}
  const clone = doc.cloneNode(true)
  clone.innerHTML = sanitize(doc.innerHTML)
  // Restore semantic nesting for rich text consumers.
  for (const sub of clone.querySelectorAll(':is(ol,ul) > :is(ol,ul)')) {
    const previous = sub.previousElementSibling
    if (previous?.matches('li')) previous.append(sub)
  }
  for (const cell of clone.querySelectorAll('th,td')) cell.style.cssText='border:1px solid #d9e1eb;padding:6px 10px;text-align:left'
  for (const table of clone.querySelectorAll('table')) table.style.borderCollapse='collapse'
  const html = (action==='replace' ? '<!--FlowDeck:edited-->' : '') + clone.innerHTML
  // innerText omits generated list markers. Include them in the plain fallback only.
  let text = doc.innerText
  if (clone.querySelector('li')) {
    for (const list of clone.querySelectorAll('ol,ul')) {
      let number = list.tagName === 'OL' ? list.start : null
      let indent = ''
      for (let parent = list.parentElement.closest('li'); parent; parent = parent.parentElement.closest('li')) indent += '    '
      for (const item of list.querySelectorAll(':scope > li')) {
        const block = item.firstElementChild
        const line = block?.matches('p,div') ? block : item
        line.prepend(indent + (number === null ? '• ' : number++ + '. '))
      }
    }
    clone.removeAttribute('id')
    clone.contentEditable = 'false'
    clone.style.cssText = 'position:fixed;left:-200vw;white-space:pre-wrap'
    document.body.append(clone)
    text = clone.innerText
    clone.remove()
  }
  if (action==='replace' && (new TextEncoder().encode(text.replace(/\r?\n/g,'\r\n')).length > 4*1024*1024 ||
      new TextEncoder().encode(html).length + 256 > 4*1024*1024)) {
    get('status').textContent='正文或排版过大，请精简后再保存'
    return
  }
  host.postMessage(JSON.stringify([action,text,html]))
}
get('replace').onclick = ()=>send('replace')
get('paste').onclick = ()=>send('paste')
get('copy').onclick = ()=>send('copy')
get('cancel').onclick = ()=>host.postMessage('cancel')
document.onkeydown = e=>{
  if(e.ctrlKey && !e.altKey && !e.shiftKey && e.key.toLowerCase()==='s') {
    e.preventDefault()
    if(!e.repeat && !e.isComposing) send('replace')
    return
  }
  if(e.key==='F8') {e.preventDefault();send('paste')}
  if(e.key==='Escape') host.postMessage('cancel')
}
host.addEventListener('message', event=>{
  const [text,html,mode] = event.data
  doc.innerHTML = formatFeishu(text, html)
  cleanListWhitespace(doc)
  if (mode === 'clean-paste') {
    host.postMessage('loaded')
    if (doc.innerText.trim()) send('paste')
    else host.postMessage('cancel')
    return
  }
  doc.focus()
  status()
  host.postMessage('loaded')
})
host.postMessage('ready')

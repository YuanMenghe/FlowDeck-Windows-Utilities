import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { normalizeMarkdown, applyPreset } from './presets.js'

const get = id => document.getElementById(id)
const doc = get('doc')
const host = window.chrome.webview
const labels = ['原文', '飞书文档', '群聊总结', '通用清理']
let source, richSource, original, mode, dirty = false
const allowed = {
  ALLOWED_TAGS: 'p div br span b i u s sub sup em strong del a h1 h2 h3 h4 h5 h6 blockquote code pre ol ul li table thead tbody tfoot tr th td hr'.split(' '),
  ALLOWED_ATTR: ['href', 'start', 'rowspan','colspan'],
  ALLOWED_URI_REGEXP: /^(https?:|mailto:)/i,
  ALLOW_DATA_ATTR: false
}
function sanitize(raw, keepImageDescriptions = true) {
  const template = document.createElement('template')
  template.innerHTML = raw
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
  get('status').textContent = doc.innerText.trim().length + ' 字 · 仅编辑副本'
}
function render(index) {
  if (dirty && !confirm('重新从原文生成会替换当前修改，继续吗？')) return
  let html = original
  if (index) {
    const input = richSource || marked.parse(normalizeMarkdown(source, index))
    const template = document.createElement('template')
    template.innerHTML = sanitize(input, index !== 2)
    applyPreset(template.content, index)
    html = template.innerHTML
  }
  doc.innerHTML = html
  mode = index
  dirty = false
  Array.from(get('modes').children).forEach((button,i)=>button.classList.toggle('active',i===mode))
  doc.focus()
  status()
}
labels.forEach((label,index)=>{
  const button = document.createElement('button')
  button.textContent = label
  button.onclick = () => { if (mode !== index) render(index) }
  get('modes').append(button)
})
function perform(cmd, arg) {
  doc.focus()
  document.execCommand(cmd,false,arg)
}
for (const button of document.querySelectorAll('[data-cmd]')) {
  button.onmousedown = event=>event.preventDefault()
  button.onclick = ()=>perform(button.dataset.cmd)
}
get('level').onchange = e=>perform('formatBlock',e.target.value)
document.onselectionchange = ()=>{
  const element = getSelection().anchorNode?.parentElement
  if (doc.contains(element)) get('level').value = element.closest('h1,h2,h3')?.localName || 'p'
}
doc.oninput = ()=>{dirty=true;status()}
doc.ondrop = event=>event.preventDefault()
doc.onpaste = event=>{
  event.preventDefault()
  const html = event.clipboardData.getData('text/html')
  const text = event.clipboardData.getData('text/plain')
  perform('insertHTML', (html && sanitize(html)) || sanitize(marked.parse(text)))
}
doc.onclick = e=>{ if(e.target.closest('a')) e.preventDefault() }
get('reset').onclick = ()=>render(0)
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
  const text = doc.innerText
  if (!text.trim()) {get('status').textContent='请输入正文';return}
  const clone = doc.cloneNode(true)
  clone.innerHTML = sanitize(doc.innerHTML)
  for (const cell of clone.querySelectorAll('th,td')) cell.style.cssText='border:1px solid #d9e1eb;padding:6px 10px;text-align:left'
  for (const table of clone.querySelectorAll('table')) table.style.borderCollapse='collapse'
  host.postMessage(JSON.stringify([action,text,clone.innerHTML]))
}
get('paste').onclick = ()=>send('paste')
get('copy').onclick = ()=>send('copy')
get('cancel').onclick = ()=>host.postMessage('cancel')
document.onkeydown = e=>{
  if(e.key==='F8') {e.preventDefault();send('paste')}
  if(e.key==='Escape') host.postMessage('cancel')
}
host.addEventListener('message', event=>{
  const [text,html] = event.data
  richSource = html || ''
  const safe = sanitize(richSource)
  source = text
  if (!safe) richSource = ''
  original = safe || sanitize(marked.parse(text))
  if(!original.trim()) original=plain(text)
  render(0)
  host.postMessage('loaded')
})
host.postMessage('ready')

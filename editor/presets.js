// Built-in FlowDeck presets for common office clipboard content.
export function normalizeMarkdown(source, mode) {
  const notes = new Map()
  let fence
  const lines = source.split(/\r?\n/).map(line => {
    const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line)
    if (marker) {
      if (!fence) fence = marker[1]
      else if (fence[0] === marker[1][0] && marker[1].length >= fence.length && !marker[2].trim()) fence = undefined
      return line
    }
    if (fence || /^ {4}|^\t/.test(line)) return line
    const definition = /^ {0,3}\[\^([^\]]+)\]:\s*(.+)$/.exec(line)
    if (definition) {
      notes.set(definition[1], definition[2])
      return ''
    }
    if (mode === 3) return line
    return line
      .replace(/^(\s*)(\d)\uFE0F?\u20E3\s*/, '$1$2. ')
      .replace(/^(\s*)(\d{1,3})、\s*/, '$1$2. ')
      .replace(/^(\s*)([一二三四五六七八九十]{1,3})、\s*/, (_, space, digits) => {
        const number = '〇一二三四五六七八九'
        const [tens, units] = digits.split('十')
        const value = units === undefined ? number.indexOf(tens) :
          (tens ? number.indexOf(tens) : 1) * 10 + (units ? number.indexOf(units) : 0)
        return value > 0 ? space + value + '. ' : space + digits + '、'
      })
      .replace(/^(\s*)[（(](\d{1,3})[）)]\s*/, '$1   $2. ')
      .replace(/^(\s*)([①-⑳])\s*/, (_, space, digit) =>
        space + '      ' + (digit.codePointAt(0) - '①'.codePointAt(0) + 1) + '. ')
  })
  if (!notes.size) return lines.join('\n')
  const labels = Array.from(notes.keys())
  let open
  const body = lines.map(line => {
    const marker = /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line)
    if (marker) {
      if (!open) open = marker[1]
      else if (open[0] === marker[1][0] && marker[1].length >= open.length && !marker[2].trim()) open = undefined
      return line
    }
    if (open || /^ {4}|^\t/.test(line)) return line
    return line.replace(/\[\^([^\]]+)\]/g, (ref, label) =>
      notes.has(label) ? '\\[' + (labels.indexOf(label) + 1) + '\\]' : ref)
  })
  return body.join('\n') + '\n\n**文末注释**\n\n' +
    Array.from(notes.values(), (note, index) => (index + 1) + '. ' + note).join('\n')
}

export function applyPreset(fragment, mode) {
  const unwrap = element => element.replaceWith(...element.childNodes)
  if (mode === 2) {
    for (const block of fragment.querySelectorAll('pre')) block.remove()
    for (const heading of fragment.querySelectorAll('h3')) {
      const paragraph = heading.ownerDocument.createElement('p')
      const bold = heading.ownerDocument.createElement('strong')
      bold.append(...heading.childNodes)
      paragraph.append(bold)
      heading.replaceWith(paragraph)
    }
  }
  if (mode !== 3) {
    for (const line of fragment.querySelectorAll('hr')) line.remove()
    for (const quote of fragment.querySelectorAll('blockquote')) unwrap(quote)
    for (const code of fragment.querySelectorAll('code:not(pre code)')) unwrap(code)
    for (const link of fragment.querySelectorAll('a')) {
      const url = link.getAttribute('href')
      link.replaceWith(link.textContent + (mode === 1 && url ? '（' + url + '）' : ''))
    }
  }
  const text = fragment.ownerDocument.createTreeWalker(fragment, NodeFilter.SHOW_TEXT)
  while (text.nextNode()) {
    const node = text.currentNode
    if (node.parentElement?.closest('pre, code')) continue
    node.data = node.data.replace(/\p{Extended_Pictographic}|[\u{1F1E6}-\u{1F1FF}]|[\uFE0F\u200D\u20E3]|[\u{1F3FB}-\u{1F3FF}]/gu, '')
  }
}

/** 回执 CSV 的轻量解析：兼容 BOM、逗号分隔和带引号的字段。 */
export function parseCsv(text: string): Record<string, string>[] {
  const rows = splitRows(text.replace(/^﻿/, ''))
  if (rows.length < 2) return []
  const header = rows[0].map((cell) => cell.trim())
  return rows
    .slice(1)
    .filter((cells) => cells.some((cell) => cell.trim()))
    .map((cells) => Object.fromEntries(header.map((name, index) => [name, (cells[index] ?? '').trim()])))
}

export async function readFileText(file: File): Promise<string> {
  const buffer = await file.arrayBuffer()
  return new TextDecoder('utf-8').decode(buffer)
}

export function toCsvFile(filename: string, text: string): void {
  const blob = new Blob([text], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

function splitRows(text: string): string[][] {
  const rows: string[][] = []
  let cells: string[] = []
  let cell = ''
  let quoted = false
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i]
    if (quoted) {
      if (char === '"' && text[i + 1] === '"') {
        cell += '"'
        i += 1
      } else if (char === '"') {
        quoted = false
      } else {
        cell += char
      }
      continue
    }
    if (char === '"') {
      quoted = true
    } else if (char === ',') {
      cells.push(cell)
      cell = ''
    } else if (char === '\n') {
      cells.push(cell)
      rows.push(cells)
      cells = []
      cell = ''
    } else if (char !== '\r') {
      cell += char
    }
  }
  if (cell || cells.length) {
    cells.push(cell)
    rows.push(cells)
  }
  return rows
}

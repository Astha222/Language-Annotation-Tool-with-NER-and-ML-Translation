// Units for correcting a saved document piece by piece: lines (with the PDF page), sentences, spreadsheet rows and the cells of one
// column. The server keeps the document's layout (where the pages and cells are in the text) and the parts a person marked as
// checked, as character ranges; a unit counts as checked when every visible character in it is inside a checked range, so a row
// checked in row mode also shows as checked in column mode.
import { Span, splitSentences } from './entityEdit';

export interface Segment extends Span { label: string }

export type Layout =
  | { kind: 'pages'; pages: [number, number][] }                                     // [page number, start]
  | { kind: 'table'; sheets: (string | null)[]; cells: [number, number, number, number, number][] }; // [start, end, sheet, row, col]

export type Mode = 'line' | 'sentence' | 'row' | 'column';
export const MODE_NAMES: Record<Mode, string> = { line: 'Line by line', sentence: 'Sentence by sentence', row: 'Row by row', column: 'Column by column' };
export const UNIT_NAMES: Record<Mode, string> = { line: 'line', sentence: 'sentence', row: 'row', column: 'cell' };

const SPREADSHEET = /\.(xlsx|xlsm|csv|tsv|ods)$/i;
export const isSpreadsheetName = (name?: string | null) => !!name && SPREADSHEET.test(name);

/** The modes offered for a saved entry, the first one being the default. */
export function modesFor(layout: Layout | null, sourceName?: string | null): Mode[] {
  if (layout?.kind === 'table') return ['row', 'column'];
  if (isSpreadsheetName(sourceName)) return ['row', 'sentence'];          // older entry: rows are its lines, no cell places
  return ['line', 'sentence'];
}

const isSpace = (ch: string) => /\s/.test(ch);

function trim(text: string, start: number, end: number): Span {
  while (start < end && isSpace(text[start])) start++;
  while (end > start && isSpace(text[end - 1])) end--;
  return { start, end };
}

/** Join neighbouring segments that an entity spans, so every entity is inside one segment (as for sentences). */
export function joinAcross(segments: Segment[], entities: Span[]): Segment[] {
  if (!entities.length) return segments;
  const sorted = [...entities].sort((a, b) => a.start - b.start);
  const out: Segment[] = [];
  let e = 0;
  for (const seg of segments) {
    const last = out[out.length - 1];
    if (last) {
      while (e < sorted.length && sorted[e].end <= last.end) e++;
      // an entity that starts in the last segment and ends after it
      let k = e, crosses = false;
      while (k < sorted.length && sorted[k].start < last.end) { if (sorted[k].end > last.end) { crosses = true; break; } k++; }
      if (crosses) { out[out.length - 1] = { ...last, end: seg.end }; continue; }
    }
    out.push(seg);
  }
  return out;
}

/** The text's lines (empty lines skipped). With a PDF layout each line says on which page it starts. */
export function lineSegments(text: string, layout: Layout | null, entities: Span[] = []): Segment[] {
  const pages = layout?.kind === 'pages' && layout.pages.length ? layout.pages : null;
  const raw: Span[] = [];
  let pos = 0;
  for (const line of text.split('\n')) {
    const s = trim(text, pos, pos + line.length);
    if (s.start < s.end) raw.push(s);
    pos += line.length + 1;
  }
  const joined = joinAcross(raw.map((s) => ({ ...s, label: '' })), entities);
  let p = 0;
  return joined.map((s, i) => {
    if (!pages) return { ...s, label: `Line ${i + 1}` };
    while (p + 1 < pages.length && pages[p + 1][1] <= s.start) p++;
    return { ...s, label: `Page ${pages[p][0]} · Line ${i + 1}` };
  });
}

export function sentenceSegments(text: string, entities: Span[] = []): Segment[] {
  return splitSentences(text, entities).map((s, i) => ({ ...s, label: `Sentence ${i + 1}` }));
}

const sheetName = (layout: Extract<Layout, { kind: 'table' }>, sheet: number) =>
  layout.sheets.length > 1 || layout.sheets[0] ? `${layout.sheets[sheet] ?? `Sheet ${sheet + 1}`} · ` : '';

/** Rows of a spreadsheet: from the first to the last cell of each row. */
export function rowSegments(text: string, layout: Layout | null): Segment[] {
  if (layout?.kind !== 'table') {
    // an older entry without cell places: every line that is not a "[Sheet: ...]" heading is a row
    return lineSegments(text, null).filter((s) => !/^\[Sheet: .*\]$/.test(text.slice(s.start, s.end))).map((s, i) => ({ ...s, label: `Row ${i + 1}` }));
  }
  const out: Segment[] = [];
  let key = '';
  for (const [start, end, sheet, row] of layout.cells) {
    const k = `${sheet}:${row}`;
    if (k === key) { out[out.length - 1].end = end; continue; }
    key = k;
    out.push({ start, end, label: `${sheetName(layout, sheet)}Row ${row}` });
  }
  return out;
}

export function columnLetter(col: number): string {
  let s = '';
  for (let n = col; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
}

export interface ColumnInfo { key: string; sheet: number; col: number; name: string; cells: number }

/** The columns of a spreadsheet. A column is named after its cell in the sheet's first row (the header), or its letter. */
export function tableColumns(text: string, layout: Layout | null): ColumnInfo[] {
  if (layout?.kind !== 'table') return [];
  const headerRow = new Map<number, number>();
  for (const [, , sheet, row] of layout.cells) if (!headerRow.has(sheet)) headerRow.set(sheet, row);
  const cols = new Map<string, ColumnInfo>();
  for (const [start, end, sheet, row, col] of layout.cells) {
    const key = `${sheet}:${col}`;
    let info = cols.get(key);
    if (!info) {
      info = { key, sheet, col, name: `${sheetName(layout, sheet)}${columnLetter(col)}`, cells: 0 };
      cols.set(key, info);
    }
    if (row === headerRow.get(sheet)) {
      const header = text.slice(start, end);
      info.name = `${sheetName(layout, sheet)}${columnLetter(col)} · ${header.length > 30 ? header.slice(0, 29) + '…' : header}`;
    } else {
      info.cells++;
    }
  }
  return [...cols.values()].filter((c) => c.cells > 0).sort((a, b) => a.sheet - b.sheet || a.col - b.col);
}

/** The cells of one column, below the header row. */
export function columnSegments(layout: Layout | null, key: string, name: string): Segment[] {
  if (layout?.kind !== 'table') return [];
  const [sheetS, colS] = key.split(':');
  const sheet = Number(sheetS), col = Number(colS);
  let header: number | undefined;
  const out: Segment[] = [];
  for (const [start, end, sh, row, c] of layout.cells) {
    if (sh !== sheet) continue;
    if (header === undefined) header = row;
    if (c === col && row !== header) out.push({ start, end, label: `${name} · Row ${row}` });
  }
  return out;
}

// ── checked ranges ─────────────────────────────────────────────────────────

/** Sorted, without overlaps; ranges that touch are joined. */
export function mergeSpans(spans: Span[]): Span[] {
  const out: Span[] = [];
  for (const s of [...spans].sort((a, b) => a.start - b.start)) {
    if (s.end <= s.start) continue;
    const last = out[out.length - 1];
    if (last && s.start <= last.end) last.end = Math.max(last.end, s.end);
    else out.push({ start: s.start, end: s.end });
  }
  return out;
}

export const addSpan = (spans: Span[], s: Span) => mergeSpans([...spans, s]);

export function removeSpan(spans: Span[], s: Span): Span[] {
  const out: Span[] = [];
  for (const c of spans) {
    if (c.end <= s.start || c.start >= s.end) { out.push(c); continue; }
    if (c.start < s.start) out.push({ start: c.start, end: s.start });
    if (c.end > s.end) out.push({ start: s.end, end: c.end });
  }
  return out;
}

/** True when every visible character of `seg` is inside a checked range (white space between ranges does not count). */
export function isChecked(text: string, spans: Span[], seg: Span): boolean {
  // first range that ends after the segment starts (binary search)
  let lo = 0, hi = spans.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (spans[mid].end <= seg.start) lo = mid + 1; else hi = mid; }
  let pos = seg.start;
  for (let i = lo; i < spans.length && pos < seg.end; i++) {
    const c = spans[i];
    for (let k = pos; k < Math.min(c.start, seg.end); k++) if (!isSpace(text[k])) return false;
    pos = Math.max(pos, c.end);
  }
  for (let k = pos; k < seg.end; k++) if (!isSpace(text[k])) return false;
  return true;
}

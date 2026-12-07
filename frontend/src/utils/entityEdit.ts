// Pure helpers for correcting NER entities by hand (used by components/EntityEditor.tsx).
// Every entity here has a place in the text: start/end are character offsets, end exclusive, and word === text.slice(start, end).

export interface EditEntity {
  entity_group: string;
  word: string;
  start: number;
  end: number;
  score?: number;     // model confidence; removed once a person changes or adds the entity
  manual?: boolean;   // added or relabelled by a person
  doubt?: boolean;    // a person is not sure about it (the "Doubt" tag of the CFILT tool), kept as a flag so the label is not lost
}

export interface Span { start: number; end: number }

// Same rule as the backend's task labels (_TASK_LABEL_RE): 1-20 letters, digits, _ or -, starting with a letter.
export const LABEL_RE = /^[A-Za-z][A-Za-z0-9_-]{0,19}$/;

export function normalizeLabel(raw: string): string | null {
  const label = raw.trim().toUpperCase().replace(/\s+/g, '_');
  return LABEL_RE.test(label) ? label : null;
}

// "B-PER" / "I-PER" -> "PER"
export function cleanGroup(raw: string): string {
  const g = String(raw || 'MISC').trim().toUpperCase();
  return /^[BI]-/.test(g) ? g.slice(2) : g;
}

const isSpace = (ch: string) => /\s/.test(ch);

// Move start/end inwards past white space (some tokenizers put the space before a word inside the entity).
function trimSpan(text: string, start: number, end: number): Span {
  while (start < end && isSpace(text[start])) start++;
  while (end > start && isSpace(text[end - 1])) end--;
  return { start, end };
}

const overlaps = (a: Span, b: Span) => a.start < b.end && b.start < a.end;

/**
 * Turn whatever the model or the database gave into placed, non-overlapping entities, sorted by position.
 * An entity without a usable place is put at the first occurrence of its word that is not taken yet; one that cannot be placed is dropped.
 * When two overlap, the earlier one (then the longer one) is kept.
 */
export function placeEntities(text: string, raw: any[]): EditEntity[] {
  const placed: EditEntity[] = [];
  const unplaced: any[] = [];
  for (const e of raw || []) {
    if (!e || typeof e !== 'object') continue;
    const ok = Number.isInteger(e.start) && Number.isInteger(e.end) && e.start >= 0 && e.end <= text.length && e.start < e.end;
    if (!ok) { unplaced.push(e); continue; }
    const s = trimSpan(text, e.start, e.end);
    if (s.start >= s.end) continue;
    placed.push(toEntity(text, e, s));
  }
  for (const e of unplaced) {
    const word = typeof e.word === 'string' ? e.word.replace(/^##/, '').trim() : '';
    if (!word) continue;
    let at = text.indexOf(word);
    while (at !== -1 && placed.some((p) => overlaps(p, { start: at, end: at + word.length }))) at = text.indexOf(word, at + 1);
    if (at === -1) continue;
    placed.push(toEntity(text, e, { start: at, end: at + word.length }));
  }
  placed.sort((a, b) => a.start - b.start || (b.end - b.start) - (a.end - a.start));
  const out: EditEntity[] = [];
  for (const e of placed) {
    if (out.length && out[out.length - 1].end > e.start) continue;
    out.push(e);
  }
  return out;
}

function toEntity(text: string, e: any, s: Span): EditEntity {
  const out: EditEntity = { entity_group: cleanGroup(e.entity_group ?? e.type ?? e.label), word: text.slice(s.start, s.end), start: s.start, end: s.end };
  if (typeof e.score === 'number') out.score = e.score;
  if (e.manual) out.manual = true;
  if (e.doubt) out.doubt = true;
  return out;
}

// ── Sentences ────────────────────────────────────────────────────────────────

// A sentence ends after . ! ? । ॥ 。 ！ ？ (followed by white space or the end) or at a line break.
const SENTENCE_END = /[.!?।॥。！？]+(?=\s|$)|\n+/g;

/** Split the text into sentences. A boundary that would cut through an entity is dropped, so every entity sits in one sentence. */
export function splitSentences(text: string, entities: Span[] = []): Span[] {
  const cuts: number[] = [];
  SENTENCE_END.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = SENTENCE_END.exec(text)) !== null) {
    const at = m.index + m[0].length;
    if (at < text.length && !entities.some((e) => e.start < at && at < e.end)) cuts.push(at);
  }
  const out: Span[] = [];
  let from = 0;
  for (const cut of [...cuts, text.length]) {
    const s = trimSpan(text, from, cut);
    if (s.start < s.end) out.push(s);
    from = cut;
  }
  return out.length ? out : [{ start: 0, end: text.length }];
}

// ── Tokens (the words a person clicks to mark a new entity) ──────────────────

// One token per Chinese / Japanese character; otherwise a run of letters, marks, digits and joiners (so Hindi matras and conjuncts stay
// inside the word), or a single other character (punctuation).
const TOKEN_RE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]|[\p{L}\p{M}\p{N}_‌‍]+(?:['’][\p{L}\p{M}]+)*|\S/gu;

export function tokenize(text: string, start = 0, end = text.length): Span[] {
  const piece = text.slice(start, end);
  const out: Span[] = [];
  TOKEN_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = TOKEN_RE.exec(piece)) !== null) out.push({ start: start + m.index, end: start + m.index + m[0].length });
  return out;
}

// ── What is drawn for one sentence ───────────────────────────────────────────

export type Unit =
  | { kind: 'gap'; start: number; end: number }                    // white space between words
  | { kind: 'token'; start: number; end: number; token: number }   // a clickable word outside any entity
  | { kind: 'entity'; start: number; end: number; entity: number }; // an entity (index into the full entity list)

/** The pieces of one sentence in order: entities, and between them clickable words and the white space around them. */
export function sentenceUnits(text: string, sentence: Span, entities: EditEntity[]): { units: Unit[]; tokens: Span[] } {
  const units: Unit[] = [];
  const tokens: Span[] = [];
  const addGapText = (from: number, to: number) => {
    let p = from;
    for (const t of tokenize(text, from, to)) {
      if (t.start > p) units.push({ kind: 'gap', start: p, end: t.start });
      units.push({ kind: 'token', start: t.start, end: t.end, token: tokens.length });
      tokens.push(t);
      p = t.end;
    }
    if (p < to) units.push({ kind: 'gap', start: p, end: to });
  };
  let p = sentence.start;
  entities.forEach((e, i) => {
    if (e.end <= sentence.start || e.start >= sentence.end) return;
    const s = Math.max(e.start, sentence.start);
    const en = Math.min(e.end, sentence.end);
    if (s < p) return;
    addGapText(p, s);
    units.push({ kind: 'entity', start: s, end: en, entity: i });
    p = en;
  });
  addGapText(p, sentence.end);
  return { units, tokens };
}

// ── Changes (each returns a new list, sorted, without overlaps) ─────────────

const sortByStart = (list: EditEntity[]) => [...list].sort((a, b) => a.start - b.start);

/** Mark text[start, end) as `label`. Entities it overlaps are replaced. */
export function addEntity(text: string, list: EditEntity[], start: number, end: number, label: string): EditEntity[] {
  const s = trimSpan(text, start, end);
  if (s.start >= s.end) return list;
  const kept = list.filter((e) => !overlaps(e, s));
  return sortByStart([...kept, { entity_group: label, word: text.slice(s.start, s.end), start: s.start, end: s.end, manual: true }]);
}

export function relabelEntity(list: EditEntity[], index: number, label: string): EditEntity[] {
  return list.map((e, i) => {
    if (i !== index || e.entity_group === label) return e;
    const { score, ...rest } = e;
    return { ...rest, entity_group: label, manual: true };
  });
}

export function removeEntity(list: EditEntity[], index: number): EditEntity[] {
  return list.filter((_, i) => i !== index);
}

export function toggleDoubt(list: EditEntity[], index: number): EditEntity[] {
  return list.map((e, i) => {
    if (i !== index) return e;
    if (e.doubt) { const { doubt, ...rest } = e; return rest; }
    return { ...e, doubt: true };
  });
}

/** Remove every entity that overlaps the span (Clear Tags for one sentence). */
export function clearSpan(list: EditEntity[], span: Span): EditEntity[] {
  return list.filter((e) => !overlaps(e, span));
}

/** Replace the entities of one sentence with new ones whose offsets are relative to the sentence start (Tag Sentence). */
export function replaceSpan(text: string, list: EditEntity[], span: Span, fresh: any[]): EditEntity[] {
  const sentence = text.slice(span.start, span.end);
  const shifted = placeEntities(sentence, fresh).map((e) => ({ ...e, start: e.start + span.start, end: e.end + span.start }));
  return sortByStart([...clearSpan(list, span), ...shifted]);
}

/** What is saved: only the fields the rest of the app reads. */
export function forSaving(list: EditEntity[]): EditEntity[] {
  return list.map((e) => {
    const out: EditEntity = { entity_group: e.entity_group, word: e.word, start: e.start, end: e.end };
    if (e.score !== undefined) out.score = e.score;
    if (e.manual) out.manual = true;
    if (e.doubt) out.doubt = true;
    return out;
  });
}

/** True when every entity has a place in the text, i.e. the list came from typed text, not from a document summary. */
export function allPlaced(raw: any[]): boolean {
  return raw.length > 0 && raw.every((e) => Number.isInteger(e?.start) && Number.isInteger(e?.end));
}

// ── finding things in a long text (Next doubt, Low score, Find a word) ──

/** Below this model score an entity counts as uncertain ("Low score" in the editor). */
export const LOW_SCORE = 0.6;

/** An entity the model was not sure about and that no person has changed yet. */
export const isLowScore = (e: EditEntity) => !e.manual && typeof e.score === 'number' && e.score < LOW_SCORE;

/** Where `query` occurs in `text`, ignoring upper / lower case; at most `limit` places, not overlapping. */
export function findAll(text: string, query: string, limit = 10000): Span[] {
  const q = query.trim().toLowerCase();
  if (!q) return [];
  const hay = text.toLowerCase();
  const out: Span[] = [];
  // toLowerCase keeps the length for the scripts this app reads; if it ever does not, offsets would be wrong, so search the text as it is.
  const source = hay.length === text.length ? hay : text;
  const needle = source === hay ? q : query.trim();
  for (let at = source.indexOf(needle); at !== -1 && out.length < limit; at = source.indexOf(needle, at + needle.length)) {
    out.push({ start: at, end: at + needle.length });
  }
  return out;
}

/** Index in `marks` (sorted by start, not overlapping) of the first mark that overlaps `unit`, or -1. */
export function firstMarkIn(unit: Span, marks: Span[]): number {
  let lo = 0, hi = marks.length;                       // first mark that ends after the unit starts
  while (lo < hi) { const mid = (lo + hi) >> 1; if (marks[mid].end <= unit.start) lo = mid + 1; else hi = mid; }
  return lo < marks.length && marks[lo].start < unit.end ? lo : -1;
}

/**
 * The next unit after `from` (going round to the start) that holds one of `marks`, with the first such mark; null when none does.
 * The units need not be in text order (the cells of a column); `marks` must be sorted by start and not overlap.
 */
export function nextUnitWith(units: Span[], from: number, marks: Span[]): { unit: number; mark: number } | null {
  const n = units.length;
  if (!n || !marks.length) return null;
  for (let k = 1; k <= n; k++) {
    const i = (((from + k) % n) + n) % n;
    const m = firstMarkIn(units[i], marks);
    if (m !== -1) return { unit: i, mark: m };
  }
  return null;
}

// Correct the entities the model found, one sentence at a time (modelled on the CFILT "NER Recognition and Correction Tool" used to build
// the HiNER dataset): click a word, or two words for a phrase, then a tag in the legend; click an entity to change its tag, mark it as
// doubtful or remove it. Toolbar: output style, Undo, Clear Tags, Previous / Next sentence, Tag Sentence (run the model again on this
// sentence) and Save. To find the way in a long text: Next doubt, Low score (the model was unsure), Find a word and Go to a number.
// For a saved document the caller passes its own units instead of sentences (lines, spreadsheet rows, the cells of a column; see
// DocumentEditor) and the parts already checked: then each unit can be marked as checked, which saves at once.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, Platform } from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import {
  EditEntity, Span, placeEntities, splitSentences, sentenceUnits, addEntity, relabelEntity, removeEntity, toggleDoubt,
  clearSpan, replaceSpan, forSaving, normalizeLabel, findAll, nextUnitWith, isLowScore, LOW_SCORE,
} from '../utils/entityEdit';
import { Segment, mergeSpans, addSpan, removeSpan, isChecked } from '../utils/docSegments';
import { AiAssist, AiSuggestion } from '../utils/llmAssist';

// The same colours as the rest of the app (HomeScreen NER_COLORS) for the five built-in tags.
const BASE_LABELS: { key: string; name: string; bg: string; fg: string }[] = [
  { key: 'PER',  name: 'Person',        bg: '#e3f2fd', fg: '#1565c0' },
  { key: 'ORG',  name: 'Organization',  bg: '#e8f5e9', fg: '#2e7d32' },
  { key: 'LOC',  name: 'Location',      bg: '#fff3e0', fg: '#e65100' },
  { key: 'MISC', name: 'Miscellaneous', bg: '#f3e5f5', fg: '#6a1b9a' },
  { key: 'DATE', name: 'Date',          bg: '#e0f7fa', fg: '#00695c' },
];
// Tags a person adds ("Add new label") take these colours in turn; each pair keeps the text readable on its background.
const EXTRA_COLORS: [string, string][] = [
  ['#fef9c3', '#854d0e'], ['#fce7f3', '#9d174d'], ['#e0e7ff', '#3730a3'], ['#ecfccb', '#3f6212'],
  ['#fee2e2', '#991b1b'], ['#ccfbf1', '#115e59'], ['#fae8ff', '#86198f'], ['#f1f5f9', '#334155'],
];
const LABELS_KEY = 'entityEditor.customLabels.v1';
const MAX_CUSTOM_LABELS = 20;
const HISTORY = 50;

type OutputStyle = 'color' | 'inline' | 'list';
const STYLE_NAMES: Record<OutputStyle, string> = { color: 'Color encoded', inline: 'Inline tags', list: 'Entity list' };

type Selection = { kind: 'tokens'; a: number; b: number } | { kind: 'entity'; index: number } | null;

export interface SaveWhat { entities: boolean; checked: boolean }   // what changed since the last save

interface Props {
  text: string;
  initialEntities: any[];
  editable: boolean;                                   // false: the entities can be looked at but not changed
  readOnlyNote?: string;
  onSave?: (entities: EditEntity[], checked: Span[], what: SaveWhat) => Promise<void>;
  onTagSentence?: (sentence: string) => Promise<any[]>; // offsets in the result are relative to the sentence
  onChange?: (entities: EditEntity[]) => void;
  onDirtyChange?: (dirty: boolean) => void;          // true while there are changes that are not saved
  segments?: Segment[];                                // units to step through instead of sentences (they may change while open)
  unitName?: string;                                   // what one unit is called: sentence (default), line, row, cell
  initialChecked?: Span[];                             // given: units can be marked as checked (saved with onSave at once)
  ai?: AiAssist;                                       // given: "AI Tag" and "Ask AI" (an LLM on the server)
  lang?: string;
}

const titleCase = (s: string) => s.charAt(0) + s.slice(1).toLowerCase().replace(/_/g, ' ');
const pointer = Platform.OS === 'web' ? ({ cursor: 'pointer' } as any) : null;

export default function EntityEditor({ text, initialEntities, editable, readOnlyNote, onSave, onTagSentence, onChange, onDirtyChange,
  segments, unitName = 'sentence', initialChecked, ai, lang }: Props) {
  const [ents, setEnts] = useState<EditEntity[]>(() => placeEntities(text, initialEntities));
  const [savedJson, setSavedJson] = useState(() => JSON.stringify(placeEntities(text, initialEntities)));
  const [past, setPast] = useState<EditEntity[][]>([]);
  const tracking = initialChecked !== undefined;
  const [checked, setChecked] = useState<Span[]>(() => mergeSpans(initialChecked || []));
  const [savedChecked, setSavedChecked] = useState(() => JSON.stringify(mergeSpans(initialChecked || [])));
  // Sentences are fixed when the editor opens; a boundary never cuts through an entity the model found.
  const sentences = useMemo<Segment[]>(() => {
    const list = segments ?? splitSentences(text, placeEntities(text, initialEntities)).map((s, i) => ({ ...s, label: `Sentence ${i + 1}` }));
    return list.length ? list : [{ start: 0, end: text.length, label: '' }];
  }, [text, segments]);
  const firstOpen = (list: Segment[], spans: Span[], from = 0) => {
    for (let k = 0; k < list.length; k++) { const i = (from + k) % list.length; if (!isChecked(text, spans, list[i])) return i; }
    return -1;
  };
  const [idx, setIdx] = useState(() => (tracking ? Math.max(0, firstOpen(sentences, mergeSpans(initialChecked || []))) : 0));
  const [goTo, setGoTo] = useState('');
  const [query, setQuery] = useState('');
  const [found, setFound] = useState<Span | null>(null);           // the place Find a word went to, shown highlighted
  const firstRun = useRef(true);
  useEffect(() => {                                    // new units (another mode or column): start at the first unchecked one
    if (firstRun.current) { firstRun.current = false; return; }
    setIdx(tracking ? Math.max(0, firstOpen(sentences, checked)) : 0);
    setSel(null);
  }, [sentences]);
  const [sel, setSel] = useState<Selection>(null);
  const [style, setStyle] = useState<OutputStyle>('color');
  const [menuOpen, setMenuOpen] = useState(false);
  const [customLabels, setCustomLabels] = useState<string[]>([]);
  const [adding, setAdding] = useState(false);
  const [newLabel, setNewLabel] = useState('');
  const [busy, setBusy] = useState<'' | 'save' | 'tag' | 'ai'>('');
  const [aiTips, setAiTips] = useState<(AiSuggestion & { base: number })[] | null>(null);
  const [notice, setNotice] = useState<{ msg: string; type: 'ok' | 'err' | 'info' } | null>(null);
  const noticeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const entsJson = useMemo(() => JSON.stringify(ents), [ents]);
  const checkedJson = useMemo(() => JSON.stringify(checked), [checked]);
  const entsDirty = entsJson !== savedJson;
  const checkedDirty = checkedJson !== savedChecked;
  const dirty = entsDirty || checkedDirty;
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty]);
  const sentence = sentences[Math.min(idx, sentences.length - 1)];
  const unit = unitName;
  const Unit = unit.charAt(0).toUpperCase() + unit.slice(1);
  const done = useMemo(() => (tracking ? sentences.filter((s) => isChecked(text, checked, s)).length : 0), [tracking, sentences, checked, text]);
  const thisChecked = tracking && isChecked(text, checked, sentence);
  const { units, tokens } = useMemo(() => sentenceUnits(text, sentence, ents), [text, sentence, ents]);

  // Custom tags are kept on this device, so they are there next time.
  useEffect(() => {
    AsyncStorage.getItem(LABELS_KEY).then((raw) => {
      try { const list = JSON.parse(raw || '[]'); if (Array.isArray(list)) setCustomLabels(list.filter((l) => typeof l === 'string' && normalizeLabel(l) === l)); } catch { /* ignore */ }
    }).catch(() => {});
  }, []);
  useEffect(() => () => { if (noticeTimer.current) clearTimeout(noticeTimer.current); }, []);

  // Every tag in use: the built-in ones, the person's own, and any other tag found in the entities (for example from an older model).
  const labels = useMemo(() => {
    const keys = [...BASE_LABELS.map((l) => l.key), ...customLabels];
    for (const e of ents) if (!keys.includes(e.entity_group)) keys.push(e.entity_group);
    return keys;
  }, [customLabels, ents]);
  const colorOf = (key: string) => {
    const base = BASE_LABELS.find((l) => l.key === key);
    if (base) return base;
    const n = Math.max(0, labels.indexOf(key) - BASE_LABELS.length);
    const [bg, fg] = EXTRA_COLORS[n % EXTRA_COLORS.length];
    return { key, name: titleCase(key), bg, fg };
  };

  const say = (msg: string, type: 'ok' | 'err' | 'info' = 'info') => {
    setNotice({ msg, type });
    if (noticeTimer.current) clearTimeout(noticeTimer.current);
    noticeTimer.current = setTimeout(() => setNotice(null), 4000);
  };

  const commit = (next: EditEntity[]) => {
    setPast((p) => [...p.slice(-(HISTORY - 1)), ents]);
    setEnts(next);
    setSel(null);
    onChange?.(next);
  };

  const selectedSpan = (): Span | null => {
    if (!sel || sel.kind !== 'tokens') return null;
    const lo = Math.min(sel.a, sel.b), hi = Math.max(sel.a, sel.b);
    if (!tokens[lo] || !tokens[hi]) return null;
    return { start: tokens[lo].start, end: tokens[hi].end };
  };

  // ── actions ───────────────────────────────────────────────
  const clickToken = (t: number) => {
    if (!editable) return;
    if (sel?.kind === 'tokens') {
      if (sel.a === t && sel.b === t) { setSel(null); return; }
      setSel({ kind: 'tokens', a: sel.a, b: t });
    } else {
      setSel({ kind: 'tokens', a: t, b: t });
    }
  };
  const clickEntity = (i: number) => setSel(sel?.kind === 'entity' && sel.index === i ? null : { kind: 'entity', index: i });

  const applyLabel = (label: string) => {
    if (!editable) return;
    if (sel?.kind === 'tokens') {
      const span = selectedSpan();
      if (span) commit(addEntity(text, ents, span.start, span.end, label));
    } else if (sel?.kind === 'entity') {
      if (ents[sel.index]?.entity_group !== label) commit(relabelEntity(ents, sel.index, label));
      else setSel(null);
    } else {
      say(`First click a word in the ${unit} (click a second word to mark a phrase), then click a tag.`);
    }
  };
  const markDoubt = () => {
    if (!editable) return;
    if (sel?.kind === 'entity') commit(toggleDoubt(ents, sel.index));
    else say('Doubt marks an entity you are not sure about: click an entity first.');
  };
  const remove = () => { if (editable && sel?.kind === 'entity') commit(removeEntity(ents, sel.index)); };
  const undo = () => {
    if (!past.length) return;
    const prev = past[past.length - 1];
    setPast(past.slice(0, -1));
    setEnts(prev);
    setSel(null);
    onChange?.(prev);
  };
  const clearTags = () => {
    const next = clearSpan(ents, sentence);
    if (next.length === ents.length) { say(`This ${unit} has no tags to clear.`); return; }
    commit(next);
  };
  const go = (d: number) => { setIdx((i) => Math.min(sentences.length - 1, Math.max(0, i + d))); setSel(null); setMenuOpen(false); setFound(null); };

  const tagSentence = async () => {
    if (!onTagSentence || busy) return;
    setBusy('tag');
    try {
      const fresh = await onTagSentence(text.slice(sentence.start, sentence.end));
      const next = replaceSpan(text, ents, sentence, fresh);
      commit(next);
      const found = next.filter((e) => e.start >= sentence.start && e.end <= sentence.end).length;
      say(found ? `The model tagged ${found} entit${found === 1 ? 'y' : 'ies'} in this ${unit} (Undo brings back your tags).` : `The model found no entities in this ${unit}.`, 'ok');
    } catch (err: any) {
      say(err?.response?.data?.detail || 'Tagging the sentence failed', 'err');
    } finally { setBusy(''); }
  };

  useEffect(() => { setAiTips(null); }, [sentence?.start, sentence?.end]);

  const aiTag = async () => {
    if (!ai || busy) return;
    setBusy('ai'); setAiTips(null);
    try {
      const fresh = await ai.tag(text.slice(sentence.start, sentence.end), lang);
      const next = replaceSpan(text, ents, sentence, fresh);
      commit(next);
      const found = next.filter((e) => e.start >= sentence.start && e.end <= sentence.end).length;
      say(`${ai.label} tagged ${found} entit${found === 1 ? 'y' : 'ies'} in this ${unit} (Undo brings back your tags).`, 'ok');
    } catch (err: any) {
      say(err?.response?.data?.detail || 'AI tagging failed', 'err');
    } finally { setBusy(''); }
  };

  const askAi = async () => {
    if (!ai || busy) return;
    setBusy('ai'); setAiTips(null);
    try {
      const here = ents.filter((e) => e.start >= sentence.start && e.end <= sentence.end)
        .map((e) => ({ start: e.start - sentence.start, end: e.end - sentence.start, entity_group: e.entity_group }));
      const tips = await ai.review(text.slice(sentence.start, sentence.end), here, lang);
      setAiTips(tips.map((t) => ({ ...t, base: sentence.start })));
      say(tips.length ? `${ai.label} has ${tips.length} suggestion${tips.length === 1 ? '' : 's'} for this ${unit}.` : `${ai.label} found nothing to correct in this ${unit}.`, 'ok');
    } catch (err: any) {
      say(err?.response?.data?.detail || 'Asking the AI failed', 'err');
    } finally { setBusy(''); }
  };

  const applyTip = (k: number) => {
    if (!aiTips) return;
    const t = aiTips[k];
    const a = t.base + t.start, b = t.base + t.end;
    const i = ents.findIndex((e) => e.start === a && e.end === b);
    if (t.action === 'add') commit(addEntity(text, ents, a, b, t.label));
    else if (i >= 0) commit(t.action === 'relabel' ? relabelEntity(ents, i, t.label) : removeEntity(ents, i));
    else say('That entity has changed meanwhile; the suggestion was skipped.');
    setAiTips(aiTips.filter((_, j) => j !== k));
  };

  // Save the entities and the checked parts. Returns false when saving failed.
  const persist = async (spans: Span[], message: string): Promise<boolean> => {
    if (!onSave) return false;
    const spansJson = JSON.stringify(spans);
    setBusy('save');
    try {
      await onSave(forSaving(ents), spans, { entities: entsDirty, checked: spansJson !== savedChecked });
      setSavedJson(entsJson);
      setSavedChecked(spansJson);
      if (message) say(message, 'ok');
      return true;
    } catch (err: any) {
      say(err?.response?.data?.detail || 'Saving failed', 'err');
      return false;
    } finally { setBusy(''); }
  };
  const save = async () => {
    if (!onSave || busy || !dirty) return;
    await persist(checked, 'Corrections saved');
  };

  // Mark this unit as checked (saved at once, with any corrections) and go to the next unchecked one; or take the mark away.
  const toggleChecked = async () => {
    if (!tracking || !editable || busy) return;
    const next = thisChecked ? removeSpan(checked, sentence) : addSpan(checked, sentence);
    setChecked(next);
    if (!(await persist(next, thisChecked ? `${Unit} marked as not checked` : ''))) { setChecked(checked); return; }
    if (!thisChecked) {
      const after = firstOpen(sentences, next, idx + 1);
      if (after === -1) say(`Every ${unit} is checked.`, 'ok');
      else { setIdx(after); setSel(null); }
    }
  };
  const nextOpen = () => {
    const after = firstOpen(sentences, checked, idx + 1);
    if (after === -1) say(`Every ${unit} is checked.`, 'ok');
    else { setIdx(after); setSel(null); setMenuOpen(false); }
  };
  const jump = () => {
    const n = Number(goTo);
    if (!Number.isInteger(n) || n < 1 || n > sentences.length) { say(`Type a number from 1 to ${sentences.length.toLocaleString()}.`, 'err'); return; }
    setIdx(n - 1); setSel(null); setGoTo(''); setFound(null);
  };

  // Next doubt / Low score: the next entity of that kind, first further on in this unit, then in the units after it (going round).
  type Mark = Span & { index: number };
  const doubtMarks = useMemo<Mark[]>(() => ents.flatMap((e, i) => (e.doubt ? [{ start: e.start, end: e.end, index: i }] : [])), [ents]);
  const lowMarks = useMemo<Mark[]>(() => ents.flatMap((e, i) => (isLowScore(e) ? [{ start: e.start, end: e.end, index: i }] : [])), [ents]);
  const nextFlagged = (marks: Mark[], none: string) => {
    const inUnit = (m: Span) => m.start < sentence.end && m.end > sentence.start;
    const cur = sel?.kind === 'entity' ? ents[sel.index] : null;
    const here = cur && inUnit(cur) ? marks.find((m) => m.start > cur.start && inUnit(m)) : undefined;
    if (here) { setSel({ kind: 'entity', index: here.index }); return; }
    const hit = nextUnitWith(sentences, idx, marks);
    if (!hit) { say(none); return; }
    setIdx(hit.unit); setSel({ kind: 'entity', index: marks[hit.mark].index }); setMenuOpen(false); setFound(null);
  };

  // Find a word (upper / lower case ignored): a new search starts at this unit, pressing Find again goes to the next unit that holds it.
  // The place is highlighted.
  const find = () => {
    const q = query.trim();
    if (!q) { say('Type a word to find.'); return; }
    const spans = findAll(text, q);
    const hit = spans.length ? nextUnitWith(sentences, found ? idx : idx - 1, spans) : null;
    if (!hit) { say(spans.length ? `"${q}" is not in any ${unit} shown here (try another mode or column).` : `"${q}" is not in the text.`, 'err'); return; }
    const place = spans[hit.mark];
    setIdx(hit.unit); setSel(null); setMenuOpen(false); setFound(place);
    const where = sentences[hit.unit].label || `${Unit} ${hit.unit + 1}`;
    say(`"${q}" found in ${where} · ${spans.length >= 10000 ? '10,000+' : spans.length.toLocaleString()} place${spans.length === 1 ? '' : 's'} in the text`, 'ok');
  };

  const addLabel = () => {
    const label = normalizeLabel(newLabel);
    if (!label) { say('A tag has 1-20 letters, digits, _ or - and starts with a letter (for example FESTIVAL).', 'err'); return; }
    if (labels.includes(label)) { say(`${label} is already in the legend.`); setAdding(false); setNewLabel(''); return; }
    if (customLabels.length >= MAX_CUSTOM_LABELS) { say(`At most ${MAX_CUSTOM_LABELS} tags of your own.`, 'err'); return; }
    const next = [...customLabels, label];
    setCustomLabels(next);
    AsyncStorage.setItem(LABELS_KEY, JSON.stringify(next)).catch(() => {});
    setAdding(false); setNewLabel('');
    say(`Tag ${label} added`, 'ok');
  };
  const removeCustomLabel = (label: string) => {
    if (ents.some((e) => e.entity_group === label)) { say(`${label} is still used by an entity; change those first.`, 'err'); return; }
    const next = customLabels.filter((l) => l !== label);
    setCustomLabels(next);
    AsyncStorage.setItem(LABELS_KEY, JSON.stringify(next)).catch(() => {});
  };

  // Keyboard on the web: 1-9 apply a tag, Delete removes the selected entity, Esc cancels, Ctrl+Z undoes.
  const keyHandler = useRef<(ev: KeyboardEvent) => void>(() => {});
  keyHandler.current = (ev: KeyboardEvent) => {
    const target = ev.target as HTMLElement | null;
    if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
    if (ev.key === 'Escape') { setSel(null); setMenuOpen(false); return; }
    if (!editable) return;
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'z') { ev.preventDefault(); undo(); return; }
    if (!sel || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if ((ev.key === 'Delete' || ev.key === 'Backspace') && sel.kind === 'entity') { ev.preventDefault(); remove(); return; }
    const n = Number(ev.key);
    if (Number.isInteger(n) && n >= 1 && n <= 9 && labels[n - 1]) { ev.preventDefault(); applyLabel(labels[n - 1]); }
  };
  useEffect(() => {
    if (Platform.OS !== 'web' || typeof window === 'undefined') return;
    const listener = (ev: KeyboardEvent) => keyHandler.current(ev);
    window.addEventListener('keydown', listener);
    return () => window.removeEventListener('keydown', listener);
  }, []);

  // ── drawing ───────────────────────────────────────────────
  const span = selectedSpan();
  const inSentence = ents.filter((e) => e.start < sentence.end && e.end > sentence.start);
  const corrected = ents.filter((e) => e.manual).length;
  const doubtful = ents.filter((e) => e.doubt).length;

  const renderSentence = () => (
    <Text style={styles.sentence}>
      {units.map((u, k) => {
        const piece = text.slice(u.start, u.end);
        const hit = !!found && u.start < found.end && u.end > found.start;
        if (u.kind === 'gap') return <Text key={k} style={hit && styles.found}>{piece}</Text>;
        if (u.kind === 'token') {
          const on = !!span && u.start >= span.start && u.end <= span.end;
          return (
            <Text key={k} onPress={editable ? () => clickToken(u.token) : undefined}
              style={[editable && pointer, hit && styles.found, on && styles.tokenSelected]}>{piece}</Text>
          );
        }
        const e = ents[u.entity];
        const c = colorOf(e.entity_group);
        const on = sel?.kind === 'entity' && sel.index === u.entity;
        if (style === 'inline') {
          return (
            <Text key={k} onPress={() => clickEntity(u.entity)} style={[pointer, styles.inlineEntity, { color: c.fg }, on && styles.inlineSelected]}>
              {`[${piece}|${e.entity_group}${e.doubt ? '?' : ''}]`}
            </Text>
          );
        }
        return (
          <Text key={k} onPress={() => clickEntity(u.entity)}
            style={[pointer, styles.entity, { backgroundColor: c.bg, color: c.fg }, e.doubt && styles.entityDoubt, hit && styles.foundEntity, on && styles.entitySelected]}>
            {piece}
            <Text style={[styles.entityTag, { color: c.fg }]}>{` ${e.entity_group}${e.doubt ? ' ?' : ''}`}</Text>
          </Text>
        );
      })}
    </Text>
  );

  const renderList = () => (
    <>
      <Text style={styles.sentencePlain}>{text.slice(sentence.start, sentence.end)}</Text>
      {inSentence.length === 0 ? <Text style={styles.muted}>{`No entities in this ${unit}.`}</Text> : null}
      <View style={styles.chips}>
        {inSentence.map((e) => {
          const i = ents.indexOf(e);
          const c = colorOf(e.entity_group);
          const on = sel?.kind === 'entity' && sel.index === i;
          return (
            <TouchableOpacity key={`${e.start}-${e.end}`} onPress={() => clickEntity(i)}
              style={[styles.chip, { backgroundColor: c.bg, borderColor: c.fg }, e.doubt && styles.entityDoubt, on && styles.entitySelected]}>
              <Text style={[styles.chipWord, { color: c.fg }]}>{e.word}</Text>
              <Text style={[styles.chipLabel, { backgroundColor: c.fg }]}>{c.name}</Text>
              <Text style={styles.chipMeta}>{e.manual ? 'edited' : e.score !== undefined ? `${Math.round(e.score * 100)}%` : ''}{e.doubt ? ' · doubt' : ''}</Text>
            </TouchableOpacity>
          );
        })}
      </View>
      {editable ? <Text style={styles.muted}>To tag new words, switch the output style to Color encoded or Inline tags.</Text> : null}
    </>
  );

  const selectedEntity = sel?.kind === 'entity' ? ents[sel.index] : null;
  const toolBtn = (label: string, onPress: () => void, opts: { disabled?: boolean; kind?: 'green' | 'blue' } = {}) => (
    <TouchableOpacity onPress={onPress} disabled={opts.disabled}
      style={[styles.toolBtn, opts.kind === 'green' && styles.toolGreen, opts.kind === 'blue' && styles.toolBlue, opts.disabled && styles.off]}>
      <Text style={[styles.toolBtnText, !!opts.kind && styles.toolBtnTextLight]}>{label}</Text>
    </TouchableOpacity>
  );

  return (
    <View>
      {/* status line */}
      <View style={styles.statusRow}>
        <Text style={[styles.sentenceCount, thisChecked && styles.countChecked]}>
          {segments ? `${sentence.label}  (${(idx + 1).toLocaleString()} / ${sentences.length.toLocaleString()})` : `Sentence ${idx + 1} / ${sentences.length}`}
          {thisChecked ? '  ✓' : ''}
        </Text>
        {tracking ? (
          <Text style={styles.progress}>{`${done.toLocaleString()} / ${sentences.length.toLocaleString()} ${unit}s checked`}</Text>
        ) : null}
        <Text style={styles.muted}>
          {`${ents.length} entit${ents.length === 1 ? 'y' : 'ies'}`}{corrected ? ` · ${corrected} edited` : ''}{doubtful ? ` · ${doubtful} doubt` : ''}
        </Text>
        {editable ? (
          <Text style={[styles.saveState, dirty ? styles.saveStateDirty : styles.saveStateClean]}>{dirty ? 'Unsaved changes' : 'Saved'}</Text>
        ) : null}
      </View>

      {/* the sentence */}
      <View style={styles.sentenceBox}>{style === 'list' ? renderList() : renderSentence()}</View>
      {editable && style !== 'list' && !sel ? (
        <Text style={styles.muted}>Click a word to tag it (click a second word to mark a phrase), or click a coloured entity to change it.</Text>
      ) : null}

      {/* what is selected */}
      {span ? (
        <View style={styles.selBar}>
          <Text style={styles.selText} numberOfLines={2}>{`Selected: "${text.slice(span.start, span.end)}" - now click a tag below${Platform.OS === 'web' ? ' (or press 1-9)' : ''}`}</Text>
          <TouchableOpacity onPress={() => setSel(null)}><Text style={styles.selLink}>Cancel</Text></TouchableOpacity>
        </View>
      ) : null}
      {selectedEntity ? (
        <View style={styles.selBar}>
          <Text style={styles.selText} numberOfLines={2}>
            {`"${selectedEntity.word}" · ${colorOf(selectedEntity.entity_group).name}`}
            {selectedEntity.manual ? ' · edited by you' : selectedEntity.score !== undefined ? ` · model ${Math.round(selectedEntity.score * 100)}%` : ''}
            {selectedEntity.doubt ? ' · marked Doubt' : ''}
            {editable ? ' - click a tag below to change it' : ''}
          </Text>
          {editable ? (
            <>
              <TouchableOpacity onPress={markDoubt}><Text style={styles.selLink}>{selectedEntity.doubt ? 'Not in doubt' : 'Doubt'}</Text></TouchableOpacity>
              <TouchableOpacity onPress={remove}><Text style={[styles.selLink, styles.selDanger]}>Remove</Text></TouchableOpacity>
            </>
          ) : null}
          <TouchableOpacity onPress={() => setSel(null)}><Text style={styles.selLink}>Close</Text></TouchableOpacity>
        </View>
      ) : null}

      {/* toolbar, as in the CFILT tool: output style on the left, the actions on the right */}
      <View style={styles.toolbar}>
        <View style={styles.styleWrap}>
          <Text style={styles.toolLabel}>Output style:</Text>
          <View>
            <TouchableOpacity style={styles.dropBtn} onPress={() => setMenuOpen(!menuOpen)}>
              <Text style={styles.dropBtnText}>{`${STYLE_NAMES[style]}  ${menuOpen ? '▲' : '▼'}`}</Text>
            </TouchableOpacity>
            {menuOpen ? (
              <View style={styles.menu}>
                {(Object.keys(STYLE_NAMES) as OutputStyle[]).map((k) => (
                  <TouchableOpacity key={k} style={styles.menuItem} onPress={() => { setStyle(k); setMenuOpen(false); setSel(null); }}>
                    <Text style={[styles.menuText, k === style && styles.menuTextOn]}>{STYLE_NAMES[k]}</Text>
                  </TouchableOpacity>
                ))}
              </View>
            ) : null}
          </View>
        </View>
        <View style={styles.actions}>
          {editable ? toolBtn('Undo', undo, { disabled: !past.length || !!busy }) : null}
          {editable ? toolBtn('Clear Tags', clearTags, { disabled: !!busy }) : null}
          {toolBtn('◀ Previous', () => go(-1), { disabled: idx === 0 })}
          {toolBtn('Next ▶', () => go(1), { disabled: idx >= sentences.length - 1 })}
          {editable && onTagSentence ? toolBtn(busy === 'tag' ? 'Tagging…' : `Tag ${Unit}`, tagSentence, { disabled: !!busy, kind: 'green' }) : null}
          {editable && ai ? toolBtn(busy === 'ai' ? 'Asking AI…' : `AI Tag ${Unit}`, aiTag, { disabled: !!busy, kind: 'green' }) : null}
          {editable && ai ? toolBtn('Ask AI', askAi, { disabled: !!busy }) : null}
          {editable && onSave ? toolBtn(busy === 'save' ? 'Saving…' : 'Save', save, { disabled: !!busy || !dirty, kind: 'blue' }) : null}
        </View>
      </View>
      {editable && ai && (aiTips || busy === 'ai') ? (
        <View style={styles.aiBox}>
          <Text style={styles.aiNote}>{ai.notice} Suggestions can be wrong: accept only what is right.</Text>
          {(aiTips || []).map((t, k) => (
            <View key={`${t.action}-${t.start}-${k}`} style={styles.aiRow}>
              <Text style={styles.aiText}>
                {t.action === 'add' ? `Add "${t.word}" as ${t.label}` : t.action === 'relabel' ? `Change "${t.word}" to ${t.label}` : `Remove "${t.word}" (${t.label})`}
                {t.reason ? `  ·  ${t.reason}` : ''}
              </Text>
              {toolBtn('Accept', () => applyTip(k), { kind: 'green' })}
              {toolBtn('Skip', () => setAiTips(aiTips!.filter((_, j) => j !== k)))}
            </View>
          ))}
        </View>
      ) : null}
      {tracking ? (
        <View style={styles.checkRow}>
          {editable && onSave ? (
            <TouchableOpacity onPress={toggleChecked} disabled={!!busy} style={[styles.checkBtn, thisChecked && styles.checkBtnOn, !!busy && styles.off]}>
              <Text style={[styles.checkBtnText, thisChecked && styles.checkBtnTextOn]}>{thisChecked ? `✓ ${Unit} checked (undo)` : `✓ Mark ${unit} checked, next`}</Text>
            </TouchableOpacity>
          ) : null}
          {toolBtn('Next unchecked ▶', nextOpen, { disabled: done === sentences.length })}
        </View>
      ) : null}
      {/* finding the way in a long text */}
      <View style={styles.checkRow}>
        {toolBtn(`Next doubt (${doubtMarks.length.toLocaleString()}) ▶`, () => nextFlagged(doubtMarks, 'No entity is marked Doubt.'), { disabled: !doubtMarks.length })}
        {toolBtn(`Low score < ${Math.round(LOW_SCORE * 100)}% (${lowMarks.length.toLocaleString()}) ▶`,
          () => nextFlagged(lowMarks, 'No entity has a low model score.'), { disabled: !lowMarks.length })}
        <View style={styles.findWrap}>
          <TextInput style={[styles.goInput, styles.findInput]} value={query} onChangeText={(v) => { setQuery(v); setFound(null); }} onSubmitEditing={find}
            placeholder="Find a word" placeholderTextColor="#9aa3b5" maxLength={100} />
          {toolBtn('Find ▶', find, { disabled: !query.trim() })}
          {sentences.length > 1 ? (
            <>
              <TextInput style={styles.goInput} value={goTo} onChangeText={setGoTo} onSubmitEditing={jump} placeholder={`Go to ${unit} #`}
                placeholderTextColor="#9aa3b5" keyboardType="number-pad" maxLength={7} />
              {toolBtn('Go', jump)}
            </>
          ) : null}
        </View>
      </View>
      {notice ? (
        <Text style={[styles.notice, notice.type === 'ok' && styles.noticeOk, notice.type === 'err' && styles.noticeErr]}>{notice.msg}</Text>
      ) : null}
      {!editable && readOnlyNote ? <Text style={styles.muted}>{readOnlyNote}</Text> : null}

      {/* tag legend: also the tag picker */}
      <View style={styles.legendBox}>
        <View style={styles.legendHead}>
          <Text style={styles.legendTitle}>Tag legend</Text>
          {editable && !adding ? (
            <TouchableOpacity style={styles.addLabelBtn} onPress={() => setAdding(true)}>
              <Text style={styles.addLabelText}>Add new label</Text>
            </TouchableOpacity>
          ) : null}
        </View>
        <View style={styles.chips}>
          {labels.map((key, n) => {
            const c = colorOf(key);
            const custom = customLabels.includes(key);
            return (
              <View key={key} style={styles.legendItem}>
                <TouchableOpacity onPress={() => applyLabel(key)} disabled={!editable}
                  style={[styles.legendChip, { backgroundColor: c.bg, borderColor: c.fg }]}>
                  <Text style={[styles.legendChipText, { color: c.fg }]}>
                    {Platform.OS === 'web' && editable && n < 9 ? `${n + 1}  ` : ''}{c.name}
                  </Text>
                </TouchableOpacity>
                {custom && editable ? (
                  <TouchableOpacity onPress={() => removeCustomLabel(key)} accessibilityLabel={`Remove tag ${key}`} style={styles.legendRemoveBtn}>
                    <Text style={[styles.legendRemove, { color: c.fg }]}>×</Text>
                  </TouchableOpacity>
                ) : null}
              </View>
            );
          })}
          <TouchableOpacity onPress={markDoubt} disabled={!editable} style={[styles.legendChip, styles.doubtChip]}>
            <Text style={[styles.legendChipText, styles.doubtChipText]}>Doubt</Text>
          </TouchableOpacity>
        </View>
        {adding ? (
          <View style={styles.addRow}>
            <TextInput style={styles.addInput} value={newLabel} onChangeText={setNewLabel} autoFocus maxLength={20}
              placeholder="New tag, e.g. FESTIVAL" placeholderTextColor="#9aa3b5" onSubmitEditing={addLabel} />
            {toolBtn('Add', addLabel, { kind: 'blue' })}
            {toolBtn('Cancel', () => { setAdding(false); setNewLabel(''); })}
          </View>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  aiBox: { borderWidth: 1, borderColor: '#c4b5fd', backgroundColor: '#faf5ff', borderRadius: 8, padding: 8, marginTop: 8, gap: 6 },
  aiNote: { fontSize: 11, color: '#6b21a8' },
  aiRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6 },
  aiText: { fontSize: 13, color: '#1f2937', flexShrink: 1, minWidth: 200 },
  statusRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 8 },
  sentenceCount: { fontSize: 12, fontWeight: '700', color: '#fff', backgroundColor: '#6b7280', paddingHorizontal: 8, paddingVertical: 3, borderRadius: 6 },
  countChecked: { backgroundColor: '#16a34a' },
  progress: { fontSize: 12, fontWeight: '700', color: '#15803d' },
  checkRow: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginTop: 10 },
  checkBtn: { borderWidth: 1, borderColor: '#16a34a', borderRadius: 6, paddingHorizontal: 12, paddingVertical: 7, backgroundColor: '#fff' },
  checkBtnOn: { backgroundColor: '#16a34a' },
  checkBtnText: { fontSize: 13, fontWeight: '700', color: '#15803d' },
  checkBtnTextOn: { color: '#fff' },
  goInput: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6, paddingHorizontal: 8, paddingVertical: 6, fontSize: 13, width: 120, color: '#1a1f36' },
  findWrap: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6 },
  findInput: { width: 150 },
  found: { backgroundColor: '#fde68a' },
  foundEntity: { borderWidth: 2, borderColor: '#f59e0b' },
  saveState: { fontSize: 12, fontWeight: '700', marginLeft: 'auto' as any },
  saveStateDirty: { color: '#b45309' },
  saveStateClean: { color: '#16a34a' },
  muted: { fontSize: 12, color: '#6b7280', marginTop: 6 },

  sentenceBox: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 8, padding: 14, backgroundColor: '#fff', minHeight: 90 },
  sentence: { fontSize: 17, lineHeight: 34, color: '#1a1f36' },
  sentencePlain: { fontSize: 15, lineHeight: 24, color: '#374151', marginBottom: 8 },
  tokenSelected: { backgroundColor: '#ddd6fe', textDecorationLine: 'underline', color: '#4c1d95' },
  entity: { fontWeight: '600', borderRadius: 4, paddingHorizontal: 3 },
  entityTag: { fontSize: 10, fontWeight: '800' },
  entityDoubt: { borderWidth: 1.5, borderStyle: 'dashed', borderColor: '#dc2626' },
  entitySelected: { borderWidth: 2, borderColor: '#111827' },
  inlineEntity: { fontWeight: '700', fontFamily: Platform.OS === 'web' ? 'monospace' : undefined },
  inlineSelected: { backgroundColor: '#ede9fe' },

  selBar: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 12, backgroundColor: '#f5f3ff', borderRadius: 8, padding: 10, marginTop: 8 },
  selText: { flex: 1, minWidth: 180, fontSize: 13, color: '#312e81' },
  selLink: { fontSize: 13, fontWeight: '700', color: '#7c3aed' },
  selDanger: { color: '#dc2626' },

  toolbar: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginTop: 12, zIndex: 10 },
  styleWrap: { flexDirection: 'row', alignItems: 'center', gap: 8, zIndex: 10 },
  toolLabel: { fontSize: 13, color: '#374151' },
  dropBtn: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6, paddingHorizontal: 10, paddingVertical: 7, backgroundColor: '#fff', minWidth: 140 },
  dropBtnText: { fontSize: 13, color: '#1a1f36' },
  menu: {
    position: 'absolute', top: 36, left: 0, right: 0, backgroundColor: '#fff', borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6,
    zIndex: 20, elevation: 6, shadowColor: '#000', shadowOpacity: 0.12, shadowRadius: 8, shadowOffset: { width: 0, height: 4 },
  },
  menuItem: { paddingHorizontal: 10, paddingVertical: 8 },
  menuText: { fontSize: 13, color: '#374151' },
  menuTextOn: { fontWeight: '700', color: '#7c3aed' },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  toolBtn: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6, paddingHorizontal: 11, paddingVertical: 7, backgroundColor: '#fff' },
  toolGreen: { backgroundColor: '#5cb85c', borderColor: '#4cae4c' },
  toolBlue: { backgroundColor: '#428bca', borderColor: '#357ebd' },
  toolBtnText: { fontSize: 13, color: '#1a1f36', fontWeight: '600' },
  toolBtnTextLight: { color: '#fff' },
  off: { opacity: 0.45 },

  notice: { fontSize: 13, color: '#1d4ed8', marginTop: 8 },
  noticeOk: { color: '#15803d' },
  noticeErr: { color: '#b91c1c' },

  legendBox: { marginTop: 14, paddingTop: 12, borderTopWidth: 3, borderTopColor: '#111827' },
  legendHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 },
  legendTitle: { fontSize: 14, fontWeight: '800', color: '#111827' },
  addLabelBtn: { borderWidth: 1, borderColor: '#93c5fd', borderRadius: 14, paddingHorizontal: 12, paddingVertical: 5 },
  addLabelText: { fontSize: 12, color: '#2563eb', fontWeight: '600' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  legendChip: { flexDirection: 'row', alignItems: 'center', borderWidth: 1, borderRadius: 6, paddingHorizontal: 12, paddingVertical: 8, minWidth: 80, justifyContent: 'center' },
  legendChipText: { fontSize: 13, fontWeight: '700' },
  legendItem: { flexDirection: 'row', alignItems: 'center' },
  legendRemoveBtn: { paddingHorizontal: 6, paddingVertical: 4 },
  legendRemove: { fontSize: 15, fontWeight: '800' },
  doubtChip: { backgroundColor: '#a3a35a', borderColor: '#8a8a45' },
  doubtChipText: { color: '#fff' },
  addRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 10, flexWrap: 'wrap' },
  addInput: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6, paddingHorizontal: 10, paddingVertical: 7, fontSize: 13, minWidth: 180, color: '#1a1f36' },

  chip: { flexDirection: 'row', alignItems: 'center', gap: 6, borderWidth: 1, borderRadius: 16, paddingHorizontal: 10, paddingVertical: 5 },
  chipWord: { fontSize: 13, fontWeight: '700' },
  chipLabel: { fontSize: 10, fontWeight: '700', color: '#fff', paddingHorizontal: 6, paddingVertical: 2, borderRadius: 8, overflow: 'hidden' },
  chipMeta: { fontSize: 11, color: '#6b7280' },
});

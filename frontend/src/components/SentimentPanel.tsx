// Shows a sentiment result (overall + every sentence) and lets a person correct the labels, then save.
import React, { useEffect, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet } from 'react-native';
import {
  SentimentResult, SentimentLabel, SENTIMENT_LABELS, SENTIMENT_COLORS,
  nextLabel, setSentenceLabel, setOverallLabel, countLabels,
} from '../utils/sentiment';

interface Props {
  text: string;
  result: SentimentResult;
  editable: boolean;
  readOnlyNote?: string;
  onSave?: (result: SentimentResult) => Promise<void>;
}

function Chip({ label, onPress, small }: { label: SentimentLabel; onPress?: () => void; small?: boolean }) {
  const c = SENTIMENT_COLORS[label];
  const body = (
    <View style={[styles.chip, small && styles.chipSmall, { backgroundColor: c.bg, borderColor: c.text }]}>
      <Text style={[styles.chipText, small && styles.chipTextSmall, { color: c.text }]}>{c.name}</Text>
    </View>
  );
  return onPress ? <TouchableOpacity onPress={onPress} accessibilityLabel={`${c.name}: tap to change`}>{body}</TouchableOpacity> : body;
}

export default function SentimentPanel({ text, result, editable, readOnlyNote, onSave }: Props) {
  const [current, setCurrent] = useState<SentimentResult>(result);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { setCurrent(result); setDirty(false); setError(''); }, [result]);

  const change = (next: SentimentResult) => { setCurrent(next); setDirty(true); setError(''); };
  const save = async () => {
    if (!onSave) return;
    setSaving(true); setError('');
    try {
      await onSave(current);
      setDirty(false);
    } catch (e: any) {
      setError(e?.response?.data?.detail || 'Saving the corrections failed.');
    } finally {
      setSaving(false);
    }
  };

  const o = current.overall;
  const counts = countLabels(current);
  return (
    <View>
      <View style={styles.overallRow}>
        <Text style={styles.overallLabel}>Overall</Text>
        <Chip label={o.label} />
        {!o.manual && typeof o.score === 'number' ? <Text style={styles.score}>{`${Math.round(o.score * 100)}% sure`}</Text> : null}
        {o.manual ? <Text style={styles.manual}>corrected</Text> : null}
        {o.mixed ? <Text style={styles.mixed}>Mixed: has clearly positive and clearly negative sentences</Text> : null}
      </View>
      {editable ? (
        <View style={styles.setRow}>
          <Text style={styles.hint}>Set overall:</Text>
          {SENTIMENT_LABELS.map((l) => (
            <TouchableOpacity key={l} onPress={() => change(setOverallLabel(current, l))}
              style={[styles.setBtn, o.label === l && { borderColor: SENTIMENT_COLORS[l].text }]}>
              <Text style={[styles.setBtnText, { color: SENTIMENT_COLORS[l].text }]}>{SENTIMENT_COLORS[l].name}</Text>
            </TouchableOpacity>
          ))}
        </View>
      ) : null}

      <Text style={styles.counts}>
        {`${current.sentences.length} sentence${current.sentences.length === 1 ? '' : 's'}: `
          + SENTIMENT_LABELS.slice().reverse().map((l) => `${counts[l]} ${l}`).join(' · ')}
        {editable ? '   (tap a label to change it)' : ''}
      </Text>
      <View style={styles.list}>
        {current.sentences.map((s, i) => (
          <View key={`${s.start}-${s.end}`} style={[styles.sentence, { borderLeftColor: SENTIMENT_COLORS[s.label].text }]}>
            <Text style={styles.sentenceText}>{text.slice(s.start, s.end)}</Text>
            <View style={styles.sentenceMeta}>
              <Chip small label={s.label} onPress={editable ? () => change(setSentenceLabel(current, i, nextLabel(s.label))) : undefined} />
              {s.manual ? <Text style={styles.manual}>corrected</Text>
                : typeof s.score === 'number' ? <Text style={styles.score}>{`${Math.round(s.score * 100)}%`}</Text> : null}
            </View>
          </View>
        ))}
      </View>

      {current.note ? <Text style={styles.note}>{current.note}</Text> : null}
      {editable && onSave ? (
        <TouchableOpacity style={[styles.saveBtn, (!dirty || saving) && styles.saveBtnOff]} onPress={save} disabled={!dirty || saving}>
          <Text style={styles.saveBtnText}>{saving ? 'Saving…' : dirty ? 'Save sentiment corrections' : 'Saved'}</Text>
        </TouchableOpacity>
      ) : !editable && readOnlyNote ? <Text style={styles.note}>{readOnlyNote}</Text> : null}
      {error ? <Text style={styles.error}>{error}</Text> : null}
      <Text style={styles.footer}>
        {'Labels come from a machine-learning model and can be wrong, especially for sarcasm, mixed or very short text. '
          + (current.model ? `Model: ${current.model.split('@')[0]}` : '')}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  overallRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 6 },
  overallLabel: { fontWeight: '700', color: '#1e293b', fontSize: 14 },
  chip: { borderWidth: 1, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 4 },
  chipSmall: { paddingHorizontal: 8, paddingVertical: 2 },
  chipText: { fontWeight: '700', fontSize: 13 },
  chipTextSmall: { fontSize: 11 },
  score: { color: '#64748b', fontSize: 12 },
  manual: { color: '#7c3aed', fontSize: 11, fontWeight: '600' },
  mixed: { color: '#b45309', fontSize: 12, fontWeight: '600' },
  setRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginBottom: 8 },
  hint: { color: '#64748b', fontSize: 12 },
  setBtn: { borderWidth: 1, borderColor: '#e2e8f0', borderRadius: 6, paddingHorizontal: 8, paddingVertical: 3, backgroundColor: '#fff' },
  setBtnText: { fontSize: 12, fontWeight: '600' },
  counts: { color: '#475569', fontSize: 12, marginBottom: 6 },
  list: { gap: 6 },
  sentence: { borderLeftWidth: 4, backgroundColor: '#f8fafc', borderRadius: 6, paddingVertical: 6, paddingHorizontal: 10 },
  sentenceText: { color: '#0f172a', fontSize: 14, lineHeight: 20 },
  sentenceMeta: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 4 },
  note: { color: '#b45309', fontSize: 12, marginTop: 8 },
  saveBtn: { marginTop: 10, backgroundColor: '#7c3aed', borderRadius: 8, paddingVertical: 8, alignItems: 'center' },
  saveBtnOff: { backgroundColor: '#c4b5fd' },
  saveBtnText: { color: '#fff', fontWeight: '700' },
  error: { color: '#dc2626', fontSize: 12, marginTop: 6 },
  footer: { color: '#94a3b8', fontSize: 11, marginTop: 8 },
});

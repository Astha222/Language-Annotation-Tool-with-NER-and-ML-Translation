// Correct the entities of a saved document piece by piece: line by line or sentence by sentence (PDF, Word, text), row by row or column
// by column (Excel, CSV). Each piece can be marked as checked; the progress is saved with the entry, so the next time the editor opens at
// the first piece that is not checked yet. The entities and the layout come from the server (GET /api/annotations/{id} and
// /structure); the caller decides how saving works (Review resets the review status when entities change).
import React, { useEffect, useMemo, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, ActivityIndicator } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import EntityEditor, { SaveWhat } from './EntityEditor';
import { useAiAssist } from '../utils/llmAssist';
import { EditEntity, Span, allPlaced, placeEntities } from '../utils/entityEdit';
import {
  Layout, Mode, MODE_NAMES, UNIT_NAMES, modesFor, lineSegments, sentenceSegments, rowSegments, tableColumns, columnSegments, isSpreadsheetName,
} from '../utils/docSegments';

interface Props {
  annotationId: number;
  token: string | null;
  editable: boolean;
  readOnlyNote?: string;
  /** Save corrections and/or checked parts. Default: PUT /api/annotations/{id}. */
  onSave?: (entities: EditEntity[], checked: Span[], what: SaveWhat) => Promise<void>;
  onTagSentence?: (piece: string, lang: string) => Promise<any[]>;
  onDirtyChange?: (dirty: boolean) => void;
  onClose?: () => void;
}

interface Loaded { text: string; entities: any[]; layout: Layout | null; checked: Span[]; name: string | null; lang: string }

/**
 * Saving with the Review page's rule: changed entities go through PATCH, which sets the review status back to Pending (the content
 * changed); marking parts as checked alone goes through PUT, which keeps the review status. Resolves to the saved entry.
 */
export function saveWithReviewRule(annotationId: number, token: string | null) {
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  return async (entities: EditEntity[], checked: Span[], what: SaveWhat): Promise<any> => {
    const body: Record<string, any> = { checked: checked.map((s) => [s.start, s.end]) };
    if (what.entities) {
      body.ner_tags = JSON.stringify(entities);
      return (await axios.patch(`${BACKEND_URL}/api/annotations/${annotationId}`, body, auth)).data;
    }
    return (await axios.put(`${BACKEND_URL}/api/annotations/${annotationId}`, body, auth)).data;
  };
}

export default function DocumentEditor({ annotationId, token, editable, readOnlyNote, onSave, onTagSentence, onDirtyChange, onClose }: Props) {
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState('');
  const [mode, setMode] = useState<Mode>('line');
  const [column, setColumn] = useState('');
  const ai = useAiAssist(editable ? token : null);
  const [current, setCurrent] = useState<EditEntity[]>([]);          // the editor's entities, for units that follow entities

  const auth = { headers: { Authorization: `Bearer ${token}` } };

  useEffect(() => {
    let alive = true;
    setData(null); setError('');
    Promise.all([
      axios.get(`${BACKEND_URL}/api/annotations/${annotationId}`, auth),
      axios.get(`${BACKEND_URL}/api/annotations/${annotationId}/structure`, auth),
    ]).then(([a, s]) => {
      if (!alive) return;
      let entities: any[] = [];
      try { entities = a.data.ner_tags ? JSON.parse(a.data.ner_tags) : []; } catch { entities = []; }
      const text: string = a.data.original_text || '';
      const layout: Layout | null = s.data.layout || null;
      const checked: Span[] = (s.data.checked || []).map(([start, end]: [number, number]) => ({ start, end }));
      setData({ text, entities, layout, checked, name: a.data.source_name || null, lang: a.data.source_lang || 'auto' });
      setCurrent(placeEntities(text, entities));
      setMode(modesFor(layout, a.data.source_name)[0]);
    }).catch((e) => {
      if (alive) setError(e?.response?.data?.detail || 'Could not load the document');
    });
    return () => { alive = false; };
  }, [annotationId]);

  const columns = useMemo(() => (data ? tableColumns(data.text, data.layout) : []), [data]);
  useEffect(() => { if (columns.length && !columns.some((c) => c.key === column)) setColumn(columns[0].key); }, [columns]);

  // Units follow the entities the editor opened with (a boundary never cuts an entity); they are worked out again only when the mode,
  // the column or the document changes, not after every correction.
  const segments = useMemo(() => {
    if (!data) return [];
    const placed = current;
    if (mode === 'line') return lineSegments(data.text, data.layout, placed);
    if (mode === 'sentence') return sentenceSegments(data.text, placed);
    if (mode === 'row') return rowSegments(data.text, data.layout);
    const col = columns.find((c) => c.key === column);
    return col ? columnSegments(data.layout, col.key, col.name) : [];
  }, [data, mode, column, columns]);

  const save = onSave ?? (async (entities: EditEntity[], checked: Span[], what: SaveWhat) => {
    const body: Record<string, any> = { checked: checked.map((s) => [s.start, s.end]) };
    if (what.entities) body.ner_tags = JSON.stringify(entities);
    await axios.put(`${BACKEND_URL}/api/annotations/${annotationId}`, body, auth);
  });

  if (error) return <Text style={styles.error}>{error}</Text>;
  if (!data) return <View style={styles.loading}><ActivityIndicator color="#7c3aed" /><Text style={styles.muted}>Loading the document…</Text></View>;
  // An entry that holds only a summary of its entities (word and count, no place in the text) cannot be corrected piece by piece.
  if (data.entities.length && !allPlaced(data.entities)) {
    return <Text style={styles.error}>This entry keeps only a summary of its entities (no place in the text), so they cannot be corrected here.</Text>;
  }

  const modes = modesFor(data.layout, data.name);
  const oldSheet = isSpreadsheetName(data.name) && data.layout?.kind !== 'table';

  return (
    <View>
      <View style={styles.head}>
        <View style={styles.modes}>
          {modes.map((m) => (
            <TouchableOpacity key={m} onPress={() => setMode(m)} style={[styles.modeChip, m === mode && styles.modeChipOn]}>
              <Text style={[styles.modeText, m === mode && styles.modeTextOn]}>{MODE_NAMES[m]}</Text>
            </TouchableOpacity>
          ))}
        </View>
        {onClose ? <TouchableOpacity onPress={onClose}><Text style={styles.link}>Back to the summary</Text></TouchableOpacity> : null}
      </View>
      {mode === 'column' ? (
        <View style={styles.columns}>
          <Text style={styles.muted}>Column:</Text>
          {columns.map((c) => (
            <TouchableOpacity key={c.key} onPress={() => setColumn(c.key)} style={[styles.colChip, c.key === column && styles.colChipOn]}>
              <Text style={[styles.colText, c.key === column && styles.colTextOn]} numberOfLines={1}>{`${c.name} (${c.cells})`}</Text>
            </TouchableOpacity>
          ))}
        </View>
      ) : null}
      {oldSheet ? <Text style={styles.muted}>This entry was saved before cell places were kept, so column mode needs a new analysis of the file.</Text> : null}
      {segments.length === 0 ? (
        <Text style={styles.muted}>Nothing to show in this column.</Text>
      ) : (
        <EntityEditor
          text={data.text}
          initialEntities={data.entities}
          editable={editable}
          readOnlyNote={readOnlyNote}
          segments={segments}
          unitName={UNIT_NAMES[mode]}
          initialChecked={data.checked}
          onSave={save}
          onChange={setCurrent}
          onDirtyChange={onDirtyChange}
          onTagSentence={onTagSentence ? (piece) => onTagSentence(piece, data.lang) : undefined}
          ai={ai}
          lang={data.lang}
        />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  loading: { flexDirection: 'row', alignItems: 'center', gap: 8, padding: 12 },
  error: { fontSize: 13, color: '#b91c1c', padding: 8 },
  muted: { fontSize: 12, color: '#6b7280', marginBottom: 6 },
  head: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10 },
  modes: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  modeChip: { borderWidth: 1, borderColor: '#c4b5fd', borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6, backgroundColor: '#fff' },
  modeChipOn: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  modeText: { fontSize: 13, fontWeight: '600', color: '#6d28d9' },
  modeTextOn: { color: '#fff' },
  link: { fontSize: 13, fontWeight: '700', color: '#7c3aed' },
  columns: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 6, marginBottom: 10 },
  colChip: { borderWidth: 1, borderColor: '#d1d5db', borderRadius: 6, paddingHorizontal: 10, paddingVertical: 5, backgroundColor: '#fff', maxWidth: 240 },
  colChipOn: { borderColor: '#2563eb', backgroundColor: '#eff6ff' },
  colText: { fontSize: 12, color: '#374151' },
  colTextOn: { color: '#1d4ed8', fontWeight: '700' },
});

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ScrollView, ActivityIndicator, Platform } from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';
import { Pager, Pill, errorText, istTime, ui } from '../components/adminUi';
import { KIND_LABEL } from '../components/AdminTasks';
import EntityEditor from '../components/EntityEditor';
import { EditEntity, allPlaced, forSaving, placeEntities } from '../utils/entityEdit';
import { Mode, MODE_NAMES, UNIT_NAMES, lineSegments, sentenceSegments } from '../utils/docSegments';
import { useAiAssist } from '../utils/llmAssist';

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const PER_PAGE = 30;
const LABELS = ['PER', 'ORG', 'LOC', 'MISC'];
const STATUS: Record<string, string> = {
  assigned: 'New', in_progress: 'In progress', submitted: 'Submitted: waiting for the admin', returned: 'Sent back: please change it', approved: 'Approved',
};
const OPEN = ['assigned', 'in_progress', 'returned'];

// The whole task text (at most 100,000 characters) from its pages, for the entity editor.
async function readWholeText(id: number, auth: any): Promise<string> {
  const first = (await axios.get(`${BACKEND_URL}/api/tasks/${id}/text`, { ...auth, params: { page: 1 } })).data;
  const parts = [first.text as string];
  for (let p = 2; p <= first.pages; p++) parts.push((await axios.get(`${BACKEND_URL}/api/tasks/${id}/text`, { ...auth, params: { page: p } })).data.text);
  return parts.join('');
}

export default function TasksScreen() {
  const { token, can } = useAuth();
  const ai = useAiAssist(token);
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const [tasks, setTasks] = useState<any[] | null>(null);
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [task, setTask] = useState<any>(null);                // the open task, with the saved work
  const [page, setPage] = useState<any>(null);                // one page of its text
  const [entities, setEntities] = useState<any[]>([]);        // the work being changed here
  const [translation, setTranslation] = useState('');
  const [dirty, setDirty] = useState(false);
  const [entityPage, setEntityPage] = useState(1);
  const [word, setWord] = useState('');
  const [label, setLabel] = useState('PER');
  const [job, setJob] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  // Entity editor (the one of the Annotate and Review pages) on the whole task text
  const [fullText, setFullText] = useState<string | null>(null);
  const [seed, setSeed] = useState<{ key: number; entities: any[] }>({ key: 0, entities: [] });   // a new key = a fresh editor
  const [entDirty, setEntDirty] = useState(false);
  const [mode, setMode] = useState<Mode>('line');
  const taskRef = useRef<any>(null);
  taskRef.current = task;
  const stop = useRef(false);
  useEffect(() => () => { stop.current = true; }, []);

  const say = (text: string, bad = false) => setMessage({ text, bad });

  const load = useCallback(async () => {
    try { setTasks((await axios.get(`${BACKEND_URL}/api/tasks`, auth)).data.tasks); }
    catch (err) { say(errorText(err, 'Could not load your tasks'), true); }
  }, [token]);
  useEffect(() => { load(); }, [load]);

  // A loaded task replaces everything on the page, including the editor (after opening, running or submitting).
  const take = (t: any) => {
    setTask(t); setEntities(t.entities || []); setTranslation(t.translation || ''); setDirty(false);
    setSeed((s) => ({ key: s.key + 1, entities: t.entities || [] })); setEntDirty(false);
  };
  const confirmLeave = () => !((dirty || entDirty) && Platform.OS === 'web' && typeof window !== 'undefined'
    && !window.confirm('Your changes are not saved. Leave the task anyway?'));

  const readPage = async (id: number, p = 1) => {
    try { setPage((await axios.get(`${BACKEND_URL}/api/tasks/${id}/text`, { ...auth, params: { page: p } })).data); }
    catch { setPage(null); }
  };

  const follow = async (id: number, jobId: string) => {
    setJob({ stage: 'Queued', progress: 0 });
    for (let failures = 0; !stop.current;) {
      await sleep(1500);
      let j: any;
      try { j = (await axios.get(`${BACKEND_URL}/api/jobs/${jobId}`, auth)).data; failures = 0; }
      catch (e: any) { if (e?.response?.status === 404 || ++failures >= 5) { setJob(null); say(errorText(e, 'Lost the analysis'), true); return; } continue; }
      setJob(j);
      if (j.status === 'done' || (j.status !== 'queued' && j.status !== 'running')) {
        setJob(null);
        if (j.status !== 'done') say(j.error || 'The analysis did not finish.', true);
        else say((j.warnings || []).join(' ') || 'Done. The result is below; check it, correct it, then submit.');
        take((await axios.get(`${BACKEND_URL}/api/tasks/${id}`, auth)).data);
        return;
      }
    }
  };

  const openTask = async (id: number) => {
    setMessage(null);
    try {
      const t = (await axios.get(`${BACKEND_URL}/api/tasks/${id}`, auth)).data;
      take(t); setEntityPage(1); setPage(null); setFullText(null);
      if (t.status !== 'approved') {
        readPage(id);
        if (t.task.kind !== 'translate') {
          readWholeText(id, auth).then((txt) => {
            if (taskRef.current?.id !== id) return;
            setFullText(txt);
            setMode(lineSegments(txt, null).length > 1 ? 'line' : 'sentence');
          }).catch(() => {});
        }
      }
      if (t.job) follow(id, t.job.id);
    } catch (err) { say(errorText(err, 'Could not open the task'), true); }
  };

  const act = async (work: () => Promise<void>, failed: string) => {
    setBusy(true); setMessage(null);
    try { await work(); } catch (err) { say(errorText(err, failed), true); } finally { setBusy(false); }
  };

  const runTask = () => act(async () => {
    const r = await axios.post(`${BACKEND_URL}/api/tasks/${task.id}/run`, {}, auth);
    follow(task.id, r.data.job_id);
  }, 'The analysis could not start');

  // With the editor, its own Save button saves the entities; the page's Save is for the translation (and the old entity list).
  const editorOn = (t: any = task) => !!t && t.task.kind !== 'translate' && fullText !== null && (!(t.entities || []).length || allPlaced(t.entities));
  const saveBody = () => ({
    version: task.version,
    ...(task.task.kind !== 'translate' && (!editorOn() || entDirty) ? { entities: editorOn() ? forSaving(entities) : entities } : {}),
    ...(task.task.kind !== 'ner' ? { translation } : {}),
  });

  const save = () => act(async () => {
    take((await axios.put(`${BACKEND_URL}/api/tasks/${task.id}/draft`, saveBody(), auth)).data);
    say('Saved.');
  }, 'Could not save');

  // The editor's Save: only the entities. The page keeps its place in the editor and any translation not saved yet.
  const saveEntities = async (list: EditEntity[]) => {
    const cur = taskRef.current;
    const saved = (await axios.put(`${BACKEND_URL}/api/tasks/${cur.id}/draft`, { version: cur.version, entities: list }, auth)).data;
    setTask(saved);
  };
  const tagPiece = async (piece: string): Promise<any[]> => {
    const lang = task?.task.source_lang && task.task.source_lang !== 'auto' ? task.task.source_lang : 'auto';
    const res = await axios.post(`${BACKEND_URL}/api/ner`, { text: piece, lang }, auth);
    return res.data.entities || [];
  };

  // Units for the editor: lines of the task text, or sentences. Worked out when the editor starts or the mode changes.
  const segments = useMemo(() => {
    if (fullText === null) return undefined;
    const placed = placeEntities(fullText, seed.entities);
    return mode === 'line' ? lineSegments(fullText, null, placed) : sentenceSegments(fullText, placed);
  }, [fullText, mode, seed]);

  const submit = () => act(async () => {
    let version = task.version;
    if (dirty || entDirty) {
      const saved = (await axios.put(`${BACKEND_URL}/api/tasks/${task.id}/draft`, saveBody(), auth)).data;
      take(saved); version = saved.version;
    }
    const r = await axios.post(`${BACKEND_URL}/api/tasks/${task.id}/submit`, { version }, auth);
    take((await axios.get(`${BACKEND_URL}/api/tasks/${task.id}`, auth)).data);
    say(r.data.late ? 'Submitted after the last day: it is marked late.' : 'Submitted. The admin will check it.');
  }, 'Could not submit');

  const addEntity = () => {
    const w = word.trim();
    if (!w) return;
    setEntities([...entities, { word: w, entity_group: label.trim().toUpperCase() || 'PER' }]);
    setWord(''); setDirty(true);
  };

  if (task) {
    const t = task.task;
    const open = OPEN.includes(task.status);
    const running = !!job;
    const pages = Math.max(1, Math.ceil(entities.length / PER_PAGE));
    const withEditor = editorOn();
    const anyDirty = dirty || entDirty;
    return (
      <ScrollView style={{ flex: 1, backgroundColor: '#F3F2FF' }} contentContainerStyle={{ padding: 16, paddingBottom: 40 }}>
        {message ? <View style={[ui.card, { borderColor: message.bad ? '#fca5a5' : '#86efac' }]}><Text style={[ui.text, message.bad && ui.failed]}>{message.text}</Text></View> : null}
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => { if (confirmLeave()) { setTask(null); setFullText(null); load(); } }}><Text style={ui.btnText}>‹ My tasks</Text></TouchableOpacity>
          <Text style={[ui.title, { marginTop: 10 }]}>{t.title}</Text>
          <Text style={ui.small}>
            {`${KIND_LABEL[t.kind]}${t.target_lang ? ` into ${t.target_lang}` : ''} · ${STATUS[task.status] || task.status}`
              + (t.due_on ? ` · last day ${t.due_on}` : '') + (task.late ? ' · submitted late' : '') + (task.overdue ? ' · past the last day' : '')}
          </Text>
          {t.instructions ? <Text style={[ui.text, { marginTop: 8 }]}>{t.instructions}</Text> : null}
          {task.review_comment ? (
            <View style={[ui.stat, { marginTop: 10 }, task.status === 'returned' && ui.amber]}>
              <Text style={ui.heading}>The admin wrote</Text>
              <Text style={ui.text}>{task.review_comment}</Text>
            </View>
          ) : null}
        </View>

        {page && !(withEditor && t.kind === 'ner') ? (
          <View style={ui.card}>
            <Text style={ui.heading}>Text</Text>
            <Text style={ui.text} selectable>{page.text}</Text>
            {page.pages > 1 ? <Pager page={page.page} pages={page.pages} total={page.chars} onPage={(p) => readPage(task.id, p)} /> : null}
          </View>
        ) : null}

        {open ? (
          <View style={ui.card}>
            <Text style={ui.heading}>Analyse</Text>
            <Text style={ui.small}>
              {task.version ? 'Running it again replaces your corrections with a new result. ' : ''}
              A rented ID counts it as usage. The result is also saved in your History.
            </Text>
            <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 10 }, (busy || running || anyDirty) && ui.off]} disabled={busy || running || anyDirty} onPress={runTask}>
              <Text style={[ui.btnText, ui.primaryText]}>{running ? `${job.stage || 'Working'} ${Math.round((job.progress || 0) * 100)}%` : task.version ? 'Run again' : 'Run'}</Text>
            </TouchableOpacity>
            {anyDirty ? <Text style={[ui.small, { marginTop: 4 }]}>Save or submit your changes first.</Text> : null}
            {running ? <ActivityIndicator color="#7c3aed" style={{ marginTop: 10 }} /> : null}
          </View>
        ) : null}

        {withEditor && segments ? (
          <View style={ui.card}>
            <View style={[ui.row, { alignItems: 'center', justifyContent: 'space-between' }]}>
              <Text style={ui.heading}>Entities: check and correct</Text>
              <View style={ui.row}>
                {(['line', 'sentence'] as Mode[]).map((m) => <Pill key={m} label={MODE_NAMES[m]} active={mode === m} onPress={() => setMode(m)} />)}
              </View>
            </View>
            {task.entity_count === null ? <Text style={ui.small}>Run the analysis, or tag the words yourself: click a word, then a tag.</Text> : null}
            <EntityEditor
              key={seed.key}
              text={fullText as string}
              initialEntities={seed.entities}
              editable={open && !running && !busy}
              readOnlyNote={open ? undefined : 'This work was submitted; it can be changed only if the admin sends it back.'}
              segments={segments}
              unitName={UNIT_NAMES[mode]}
              onSave={open ? saveEntities : undefined}
              onTagSentence={open && can('ner.run') ? tagPiece : undefined}
              ai={open && can('ner.run') ? ai : undefined}
              lang={task.task.source_lang || 'auto'}
              onChange={setEntities}
              onDirtyChange={setEntDirty}
            />
          </View>
        ) : t.kind !== 'translate' ? (
          <View style={ui.card}>
            <Text style={ui.heading}>{`Entities (${entities.length})`}</Text>
            {task.entity_count === null && !entities.length ? <Text style={ui.small}>Run the analysis, or add entities yourself.</Text> : null}
            {entities.slice((entityPage - 1) * PER_PAGE, entityPage * PER_PAGE).map((e, i) => {
              const index = (entityPage - 1) * PER_PAGE + i;
              return (
                <View key={`${e.start ?? 'new'}-${index}`} style={[ui.line, ui.row, { alignItems: 'center' }]}>
                  <Text style={[ui.text, { flexGrow: 1, flexBasis: 160 }]}>{`${e.word} · ${e.entity_group}${e.start !== undefined ? ` · at ${e.start}` : ' · new'}`}</Text>
                  {open ? (
                    <TouchableOpacity style={[ui.btn, (busy || running) && ui.off]} disabled={busy || running}
                      onPress={() => { setEntities(entities.filter((_, k) => k !== index)); setDirty(true); }}>
                      <Text style={ui.btnText}>Remove</Text>
                    </TouchableOpacity>
                  ) : null}
                </View>
              );
            })}
            {pages > 1 ? <Pager page={entityPage} pages={pages} total={entities.length} onPage={setEntityPage} /> : null}
            {open ? (
              <>
                <Text style={ui.label}>Add an entity</Text>
                <View style={[ui.row, { alignItems: 'center' }]}>
                  <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { flexGrow: 1, flexBasis: 160 }]} value={word} onChangeText={setWord}
                    placeholder="Word exactly as in the text" onSubmitEditing={addEntity} />
                  {LABELS.map((l) => <Pill key={l} label={l} active={label === l} onPress={() => setLabel(l)} />)}
                  <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { width: 90 }]} value={label} onChangeText={setLabel} maxLength={20} placeholder="Label" />
                  <TouchableOpacity style={[ui.btn, (!word.trim() || running) && ui.off]} disabled={!word.trim() || running} onPress={addEntity}>
                    <Text style={ui.btnText}>Add</Text>
                  </TouchableOpacity>
                </View>
                <Text style={[ui.small, { marginTop: 4 }]}>A new entity goes to the first place of the word that is not marked yet.</Text>
              </>
            ) : null}
          </View>
        ) : null}

        {t.kind !== 'ner' ? (
          <View style={ui.card}>
            <Text style={ui.heading}>Translation</Text>
            {open ? (
              <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { minHeight: 160 }]} multiline editable={!running} value={translation}
                onChangeText={(v) => { setTranslation(v); setDirty(true); }} placeholder="Run the analysis, or write the translation here" />
            ) : <Text style={ui.text} selectable>{translation || '—'}</Text>}
          </View>
        ) : null}

        {open ? (
          <View style={[ui.card, ui.row]}>
            {!withEditor || t.kind !== 'ner' ? (
              <TouchableOpacity style={[ui.btn, (busy || running || !dirty) && ui.off]} disabled={busy || running || !dirty} onPress={save}>
                <Text style={ui.btnText}>{withEditor ? 'Save translation' : 'Save'}</Text>
              </TouchableOpacity>
            ) : null}
            <TouchableOpacity style={[ui.btn, ui.primary, (busy || running) && ui.off]} disabled={busy || running} onPress={submit}>
              <Text style={[ui.btnText, ui.primaryText]}>Submit to the admin</Text>
            </TouchableOpacity>
            <Text style={[ui.small, { flexBasis: '100%' }]}>
              {(entDirty ? 'Submit also saves your entity corrections. ' : '') + 'After you submit, you can change it only if the admin sends it back. Approved work is final.'}
            </Text>
          </View>
        ) : null}
      </ScrollView>
    );
  }

  return (
    <ScrollView style={{ flex: 1, backgroundColor: '#F3F2FF' }} contentContainerStyle={{ padding: 16, paddingBottom: 40 }}>
      {message ? <View style={[ui.card, { borderColor: '#fca5a5' }]}><Text style={[ui.text, ui.failed]}>{message.text}</Text></View> : null}
      <Text style={[ui.small, { marginBottom: 10 }]}>Work the administrator gave you. Work sent back to you comes first.</Text>
      {!tasks ? <ActivityIndicator color="#7c3aed" /> : tasks.length === 0 ? (
        <View style={ui.card}><Text style={ui.small}>You have no tasks.</Text></View>
      ) : tasks.map((a) => (
        <View key={a.id} style={[ui.card, ui.row, { alignItems: 'center' }, a.status === 'returned' && { borderColor: '#fcd34d' }]}>
          <View style={{ flexGrow: 1, flexBasis: 200 }}>
            <Text style={ui.title}>{a.task.title}</Text>
            <Text style={[ui.small, a.overdue && ui.failed]}>
              {`${KIND_LABEL[a.task.kind]} · ${STATUS[a.status] || a.status}` + (a.task.due_on ? ` · last day ${a.task.due_on}` : '')
                + (a.overdue ? ' · past the last day' : '') + (a.late ? ' · submitted late' : '') + ` · given ${istTime(a.assigned_at)}`}
            </Text>
          </View>
          <TouchableOpacity style={[ui.btn, OPEN.includes(a.status) && ui.primary]} onPress={() => openTask(a.id)}>
            <Text style={[ui.btnText, OPEN.includes(a.status) && ui.primaryText]}>Open</Text>
          </TouchableOpacity>
        </View>
      ))}
    </ScrollView>
  );
}

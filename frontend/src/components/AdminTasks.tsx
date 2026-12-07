import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ActivityIndicator, Platform } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { offeredLanguages, useLanguageTable } from '../utils/languages';
import { Pager, Pill, ShowToast, errorText, istTime, ui } from './adminUi';
import RecipientPicker, { NO_RECIPIENTS, Recipients } from './RecipientPicker';
import { saveBlob } from './AdminFiles';

export const KIND_LABEL: Record<string, string> = { ner: 'Find entities', translate: 'Translate', both: 'Entities + translation' };
export const STATUS_LABEL: Record<string, string> = {
  assigned: 'New', in_progress: 'In progress', submitted: 'Submitted', returned: 'Sent back', approved: 'Approved',
};
const ENTITIES_PER_PAGE = 30;

export default function AdminTasks({ token, showToast, onShared }: { token: string | null; showToast: ShowToast; onShared?: (id: number) => void }) {
  const url = `${BACKEND_URL}/api/admin/tasks`;
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const targets = offeredLanguages(useLanguageTable());

  const [list, setList] = useState<any>(null);
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  // new task
  const [title, setTitle] = useState('');
  const [instructions, setInstructions] = useState('');
  const [kind, setKind] = useState<'ner' | 'translate' | 'both'>('ner');
  const [target, setTarget] = useState('hi');
  const [from, setFrom] = useState<'paste' | 'file'>('paste');
  const [text, setText] = useState('');
  const [files, setFiles] = useState<any[] | null>(null);
  const [fileId, setFileId] = useState<number | null>(null);
  const [due, setDue] = useState('');
  // one task
  const [open, setOpen] = useState<any>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editInstructions, setEditInstructions] = useState('');
  const [editDue, setEditDue] = useState('');
  const [ask, setAsk] = useState<'' | 'cancel' | 'delete'>('');
  const [to, setTo] = useState<Recipients>(NO_RECIPIENTS);
  const [preview, setPreview] = useState<any>(null);
  // one person's work
  const [work, setWork] = useState<any>(null);
  const [workPage, setWorkPage] = useState(1);
  const [comment, setComment] = useState('');

  const run = async (job: () => Promise<void>, failed: string) => {
    setBusy(true);
    try { await job(); } catch (err) { showToast(errorText(err, failed), 'error'); } finally { setBusy(false); }
  };

  const loadList = useCallback(async () => {
    try { setList((await axios.get(url, { ...auth, params: { search: search.trim() } })).data); }
    catch (err) { showToast(errorText(err, 'Could not load the tasks'), 'error'); }
  }, [token, search]);
  useEffect(() => { loadList(); }, [token]);

  const loadFiles = async () => {
    try { setFiles((await axios.get(`${BACKEND_URL}/api/admin/files`, auth)).data.files.filter((f: any) => f.has_text)); }
    catch (err) { showToast(errorText(err, 'Could not load the library'), 'error'); }
  };

  const show = async (id: number, reset = true) => {
    const r = await axios.get(`${url}/${id}`, auth);
    setOpen(r.data);
    if (reset) {
      setEditTitle(r.data.title); setEditInstructions(r.data.instructions || ''); setEditDue(r.data.due_on || '');
      setAsk(''); setTo(NO_RECIPIENTS); setPreview(null); setWork(null);
    }
  };

  const create = () => run(async () => {
    const body: any = { title, instructions, kind, target_lang: kind === 'ner' ? null : target, due_on: due.trim() || null };
    if (from === 'paste') body.text = text; else body.shared_file_id = fileId;
    const r = await axios.post(url, body, auth);
    setTitle(''); setInstructions(''); setText(''); setFileId(null); setDue('');
    showToast('Task created. Now choose who gets it.', 'success');
    await loadList();
    await show(r.data.id);
  }, 'Could not create the task');

  const body = () => ({ user_ids: Object.keys(to.userIds).map(Number), group_ids: Object.keys(to.groupIds).map(Number), all_users: to.allUsers });
  const nothingChosen = !Object.keys(to.userIds).length && !Object.keys(to.groupIds).length && !to.allUsers;
  const doPreview = () => run(async () => { setPreview((await axios.post(`${url}/${open.id}/assign/preview`, body(), auth)).data); }, 'Preview failed');
  const assign = () => run(async () => {
    try {
      const r = await axios.post(`${url}/${open.id}/assign`, { ...body(), fingerprint: preview.fingerprint }, auth);
      showToast(`Given to ${r.data.assigned} user(s)`, 'success');
      await show(open.id);
      await loadList();
    } catch (err: any) {
      if (err?.response?.status === 409) setPreview((await axios.post(`${url}/${open.id}/assign/preview`, body(), auth)).data);
      throw err;
    }
  }, 'Could not give the task');

  const openWork = (aid: number) => run(async () => {
    setWork((await axios.get(`${BACKEND_URL}/api/admin/task-assignments/${aid}`, auth)).data);
    setWorkPage(1); setComment('');
  }, 'Could not open the work');

  const review = (approve: boolean) => run(async () => {
    await axios.post(`${BACKEND_URL}/api/admin/task-assignments/${work.id}/${approve ? 'approve' : 'return'}`, { comment }, auth);
    showToast(approve ? `Approved @${work.username}'s work` : `Sent back to @${work.username}`, approve ? 'success' : 'info');
    setWork(null);
    await show(open.id, false);
  }, approve ? 'Could not approve' : 'Could not send it back');

  // ── one person's work ─────────────────────────────────────────────────────
  if (open && work) {
    const entities: any[] = work.entities || [];
    const pages = Math.max(1, Math.ceil(entities.length / ENTITIES_PER_PAGE));
    return (
      <View>
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => setWork(null)}><Text style={ui.btnText}>{`‹ ${open.title}`}</Text></TouchableOpacity>
          <Text style={[ui.title, { marginTop: 10 }]}>{`@${work.username}: ${STATUS_LABEL[work.status] || work.status}`}</Text>
          <Text style={ui.small}>
            {(work.submitted_at ? `submitted ${istTime(work.submitted_at)}` : 'not submitted') + (work.late ? ' · LATE' : '')
              + (work.reviewed_at ? ` · reviewed ${istTime(work.reviewed_at)}` : '')}
          </Text>
          <Text style={[ui.small, { marginTop: 4 }]}>Opening this work was written in the activity log.</Text>
          {work.review_comment ? <Text style={[ui.text, { marginTop: 6 }]}>{`Your comment: ${work.review_comment}`}</Text> : null}
          {work.status === 'approved' && onShared ? (
            <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start', marginTop: 8 }, busy && ui.off]} disabled={busy}
              onPress={() => run(async () => {
                const r = await axios.post(`${BACKEND_URL}/api/admin/shared-annotations`, { task_assignment_id: work.id, title: open.title }, auth);
                showToast('A copy was made. Now choose who gets it.', 'success');
                onShared(r.data.id);
              }, 'Could not share it')}>
              <Text style={ui.btnText}>Share as example</Text>
            </TouchableOpacity>
          ) : null}
        </View>
        {open.kind !== 'translate' ? (
          <View style={ui.card}>
            <Text style={ui.heading}>{`Entities (${entities.length})`}</Text>
            {entities.some((e) => e.doubt) ? (
              <Text style={[ui.small, ui.failed]}>{`The user marked ${entities.filter((e) => e.doubt).length} as Doubt (not sure); check those first.`}</Text>
            ) : null}
            {entities.length === 0 ? <Text style={ui.small}>None marked.</Text> : entities.slice((workPage - 1) * ENTITIES_PER_PAGE, workPage * ENTITIES_PER_PAGE).map((e, i) => (
              <Text key={`${e.start}-${i}`} style={[ui.text, ui.line, e.doubt && ui.failed]}>
                {`${e.word} · ${e.entity_group} · at ${e.start}${e.manual ? ' · tagged by the user' : ''}${e.doubt ? ' · DOUBT' : ''}`}
              </Text>
            ))}
            {pages > 1 ? <Pager page={workPage} pages={pages} total={entities.length} onPage={setWorkPage} /> : null}
          </View>
        ) : null}
        {open.kind !== 'ner' ? (
          <View style={ui.card}>
            <Text style={ui.heading}>{`Translation (${(work.translation || '').length.toLocaleString()} characters)`}</Text>
            <Text style={ui.text} selectable>{work.translation || 'No translation yet.'}</Text>
          </View>
        ) : null}
        {work.status === 'submitted' ? (
          <View style={ui.card}>
            <Text style={ui.heading}>Your decision</Text>
            <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { minHeight: 70 }]} multiline value={comment} onChangeText={setComment} maxLength={1000}
              placeholder="Comment (needed when you send it back)" />
            <View style={[ui.row, { marginTop: 10 }]}>
              <TouchableOpacity style={[ui.btn, ui.primary, busy && ui.off]} disabled={busy} onPress={() => review(true)}>
                <Text style={[ui.btnText, ui.primaryText]}>Approve (final)</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[ui.btn, ui.amber, (busy || !comment.trim()) && ui.off]} disabled={busy || !comment.trim()} onPress={() => review(false)}>
                <Text style={[ui.btnText, ui.amberText]}>Send back</Text>
              </TouchableOpacity>
            </View>
          </View>
        ) : null}
      </View>
    );
  }

  // ── one task ──────────────────────────────────────────────────────────────
  if (open) {
    const c = open.assignments.reduce((acc: any, a: any) => ({ ...acc, [a.status]: (acc[a.status] || 0) + 1 }), {});
    return (
      <View>
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => { setOpen(null); loadList(); }}>
            <Text style={ui.btnText}>‹ All tasks</Text>
          </TouchableOpacity>
          <Text style={[ui.title, { marginTop: 10 }]}>{open.title}</Text>
          <Text style={ui.small}>
            {`${KIND_LABEL[open.kind]}${open.target_lang ? ` into ${open.target_lang}` : ''} · ${open.chars.toLocaleString()} characters · made ${istTime(open.created_at)}`
              + (open.due_at ? ` · last day ${open.due_on}` : ' · no last day') + (open.cancelled_at ? ` · CANCELLED ${istTime(open.cancelled_at)}` : '')}
          </Text>
          <Text style={[ui.small, { marginTop: 6 }]} numberOfLines={5}>{open.text_preview}</Text>
          <Text style={ui.label}>Title</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={editTitle} onChangeText={setEditTitle} maxLength={120} placeholder="Task title" />
          <Text style={ui.label}>Instructions</Text>
          <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { minHeight: 60 }]} multiline value={editInstructions} onChangeText={setEditInstructions}
            maxLength={2000} placeholder="What should be done (optional)" />
          <Text style={ui.label}>Last day (Indian time; empty = none)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { maxWidth: 220 }]} value={editDue} onChangeText={setEditDue} placeholder="YYYY-MM-DD" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, ui.primary, busy && ui.off]} disabled={busy}
              onPress={() => run(async () => {
                await axios.patch(`${url}/${open.id}`, { title: editTitle, instructions: editInstructions, due_on: editDue.trim() }, auth);
                await show(open.id, false); showToast('Saved', 'success');
              }, 'Save failed')}>
              <Text style={[ui.btnText, ui.primaryText]}>Save</Text>
            </TouchableOpacity>
            {Platform.OS === 'web' ? (
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                onPress={() => run(async () => saveBlob((await axios.get(`${url}/${open.id}/export`, { ...auth, responseType: 'blob' })).data, `task-${open.id}.csv`), 'Download failed')}>
                <Text style={ui.btnText}>Download status (CSV)</Text>
              </TouchableOpacity>
            ) : null}
            {!open.cancelled_at && ask !== 'cancel' ? (
              <TouchableOpacity style={ui.btn} onPress={() => setAsk('cancel')}><Text style={ui.btnText}>Cancel task</Text></TouchableOpacity>
            ) : null}
            {ask !== 'delete' ? <TouchableOpacity style={ui.btn} onPress={() => setAsk('delete')}><Text style={ui.btnText}>Delete task</Text></TouchableOpacity> : null}
          </View>
          {ask ? (
            <View style={[ui.row, { marginTop: 8, alignItems: 'center' }]}>
              <Text style={[ui.small, { flexBasis: '100%' }]}>
                {ask === 'cancel' ? 'Users will no longer see the task and running analyses stop. You keep their work here.'
                  : 'The task and everybody\'s work on it are deleted for ever.'} Results already in the users' History stay.
              </Text>
              <TouchableOpacity style={[ui.btn, ui.danger, busy && ui.off]} disabled={busy}
                onPress={() => run(async () => {
                  if (ask === 'cancel') { await axios.post(`${url}/${open.id}/cancel`, {}, auth); await show(open.id); showToast('Task cancelled', 'info'); }
                  else { await axios.delete(`${url}/${open.id}`, auth); setOpen(null); await loadList(); showToast('Task deleted', 'info'); }
                }, 'It did not work')}>
                <Text style={[ui.btnText, ui.dangerText]}>{ask === 'cancel' ? 'Yes, cancel it' : 'Yes, delete it'}</Text>
              </TouchableOpacity>
              <TouchableOpacity style={ui.btn} onPress={() => setAsk('')}><Text style={ui.btnText}>No</Text></TouchableOpacity>
            </View>
          ) : null}
        </View>

        {!open.cancelled_at ? (
          <View style={ui.card}>
            <Text style={ui.heading}>Give this task</Text>
            <Text style={ui.small}>Everyone gets their own copy. A task gives no permission: an account needs "Work on tasks" and the features the task uses.</Text>
            <RecipientPicker token={token} value={to} onChange={(v) => { setTo(v); setPreview(null); }} showToast={showToast} />
            <View style={[ui.row, { marginTop: 10 }]}>
              <TouchableOpacity style={[ui.btn, (busy || nothingChosen) && ui.off]} disabled={busy || nothingChosen} onPress={doPreview}>
                <Text style={ui.btnText}>Preview recipients</Text>
              </TouchableOpacity>
              <TouchableOpacity style={[ui.btn, ui.primary, (busy || !preview || !preview.recipients.length) && ui.off]}
                disabled={busy || !preview || !preview.recipients.length} onPress={assign}>
                <Text style={[ui.btnText, ui.primaryText]}>{preview ? `Give to ${preview.recipients.length} user(s)` : 'Give task'}</Text>
              </TouchableOpacity>
            </View>
            {preview ? (
              <View style={[ui.stat, { marginTop: 10 }]}>
                <Text style={ui.heading}>{`Will get it (${preview.recipients.length})`}</Text>
                <Text style={ui.small}>{preview.recipients.length ? preview.recipients.slice(0, 60).map((r: any) => `@${r.username} (${r.via.join(', ')})`).join(' · ') : 'Nobody.'}
                  {preview.recipients.length > 60 ? ` … and ${preview.recipients.length - 60} more` : ''}</Text>
                {preview.excluded.length ? (
                  <>
                    <Text style={[ui.heading, { marginTop: 8 }]}>{`Will NOT get it (${preview.excluded.length})`}</Text>
                    <Text style={ui.small}>{preview.excluded.map((r: any) => `@${r.username}: ${r.reason}`).join(' · ')}</Text>
                  </>
                ) : null}
              </View>
            ) : null}
          </View>
        ) : null}

        <View style={ui.card}>
          <Text style={ui.heading}>{`People (${open.assignments.length})`}</Text>
          <Text style={[ui.small, { marginBottom: 6 }]}>
            {['assigned', 'in_progress', 'submitted', 'returned', 'approved'].map((s) => `${STATUS_LABEL[s]} ${c[s] || 0}`).join(' · ')
              + ` · late ${open.assignments.filter((a: any) => a.late).length}`}
          </Text>
          {open.assignments.length === 0 ? <Text style={ui.small}>Nobody has this task yet.</Text> : open.assignments.map((a: any) => (
            <View key={a.id} style={[ui.line, ui.row, { alignItems: 'center' }]}>
              <View style={{ flexGrow: 1, flexBasis: 200 }}>
                <Text style={ui.text}>{`@${a.username} · ${STATUS_LABEL[a.status] || a.status}${a.late ? ' · LATE' : ''}${a.overdue ? ' · past the last day' : ''}`}</Text>
                <Text style={ui.small}>
                  {`via ${a.via || '—'}` + (a.entity_count !== null ? ` · ${a.entity_count} entities` : '') + (a.translation_chars ? ` · ${a.translation_chars.toLocaleString()} characters translated` : '')
                    + (a.submitted_at ? ` · submitted ${istTime(a.submitted_at)}` : '')}
                </Text>
              </View>
              {a.status !== 'assigned' ? (
                <TouchableOpacity style={[ui.btn, a.status === 'submitted' && ui.primary, busy && ui.off]} disabled={busy} onPress={() => openWork(a.id)}>
                  <Text style={[ui.btnText, a.status === 'submitted' && ui.primaryText]}>{a.status === 'submitted' ? 'Review' : 'Open work'}</Text>
                </TouchableOpacity>
              ) : null}
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                onPress={() => run(async () => { await axios.delete(`${BACKEND_URL}/api/admin/task-assignments/${a.id}`, auth); await show(open.id, false); showToast(`@${a.username} no longer has this task`, 'info'); }, 'Could not remove')}>
                <Text style={ui.btnText}>Remove</Text>
              </TouchableOpacity>
            </View>
          ))}
        </View>
      </View>
    );
  }

  // ── all tasks ─────────────────────────────────────────────────────────────
  const max = list?.max_chars || 100000;
  const canCreate = title.trim() && (from === 'paste' ? text.trim() && text.length <= max : fileId !== null);
  return (
    <View>
      <View style={ui.card}>
        <Text style={ui.heading}>New task</Text>
        <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={title} onChangeText={setTitle} maxLength={120} placeholder="Task title" />
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8, minHeight: 60 }]} multiline value={instructions} onChangeText={setInstructions}
          maxLength={2000} placeholder="Instructions for the users (optional)" />
        <Text style={ui.label}>What to do</Text>
        <View style={ui.row}>
          {(['ner', 'translate', 'both'] as const).map((k) => <Pill key={k} label={KIND_LABEL[k]} active={kind === k} onPress={() => setKind(k)} />)}
        </View>
        {kind !== 'ner' ? (
          <>
            <Text style={ui.label}>Translate into</Text>
            <View style={ui.row}>{targets.map((l) => <Pill key={l.code} label={l.name} active={target === l.code} onPress={() => setTarget(l.code)} />)}</View>
          </>
        ) : null}
        <Text style={ui.label}>Text</Text>
        <View style={ui.row}>
          <Pill label="Paste text" active={from === 'paste'} onPress={() => setFrom('paste')} />
          <Pill label="File from the library" active={from === 'file'} onPress={() => { setFrom('file'); if (!files) loadFiles(); }} />
        </View>
        {from === 'paste' ? (
          <>
            <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8, minHeight: 110 }]} multiline value={text} onChangeText={setText}
              placeholder={`The text to work on (up to ${max.toLocaleString()} characters)`} />
            <Text style={[ui.small, text.length > max && ui.failed]}>{`${text.length.toLocaleString()} / ${max.toLocaleString()} characters`}</Text>
          </>
        ) : !files ? <ActivityIndicator color="#7c3aed" /> : (
          <View style={[ui.row, { marginTop: 8 }]}>
            {files.length === 0 ? <Text style={ui.small}>No library file with text (Admin Panel › Files).</Text> : files.slice(0, 40).map((f) => (
              <Pill key={f.id} label={`${fileId === f.id ? '✓ ' : ''}${f.title} (${f.chars.toLocaleString()})`} active={fileId === f.id} onPress={() => setFileId(f.id)} />
            ))}
            <Text style={[ui.small, { flexBasis: '100%' }]}>The task keeps its own copy of the text. Users do not get the file itself.</Text>
          </View>
        )}
        <Text style={ui.label}>Last day (optional, Indian time)</Text>
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { maxWidth: 220 }]} value={due} onChangeText={setDue} placeholder="YYYY-MM-DD" />
        <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 12 }, (busy || !canCreate) && ui.off]} disabled={busy || !canCreate} onPress={create}>
          <Text style={[ui.btnText, ui.primaryText]}>Create task</Text>
        </TouchableOpacity>
      </View>

      <View style={[ui.card, ui.row, { alignItems: 'center' }]}>
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { flexGrow: 1, flexBasis: 180 }]} value={search} onChangeText={setSearch} placeholder="Search tasks" onSubmitEditing={loadList} />
        <TouchableOpacity style={ui.btn} onPress={loadList}><Text style={ui.btnText}>Search</Text></TouchableOpacity>
      </View>
      {!list ? <ActivityIndicator color="#7c3aed" /> : list.tasks.length === 0 ? (
        <View style={ui.card}><Text style={ui.small}>No tasks yet.</Text></View>
      ) : list.tasks.map((t: any) => (
        <View key={t.id} style={[ui.card, ui.row, { alignItems: 'center' }]}>
          <View style={{ flexGrow: 1, flexBasis: 220 }}>
            <Text style={ui.title}>{t.title}</Text>
            <Text style={ui.small}>
              {`${KIND_LABEL[t.kind]} · ${t.counts.total} user(s) · ${t.counts.submitted} to review · ${t.counts.approved} approved`
                + (t.counts.late ? ` · ${t.counts.late} late` : '') + (t.due_on ? ` · last day ${t.due_on}` : '') + (t.cancelled_at ? ' · CANCELLED' : '')}
            </Text>
          </View>
          <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={() => run(() => show(t.id), 'Could not open the task')}>
            <Text style={ui.btnText}>Open task</Text>
          </TouchableOpacity>
        </View>
      ))}
    </View>
  );
}

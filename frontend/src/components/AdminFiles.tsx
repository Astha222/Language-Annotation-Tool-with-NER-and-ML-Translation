import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ActivityIndicator, Platform } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { Pill, ShowToast, errorText, istTime, ui } from './adminUi';
import RecipientPicker, { NO_RECIPIENTS, Recipients } from './RecipientPicker';

const ACCEPT = '.pdf,.docx,.xlsx,.xlsm,.pptx,.odt,.ods,.odp,.csv,.tsv,.txt,.md,.log,.json,.xml,.html,.htm';
const size = (n: number) => (n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(2)} GB` : n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

/** Save a file the server sent (the browser never opens it). */
export const saveBlob = (data: Blob, name: string) => {
  const url = URL.createObjectURL(data);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

export default function AdminFiles({ token, showToast }: { token: string | null; showToast: ShowToast }) {
  const url = `${BACKEND_URL}/api/admin/files`;
  const auth = { headers: { Authorization: `Bearer ${token}` } };

  const [list, setList] = useState<any>(null);
  const [search, setSearch] = useState('');
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState('');
  const [about, setAbout] = useState('');
  const [picked, setPicked] = useState<File | null>(null);
  const [open, setOpen] = useState<any>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editAbout, setEditAbout] = useState('');
  const [askDelete, setAskDelete] = useState(false);
  // share form
  const [to, setTo] = useState<Recipients>(NO_RECIPIENTS);
  const [analyze, setAnalyze] = useState(false);
  const [download, setDownload] = useState(false);
  const [until, setUntil] = useState('');
  const [preview, setPreview] = useState<any>(null);

  const loadList = useCallback(async () => {
    try {
      setList((await axios.get(url, { ...auth, params: { search: search.trim() } })).data);
    } catch (err) { showToast(errorText(err, 'Could not load the files'), 'error'); }
  }, [token, search]);

  useEffect(() => { loadList(); }, [token]);

  const show = async (id: number, reset = true) => {
    const r = await axios.get(`${url}/${id}`, auth);
    setOpen(r.data);
    if (reset) {
      setEditTitle(r.data.title); setEditAbout(r.data.description || ''); setAskDelete(false);
      setTo(NO_RECIPIENTS); setAnalyze(false); setDownload(false); setUntil(''); setPreview(null);
    }
  };

  const run = async (work: () => Promise<void>, failed: string) => {
    setBusy(true);
    try { await work(); } catch (err) { showToast(errorText(err, failed), 'error'); } finally { setBusy(false); }
  };

  const choose = () => {
    if (typeof document === 'undefined') return;
    const input = document.createElement('input');
    input.type = 'file'; input.accept = ACCEPT;
    input.onchange = (e: any) => { const f: File = e.target?.files?.[0]; if (f) setPicked(f); };
    input.click();
  };

  const upload = () => run(async () => {
    if (!picked) return;
    const form = new FormData();
    form.append('file', picked); form.append('title', title); form.append('description', about);
    const r = await axios.post(url, form, auth);
    setPicked(null); setTitle(''); setAbout('');
    showToast(r.data.has_text ? 'File stored' : 'File stored. No text could be read from it, so it can only be downloaded.', r.data.has_text ? 'success' : 'info');
    await loadList();
    await show(r.data.id);
  }, 'Upload failed');

  // any change to the choice needs a new preview
  const change = (fn: () => void) => { fn(); setPreview(null); };
  const body = () => ({
    user_ids: Object.keys(to.userIds).map(Number), group_ids: Object.keys(to.groupIds).map(Number), all_users: to.allUsers,
    can_analyze: analyze, can_download: download, expires_on: until.trim() || null,
  });
  const nothingChosen = !Object.keys(to.userIds).length && !Object.keys(to.groupIds).length && !to.allUsers;

  const doPreview = () => run(async () => {
    setPreview((await axios.post(`${url}/${open.id}/share/preview`, body(), auth)).data);
  }, 'Preview failed');

  const send = () => run(async () => {
    try {
      const r = await axios.post(`${url}/${open.id}/share`, { ...body(), fingerprint: preview.fingerprint }, auth);
      showToast(`Sent to ${r.data.recipients} user(s)`, 'success');
      await show(open.id);
      await loadList();
    } catch (err: any) {
      if (err?.response?.status === 409) {                  // the list changed: show the new one before anything is sent
        setPreview((await axios.post(`${url}/${open.id}/share/preview`, body(), auth)).data);
      }
      throw err;
    }
  }, 'Sending failed');

  const adminDownload = () => run(async () => {
    const r = await axios.get(`${url}/${open.id}/download`, { ...auth, responseType: 'blob' });
    saveBlob(r.data, open.original_name);
  }, 'Download failed');

  if (open) {
    return (
      <View>
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => { setOpen(null); loadList(); }}>
            <Text style={ui.btnText}>‹ All files</Text>
          </TouchableOpacity>
          <Text style={[ui.title, { marginTop: 10 }]}>{open.title}</Text>
          <Text style={ui.small}>
            {`${open.original_name} · ${size(open.size_bytes)} · ${open.has_text ? `${open.chars.toLocaleString()} characters of text` : 'no readable text: download only'}`
              + ` · stored ${istTime(open.created_at)}`}
          </Text>
          <Text style={ui.label}>Title</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={editTitle} onChangeText={setEditTitle} maxLength={120} placeholder="File title" />
          <Text style={ui.label}>Description (optional)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={editAbout} onChangeText={setEditAbout} maxLength={500} placeholder="File description" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, ui.primary, busy && ui.off]} disabled={busy}
              onPress={() => run(async () => { await axios.patch(`${url}/${open.id}`, { title: editTitle, description: editAbout }, auth); await show(open.id, false); showToast('Saved', 'success'); }, 'Save failed')}>
              <Text style={[ui.btnText, ui.primaryText]}>Save</Text>
            </TouchableOpacity>
            {Platform.OS === 'web' ? (
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={adminDownload}><Text style={ui.btnText}>Download</Text></TouchableOpacity>
            ) : null}
            {!askDelete ? (
              <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(true)}><Text style={ui.btnText}>Delete file</Text></TouchableOpacity>
            ) : (
              <>
                <TouchableOpacity style={[ui.btn, ui.danger, busy && ui.off]} disabled={busy}
                  onPress={() => run(async () => {
                    const r = await axios.delete(`${url}/${open.id}`, auth);
                    showToast(`File deleted. ${r.data.users_lost_access} user(s) lost access.`, 'info');
                    setOpen(null); await loadList();
                  }, 'Delete failed')}>
                  <Text style={[ui.btnText, ui.dangerText]}>{`Yes, delete (${open.recipients.length} user(s) lose access)`}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(false)}><Text style={ui.btnText}>No</Text></TouchableOpacity>
              </>
            )}
          </View>
          {askDelete ? <Text style={[ui.small, { marginTop: 6 }]}>Results that users already saved from this file stay in their history.</Text> : null}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>Send this file</Text>
          <RecipientPicker token={token} value={to} onChange={(v) => change(() => setTo(v))} showToast={showToast} />
          <Text style={ui.label}>What they may do</Text>
          <View style={ui.row}>
            <Pill label="✓ View (always)" active onPress={() => {}} />
            <Pill label={`Analyse: ${analyze ? 'ON' : 'OFF'}`} active={analyze} onPress={() => change(() => setAnalyze(!analyze))} />
            <Pill label={`Download: ${download ? 'ON' : 'OFF'}`} active={download} onPress={() => change(() => setDownload(!download))} />
          </View>
          {analyze ? <Text style={[ui.small, ui.failed, { marginTop: 4 }]}>An analysis saves the full text in the user's own history, and it stays there when access ends.</Text> : null}
          {download ? <Text style={[ui.small, ui.failed, { marginTop: 4 }]}>A downloaded file cannot be taken back.</Text> : null}
          <Text style={ui.label}>Last day of access (optional, Indian time)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { maxWidth: 220 }]} value={until} onChangeText={(v) => change(() => setUntil(v))} placeholder="YYYY-MM-DD (no end if empty)" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, (busy || nothingChosen) && ui.off]} disabled={busy || nothingChosen} onPress={doPreview}>
              <Text style={ui.btnText}>Preview recipients</Text>
            </TouchableOpacity>
            <TouchableOpacity style={[ui.btn, ui.primary, (busy || !preview || !preview.recipients.length) && ui.off]}
              disabled={busy || !preview || !preview.recipients.length} onPress={send}>
              <Text style={[ui.btnText, ui.primaryText]}>{preview ? `Send to ${preview.recipients.length} user(s)` : 'Send'}</Text>
            </TouchableOpacity>
          </View>
          {preview ? (
            <View style={[ui.stat, { marginTop: 10 }]}>
              <Text style={ui.heading}>{`Will receive it (${preview.recipients.length})`}</Text>
              <Text style={ui.small}>
                {preview.recipients.length ? preview.recipients.slice(0, 60).map((r: any) => `@${r.username} (${r.via.join(', ')})`).join(' · ') : 'Nobody.'}
                {preview.recipients.length > 60 ? ` … and ${preview.recipients.length - 60} more` : ''}
              </Text>
              {preview.limited.length ? (
                <>
                  <Text style={[ui.heading, { marginTop: 8 }]}>{`Can only view (${preview.limited.length})`}</Text>
                  <Text style={ui.small}>{preview.limited.map((r: any) => `@${r.username}: ${r.reason}`).join(' · ')}</Text>
                </>
              ) : null}
              {preview.excluded.length ? (
                <>
                  <Text style={[ui.heading, { marginTop: 8 }]}>{`Will NOT receive it (${preview.excluded.length})`}</Text>
                  <Text style={ui.small}>{preview.excluded.map((r: any) => `@${r.username}: ${r.reason}`).join(' · ')}</Text>
                  <Text style={[ui.small, { marginTop: 4 }]}>Sending gives nobody new permissions. Change an account's access first if it should get the file.</Text>
                </>
              ) : null}
            </View>
          ) : null}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>{`Who can use it now (${open.recipients.length})`}</Text>
          {open.recipients.length === 0 ? <Text style={ui.small}>Nobody yet.</Text> : open.recipients.map((r: any) => (
            <View key={r.id} style={[ui.line, ui.row, { alignItems: 'center' }]}>
              <View style={{ flexGrow: 1, flexBasis: 180 }}>
                <Text style={ui.text}>@{r.username}</Text>
                <Text style={ui.small}>
                  {`via ${r.via.join(', ')} · ` + (r.can_view ? ['view', r.can_analyze ? 'analyse' : '', r.can_download ? 'download' : ''].filter(Boolean).join(' + ')
                    : 'no access now (account or share ended)')}
                </Text>
              </View>
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                onPress={() => run(async () => { await axios.delete(`${url}/${open.id}/recipients/${r.id}`, auth); await show(open.id, false); showToast(`@${r.username} can no longer use this file`, 'info'); }, 'Could not remove the access')}>
                <Text style={ui.btnText}>Remove access</Text>
              </TouchableOpacity>
            </View>
          ))}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>Shares</Text>
          {open.shares.length === 0 ? <Text style={ui.small}>Not sent yet.</Text> : open.shares.map((s: any) => (
            <View key={s.id} style={[ui.line, ui.row, { alignItems: 'center' }]}>
              <View style={{ flexGrow: 1, flexBasis: 180 }}>
                <Text style={ui.text}>{`#${s.id} · ${s.recipient_count} user(s) · view${s.can_analyze ? ' + analyse' : ''}${s.can_download ? ' + download' : ''}`}</Text>
                <Text style={ui.small}>
                  {`sent ${istTime(s.created_at)}` + (s.expires_at ? ` · until ${istTime(s.expires_at)}` : ' · no end')
                    + (s.revoked_at ? ` · ended ${istTime(s.revoked_at)}` : s.active ? '' : ' · expired')}
                </Text>
              </View>
              {s.active ? (
                <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                  onPress={() => run(async () => { await axios.post(`${BACKEND_URL}/api/admin/file-shares/${s.id}/revoke`, {}, auth); await show(open.id, false); showToast('Share ended', 'info'); }, 'Could not end the share')}>
                  <Text style={ui.btnText}>End share</Text>
                </TouchableOpacity>
              ) : null}
            </View>
          ))}
        </View>
      </View>
    );
  }

  return (
    <View>
      <View style={ui.card}>
        <Text style={ui.heading}>Store a file to share</Text>
        <Text style={ui.small}>
          {`Up to ${list ? size(list.max_file_bytes) : '50 MB'} per file. Files are not scanned for viruses: store only files you trust.`
            + (list ? ` Storage used: ${size(list.stored_bytes)} of ${size(list.limit_bytes)}.` : '')}
        </Text>
        {Platform.OS === 'web' ? (
          <>
            <View style={[ui.row, { marginTop: 10, alignItems: 'center' }]}>
              <TouchableOpacity style={ui.btn} onPress={choose}><Text style={ui.btnText}>Choose file</Text></TouchableOpacity>
              <Text style={ui.small}>{picked ? `${picked.name} · ${size(picked.size)}` : 'No file chosen'}</Text>
            </View>
            <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8 }]} value={title} onChangeText={setTitle} maxLength={120} placeholder="Title (optional: the file name is used)" />
            <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8 }]} value={about} onChangeText={setAbout} maxLength={500} placeholder="Description (optional)" />
            <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 10 }, (busy || !picked) && ui.off]} disabled={busy || !picked} onPress={upload}>
              <Text style={[ui.btnText, ui.primaryText]}>{busy ? 'Uploading…' : 'Upload file'}</Text>
            </TouchableOpacity>
          </>
        ) : <Text style={[ui.small, { marginTop: 8 }]}>Uploading works in the web version.</Text>}
      </View>
      <View style={[ui.card, ui.row, { alignItems: 'center' }]}>
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { flexGrow: 1, flexBasis: 180 }]} value={search} onChangeText={setSearch} placeholder="Search files" onSubmitEditing={loadList} />
        <TouchableOpacity style={ui.btn} onPress={loadList}><Text style={ui.btnText}>Search</Text></TouchableOpacity>
      </View>
      {!list ? <ActivityIndicator color="#7c3aed" /> : list.files.length === 0 ? (
        <View style={ui.card}><Text style={ui.small}>No files yet.</Text></View>
      ) : list.files.map((f: any) => (
        <View key={f.id} style={[ui.card, ui.row, { alignItems: 'center' }]}>
          <View style={{ flexGrow: 1, flexBasis: 200 }}>
            <Text style={ui.title}>{f.title}</Text>
            <Text style={ui.small}>{`${f.original_name} · ${size(f.size_bytes)} · ${f.recipients} user(s) can use it${f.has_text ? '' : ' · download only'}`}</Text>
          </View>
          <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={() => run(() => show(f.id), 'Could not open the file')}>
            <Text style={ui.btnText}>Open file</Text>
          </TouchableOpacity>
        </View>
      ))}
    </View>
  );
}

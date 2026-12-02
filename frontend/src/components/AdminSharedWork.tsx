import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ActivityIndicator } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { Pill, ShowToast, errorText, istTime, ui } from './adminUi';
import RecipientPicker, { NO_RECIPIENTS, Recipients } from './RecipientPicker';

// Copies of saved work (or approved task work) that the admin shares as read-only examples.
export default function AdminSharedWork({ token, showToast, openId }: { token: string | null; showToast: ShowToast; openId?: number | null }) {
  const url = `${BACKEND_URL}/api/admin/shared-annotations`;
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const [list, setList] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<any>(null);
  const [title, setTitle] = useState('');
  const [note, setNote] = useState('');
  const [askDelete, setAskDelete] = useState(false);
  const [to, setTo] = useState<Recipients>(NO_RECIPIENTS);
  const [copy, setCopy] = useState(false);
  const [until, setUntil] = useState('');
  const [preview, setPreview] = useState<any>(null);

  const run = async (work: () => Promise<void>, failed: string) => {
    setBusy(true);
    try { await work(); } catch (err) { showToast(errorText(err, failed), 'error'); } finally { setBusy(false); }
  };

  const loadList = useCallback(async () => {
    try { setList((await axios.get(url, auth)).data.items); } catch (err) { showToast(errorText(err, 'Could not load the shared work'), 'error'); }
  }, [token]);

  const show = async (id: number, reset = true) => {
    const r = await axios.get(`${url}/${id}`, auth);
    setOpen(r.data);
    if (reset) { setTitle(r.data.title); setNote(r.data.note || ''); setAskDelete(false); setTo(NO_RECIPIENTS); setCopy(false); setUntil(''); setPreview(null); }
  };

  useEffect(() => { loadList(); if (openId) run(() => show(openId), 'Could not open it'); }, [token, openId]);

  const change = (fn: () => void) => { fn(); setPreview(null); };
  const body = () => ({ user_ids: Object.keys(to.userIds).map(Number), group_ids: Object.keys(to.groupIds).map(Number), all_users: to.allUsers,
                        can_copy: copy, expires_on: until.trim() || null });
  const nothingChosen = !Object.keys(to.userIds).length && !Object.keys(to.groupIds).length && !to.allUsers;
  const doPreview = () => run(async () => { setPreview((await axios.post(`${url}/${open.id}/share/preview`, body(), auth)).data); }, 'Preview failed');
  const send = () => run(async () => {
    try {
      const r = await axios.post(`${url}/${open.id}/share`, { ...body(), fingerprint: preview.fingerprint }, auth);
      showToast(`Sent to ${r.data.recipients} user(s)`, 'success');
      await show(open.id); await loadList();
    } catch (err: any) {
      if (err?.response?.status === 409) setPreview((await axios.post(`${url}/${open.id}/share/preview`, body(), auth)).data);
      throw err;
    }
  }, 'Sending failed');

  if (open) {
    return (
      <View>
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => { setOpen(null); loadList(); }}><Text style={ui.btnText}>‹ All shared work</Text></TouchableOpacity>
          <Text style={[ui.title, { marginTop: 10 }]}>{open.title}</Text>
          <Text style={ui.small}>
            {`${open.source} by @${open.author || 'unknown'} · ${open.chars.toLocaleString()} characters · ${open.entity_count} entities`
              + (open.has_translation ? ' · with translation' : '') + ` · copied ${istTime(open.created_at)}`}
          </Text>
          <Text style={[ui.small, { marginTop: 6 }]} numberOfLines={4}>{open.preview}</Text>
          <Text style={[ui.small, { marginTop: 6 }]}>This is a copy: later changes to the original do not change it. Deleting the author's account deletes it.</Text>
          <Text style={ui.label}>Title (recipients see it)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={title} onChangeText={setTitle} maxLength={120} placeholder="Title" />
          <Text style={ui.label}>Note for the recipients (optional)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { minHeight: 50 }]} multiline value={note} onChangeText={setNote} maxLength={500} placeholder="Why it is a good example" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <Pill label={`Show the author's name: ${open.show_author ? 'ON' : 'OFF'}`} active={open.show_author}
              onPress={() => run(async () => { await axios.patch(`${url}/${open.id}`, { show_author: !open.show_author }, auth); await show(open.id, false); }, 'Save failed')} />
          </View>
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, ui.primary, busy && ui.off]} disabled={busy}
              onPress={() => run(async () => { await axios.patch(`${url}/${open.id}`, { title, note }, auth); await show(open.id, false); showToast('Saved', 'success'); }, 'Save failed')}>
              <Text style={[ui.btnText, ui.primaryText]}>Save</Text>
            </TouchableOpacity>
            {!askDelete ? <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(true)}><Text style={ui.btnText}>Delete copy</Text></TouchableOpacity> : (
              <>
                <TouchableOpacity style={[ui.btn, ui.danger, busy && ui.off]} disabled={busy}
                  onPress={() => run(async () => { const r = await axios.delete(`${url}/${open.id}`, auth); showToast(`Deleted. ${r.data.users_lost_access} user(s) lost access.`, 'info'); setOpen(null); await loadList(); }, 'Delete failed')}>
                  <Text style={[ui.btnText, ui.dangerText]}>{`Yes, delete (${open.recipients.length} user(s) lose access)`}</Text>
                </TouchableOpacity>
                <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(false)}><Text style={ui.btnText}>No</Text></TouchableOpacity>
              </>
            )}
          </View>
          {askDelete ? <Text style={[ui.small, { marginTop: 6 }]}>The original work and copies users made into their History stay.</Text> : null}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>Send it</Text>
          <RecipientPicker token={token} value={to} onChange={(v) => change(() => setTo(v))} showToast={showToast} />
          <Text style={ui.label}>What they may do</Text>
          <View style={ui.row}>
            <Pill label="✓ View (always)" active onPress={() => {}} />
            <Pill label={`Copy into their History: ${copy ? 'ON' : 'OFF'}`} active={copy} onPress={() => change(() => setCopy(!copy))} />
          </View>
          {copy ? <Text style={[ui.small, ui.failed, { marginTop: 4 }]}>A copy in a user's History stays when access ends.</Text> : null}
          <Text style={ui.label}>Last day of access (optional, Indian time)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { maxWidth: 220 }]} value={until} onChangeText={(v) => change(() => setUntil(v))} placeholder="YYYY-MM-DD (no end if empty)" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, (busy || nothingChosen) && ui.off]} disabled={busy || nothingChosen} onPress={doPreview}><Text style={ui.btnText}>Preview recipients</Text></TouchableOpacity>
            <TouchableOpacity style={[ui.btn, ui.primary, (busy || !preview || !preview.recipients.length) && ui.off]} disabled={busy || !preview || !preview.recipients.length} onPress={send}>
              <Text style={[ui.btnText, ui.primaryText]}>{preview ? `Send to ${preview.recipients.length} user(s)` : 'Send'}</Text>
            </TouchableOpacity>
          </View>
          {preview ? (
            <View style={[ui.stat, { marginTop: 10 }]}>
              <Text style={ui.heading}>{`Will receive it (${preview.recipients.length})`}</Text>
              <Text style={ui.small}>{preview.recipients.length ? preview.recipients.slice(0, 60).map((r: any) => `@${r.username} (${r.via.join(', ')})`).join(' · ') : 'Nobody.'}</Text>
              {preview.limited.length ? (<><Text style={[ui.heading, { marginTop: 8 }]}>{`Can only view (${preview.limited.length})`}</Text>
                <Text style={ui.small}>{preview.limited.map((r: any) => `@${r.username}: ${r.reason}`).join(' · ')}</Text></>) : null}
              {preview.excluded.length ? (<><Text style={[ui.heading, { marginTop: 8 }]}>{`Will NOT receive it (${preview.excluded.length})`}</Text>
                <Text style={ui.small}>{preview.excluded.map((r: any) => `@${r.username}: ${r.reason}`).join(' · ')}</Text></>) : null}
            </View>
          ) : null}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>{`Who can see it now (${open.recipients.length})`}</Text>
          {open.recipients.length === 0 ? <Text style={ui.small}>Nobody yet.</Text> : open.recipients.map((r: any) => (
            <View key={r.id} style={[ui.line, ui.row, { alignItems: 'center' }]}>
              <View style={{ flexGrow: 1, flexBasis: 180 }}>
                <Text style={ui.text}>@{r.username}</Text>
                <Text style={ui.small}>{`via ${r.via.join(', ')} · ` + (r.can_view ? (r.can_copy ? 'view + copy' : 'view') : 'no access now')}</Text>
              </View>
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                onPress={() => run(async () => { await axios.delete(`${url}/${open.id}/recipients/${r.id}`, auth); await show(open.id, false); showToast(`@${r.username} can no longer see it`, 'info'); }, 'Could not remove the access')}>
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
                <Text style={ui.text}>{`#${s.id} · ${s.recipient_count} user(s) · view${s.can_copy ? ' + copy' : ''}`}</Text>
                <Text style={ui.small}>{`sent ${istTime(s.created_at)}` + (s.expires_at ? ` · until ${istTime(s.expires_at)}` : ' · no end') + (s.revoked_at ? ` · ended ${istTime(s.revoked_at)}` : s.active ? '' : ' · expired')}</Text>
              </View>
              {s.active ? (
                <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy}
                  onPress={() => run(async () => { await axios.post(`${BACKEND_URL}/api/admin/annotation-shares/${s.id}/revoke`, {}, auth); await show(open.id, false); showToast('Share ended', 'info'); }, 'Could not end the share')}>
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
        <Text style={ui.small}>To share work, press "Share" on it in All Outputs, or on approved work in Tasks. A copy is made here; then choose who gets it.</Text>
      </View>
      {!list ? <ActivityIndicator color="#7c3aed" /> : list.length === 0 ? (
        <View style={ui.card}><Text style={ui.small}>Nothing shared yet.</Text></View>
      ) : list.map((i) => (
        <View key={i.id} style={[ui.card, ui.row, { alignItems: 'center' }]}>
          <View style={{ flexGrow: 1, flexBasis: 220 }}>
            <Text style={ui.title}>{i.title}</Text>
            <Text style={ui.small}>{`${i.source} by @${i.author || 'unknown'} · ${i.entity_count} entities · ${i.recipients} user(s) can see it`}</Text>
          </View>
          <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={() => run(() => show(i.id), 'Could not open it')}><Text style={ui.btnText}>Open</Text></TouchableOpacity>
        </View>
      ))}
    </View>
  );
}

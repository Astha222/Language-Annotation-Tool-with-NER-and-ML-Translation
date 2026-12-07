import React, { useCallback, useEffect, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ActivityIndicator } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { Pager, Pill, ShowToast, errorText, istDay, istTime, ui } from './adminUi';

type Tab = 'overview' | 'activity' | 'work' | 'control';
type Range = 'today' | '7' | '30' | 'custom';

const TABS: { key: Tab; label: string }[] = [
  { key: 'overview', label: 'Overview' },
  { key: 'activity', label: 'Activity' },
  { key: 'work', label: 'Saved work' },
  { key: 'control', label: 'Account control' },
];

const ACTION_LABELS: Record<string, string> = {
  register: 'Registered',
  login: 'Logged in',
  ner: 'NER',
  translate: 'Translation',
  export: 'Export',
  'annotation.save': 'Saved a result',
  'annotation.edit': 'Edited saved work',
  'annotation.review': 'Reviewed saved work',
  'annotation.delete': 'Deleted saved work',
  'document.upload': 'Document upload',
  'document.ner': 'Document: NER',
  'document.translate': 'Document: translation',
  'document.both': 'Document: NER + translation',
  'llm.ner': 'AI entities (Gemini / Claude)',
  'llm.review': 'AI suggestions (Gemini / Claude)',
  'admin.access': 'Admin changed the access',
  'admin.create_user': 'Admin created the account',
  'admin.update_user': 'Admin changed the account',
  'admin.delete_user': 'Admin deleted an account',
  'admin.force_logout': 'Admin logged the account out',
  'admin.view_annotation': 'Admin opened the full text',
  'admin.group_create': 'Group created',
  'admin.group_update': 'Group changed',
  'admin.group_delete': 'Group deleted',
  'admin.group_add': 'Added to a group',
  'admin.group_remove': 'Removed from a group',
  'admin.file_upload': 'Admin stored a file',
  'admin.file_update': 'Admin renamed a file',
  'admin.file_delete': 'Admin deleted a file',
  'admin.file_download': 'Admin downloaded a file',
  'admin.file_share': 'A file was shared with the account',
  'admin.file_unshare': 'Access to a shared file ended',
  'shared.view': 'Opened a shared file',
  'shared.download': 'Downloaded a shared file',
  'shared.analyze': 'Analysed a shared file',
  'admin.task_create': 'Admin made a task',
  'admin.task_update': 'Admin changed a task',
  'admin.task_cancel': 'A task was cancelled',
  'admin.task_delete': 'Admin deleted a task',
  'admin.task_assign': 'Got a task',
  'admin.task_unassign': 'A task was taken away',
  'admin.task_open': 'Admin opened the task work',
  'admin.task_approve': 'Task work approved',
  'admin.task_return': 'Task work sent back',
  'admin.task_export': 'Admin downloaded a task status',
  'task.view': 'Opened a task',
  'task.run': 'Ran a task analysis',
  'task.save': 'Saved task work',
  'task.submit': 'Submitted task work',
  'admin.annotation_snapshot': 'Admin copied this work to share it',
  'admin.annotation_update': 'Admin changed shared work',
  'admin.annotation_delete': 'Admin deleted shared work',
  'admin.annotation_share': 'Shared work was sent to the account',
  'admin.annotation_unshare': 'Access to shared work ended',
  'shared.annotation_view': 'Opened shared work',
  'shared.annotation_copy': 'Copied shared work into History',
};
const actionLabel = (a: string) => ACTION_LABELS[a] || a.replace('admin.', 'Admin: ').replace(/[._]/g, ' ');

interface Props {
  userId: number;
  token: string | null;
  isSelf: boolean;
  version: number;                         // changes when the admin saved something elsewhere (for example the access policy)
  onBack: () => void;
  onChanged: () => void;                   // reload the list
  onAccess: (user: any) => void;           // the policy window of the admin screen
  showToast: ShowToast;
}

export default function AdminUserDetails({ userId, token, isSelf, version, onBack, onChanged, onAccess, showToast }: Props) {
  const url = `${BACKEND_URL}/api/admin/users/${userId}`;
  const auth = { headers: { Authorization: `Bearer ${token}` } };

  const [tab, setTab] = useState<Tab>('overview');
  const [user, setUser] = useState<any>(null);
  const [busy, setBusy] = useState(false);

  // activity
  const [range, setRange] = useState<Range>('30');
  const [from, setFrom] = useState(istDay(-29));
  const [to, setTo] = useState(istDay());
  const [dates, setDates] = useState({ start: istDay(-29), end: istDay() });
  const [action, setAction] = useState('');
  const [result, setResult] = useState<'all' | 'ok' | 'failed'>('all');
  const [page, setPage] = useState(1);
  const [usage, setUsage] = useState<any>(null);
  const [activity, setActivity] = useState<any>(null);

  // saved work
  const [workPage, setWorkPage] = useState(1);
  const [work, setWork] = useState<any>(null);
  const [opened, setOpened] = useState<any>(null);

  // account control
  const [reason, setReason] = useState('');
  const [typed, setTyped] = useState('');
  const [askLogout, setAskLogout] = useState(false);

  // Answers can arrive in a different order than they were asked for: only the newest one is shown
  const newest = useRef({ user: 0, activity: 0, work: 0 });

  const loadUser = useCallback(async () => {
    const id = ++newest.current.user;
    try {
      const r = await axios.get(url, auth);
      if (id !== newest.current.user) return;
      setUser(r.data);
      setReason(r.data.disabled_reason || '');
    } catch (err) {
      if (id === newest.current.user) showToast(errorText(err, 'Could not load this user'), 'error');
    }
  }, [url, token]);

  useEffect(() => { loadUser(); }, [loadUser, version]);

  useEffect(() => {
    if (tab !== 'activity') return;
    const id = ++newest.current.activity;
    (async () => {
      try {
        const [u, a] = await Promise.all([
          axios.get(`${url}/usage`, { ...auth, params: dates }),
          axios.get(`${url}/activity`, { ...auth, params: { ...dates, action, result, page } }),
        ]);
        if (id !== newest.current.activity) return;
        setUsage(u.data);
        setActivity(a.data);
      } catch (err) {
        if (id === newest.current.activity) showToast(errorText(err, 'Could not load the activity'), 'error');
      }
    })();
  }, [tab, url, token, dates, action, result, page, version]);

  useEffect(() => {
    if (tab !== 'work') return;
    const id = ++newest.current.work;
    axios.get(`${BACKEND_URL}/api/admin/annotations`, { ...auth, params: { user_id: userId, limit: 10, page: workPage } })
      .then((r) => { if (id === newest.current.work) setWork(r.data); })
      .catch((err) => { if (id === newest.current.work) showToast(errorText(err, 'Could not load the saved work'), 'error'); });
  }, [tab, userId, token, workPage]);

  const chooseRange = (next: Range) => {
    setRange(next);
    if (next === 'custom') return;
    const start = istDay(next === 'today' ? 0 : next === '7' ? -6 : -29);
    setFrom(start); setTo(istDay());
    setAction(''); setPage(1);
    setDates({ start, end: istDay() });
  };

  const showCustom = () => {
    setAction(''); setPage(1);
    setDates({ start: from.trim(), end: to.trim() });
  };

  const openText = async (id: number) => {
    setBusy(true);
    setOpened(null);
    try {
      setOpened((await axios.get(`${BACKEND_URL}/api/admin/annotations/${id}`, auth)).data);
    } catch (err) {
      showToast(errorText(err, 'Could not open the text'), 'error');
    } finally { setBusy(false); }
  };

  const run = async (work_: () => Promise<any>, done: string, failed: string, leave = false) => {
    setBusy(true);
    try {
      await work_();
      showToast(done, 'success');
      onChanged();
      if (leave) onBack(); else await loadUser();
    } catch (err) {
      showToast(errorText(err, failed), 'error');
    } finally { setBusy(false); }
  };

  const entities = (): any[] => {
    try { return opened?.ner_tags ? JSON.parse(opened.ner_tags) : []; } catch { return []; }
  };

  if (!user) {
    return (
      <View style={ui.card}>
        <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={onBack}><Text style={ui.btnText}>‹ All users</Text></TouchableOpacity>
        <ActivityIndicator color="#7c3aed" style={{ marginTop: 20 }} />
      </View>
    );
  }

  return (
    <View>
      <View style={ui.card}>
        <View style={[ui.row, { alignItems: 'center' }]}>
          <TouchableOpacity style={ui.btn} onPress={onBack}><Text style={ui.btnText}>‹ All users</Text></TouchableOpacity>
          <Text style={ui.title}>@{user.username}</Text>
          <Text style={ui.small}>{user.email}</Text>
        </View>
        <View style={[ui.row, { marginTop: 12 }]}>
          {TABS.map((t) => <Pill key={t.key} label={t.label} active={tab === t.key} onPress={() => setTab(t.key)} />)}
        </View>
      </View>

      {tab === 'overview' ? (
        <View style={ui.card}>
          <View style={ui.row}>
            <View style={ui.stat}><Text style={ui.small}>Status</Text><Text style={ui.statValue}>{user.access_state}</Text></View>
            <View style={ui.stat}><Text style={ui.small}>Policy</Text><Text style={ui.statValue}>{user.access_policy_label}</Text></View>
            <View style={ui.stat}><Text style={ui.small}>Saved work</Text><Text style={ui.statValue}>{user.annotation_count}</Text></View>
          </View>
          <Text style={[ui.text, { marginTop: 12 }]}>Last login: {istTime(user.last_login_at)}</Text>
          <Text style={ui.text}>Account created: {istTime(user.created_at)}</Text>
          <Text style={ui.text}>Extra permissions: {user.access_extras.length ? user.access_extras.join(', ') : 'none'}</Text>
          <Text style={ui.text}>Groups: {user.groups.length ? user.groups.map((g: any) => g.name).join(', ') : 'none'}</Text>
          <Text style={ui.text}>
            {user.is_rented
              ? `Rental: ${user.rent_status}, until ${istTime(user.rent_expires_at)}, ${user.rent_used_analyses}/${user.rent_max_analyses || 'no limit'} analyses, `
                + `${user.rent_used_chars}/${user.rent_max_chars || 'no limit'} characters`
              : 'Rental: not a rented ID'}
          </Text>
          {!user.is_active ? <Text style={[ui.text, ui.failed]}>Disabled. Reason: {user.disabled_reason || 'not given'}</Text> : null}
        </View>
      ) : null}

      {tab === 'activity' ? (
        <View style={ui.card}>
          <View style={ui.row}>
            <Pill label="Today" active={range === 'today'} onPress={() => chooseRange('today')} />
            <Pill label="7 days" active={range === '7'} onPress={() => chooseRange('7')} />
            <Pill label="30 days" active={range === '30'} onPress={() => chooseRange('30')} />
            <Pill label="Choose dates" active={range === 'custom'} onPress={() => chooseRange('custom')} />
          </View>
          {range === 'custom' ? (
            <View style={[ui.row, { marginTop: 10, alignItems: 'center' }]}>
              <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { width: 130 }]} value={from} onChangeText={setFrom} placeholder="From (YYYY-MM-DD)" />
              <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { width: 130 }]} value={to} onChangeText={setTo} placeholder="To (YYYY-MM-DD)" />
              <TouchableOpacity style={[ui.btn, ui.primary]} onPress={showCustom}><Text style={[ui.btnText, ui.primaryText]}>Show</Text></TouchableOpacity>
            </View>
          ) : null}
          {usage ? (
            <>
              <Text style={[ui.small, { marginVertical: 10 }]}>
                {`${usage.start} to ${usage.end} (Indian time). Only successful work is counted. Activity is kept for 180 days, admin actions for 1 year.`}
              </Text>
              <View style={ui.row}>
                {([['NER', usage.ner], ['Translation', usage.translation], ['Uploads', usage.uploads]] as [string, any][]).map(([name, v]) => (
                  <View key={name} style={ui.stat}>
                    <Text style={ui.small}>{name}</Text><Text style={ui.statValue}>{v.count}</Text>
                    <Text style={ui.small}>{v.chars.toLocaleString()} characters</Text>
                  </View>
                ))}
                {([['Saved', usage.saves], ['Exports', usage.exports], ['Logins', usage.logins], ['Failed', usage.failed]] as [string, number][]).map(([name, v]) => (
                  <View key={name} style={ui.stat}><Text style={ui.small}>{name}</Text><Text style={ui.statValue}>{v}</Text></View>
                ))}
              </View>
            </>
          ) : null}
          {activity ? (
            <>
              <Text style={ui.label}>Result</Text>
              <View style={ui.row}>
                {(['all', 'ok', 'failed'] as const).map((r) => (
                  <Pill key={r} label={r === 'all' ? 'All results' : r === 'ok' ? 'Successful' : 'Failed only'} active={result === r}
                    onPress={() => { setResult(r); setPage(1); }} />
                ))}
              </View>
              <Text style={ui.label}>Action</Text>
              <View style={ui.row}>
                <Pill label="All actions" active={!action} onPress={() => { setAction(''); setPage(1); }} />
                {activity.actions.map((a: string) => (
                  <Pill key={a} label={actionLabel(a)} active={action === a} onPress={() => { setAction(a); setPage(1); }} />
                ))}
              </View>
              <View style={{ height: 10 }} />
              {activity.items.length === 0 ? <Text style={ui.small}>No activity for these filters.</Text> : activity.items.map((i: any) => (
                <View key={i.id} style={ui.line}>
                  <Text style={ui.text}>
                    {actionLabel(i.action)}{i.ok ? '' : <Text style={ui.failed}> · failed</Text>}
                  </Text>
                  <Text style={ui.small}>
                    {[istTime(i.created_at),
                      i.actor !== user.username ? `by @${i.actor}` : '',
                      i.username !== user.username ? `for @${i.username}` : '',
                      i.source_lang || i.target_lang ? `${i.source_lang || '?'}${i.target_lang ? ` → ${i.target_lang}` : ''}` : '',
                      i.chars !== null ? `${i.chars.toLocaleString()} characters` : '',
                      i.ref_id ? `#${i.ref_id.slice(0, 8)}` : '',
                      i.details || ''].filter(Boolean).join(' · ')}
                  </Text>
                </View>
              ))}
              <Pager page={activity.page} pages={activity.pages} total={activity.total} onPage={setPage} />
            </>
          ) : <ActivityIndicator color="#7c3aed" style={{ marginTop: 16 }} />}
        </View>
      ) : null}

      {tab === 'work' ? (
        <View style={ui.card}>
          <Text style={ui.small}>These are short previews. Opening the full text is read-only, and it is recorded in the activity log with your name and the time.</Text>
          {opened ? (
            <View style={[ui.stat, { marginTop: 12 }]}>
              <View style={[ui.row, { alignItems: 'center', marginBottom: 8 }]}>
                <Text style={ui.heading}>{`#${opened.id} · full text (read-only)`}</Text>
                <TouchableOpacity style={ui.btn} onPress={() => setOpened(null)}><Text style={ui.btnText}>Close text</Text></TouchableOpacity>
              </View>
              <Text style={ui.text} selectable>{opened.original_text}</Text>
              {opened.translated_text ? <><Text style={ui.label}>Translation</Text><Text style={ui.text} selectable>{opened.translated_text}</Text></> : null}
              <Text style={ui.label}>Entities</Text>
              <Text style={ui.text}>
                {entities().length ? entities().slice(0, 300).map((e) => `${e.word} (${e.entity_group || '?'})`).join(', ') : 'none'}
                {entities().length > 300 ? ` … and ${entities().length - 300} more` : ''}
              </Text>
            </View>
          ) : null}
          <View style={{ height: 10 }} />
          {!work ? <ActivityIndicator color="#7c3aed" /> : work.items.length === 0 ? <Text style={ui.small}>No saved work.</Text> : (
            <>
              {work.items.map((a: any) => (
                <View key={a.id} style={ui.line}>
                  <Text style={ui.small}>{`#${a.id} · ${a.source_lang} → ${a.target_lang} · ${a.review_status}${typeof a.checked_percent === 'number' ? ` · ✓ ${a.checked_percent}% checked` : ''}`}</Text>
                  <Text style={ui.text} numberOfLines={2}>{a.original_text}</Text>
                  <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start', marginTop: 6 }, busy && ui.off]} disabled={busy} onPress={() => openText(a.id)}>
                    <Text style={ui.btnText}>Open full text</Text>
                  </TouchableOpacity>
                </View>
              ))}
              <Pager page={work.page} pages={work.pages} total={work.total} onPage={(p) => { setOpened(null); setWorkPage(p); }} />
            </>
          )}
        </View>
      ) : null}

      {tab === 'control' ? (
        <View>
          {!isSelf ? (
            <View style={ui.card}>
              <Text style={ui.heading}>What this account can do</Text>
              <Text style={ui.small}>{user.access_policy_label}{user.access_extras.length ? ` + ${user.access_extras.join(', ')}` : ''}</Text>
              <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start', marginTop: 8 }]} onPress={() => onAccess(user)}>
                <Text style={ui.btnText}>Change access</Text>
              </TouchableOpacity>
            </View>
          ) : null}

          <View style={ui.card}>
            <Text style={ui.heading}>Log out on all devices</Text>
            <Text style={ui.small}>
              {isSelf ? 'This ends all your logins, including this one.' : 'This ends all logins of this account. The user can log in again; use Disable to prevent that.'}
            </Text>
            <View style={[ui.row, { marginTop: 8 }]}>
              {!askLogout ? (
                <TouchableOpacity style={ui.btn} onPress={() => setAskLogout(true)}><Text style={ui.btnText}>Force logout</Text></TouchableOpacity>
              ) : (
                <>
                  <TouchableOpacity style={[ui.btn, ui.amber, busy && ui.off]} disabled={busy}
                    onPress={() => { setAskLogout(false); run(() => axios.post(`${url}/logout`, {}, auth), `@${user.username} is logged out everywhere`, 'Logout failed'); }}>
                    <Text style={[ui.btnText, ui.amberText]}>Yes, log out everywhere</Text>
                  </TouchableOpacity>
                  <TouchableOpacity style={ui.btn} onPress={() => setAskLogout(false)}><Text style={ui.btnText}>No</Text></TouchableOpacity>
                </>
              )}
            </View>
          </View>

          {!isSelf ? (
            <View style={ui.card}>
              <Text style={ui.heading}>{user.is_active ? 'Disable this account (keeps all data)' : 'This account is disabled'}</Text>
              <Text style={ui.small}>A disabled user cannot log in. Nothing is deleted, and you can enable the account again. Only you can see the reason.</Text>
              <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8 }]} value={reason} onChangeText={setReason} maxLength={300} placeholder="Reason (optional)" />
              <View style={[ui.row, { marginTop: 8 }]}>
                <TouchableOpacity style={[ui.btn, ui.amber, busy && ui.off]} disabled={busy}
                  onPress={() => run(() => axios.patch(url, { is_active: false, disabled_reason: reason }, auth), user.is_active ? 'Account disabled' : 'Reason saved', 'Update failed')}>
                  <Text style={[ui.btnText, ui.amberText]}>{user.is_active ? 'Disable account' : 'Save reason'}</Text>
                </TouchableOpacity>
                {!user.is_active ? (
                  <TouchableOpacity style={[ui.btn, ui.primary, busy && ui.off]} disabled={busy}
                    onPress={() => run(() => axios.patch(url, { is_active: true }, auth), 'Account enabled', 'Update failed')}>
                    <Text style={[ui.btnText, ui.primaryText]}>Enable account</Text>
                  </TouchableOpacity>
                ) : null}
              </View>
            </View>
          ) : null}

          {!isSelf ? (
            <View style={[ui.card, { borderColor: '#fca5a5' }]}>
              <Text style={[ui.heading, { color: '#b91c1c' }]}>Delete this account for ever</Text>
              <Text style={ui.small}>
                {`This deletes the account and its ${user.annotation_count} saved annotation(s). It cannot be undone. To keep the data, disable the account instead.`}
              </Text>
              <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8 }]} value={typed} onChangeText={setTyped} autoCapitalize="none" autoCorrect={false}
                placeholder="Type the exact username to delete" />
              <TouchableOpacity style={[ui.btn, ui.danger, { alignSelf: 'flex-start', marginTop: 8 }, (busy || typed !== user.username) && ui.off]}
                disabled={busy || typed !== user.username}
                onPress={() => run(() => axios.delete(url, { ...auth, params: { confirm_username: typed } }), `Deleted @${user.username}`, 'Delete failed', true)}>
                <Text style={[ui.btnText, ui.dangerText]}>Delete for ever</Text>
              </TouchableOpacity>
            </View>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

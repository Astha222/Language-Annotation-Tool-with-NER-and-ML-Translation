import React, { useCallback, useEffect, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, ActivityIndicator } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { ShowToast, errorText, ui } from './adminUi';

interface Group { id: number; name: string; description: string | null; member_count: number }

export default function AdminGroups({ token, showToast }: { token: string | null; showToast: ShowToast }) {
  const url = `${BACKEND_URL}/api/admin/groups`;
  const auth = { headers: { Authorization: `Bearer ${token}` } };

  const [groups, setGroups] = useState<Group[] | null>(null);
  const [open, setOpen] = useState<any>(null);             // the open group with its members
  const [busy, setBusy] = useState(false);
  const [newName, setNewName] = useState('');
  const [newAbout, setNewAbout] = useState('');
  const [name, setName] = useState('');
  const [about, setAbout] = useState('');
  const [search, setSearch] = useState('');
  const [found, setFound] = useState<any[] | null>(null);
  const [chosen, setChosen] = useState<Record<number, string>>({});       // stays when the search changes
  const [askDelete, setAskDelete] = useState(false);
  const newest = useRef(0);

  const loadGroups = useCallback(async () => {
    try {
      setGroups((await axios.get(url, auth)).data.groups);
    } catch (err) {
      showToast(errorText(err, 'Could not load the groups'), 'error');
    }
  }, [token]);

  useEffect(() => { loadGroups(); }, [loadGroups]);

  const show = async (id: number, reset = true) => {
    const r = await axios.get(`${url}/${id}`, auth);
    setOpen(r.data);
    if (reset) {
      setName(r.data.name); setAbout(r.data.description || '');
      setSearch(''); setFound(null); setChosen({}); setAskDelete(false);
    }
  };

  const run = async (work: () => Promise<void>, done: string, failed: string) => {
    setBusy(true);
    try {
      await work();
      if (done) showToast(done, 'success');
    } catch (err) {
      showToast(errorText(err, failed), 'error');
    } finally { setBusy(false); }
  };

  const create = () => run(async () => {
    const r = await axios.post(url, { name: newName, description: newAbout || null }, auth);
    setNewName(''); setNewAbout('');
    await loadGroups();
    await show(r.data.id);
  }, 'Group created', 'Could not create the group');

  const save = () => run(async () => {
    await axios.patch(`${url}/${open.id}`, { name, description: about || null }, auth);
    await loadGroups();
    await show(open.id);
  }, 'Group saved', 'Could not save the group');

  const remove = () => run(async () => {
    await axios.delete(`${url}/${open.id}`, auth);
    setOpen(null);
    await loadGroups();
  }, 'Group deleted. Its members keep their accounts.', 'Could not delete the group');

  const findUsers = () => run(async () => {
    const id = ++newest.current;
    const r = await axios.get(`${BACKEND_URL}/api/admin/users`, { ...auth, params: { search: search.trim(), filter: 'all' } });
    if (id === newest.current) setFound(r.data.users.filter((u: any) => u.role !== 'admin'));
  }, '', 'Could not search the users');

  const addChosen = () => run(async () => {
    const r = await axios.post(`${url}/${open.id}/members`, { user_ids: Object.keys(chosen).map(Number) }, auth);
    setChosen({});
    await loadGroups();
    await show(open.id, false);
    showToast(`${r.data.added} user(s) added`, 'success');
  }, '', 'Could not add the users');

  const removeMember = (id: number, username: string) => run(async () => {
    await axios.delete(`${url}/${open.id}/members/${id}`, auth);
    await loadGroups();
    await show(open.id, false);
  }, `@${username} removed from the group`, 'Could not remove the user');

  const toggle = (id: number, username: string) => setChosen((now) => {
    const next = { ...now };
    if (next[id]) delete next[id]; else next[id] = username;
    return next;
  });

  if (open) {
    const members = new Set<number>(open.members.map((m: any) => m.id));
    const picked = Object.values(chosen);
    const matches = (found || []).filter((u) => !members.has(u.id));
    return (
      <View>
        <View style={ui.card}>
          <TouchableOpacity style={[ui.btn, { alignSelf: 'flex-start' }]} onPress={() => setOpen(null)}><Text style={ui.btnText}>‹ All groups</Text></TouchableOpacity>
          <Text style={ui.label}>Group name</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={name} onChangeText={setName} maxLength={60} placeholder="Group name" />
          <Text style={ui.label}>Description (optional)</Text>
          <TextInput placeholderTextColor="#a78bfa" style={ui.input} value={about} onChangeText={setAbout} maxLength={300} placeholder="Group description" />
          <View style={[ui.row, { marginTop: 10 }]}>
            <TouchableOpacity style={[ui.btn, ui.primary, (busy || !name.trim()) && ui.off]} disabled={busy || !name.trim()} onPress={save}>
              <Text style={[ui.btnText, ui.primaryText]}>Save group</Text>
            </TouchableOpacity>
            {!askDelete ? (
              <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(true)}><Text style={ui.btnText}>Delete group</Text></TouchableOpacity>
            ) : (
              <>
                <TouchableOpacity style={[ui.btn, ui.danger, busy && ui.off]} disabled={busy} onPress={remove}>
                  <Text style={[ui.btnText, ui.dangerText]}>Yes, delete the group</Text>
                </TouchableOpacity>
                <TouchableOpacity style={ui.btn} onPress={() => setAskDelete(false)}><Text style={ui.btnText}>No</Text></TouchableOpacity>
              </>
            )}
          </View>
          {askDelete ? <Text style={[ui.small, { marginTop: 6 }]}>Only the group is deleted. Its members keep their accounts and data.</Text> : null}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>{`Members (${open.members.length})`}</Text>
          {open.members.length === 0 ? <Text style={ui.small}>No members yet.</Text> : open.members.map((m: any) => (
            <View key={m.id} style={[ui.line, ui.row, { alignItems: 'center' }]}>
              <View style={{ flexGrow: 1, flexBasis: 160 }}>
                <Text style={ui.text}>@{m.username}</Text>
                <Text style={ui.small}>{`${m.access_state} · ${m.access_policy_label}`}</Text>
              </View>
              <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={() => removeMember(m.id, m.username)}>
                <Text style={ui.btnText}>Remove</Text>
              </TouchableOpacity>
            </View>
          ))}
        </View>

        <View style={ui.card}>
          <Text style={ui.heading}>Add users</Text>
          <View style={[ui.row, { alignItems: 'center' }]}>
            <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { flexGrow: 1, flexBasis: 180 }]} value={search} onChangeText={setSearch} autoCapitalize="none"
              placeholder="Search users to add" onSubmitEditing={findUsers} />
            <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={findUsers}><Text style={ui.btnText}>Find users</Text></TouchableOpacity>
          </View>
          {found ? (
            <View style={[ui.row, { marginTop: 10 }]}>
              {matches.length === 0 ? <Text style={ui.small}>Nobody else found.</Text> : matches.slice(0, 50).map((u) => (
                <TouchableOpacity key={u.id} style={[ui.pill, !!chosen[u.id] && ui.pillActive]} onPress={() => toggle(u.id, u.username)}>
                  <Text style={[ui.pillText, !!chosen[u.id] && ui.pillTextActive]}>{`${chosen[u.id] ? '✓ ' : ''}@${u.username}`}</Text>
                </TouchableOpacity>
              ))}
            </View>
          ) : null}
          {matches.length > 50 ? <Text style={ui.small}>Only the first 50 are shown. Search for a name to find others.</Text> : null}
          {picked.length ? (
            <>
              <Text style={[ui.small, { marginTop: 10 }]}>{`Chosen (${picked.length}): ${picked.map((n) => `@${n}`).join(', ')}`}</Text>
              <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 8 }, busy && ui.off]} disabled={busy} onPress={addChosen}>
                <Text style={[ui.btnText, ui.primaryText]}>Add chosen users</Text>
              </TouchableOpacity>
            </>
          ) : null}
        </View>
      </View>
    );
  }

  return (
    <View>
      <View style={ui.card}>
        <Text style={ui.heading}>New group</Text>
        <Text style={ui.small}>
          A group is a list of users for sending things to them (sending comes in a later version). It gives no permission, and users cannot see it.
        </Text>
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 10 }]} value={newName} onChangeText={setNewName} maxLength={60} placeholder="New group name" />
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { marginTop: 8 }]} value={newAbout} onChangeText={setNewAbout} maxLength={300} placeholder="New group description (optional)" />
        <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 10 }, (busy || !newName.trim()) && ui.off]}
          disabled={busy || !newName.trim()} onPress={create}>
          <Text style={[ui.btnText, ui.primaryText]}>Create group</Text>
        </TouchableOpacity>
      </View>
      {!groups ? <ActivityIndicator color="#7c3aed" /> : groups.length === 0 ? (
        <View style={ui.card}><Text style={ui.small}>No groups yet.</Text></View>
      ) : groups.map((g) => (
        <View key={g.id} style={[ui.card, ui.row, { alignItems: 'center' }]}>
          <View style={{ flexGrow: 1, flexBasis: 180 }}>
            <Text style={ui.title}>{g.name}</Text>
            <Text style={ui.small}>{`${g.member_count} member(s)${g.description ? ` · ${g.description}` : ''}`}</Text>
          </View>
          <TouchableOpacity style={[ui.btn, busy && ui.off]} disabled={busy} onPress={() => run(() => show(g.id), '', 'Could not open the group')}>
            <Text style={ui.btnText}>Open group</Text>
          </TouchableOpacity>
        </View>
      ))}
    </View>
  );
}

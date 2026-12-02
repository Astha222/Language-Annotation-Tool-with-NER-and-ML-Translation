import React, { useEffect, useRef, useState } from 'react';
import { View, Text, TextInput, TouchableOpacity } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { Pill, ShowToast, errorText, ui } from './adminUi';

// Choose who gets something: users, groups and/or all users. Used for shared files now, and later for tasks and annotations.
export interface Recipients { userIds: Record<number, string>; groupIds: Record<number, string>; allUsers: boolean }
export const NO_RECIPIENTS: Recipients = { userIds: {}, groupIds: {}, allUsers: false };

interface Props { token: string | null; value: Recipients; onChange: (v: Recipients) => void; showToast: ShowToast }

export default function RecipientPicker({ token, value, onChange, showToast }: Props) {
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const [groups, setGroups] = useState<{ id: number; name: string; member_count: number }[]>([]);
  const [search, setSearch] = useState('');
  const [found, setFound] = useState<any[] | null>(null);
  const newest = useRef(0);

  useEffect(() => {
    axios.get(`${BACKEND_URL}/api/admin/groups`, auth)
      .then((r) => setGroups(r.data.groups))
      .catch((err) => showToast(errorText(err, 'Could not load the groups'), 'error'));
  }, [token]);

  const find = async () => {
    const id = ++newest.current;
    try {
      const r = await axios.get(`${BACKEND_URL}/api/admin/users`, { ...auth, params: { search: search.trim(), filter: 'all' } });
      if (id === newest.current) setFound(r.data.users.filter((u: any) => u.role !== 'admin'));
    } catch (err) {
      showToast(errorText(err, 'Could not search the users'), 'error');
    }
  };

  const flip = (key: 'userIds' | 'groupIds', id: number, name: string) => {
    const next = { ...value[key] };
    if (next[id]) delete next[id]; else next[id] = name;
    onChange({ ...value, [key]: next });
  };

  const users = Object.values(value.userIds);
  return (
    <View>
      <Text style={ui.label}>Users</Text>
      <View style={[ui.row, { alignItems: 'center' }]}>
        <TextInput placeholderTextColor="#a78bfa" style={[ui.input, { flexGrow: 1, flexBasis: 180 }]} value={search} onChangeText={setSearch} autoCapitalize="none"
          placeholder="Search users to send to" onSubmitEditing={find} />
        <TouchableOpacity style={ui.btn} onPress={find}><Text style={ui.btnText}>Find</Text></TouchableOpacity>
      </View>
      {found ? (
        <View style={[ui.row, { marginTop: 8 }]}>
          {found.length === 0 ? <Text style={ui.small}>Nobody found.</Text> : found.slice(0, 40).map((u) => (
            <Pill key={u.id} label={`${value.userIds[u.id] ? '✓ ' : ''}@${u.username}`} active={!!value.userIds[u.id]}
              onPress={() => flip('userIds', u.id, u.username)} />
          ))}
        </View>
      ) : null}
      {users.length ? <Text style={[ui.small, { marginTop: 6 }]}>{`Chosen users (${users.length}): ${users.map((n) => `@${n}`).join(', ')}`}</Text> : null}

      <Text style={ui.label}>Groups</Text>
      <View style={ui.row}>
        {groups.length === 0 ? <Text style={ui.small}>No groups yet (Admin Panel › Groups).</Text> : groups.map((g) => (
          <Pill key={g.id} label={`${value.groupIds[g.id] ? '✓ ' : ''}${g.name} (${g.member_count})`} active={!!value.groupIds[g.id]}
            onPress={() => flip('groupIds', g.id, g.name)} />
        ))}
      </View>

      <Text style={ui.label}>Everyone</Text>
      <View style={ui.row}>
        <Pill label={value.allUsers ? '✓ All users (as of now)' : 'All users (as of now)'} active={value.allUsers}
          onPress={() => onChange({ ...value, allUsers: !value.allUsers })} />
      </View>
      <Text style={[ui.small, { marginTop: 4 }]}>People who join or are added to a group later do not get it.</Text>
    </View>
  );
}

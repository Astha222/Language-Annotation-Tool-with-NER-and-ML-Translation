// Change your own password (My Access). Every other login of the account ends; this one continues with the new token from the server.
import React, { useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet } from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';

export default function ChangePassword() {
  const { token, user, login } = useAuth();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);

  const bytes = (s: string) => new TextEncoder().encode(s).length;
  const problem =
    !current || !next ? '' :
    bytes(next) < 8 || bytes(next) > 72 ? 'The new password must be 8-72 bytes.' :
    next === current ? 'Choose a new password that is different from the current one.' :
    again && again !== next ? 'The two new passwords are not the same.' : '';
  const ready = !!current && !!next && again === next && !problem;

  const submit = async () => {
    if (!ready || busy || !user) return;
    setBusy(true); setMessage(null);
    try {
      const res = await axios.post(`${BACKEND_URL}/api/auth/change-password`,
        { current_password: current, new_password: next },
        { headers: { Authorization: `Bearer ${token}` } });
      await login(res.data.access_token, user);        // the old token no longer works
      setCurrent(''); setNext(''); setAgain('');
      setMessage({ text: 'Password changed. You were logged out on every other device.', ok: true });
    } catch (err: any) {
      setMessage({ text: err?.response?.data?.detail || 'The password could not be changed.', ok: false });
    } finally { setBusy(false); }
  };

  return (
    <View style={styles.card}>
      <Text style={styles.title}>Change password</Text>
      <Text style={styles.hint}>After the change you stay logged in here; every other login of this account ends.</Text>
      <TextInput style={styles.input} value={current} onChangeText={setCurrent} placeholder="Current password" placeholderTextColor="#a5a3c2"
        secureTextEntry autoComplete="current-password" />
      <TextInput style={styles.input} value={next} onChangeText={setNext} placeholder="New password (8-72 characters)" placeholderTextColor="#a5a3c2"
        secureTextEntry autoComplete="new-password" />
      <TextInput style={styles.input} value={again} onChangeText={setAgain} placeholder="New password again" placeholderTextColor="#a5a3c2"
        secureTextEntry autoComplete="new-password" onSubmitEditing={submit} />
      {problem ? <Text style={styles.err}>{problem}</Text> : null}
      {message ? <Text style={message.ok ? styles.ok : styles.err}>{message.text}</Text> : null}
      <TouchableOpacity style={[styles.btn, (!ready || busy) && styles.off]} onPress={submit} disabled={!ready || busy}>
        <Text style={styles.btnText}>{busy ? 'Changing…' : 'Change password'}</Text>
      </TouchableOpacity>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: '#fff', borderRadius: 18, padding: 18, marginBottom: 16, borderWidth: 1, borderColor: '#EDE9FE',
    shadowColor: '#7c3aed', shadowOffset: { width: 0, height: 4 }, shadowOpacity: 0.07, shadowRadius: 14,
  },
  title: { fontSize: 11, fontWeight: '800', color: '#7c3aed', textTransform: 'uppercase', letterSpacing: 1, marginBottom: 6 },
  hint: { fontSize: 12, color: '#6b7280', marginBottom: 10 },
  input: {
    borderWidth: 1.5, borderColor: '#EDE9FE', borderRadius: 10, paddingHorizontal: 12, paddingVertical: 9, fontSize: 14,
    color: '#1e1b4b', backgroundColor: '#F8F7FF', marginBottom: 8, maxWidth: 420,
  },
  err: { fontSize: 12, color: '#b91c1c', marginBottom: 8 },
  ok: { fontSize: 12, color: '#15803d', marginBottom: 8 },
  btn: { alignSelf: 'flex-start', backgroundColor: '#7c3aed', borderRadius: 10, paddingHorizontal: 18, paddingVertical: 10 },
  btnText: { color: '#fff', fontWeight: '700', fontSize: 13 },
  off: { opacity: 0.45 },
});

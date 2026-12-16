import React, { useState } from 'react';
import { View, Text, TextInput, TouchableOpacity, StyleSheet, ActivityIndicator, ScrollView } from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';

interface RegisterScreenProps {
  onSwitchToLogin: () => void;
}

export default function RegisterScreen({ onSwitchToLogin }: RegisterScreenProps) {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  // normal: works at once (with a daily limit) | rented: waits; a rental request goes to the administrator
  const [accountType, setAccountType] = useState<'normal' | 'rented'>('normal');
  const [rentalDays, setRentalDays] = useState(30);
  const [rentalNote, setRentalNote] = useState('');
  const { login } = useAuth();

  const handleRegister = async () => {
    if (!username || !email || !password || !confirmPassword) {
      setError('Please fill in all fields');
      return;
    }
    if (password.length < 8) {
      setError('Password must be at least 8 characters');
      return;
    }
    if (password !== confirmPassword) {
      setError('Passwords do not match');
      return;
    }

    setLoading(true);
    setError('');
    try {
      // Register
      await axios.post(`${BACKEND_URL}/api/auth/register`, {
        username: username.trim(), email: email.trim(), password, account_type: accountType,
        ...(accountType === 'rented' ? { rental_days: rentalDays, rental_note: rentalNote.trim() || null } : {}),
      });
      
      // Auto-login
      const loginRes = await axios.post(`${BACKEND_URL}/api/auth/login`, { username: username.trim(), password });
      const token = loginRes.data.access_token;
      
      const userRes = await axios.get(`${BACKEND_URL}/api/auth/me`, {
        headers: { Authorization: `Bearer ${token}` }
      });
      
      await login(token, userRes.data);
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Registration failed. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <View style={styles.header}>
        <View style={styles.logoBox}><Text style={styles.logoText}>LAT</Text></View>
        <Text style={styles.headerTitle}>Language Annotation Tool</Text>
        <Text style={styles.headerSub}>Create an account</Text>
      </View>
      <View style={styles.form}>
        {error ? <Text style={styles.errorText}>{error}</Text> : null}
        
        <TextInput
          style={styles.input}
          placeholder="Username"
          placeholderTextColor="#a78bfa"
          value={username}
          onChangeText={setUsername}
          autoCapitalize="none"
        />

        <TextInput
          style={styles.input}
          placeholder="Email"
          placeholderTextColor="#a78bfa"
          value={email}
          onChangeText={setEmail}
          autoCapitalize="none"
          keyboardType="email-address"
        />
        
        <TextInput
          style={styles.input}
          placeholder="Password"
          placeholderTextColor="#a78bfa"
          value={password}
          onChangeText={setPassword}
          secureTextEntry
        />

        <TextInput
          style={styles.input}
          placeholder="Confirm Password"
          placeholderTextColor="#a78bfa"
          value={confirmPassword}
          onChangeText={setConfirmPassword}
          secureTextEntry
        />
        
        <Text style={styles.typeLabel}>Account type</Text>
        <View style={styles.typeRow}>
          {([
            ['normal', 'Normal account', 'Works right away, with a daily usage limit'],
            ['rented', 'Rented ID', 'The administrator approves it and sets days and limits'],
          ] as const).map(([key, title, sub]) => (
            <TouchableOpacity key={key} style={[styles.typeCard, accountType === key && styles.typeCardOn]} onPress={() => setAccountType(key)}>
              <Text style={[styles.typeTitle, accountType === key && styles.typeTitleOn]}>{title}</Text>
              <Text style={styles.typeSub}>{sub}</Text>
            </TouchableOpacity>
          ))}
        </View>
        {accountType === 'rented' ? (
          <View style={{ marginBottom: 12 }}>
            <Text style={styles.typeLabel}>Days you need</Text>
            <View style={styles.dayRow}>
              {[7, 15, 30, 90].map((d) => (
                <TouchableOpacity key={d} style={[styles.dayChip, rentalDays === d && styles.dayChipOn]} onPress={() => setRentalDays(d)}>
                  <Text style={[styles.dayText, rentalDays === d && styles.dayTextOn]}>{d} days</Text>
                </TouchableOpacity>
              ))}
            </View>
            <TextInput style={styles.input} placeholder="Note for the administrator (optional)" placeholderTextColor="#a78bfa"
              value={rentalNote} onChangeText={setRentalNote} maxLength={500} />
          </View>
        ) : null}

        <Text style={{ fontSize: 12, color: '#6b5f8d', marginBottom: 12, lineHeight: 17 }}>
          {accountType === 'normal'
            ? 'You can use the tool as soon as you register, up to a daily limit. The administrator can give you tasks, change what your account can do or disable it. '
            : 'Your account waits until the administrator approves your rented ID and sets its price (in one payment or installments). '
              + 'Then you pay in My Access and the ID starts. Until then you can only see its status there. '}
          The administrator can see your account details, your activity (which features you use and when, text length, languages) and the work you save.
          By registering you agree to this.
        </Text>

        <TouchableOpacity style={styles.button} onPress={handleRegister} disabled={loading}>
          {loading ? (
            <ActivityIndicator color="#fff" />
          ) : (
            <Text style={styles.buttonText}>Register</Text>
          )}
        </TouchableOpacity>

        <TouchableOpacity onPress={onSwitchToLogin} style={styles.linkContainer}>
          <Text style={styles.linkText}>Already have an account? Login</Text>
        </TouchableOpacity>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: {
    flexGrow: 1,
    backgroundColor: '#F3F2FF',
    justifyContent: 'center',
    alignItems: 'center',
    paddingVertical: 24,
  },
  typeLabel: { fontSize: 12, fontWeight: '700', color: '#6d28d9', marginBottom: 6 },
  typeRow: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  typeCard: { flex: 1, borderWidth: 1.5, borderColor: '#EDE9FE', borderRadius: 12, padding: 10, backgroundColor: '#F8F7FF' },
  typeCardOn: { borderColor: '#7c3aed', backgroundColor: '#F3E8FF' },
  typeTitle: { fontSize: 13, fontWeight: '800', color: '#4c1d95', marginBottom: 2 },
  typeTitleOn: { color: '#6d28d9' },
  typeSub: { fontSize: 11, color: '#6b5f8d', lineHeight: 15 },
  dayRow: { flexDirection: 'row', gap: 6, marginBottom: 10, flexWrap: 'wrap' },
  dayChip: { borderWidth: 1.5, borderColor: '#EDE9FE', borderRadius: 16, paddingHorizontal: 10, paddingVertical: 5 },
  dayChipOn: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  dayText: { fontSize: 12, fontWeight: '600', color: '#6d28d9' },
  dayTextOn: { color: '#fff' },
  header: {
    alignItems: 'center',
    justifyContent: 'center',
    paddingBottom: 28,
  },
  logoBox: {
    backgroundColor: '#7c3aed',
    width: 72,
    height: 72,
    borderRadius: 20,
    justifyContent: 'center',
    alignItems: 'center',
    marginBottom: 16,
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 8 },
    shadowOpacity: 0.35,
    shadowRadius: 16,
  },
  logoText: {
    color: '#ffffff',
    fontSize: 26,
    fontWeight: '900',
    letterSpacing: 1,
  },
  headerTitle: {
    color: '#1e1b4b',
    fontSize: 24,
    fontWeight: '800',
    marginBottom: 6,
  },
  headerSub: {
    color: '#8b7bb8',
    fontSize: 14,
    fontWeight: '500',
  },

  form: {
    backgroundColor: '#ffffff',
    borderRadius: 24,
    padding: 28,
    width: 360,
    maxWidth: '90%' as any,
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 8 },
    shadowOpacity: 0.1,
    shadowRadius: 24,
    borderWidth: 1,
    borderColor: '#EDE9FE',
  },
  input: {
    backgroundColor: '#F8F7FF',
    padding: 15,
    borderRadius: 12,
    marginBottom: 14,
    borderWidth: 1.5,
    borderColor: '#EDE9FE',
    fontSize: 15,
    color: '#1e1b4b',
  },
  button: {
    backgroundColor: '#7c3aed',
    padding: 16,
    borderRadius: 12,
    alignItems: 'center',
    marginTop: 6,
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 6 },
    shadowOpacity: 0.3,
    shadowRadius: 12,
  },
  buttonText: {
    color: '#fff',
    fontSize: 16,
    fontWeight: '700',
    letterSpacing: 0.3,
  },
  errorText: {
    color: '#ec4899',
    marginBottom: 14,
    textAlign: 'center',
    fontSize: 13,
    fontWeight: '600',
    backgroundColor: '#fdf2f8',
    padding: 10,
    borderRadius: 8,
  },
  linkContainer: {
    marginTop: 20,
    alignItems: 'center',
  },
  linkText: {
    color: '#7c3aed',
    fontSize: 14,
    fontWeight: '600',
  },
});

import React, { useState, useCallback, useEffect } from 'react';
import {
  View, Text, TouchableOpacity, StyleSheet, ScrollView,
  TextInput, ActivityIndicator,
} from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';
import ChangePassword from '../components/ChangePassword';
import RentPayments from '../components/RentPayments';

interface RentalRequestItem {
  id: number;
  requested_days: number;
  plan_name: string;
  offered_amount: number;
  requested_max_analyses: number | null;
  requested_max_chars: number | null;
  note: string | null;
  status: string;
  admin_note: string | null;
  reviewed_by: string | null;
  created_at: string;
  reviewed_at: string | null;
}

const PRESET_DAYS = [7, 15, 30, 90];

const PERMISSION_LABELS: Record<string, string> = {
  'ner.run': 'Find entities (NER)',
  'translate.run': 'Translate text',
  'sentiment.run': 'Find sentiment (positive / neutral / negative)',
  'annotations.view': 'See your annotations',
  'annotations.save': 'Save annotations',
  'annotations.edit': 'Edit, review and delete your annotations',
  'documents.upload': 'Upload documents',
  'export.use': 'Export your annotations',
  'shared.view': 'See items shared with you',
  'tasks.work': 'Work on tasks the admin gives you',
  'files.download': 'Download shared files',
};

export default function RentalScreen() {
  const { token, user, refreshUser, can } = useAuth();
  const authHeaders = () => ({ headers: { Authorization: `Bearer ${token}` } });

  const [requests, setRequests] = useState<RentalRequestItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [toast, setToast] = useState<{ msg: string; type: 'success' | 'error' | 'info' } | null>(null);

  const [days, setDays] = useState('30');
  const [planName, setPlanName] = useState('Standard 30 Days');
  const [amount, setAmount] = useState('499');
  const [maxAnalyses, setMaxAnalyses] = useState('');
  const [maxChars, setMaxChars] = useState('');
  const [note, setNote] = useState('');
  const [sharedWork, setSharedWork] = useState<any[]>([]);       // own work the admin shares now

  const showToast = (msg: string, type: 'success' | 'error' | 'info' = 'info') => {
    setToast({ msg, type });
    setTimeout(() => setToast(null), 3200);
  };

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const res = await axios.get(`${BACKEND_URL}/api/rental/status`, authHeaders());
      setRequests(res.data.requests || []);
      await refreshUser();
    } catch {
      showToast('Failed to load ID rent status', 'error');
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { fetchStatus(); }, [fetchStatus]);
  useEffect(() => {
    if (!can('annotations.view')) return;
    axios.get(`${BACKEND_URL}/api/shared/my-work`, authHeaders()).then((r) => setSharedWork(r.data.items)).catch(() => setSharedWork([]));
  }, [token]);

  const handlePreset = (d: number) => {
    setDays(String(d));
    setPlanName(`Standard ${d} Days`);
  };

  const handleSubmit = async () => {
    const parsedDays = parseInt(days, 10);
    if (!parsedDays || parsedDays < 1) {
      showToast('Enter a valid number of days', 'error');
      return;
    }
    setSubmitting(true);
    try {
      await axios.post(
        `${BACKEND_URL}/api/rental/request`,
        {
          requested_days: parsedDays,
          plan_name: planName.trim() || `${parsedDays} Days`,
          offered_amount: parseFloat(amount) || 0,
          requested_max_analyses: maxAnalyses.trim() ? parseInt(maxAnalyses, 10) : null,
          requested_max_chars: maxChars.trim() ? parseInt(maxChars, 10) : null,
          note: note.trim() || null,
        },
        authHeaders(),
      );
      setNote('');
      showToast('Rent request sent to admin!', 'success');
      await fetchStatus();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Could not submit rent request', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const isRented = !!user?.is_rented;
  const usedAnalyses = user?.rent_used_analyses ?? 0;
  const maxA = user?.rent_max_analyses ?? null;
  const usedChars = user?.rent_used_chars ?? 0;
  const maxC = user?.rent_max_chars ?? null;
  const aPct = maxA ? Math.min(100, Math.round((usedAnalyses / maxA) * 100)) : 0;
  const cPct = maxC ? Math.min(100, Math.round((usedChars / maxC) * 100)) : 0;

  return (
    <ScrollView style={styles.root} contentContainerStyle={styles.container}>
      {toast ? (
        <View style={[styles.toast, { backgroundColor: toast.type === 'success' ? '#16a34a' : toast.type === 'error' ? '#dc2626' : '#7c3aed' }]}>
          <Text style={styles.toastText}>{toast.msg}</Text>
        </View>
      ) : null}

      {/* A normal account's daily limit (India-time day) */}
      {user?.daily_usage?.applies ? (
        <View style={styles.card}>
          <Text style={styles.cardTitle}>Today's usage · normal account</Text>
          <Text style={{ fontSize: 15, fontWeight: '700', color: '#1e1b4b', marginTop: 6 }}>
            {`${user.daily_usage.used_analyses}${user.daily_usage.max_analyses ? ` / ${user.daily_usage.max_analyses}` : ''} analyses`}
            {`  ·  ${user.daily_usage.used_chars.toLocaleString()}${user.daily_usage.max_chars ? ` / ${user.daily_usage.max_chars.toLocaleString()}` : ''} characters`}
          </Text>
          <Text style={{ fontSize: 12, color: '#6b7280', marginTop: 6 }}>
            The limit starts again at midnight (India time). Each NER or translation counts as one analysis. For more, request a rented ID below.
          </Text>
        </View>
      ) : null}

      {/* Current ID & Rental Summary Card */}
      <View style={styles.card}>
        <View style={styles.cardHeader}>
          <View style={{ flexShrink: 1 }}>
            <Text style={styles.cardTitle}>My Account & ID Rent Status</Text>
            <Text style={styles.usernameTitle} numberOfLines={1}>@{user?.username}</Text>
          </View>
          <View style={[
            styles.statusPill,
            isRented && user?.rent_status === 'active' ? styles.pillActive :
            isRented && (user?.rent_status === 'expired' || user?.rent_status === 'unpaid') ? styles.pillExpired : styles.pillStandard,
          ]}>
            <Text style={[
              styles.statusPillText,
              isRented && user?.rent_status === 'active' ? styles.textActive :
              isRented && (user?.rent_status === 'expired' || user?.rent_status === 'unpaid') ? styles.textExpired : styles.textStandard,
            ]}>
              {isRented ? `RENTED · ${user?.rent_status === 'unpaid' ? 'PAYMENT DUE' : (user?.rent_status || 'active').toUpperCase()}`
                : user?.access_state === 'pending' ? 'WAITING FOR APPROVAL' : 'STANDARD ACCOUNT'}
            </Text>
          </View>
        </View>

        {user?.access_message ? (
          <View style={styles.warningBanner}>
            <Text style={styles.warningBannerText}>{user.access_message}</Text>
          </View>
        ) : null}
        <Text style={styles.standardDesc}>
          Access policy: {user?.access_policy_label || 'No access'}.{' '}
          {user?.permissions?.length
            ? `You can: ${user.permissions.map((p) => PERMISSION_LABELS[p] || p).join(', ')}.`
            : user?.access_state === 'unpaid' ? 'Your features open as soon as the payment below is made.'
            : 'No feature is open for you right now. Press Refresh below to check again.'}
        </Text>
        <Text style={[styles.standardDesc, { marginTop: 6, marginBottom: 10 }]}>
          The administrator can see your account details, your activity (which features you use and when, text length, languages)
          and the work you save.
        </Text>

        {user?.rent_warning ? (
          <View style={styles.warningBanner}>
            <Text style={styles.warningBannerText}>⚠ {user.rent_warning}</Text>
          </View>
        ) : null}

        {isRented ? (
          <View style={styles.statsGrid}>
            <View style={styles.statBox}>
              <Text style={styles.statLabel}>Plan</Text>
              <Text style={styles.statValue}>{user?.rent_plan_name || 'Custom'}</Text>
            </View>
            <View style={styles.statBox}>
              <Text style={styles.statLabel}>Days Left</Text>
              <Text style={styles.statValue}>
                {user?.rent_days_left !== null && user?.rent_days_left !== undefined ? `${user.rent_days_left}d` : '—'}
              </Text>
            </View>
            <View style={styles.statBox}>
              <Text style={styles.statLabel}>Expires On</Text>
              <Text style={styles.statValue}>
                {user?.rent_expires_at ? new Date(user.rent_expires_at).toLocaleDateString() : '—'}
              </Text>
            </View>
            <View style={styles.statBox}>
              <Text style={styles.statLabel}>Rent & Payment</Text>
              <Text style={[styles.statValue, { color: user?.rent_paid ? '#16a34a' : '#ec4899' }]}>
                ₹{user?.rent_amount ?? 0} · {user?.rent_paid ? 'Paid' : user?.rent_next_payment ? `₹${user.rent_next_payment.amount} due` : 'Unpaid'}
              </Text>
            </View>
          </View>
        ) : (
          <Text style={styles.standardDesc}>
            This account is not a rented ID.{user?.can_request_rental ? ' You can request a time-limited rented ID below.' : ''}
          </Text>
        )}

        {isRented ? (
          <Text style={[styles.standardDesc, { marginTop: 10, marginBottom: 6 }]}>
            Each successful NER or translation counts as 1 analysis (a document with both counts as 2), and so do its characters.
            Each analysis can be saved once as a new entry.
          </Text>
        ) : null}

        {isRented && (maxA || maxC) ? (
          <View style={styles.quotaWrap}>
            {maxA ? (
              <View style={styles.quotaItem}>
                <View style={styles.quotaRow}>
                  <Text style={styles.quotaLabel}>Analyses Used</Text>
                  <Text style={styles.quotaNum}>{usedAnalyses} / {maxA}</Text>
                </View>
                <View style={styles.progressTrack}>
                  <View style={[styles.progressFill, { width: `${aPct}%`, backgroundColor: aPct >= 90 ? '#ec4899' : '#7c3aed' }]} />
                </View>
              </View>
            ) : null}
            {maxC ? (
              <View style={styles.quotaItem}>
                <View style={styles.quotaRow}>
                  <Text style={styles.quotaLabel}>Characters Used</Text>
                  <Text style={styles.quotaNum}>{usedChars.toLocaleString()} / {maxC.toLocaleString()}</Text>
                </View>
                <View style={styles.progressTrack}>
                  <View style={[styles.progressFill, { width: `${cPct}%`, backgroundColor: cPct >= 90 ? '#ec4899' : '#7c3aed' }]} />
                </View>
              </View>
            ) : null}
          </View>
        ) : null}
      </View>

      {isRented ? (
        <RentPayments token={token} username={user?.username || ''} onPaid={refreshUser} showToast={showToast} />
      ) : null}

      {sharedWork.length ? (
        <View style={styles.card}>
          <Text style={styles.cardTitle}>Your work shared by the administrator</Text>
          {sharedWork.map((w, i) => (
            <Text key={i} style={styles.helperText}>{`Your ${w.source} is shared with ${w.users} user(s) as an example.`}</Text>
          ))}
          <Text style={styles.helperText}>They see a read-only copy. You are not told who they are, and they see your name only if the administrator chose to show it.</Text>
        </View>
      ) : null}

      {/* Two column layout: Request form + History */}
      <View style={styles.twoCol}>
        {user?.can_request_rental ? (<View style={[styles.card, styles.col]}>
          <Text style={styles.cardTitle}>{isRented ? 'Request Renewal / Extension' : 'Request ID Rent Plan'}</Text>
          <Text style={styles.helperText}>Select a rental duration and submit a request for admin approval.</Text>

          <Text style={styles.label}>Duration Presets</Text>
          <View style={styles.presetRow}>
            {PRESET_DAYS.map((d) => (
              <TouchableOpacity
                key={d}
                style={[styles.presetChip, days === String(d) && styles.presetChipActive]}
                onPress={() => handlePreset(d)}
              >
                <Text style={[styles.presetChipText, days === String(d) && styles.presetChipTextActive]}>{d} Days</Text>
              </TouchableOpacity>
            ))}
          </View>

          <View style={styles.formRow}>
            <View style={styles.formHalf}>
              <Text style={styles.label}>Days</Text>
              <TextInput style={styles.input} value={days} onChangeText={setDays} keyboardType="numeric" />
            </View>
            <View style={styles.formHalf}>
              <Text style={styles.label}>Plan Name</Text>
              <TextInput style={styles.input} value={planName} onChangeText={setPlanName} />
            </View>
          </View>

          <View style={styles.formRow}>
            <View style={styles.formHalf}>
              <Text style={styles.label}>Rent Amount (₹)</Text>
              <TextInput style={styles.input} value={amount} onChangeText={setAmount} keyboardType="numeric" />
            </View>
            <View style={styles.formHalf}>
              <Text style={styles.label}>Max Analyses (opt.)</Text>
              <TextInput style={styles.input} value={maxAnalyses} onChangeText={setMaxAnalyses} placeholder="Admin decides" placeholderTextColor="#c4b5fd" keyboardType="numeric" />
            </View>
          </View>

          <Text style={styles.label}>Max Characters (optional)</Text>
          <TextInput style={styles.input} value={maxChars} onChangeText={setMaxChars} placeholder="Admin decides" placeholderTextColor="#c4b5fd" keyboardType="numeric" />

          <Text style={styles.label}>Note for Admin (optional)</Text>
          <TextInput
            style={[styles.input, { minHeight: 70, textAlignVertical: 'top' }]}
            multiline
            value={note}
            onChangeText={setNote}
            placeholder="Payment reference, team name, or special request…"
            placeholderTextColor="#c4b5fd"
          />

          <TouchableOpacity style={styles.primaryBtn} onPress={handleSubmit} disabled={submitting}>
            <Text style={styles.primaryBtnText}>{submitting ? 'Submitting…' : 'Send Rent Request'}</Text>
          </TouchableOpacity>
        </View>) : null}

        <View style={[styles.card, styles.col]}>
          <View style={styles.cardHeader}>
            <Text style={styles.cardTitle}>My Rent Requests</Text>
            <TouchableOpacity style={styles.refreshBtn} onPress={fetchStatus}>
              <Text style={styles.refreshBtnText}>↺ Refresh</Text>
            </TouchableOpacity>
          </View>

          {loading ? (
            <ActivityIndicator color="#7c3aed" style={{ marginTop: 24 }} />
          ) : requests.length === 0 ? (
            <Text style={styles.emptyText}>No rental requests submitted yet.</Text>
          ) : (
            requests.map((r) => (
              <View key={r.id} style={styles.reqItem}>
                <View style={styles.reqTop}>
                  <Text style={styles.reqTitle}>#{r.id} · {r.plan_name} ({r.requested_days}d)</Text>
                  <View style={[
                    styles.reqBadge,
                    r.status === 'approved' ? styles.pillActive :
                    r.status === 'rejected' ? styles.pillExpired : styles.pillPending,
                  ]}>
                    <Text style={[
                      styles.reqBadgeText,
                      r.status === 'approved' ? styles.textActive :
                      r.status === 'rejected' ? styles.textExpired : styles.textPending,
                    ]}>
                      {r.status.toUpperCase()}
                    </Text>
                  </View>
                </View>
                <Text style={styles.reqMeta}>
                  Amount: ₹{r.offered_amount} · Requested {new Date(r.created_at).toLocaleDateString()}
                </Text>
                {r.note ? <Text style={styles.reqNote}>Your note: {r.note}</Text> : null}
                {r.admin_note ? <Text style={styles.reqAdminNote}>Admin reply: {r.admin_note}</Text> : null}
              </View>
            ))
          )}
        </View>
      </View>

      <ChangePassword />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: '#F3F2FF' },
  container: { padding: 18, paddingBottom: 40 },
  toast: { padding: 12, borderRadius: 12, marginBottom: 14, alignItems: 'center' },
  toastText: { color: '#fff', fontWeight: '700', fontSize: 13 },

  card: {
    backgroundColor: '#fff',
    borderRadius: 18,
    padding: 18,
    marginBottom: 16,
    borderWidth: 1,
    borderColor: '#EDE9FE',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.07,
    shadowRadius: 14,
  },
  cardHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 },
  cardTitle: { fontSize: 11, fontWeight: '800', color: '#7c3aed', textTransform: 'uppercase', letterSpacing: 1 },
  usernameTitle: { fontSize: 20, fontWeight: '800', color: '#1e1b4b', marginTop: 2 },
  statusPill: { paddingHorizontal: 12, paddingVertical: 5, borderRadius: 20, borderWidth: 1 },
  pillActive: { backgroundColor: '#f0fdf4', borderColor: '#86efac' },
  pillExpired: { backgroundColor: '#fdf2f8', borderColor: '#fbcfe8' },
  pillPending: { backgroundColor: '#fffbeb', borderColor: '#fde68a' },
  pillStandard: { backgroundColor: '#EDE9FE', borderColor: '#c4b5fd' },
  statusPillText: { fontSize: 11, fontWeight: '800' },
  textActive: { color: '#16a34a' },
  textExpired: { color: '#ec4899' },
  textPending: { color: '#b45309' },
  textStandard: { color: '#6d28d9' },

  warningBanner: {
    backgroundColor: '#fffbeb',
    borderWidth: 1,
    borderColor: '#fcd34d',
    borderRadius: 10,
    padding: 10,
    marginBottom: 12,
  },
  warningBannerText: { color: '#92400e', fontSize: 13, fontWeight: '700' },

  statsGrid: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  statBox: {
    flex: 1,
    minWidth: 140,
    backgroundColor: '#F8F7FF',
    borderRadius: 12,
    padding: 12,
    borderWidth: 1,
    borderColor: '#EDE9FE',
  },
  statLabel: { fontSize: 11, color: '#8b7bb8', fontWeight: '700', textTransform: 'uppercase' },
  statValue: { fontSize: 15, color: '#1e1b4b', fontWeight: '800', marginTop: 4 },
  standardDesc: { fontSize: 13, color: '#6b5f8d', lineHeight: 20 },

  quotaWrap: { marginTop: 14, gap: 10 },
  quotaItem: {},
  quotaRow: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 4 },
  quotaLabel: { fontSize: 12, fontWeight: '700', color: '#6d28d9' },
  quotaNum: { fontSize: 12, fontWeight: '700', color: '#1e1b4b' },
  progressTrack: { height: 8, borderRadius: 4, backgroundColor: '#EDE9FE', overflow: 'hidden' },
  progressFill: { height: 8, borderRadius: 4 },

  twoCol: { flexDirection: 'row', flexWrap: 'wrap', gap: 16 },
  col: { flex: 1, minWidth: 300 },

  helperText: { fontSize: 13, color: '#6b5f8d', marginTop: 4, marginBottom: 10 },
  label: { fontSize: 11, fontWeight: '700', color: '#6d28d9', marginTop: 10, marginBottom: 5, textTransform: 'uppercase' },
  input: {
    borderWidth: 1.5,
    borderColor: '#EDE9FE',
    borderRadius: 10,
    padding: 10,
    fontSize: 14,
    color: '#1e1b4b',
    backgroundColor: '#F8F7FF',
  },
  presetRow: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  presetChip: {
    paddingHorizontal: 14,
    paddingVertical: 7,
    borderRadius: 20,
    backgroundColor: '#F8F7FF',
    borderWidth: 1.5,
    borderColor: '#EDE9FE',
  },
  presetChipActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  presetChipText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  presetChipTextActive: { color: '#fff' },
  formRow: { flexDirection: 'row', gap: 10 },
  formHalf: { flex: 1 },

  primaryBtn: {
    marginTop: 16,
    backgroundColor: '#7c3aed',
    borderRadius: 12,
    paddingVertical: 14,
    alignItems: 'center',
    shadowColor: '#7c3aed',
    shadowOffset: { width: 0, height: 4 },
    shadowOpacity: 0.25,
    shadowRadius: 8,
  },
  primaryBtnText: { color: '#fff', fontSize: 14, fontWeight: '800' },

  refreshBtn: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 20,
    backgroundColor: '#F3F2FF',
    borderWidth: 1,
    borderColor: '#EDE9FE',
  },
  refreshBtnText: { fontSize: 12, fontWeight: '700', color: '#7c3aed' },
  emptyText: { fontSize: 13, color: '#a78bfa', textAlign: 'center', marginTop: 24, fontStyle: 'italic' },

  reqItem: {
    padding: 12,
    borderRadius: 12,
    backgroundColor: '#F8F7FF',
    borderWidth: 1,
    borderColor: '#EDE9FE',
    marginBottom: 10,
  },
  reqTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  reqTitle: { fontSize: 14, fontWeight: '700', color: '#1e1b4b', flex: 1 },
  reqBadge: { paddingHorizontal: 10, paddingVertical: 3, borderRadius: 20, borderWidth: 1 },
  reqBadgeText: { fontSize: 10, fontWeight: '800' },
  reqMeta: { fontSize: 12, color: '#6b5f8d', marginTop: 4 },
  reqNote: { fontSize: 12, color: '#1e1b4b', marginTop: 6 },
  reqAdminNote: { fontSize: 12, color: '#6d28d9', marginTop: 4, fontWeight: '600' },
});

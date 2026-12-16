import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TouchableOpacity, TextInput, ActivityIndicator, Platform } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { Pill, ShowToast, errorText, istTime, ui } from './adminUi';
import { Installment, PaymentConfig, TestModeBadge, installmentLabel, istDate, rupee } from './RentPayments';

// Every installment of every rented ID: what came in, what is due, what is late. The admin marks cash / free payments here.

const FILTERS = [
  { key: 'overdue', label: 'Overdue' },
  { key: 'due', label: 'Due' },
  { key: 'paid', label: 'Paid' },
  { key: 'cancelled', label: 'Cancelled' },
  { key: 'all', label: 'All' },
];

export default function AdminPayments({ token, showToast, onChanged }: { token: string | null; showToast: ShowToast; onChanged: () => void }) {
  const headers = { headers: { Authorization: `Bearer ${token}` } };
  const [filter, setFilter] = useState('due');
  const [rows, setRows] = useState<Installment[]>([]);
  const [totals, setTotals] = useState<any>(null);
  const [config, setConfig] = useState<PaymentConfig | null>(null);
  const [days, setDays] = useState<{ grace: number; notice: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [marking, setMarking] = useState<number | null>(null);   // the installment whose "mark paid" note is open
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await axios.get(`${BACKEND_URL}/api/admin/payments?status=${filter}`, headers);
      setRows(r.data.installments);
      setTotals(r.data.totals);
      setConfig(r.data.payments);
      setDays({ grace: r.data.grace_days, notice: r.data.notice_days });
    } catch (err) {
      showToast(errorText(err, 'Could not load the payments'), 'error');
    } finally { setLoading(false); }
  }, [token, filter]);

  useEffect(() => { load(); }, [load]);

  const markPaid = async (i: Installment) => {
    try {
      await axios.post(`${BACKEND_URL}/api/admin/installments/${i.id}/mark-paid`, { note: note.trim() || null }, headers);
      showToast(`${installmentLabel(i)} of @${i.username} marked paid`, 'success');
      setMarking(null); setNote('');
      await load(); onChanged();
    } catch (err) { showToast(errorText(err, 'Could not mark it paid'), 'error'); }
  };

  const markUnpaid = async (i: Installment) => {
    if (Platform.OS === 'web' && typeof window !== 'undefined' && !window.confirm(`Mark ${installmentLabel(i)} of @${i.username} unpaid again?`)) return;
    try {
      await axios.post(`${BACKEND_URL}/api/admin/installments/${i.id}/mark-unpaid`, {}, headers);
      showToast('Marked unpaid', 'info');
      await load(); onChanged();
    } catch (err) { showToast(errorText(err, 'Could not change it'), 'error'); }
  };

  return (
    <View>
      <View style={ui.card}>
        <Text style={ui.heading}>Online payment</Text>
        <TestModeBadge config={config} />
        <Text style={ui.small}>
          {config?.enabled
            ? `Razorpay is set up (${config.test_mode ? 'test keys' : 'live keys'}). Users pay on their My Access page.`
            : 'Razorpay is not set up on this server (RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET in backend/.env). Users cannot pay online; mark payments here.'}
          {days ? ` Notice ${days.notice} day(s) before a due date; a late installment pauses the ID after ${days.grace} grace day(s). The first installment must be paid before the ID starts.` : ''}
        </Text>
        {totals ? (
          <View style={[ui.row, { marginTop: 10 }]}>
            <View style={ui.stat}><Text style={ui.small}>Collected</Text><Text style={[ui.statValue, { color: '#16a34a' }]}>{rupee(totals.paid.amount)}</Text><Text style={ui.small}>{`${totals.paid.count} payment(s)`}</Text></View>
            <View style={ui.stat}><Text style={ui.small}>Still due</Text><Text style={ui.statValue}>{rupee(totals.due.amount)}</Text><Text style={ui.small}>{`${totals.due.count} installment(s)`}</Text></View>
            <View style={ui.stat}><Text style={ui.small}>Overdue</Text><Text style={[ui.statValue, totals.overdue.count ? { color: '#be185d' } : null]}>{totals.overdue.count}</Text><Text style={ui.small}>past the due date</Text></View>
          </View>
        ) : null}
      </View>

      <View style={[ui.row, { marginBottom: 10 }]}>
        {FILTERS.map((f) => <Pill key={f.key} label={f.label} active={filter === f.key} onPress={() => setFilter(f.key)} />)}
        <TouchableOpacity style={ui.btn} onPress={load}><Text style={ui.btnText}>↺ Refresh</Text></TouchableOpacity>
      </View>

      {loading ? <ActivityIndicator color="#7c3aed" style={{ marginTop: 20 }} />
        : rows.length === 0 ? <View style={ui.card}><Text style={ui.small}>Nothing here.</Text></View>
        : rows.map((i) => (
          <View key={i.id} style={ui.card}>
            <View style={[ui.row, { alignItems: 'center' }]}>
              <Text style={ui.title}>{`@${i.username || `user_${i.user_id}`}`}</Text>
              <Text style={ui.text}>{`${installmentLabel(i)} · ${rupee(i.amount)}`}</Text>
              <Text style={[ui.small, i.status === 'paid' ? { color: '#16a34a', fontWeight: '800' } : i.overdue ? ui.failed : null]}>
                {i.status === 'due' && i.overdue ? 'OVERDUE' : i.status.toUpperCase()}
              </Text>
            </View>
            <Text style={ui.small}>
              {`Rental #${i.plan_no}${i.plan_name ? ` · ${i.plan_name}` : ''} · due ${istDate(i.due_at)}`}
              {i.status === 'due' && i.seq > 1 ? ` · pauses the ID on ${istDate(i.block_at)} if unpaid` : ''}
            </Text>
            {i.status === 'paid' ? (
              <Text style={ui.small}>
                {`Paid ${istTime(i.paid_at)} · ${i.paid_via === 'razorpay' ? `online, ${i.payment_id || ''}` : `marked by @${i.marked_by}`}`}
              </Text>
            ) : null}
            {i.note ? <Text style={ui.small}>{`Note: ${i.note}`}</Text> : null}
            <View style={[ui.row, { marginTop: 8 }]}>
              {i.status === 'due' && marking !== i.id ? (
                <TouchableOpacity style={[ui.btn, ui.amber]} onPress={() => { setMarking(i.id); setNote(''); }}>
                  <Text style={[ui.btnText, ui.amberText]}>Mark paid (cash / free)…</Text>
                </TouchableOpacity>
              ) : null}
              {i.status === 'paid' && i.paid_via === 'admin' ? (
                <TouchableOpacity style={ui.btn} onPress={() => markUnpaid(i)}><Text style={ui.btnText}>Mark unpaid</Text></TouchableOpacity>
              ) : null}
            </View>
            {marking === i.id ? (
              <View style={{ marginTop: 6 }}>
                <TextInput style={ui.input} value={note} onChangeText={setNote} placeholder="Note, e.g. cash received on 16 Dec (optional)" placeholderTextColor="#a78bfa" />
                <View style={[ui.row, { marginTop: 6 }]}>
                  <TouchableOpacity style={[ui.btn, ui.primary]} onPress={() => markPaid(i)}><Text style={[ui.btnText, ui.primaryText]}>Mark paid</Text></TouchableOpacity>
                  <TouchableOpacity style={ui.btn} onPress={() => setMarking(null)}><Text style={ui.btnText}>Cancel</Text></TouchableOpacity>
                </View>
              </View>
            ) : null}
          </View>
        ))}
    </View>
  );
}

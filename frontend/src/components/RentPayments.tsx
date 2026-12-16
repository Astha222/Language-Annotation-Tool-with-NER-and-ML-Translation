import React, { useCallback, useEffect, useState } from 'react';
import { View, Text, TouchableOpacity, StyleSheet, ActivityIndicator } from 'react-native';
import axios from 'axios';
import { BACKEND_URL } from '../config';
import { checkoutAvailable, openCheckout, printReceipt } from '../utils/razorpay';

// The user's side of rented-ID payments: what is due, the Pay button (Razorpay), every installment and its receipt.

export interface Installment {
  id: number;
  user_id: number;
  username?: string;
  plan_no: number;
  plan_name: string | null;
  seq: number;
  count: number;
  amount: number;
  due_at: string;
  block_at: string;
  status: 'due' | 'paid' | 'cancelled';
  overdue: boolean;
  paid_at: string | null;
  paid_via: 'razorpay' | 'admin' | null;
  payment_id: string | null;
  marked_by: string | null;
  note: string | null;
}

export interface PaymentConfig { enabled: boolean; key_id: string | null; test_mode: boolean; currency: string }

export const istDate = (v: string | null | undefined) =>
  v ? new Date(v).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' }) : '—';

export const installmentLabel = (i: { seq: number; count: number }) => (i.count === 1 ? 'Full rent' : `Installment ${i.seq} of ${i.count}`);

export const rupee = (n: number) => `₹${Number.isInteger(n) ? n : n.toFixed(2)}`;

export function TestModeBadge({ config }: { config: PaymentConfig | null }) {
  if (!config?.enabled || !config.test_mode) return null;
  return (
    <View style={s.testBadge}>
      <Text style={s.testBadgeText}>TEST MODE: payments here are pretend payments, no real money moves</Text>
    </View>
  );
}

export default function RentPayments({ token, username, onPaid, showToast }: {
  token: string | null; username: string; onPaid: () => Promise<void> | void;
  showToast: (msg: string, type?: 'success' | 'error' | 'info') => void;
}) {
  const headers = { headers: { Authorization: `Bearer ${token}` } };
  const [rows, setRows] = useState<Installment[]>([]);
  const [config, setConfig] = useState<PaymentConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [paying, setPaying] = useState<number | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await axios.get(`${BACKEND_URL}/api/rental/payments`, headers);
      setRows(r.data.installments || []);
      setConfig(r.data.payments);
    } catch {
      showToast('Could not load your payments', 'error');
    } finally { setLoading(false); }
  }, [token]);

  useEffect(() => { load(); }, [load]);

  const pay = async (inst: Installment) => {
    setPaying(inst.id);
    try {
      const order = (await axios.post(`${BACKEND_URL}/api/rental/installments/${inst.id}/pay`, {}, headers)).data;
      const proof = await openCheckout(order);
      if (!proof) { showToast('Payment window closed. Nothing was paid.', 'info'); return; }
      await axios.post(`${BACKEND_URL}/api/rental/payments/verify`, proof, headers);
      showToast(`${installmentLabel(inst)} paid. Thank you!`, 'success');
      await load();
      await onPaid();
    } catch (err: any) {
      showToast(err?.response?.data?.detail || err?.message || 'The payment did not go through', 'error');
      await load();                // a webhook may have recorded it meanwhile
    } finally { setPaying(null); }
  };

  if (loading) return <View style={s.card}><ActivityIndicator color="#7c3aed" /></View>;
  if (!rows.length) return null;            // not a paid rental (free, or from before online payment)

  const due = rows.filter((r) => r.status === 'due').sort((a, b) => a.due_at.localeCompare(b.due_at));
  const next = due[0];
  const paidTotal = rows.filter((r) => r.status === 'paid').reduce((t, r) => t + r.amount, 0);
  const plans = Array.from(new Set(rows.map((r) => r.plan_no))).sort((a, b) => b - a);
  const canPayOnline = !!config?.enabled && checkoutAvailable();

  return (
    <View style={s.card}>
      <View style={s.head}>
        <Text style={s.title}>Payments</Text>
        <TouchableOpacity style={s.refresh} onPress={load}><Text style={s.refreshText}>↺ Refresh</Text></TouchableOpacity>
      </View>
      <TestModeBadge config={config} />

      {next ? (
        <View style={[s.nextBox, (next.overdue || new Date(next.block_at) <= new Date()) && s.nextBoxLate]}>
          <View style={{ flex: 1, minWidth: 200 }}>
            <Text style={s.nextTitle}>{`Next payment: ${installmentLabel(next)} · ${rupee(next.amount)}`}</Text>
            <Text style={s.nextSub}>
              {new Date(next.block_at) <= new Date()
                ? (next.seq === 1 ? 'Your rented ID starts as soon as this is paid.' : 'Your rented ID is paused until this is paid.')
                : next.overdue ? `Was due on ${istDate(next.due_at)}. Pay by ${istDate(next.block_at)} so your ID is not paused.`
                : `Due on ${istDate(next.due_at)}. You can pay it now.`}
            </Text>
          </View>
          {canPayOnline ? (
            <TouchableOpacity style={s.payBtn} disabled={paying !== null} onPress={() => pay(next)}>
              <Text style={s.payBtnText}>{paying === next.id ? 'Opening…' : `Pay ${rupee(next.amount)}`}</Text>
            </TouchableOpacity>
          ) : null}
        </View>
      ) : (
        <Text style={s.allPaid}>✓ Everything is paid.</Text>
      )}
      {next && !config?.enabled ? (
        <Text style={s.hint}>Online payment is not set up on this server yet. Pay the administrator directly; they will mark it paid and your ID opens.</Text>
      ) : next && !checkoutAvailable() ? (
        <Text style={s.hint}>Online payment works in the web app. Open the tool in a browser to pay.</Text>
      ) : null}
      <Text style={s.hint}>{`Paid so far: ${rupee(paidTotal)}. Payments go through Razorpay (UPI, card, net banking); this app never sees your card or UPI details.`}</Text>

      {plans.map((p) => {
        const items = rows.filter((r) => r.plan_no === p).sort((a, b) => a.seq - b.seq);
        return (
          <View key={p} style={{ marginTop: 12 }}>
            <Text style={s.planTitle}>{`Rental #${p}${items[0]?.plan_name ? ` · ${items[0].plan_name}` : ''}`}</Text>
            {items.map((i) => (
              <View key={i.id} style={[s.row, i.status === 'cancelled' && { opacity: 0.55 }]}>
                <View style={{ flex: 1, minWidth: 180 }}>
                  <Text style={s.rowMain}>{`${installmentLabel(i)} · ${rupee(i.amount)}`}</Text>
                  <Text style={s.rowSub}>
                    {i.status === 'paid'
                      ? `Paid ${istDate(i.paid_at)} · ${i.paid_via === 'razorpay' ? `online${i.payment_id ? ` (${i.payment_id})` : ''}` : 'marked paid by the administrator'}`
                      : i.status === 'cancelled' ? (i.note || 'Cancelled')
                      : i.seq === 1 && new Date(i.due_at) <= new Date() ? 'Due now: the rented ID starts when it is paid'
                      : `Due ${istDate(i.due_at)}${i.overdue ? ' · overdue' : ''}`}
                  </Text>
                </View>
                <View style={[s.pill, i.status === 'paid' ? s.pillPaid : i.status === 'cancelled' ? s.pillOff : i.overdue ? s.pillLate : s.pillDue]}>
                  <Text style={[s.pillText, i.status === 'paid' ? s.paidText : i.status === 'cancelled' ? s.offText : i.overdue ? s.lateText : s.dueText]}>
                    {i.status === 'due' && i.overdue ? 'OVERDUE' : i.status === 'due' && i.seq === 1 && new Date(i.due_at) <= new Date() ? 'DUE NOW' : i.status.toUpperCase()}
                  </Text>
                </View>
                {i.status === 'paid' && checkoutAvailable() ? (
                  <TouchableOpacity style={s.smallBtn} onPress={() => printReceipt({
                    username, plan: i.plan_name || 'Rented ID', label: installmentLabel(i), amount: i.amount,
                    paidAt: i.paid_at ? new Date(i.paid_at).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) + ' IST' : '—',
                    via: i.paid_via === 'razorpay' ? 'Online (Razorpay)' : 'Marked paid by the administrator',
                    paymentId: i.payment_id, receiptNo: i.id,
                  })}>
                    <Text style={s.smallBtnText}>Receipt</Text>
                  </TouchableOpacity>
                ) : null}
                {i.status === 'due' && canPayOnline && i.id !== next?.id ? (
                  <TouchableOpacity style={s.smallBtn} disabled={paying !== null} onPress={() => pay(i)}>
                    <Text style={s.smallBtnText}>{paying === i.id ? '…' : 'Pay early'}</Text>
                  </TouchableOpacity>
                ) : null}
              </View>
            ))}
          </View>
        );
      })}
    </View>
  );
}

const s = StyleSheet.create({
  card: { backgroundColor: '#fff', borderRadius: 18, padding: 18, marginBottom: 16, borderWidth: 1, borderColor: '#EDE9FE' },
  head: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 },
  title: { fontSize: 11, fontWeight: '800', color: '#7c3aed', textTransform: 'uppercase', letterSpacing: 1 },
  refresh: { paddingHorizontal: 12, paddingVertical: 6, borderRadius: 20, backgroundColor: '#F3F2FF', borderWidth: 1, borderColor: '#EDE9FE' },
  refreshText: { fontSize: 12, fontWeight: '700', color: '#7c3aed' },
  testBadge: { backgroundColor: '#fef3c7', borderWidth: 1, borderColor: '#f59e0b', borderRadius: 8, padding: 8, marginBottom: 10 },
  testBadgeText: { color: '#92400e', fontSize: 12, fontWeight: '800' },
  nextBox: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 10, padding: 12, borderRadius: 12, backgroundColor: '#F5F3FF', borderWidth: 1, borderColor: '#c4b5fd' },
  nextBoxLate: { backgroundColor: '#fdf2f8', borderColor: '#f9a8d4' },
  nextTitle: { fontSize: 15, fontWeight: '800', color: '#1e1b4b' },
  nextSub: { fontSize: 13, color: '#6b5f8d', marginTop: 3 },
  payBtn: { backgroundColor: '#7c3aed', borderRadius: 10, paddingHorizontal: 18, paddingVertical: 11 },
  payBtnText: { color: '#fff', fontWeight: '800', fontSize: 14 },
  allPaid: { fontSize: 14, fontWeight: '700', color: '#16a34a' },
  hint: { fontSize: 12, color: '#6b5f8d', marginTop: 8, lineHeight: 17 },
  planTitle: { fontSize: 12, fontWeight: '800', color: '#6d28d9', marginBottom: 4 },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 8, paddingVertical: 8, borderTopWidth: 1, borderTopColor: '#EDE9FE' },
  rowMain: { fontSize: 13, fontWeight: '700', color: '#1e1b4b' },
  rowSub: { fontSize: 12, color: '#6b5f8d', marginTop: 2 },
  pill: { paddingHorizontal: 10, paddingVertical: 3, borderRadius: 20, borderWidth: 1 },
  pillText: { fontSize: 10, fontWeight: '800' },
  pillPaid: { backgroundColor: '#f0fdf4', borderColor: '#86efac' },
  paidText: { color: '#16a34a' },
  pillDue: { backgroundColor: '#fffbeb', borderColor: '#fde68a' },
  dueText: { color: '#b45309' },
  pillLate: { backgroundColor: '#fdf2f8', borderColor: '#fbcfe8' },
  lateText: { color: '#be185d' },
  pillOff: { backgroundColor: '#f3f4f6', borderColor: '#e5e7eb' },
  offText: { color: '#6b7280' },
  smallBtn: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 8, backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE' },
  smallBtnText: { fontSize: 12, fontWeight: '700', color: '#6d28d9' },
});

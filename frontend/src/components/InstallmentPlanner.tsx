import React from 'react';
import { View, Text, TouchableOpacity, TextInput, StyleSheet } from 'react-native';

// The admin's choice of how a rented ID is paid: in one payment or in installments, and whether it was paid already (cash, free).
// Installment 1 is due when the rental starts; the others are spread evenly over the days. The server makes the same plan.

export interface PlanState {
  count: number;
  amounts: string[] | null;     // null = equal parts of the total
  paid: boolean;                // paid already: nothing to pay online, the ID starts at once
}

export const newPlan = (): PlanState => ({ count: 1, amounts: null, paid: false });

const COUNTS = [1, 2, 3, 4, 6, 12];

/** Equal parts in rupees, as the server splits them: the paise that do not divide go to the first installment. */
export function equalParts(total: number, count: number): number[] {
  const paise = Math.round((total || 0) * 100);
  const base = Math.floor(paise / count);
  const rest = paise - base * count;
  return Array.from({ length: count }, (_, k) => (k === 0 ? base + rest : base) / 100);
}

/** The fields the server expects in the rent / approve / create forms. */
export function planPayload(total: string, plan: PlanState) {
  const custom = plan.count > 1 && plan.amounts ? plan.amounts.map((a) => parseFloat(a) || 0) : null;
  return {
    rent_amount: custom ? custom.reduce((t, a) => t + a, 0) : parseFloat(total) || 0,
    rent_paid: plan.paid,
    installments: plan.count,
    ...(custom ? { installment_amounts: custom } : {}),
  };
}

export default function InstallmentPlanner({ total, onTotal, days, plan, onPlan }: {
  total: string; onTotal: (v: string) => void; days: string; plan: PlanState; onPlan: (p: PlanState) => void;
}) {
  const d = parseInt(days, 10) || 0;
  const parts = plan.amounts ?? equalParts(parseFloat(total) || 0, plan.count).map((n) => String(n));
  const sum = parts.reduce((t, a) => t + (parseFloat(a) || 0), 0);
  const free = (parseFloat(total) || 0) === 0 && !plan.amounts;

  const setAmount = (k: number, v: string) => {
    const next = [...parts];
    next[k] = v;
    onPlan({ ...plan, amounts: next });
    onTotal(String(Math.round(next.reduce((t, a) => t + (parseFloat(a) || 0), 0) * 100) / 100));
  };

  return (
    <View style={s.box}>
      <Text style={s.label}>How is it paid?</Text>
      <View style={s.row}>
        {COUNTS.map((c) => (
          <TouchableOpacity key={c} disabled={c > Math.max(1, d)} style={[s.chip, plan.count === c && s.chipOn, c > Math.max(1, d) && { opacity: 0.35 }]}
            onPress={() => onPlan({ ...plan, count: c, amounts: null })}>
            <Text style={[s.chipText, plan.count === c && s.chipTextOn]}>{c === 1 ? 'One payment' : `${c} installments`}</Text>
          </TouchableOpacity>
        ))}
      </View>

      {plan.count > 1 && !free ? (
        <View style={{ marginTop: 8 }}>
          {parts.map((a, k) => (
            <View key={k} style={s.partRow}>
              <Text style={s.partLabel}>{`${k + 1}. ${k === 0 ? 'at the start' : `on day ${Math.round((d * k) / plan.count)}`}`}</Text>
              <Text style={s.rupee}>₹</Text>
              <TextInput style={s.partInput} value={a} onChangeText={(v) => setAmount(k, v)} keyboardType="numeric" />
            </View>
          ))}
          <View style={[s.row, { alignItems: 'center', marginTop: 4 }]}>
            <Text style={s.hint}>{`Total ₹${Math.round(sum * 100) / 100}`}</Text>
            {plan.amounts ? (
              <TouchableOpacity onPress={() => onPlan({ ...plan, amounts: null })}>
                <Text style={s.link}>Equal parts again</Text>
              </TouchableOpacity>
            ) : null}
          </View>
        </View>
      ) : null}

      <TouchableOpacity style={[s.paid, plan.paid ? s.paidOn : s.paidOff]} onPress={() => onPlan({ ...plan, paid: !plan.paid })}>
        <Text style={plan.paid ? s.paidOnText : s.paidOffText}>
          {plan.paid ? '✓ Paid already (cash / free): no online payment, the ID starts now'
            : 'The user pays online: the ID starts after the first payment'}
        </Text>
      </TouchableOpacity>
      <Text style={s.hint}>
        {free ? 'Amount ₹0: a free rental, nothing to pay.'
          : plan.count > 1 ? 'Each installment is due on its day. The user gets a notice before it; a late installment pauses the ID after the grace days.'
          : 'The full rent is paid once, at the start.'}
      </Text>
    </View>
  );
}

const s = StyleSheet.create({
  box: { marginTop: 10, padding: 10, borderRadius: 12, backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE' },
  label: { fontSize: 11, fontWeight: '700', color: '#6d28d9', marginBottom: 6, textTransform: 'uppercase' },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  chip: { paddingHorizontal: 10, paddingVertical: 6, borderRadius: 16, backgroundColor: '#fff', borderWidth: 1, borderColor: '#EDE9FE' },
  chipOn: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  chipText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  chipTextOn: { color: '#fff' },
  partRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 4 },
  partLabel: { flex: 1, fontSize: 12, color: '#1e1b4b' },
  rupee: { fontSize: 13, color: '#6b5f8d' },
  partInput: { width: 110, backgroundColor: '#fff', borderWidth: 1, borderColor: '#EDE9FE', borderRadius: 8, paddingHorizontal: 8, paddingVertical: 5, fontSize: 13, color: '#1e1b4b' },
  hint: { fontSize: 11, color: '#6b5f8d', marginTop: 6, lineHeight: 16 },
  link: { fontSize: 12, fontWeight: '700', color: '#7c3aed', marginTop: 6 },
  paid: { marginTop: 10, padding: 10, borderRadius: 10, borderWidth: 1 },
  paidOn: { backgroundColor: '#f0fdf4', borderColor: '#86efac' },
  paidOff: { backgroundColor: '#fffbeb', borderColor: '#fcd34d' },
  paidOnText: { color: '#15803d', fontWeight: '700', fontSize: 12 },
  paidOffText: { color: '#b45309', fontWeight: '700', fontSize: 12 },
});

import React from 'react';
import { View, Text, TouchableOpacity, StyleSheet } from 'react-native';

// Small parts shared by the admin's user details and groups.

export type ShowToast = (msg: string, type?: 'success' | 'error' | 'info') => void;

export const errorText = (err: any, fallback: string): string => {
  const detail = err?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
};

/** A server time (UTC) shown in Indian time. */
export const istTime = (value: string | null | undefined): string =>
  value ? `${new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' })} IST` : '—';

/** Today's date in India, moved by some days, as YYYY-MM-DD. */
export const istDay = (offset = 0): string =>
  new Date(Date.now() + 5.5 * 3600 * 1000 + offset * 24 * 3600 * 1000).toISOString().slice(0, 10);

export function Pill({ label, active, onPress }: { label: string; active: boolean; onPress: () => void }) {
  return (
    <TouchableOpacity style={[ui.pill, active && ui.pillActive]} onPress={onPress}>
      <Text style={[ui.pillText, active && ui.pillTextActive]}>{label}</Text>
    </TouchableOpacity>
  );
}

export function Pager({ page, pages, total, onPage }: { page: number; pages: number; total: number; onPage: (p: number) => void }) {
  return (
    <View style={[ui.row, { marginTop: 10, alignItems: 'center' }]}>
      <TouchableOpacity style={[ui.btn, page <= 1 && ui.off]} disabled={page <= 1} onPress={() => onPage(page - 1)}>
        <Text style={ui.btnText}>‹ Previous</Text>
      </TouchableOpacity>
      <Text style={ui.small}>{`Page ${page} of ${pages} · ${total} in total`}</Text>
      <TouchableOpacity style={[ui.btn, page >= pages && ui.off]} disabled={page >= pages} onPress={() => onPage(page + 1)}>
        <Text style={ui.btnText}>Next ›</Text>
      </TouchableOpacity>
    </View>
  );
}

export const ui = StyleSheet.create({
  card: { backgroundColor: '#fff', borderRadius: 16, padding: 16, marginBottom: 12, borderWidth: 1, borderColor: '#EDE9FE' },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  title: { fontSize: 18, fontWeight: '800', color: '#1e1b4b' },
  heading: { fontSize: 13, fontWeight: '800', color: '#6d28d9', marginBottom: 6 },
  text: { fontSize: 13, color: '#1e1b4b', lineHeight: 19 },
  small: { fontSize: 12, color: '#6b5f8d', lineHeight: 17 },
  label: { fontSize: 11, fontWeight: '700', color: '#6d28d9', marginTop: 10, marginBottom: 4, textTransform: 'uppercase' },
  input: {
    backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE', borderRadius: 10,
    paddingHorizontal: 12, paddingVertical: 9, fontSize: 13, color: '#1e1b4b',
  },
  pill: { paddingHorizontal: 12, paddingVertical: 7, borderRadius: 18, backgroundColor: '#fff', borderWidth: 1, borderColor: '#EDE9FE' },
  pillActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  pillText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  pillTextActive: { color: '#fff' },
  btn: { paddingHorizontal: 12, paddingVertical: 8, borderRadius: 9, backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE' },
  btnText: { fontSize: 12, fontWeight: '700', color: '#6d28d9' },
  primary: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  primaryText: { color: '#fff' },
  amber: { backgroundColor: '#fffbeb', borderColor: '#fcd34d' },
  amberText: { color: '#b45309' },
  danger: { backgroundColor: '#dc2626', borderColor: '#dc2626' },
  dangerText: { color: '#fff' },
  off: { opacity: 0.4 },
  stat: { flexGrow: 1, flexBasis: 130, backgroundColor: '#F8F7FF', borderRadius: 12, padding: 12, borderWidth: 1, borderColor: '#EDE9FE' },
  statValue: { fontSize: 18, fontWeight: '800', color: '#1e1b4b', marginTop: 2 },
  line: { borderTopWidth: 1, borderTopColor: '#EDE9FE', paddingVertical: 9 },
  failed: { color: '#be185d', fontWeight: '700' },
});

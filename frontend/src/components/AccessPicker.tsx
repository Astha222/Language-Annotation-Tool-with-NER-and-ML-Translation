import React from 'react';
import { View, Text, TouchableOpacity, StyleSheet } from 'react-native';

// The policies come from the server (GET /api/admin/access-policies), so the page never has its own copy of the rules.
export interface AccessCatalog {
  policies: {
    key: string;
    label: string;
    accepts_extras: boolean;
    needs_analysis_limit: boolean;
    permissions: { key: string; label: string }[];
    allowed_extras: string[];
  }[];
  extras: { key: string; label: string }[];
}

interface Props {
  catalog: AccessCatalog | null;
  policy: string;                 // '' = nothing chosen
  extras: string[];
  onChange: (policy: string, extras: string[]) => void;
  allowNone?: boolean;            // offer "No access" (not useful for a rented ID)
  hint?: string;
}

export default function AccessPicker({ catalog, policy, extras, onChange, allowNone = false, hint }: Props) {
  if (!catalog) return <Text style={styles.hint}>Loading access policies…</Text>;
  const current = catalog.policies.find((p) => p.key === policy);
  const toggle = (key: string) =>
    onChange(policy, extras.includes(key) ? extras.filter((x) => x !== key) : [...extras, key]);

  return (
    <View>
      <Text style={styles.label}>Access policy</Text>
      <View style={styles.row}>
        {catalog.policies.filter((p) => allowNone || p.key !== 'none').map((p) => (
          // a different policy starts without extras, so nothing is carried over by accident
          <TouchableOpacity
            key={p.key}
            style={[styles.pill, policy === p.key && styles.pillActive]}
            onPress={() => { if (p.key !== policy) onChange(p.key, []); }}
          >
            <Text style={[styles.pillText, policy === p.key && styles.pillTextActive]}>{p.label}</Text>
          </TouchableOpacity>
        ))}
      </View>
      {current ? (
        <Text style={styles.hint}>
          {current.permissions.length ? `Allows: ${current.permissions.map((p) => p.label).join(', ')}` : 'Allows nothing.'}
          {current.needs_analysis_limit ? ' (A rented ID also needs an analysis limit.)' : ''}
        </Text>
      ) : (
        <Text style={styles.hint}>{hint || 'Choose a policy.'}</Text>
      )}
      {current?.accepts_extras ? (
        <>
          <Text style={styles.label}>Extra permissions (off unless you turn them on)</Text>
          <View style={styles.row}>
            {catalog.extras.filter((x) => current.allowed_extras.includes(x.key)).map((x) => {
              const on = extras.includes(x.key);
              return (
                <TouchableOpacity key={x.key} style={[styles.pill, on && styles.pillOn]} onPress={() => toggle(x.key)}>
                  <Text style={[styles.pillText, on && styles.pillOnText]}>{x.label}: {on ? 'ON' : 'OFF'}</Text>
                </TouchableOpacity>
              );
            })}
          </View>
          {extras.includes('files.download') && !extras.includes('shared.view') && !current.permissions.some((p) => p.key === 'shared.view') ? (
            <Text style={styles.hint}>Download needs "See files shared by the admin" as well.</Text>
          ) : null}
        </>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  label: { fontSize: 11, fontWeight: '700', color: '#6d28d9', marginTop: 10, marginBottom: 4, textTransform: 'uppercase' },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 4 },
  pill: {
    paddingHorizontal: 12, paddingVertical: 7, borderRadius: 9,
    backgroundColor: '#F8F7FF', borderWidth: 1, borderColor: '#EDE9FE',
  },
  pillActive: { backgroundColor: '#7c3aed', borderColor: '#7c3aed' },
  pillOn: { backgroundColor: '#f0fdf4', borderColor: '#86efac' },
  pillText: { fontSize: 12, fontWeight: '700', color: '#6b5f8d' },
  pillTextActive: { color: '#fff' },
  pillOnText: { color: '#15803d' },
  hint: { fontSize: 12, color: '#6b5f8d', marginTop: 6 },
});

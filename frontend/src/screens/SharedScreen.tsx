import React, { useCallback, useEffect, useRef, useState } from 'react';
import { View, Text, TouchableOpacity, ScrollView, ActivityIndicator, Platform } from 'react-native';
import axios from 'axios';
import { useAuth } from '../context/AuthContext';
import { BACKEND_URL } from '../config';
import { offeredLanguages, useLanguageTable } from '../utils/languages';
import { Pager, Pill, errorText, istTime, ui } from '../components/adminUi';
import { saveBlob } from '../components/AdminFiles';

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const size = (n: number) => (n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export default function SharedScreen() {
  const { token, can } = useAuth();
  const auth = { headers: { Authorization: `Bearer ${token}` } };
  const targets = offeredLanguages(useLanguageTable());

  const [files, setFiles] = useState<any[] | null>(null);
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [reading, setReading] = useState<any>(null);         // the open text page
  const [working, setWorking] = useState<any>(null);         // the file whose analysis window is open
  const [mode, setMode] = useState<'ner' | 'translate' | 'both'>('ner');
  const [target, setTarget] = useState('en');
  const [job, setJob] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const stop = useRef(false);
  useEffect(() => () => { stop.current = true; }, []);

  const say = (text: string, bad = false) => setMessage({ text, bad });

  const load = useCallback(async () => {
    try { setFiles((await axios.get(`${BACKEND_URL}/api/shared/files`, auth)).data.files); }
    catch (err) { say(errorText(err, 'Could not load the shared files'), true); }
  }, [token]);
  useEffect(() => { load(); }, [load]);

  const read = async (f: any, page = 1) => {
    try {
      const r = await axios.get(`${BACKEND_URL}/api/shared/files/${f.id}/text`, { ...auth, params: { page } });
      setReading({ ...r.data, file: f }); setWorking(null);
    } catch (err) { say(errorText(err, 'Could not open the file'), true); }
  };

  const download = async (f: any) => {
    try {
      const r = await axios.get(`${BACKEND_URL}/api/shared/files/${f.id}/download`, { ...auth, responseType: 'blob' });
      saveBlob(r.data, f.original_name);
    } catch (err) { say(errorText(err, 'Download failed'), true); }
  };

  const modes = [can('ner.run') ? 'ner' : '', can('translate.run') ? 'translate' : '', can('ner.run') && can('translate.run') ? 'both' : '']
    .filter(Boolean) as ('ner' | 'translate' | 'both')[];

  const openAnalyse = (f: any) => {
    setWorking(f); setReading(null); setResult(null); setJob(null);
    setMode(modes[0] || 'ner');
  };

  const analyse = async () => {
    setResult(null); setMessage(null);
    try {
      const start = await axios.post(`${BACKEND_URL}/api/shared/files/${working.id}/analyze`, { mode, target_lang: target, source_lang: 'auto' }, auth);
      setJob({ stage: 'Queued', progress: 0 });
      for (let failures = 0; !stop.current;) {
        await sleep(1500);
        let j: any;
        try { j = (await axios.get(`${BACKEND_URL}/api/jobs/${start.data.job_id}`, auth)).data; failures = 0; }
        catch (e: any) { if (e?.response?.status === 404 || ++failures >= 5) throw e; continue; }
        setJob(j);
        if (j.status === 'done') { setResult(j.result); setJob(null); return; }
        if (j.status !== 'queued' && j.status !== 'running') { setJob(null); say(j.error || `The analysis ${j.status === 'cancelled' ? 'was stopped' : 'failed'}.`, true); return; }
      }
    } catch (err) { setJob(null); say(errorText(err, 'The analysis could not start'), true); }
  };

  return (
    <ScrollView style={{ flex: 1, backgroundColor: '#F3F2FF' }} contentContainerStyle={{ padding: 16, paddingBottom: 40 }}>
      {message ? (
        <View style={[ui.card, { borderColor: message.bad ? '#fca5a5' : '#86efac' }]}>
          <Text style={[ui.text, message.bad && ui.failed]}>{message.text}</Text>
        </View>
      ) : null}

      {reading ? (
        <View style={ui.card}>
          <View style={[ui.row, { alignItems: 'center' }]}>
            <TouchableOpacity style={ui.btn} onPress={() => setReading(null)}><Text style={ui.btnText}>‹ Shared files</Text></TouchableOpacity>
            <Text style={ui.title}>{reading.file.title}</Text>
          </View>
          <Text style={[ui.small, { marginVertical: 8 }]}>The text read from the file. The administrator can see that you opened it.</Text>
          <Text style={ui.text} selectable>{reading.text}</Text>
          <Pager page={reading.page} pages={reading.pages} total={reading.chars} onPage={(p) => read(reading.file, p)} />
        </View>
      ) : working ? (
        <View style={ui.card}>
          <View style={[ui.row, { alignItems: 'center' }]}>
            <TouchableOpacity style={ui.btn} onPress={() => setWorking(null)}><Text style={ui.btnText}>‹ Shared files</Text></TouchableOpacity>
            <Text style={ui.title}>{`Analyse: ${working.title}`}</Text>
          </View>
          <Text style={[ui.small, { marginTop: 8 }]}>
            The result, including the file's text, is saved in your History and stays there. A rented ID counts it as usage (NER and translation 1 each).
          </Text>
          <Text style={ui.label}>What to do</Text>
          <View style={ui.row}>
            {modes.map((m) => <Pill key={m} label={m === 'ner' ? 'Find entities' : m === 'translate' ? 'Translate' : 'Both'} active={mode === m} onPress={() => setMode(m)} />)}
          </View>
          {mode !== 'ner' ? (
            <>
              <Text style={ui.label}>Translate into</Text>
              <View style={ui.row}>
                {targets.map((l) => <Pill key={l.code} label={l.name} active={target === l.code} onPress={() => setTarget(l.code)} />)}
              </View>
            </>
          ) : null}
          <TouchableOpacity style={[ui.btn, ui.primary, { alignSelf: 'flex-start', marginTop: 12 }, !!job && ui.off]} disabled={!!job} onPress={analyse}>
            <Text style={[ui.btnText, ui.primaryText]}>{job ? `${job.stage || 'Working'} ${Math.round((job.progress || 0) * 100)}%` : 'Start'}</Text>
          </TouchableOpacity>
          {job ? <ActivityIndicator color="#7c3aed" style={{ marginTop: 10 }} /> : null}
          {result ? (
            <View style={[ui.stat, { marginTop: 12 }]}>
              <Text style={ui.heading}>Done. Saved in your History.</Text>
              {result.entity_total ? <Text style={ui.text}>{`${result.entity_total} entities, for example: ${result.entities.slice(0, 15).map((e: any) => e.word).join(', ')}`}</Text> : null}
              {result.translated_preview ? <Text style={ui.text} numberOfLines={8}>{result.translated_preview}</Text> : null}
            </View>
          ) : null}
        </View>
      ) : (
        <>
          <Text style={[ui.small, { marginBottom: 10 }]}>Files the administrator shared with you. You see only what you are allowed to do with each one.</Text>
          {!files ? <ActivityIndicator color="#7c3aed" /> : files.length === 0 ? (
            <View style={ui.card}><Text style={ui.small}>Nothing has been shared with you.</Text></View>
          ) : files.map((f) => (
            <View key={f.id} style={ui.card}>
              <Text style={ui.title}>{f.title}</Text>
              {f.description ? <Text style={ui.text}>{f.description}</Text> : null}
              <Text style={ui.small}>
                {`${f.original_name} · ${size(f.size_bytes)} · shared ${istTime(f.shared_at)}` + (f.expires_at ? ` · until ${istTime(f.expires_at)}` : '')}
              </Text>
              <View style={[ui.row, { marginTop: 8 }]}>
                {f.has_text ? <TouchableOpacity style={ui.btn} onPress={() => read(f)}><Text style={ui.btnText}>View</Text></TouchableOpacity> : null}
                {f.can_analyze && modes.length ? <TouchableOpacity style={ui.btn} onPress={() => openAnalyse(f)}><Text style={ui.btnText}>Analyse</Text></TouchableOpacity> : null}
                {f.can_download && Platform.OS === 'web' ? <TouchableOpacity style={ui.btn} onPress={() => download(f)}><Text style={ui.btnText}>Download</Text></TouchableOpacity> : null}
                {!f.has_text && !f.can_download ? <Text style={ui.small}>No text could be read from this file, and downloading is not allowed.</Text> : null}
              </View>
            </View>
          ))}
        </>
      )}
    </ScrollView>
  );
}

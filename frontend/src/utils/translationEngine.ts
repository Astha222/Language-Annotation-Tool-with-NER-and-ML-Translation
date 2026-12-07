// The translation engine picker on the Annotate page. The server lists the engines this account may choose
// (GET /api/translation-engines: only engines that are set up; Gemini / Claude only when the admin allows it, see LLM_ASSIST).
// The chosen engine is tried first and the others stay as fallback, so "Translated with" always names what really ran.
// The choice is remembered on this device.
import { useEffect, useState } from 'react';
import axios from 'axios';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { BACKEND_URL } from '../config';

export const AUTO = 'auto';
const STORAGE_KEY = 'translationEngine';

export interface EngineOption { name: string; label: string; notice: string | null }

// Short names for the chips; the server's full label is the fallback for an engine added later.
const SHORT: Record<string, string> = {
  azure: 'Azure Translator',
  local: 'Offline model (own server)',
  gemini: 'Google Gemini',
  claude: 'Anthropic Claude',
  google: 'Google Translate',
  mymemory: 'MyMemory',
};

export const shortLabel = (o: EngineOption) => SHORT[o.name] || o.label;

/** The engine to send: the stored choice if this account may still use it, otherwise Automatic. */
export function validChoice(choice: string | null | undefined, options: EngineOption[]): string {
  return choice && options.some((o) => o.name === choice) ? choice : AUTO;
}

/** One line under the chips: what Automatic tries, or where the text goes for the chosen engine. */
export function engineHint(choice: string, options: EngineOption[], automatic: string[]): string {
  if (choice === AUTO) return automatic.length ? `Automatic tries: ${automatic.join(', then ')}.` : '';
  const o = options.find((x) => x.name === choice);
  if (!o) return '';
  const fallback = 'If it is busy or cannot translate the text, the next engine is used and the result says so.';
  return o.notice ? `${o.notice} ${fallback}` : fallback;
}

export interface TranslationEngines {
  options: EngineOption[];          // empty: the picker stays hidden (nothing to choose)
  automatic: string[];
  choice: string;
  setChoice: (name: string) => void;
}

export function useTranslationEngines(token: string | null | undefined): TranslationEngines {
  const [options, setOptions] = useState<EngineOption[]>([]);
  const [automatic, setAutomatic] = useState<string[]>([]);
  const [stored, setStored] = useState<string>(AUTO);

  useEffect(() => {
    AsyncStorage.getItem(STORAGE_KEY).then((v) => { if (v) setStored(v); }).catch(() => {});
  }, []);

  useEffect(() => {
    let alive = true;
    if (!token) { setOptions([]); return; }
    axios.get(`${BACKEND_URL}/api/translation-engines`, { headers: { Authorization: `Bearer ${token}` } }).then((r) => {
      if (!alive) return;
      setOptions(Array.isArray(r.data?.engines) ? r.data.engines : []);
      setAutomatic(Array.isArray(r.data?.automatic) ? r.data.automatic : []);
    }).catch(() => { /* older server or no permission: no picker, Automatic */ });
    return () => { alive = false; };
  }, [token]);

  const setChoice = (name: string) => {
    setStored(name);
    AsyncStorage.setItem(STORAGE_KEY, name).catch(() => {});
  };

  return { options, automatic, choice: validChoice(stored, options), setChoice };
}

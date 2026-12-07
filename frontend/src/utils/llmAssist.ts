// AI assistance in the correction editor (Gemini / Claude on the server, see backend/llm_provider.py): "AI Tag" asks the LLM for the
// entities of one line, sentence, row or cell; "Ask AI" asks it to check the current entities and lists its suggestions, which a person
// accepts or skips. Shown only when the server has an LLM key and allows this account (LLM_ASSIST); the text goes to that company.
import { useEffect, useState } from 'react';
import axios from 'axios';
import { BACKEND_URL } from '../config';

export interface AiSuggestion { action: 'add' | 'relabel' | 'remove'; start: number; end: number; word: string; label: string; reason: string }

export interface AiAssist {
  label: string;                                   // e.g. "Google Gemini"
  notice: string;                                  // where the text goes
  tag: (piece: string, lang?: string) => Promise<any[]>;
  review: (piece: string, entities: { start: number; end: number; entity_group: string }[], lang?: string) => Promise<AiSuggestion[]>;
}

export function useAiAssist(token: string | null | undefined): AiAssist | undefined {
  const [ai, setAi] = useState<AiAssist | undefined>(undefined);
  useEffect(() => {
    let alive = true;
    if (!token) { setAi(undefined); return; }
    const auth = { headers: { Authorization: `Bearer ${token}` } };
    axios.get(`${BACKEND_URL}/api/llm/status`, auth).then((r) => {
      if (!alive || !r.data?.available) return;
      setAi({
        label: r.data.label,
        notice: r.data.notice,
        tag: async (piece, lang) => (await axios.post(`${BACKEND_URL}/api/llm/ner`, { text: piece, lang: lang || 'auto' }, auth)).data.entities || [],
        review: async (piece, entities, lang) =>
          (await axios.post(`${BACKEND_URL}/api/llm/review`, { text: piece, entities, lang: lang || 'auto' }, auth)).data.suggestions || [],
      });
    }).catch(() => { /* no AI assistance: the buttons stay hidden */ });
    return () => { alive = false; };
  }, [token]);
  return ai;
}

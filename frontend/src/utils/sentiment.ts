// Sentiment results from POST /api/sentiment (backend/sentiment.py), and the small pure helpers the screens use.

export type SentimentLabel = 'negative' | 'neutral' | 'positive';
export const SENTIMENT_LABELS: SentimentLabel[] = ['negative', 'neutral', 'positive'];

export interface SentimentPart {
  label: SentimentLabel;
  score?: number;            // the model's probability for its label (0-1); absent after a hand correction of the overall label
  probs?: number[];          // [negative, neutral, positive]
  manual?: boolean;          // changed by a person
  mixed?: boolean;           // overall only: clearly positive AND clearly negative sentences
}
export interface SentimentSentence extends SentimentPart { start: number; end: number }
export interface SentimentResult {
  overall: SentimentPart;
  sentences: SentimentSentence[];
  model?: string;
  note?: string;             // e.g. "not measured for this language"
  lang?: string;
}

export const SENTIMENT_COLORS: Record<SentimentLabel, { bg: string; text: string; name: string }> = {
  positive: { bg: '#dcfce7', text: '#166534', name: 'Positive' },
  neutral:  { bg: '#f1f5f9', text: '#475569', name: 'Neutral' },
  negative: { bg: '#fee2e2', text: '#991b1b', name: 'Negative' },
};

/** The next label when a label chip is tapped: negative → neutral → positive → negative. */
export function nextLabel(label: SentimentLabel): SentimentLabel {
  return SENTIMENT_LABELS[(SENTIMENT_LABELS.indexOf(label) + 1) % SENTIMENT_LABELS.length];
}

/** A copy with one sentence's label set by hand. */
export function setSentenceLabel(result: SentimentResult, index: number, label: SentimentLabel): SentimentResult {
  return { ...result, sentences: result.sentences.map((s, i) => (i === index ? { ...s, label, manual: true } : s)) };
}

/** A copy with the overall label set by hand (the model's numbers are kept for reference, the label wins). */
export function setOverallLabel(result: SentimentResult, label: SentimentLabel): SentimentResult {
  return { ...result, overall: { ...result.overall, label, manual: true } };
}

/** How many sentences carry each label. */
export function countLabels(result: SentimentResult): Record<SentimentLabel, number> {
  const out: Record<SentimentLabel, number> = { negative: 0, neutral: 0, positive: 0 };
  result.sentences.forEach((s) => { out[s.label] += 1; });
  return out;
}

/** One line for exports and lists, e.g. "Positive 82% (mixed; sentences: 3 positive, 1 negative)". */
export function sentimentSummary(result: SentimentResult | null | undefined): string {
  if (!result || !result.overall) return '';
  const o = result.overall;
  const name = SENTIMENT_COLORS[o.label]?.name ?? o.label;
  const pct = !o.manual && typeof o.score === 'number' ? ` ${Math.round(o.score * 100)}%` : '';
  const c = countLabels(result);
  const parts = SENTIMENT_LABELS.filter((l) => c[l] > 0).reverse().map((l) => `${c[l]} ${l}`);
  const extras = [o.mixed ? 'mixed' : '', o.manual ? 'corrected' : '', parts.length ? `sentences: ${parts.join(', ')}` : ''].filter(Boolean);
  return `${name}${pct}${extras.length ? ` (${extras.join('; ')})` : ''}`;
}

/** Parse the `sentiment` field of a saved annotation (a JSON string or null). Anything unreadable gives null. */
export function parseSentiment(raw: string | null | undefined): SentimentResult | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw);
    return v && v.overall && SENTIMENT_LABELS.includes(v.overall.label) && Array.isArray(v.sentences) ? v : null;
  } catch {
    return null;
  }
}

import type { StoredAnswer } from '../store/types';
type Records = Record<string, StoredAnswer>;
function stable(value: unknown): string {
  return JSON.stringify(value, (_key, item) => item && typeof item === 'object' && !Array.isArray(item) ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b))) : item);
}
function content(record: StoredAnswer | undefined) { return stable(record?.answer || {}); }
function meaningful(record: StoredAnswer) {
  const answer = record.answer || {};
  return !!(answer.rating || String(answer.comment || '').trim() || answer['comment-dontKnow'] || Object.values((answer.failure_dimensions || {}) as object).some(Boolean));
}
export function mergeReviewResponses(canonical: Records, legacy: Records, baseline: Records = {}, legacyUpdated = 0): Records {
  const merged = { ...canonical };
  for (const [id, incoming] of Object.entries(legacy)) {
    const current = canonical[id];
    if (!current) { merged[id] = incoming; continue; }
    if (content(incoming) === content(current) || content(incoming) === content(baseline[id]) || !meaningful(incoming)) continue;
    const currentTime = Number((current as StoredAnswer & { reviewSavedAt?: number }).reviewSavedAt || Math.max(current.endTime || 0, 0));
    const incomingTime = Number((incoming as StoredAnswer & { reviewSavedAt?: number }).reviewSavedAt || Math.max(incoming.endTime || 0, 0) || legacyUpdated);
    if (content(current) === content(baseline[id]) || incomingTime > currentTime) merged[id] = incoming;
  }
  return merged;
}

export function reviewComplete(answer: Record<string, unknown> | undefined): boolean {
  if (!answer?.rating || !(String(answer.comment || '').trim() || answer['comment-dontKnow'])) return false;
  const dimensions = (answer.failure_dimensions || {}) as Record<string, string>;
  return dimensions.__overall === 'looks_fine' || ['query_compliance', 'data_compliance', 'mark_encoding_appropriateness', 'layout_and_composition', 'axes_and_legends', 'styling_and_visual_clarity', 'proactive_enhancements', 'interaction'].some(key => ['wrong', 'cannot_assess'].includes(dimensions[key]));
}

const revisions = new Map<string, number>();
let sequence = 0;
export function markReviewEdit(id: string) { const revision = ++sequence; revisions.set(id, revision); return revision; }
export function reviewEditVersion(id: string) { return revisions.get(id) || 0; }
export function clearReviewEdit(id: string, revision: number) { if (revisions.get(id) === revision) revisions.delete(id); }

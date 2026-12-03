// The Firestore web SDK rejects arrays directly nested inside arrays.
// Preserve them losslessly rather than dropping provenance or response metadata.
const marker = '__revisitNestedArrayJSON';
export function encodeReviewDocument<T>(value: T): T {
  function encode(v: unknown, inArray = false): unknown {
    if (Array.isArray(v)) return inArray ? { [marker]: JSON.stringify(v) } : v.map(x => encode(x, true));
    if (v && typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype) return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, encode(x)]));
    return v;
  }
  return encode(value) as T;
}
export function decodeReviewDocument<T>(value: T): T {
  function decode(v: unknown): unknown {
    if (Array.isArray(v)) return v.map(decode);
    if (v && typeof v === 'object' && Object.getPrototypeOf(v) === Object.prototype) {
      const entries = Object.entries(v);
      if (entries.length === 1 && entries[0][0] === marker && typeof entries[0][1] === 'string') return JSON.parse(entries[0][1]);
      return Object.fromEntries(entries.map(([k, x]) => [k, decode(x)]));
    }
    return v;
  }
  return decode(value) as T;
}

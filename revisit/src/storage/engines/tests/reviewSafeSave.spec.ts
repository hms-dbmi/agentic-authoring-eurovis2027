import { beforeEach, expect, test, vi } from 'vitest';
const server = vi.hoisted(() => ({ answers: {} as Record<string, any>, calls: 0, chain: Promise.resolve() }));
vi.mock('firebase/firestore', async importOriginal => {
 const actual = await importOriginal<typeof import('firebase/firestore')>();
 return { ...actual, doc: vi.fn(() => ({})), runTransaction: vi.fn((_db, action) => {
  server.calls++;
  const result = server.chain.then(() => action({ get: async () => ({ exists: () => true, data: () => ({ answers: structuredClone(server.answers) }) }), set: (_ref: unknown, data: any) => { server.answers = structuredClone(data.answers); } }));
  server.chain = result.then(() => undefined); return result;
 }) };
});
import { FirebaseStorageEngine } from '../FirebaseStorageEngine';
function staleClient() {
 const engine = Object.create(FirebaseStorageEngine.prototype) as any;
 Object.assign(engine, { studyId: 'prelim-assigned', collectionPrefix: 'prod-', currentParticipantId: 'test', firestore: {}, participantData: { answers: { item_1: { answer: { rating: '1' } }, item_2: { answer: { rating: '1' } } } }, _getFromStorage: vi.fn().mockResolvedValue({}), _pushToStorage: vi.fn().mockResolvedValue(undefined) });
 return engine;
}
beforeEach(() => { server.answers = { item_1: { answer: { rating: '4' } }, item_2: { answer: { rating: '5' } } }; server.calls=0; server.chain=Promise.resolve(); });
test('a stale client changes only the requested answer', async () => {
 await staleClient().saveReviewAnswer('item_1', { answer: { rating: '3', comment: 'edit' } });
 expect(server.answers.item_1.answer.rating).toBe('3'); expect(server.answers.item_2.answer.rating).toBe('5'); expect(server.calls).toBe(1);
});
test('independent edits from stale clients survive serialized server transactions', async () => {
 await Promise.all([staleClient().saveReviewAnswer('item_1', { answer: { rating: '2' } }), staleClient().saveReviewAnswer('item_2', { answer: { rating: '3' } })]);
 expect(server.answers.item_1.answer.rating).toBe('2'); expect(server.answers.item_2.answer.rating).toBe('3');
});

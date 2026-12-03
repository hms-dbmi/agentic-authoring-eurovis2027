import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { PreliminaryGate, preliminaryInvitation } from '../PreliminaryGate';
const mocks = vi.hoisted(() => ({ search: '', studyId: 'prelim', uid: 'owner', loading: false, navigate: vi.fn(), update: vi.fn(), data: { studyId: undefined as string | undefined, ownerUid: null as string | null, allowedUids: [] as string[], conditions: ['batch1'] }, exists: true }));
vi.mock('react-router', () => ({ useLocation: () => ({ search: mocks.search }), useNavigate: () => mocks.navigate, useParams: () => ({ studyId: mocks.studyId }) }));
vi.mock('../store/hooks/useAuth', () => ({ useAuth: () => ({ user: { user: { uid: mocks.uid }, determiningStatus: mocks.loading } }) }));
vi.mock('firebase/auth', () => ({ getAuth: () => ({ currentUser: { uid: mocks.uid } }) }));
vi.mock('firebase/firestore', () => ({ getFirestore: vi.fn(), doc: vi.fn(), runTransaction: async (_db: unknown, fn: (t: unknown) => unknown) => fn({ get: async () => ({ exists: () => mocks.exists, data: () => mocks.data }), update: mocks.update }) }));
const token='a'.repeat(48);
beforeEach(() => { mocks.studyId='prelim'; mocks.search=`?invite=${token}`; mocks.uid='owner'; mocks.loading=false; mocks.data={studyId:undefined,ownerUid:null,allowedUids:[],conditions:['batch1']};mocks.exists=true;vi.clearAllMocks(); });
afterEach(cleanup);
async function show(){await act(async()=>{render(<PreliminaryGate><span>Survey</span></PreliminaryGate>);});}
test('missing link does not open survey',async()=>{mocks.search='';await show();expect(screen.queryByText('Survey')).toBeNull();expect(mocks.update).not.toHaveBeenCalled();});
test('valid invitation is claimed and resolves server batch',async()=>{await show();expect(screen.getByText('Survey')).toBeDefined();expect(mocks.update).toHaveBeenCalledWith(undefined,{allowedUids:['owner']});expect(preliminaryInvitation).toEqual({token,condition:'batch1'});});
test('claimed invitation resumes in owner browser',async()=>{mocks.data.allowedUids=['owner'];await show();expect(screen.getByText('Survey')).toBeDefined();expect(mocks.update).not.toHaveBeenCalled();});
test('another browser can use the same invitation',async()=>{mocks.data.allowedUids=['other'];await show();expect(screen.getByText('Survey')).toBeDefined();expect(mocks.update).toHaveBeenCalledWith(undefined,{allowedUids:['other','owner']});});
test('forged invitation does not open survey',async()=>{mocks.exists=false;await show();expect(screen.queryByText('Survey')).toBeNull();});
test('replay and condition parameters are removed before mounting study',async()=>{mocks.search+= '&participantId=victim&condition=batch2';await show();expect(screen.queryByText('Survey')).toBeNull();expect(mocks.navigate).toHaveBeenCalledWith({search:`?invite=${token}`},{replace:true});expect(mocks.update).not.toHaveBeenCalled();});
test('waits for authentication before claiming',async()=>{mocks.loading=true;await show();expect(screen.queryByText('Survey')).toBeNull();expect(mocks.update).not.toHaveBeenCalled();});

test('new study invitation resolves only in its own study',async()=>{mocks.studyId='prelim10';mocks.data.studyId='prelim10';await show();expect(screen.getByText('Survey')).toBeDefined();expect(preliminaryInvitation).toEqual({token,condition:'batch1'});});
test('invitation for another study is rejected before claiming',async()=>{mocks.studyId='prelim10';mocks.data.studyId='prelim';await show();expect(screen.queryByText('Survey')).toBeNull();expect(mocks.update).not.toHaveBeenCalled();expect(screen.getByText(/We could not open this invitation/)).toBeDefined();});
test('legacy invitation without studyId cannot open the new campaign',async()=>{mocks.studyId='prelim10';await show();expect(screen.queryByText('Survey')).toBeNull();expect(mocks.update).not.toHaveBeenCalled();});

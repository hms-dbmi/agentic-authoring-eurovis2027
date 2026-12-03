import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { ReviewerSurvey } from '../ReviewerSurvey';
const fixture = vi.hoisted(() => {
 const sequence=Array.from({length:30},(_,i)=>`item_v${i+1}`);
 return {sequence,initial:{} as Record<string,any>,save:vi.fn(),flush:vi.fn(),progress:vi.fn(),finish:vi.fn(),config:{components:Object.fromEntries(sequence.map((s,i)=>[s,{instruction:`Request ${i+1}`,parameters:{itemId:`v${i+1}`}}]))}};
});
vi.mock('../../store/store',()=>({useFlatSequence:()=>fixture.sequence,useStoreSelector:(fn:(s:any)=>unknown)=>fn({answers:fixture.initial})}));
vi.mock('../../store/hooks/useStudyConfig',()=>({useStudyConfig:()=>fixture.config}));
vi.mock('../../storage/storageEngineHooks',()=>({useStorageEngine:()=>({storageEngine:{saveAnswers:fixture.save,flushPendingParticipantData:fixture.flush,updateProgressData:fixture.progress,finalizeParticipant:fixture.finish}})}));
beforeEach(()=>{vi.clearAllMocks();fixture.initial={};fixture.save.mockResolvedValue(undefined);fixture.flush.mockResolvedValue(undefined);fixture.progress.mockResolvedValue(undefined);fixture.finish.mockResolvedValue({status:'complete'});window.scrollTo=vi.fn();});
afterEach(cleanup);
test('awaits remote flush before navigation and restores edited responses',async()=>{
 render(<ReviewerSurvey/>);
 fireEvent.click(screen.getByRole('radio',{name:/4 · Minor tweaks/}));
 let resolve!:()=>void;fixture.flush.mockImplementationOnce(()=>new Promise<void>(r=>{resolve=r;}));
 fireEvent.click(screen.getByTestId('review-item-5'));
 await waitFor(()=>expect(fixture.flush).toHaveBeenCalled());
 expect(screen.getByRole('heading',{name:'Visualization 1 of 30'})).toBeDefined();
 await act(async()=>{resolve();});
 await screen.findByRole('heading',{name:'Visualization 5 of 30'});
 fireEvent.click(screen.getByTestId('review-item-1'));
 await screen.findByRole('heading',{name:'Visualization 1 of 30'});
 expect((screen.getByRole('radio',{name:/4 · Minor tweaks/}) as HTMLInputElement).checked).toBe(true);
 expect(fixture.progress).toHaveBeenCalledWith({total:30,answered:['item_v1'],isDynamic:false});
});
test('save failure blocks navigation and preserves an incomplete comment draft',async()=>{
 render(<ReviewerSurvey/>);fixture.flush.mockRejectedValue(new Error('offline'));
 fireEvent.change(screen.getByRole('textbox'),{target:{value:'Keep this draft'}});
 fireEvent.click(screen.getByTestId('review-item-2'));
 await screen.findByText(/Could not save/);
 expect(screen.getByRole('heading',{name:'Visualization 1 of 30'})).toBeDefined();
 expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('Keep this draft');
 expect((screen.getByRole('button',{name:'Finish review'}) as HTMLButtonElement).disabled).toBe(true);
 fixture.flush.mockResolvedValue(undefined);fireEvent.click(screen.getByRole('button',{name:'Retry saving'}));
 await screen.findByText('All changes saved');
 expect(fixture.save.mock.calls.at(-1)?.[0].item_v1_0.endTime).toBe(-1);
});
test('all 30 saved responses can be revisited and explicitly finalized',async()=>{
 fixture.initial=Object.fromEntries(fixture.sequence.map((s,n)=>[`${s}_${n}`,{answer:{rating:'3',comment:''},endTime:100}]));render(<ReviewerSurvey/>);
 expect(screen.getByText('30 of 30 completed')).toBeDefined();
 fireEvent.click(screen.getByRole('button',{name:'Finish review'}));await screen.findByRole('heading',{name:'Thank you for your feedback'});
 expect(fixture.finish).toHaveBeenCalledOnce();
 fireEvent.click(screen.getByTestId('review-item-12'));await screen.findByRole('heading',{name:'Visualization 12 of 30'});
 expect((screen.getByRole('radio',{name:/3 · Partly useful/}) as HTMLInputElement).checked).toBe(true);
});
test('dimension checklist is unconditional, mutually exclusive, and saved with high ratings',async()=>{
 render(<ReviewerSurvey/>);
 expect(screen.getAllByRole('checkbox')).toHaveLength(16);
 fireEvent.click(screen.getByRole('radio',{name:/5 · Use as-is/}));
 fireEvent.click(screen.getByTestId('dimension-query_compliance-wrong'));
 fireEvent.click(screen.getByTestId('dimension-query_compliance-cannot_assess'));
 expect((screen.getByTestId('dimension-query_compliance-wrong') as HTMLInputElement).checked).toBe(false);
 fireEvent.click(screen.getByTestId('review-item-2'));
 await screen.findByRole('heading',{name:'Visualization 2 of 30'});
 expect(fixture.save.mock.calls.at(-1)?.[0].item_v1_0.answer.failure_dimensions).toEqual({query_compliance:'cannot_assess'});
 expect(fixture.save.mock.calls.at(-1)?.[0].item_v1_0.answer.rating).toBe('5');
 expect(screen.getAllByRole('checkbox')).toHaveLength(16);
});

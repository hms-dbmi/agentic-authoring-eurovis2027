import { expect, test } from 'vitest';
import { mergeReviewResponses } from '../mergeReviewResponses';
const record=(rating:string, endTime:number, comment='',reviewSavedAt?:number)=>({answer:{rating,comment},endTime,reviewSavedAt}) as any;
test('loads a newer legacy comment while preserving other canonical items',()=>{
 const original=record('1',100);const revised=record('1',200,'New comment');const other=record('5',300,'',300);
 const result=mergeReviewResponses({a:original,b:other},{a:revised,b:record('2',90)},{a:original,b:record('2',90)},400);
 expect(result.a.answer.comment).toBe('New comment');expect(result.b.answer.rating).toBe('5');
});
test('imports a legacy partial answer with no completion timestamp',()=>{
 const original=record('1',-1);const revised=record('1',-1,'Draft');
 expect(mergeReviewResponses({a:original},{a:revised},{a:original},200).a.answer.comment).toBe('Draft');
});
test('older completed storage response cannot replace a newer canonical edit',()=>{
 expect(mergeReviewResponses({a:record('5',300,'',300)},{a:record('1',200)}, {}, 400).a.answer.rating).toBe('5');
});
test('an empty legacy answer cannot erase a saved response',()=>{
 expect(mergeReviewResponses({a:record('5',100)},{a:record('',-1)}, {}, 400).a.answer.rating).toBe('5');
});

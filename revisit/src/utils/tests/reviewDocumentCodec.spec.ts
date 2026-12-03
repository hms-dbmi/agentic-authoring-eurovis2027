import { expect, test } from 'vitest';
import { encodeReviewDocument, decodeReviewDocument } from '../reviewDocumentCodec';
test('preserves nested arrays and leaves no unsupported direct array nesting',()=>{
 const original={answers:{a:{answer:{rating:'5'},correctAnswer:[['a','b'],['c']],metadata:[{points:[[1,2],[3,4]]}]}}};
 const encoded=encodeReviewDocument(original);
 function check(v:any){if(Array.isArray(v)){expect(v.some(Array.isArray)).toBe(false);v.forEach(check);}else if(v&&typeof v==='object')Object.values(v).forEach(check);}
 check(encoded);expect(decodeReviewDocument(encoded)).toEqual(original);expect(decodeReviewDocument(original)).toEqual(original);
});

import { expect, test } from 'vitest';
import fs from 'node:fs';
import { parseStudyConfig } from '../../parser/parser';
import { generateSequenceArray } from '../handleRandomSequences';
import { hash } from '../../storage/engines/utils/storageEngineHelpers';
test('review assignment contains exactly20 unique items', async () => {
 const config = await parseStudyConfig(fs.readFileSync('public/prelim-assigned/config.json', 'utf8'));
 if(config.errors.length) throw Error(JSON.stringify(config.errors));
 const blocks = (config.sequence as {components: {components:string[]}[]}).components;
 expect(blocks.map(b=>b.components.length)).toEqual(Array(10).fill(20));
 expect(new Set(blocks.flatMap(b=>b.components)).size).toBe(164);
 const sequenceArray = generateSequenceArray({...config,uiConfig:{...config.uiConfig,numSequences:1}});
 fs.mkdirSync('private', { recursive: true, mode: 0o700 });
 fs.writeFileSync('private/assigned-bootstrap.json',JSON.stringify({config,configHash:await hash(JSON.stringify(config)),sequenceArray}),{mode:0o600});
});

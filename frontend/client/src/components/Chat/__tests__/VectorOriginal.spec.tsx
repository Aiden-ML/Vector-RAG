import { withOriginals } from '../VectorOriginal';
import type { VectorEvidence } from '~/services/vectorApi';

test('links each cited version once using the backend locator and excludes unrelated evidence', () => {
  const citation = { doc_id: 'doc', version: 2, chunk_id: 'chunk' };
  const evidence = {
    ...citation,
    source_type: 'file',
    locator: { file_path: 'nyc/出租车.pdf' },
  } as unknown as VectorEvidence;
  expect(withOriginals('答', { citations: [citation, citation], evidences: [evidence] })).toBe(
    '答\n\n[查看原文 · 出租车.pdf](/v1/data/documents/doc/versions/2/original)',
  );
  expect(withOriginals('SQL', { evidences: [evidence] })).toBe('SQL');
  expect(withOriginals('答', { citations: [{ ...citation, version: 3 }], evidences: [evidence] })).toBe('答');
});

import { useState } from 'react';
import type { MouseEvent, ReactNode } from 'react';
import { buildVectorAuthHeaders } from '~/services/vectorApi';
import type { VectorEvidence } from '~/services/vectorApi';

/** 按已核验的文档和版本去重，数据库查询不附加无关文档。 */
export function withOriginals(
  answer: string,
  result: { citations?: Record<string, unknown>[]; evidences?: VectorEvidence[] },
) {
  const links = new Map<string, string>();
  for (const citation of result.citations ?? []) {
    const source = result.evidences?.find(
      (item) =>
        item.chunk_id === citation.chunk_id &&
        item.doc_id === citation.doc_id &&
        item.version === citation.version,
    );
    if (!source || source.source_type === 'database') continue;
    const filePath = source.locator?.file_path ?? source.file_path;
    if (typeof filePath !== 'string' || !filePath) continue;
    const path = `/v1/data/documents/${source.doc_id}/versions/${source.version}/original`;
    const name = filePath
      .split('/')
      .pop()
      ?.replace(/[^\p{L}\p{N}_. -]/gu, '_');
    links.set(path, `[查看原文 · ${name}](${path})`);
  }
  return [answer, ...links.values()].join('\n\n');
}

/** 仅向本站的原件接口发送凭据。PDF 和文本在新标签中查看，其余文件下载。 */
export function VectorOriginal({ children }: { children: ReactNode }) {
  const [error, setError] = useState(false);
  async function open(event: MouseEvent) {
    const link = event.target instanceof Element ? event.target.closest('a') : null;
    if (
      !link ||
      link.origin !== location.origin ||
      !/^\/v1\/data\/documents\/[0-9a-f-]{36}\/versions\/\d+\/original$/.test(link.pathname)
    )
      return;
    event.preventDefault();
    event.stopPropagation();
    setError(false);
    const name = link.textContent?.split(' · ').pop() || 'original';
    const type = /\.pdf$/i.test(name)
      ? 'application/pdf'
      : /\.(md|txt|csv)$/i.test(name)
        ? 'text/plain;charset=utf-8'
        : '';
    const tab = type ? window.open('about:blank', '_blank') : null;
    if (tab) tab.opener = null;
    try {
      const response = await fetch(link.pathname, { headers: buildVectorAuthHeaders() });
      if (
        !response.ok ||
        !response.headers.get('content-type')?.includes('application/octet-stream')
      ) {
        throw new Error('Original unavailable');
      }
      const url = URL.createObjectURL(new Blob([await response.blob()], { type }));
      if (tab) tab.location.replace(url);
      else {
        const download = document.createElement('a');
        download.href = url;
        download.download = name;
        download.click();
      }
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch {
      tab?.close();
      setError(true);
    }
  }
  return (
    <div className="contents" onClickCapture={open}>
      {children}
      {error && (
        <button role="alert" onClick={() => setError(false)}>
          原件暂不可用，请检查文档版本或访问权限 ×
        </button>
      )}
    </div>
  );
}

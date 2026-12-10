/*
 *  Copyright 2026 The InfiniFlow Authors. All Rights Reserved.
 *
 *  Licensed under the Apache License, Version 2.0 (the "License");
 *  you may not use this file except in compliance with the License.
 *  You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 *  Unless required by applicable law or agreed to in writing, software
 *  distributed under the License is distributed on an "AS IS" BASIS,
 *  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 *  See the License for the specific language governing permissions and
 *  limitations under the License.
 */

import { Card, CardContent } from '@/components/ui/card';
import { FileText } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';

type Citation = {
  citationId?: number;
  documentId?: string;
  source?: string;
  sourceName?: string;
  excerpt?: string;
  text?: string;
  chunkIndex?: number;
  documentVersion?: number;
};

export function ReferenceDocumentList({ list }: { list: Citation[] }) {
  const [selectedDocument, setSelectedDocument] = useState<Citation>();
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (selectedDocument && !dialog.current?.open) dialog.current?.showModal();
  }, [selectedDocument]);
  return (
    <section className="flex flex-wrap gap-3">
      {list.map((item, index) => (
        <Card key={item.citationId ?? index} className="border-border-default">
          <CardContent className="p-0">
            <button type="button" className="flex max-w-72 items-center gap-2 px-3 py-2 text-left text-sm"
              onClick={() => setSelectedDocument(item)}>
              <FileText size={16} className="shrink-0" />
              <span className="truncate text-text-sub-title-invert">{item.sourceName || item.source || '引用片段'}</span>
            </button>
          </CardContent>
        </Card>
      ))}
      <dialog ref={dialog} onClose={() => setSelectedDocument(undefined)} aria-labelledby="citation-title"
        className="m-auto w-[min(36rem,calc(100vw-2rem))] rounded-xl border border-border-default bg-bg-base p-5 shadow-xl backdrop:bg-black/35">
        {selectedDocument && <>
          <h3 className="text-lg font-semibold" id="citation-title">{selectedDocument.sourceName || selectedDocument.source || '引用片段'}</h3>
          <p className="mt-2 text-sm text-text-secondary">
            {selectedDocument.documentVersion != null && `版本 ${selectedDocument.documentVersion} · `}
            {selectedDocument.chunkIndex != null && `片段 ${selectedDocument.chunkIndex}`}
          </p>
          <p className="my-4 max-h-[55vh] overflow-auto whitespace-pre-wrap break-words text-sm leading-7">{selectedDocument.excerpt || selectedDocument.text || '服务未返回正文摘要'}</p>
          <form method="dialog"><button className="rounded-lg border border-border-default px-3 py-2 text-sm">关闭</button></form>
        </>}
      </dialog>
    </section>
  );
}

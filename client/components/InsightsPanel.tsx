import { Sparkles, Book, Copy, Share2, GraduationCap, FileText } from 'lucide-react';
import { ChatCitationResponse } from '@/lib/chat-api';

interface InsightsPanelProps {
  citations: ChatCitationResponse[];
}

export function InsightsPanel({ citations }: InsightsPanelProps) {
  return (
    <aside className="w-1/4 bg-white flex flex-col p-6 overflow-y-auto border-l border-slate-500/20">
      <header className="flex items-center justify-between mb-8">
        <h2 className="font-bold text-slate-900 flex items-center gap-2 text-lg">
          <Sparkles className="h-5 w-5 text-slate-900" />
          Quick Actions
        </h2>
      </header>

      <section className="space-y-3 mb-10">
        <button className="w-full flex items-center gap-3 px-4 py-3 bg-white border border-slate-200 rounded-xl text-sm font-medium text-slate-900 hover:bg-slate-50 transition-colors shadow-sm">
          <Book className="h-5 w-5 text-slate-500" />
          Save to Notebook
        </button>
        <button className="w-full flex items-center gap-3 px-4 py-3 bg-white border border-slate-200 rounded-xl text-sm font-medium text-slate-900 hover:bg-slate-50 transition-colors shadow-sm">
          <Copy className="h-5 w-5 text-slate-500" />
          Copy Response
        </button>
        <button className="w-full flex items-center gap-3 px-4 py-3 bg-white border border-slate-200 rounded-xl text-sm font-medium text-slate-900 hover:bg-slate-50 transition-colors shadow-sm">
          <Share2 className="h-5 w-5 text-slate-500" />
          Share
        </button>
        <button className="w-full flex items-center gap-3 px-4 py-3 bg-white border border-slate-200 rounded-xl text-sm font-medium text-slate-900 hover:bg-slate-50 transition-colors shadow-sm">
          <GraduationCap className="h-5 w-5 text-slate-500" />
          Add to Study Guide
        </button>
      </section>

      <section>
        <h3 className="text-xs uppercase font-bold text-slate-500 mb-4 tracking-wider">Sources Cited</h3>
        {citations.length === 0 ? (
          <p className="text-xs text-slate-500">No sources cited yet</p>
        ) : (
          <div className="flex flex-col items-stretch gap-3">
            {citations.map((citation) => {
              const label = citation.source_title?.trim() || citation.document_id;
              return (
                <div
                  key={`${citation.document_id}-${citation.chunk_id}`}
                  className="flex items-start gap-2 px-3 py-2 bg-white border border-slate-500/20 rounded-xl text-xs font-medium text-slate-900 shadow-sm"
                >
                  <FileText className="h-4 w-4 text-red-500 flex-shrink-0 mt-0.5" />
                  <div className="min-w-0">
                    <p className="truncate">
                      {citation.citation_no > 0 ? `[${citation.citation_no}] ` : ''}
                      {label}
                    </p>
                    {citation.page_number > 0 ? (
                      <p className="text-[10px] text-slate-500">Page {citation.page_number}</p>
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </aside>
  );
}

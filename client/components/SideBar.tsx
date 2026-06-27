import { Plus } from 'lucide-react';
import { AuthUser } from '@/lib/auth-api';
import { ThreadListItem } from '@/lib/chat-api';

interface SidebarProps {
  user: AuthUser | null;
  onNewChat: () => void;
  threads: ThreadListItem[];
  activeThreadId: string | null;
  isLoadingThreads: boolean;
  onSelectThread: (threadId: string) => void;
}

function initials(name: string | undefined): string {
  if (!name) {
    return '?';
  }
  const parts = name.trim().split(/\s+/);
  const first = parts[0]?.[0] ?? '';
  const last = parts.length > 1 ? parts[parts.length - 1][0] : '';
  return (first + last).toUpperCase() || '?';
}

export default function Sidebar({
  user,
  onNewChat,
  threads,
  activeThreadId,
  isLoadingThreads,
  onSelectThread,
}: SidebarProps) {
  return (
    <aside className="w-1/5 flex flex-col p-6 bg-white border-r border-slate-500/20 z-20">
      <button
        onClick={onNewChat}
        className="w-full bg-slate-900 text-white hover:bg-slate-800 transition-all py-3 px-4 rounded-xl flex items-center justify-center gap-2 mb-8 shadow-sm font-medium"
      >
        <Plus className="h-5 w-5" />
        <span>New Chat</span>
      </button>

      <nav className="flex-1 overflow-y-auto">
        <h2 className="text-xs uppercase font-bold mb-4 tracking-wider text-slate-500">Recent Queries</h2>

        {isLoadingThreads && threads.length === 0 ? (
          <p className="px-3 py-2.5 text-sm text-slate-500">Loading…</p>
        ) : threads.length === 0 ? (
          <p className="px-3 py-2.5 text-sm text-slate-500">No conversations yet</p>
        ) : (
          <ul className="space-y-1">
            {threads.map((thread) => {
              const isActive = thread.id === activeThreadId;
              return (
                <li key={thread.id}>
                  <button
                    onClick={() => onSelectThread(thread.id)}
                    className={`w-full text-left px-3 py-2.5 rounded-lg text-sm truncate transition-colors ${
                      isActive
                        ? 'bg-slate-900 text-white'
                        : 'text-slate-700 hover:bg-slate-100'
                    }`}
                    title={thread.title ?? 'Untitled conversation'}
                  >
                    {thread.title?.trim() || 'Untitled conversation'}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </nav>

      <div className="mt-auto pt-6 border-t flex items-center gap-3 border-slate-500/10">
        <div className="w-10 h-10 rounded-full bg-slate-900 flex items-center justify-center ring-2 ring-white text-xs font-semibold text-white">
          {initials(user?.name)}
        </div>
        <div>
          <p className="text-sm font-semibold text-slate-900">{user?.name ?? 'Loading...'}</p>
          <p className="text-xs text-slate-500">{user?.role ?? ''}</p>
        </div>
      </div>
    </aside>
  );
}

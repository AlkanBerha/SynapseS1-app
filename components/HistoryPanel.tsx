import React, { useState } from 'react';
import type { Language } from '../i18n';
import { useAppStore, type HistoryEntry } from '../store/appStore';

interface HistoryPanelProps {
  lang: Language;
  onLoad: (entry: HistoryEntry) => void;
}

const formatTime = (timestamp: number): string => {
  return new Date(timestamp).toLocaleTimeString('tr-TR', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
};

const HistoryPanel: React.FC<HistoryPanelProps> = ({ lang, onLoad }) => {
  const history = useAppStore((s) => s.history);
  const clearHistory = useAppStore((s) => s.clearHistory);
  const [open, setOpen] = useState(false);

  if (history.length === 0) return null;

  return (
    <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/50">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2.5 text-left"
      >
        <div className="flex items-center gap-2">
          <span className="text-[11px] font-bold uppercase tracking-wide text-slate-500">
            {lang === 'tr' ? 'Geçmiş' : 'History'}
          </span>
          <span className="rounded-full bg-blue-600/20 px-1.5 py-0.5 text-[9px] font-bold text-blue-400">
            {history.length}
          </span>
        </div>
        <span className={`text-[10px] text-slate-500 transition-transform ${open ? 'rotate-180' : ''}`}>▼</span>
      </button>

      {open && (
        <div className="border-t border-slate-800">
          <div className="max-h-52 overflow-y-auto">
            {history.map((entry) => (
              <div
                key={entry.id}
                className="flex items-start gap-2 border-b border-slate-800/60 px-3 py-2 last:border-0"
              >
                <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded border text-[8px] font-bold ${entry.ok ? 'border-emerald-800 bg-emerald-900/20 text-emerald-500' : 'border-rose-800 bg-rose-900/20 text-rose-500'}`}>
                  {entry.sceneUrl ? '3D' : entry.ok ? 'OK' : 'ERR'}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[10px] font-semibold text-slate-300" title={entry.prompt}>
                    {entry.prompt}
                  </div>
                  <div className="text-[9px] text-slate-600">
                    {formatTime(entry.timestamp)} · {entry.duration.toFixed(1)}s
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => onLoad(entry)}
                  disabled={!entry.ok}
                  className="shrink-0 rounded border border-slate-700 px-2 py-1 text-[9px] font-semibold text-slate-400 transition-colors hover:border-blue-500 hover:text-blue-300 disabled:cursor-not-allowed disabled:opacity-30"
                >
                  {lang === 'tr' ? 'Yükle' : 'Load'}
                </button>
              </div>
            ))}
          </div>
          <div className="border-t border-slate-800 px-3 py-2">
            <button
              type="button"
              onClick={clearHistory}
              className="text-[9px] text-slate-600 transition-colors hover:text-rose-400"
            >
              {lang === 'tr' ? 'Geçmişi Temizle' : 'Clear History'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default HistoryPanel;

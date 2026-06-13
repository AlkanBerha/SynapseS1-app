import React from 'react';
import type { Language } from '../i18n';
import type { GenerationJobStatusResponse } from '../types';

interface GenerationProgressCardProps {
  lang: Language;
  generationStatus: GenerationJobStatusResponse | null;
  selectedModelName?: string | null;
}

const GenerationProgressCard: React.FC<GenerationProgressCardProps> = ({ lang, generationStatus }) => {
  const [nowSeconds, setNowSeconds] = React.useState<number>(() => Math.floor(Date.now() / 1000));

  React.useEffect(() => {
    if (!generationStatus || !['queued', 'running', 'cancelling'].includes(generationStatus.status)) {
      setNowSeconds(Math.floor(Date.now() / 1000));
      return undefined;
    }
    setNowSeconds(Math.floor(Date.now() / 1000));
    const timer = window.setInterval(() => setNowSeconds(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(timer);
  }, [generationStatus?.created_at, generationStatus?.finished_at, generationStatus?.started_at, generationStatus?.status]);

  if (!generationStatus) return null;

  const progress = Math.max(0, Math.min(generationStatus.progress || 0, 100));
  const elapsedSeconds = Math.max(
    0,
    Math.round(
      ((generationStatus.finished_at || nowSeconds) - (generationStatus.started_at || generationStatus.created_at || nowSeconds))
    )
  );

  const isError = generationStatus.status === 'error';
  const isDone = generationStatus.status === 'completed';

  const borderColor = isError ? 'border-rose-500/30 bg-rose-500/5' : isDone ? 'border-emerald-500/30 bg-emerald-500/5' : 'border-blue-500/30 bg-blue-500/5';
  const barColor = isError ? 'bg-rose-500' : isDone ? 'bg-emerald-500' : 'bg-blue-500';
  const percentColor = isError ? 'text-rose-300' : isDone ? 'text-emerald-300' : 'text-blue-300';

  return (
    <div className={`space-y-3 rounded-xl border p-3 ${borderColor}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="text-[9px] font-bold uppercase tracking-[0.2em] text-slate-500">
            {lang === 'tr' ? 'Uretim Durumu' : 'Generation Status'}
          </div>
          <div className="mt-1 text-xs text-slate-200">{generationStatus.message}</div>
        </div>
        <div className="shrink-0 text-right">
          <div className={`text-lg font-bold ${percentColor}`}>{progress}%</div>
          <div className="text-[9px] text-slate-500 font-mono">{elapsedSeconds}s</div>
        </div>
      </div>

      <div className="h-2 overflow-hidden rounded-full bg-slate-950/70">
        <div className={`h-full rounded-full transition-all duration-500 ${barColor}`} style={{ width: `${progress}%` }} />
      </div>
    </div>
  );
};

export default GenerationProgressCard;

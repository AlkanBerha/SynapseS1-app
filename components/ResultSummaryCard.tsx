import React from 'react';
import { ICONS } from '../constants';
import { formatRouteLabel } from '../lib/generation-helpers';
import type { Language } from '../i18n';
import type { GenerationApiResponse } from '../types';

interface ResultSummaryCardProps {
  lang: Language;
  response: GenerationApiResponse | null;
}

const ResultSummaryCard: React.FC<ResultSummaryCardProps> = ({ lang, response }) => {
  if (!response) return null;

  const data = response.data;
  const warnings = response.warnings || [];
  const routingConfidence = response.meta?.routing_confidence;
  const route = response.meta?.route;
  const candidateCount = Number(response.meta?.candidate_count || 0);
  const actualModel = response.meta?.actual_model || 'auto';
  const secondPassUsed = Boolean(response.meta?.second_pass_used);
  const copy = {
    summary: lang === 'tr' ? 'Uretim Ozeti' : 'Generation Summary',
    output: lang === 'tr' ? 'Cikti' : 'Output',
    downloads: lang === 'tr' ? 'Indirmeler' : 'Downloads',
    routing: lang === 'tr' ? 'Yonlendirme' : 'Routing',
    model: lang === 'tr' ? 'Model' : 'Model',
    structuredOnly: lang === 'tr' ? 'Tek strict pipeline' : 'Single strict pipeline',
    secondPassUsed: lang === 'tr' ? 'Ikinci gecis kullanildi' : 'Second pass used',
    singlePass: lang === 'tr' ? 'Tek gecis korundu' : 'Single pass kept',
    noWarnings: lang === 'tr' ? 'Uyari yok' : 'No warnings',
    warnings: lang === 'tr' ? 'Uyarilar' : 'Warnings',
  };

  return (
    <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/70 p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-[9px] font-bold uppercase tracking-[0.2em] text-slate-500">{copy.summary}</div>
          <div className="mt-1 truncate text-xs leading-snug text-slate-300">{response.message}</div>
        </div>
      </div>

      {data && (
        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2 text-[10px] text-slate-300">
            <div className="mb-1.5 text-[9px] font-bold uppercase tracking-wide text-slate-500">{copy.output}</div>
            <div>{data.engine_used}</div>
            <div>{data.format} · {data.duration.toFixed(1)}s</div>
            <div>{data.parts.length} part{data.parts.length !== 1 ? 's' : ''}</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2 text-[10px] text-slate-300">
            <div className="mb-1.5 text-[9px] font-bold uppercase tracking-wide text-slate-500">{copy.downloads}</div>
            <div className="flex flex-col gap-1">
              {data.download_url && (
                <a href={data.download_url} target="_blank" rel="noreferrer"
                  className="inline-flex items-center gap-1 rounded-lg border border-blue-500/30 bg-blue-600/10 px-2 py-1 text-[10px] font-semibold text-blue-300">
                  {ICONS.Download}{lang === 'tr' ? 'ZIP Indir' : 'Download ZIP'}
                </a>
              )}
              {data.manifest_url && (
                <a href={data.manifest_url} target="_blank" rel="noreferrer"
                  className="rounded-lg border border-slate-700 px-2 py-1 text-center text-[10px] text-slate-300">
                  Manifest
                </a>
              )}
            </div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2 text-[10px] text-slate-300">
            <div className="mb-1.5 text-[9px] font-bold uppercase tracking-wide text-slate-500">{copy.routing}</div>
            <div>{formatRouteLabel(routingConfidence)}</div>
            {route?.reason && <div className="truncate text-slate-400" title={route.reason}>{route.reason}</div>}
            <div>{candidateCount > 0 ? `${candidateCount} candidate${candidateCount !== 1 ? 's' : ''}` : copy.structuredOnly}</div>
            <div>{secondPassUsed ? copy.secondPassUsed : copy.singlePass}</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-2 text-[10px] text-slate-300">
            <div className="mb-1.5 text-[9px] font-bold uppercase tracking-wide text-slate-500">{copy.model}</div>
            <div className="truncate" title={actualModel}>{actualModel}</div>
            <div>{warnings.length > 0 ? `${warnings.length} warning${warnings.length !== 1 ? 's' : ''}` : copy.noWarnings}</div>
          </div>
        </div>
      )}

      {warnings.length > 0 && (
        <div className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-2 text-[10px] text-amber-100">
          <div className="mb-1 text-[9px] font-bold uppercase tracking-wide text-amber-300">{copy.warnings}</div>
          <div className="space-y-0.5">
            {warnings.map((warning) => (
              <div key={warning}>{warning}</div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

export default ResultSummaryCard;

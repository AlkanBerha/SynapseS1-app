import React, { useState } from 'react';
import { humanizeSpecValue } from '../lib/generation-helpers';
import type { Language } from '../i18n';
import type { GenerationApiResponse } from '../types';

interface DesignSpecPanelProps {
  lang: Language;
  response: GenerationApiResponse | null;
}

const DesignSpecPanel: React.FC<DesignSpecPanelProps> = ({ lang, response }) => {
  const [expanded, setExpanded] = useState(false);
  const spec = response?.meta?.design_spec;
  const validation = response?.meta?.validation_report_summary;

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/60">
      <button
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between px-3 py-2 text-left"
        aria-expanded={expanded}
      >
        <span className="text-[9px] font-bold uppercase tracking-[0.2em] text-slate-500">
          {lang === 'tr' ? 'Tasarim Ozeti' : 'Design Spec'}
        </span>
        <span className="text-[10px] text-slate-500" aria-hidden="true">{expanded ? '▲' : '▼'}</span>
      </button>
      {expanded && (
        <div className="space-y-2 border-t border-slate-800 px-3 pb-3 pt-2 text-[10px]">
          {!spec ? (
            <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-3 text-slate-400">
              {lang === 'tr' ? 'Bu üretim için tasarım özeti bulunamadı.' : 'No design specification was returned for this generation.'}
            </div>
          ) : (
            <>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1">
            {([
              [lang === 'tr' ? 'Alan' : 'Domain', humanizeSpecValue(spec.domain)],
              [lang === 'tr' ? 'Nesne' : 'Object', humanizeSpecValue(spec.object_type)],
              [lang === 'tr' ? 'Stil' : 'Style', humanizeSpecValue(spec.style)],
              [lang === 'tr' ? 'Kullanim' : 'Use', spec.primary_use],
            ] as [string, string][]).map(([label, value]) => (
              <div key={label}>
                <div className="text-[9px] uppercase tracking-wide text-slate-600">{label}</div>
                <div className="truncate font-medium text-slate-300" title={value}>{value || '—'}</div>
              </div>
            ))}
          </div>
          <div className="flex gap-3 border-t border-slate-800/60 pt-2">
            <div>
              <div className="text-[9px] uppercase tracking-wide text-slate-600">{lang === 'tr' ? 'Parca' : 'Parts'}</div>
              <div className="font-medium text-slate-300">{spec.assembly?.part_count ?? '—'}</div>
            </div>
            <div>
              <div className="text-[9px] uppercase tracking-wide text-slate-600">{lang === 'tr' ? 'Montaj' : 'Assembly'}</div>
              <div className="font-medium text-slate-300">
                {spec.assembly?.required ? (lang === 'tr' ? 'Gerekli' : 'Required') : (lang === 'tr' ? 'Tek parca' : 'Single')}
              </div>
            </div>
            {validation && (
              <div>
                <div className="text-[9px] uppercase tracking-wide text-slate-600">{lang === 'tr' ? 'Su gec.' : 'Watertight'}</div>
                <div className={`font-medium ${validation.all_watertight ? 'text-emerald-400' : 'text-amber-400'}`}>
                  {validation.all_watertight ? '✓' : '✗'}
                </div>
              </div>
            )}
          </div>
          {validation?.warnings && validation.warnings.length > 0 && (
            <div className="space-y-0.5 border-t border-slate-800/60 pt-2">
              {validation.warnings.slice(0, 3).map((w, i) => (
                <div key={i} className="truncate text-amber-400/80" title={w}>⚠ {w}</div>
              ))}
            </div>
          )}
            </>
          )}
        </div>
      )}
    </div>
  );
};

export default DesignSpecPanel;

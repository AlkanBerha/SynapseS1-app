import React, { useState } from 'react';
import { Language } from '../i18n';
import { Dimensions3D } from '../types';

interface SystemLogProps {
  logs: string[];
  currentDimensions: Dimensions3D | null;
  lang: Language;
}

const SystemLog: React.FC<SystemLogProps> = ({ logs, currentDimensions, lang }) => {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <div className="shrink-0 border-t border-slate-800 bg-black/80 font-mono text-[10px]">
      <div className="flex items-center justify-between px-3 py-1.5">
        <span className="text-[9px] uppercase tracking-widest text-slate-600">
          {lang === 'tr' ? 'Sistem Kaydı' : 'System Log'}
        </span>
        <button
          type="button"
          onClick={() => setCollapsed((v) => !v)}
          aria-label={collapsed ? (lang === 'tr' ? 'Logu Göster' : 'Show Log') : (lang === 'tr' ? 'Logu Gizle' : 'Hide Log')}
          className="text-slate-600 transition-colors hover:text-slate-400"
        >
          {collapsed ? '▼' : '▲'}
        </button>
      </div>
      {!collapsed && (
        <div className="h-32 overflow-y-auto px-3 pb-3 text-slate-400">
          {currentDimensions && (
            <div className="mb-1 text-slate-500">
              {lang === 'tr' ? 'ONIZLEME BOYUTU' : 'VIEWPORT SIZE'}: {currentDimensions.x.toFixed(1)} x {currentDimensions.y.toFixed(1)} x {currentDimensions.z.toFixed(1)} mm
            </div>
          )}
          {logs.map((log, index) => (
            <div
              key={`${index}-${log.slice(0, 20)}`}
              className={
                log.includes('[ERR]')
                  ? 'text-rose-400'
                  : log.includes('[SUCCESS]')
                    ? 'text-emerald-400'
                    : log.includes('[CMD]')
                      ? 'text-blue-400'
                      : 'text-slate-400'
              }
            >
              {log}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

export default SystemLog;

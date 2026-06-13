import React, { useCallback, useMemo, useState } from 'react';
import { ICONS } from '../constants';
import { Language } from '../i18n';
import { TrellisSidecarStatus } from '../types';
import { translations } from '../i18n';

const MODEL_ID = 'trellis_text_4gb';

interface AIControlPanelProps {
  onGenerate: (prompt: string, modelId: string) => void;
  onRefreshStatus?: () => void;
  isGenerating: boolean;
  lang: Language;
  prompt: string;
  setPrompt: (value: string) => void;
  backendConnected: boolean;
  /** True while the very first /status poll is still in-flight. Suppresses false "offline" flash. */
  isInitializing?: boolean;
  trellisStatus?: TrellisSidecarStatus | null;
  promptHistory: string[];
  onPromptHistoryNavigate?: (prompt: string) => void;
}

const AIControlPanel: React.FC<AIControlPanelProps> = ({
  onGenerate,
  onRefreshStatus,
  isGenerating,
  lang,
  prompt,
  setPrompt,
  backendConnected,
  isInitializing = false,
  trellisStatus,
  promptHistory,
  onPromptHistoryNavigate,
}) => {
  const t = translations[lang];
  const [historyIndex, setHistoryIndex] = useState(-1);

  const handlePromptKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (promptHistory.length === 0) return;
      const el = e.currentTarget;
      if (e.key === 'ArrowUp' && el.selectionStart === 0) {
        e.preventDefault();
        const nextIndex = Math.min(historyIndex + 1, promptHistory.length - 1);
        setHistoryIndex(nextIndex);
        onPromptHistoryNavigate?.(promptHistory[nextIndex]);
      } else if (e.key === 'ArrowDown' && el.selectionStart === el.value.length) {
        e.preventDefault();
        if (historyIndex <= 0) {
          setHistoryIndex(-1);
          onPromptHistoryNavigate?.('');
        } else {
          const nextIndex = historyIndex - 1;
          setHistoryIndex(nextIndex);
          onPromptHistoryNavigate?.(promptHistory[nextIndex]);
        }
      } else if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') {
        setHistoryIndex(-1);
      }
    },
    [historyIndex, promptHistory, onPromptHistoryNavigate]
  );
  const generateDisabled = useMemo(() => {
    const runtimeUnavailable = trellisStatus?.available === false;
    return isGenerating || !backendConnected || !prompt.trim() || runtimeUnavailable;
  }, [backendConnected, isGenerating, prompt, trellisStatus?.available]);

  const disabledReason = useMemo(() => {
    if (isGenerating) {
      return lang === 'tr' ? 'Uretim devam ediyor...' : 'Generation is already running...';
    }
    if (!backendConnected && !isInitializing) {
      return lang === 'tr' ? 'Backend baglantisi yok. Sunucu ayaga kalkmali.' : 'Backend is offline. Start the local server first.';
    }
    if (!prompt.trim()) {
      return lang === 'tr' ? 'Once bir uretim komutu girin.' : 'Enter a generation prompt first.';
    }
    if (trellisStatus?.available === false) {
      return lang === 'tr'
        ? 'TRELLIS sidecar hazir degil.'
        : 'The TRELLIS sidecar is not ready.';
    }
    return null;
  }, [backendConnected, isGenerating, isInitializing, lang, prompt, trellisStatus?.available]);

  const promptStatusLabel = useMemo(() => {
    if (!backendConnected) {
      return isInitializing ? 'CONNECTING...' : 'BACKEND OFFLINE';
    }
    if (trellisStatus?.available === false) {
      return lang === 'tr' ? 'TRELLIS GEREKLI' : 'TRELLIS REQUIRED';
    }
    return lang === 'tr' ? 'TRELLIS READY' : 'TRELLIS READY';
  }, [backendConnected, isInitializing, lang, trellisStatus?.available]);

  return (
    <div className="space-y-5 pb-4">

      {trellisStatus && (
        <div className={`rounded-lg border px-3 py-2 font-mono text-[10px] ${
          trellisStatus.available
            ? 'border-cyan-500/20 bg-cyan-500/5 text-cyan-300'
            : 'border-amber-500/20 bg-amber-500/5 text-amber-300'
        }`}>
          <div className="flex items-center gap-2">
            <span>{trellisStatus.available ? 'TRELLIS READY' : 'TRELLIS OFFLINE'}</span>
            {trellisStatus.actual_model && (
              <span className="truncate text-slate-500" title={trellisStatus.actual_model}>
                {trellisStatus.actual_model}
              </span>
            )}
          </div>
        </div>
      )}

      {backendConnected && trellisStatus?.available === false && (
        <div className="rounded-xl border border-cyan-500/30 bg-cyan-500/5 p-3 text-[10px] text-cyan-100">
          <div className="font-bold uppercase tracking-wide text-cyan-300">
            {lang === 'tr' ? 'TRELLIS Bekleniyor' : 'Waiting For TRELLIS'}
          </div>
          <p className="mt-1 leading-relaxed text-cyan-100/90">
            {lang === 'tr'
              ? 'Seçili text-to-3D modeli yerel TRELLIS sidecar servisini bekliyor.'
              : 'The selected text-to-3D model is waiting for the local TRELLIS sidecar service.'}
          </p>
          <div className="mt-2 rounded-lg border border-cyan-400/20 bg-slate-950/60 px-2 py-1 font-mono text-[10px] text-cyan-200">
            INSTALL.bat
          </div>
          <div className="mt-2 rounded-lg border border-cyan-400/20 bg-slate-950/60 px-2 py-1 font-mono text-[10px] text-cyan-200">
            LAUNCH.bat
          </div>
          {trellisStatus?.error && (
            <div className="mt-2 text-[9px] text-cyan-200/80">{trellisStatus.error}</div>
          )}
          {onRefreshStatus && (
            <button
              type="button"
              onClick={() => void onRefreshStatus()}
              className="mt-2 rounded-lg border border-cyan-400/30 px-2 py-1 font-semibold text-cyan-200 transition-colors hover:bg-cyan-500/10"
            >
              {lang === 'tr' ? 'Durumu Yenile' : 'Refresh Status'}
            </button>
          )}
        </div>
      )}

      {/* Prompt */}
      <section>
        <label htmlFor="generation-prompt" className="text-[11px] font-bold text-slate-500 uppercase mb-2 block">
          {t.ai_panel.prompt_label}
        </label>
        <div className="relative">
          <textarea
            id="generation-prompt"
            value={prompt}
            onChange={(e) => { setPrompt(e.target.value); setHistoryIndex(-1); }}
            onKeyDown={handlePromptKeyDown}
            disabled={isGenerating}
            placeholder={t.ai_panel.prompt_placeholder}
            aria-label={t.ai_panel.prompt_label}
            aria-multiline="true"
            maxLength={2000}
            className="w-full h-28 bg-slate-950 border border-slate-800 rounded-xl p-3 pb-7 text-sm text-slate-200 focus:border-blue-500 outline-none focus-visible:ring-2 focus-visible:ring-blue-500 resize-none transition-all placeholder:text-slate-700 disabled:opacity-50"
          />
          <div className="absolute bottom-2 left-3 right-3 flex items-center justify-between pointer-events-none">
            <span className="text-[10px] text-slate-600 font-mono">{promptStatusLabel}</span>
            <span className={`text-[10px] font-mono tabular-nums ${prompt.length > 1800 ? 'text-amber-500' : 'text-slate-600'}`}>
              {prompt.length}/2000
            </span>
          </div>
        </div>
      </section>

      {/* Pipeline Info */}
      <section className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
        <div className="mb-1 flex items-center justify-between">
          <span className="text-[10px] font-bold uppercase tracking-[0.18em] text-slate-500">
            {lang === 'tr' ? 'Pipeline' : 'Pipeline'}
          </span>
          <span className="rounded-full border px-2 py-0.5 text-[9px] font-bold border-cyan-500/30 bg-cyan-500/10 text-cyan-300">
            TRELLIS TEXT
          </span>
        </div>
        <div className="text-[10px] leading-relaxed text-slate-400">
          {lang === 'tr'
            ? 'Saf text-conditioned TRELLIS hattı Docker sidecar içinde textured GLB üretir, host ise printable mesh türevlerini paketler.'
            : 'The pure text-conditioned TRELLIS pipeline runs inside the Docker sidecar, produces a textured GLB, and the host packages printable mesh derivatives.'}
        </div>
      </section>

      {/* Generate */}
      <section className="space-y-3">
        <button
          onClick={() => onGenerate(prompt, MODEL_ID)}
          disabled={generateDisabled}
          aria-label={lang === 'tr' ? '3D model oluştur' : 'Generate 3D model'}
          aria-busy={isGenerating}
          className={`w-full py-4 rounded-xl font-bold flex items-center justify-center gap-2 shadow-lg shadow-blue-900/20 active:scale-95 transition-all outline-none focus-visible:ring-2 focus-visible:ring-blue-500 ${
            generateDisabled
              ? 'bg-slate-800 text-slate-500 cursor-not-allowed'
              : 'bg-blue-600 hover:bg-blue-500 text-white'
          }`}
        >
          {isGenerating ? (
            <span className="flex items-center gap-2">
              <span className="w-4 h-4 border-2 border-white/20 border-t-white rounded-full animate-spin" />
              {lang === 'tr' ? 'İŞLENİYOR...' : 'PROCESSING...'}
            </span>
          ) : (
            <>{ICONS.Play} {t.ai_panel.generate_btn}</>
          )}
        </button>

        {generateDisabled && disabledReason && (
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-center text-[10px] leading-relaxed text-slate-400">
            {disabledReason}
          </div>
        )}
      </section>

    </div>
  );
};

export default AIControlPanel;

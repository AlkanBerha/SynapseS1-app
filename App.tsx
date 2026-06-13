import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import AIControlPanel from './components/AIControlPanel';
import SystemLog from './components/SystemLog';
import Toaster from './components/Toaster';

const DesignSpecPanel = lazy(() => import('./components/DesignSpecPanel'));
const GenerationProgressCard = lazy(() => import('./components/GenerationProgressCard'));
const HistoryPanel = lazy(() => import('./components/HistoryPanel'));
const MeshEditorPanel = lazy(() => import('./components/MeshEditorPanel'));
const ResultSummaryCard = lazy(() => import('./components/ResultSummaryCard'));
const Viewport3D = lazy(() => import('./components/Viewport3D'));
import { ICONS } from './constants';
import { useGeneration } from './hooks/useGeneration';
import { useKeyboardShortcuts } from './hooks/useKeyboardShortcuts';
import { useSystemStatus } from './hooks/useSystemStatus';
import { useToast } from './hooks/useToast';
import { buildGenerationRequest } from './generation-request.js';
import { useAppStore } from './store/appStore';
import type { Dimensions3D, GenerationApiData, GenerationPart, ResultArtifactSelection } from './types';
import type { HistoryEntry } from './store/appStore';

type ResultTab = 'summary' | 'spec' | 'tools';
type PreviewFormat = 'scene' | 'ply' | 'stl';

type ArtifactSelectionState = ResultArtifactSelection & {
  previewMeshUrl: string | null;
  stlUrl: string | null;
};

const EMPTY_ARTIFACT_SELECTION: ArtifactSelectionState = {
  selectedArtifactId: null,
  selectedPartId: null,
  artifactOriginalDimensions: null,
  artifactPreviewDimensions: null,
  previewMeshUrl: null,
  stlUrl: null,
};

const buildAssemblySelection = (data: GenerationApiData): ArtifactSelectionState => ({
  selectedArtifactId: data.default_artifact_id || null,
  selectedPartId: null,
  artifactOriginalDimensions: null,
  artifactPreviewDimensions: null,
  previewMeshUrl: data.preview_ply_url || (!data.scene_url && data.format === 'ply' ? data.file_url || null : null),
  stlUrl: data.stl_url || null,
});

const buildPartSelection = (part: GenerationPart, fallbackPreviewMeshUrl: string | null = null): ArtifactSelectionState => ({
  selectedArtifactId: part.artifact_id,
  selectedPartId: part.id || null,
  artifactOriginalDimensions: part.dimensions_mm || null,
  artifactPreviewDimensions: null,
  previewMeshUrl: part.preview_mesh_url || fallbackPreviewMeshUrl,
  stlUrl: part.stl_url || null,
});

const getAvailablePreviewFormats = (
  selection: ArtifactSelectionState,
  data: GenerationApiData | null | undefined,
  historySceneUrl?: string | null
): PreviewFormat[] => {
  const formats: PreviewFormat[] = [];
  if (!selection.selectedPartId && (data?.scene_url || historySceneUrl)) {
    formats.push('scene');
  }
  if (selection.previewMeshUrl) {
    formats.push('ply');
  }
  if (selection.stlUrl) {
    formats.push('stl');
  }
  return formats;
};

const getDefaultPreviewFormat = (formats: PreviewFormat[]): PreviewFormat => {
  if (formats.includes('scene')) return 'scene';
  if (formats.includes('ply')) return 'ply';
  return 'stl';
};

const App: React.FC = () => {
  const lang = useAppStore((s) => s.lang);
  const setLang = useAppStore((s) => s.setLang);
  const prompt = useAppStore((s) => s.prompt);
  const setPrompt = useAppStore((s) => s.setPrompt);
  const guide = useAppStore((s) => s.guide);
  const logs = useAppStore((s) => s.logs);
  const pushLog = useAppStore((s) => s.pushLog);
  const currentDimensions = useAppStore((s) => s.currentDimensions);
  const setCurrentDimensions = useAppStore((s) => s.setCurrentDimensions);
  const pushHistory = useAppStore((s) => s.pushHistory);
  const pushPromptHistory = useAppStore((s) => s.pushPromptHistory);
  const promptHistory = useAppStore((s) => s.promptHistory);

  const { backendConnected, engineStatus, error: statusError, isInitializing, models, trellisStatus, refresh, sysStats } = useSystemStatus();
  const { response, isGenerating, generate, generationStatus, cancelGeneration, resetStatus } = useGeneration();
  const { toasts, showToast, dismissToast } = useToast();

  const previousBackendConnected = useRef<boolean | null>(null);
  const previousStatusError = useRef<string | null>(null);
  const previousProgressEvent = useRef<string | null>(null);
  const [activeResultTab, setActiveResultTab] = useState<ResultTab>('summary');
  const [artifactSelection, setArtifactSelection] = useState<ArtifactSelectionState>(EMPTY_ARTIFACT_SELECTION);
  const [activePreviewFormat, setActivePreviewFormat] = useState<PreviewFormat>('scene');
  const [restoredHistoryEntry, setRestoredHistoryEntry] = useState<HistoryEntry | null>(null);

  const activeArtifactIdForTools = response?.data?.parts?.length
    ? (artifactSelection.selectedPartId ? artifactSelection.selectedArtifactId : null)
    : artifactSelection.selectedArtifactId;
  const effectiveQualityMode = 'fast';

  useEffect(() => {
    if (previousBackendConnected.current === null) {
      previousBackendConnected.current = backendConnected;
      if (backendConnected) pushLog('[SYS] Backend baglantisi kuruldu.');
      return;
    }
    if (previousBackendConnected.current !== backendConnected) {
      pushLog(backendConnected ? '[SYS] Backend baglantisi kuruldu.' : '[ERR] Backend baglantisi kesildi.');
      previousBackendConnected.current = backendConnected;
    }
  }, [backendConnected, pushLog]);

  useEffect(() => {
    if (statusError && previousStatusError.current !== statusError) {
      pushLog(`[ERR] ${statusError}`);
      previousStatusError.current = statusError;
    }
    if (!statusError) previousStatusError.current = null;
  }, [pushLog, statusError]);

  useEffect(() => {
    const latestEvent = generationStatus?.events?.[generationStatus.events.length - 1];
    if (!latestEvent) return;
    const signature = `${latestEvent.stage}:${latestEvent.progress}:${latestEvent.created_at}`;
    if (previousProgressEvent.current === signature) return;
    previousProgressEvent.current = signature;
    pushLog(`[JOB ${latestEvent.progress}%] ${latestEvent.message}`);
  }, [generationStatus, pushLog]);

  useEffect(() => {
    if (!response?.data) {
      setArtifactSelection(EMPTY_ARTIFACT_SELECTION);
      setActivePreviewFormat('scene');
      return;
    }

    // A real generation result arrived — discard any history-restored entry.
    setRestoredHistoryEntry(null);
    setActiveResultTab('summary');
    if (response.data.scene_url) {
      setArtifactSelection(buildAssemblySelection(response.data));
      return;
    }
    if (response.data.parts.length > 0) {
      const singlePartFallbackPreview =
        response.data.parts.length === 1
          ? response.data.preview_ply_url || (!response.data.scene_url && response.data.format === 'ply' ? response.data.file_url || null : null)
          : null;
      setArtifactSelection(buildPartSelection(response.data.parts[0], singlePartFallbackPreview));
      return;
    }
    setArtifactSelection(buildAssemblySelection(response.data));
  }, [response]);

  const availablePreviewFormats = useMemo(
    () => getAvailablePreviewFormats(artifactSelection, response?.data, restoredHistoryEntry?.sceneUrl),
    [artifactSelection, response?.data, restoredHistoryEntry?.sceneUrl]
  );

  useEffect(() => {
    if (availablePreviewFormats.length === 0) {
      setActivePreviewFormat('scene');
      return;
    }
    setActivePreviewFormat((previousFormat) =>
      availablePreviewFormats.includes(previousFormat)
        ? previousFormat
        : getDefaultPreviewFormat(availablePreviewFormats)
    );
  }, [availablePreviewFormats]);

  const handleGenerate = useCallback(
    async (nextPrompt: string, modelId: string) => {
      if (!backendConnected) {
        pushLog('[ERR] Backend cevrimdisi, uretim yapilamaz.');
        showToast(lang === 'tr' ? 'Backend çevrimdışı — önce sunucuyu başlatın.' : 'Backend is offline — start the local server first.', 'error');
        return;
      }
      pushLog(`[CMD] Is baslatiliyor (${effectiveQualityMode.toUpperCase()}): ${nextPrompt.substring(0, 30)}...`);
      try {
        const payload = await generate(buildGenerationRequest({
          prompt: nextPrompt,
          modelId,
          qualityMode: effectiveQualityMode,
          guide,
          outputMode: 'scene',
        }));
        if (payload) {
          pushLog(payload.message || (payload.ok ? '[SUCCESS] Uretim tamamlandi.' : '[ERR] Uretim basarisiz.'));
          if (payload.ok) showToast(lang === 'tr' ? 'Model başarıyla oluşturuldu!' : 'Model generated successfully!', 'success');
          else showToast(payload.message || (lang === 'tr' ? 'Üretim başarısız oldu.' : 'Generation failed.'), 'warning');
          pushPromptHistory(nextPrompt);
          pushHistory({
            id: payload.data?.generation_id ?? `gen-${Date.now()}`,
            prompt: nextPrompt,
            qualityMode: effectiveQualityMode,
            timestamp: Date.now(),
            previewMeshUrl: payload.data?.preview_ply_url ?? null,
            stlUrl: payload.data?.stl_url ?? null,
            sceneUrl: payload.data?.scene_url ?? null,
            duration: payload.data?.duration ?? 0,
            ok: payload.ok,
          });
        }
      } catch (error) {
        const msg = error instanceof Error ? error.message : String(error);
        pushLog(`[ERR] ${msg}`);
        showToast(msg, 'error');
      }
    },
    [backendConnected, effectiveQualityMode, generate, guide, lang, pushLog, showToast]
  );

  const handleLoadHistory = useCallback((entry: HistoryEntry) => {
    // Restore the prompt so left panel reflects the loaded generation.
    setPrompt(entry.prompt);
    // Clear a stale cancelled/errored progress card so it doesn't conflict with
    // the restored result view.
    resetStatus();
    // Track the history entry so SCENE preview and format switching work even
    // when `response` is from a different generation or is null.
    setRestoredHistoryEntry(entry);
    setArtifactSelection({
      selectedArtifactId: entry.id,
      selectedPartId: null,
      artifactOriginalDimensions: null,
      artifactPreviewDimensions: null,
      previewMeshUrl: entry.previewMeshUrl,
      stlUrl: entry.stlUrl,
    });
    if (entry.sceneUrl) {
      setActivePreviewFormat('scene');
    } else if (entry.previewMeshUrl) {
      setActivePreviewFormat('ply');
    } else if (entry.stlUrl) {
      setActivePreviewFormat('stl');
    }
  }, [resetStatus, setPrompt]);

  const handleSelectAssemblyView = useCallback(() => {
    if (!response?.data) return;
    setArtifactSelection(buildAssemblySelection(response.data));
  }, [response]);

  const handleSelectPart = useCallback((part: GenerationPart) => {
    const singlePartFallbackPreview =
      response?.data?.parts.length === 1
        ? response.data.preview_ply_url || (!response.data.scene_url && response.data.format === 'ply' ? response.data.file_url || null : null)
        : null;
    setArtifactSelection(buildPartSelection(part, singlePartFallbackPreview));
  }, [response]);

  useKeyboardShortcuts({
    isGenerating,
    onGenerate: () => handleGenerate(prompt, 'trellis_text_4gb'),
    onCancelGeneration: cancelGeneration,
    onToggleLanguage: () => setLang(lang === 'en' ? 'tr' : 'en'),
  });

  const sceneUrl =
    activePreviewFormat === 'scene' && artifactSelection.selectedPartId === null
      ? response?.data?.scene_url || restoredHistoryEntry?.sceneUrl || null
      : null;
  const modelUrl =
    activePreviewFormat === 'ply'
      ? artifactSelection.previewMeshUrl
      : activePreviewFormat === 'stl'
        ? artifactSelection.stlUrl
        : null;
  const hasResultTabs = Boolean(response?.data);
  const hasAssemblyView = Boolean(
    response?.data && (response.data.scene_url || response.data.preview_ply_url || response.data.stl_url || response.data.file_url)
  );
  const resultTabs: Array<{ id: ResultTab; label: string }> = [
    { id: 'summary', label: lang === 'tr' ? 'Ozet' : 'Summary' },
    { id: 'spec', label: 'Spec' },
    { id: 'tools', label: lang === 'tr' ? 'Araçlar' : 'Tools' },
  ];

  const handleViewportDimensions = useCallback((dims: { sizeMM: Dimensions3D } | null) => {
    const previewDimensions = dims ? dims.sizeMM : null;
    setCurrentDimensions(previewDimensions);
    setArtifactSelection((previousState) => ({
      ...previousState,
      artifactPreviewDimensions: previewDimensions,
      artifactOriginalDimensions:
        previousState.artifactOriginalDimensions ||
        (previousState.selectedPartId && dims ? dims.sizeMM : previousState.artifactOriginalDimensions),
    }));
  }, [setCurrentDimensions]);

  return (
    <div className="flex h-screen w-screen select-none overflow-hidden bg-slate-950 text-slate-200">
      <nav className="z-50 flex w-16 shrink-0 flex-col items-center border-r border-slate-800 bg-slate-900 py-6">
        <div className="mb-8 text-xl font-bold tracking-tighter text-blue-500">S1</div>
        <div className="flex flex-col gap-6">
          <button className="rounded-xl bg-blue-600 p-3 text-white" aria-label={lang === 'tr' ? 'AI Uretici' : 'AI Generator'}>{ICONS.Zap}</button>
        </div>
        <div className="mt-auto">
          <button
            onClick={() => setLang(lang === 'en' ? 'tr' : 'en')}
            className="flex h-10 w-10 items-center justify-center rounded-full bg-slate-800 text-[10px] font-bold transition-colors hover:bg-slate-700"
            aria-label={lang === 'tr' ? 'Dili degistir' : 'Switch language'}
          >
            {lang.toUpperCase()}
          </button>
        </div>
      </nav>

      <aside className="flex w-80 shrink-0 flex-col border-r border-slate-800 bg-slate-900/50 backdrop-blur-xl">
        <header className="flex shrink-0 items-center justify-between border-b border-slate-800 p-4">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-slate-200">{lang === 'tr' ? 'SISTEM DURUMU' : 'SYSTEM STATUS'}</h2>
          <div
            className={`h-2 w-2 rounded-full ${isInitializing ? 'bg-slate-500 animate-pulse' : backendConnected ? 'bg-emerald-500' : 'bg-rose-500'}`}
            title={isInitializing ? (lang === 'tr' ? 'Baglaniyor...' : 'Connecting...') : backendConnected ? (lang === 'tr' ? 'Backend baglandi' : 'Backend connected') : (lang === 'tr' ? 'Backend cevrimdisi' : 'Backend offline')}
            aria-label={isInitializing ? (lang === 'tr' ? 'Baglaniyor...' : 'Connecting...') : backendConnected ? (lang === 'tr' ? 'Backend baglandi' : 'Backend connected') : (lang === 'tr' ? 'Backend offline' : 'Backend offline')}
          />
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          <AIControlPanel
            lang={lang}
            onGenerate={handleGenerate}
            onRefreshStatus={refresh}
            isGenerating={isGenerating}
            prompt={prompt}
            setPrompt={setPrompt}
            backendConnected={backendConnected}
            isInitializing={isInitializing}
            trellisStatus={trellisStatus}
            promptHistory={promptHistory}
            onPromptHistoryNavigate={setPrompt}
          />
          <Suspense fallback={null}>
            <GenerationProgressCard lang={lang} generationStatus={generationStatus} selectedModelName="TRELLIS 4GB Optimized" />
            <HistoryPanel lang={lang} onLoad={handleLoadHistory} />
            {hasResultTabs && response?.data && (
              <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/50">
                <div className="flex items-center justify-between border-b border-slate-800/50 px-3 py-1.5 font-mono text-[10px] text-slate-500">
                  <span>{response.data.duration.toFixed(1)}s</span>
                  {artifactSelection.artifactOriginalDimensions && (
                    <span>
                      {artifactSelection.artifactOriginalDimensions.x.toFixed(0)}×{artifactSelection.artifactOriginalDimensions.y.toFixed(0)}×{artifactSelection.artifactOriginalDimensions.z.toFixed(0)} mm
                    </span>
                  )}
                </div>
                {response.data.parts.length > 1 && (
                  <div className="flex flex-wrap gap-1 border-b border-slate-800 bg-slate-950/30 px-3 py-2">
                    {hasAssemblyView && (
                      <button
                        type="button"
                        onClick={handleSelectAssemblyView}
                        className={`rounded px-2 py-1 text-[10px] font-semibold transition-colors ${
                          artifactSelection.selectedPartId === null
                            ? 'bg-blue-600 text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        {lang === 'tr' ? 'Tümü' : 'All'}
                      </button>
                    )}
                    {response.data.parts.map((part) => (
                      <button
                        key={part.artifact_id}
                        type="button"
                        onClick={() => handleSelectPart(part)}
                        className={`rounded px-2 py-1 text-[10px] font-semibold transition-colors ${
                          artifactSelection.selectedArtifactId === part.artifact_id
                            ? 'bg-blue-600 text-white'
                            : 'text-slate-400 hover:text-slate-200'
                        }`}
                      >
                        {part.name}
                      </button>
                    ))}
                  </div>
                )}
                <div className="flex border-b border-slate-800 bg-slate-950/40 p-1">
                  {resultTabs.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setActiveResultTab(tab.id)}
                      className={`flex-1 rounded-lg px-3 py-2 text-[10px] font-bold uppercase tracking-wide transition-colors ${
                        activeResultTab === tab.id
                          ? 'bg-blue-600 text-white'
                          : 'text-slate-400 hover:bg-slate-800/70 hover:text-slate-200'
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
                <div className="p-3">
                  {activeResultTab === 'summary' && (
                    <ResultSummaryCard lang={lang} response={response} />
                  )}
                  {activeResultTab === 'spec' && (
                    <DesignSpecPanel lang={lang} response={response} />
                  )}
                  {activeResultTab === 'tools' && (
                    <MeshEditorPanel
                      lang={lang}
                      generationId={response.data.generation_id}
                      artifactId={activeArtifactIdForTools}
                      stlUrl={artifactSelection.stlUrl}
                      onArtifactChange={({ artifactId, previewUrl: nextPreviewUrl, stlUrl, originalDimensions }) =>
                        setArtifactSelection((previousState) => ({
                          ...previousState,
                          selectedArtifactId: artifactId,
                          previewMeshUrl: nextPreviewUrl,
                          stlUrl,
                          artifactOriginalDimensions: originalDimensions ?? previousState.artifactOriginalDimensions,
                          artifactPreviewDimensions: null,
                        }))}
                    />
                  )}
                </div>
              </div>
            )}
          </Suspense>
        </div>

        <footer className="shrink-0 space-y-1 border-t border-slate-800 bg-slate-900 p-3 font-mono text-[10px]">
          <div className="flex justify-between text-slate-400">
            <span>{lang === 'tr' ? 'MOTOR:' : 'ENGINE:'}</span>
            <span className={engineStatus.state === 'ready' ? 'text-emerald-500' : 'text-amber-400'}>{engineStatus.state}</span>
          </div>
          <div className="flex justify-between text-slate-400">
            <span>{lang === 'tr' ? 'CPU YUKU:' : 'CPU LOAD:'}</span>
            <span className={sysStats.cpu_percent > 80 ? 'text-rose-500' : 'text-emerald-500'}>{sysStats.cpu_percent}%</span>
          </div>
          <div className="flex justify-between text-slate-400">
            <span>{lang === 'tr' ? 'RAM KULLANIMI:' : 'RAM USAGE:'}</span>
            <span>{sysStats.ram_used}/{sysStats.ram_total} GB</span>
          </div>
          <div className="flex justify-between text-slate-400">
            <span>{lang === 'tr' ? 'GPU' : 'GPU'} ({sysStats.gpu_name.length > 12 ? `${sysStats.gpu_name.substring(0, 12)}...` : sysStats.gpu_name}):</span>
            <span className="text-blue-400">{sysStats.vram_used}/{sysStats.vram_total} GB</span>
          </div>
          {isGenerating && (
            <div className="mt-1 text-center font-bold text-blue-400">
              {lang === 'tr' ? 'OLUSTURULUYOR...' : 'GENERATING...'} {generationStatus?.progress ?? 0}% {generationStatus?.stage ? `· ${generationStatus.stage}` : ''}
            </div>
          )}
        </footer>
      </aside>

      <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden bg-slate-950">
        <div className="relative min-h-0 flex-1">
          <Suspense fallback={
            <div className="flex h-full items-center justify-center bg-slate-950">
              <div className="animate-pulse text-[10px] font-mono uppercase tracking-widest text-slate-600">
                {lang === 'tr' ? 'Viewport Yukleniyor...' : 'Loading Viewport...'}
              </div>
            </div>
          }>
            <Viewport3D
              lang={lang}
              sceneUrl={sceneUrl}
              modelUrl={modelUrl}
              onDimensionsChange={handleViewportDimensions}
              availablePreviewFormats={availablePreviewFormats}
              activePreviewFormat={activePreviewFormat}
              onPreviewFormatChange={setActivePreviewFormat}
              stlUrl={artifactSelection.stlUrl}
            />
          </Suspense>
        </div>
        <SystemLog lang={lang} logs={logs} currentDimensions={currentDimensions} />
      </main>

      <Toaster toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
};

export default App;

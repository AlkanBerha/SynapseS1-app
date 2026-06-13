import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { DEFAULT_GENERATION_GUIDE } from '../generation-request.js';
import type { GenerationGuide } from '../types';

export interface HistoryEntry {
  id: string;
  prompt: string;
  qualityMode: string;
  timestamp: number;
  previewMeshUrl: string | null;
  stlUrl: string | null;
  sceneUrl: string | null;
  duration: number;
  ok: boolean;
}

const MAX_HISTORY = 10;
const MAX_PROMPT_HISTORY = 20;

interface SettingsSlice {
  lang: 'tr' | 'en';
  guide: GenerationGuide;
  setLang: (lang: 'tr' | 'en') => void;
}

interface UISlice {
  prompt: string;
  currentDimensions: { x: number; y: number; z: number } | null;
  logs: string[];
  setPrompt: (prompt: string) => void;
  setCurrentDimensions: (dims: { x: number; y: number; z: number } | null) => void;
  pushLog: (message: string) => void;
}

interface HistorySlice {
  history: HistoryEntry[];
  promptHistory: string[];
  pushHistory: (entry: HistoryEntry) => void;
  clearHistory: () => void;
  pushPromptHistory: (prompt: string) => void;
}

type AppStore = SettingsSlice & UISlice & HistorySlice;

export const useAppStore = create<AppStore>()(
  persist(
    (set) => ({
      lang: 'tr',
      guide: { ...DEFAULT_GENERATION_GUIDE },

      setLang: (lang) => set({ lang }),

      prompt: '',
      currentDimensions: null,
      logs: ['[INFO] SynapseS1 Professional baslatiliyor...'],

      setPrompt: (prompt) => set({ prompt }),
      setCurrentDimensions: (currentDimensions) => set({ currentDimensions }),
      pushLog: (message) =>
        set((state) => {
          const stamp = new Date().toLocaleTimeString('tr-TR', { hour12: false });
          return { logs: [...state.logs.slice(-15), `[${stamp}] ${message}`] };
        }),

      history: [],
      promptHistory: [],

      pushHistory: (entry) =>
        set((state) => ({
          history: [entry, ...state.history].slice(0, MAX_HISTORY),
        })),

      clearHistory: () => set({ history: [] }),

      pushPromptHistory: (prompt) =>
        set((state) => {
          const trimmed = prompt.trim();
          if (!trimmed) return {};
          const deduped = [trimmed, ...state.promptHistory.filter((p) => p !== trimmed)];
          return { promptHistory: deduped.slice(0, MAX_PROMPT_HISTORY) };
        }),
    }),
    {
      name: 'synapses1-settings',
      partialize: (state) => ({
        lang: state.lang,
        guide: state.guide,
        history: state.history,
        promptHistory: state.promptHistory,
      }),
    }
  )
);

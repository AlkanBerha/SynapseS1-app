import { useEffect } from 'react';

interface ShortcutHandlers {
  isGenerating: boolean;
  onGenerate: () => void;
  onCancelGeneration?: () => void;
  onToggleLanguage: () => void;
}

export function useKeyboardShortcuts({
  isGenerating,
  onGenerate,
  onCancelGeneration,
  onToggleLanguage,
}: ShortcutHandlers) {
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      const isTyping = tag === 'TEXTAREA' || tag === 'INPUT' || tag === 'SELECT';

      // Ctrl+Enter — generate (works even from textarea)
      if (e.ctrlKey && e.key === 'Enter') {
        e.preventDefault();
        if (!isGenerating) onGenerate();
        return;
      }

      // Escape — cancel generation
      if (e.key === 'Escape' && isGenerating) {
        e.preventDefault();
        onCancelGeneration?.();
        return;
      }

      // Skip shortcuts when user is typing in a field
      if (isTyping) return;

      // Ctrl+L — toggle language
      if (e.ctrlKey && e.key === 'l') {
        e.preventDefault();
        onToggleLanguage();
      }
    };

    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [isGenerating, onCancelGeneration, onGenerate, onToggleLanguage]);
}

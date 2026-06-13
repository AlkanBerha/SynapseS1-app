import React from 'react';
import type { Toast, ToastType } from '../hooks/useToast';

interface ToasterProps {
  toasts: Toast[];
  onDismiss: (id: string) => void;
}

const TYPE_STYLES: Record<ToastType, string> = {
  success: 'bg-emerald-900/90 border-emerald-600 text-emerald-100',
  error:   'bg-rose-900/90 border-rose-600 text-rose-100',
  warning: 'bg-amber-900/90 border-amber-600 text-amber-100',
  info:    'bg-slate-800/90 border-slate-600 text-slate-100',
};

const TYPE_ICONS: Record<ToastType, string> = {
  success: '✓',
  error:   '✗',
  warning: '⚠',
  info:    'ℹ',
};

const Toaster: React.FC<ToasterProps> = ({ toasts, onDismiss }) => {
  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 pointer-events-none"
      aria-live="polite"
      aria-label="Notifications"
    >
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={`pointer-events-auto flex items-start gap-3 px-4 py-3 rounded-xl border shadow-xl backdrop-blur-sm text-[11px] max-w-xs transition-all ${TYPE_STYLES[toast.type]}`}
          role="alert"
        >
          <span className="font-bold text-sm leading-none mt-0.5" aria-hidden="true">
            {TYPE_ICONS[toast.type]}
          </span>
          <span className="flex-1 leading-relaxed">{toast.message}</span>
          <button
            onClick={() => onDismiss(toast.id)}
            className="ml-1 opacity-60 hover:opacity-100 transition-opacity text-sm leading-none"
            aria-label="Dismiss notification"
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
};

export default Toaster;

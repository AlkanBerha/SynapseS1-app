export const humanizeSpecValue = (value?: string) => {
  const normalized = String(value || '').trim();
  if (!normalized) return '—';
  return normalized.replace(/_/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase());
};

export const humanizeCheckKey = (value: string) =>
  value.replace(/_/g, ' ').replace(/\b\w/g, (char) => char.toUpperCase());

export const formatRouteLabel = (route?: string) => {
  switch (route) {
    case 'ai_dsl': return 'AI DSL CAD';
    case 'structured': return 'Structured CAD';
    case 'hybrid': return 'Hybrid';
    case 'generic_llm': return 'Generic LLM';
    default: return humanizeSpecValue(route);
  }
};

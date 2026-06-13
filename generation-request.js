export const DEFAULT_GENERATION_GUIDE = Object.freeze({
  category: 'auto',
  use_case: '',
  style: '',
  part_count_hint: 0,
  needs_lid: false,
  needs_holes: false,
  needs_stackability: false,
  preferred_symmetry: '',
  fit_tolerance_mm: 0.3,
  hollow_mode: '',
  assembly_required: false,
});

const toNumber = (value, fallback) => {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : fallback;
};

export function normalizeGenerationGuide(guide = {}) {
  return {
    category: String(guide.category || DEFAULT_GENERATION_GUIDE.category),
    use_case: String(guide.use_case || DEFAULT_GENERATION_GUIDE.use_case),
    style: String(guide.style || DEFAULT_GENERATION_GUIDE.style),
    part_count_hint: Math.max(0, Math.round(toNumber(guide.part_count_hint, DEFAULT_GENERATION_GUIDE.part_count_hint))),
    needs_lid: Boolean(guide.needs_lid),
    needs_holes: Boolean(guide.needs_holes),
    needs_stackability: Boolean(guide.needs_stackability),
    preferred_symmetry: String(guide.preferred_symmetry || DEFAULT_GENERATION_GUIDE.preferred_symmetry),
    fit_tolerance_mm: Math.max(0, toNumber(guide.fit_tolerance_mm, DEFAULT_GENERATION_GUIDE.fit_tolerance_mm)),
    hollow_mode: String(guide.hollow_mode || DEFAULT_GENERATION_GUIDE.hollow_mode),
    assembly_required: Boolean(guide.assembly_required),
  };
}

export function buildGenerationRequest({
  prompt,
  modelId,
  qualityMode,
  guide,
  outputMode = 'scene',
}) {
  const payload = {
    prompt,
    model_id: modelId,
    quality_mode: qualityMode,
    guide: normalizeGenerationGuide(guide),
    output_mode: outputMode,
  };
  if (qualityMode === 'detailed' || qualityMode === 'detailed_plus') {
    payload.enrich_prompt = true;
  }
  return payload;
}

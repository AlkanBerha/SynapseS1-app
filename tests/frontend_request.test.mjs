import test from 'node:test';
import assert from 'node:assert/strict';

import { buildGenerationRequest, DEFAULT_GENERATION_GUIDE } from '../generation-request.js';

test('buildGenerationRequest keeps the full guide payload', () => {
  const request = buildGenerationRequest({
    prompt: 'phone stand',
    modelId: 'trellis_text_base',
    qualityMode: 'detailed_plus',
    guide: {
      ...DEFAULT_GENERATION_GUIDE,
      category: 'stand_holder',
      use_case: 'charging dock',
      style: 'industrial',
      part_count_hint: 3,
      needs_lid: false,
      needs_holes: true,
      needs_stackability: true,
      preferred_symmetry: 'bilateral',
      fit_tolerance_mm: 0.45,
      hollow_mode: 'shell',
      assembly_required: true,
    },
    outputMode: 'scene',
  });

  assert.equal(request.model_id, 'trellis_text_base');
  assert.equal(request.quality_mode, 'detailed_plus');
  assert.equal(request.enrich_prompt, true);
  assert.equal('ollama_model' in request, false);
  assert.deepEqual(request.guide, {
    category: 'stand_holder',
    use_case: 'charging dock',
    style: 'industrial',
    part_count_hint: 3,
    needs_lid: false,
    needs_holes: true,
    needs_stackability: true,
    preferred_symmetry: 'bilateral',
    fit_tolerance_mm: 0.45,
    hollow_mode: 'shell',
    assembly_required: true,
  });
});

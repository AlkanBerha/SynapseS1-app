export interface Dimensions3D {
  x: number;
  y: number;
  z: number;
}

export interface LocalModelInfo {
  id: string;
  name: string;
  engine?: string;
  runtime?: 'trellis_docker' | string;
  serviceRequired?: boolean;
  wslRequired?: boolean;
  license: string;
  licenseUrl?: string;
  installed: boolean;
  sizeGb?: number;
  notes?: string;
  description?: string;
  localPath?: string | null;
  minVRAM?: number;
  recommendedVRAM?: number;
  minRAM?: number;
  recommendedRAM?: number;
  qualityTier?: QualityMode;
  speedEstimate?: string;
  tags?: string[];
  gpuTier?: string;
  capabilities?: string[];
  components?: Array<{ name: string; size?: number; path?: string }>;
  compatibility?: CompatibilityInfo;
}

export interface CompatibilityInfo {
  level: 'optimal' | 'compatible' | 'risky' | 'incompatible';
  compatible: boolean;
  warnings: string[];
  reason?: string | null;
}

export interface TrellisSidecarStatus {
  available: boolean;
  runtime: 'trellis_docker' | string;
  service_url?: string;
  model?: string;
  actual_model?: string | null;
  device?: string;
  cuda_available?: boolean;
  attention_backend?: string | null;
  preloaded?: boolean;
  controller_up?: boolean;
  worker_mode?: string;
  trellis_busy?: boolean;
  queue_depth?: number;
  restart_count?: number;
  last_restart_reason?: string | null;
  gpu_profile?: string | null;
  memory_reserved?: number;
  inference_worker_state?: Record<string, unknown>;
  export_worker_state?: Record<string, unknown>;
  error?: string | null;
}

export interface SysStats {
  cpu_percent: number;
  ram_used: number;
  ram_total: number;
  vram_used: number;
  vram_total: number;
  gpu_name: string;
}

export interface EngineStatus {
  state: 'uninitialized' | 'warming' | 'ready' | 'degraded' | string;
  error?: string | null;
  initialized_at?: number | null;
  device?: string;
  output_dir?: string;
  models_dir?: string;
}

export interface SystemStatusResponse {
  ok: boolean;
  version: string;
  backend: {
    connected: boolean;
    status: string;
    version: string;
    public_base_url: string;
  };
  engine: EngineStatus;
  trellis?: TrellisSidecarStatus;
  models: LocalModelInfo[];
  stats: SysStats;
  requirements?: Record<string, { required: boolean; available: boolean; runtime?: string }>;
}

export interface GenerationGuide {
  category: string;
  use_case: string;
  style: string;
  part_count_hint: number;
  needs_lid: boolean;
  needs_holes: boolean;
  needs_stackability: boolean;
  preferred_symmetry: string;
  fit_tolerance_mm: number;
  hollow_mode?: string;
  assembly_required?: boolean;
}

export type QualityMode = 'fast' | 'balanced' | 'detailed' | 'detailed_plus';

export interface PartSpec {
  name: string;
  role: string;
  backend: string;
  material_assumption: string;
  transform: {
    translation: number[];
    rotation: number[];
    scale: number[];
  };
  mating_features: string[];
  clearance_mm: number;
  export_name: string;
}

export interface DesignSpec {
  domain: string;
  object_type: string;
  style: string;
  primary_use: string;
  print_goal: string;
  target_mm: number;
  manufacturing: Record<string, unknown>;
  assembly: {
    required: boolean;
    part_count: number;
    parts: PartSpec[];
  };
  parts: Array<Record<string, unknown>>;
  constraints: Record<string, unknown>;
  symmetry: string;
  base_requirement: string;
  hollowing: string;
  notes_for_compiler: string[];
  planner: string;
}

export interface ValidationSummary {
  part_count: number;
  generated_parts: number;
  failed_parts: Array<{ part: string; role: string; error: string }>;
  all_watertight: boolean;
  assembled_dimensions_mm?: Dimensions3D;
  warnings: string[];
}

export interface QualityPartReport {
  id: string;
  name: string;
  role: string;
  backend: string;
  score: number;
  rating: string;
  geometry_score: number;
  printability_score: number;
  semantic_score: number;
  checks: Record<string, boolean>;
  metrics: Record<string, number | Record<string, number>>;
  warnings: string[];
  repair_actions: string[];
}

export interface QualityReport {
  overall_score: number;
  rating: string;
  geometry_score: number;
  printability_score: number;
  semantic_score: number;
  assembly_score: number;
  part_reports: QualityPartReport[];
  assembly: {
    score: number;
    rating: string;
    checks: Record<string, boolean>;
    warnings: string[];
  };
  warnings: string[];
  checks: Record<string, boolean>;
}

export interface CandidateScoreSummary {
  index: number;
  score: number;
  rating?: string;
  warnings?: string[];
  model?: string | null;
}

export interface CandidateSelectionSummary {
  part: string;
  scores: CandidateScoreSummary[];
  selected_candidate_index?: number | null;
  selected_model?: string | null;
}

export interface GenerationPart {
  artifact_id: string;
  generation_id: string;
  id: string;
  name: string;
  role: string;
  backend: string;
  stl_url: string | null;
  preview_mesh_url?: string | null;
  transform: {
    translation: number[];
    rotation: number[];
    scale: number[];
  };
  warnings: string[];
  repair_actions?: string[];
  dimensions_mm?: Dimensions3D;
  color?: string;
  print_orientation_hint?: string;
  clearance_mm?: number;
}

export interface GenerationApiData {
  generation_id: string;
  default_artifact_id: string;
  file_url?: string | null;
  preview_ply_url?: string | null;
  format: string;
  stl_url?: string | null;
  stl_units?: string;
  scene_url?: string | null;
  download_url?: string | null;
  manifest_url?: string | null;
  parts: GenerationPart[];
  duration: number;
  model_id: string;
  engine_used: string;
  target_size_mm: number;
}

export interface GenerationStatus {
  job_id?: string;
  progress: number;
  status: 'idle' | 'queued' | 'running' | 'cancelling' | 'completed' | 'error' | 'cancelled';
  stage?: string;
  message: string;
}

export interface GenerationProgressEvent {
  progress: number;
  stage: string;
  message: string;
  created_at: number;
  detail?: Record<string, unknown>;
}

export interface GenerationApiResponse {
  ok: boolean;
  status: 'success' | 'error' | 'partial' | string;
  message: string;
  error: string | null;
  warnings: string[];
  data: GenerationApiData | null;
  meta: {
    backend?: string;
    pipeline?: string;
    runtime?: string;
    domain?: string;
    object_type?: string;
    actual_model?: string | null;
    placeholder?: boolean;
    partial?: boolean;
    planner_model?: string;
    warning?: string | null;
    warnings?: string[];
    design_spec?: DesignSpec;
    router_trace?: Array<Record<string, string>>;
    geometry_backends_used?: string[];
    validation_report_summary?: ValidationSummary;
    quality_report?: QualityReport;
    routing_confidence?: 'structured' | 'hybrid' | 'generic_llm' | 'ai_dsl' | string;
    route?: {
      supported?: boolean;
      reason?: string;
    };
    intent_summary?: string | null;
    repair_count?: number;
    failure_code?: string | null;
    candidate_count?: number;
    candidate_scores?: CandidateScoreSummary[] | CandidateSelectionSummary[];
    selected_candidate_index?: number | null;
    second_pass_used?: boolean;
    quality_gate?: 'passed' | 'warning' | 'failed' | string;
    phase?: 'geometry_ready' | 'texturing' | 'final' | string;
    retry_reason?: string | null;
    worker_restarted?: boolean;
    gpu_profile?: string | null;
    artifacts?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  };
}

export interface GenerationJobStatusResponse extends GenerationStatus {
  ok: boolean;
  job_id: string;
  error: string | null;
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  duration_seconds?: number | null;
  events: GenerationProgressEvent[];
  response: GenerationApiResponse | null;
}

export interface ResultArtifactSelection {
  selectedArtifactId: string | null;
  selectedPartId: string | null;
  artifactOriginalDimensions: Dimensions3D | null;
  artifactPreviewDimensions: Dimensions3D | null;
}

// ── Mesh / Compliance types ─────────────────────────────────
export interface MeshStatusData {
  is_watertight: boolean;
  is_winding_consistent: boolean;
  vertices: number;
  faces: number;
  volume: number | null;
  generation_id?: string;
  artifact_id?: string;
  dimensions_mm?: Dimensions3D;
  bounds?: { min: number[]; max: number[] };
  error?: string;
}

export interface RepairResponseData {
  vertices: number;
  faces: number;
  is_watertight: boolean;
  artifact_id?: string;
  generation_id?: string;
  ply_url?: string | null;
  stl_url?: string | null;
  dimensions_mm?: Dimensions3D;
  repair_actions?: string[];
  warnings?: string[];
}

export interface ScaleResponseData {
  scaled_size_mm: Dimensions3D;
  dimensions_mm?: Dimensions3D;
  stl_url: string;
  ply_url: string;
  artifact_id?: string;
  generation_id?: string;
}

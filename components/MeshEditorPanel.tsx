import React, { useState } from 'react';
import * as THREE from 'three';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { STLExporter } from 'three/examples/jsm/exporters/STLExporter.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { Brush, Evaluator, SUBTRACTION } from 'three-bvh-csg';
import { fetchJson } from '../api';
import { ICONS } from '../constants';
import { translations, Language } from '../i18n';
import { Dimensions3D } from '../types';

interface MeshEditorPanelProps {
  lang: Language;
  generationId?: string | null;
  artifactId?: string | null;
  stlUrl?: string | null;
  onArtifactChange?: (nextArtifact: {
    artifactId: string;
    previewUrl: string | null;
    stlUrl: string | null;
    originalDimensions?: Dimensions3D | null;
  }) => void;
}

interface OperationResult {
  ok: boolean;
  message: string;
  artifactId?: string;
  plyUrl?: string | null;
  stlUrl?: string | null;
  vertices?: number;
  faces?: number;
  isWatertight?: boolean;
  originalDimensions?: Dimensions3D;
  repairActions?: string[];
  warnings?: string[];
}

const MeshEditorPanel: React.FC<MeshEditorPanelProps> = ({
  lang,
  generationId,
  artifactId,
  stlUrl,
  onArtifactChange,
}) => {
  const t = translations[lang];
  const [isRepairing, setIsRepairing] = useState(false);
  const [operationResult, setOperationResult] = useState<OperationResult | null>(null);
  const hasArtifact = Boolean(generationId && artifactId);

  // --- Transform tool state ---
  const [scaleX, setScaleX] = useState(1);
  const [scaleY, setScaleY] = useState(1);
  const [scaleZ, setScaleZ] = useState(1);
  const [uniformScale, setUniformScale] = useState(true);
  const [mirrorX, setMirrorX] = useState(false);
  const [mirrorY, setMirrorY] = useState(false);
  const [mirrorZ, setMirrorZ] = useState(false);
  const [addBase, setAddBase] = useState(false);
  const [baseThickness, setBaseThickness] = useState(2);
  const [drillHole, setDrillHole] = useState(false);
  const [holeDiameter, setHoleDiameter] = useState(5);
  const [holeAxis, setHoleAxis] = useState<'x' | 'y' | 'z'>('z');
  const [isTransforming, setIsTransforming] = useState(false);
  const [transformStatus, setTransformStatus] = useState<{ ok: boolean; message: string } | null>(null);

  const handleTransform = async () => {
    if (!stlUrl) return;
    setIsTransforming(true);
    setTransformStatus(null);
    try {
      const res = await fetch(stlUrl);
      if (!res.ok) throw new Error(`Failed to fetch STL: ${res.status}`);
      const buffer = await res.arrayBuffer();

      const loader = new STLLoader();
      let geometry: THREE.BufferGeometry = loader.parse(buffer);
      geometry.computeBoundingBox();

      if (scaleX !== 1 || scaleY !== 1 || scaleZ !== 1) {
        geometry.scale(scaleX, scaleY, scaleZ);
        geometry.computeBoundingBox();
      }

      if (mirrorX || mirrorY || mirrorZ) {
        const positions = geometry.attributes.position as THREE.BufferAttribute;
        for (let i = 0; i < positions.count; i++) {
          if (mirrorX) positions.setX(i, -positions.getX(i));
          if (mirrorY) positions.setY(i, -positions.getY(i));
          if (mirrorZ) positions.setZ(i, -positions.getZ(i));
        }
        positions.needsUpdate = true;
        const index = geometry.index;
        if (index) {
          for (let i = 0; i < index.count; i += 3) {
            const tmp = index.getX(i + 1);
            index.setX(i + 1, index.getX(i + 2));
            index.setX(i + 2, tmp);
          }
          index.needsUpdate = true;
        }
        geometry.computeVertexNormals();
        geometry.computeBoundingBox();
      }

      if (addBase) {
        const bbox = geometry.boundingBox!;
        const w = bbox.max.x - bbox.min.x;
        const d = bbox.max.z - bbox.min.z;
        const cx = (bbox.max.x + bbox.min.x) / 2;
        const cz = (bbox.max.z + bbox.min.z) / 2;
        const baseGeo = new THREE.BoxGeometry(w * 1.1, baseThickness, d * 1.1);
        baseGeo.translate(cx, bbox.min.y - baseThickness / 2, cz);
        const merged = mergeGeometries([geometry, baseGeo], false);
        if (!merged) throw new Error('mergeGeometries returned null');
        geometry = merged;
        geometry.computeBoundingBox();
      }

      if (drillHole) {
        const bbox = geometry.boundingBox!;
        const r = holeDiameter / 2;
        const cx = (bbox.max.x + bbox.min.x) / 2;
        const cy = (bbox.max.y + bbox.min.y) / 2;
        const cz = (bbox.max.z + bbox.min.z) / 2;
        let cylinderGeo: THREE.CylinderGeometry;
        if (holeAxis === 'z') {
          const h = (bbox.max.z - bbox.min.z) + 4;
          cylinderGeo = new THREE.CylinderGeometry(r, r, h, 32);
          cylinderGeo.rotateX(Math.PI / 2);
        } else if (holeAxis === 'x') {
          const h = (bbox.max.x - bbox.min.x) + 4;
          cylinderGeo = new THREE.CylinderGeometry(r, r, h, 32);
          cylinderGeo.rotateZ(Math.PI / 2);
        } else {
          const h = (bbox.max.y - bbox.min.y) + 4;
          cylinderGeo = new THREE.CylinderGeometry(r, r, h, 32);
        }
        cylinderGeo.translate(cx, cy, cz);
        const mat = new THREE.MeshStandardMaterial();
        const modelBrush = new Brush(geometry, mat);
        const holeBrush = new Brush(cylinderGeo, mat);
        modelBrush.updateMatrixWorld();
        holeBrush.updateMatrixWorld();
        const evaluator = new Evaluator();
        const result = evaluator.evaluate(modelBrush, holeBrush, SUBTRACTION);
        geometry = result.geometry;
      }

      const mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial());
      const exporter = new STLExporter();
      const stlResult = exporter.parse(mesh, { binary: true });
      const stlBuf: ArrayBuffer = stlResult instanceof DataView
        ? stlResult.buffer as ArrayBuffer
        : stlResult as unknown as ArrayBuffer;
      const blob = new Blob([stlBuf], { type: 'application/octet-stream' });
      const blobUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = 'synapse-transformed.stl';
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(blobUrl);

      setTransformStatus({ ok: true, message: t.mesh_panel.transform_ok });
    } catch (err) {
      setTransformStatus({ ok: false, message: String(err) });
    } finally {
      setIsTransforming(false);
    }
  };

  const updateArtifact = (nextArtifact: {
    artifact_id?: string;
    ply_url?: string | null;
    stl_url?: string | null;
    dimensions_mm?: Dimensions3D;
  }) => {
    if (nextArtifact.artifact_id) {
      onArtifactChange?.({
        artifactId: nextArtifact.artifact_id,
        previewUrl: nextArtifact.ply_url || nextArtifact.stl_url || null,
        stlUrl: nextArtifact.stl_url || null,
        originalDimensions: nextArtifact.dimensions_mm || null,
      });
    }
  };

  const handleRepair = async (operation: string) => {
    if (!generationId || !artifactId) return;
    setIsRepairing(true);
    setOperationResult(null);
    try {
      const query = new URLSearchParams({ operation });
      const data = await fetchJson<{
        status: string;
        message?: string;
        detail?: string;
        data?: {
          artifact_id?: string;
          ply_url?: string | null;
          stl_url?: string | null;
          vertices?: number;
          faces?: number;
          is_watertight?: boolean;
          dimensions_mm?: Dimensions3D;
          repair_actions?: string[];
          warnings?: string[];
        };
      }>(`/repair?${query.toString()}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ generation_id: generationId, artifact_id: artifactId }),
      });

      if (data.status === 'success') {
        updateArtifact(data.data || {});
        setOperationResult({
          ok: true,
          message: data.message || 'Repair completed.',
          artifactId: data.data?.artifact_id,
          plyUrl: data.data?.ply_url || null,
          stlUrl: data.data?.stl_url || null,
          vertices: data.data?.vertices,
          faces: data.data?.faces,
          isWatertight: data.data?.is_watertight,
          originalDimensions: data.data?.dimensions_mm,
          repairActions: data.data?.repair_actions,
          warnings: data.data?.warnings,
        });
      } else {
        setOperationResult({ ok: false, message: data.detail || data.message || 'Repair failed.' });
      }
    } catch (error) {
      setOperationResult({ ok: false, message: String(error) });
    } finally {
      setIsRepairing(false);
    }
  };

  return (
    <div className="space-y-6">
      {!hasArtifact && (
        <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-[10px] leading-relaxed text-slate-400">
          {lang === 'tr'
            ? 'Onarim araclari icin gecerli bir artifact secin.'
            : 'Select a valid artifact to unlock repair tools.'}
        </div>
      )}

      <section>
        <label className="mb-3 block text-[11px] font-bold uppercase text-slate-500">{t.mesh_panel.auto_repair}</label>
        <div className="grid grid-cols-1 gap-2">
          <button
            onClick={() => handleRepair('auto_finish')}
            disabled={isRepairing || !hasArtifact}
            className="flex w-full items-center justify-between rounded-xl border border-emerald-500/30 bg-emerald-600/10 p-3 text-xs font-bold text-emerald-400 transition-all disabled:opacity-50"
          >
            <span className="flex items-center gap-2">
              {isRepairing ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-emerald-500 border-t-transparent" /> : ICONS.Repair}
              {t.mesh_panel.auto_finish}
            </span>
            <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-[10px]">{t.mesh_panel.recommended}</span>
          </button>

          <button
            onClick={() => handleRepair('fix_manifold')}
            disabled={isRepairing || !hasArtifact}
            className="flex w-full items-center gap-2 rounded-xl border border-slate-800 bg-slate-800/50 p-3 text-xs font-bold text-slate-300 transition-all disabled:opacity-50"
          >
            {ICONS.Repair} {t.mesh_panel.fix_manifold}
          </button>

          <button
            onClick={() => handleRepair('close_holes')}
            disabled={isRepairing || !hasArtifact}
            className="flex w-full items-center gap-2 rounded-xl border border-slate-800 bg-slate-800/50 p-3 text-xs font-bold text-slate-300 transition-all disabled:opacity-50"
          >
            {ICONS.Box} {t.mesh_panel.close_holes}
          </button>

          <button
            onClick={() => handleRepair('recompute_normals')}
            disabled={isRepairing || !hasArtifact}
            className="flex w-full items-center gap-2 rounded-xl border border-slate-800 bg-slate-800/50 p-3 text-xs font-bold text-slate-300 transition-all disabled:opacity-50"
          >
            {ICONS.Rotate} {t.mesh_panel.recompute_normals}
          </button>
        </div>
      </section>

      {operationResult && (
        <div
          className={`space-y-2 rounded-xl border p-3 text-[10px] ${
            operationResult.ok
              ? 'border-emerald-800 bg-emerald-900/20 text-emerald-200'
              : 'border-rose-800 bg-rose-900/20 text-rose-200'
          }`}
        >
          <div className="font-bold">{operationResult.ok ? '✓ ' : '✗ '}{operationResult.message}</div>
          {operationResult.ok && operationResult.vertices !== undefined && (
            <div className="font-mono text-slate-300">
              {operationResult.vertices.toLocaleString()} vertices · {operationResult.faces?.toLocaleString()} faces ·{' '}
              {operationResult.isWatertight ? 'watertight ✓' : 'not watertight ⚠'}
            </div>
          )}
          {operationResult.ok && operationResult.originalDimensions && (
            <div className="font-mono text-slate-300">
              {lang === 'tr' ? 'Artifact boyutu:' : 'Artifact size:'}{' '}
              {operationResult.originalDimensions.x.toFixed(1)} × {operationResult.originalDimensions.y.toFixed(1)} × {operationResult.originalDimensions.z.toFixed(1)} mm
            </div>
          )}
          {operationResult.ok && operationResult.repairActions && operationResult.repairActions.length > 0 && (
            <div className="space-y-0.5 text-slate-300">
              {operationResult.repairActions.map((action) => (
                <div key={action}>- {action}</div>
              ))}
            </div>
          )}
          {operationResult.ok && operationResult.warnings && operationResult.warnings.length > 0 && (
            <div className="space-y-0.5 rounded-lg border border-amber-500/20 bg-amber-500/5 p-2 text-amber-200">
              {operationResult.warnings.map((warning) => (
                <div key={warning}>- {warning}</div>
              ))}
            </div>
          )}
          {(operationResult.plyUrl || operationResult.stlUrl) && (
            <div className="flex flex-wrap gap-2">
              {operationResult.plyUrl && (
                <a href={operationResult.plyUrl} target="_blank" rel="noreferrer" className="rounded-lg border border-slate-700 px-2 py-1 text-[10px] text-slate-100">
                  {lang === 'tr' ? 'PLY Ac' : 'Open PLY'}
                </a>
              )}
              {operationResult.stlUrl && (
                <a href={operationResult.stlUrl} target="_blank" rel="noreferrer" className="rounded-lg border border-slate-700 px-2 py-1 text-[10px] text-slate-100">
                  {lang === 'tr' ? 'STL Ac' : 'Open STL'}
                </a>
              )}
            </div>
          )}
          {operationResult.ok && operationResult.artifactId && (
            <div className="font-mono text-slate-500">{operationResult.artifactId}</div>
          )}
        </div>
      )}

      {/* Client-side Transform Tools */}
      <section className="border-t border-slate-800 pt-4">
        <label className="mb-3 block text-[11px] font-bold uppercase text-slate-500">
          {t.mesh_panel.transform_tools}
        </label>

        {!stlUrl ? (
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-[10px] text-slate-400">
            {t.mesh_panel.no_stl}
          </div>
        ) : (
          <div className="space-y-3">
            {/* Scale */}
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[10px] font-bold uppercase text-slate-400">{t.mesh_panel.scale_label}</span>
                <label className="flex items-center gap-1.5 text-[10px] text-slate-500 cursor-pointer">
                  <input type="checkbox" checked={uniformScale} onChange={(e) => setUniformScale(e.target.checked)} className="h-3 w-3 rounded border-slate-600 bg-slate-800 accent-blue-500" />
                  {t.mesh_panel.uniform_scale}
                </label>
              </div>
              <div className="grid grid-cols-3 gap-2">
                {(['x', 'y', 'z'] as const).map((axis) => {
                  const value = axis === 'x' ? scaleX : axis === 'y' ? scaleY : scaleZ;
                  const setter = axis === 'x' ? setScaleX : axis === 'y' ? setScaleY : setScaleZ;
                  return (
                    <div key={axis}>
                      <div className="mb-0.5 text-center text-[9px] font-bold uppercase text-slate-500">{axis}</div>
                      <input
                        type="number" min={0.1} max={10} step={0.1} value={value}
                        onChange={(e) => { const v = parseFloat(e.target.value) || 1; if (uniformScale) { setScaleX(v); setScaleY(v); setScaleZ(v); } else { setter(v); } }}
                        disabled={isTransforming}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2 py-1.5 text-center text-[10px] text-slate-200 focus:border-blue-500 focus:outline-none disabled:opacity-50"
                      />
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Mirror */}
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <span className="text-[10px] font-bold uppercase text-slate-400">{t.mesh_panel.mirror_label}</span>
              <div className="flex gap-2">
                {([['X', mirrorX, setMirrorX], ['Y', mirrorY, setMirrorY], ['Z', mirrorZ, setMirrorZ]] as const).map(([label, active, toggle]) => (
                  <button key={label} type="button" onClick={() => toggle(!active)} disabled={isTransforming}
                    className={`flex-1 rounded-lg border px-3 py-1.5 text-[10px] font-bold uppercase transition-all disabled:opacity-50 ${active ? 'border-violet-500/50 bg-violet-600/20 text-violet-300' : 'border-slate-700 bg-slate-800/50 text-slate-400 hover:text-slate-200'}`}>
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {/* Add Base */}
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <label className="flex items-center gap-2 cursor-pointer">
                <input type="checkbox" checked={addBase} onChange={(e) => setAddBase(e.target.checked)} disabled={isTransforming} className="h-3 w-3 rounded border-slate-600 bg-slate-800 accent-blue-500" />
                <span className="text-[10px] font-bold uppercase text-slate-400">{t.mesh_panel.add_base}</span>
              </label>
              {addBase && (
                <div className="flex items-center gap-2">
                  <span className="text-[10px] text-slate-500">{t.mesh_panel.base_thickness}</span>
                  <input type="number" min={0.5} max={20} step={0.5} value={baseThickness} onChange={(e) => setBaseThickness(parseFloat(e.target.value) || 2)} disabled={isTransforming}
                    className="w-20 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-center text-[10px] text-slate-200 focus:border-blue-500 focus:outline-none disabled:opacity-50" />
                </div>
              )}
            </div>

            {/* Drill Hole (CSG) */}
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
              <label className="flex items-center gap-2 cursor-pointer">
                <input type="checkbox" checked={drillHole} onChange={(e) => setDrillHole(e.target.checked)} disabled={isTransforming} className="h-3 w-3 rounded border-slate-600 bg-slate-800 accent-blue-500" />
                <span className="text-[10px] font-bold uppercase text-slate-400">{t.mesh_panel.drill_hole}</span>
              </label>
              {drillHole && (
                <div className="flex items-center gap-3">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] text-slate-500">{t.mesh_panel.hole_diameter}</span>
                    <input type="number" min={0.5} max={100} step={0.5} value={holeDiameter} onChange={(e) => setHoleDiameter(parseFloat(e.target.value) || 5)} disabled={isTransforming}
                      className="w-16 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-center text-[10px] text-slate-200 focus:border-blue-500 focus:outline-none disabled:opacity-50" />
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-[10px] text-slate-500">{t.mesh_panel.hole_axis}</span>
                    <select value={holeAxis} onChange={(e) => setHoleAxis(e.target.value as 'x' | 'y' | 'z')} disabled={isTransforming}
                      className="rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] text-slate-200 focus:border-blue-500 focus:outline-none disabled:opacity-50">
                      <option value="x">X</option><option value="y">Y</option><option value="z">Z</option>
                    </select>
                  </div>
                </div>
              )}
            </div>

            {/* Apply + Download */}
            <button type="button" onClick={handleTransform} disabled={isTransforming}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-cyan-500/30 bg-cyan-600/10 p-3 text-xs font-bold text-cyan-300 transition-all hover:bg-cyan-600/20 disabled:opacity-50">
              {isTransforming ? <span className="h-4 w-4 animate-spin rounded-full border-2 border-cyan-400 border-t-transparent" /> : ICONS.Box}
              {isTransforming ? t.slice_panel.processing : t.mesh_panel.apply_transform}
            </button>

            {transformStatus && (
              <div className={`rounded-xl border p-3 text-[10px] ${transformStatus.ok ? 'border-emerald-800 bg-emerald-900/20 text-emerald-200' : 'border-rose-800 bg-rose-900/20 text-rose-200'}`}>
                {transformStatus.ok ? '✓ ' : '✗ '}{transformStatus.message}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
};

export default MeshEditorPanel;

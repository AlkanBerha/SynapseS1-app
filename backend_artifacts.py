from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Dict, List, Optional, Tuple

from backend_config import normalize_relative_path, safe_relative_to


_ARTIFACT_TTL_SECONDS = 86_400
_MAX_STORED_GENERATIONS = 30


@dataclass
class ArtifactRecord:
    artifact_id: str
    generation_id: str
    name: str
    role: str
    kind: str
    ply_path: Optional[str] = None
    stl_path: Optional[str] = None
    relative_ply_path: Optional[str] = None
    relative_stl_path: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    derived_from: Optional[str] = None

    @property
    def source_mesh_path(self) -> str:
        if self.ply_path:
            return self.ply_path
        if self.stl_path:
            return self.stl_path
        raise FileNotFoundError(f"No mesh file is registered for artifact {self.artifact_id}")


@dataclass
class GenerationRecord:
    generation_id: str
    created_at: float
    bundle_dir: Optional[str]
    preview_ply_path: Optional[str]
    preview_stl_path: Optional[str]
    scene_path: Optional[str]
    manifest_path: Optional[str]
    zip_path: Optional[str]
    default_artifact_id: str
    artifact_ids: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)


class ArtifactStore:
    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        self.generations: Dict[str, GenerationRecord] = {}
        self.artifacts: Dict[str, ArtifactRecord] = {}
        self._lock = Lock()

    def _evict_expired(self) -> None:
        cutoff = time.time() - _ARTIFACT_TTL_SECONDS
        expired = [gid for gid, generation in self.generations.items() if generation.created_at < cutoff]
        for gid in expired:
            generation = self.generations.pop(gid)
            for artifact_id in generation.artifact_ids:
                self.artifacts.pop(artifact_id, None)

    def _evict_oldest(self) -> None:
        if len(self.generations) <= _MAX_STORED_GENERATIONS:
            return
        sorted_generations = sorted(self.generations.items(), key=lambda item: item[1].created_at)
        while len(sorted_generations) > _MAX_STORED_GENERATIONS:
            gid, generation = sorted_generations.pop(0)
            del self.generations[gid]
            for artifact_id in generation.artifact_ids:
                self.artifacts.pop(artifact_id, None)

    def _infer_generation_id(self, result: Any) -> str:
        candidates: List[str] = []
        meta = getattr(result, "meta", {}) or {}
        candidates.extend(
            [
                meta.get("scene_relative_path") or "",
                meta.get("manifest_relative_path") or "",
                meta.get("zip_relative_path") or "",
            ]
        )
        for part in list(meta.get("artifacts") or []):
            candidates.append(str(part.get("relative_stl_path") or ""))
        for candidate in candidates:
            normalized = normalize_relative_path(candidate)
            if not normalized:
                continue
            first_segment = normalized.split("/", 1)[0]
            if first_segment.startswith("gen_"):
                return first_segment
        for absolute_path in [getattr(result, "output_scene", ""), getattr(result, "output_ply", ""), getattr(result, "output_stl", "")]:
            if absolute_path:
                basename = os.path.basename(os.path.dirname(absolute_path))
                if basename.startswith("gen_"):
                    return basename
        return f"gen_{int(time.time() * 1000)}"

    def _build_records_from_manifest(
        self,
        bundle_dir: str,
        manifest_path: str,
        manifest: Dict[str, Any],
    ) -> Tuple[GenerationRecord, ArtifactRecord, List[ArtifactRecord]]:
        generation_id = str(manifest.get("id") or os.path.basename(bundle_dir))
        preview_ply_path = os.path.join(bundle_dir, "preview.ply")
        if not os.path.isfile(preview_ply_path):
            preview_ply_path = None

        scene_path = os.path.join(bundle_dir, "scene.glb")
        if not os.path.isfile(scene_path):
            scene_path = None

        zip_path = os.path.join(bundle_dir, f"{generation_id}.zip")
        if not os.path.isfile(zip_path):
            zip_path = None

        part_records: List[ArtifactRecord] = []
        preview_stl_path: Optional[str] = None
        preview_relative_stl_path: Optional[str] = None
        for index, part in enumerate(list(manifest.get("parts") or [])):
            relative_stl_path = normalize_relative_path(part.get("relative_stl_path") or "")
            stl_path = os.path.join(self.output_dir, relative_stl_path) if relative_stl_path else None
            part_key = str(part.get("id") or f"part{index + 1}")
            if preview_stl_path is None and stl_path and os.path.isfile(stl_path):
                preview_stl_path = stl_path
                preview_relative_stl_path = relative_stl_path
            part_records.append(
                ArtifactRecord(
                    artifact_id=f"{generation_id}:{part_key}",
                    generation_id=generation_id,
                    name=str(part.get("name") or part_key),
                    role=str(part.get("role") or "part"),
                    kind="part",
                    stl_path=stl_path if stl_path and os.path.isfile(stl_path) else None,
                    relative_stl_path=relative_stl_path or None,
                    metadata=copy.deepcopy(part),
                )
            )

        preview_record = ArtifactRecord(
            artifact_id=f"{generation_id}:preview",
            generation_id=generation_id,
            name="Preview Mesh",
            role="preview",
            kind="preview",
            ply_path=preview_ply_path,
            stl_path=preview_stl_path,
            relative_ply_path=safe_relative_to(preview_ply_path, self.output_dir) if preview_ply_path else None,
            relative_stl_path=preview_relative_stl_path,
            metadata={
                "domain": manifest.get("domain"),
                "object_type": manifest.get("object_type"),
                "part_count": manifest.get("part_count"),
            },
        )

        generation = GenerationRecord(
            generation_id=generation_id,
            created_at=os.path.getmtime(manifest_path),
            bundle_dir=bundle_dir,
            preview_ply_path=preview_ply_path,
            preview_stl_path=preview_stl_path,
            scene_path=scene_path,
            manifest_path=manifest_path,
            zip_path=zip_path,
            default_artifact_id=preview_record.artifact_id,
            artifact_ids=[preview_record.artifact_id] + [record.artifact_id for record in part_records],
            meta={
                "domain": manifest.get("domain"),
                "object_type": manifest.get("object_type"),
                "style": manifest.get("style"),
                "design_spec": copy.deepcopy(manifest.get("design_spec") or {}),
                "validation_report_summary": copy.deepcopy(manifest.get("validation_report_summary") or {}),
                "quality_report": copy.deepcopy(manifest.get("quality_report") or {}),
            },
        )
        return generation, preview_record, part_records

    def rehydrate_from_disk(self) -> int:
        loaded = 0
        with self._lock:
            self._evict_expired()
            if not os.path.isdir(self.output_dir):
                return 0

            for entry in os.scandir(self.output_dir):
                if not entry.is_dir() or not entry.name.startswith("gen_"):
                    continue
                manifest_path = os.path.join(entry.path, "manifest.json")
                if not os.path.isfile(manifest_path):
                    continue
                try:
                    with open(manifest_path, "r", encoding="utf-8") as handle:
                        manifest = json.load(handle)
                    generation, preview_record, part_records = self._build_records_from_manifest(
                        entry.path,
                        manifest_path,
                        manifest if isinstance(manifest, dict) else {},
                    )
                except Exception:
                    continue

                self.generations[generation.generation_id] = generation
                self.artifacts[preview_record.artifact_id] = preview_record
                for record in part_records:
                    self.artifacts[record.artifact_id] = record
                loaded += 1

            self._evict_oldest()
        return loaded

    def register_generation(self, result: Any) -> Tuple[GenerationRecord, ArtifactRecord, List[ArtifactRecord]]:
        generation_id = self._infer_generation_id(result)
        preview_artifact_id = f"{generation_id}:preview"
        scene_path = getattr(result, "output_scene", "") or None
        preview_ply_path = getattr(result, "output_ply", "") or None
        preview_stl_path = getattr(result, "output_stl", "") or None
        manifest_path = getattr(result, "output_manifest", "") or None
        zip_path = getattr(result, "output_zip", "") or None

        preview_record = ArtifactRecord(
            artifact_id=preview_artifact_id,
            generation_id=generation_id,
            name="Preview Mesh",
            role="preview",
            kind="preview",
            ply_path=preview_ply_path,
            stl_path=preview_stl_path,
            relative_ply_path=safe_relative_to(preview_ply_path, self.output_dir) if preview_ply_path else None,
            relative_stl_path=safe_relative_to(preview_stl_path, self.output_dir) if preview_stl_path else None,
            metadata={},
        )

        part_records: List[ArtifactRecord] = []
        raw_artifacts = list((getattr(result, "meta", {}) or {}).get("artifacts") or [])
        for index, part in enumerate(raw_artifacts):
            relative_stl_path = normalize_relative_path(part.get("relative_stl_path") or "")
            stl_path = os.path.join(self.output_dir, relative_stl_path) if relative_stl_path else None
            if not stl_path and index == 0 and preview_stl_path:
                stl_path = preview_stl_path
                relative_stl_path = safe_relative_to(preview_stl_path, self.output_dir)
            part_key = str(part.get("id") or f"part{index + 1}")
            part_records.append(
                ArtifactRecord(
                    artifact_id=f"{generation_id}:{part_key}",
                    generation_id=generation_id,
                    name=str(part.get("name") or part_key),
                    role=str(part.get("role") or "part"),
                    kind="part",
                    stl_path=stl_path,
                    relative_stl_path=relative_stl_path or None,
                    metadata=copy.deepcopy(part),
                )
            )

        generation = GenerationRecord(
            generation_id=generation_id,
            created_at=time.time(),
            bundle_dir=os.path.join(self.output_dir, generation_id) if os.path.isdir(os.path.join(self.output_dir, generation_id)) else None,
            preview_ply_path=preview_ply_path,
            preview_stl_path=preview_stl_path,
            scene_path=scene_path,
            manifest_path=manifest_path,
            zip_path=zip_path,
            default_artifact_id=preview_artifact_id,
            artifact_ids=[preview_record.artifact_id] + [record.artifact_id for record in part_records],
            meta=copy.deepcopy(getattr(result, "meta", {}) or {}),
        )

        with self._lock:
            self._evict_expired()
            self.generations[generation_id] = generation
            self.artifacts[preview_record.artifact_id] = preview_record
            for record in part_records:
                self.artifacts[record.artifact_id] = record
            self._evict_oldest()

        return generation, preview_record, part_records

    def resolve(self, generation_id: Optional[str] = None, artifact_id: Optional[str] = None) -> Tuple[GenerationRecord, ArtifactRecord]:
        with self._lock:
            if artifact_id:
                artifact = self.artifacts.get(artifact_id)
                if artifact is None:
                    raise KeyError(f"Unknown artifact_id: {artifact_id}")
                generation = self.generations.get(artifact.generation_id)
                if generation is None:
                    raise KeyError(f"Unknown generation for artifact_id: {artifact_id}")
                return generation, artifact
            if generation_id:
                generation = self.generations.get(generation_id)
                if generation is None:
                    raise KeyError(f"Unknown generation_id: {generation_id}")
                artifact = self.artifacts.get(generation.default_artifact_id)
                if artifact is None:
                    raise KeyError(f"No default artifact registered for generation_id: {generation_id}")
                return generation, artifact
        raise KeyError("generation_id or artifact_id is required")

    def register_derived_artifact(
        self,
        generation: GenerationRecord,
        base_artifact: ArtifactRecord,
        operation: str,
        ply_path: Optional[str],
        stl_path: Optional[str],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> ArtifactRecord:
        artifact_id = f"{generation.generation_id}:{operation}:{int(time.time() * 1000)}"
        record = ArtifactRecord(
            artifact_id=artifact_id,
            generation_id=generation.generation_id,
            name=f"{base_artifact.name} ({operation})",
            role=base_artifact.role,
            kind=f"derived:{operation}",
            ply_path=ply_path,
            stl_path=stl_path,
            relative_ply_path=safe_relative_to(ply_path, self.output_dir) if ply_path else None,
            relative_stl_path=safe_relative_to(stl_path, self.output_dir) if stl_path else None,
            metadata=metadata or {},
            derived_from=base_artifact.artifact_id,
        )
        with self._lock:
            self.artifacts[record.artifact_id] = record
            generation.artifact_ids.append(record.artifact_id)
        return record


def build_operation_paths(output_dir: str, generation_id: str, operation: str) -> Tuple[str, str]:
    derived_dir = os.path.join(output_dir, generation_id, "derived")
    os.makedirs(derived_dir, exist_ok=True)
    timestamp = int(time.time() * 1000)
    base_name = f"{operation}_{timestamp}"
    return (
        os.path.join(derived_dir, f"{base_name}.ply"),
        os.path.join(derived_dir, f"{base_name}.stl"),
    )

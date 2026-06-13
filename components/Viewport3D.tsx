import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useLoader, useThree } from '@react-three/fiber';
import { Grid, Html, OrbitControls } from '@react-three/drei';
import type { OrbitControls as ThreeOrbitControls } from 'three-stdlib';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { PLYLoader } from 'three/examples/jsm/loaders/PLYLoader.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { ICONS } from '../constants';
import { Language, translations } from '../i18n';


interface MeshDimensions {
  sizeMM: { x: number; y: number; z: number };
}

interface Viewport3DProps {
  sceneUrl?: string | null;
  modelUrl?: string | null;
  onDimensionsChange?: (dims: MeshDimensions | null) => void;
  lang?: Language;
  availablePreviewFormats?: Array<'scene' | 'ply' | 'stl'>;
  activePreviewFormat?: 'scene' | 'ply' | 'stl';
  onPreviewFormatChange?: (format: 'scene' | 'ply' | 'stl') => void;
  stlUrl?: string | null;
}

const applyWireframeMode = (root: THREE.Object3D, wireframe: boolean) => {
  root.traverse((child) => {
    const mesh = child as THREE.Mesh;
    if (!mesh.isMesh) return;
    if (Array.isArray(mesh.material)) {
      mesh.material = mesh.material.map((material) => {
        const cloned = material.clone() as THREE.Material & { wireframe?: boolean };
        cloned.wireframe = wireframe;
        return cloned;
      });
    } else if (mesh.material) {
      const cloned = mesh.material.clone() as THREE.Material & { wireframe?: boolean };
      cloned.wireframe = wireframe;
      mesh.material = cloned;
    } else {
      mesh.material = new THREE.MeshStandardMaterial({ color: '#e8935a', wireframe });
    }
    mesh.castShadow = true;
    mesh.receiveShadow = true;
  });
};

// Fit the camera to a bounding box of the given max dimension (in mm / scene units).
const fitCameraToSize = (camera: THREE.Camera, maxDimension: number) => {
  const distance = Math.max(150, maxDimension * 2.4);
  camera.position.set(distance, distance * 0.85, distance);
  camera.lookAt(0, 0, 0);
  const perspective = camera as THREE.PerspectiveCamera;
  if (perspective.isPerspectiveCamera) {
    perspective.near = Math.max(0.1, maxDimension * 0.01);
    perspective.far = Math.max(5000, maxDimension * 20);
    perspective.updateProjectionMatrix();
  }
};

const GLBModel: React.FC<{
  url: string;
  viewMode: 'solid' | 'wire';
  onDimensionsCalculated: (dims: MeshDimensions) => void;
}> = ({ url, viewMode, onDimensionsCalculated }) => {
  const gltf = useLoader(GLTFLoader, url);
  const groupRef = useRef<THREE.Group>(null);
  const { camera } = useThree();

  const modelData = useMemo(() => {
    const cloned = gltf.scene.clone(true);
    applyWireframeMode(cloned, viewMode === 'wire');

    const bbox = new THREE.Box3().setFromObject(cloned);
    const sizeVector = new THREE.Vector3();
    const center = new THREE.Vector3();
    bbox.getSize(sizeVector);
    bbox.getCenter(center);
    cloned.position.sub(center);

    const sizeMM = {
      x: Math.max(sizeVector.x, 0),
      y: Math.max(sizeVector.y, 0),
      z: Math.max(sizeVector.z, 0),
    };

    return {
      object: cloned,
      dimensions: { sizeMM },
      maxDimension: Math.max(sizeMM.x, sizeMM.y, sizeMM.z),
    };
  }, [gltf.scene, viewMode]);

  useEffect(() => {
    fitCameraToSize(camera, modelData.maxDimension);
    onDimensionsCalculated(modelData.dimensions);
  }, [camera, modelData, onDimensionsCalculated]);

  return (
    <group ref={groupRef}>
      <primitive object={modelData.object} rotation={[-Math.PI / 2, 0, 0]} />
    </group>
  );
};

const PLYModel: React.FC<{
  url: string;
  viewMode: 'solid' | 'wire';
  onDimensionsCalculated: (dims: MeshDimensions) => void;
}> = ({ url, viewMode, onDimensionsCalculated }) => {
  const geometry = useLoader(PLYLoader, url);
  const meshRef = useRef<THREE.Mesh>(null);
  const { camera } = useThree();

  const meshData = useMemo(() => {
    geometry.computeBoundingBox();
    const bbox = geometry.boundingBox!;
    const sizeVector = new THREE.Vector3();
    bbox.getSize(sizeVector);
    const center = new THREE.Vector3();
    bbox.getCenter(center);

    const centered = geometry.clone();
    centered.translate(-center.x, -center.y, -center.z);
    centered.computeVertexNormals();

    const sizeMM = {
      x: sizeVector.x,
      y: sizeVector.y,
      z: sizeVector.z,
    };

    return {
      geometry: centered,
      dimensions: { sizeMM },
      maxDimension: Math.max(sizeMM.x, sizeMM.y, sizeMM.z),
    };
  }, [geometry]);

  useEffect(() => {
    fitCameraToSize(camera, meshData.maxDimension);
    onDimensionsCalculated(meshData.dimensions);
  }, [camera, meshData, onDimensionsCalculated]);

  return (
    <mesh
      ref={meshRef}
      geometry={meshData.geometry}
      rotation={[-Math.PI / 2, 0, 0]}
      castShadow
      receiveShadow
    >
      <meshStandardMaterial
        vertexColors={!!meshData.geometry.attributes.color}
        color={meshData.geometry.attributes.color ? undefined : '#e8935a'}
        roughness={0.65}
        metalness={0.0}
        wireframe={viewMode === 'wire'}
      />
    </mesh>
  );
};

const STLModel: React.FC<{
  url: string;
  viewMode: 'solid' | 'wire';
  onDimensionsCalculated: (dims: MeshDimensions) => void;
}> = ({ url, viewMode, onDimensionsCalculated }) => {
  const geometry = useLoader(STLLoader, url);
  const meshRef = useRef<THREE.Mesh>(null);
  const { camera } = useThree();

  const meshData = useMemo(() => {
    geometry.computeBoundingBox();
    const bbox = geometry.boundingBox!;
    const sizeVector = new THREE.Vector3();
    bbox.getSize(sizeVector);
    const center = new THREE.Vector3();
    bbox.getCenter(center);

    const centered = geometry.clone();
    centered.translate(-center.x, -center.y, -center.z);
    centered.computeVertexNormals();

    const sizeMM = {
      x: sizeVector.x,
      y: sizeVector.y,
      z: sizeVector.z,
    };

    return {
      geometry: centered,
      dimensions: { sizeMM },
      maxDimension: Math.max(sizeMM.x, sizeMM.y, sizeMM.z),
    };
  }, [geometry]);

  useEffect(() => {
    fitCameraToSize(camera, meshData.maxDimension);
    onDimensionsCalculated(meshData.dimensions);
  }, [camera, meshData, onDimensionsCalculated]);

  return (
    <mesh
      ref={meshRef}
      geometry={meshData.geometry}
      rotation={[-Math.PI / 2, 0, 0]}
      castShadow
      receiveShadow
    >
      <meshStandardMaterial color="#e8935a" roughness={0.65} metalness={0.0} wireframe={viewMode === 'wire'} />
    </mesh>
  );
};

const DimensionReadout: React.FC<{ dimensions: MeshDimensions | null }> = ({ dimensions }) => {
  if (!dimensions) return null;

  const { sizeMM } = dimensions;

  return (
    <div className="absolute bottom-6 right-6">
      <div className="rounded-lg border border-slate-800 bg-slate-900/90 p-3 font-mono text-[10px] backdrop-blur">
        <div className="mb-2 font-bold uppercase tracking-wider text-slate-500">Model Size</div>
        <div className="grid grid-cols-3 gap-2 text-slate-300">
          {(['x', 'y', 'z'] as const).map((axis) => (
            <div key={axis}>
              <div className="uppercase text-slate-500">{axis}</div>
              <div className="text-blue-400">{sizeMM[axis].toFixed(1)}mm</div>
              <div className="text-slate-600">{(sizeMM[axis] / 10).toFixed(2)}cm</div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

const Viewport3D: React.FC<Viewport3DProps> = ({
  sceneUrl,
  modelUrl,
  onDimensionsChange,
  lang = 'en',
  availablePreviewFormats = [],
  activePreviewFormat = 'scene',
  onPreviewFormatChange,
  stlUrl = null,
}) => {
  const viewportCopy = translations[lang].viewport;
  const [viewMode, setViewMode] = useState<'solid' | 'wire'>('solid');
  const [dimensions, setDimensions] = useState<MeshDimensions | null>(null);
  const orbitRef = useRef<ThreeOrbitControls>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  const activeUrl = sceneUrl || modelUrl || null;

  const handleScreenshot = useCallback(() => {
    if (!activeUrl) return;
    const canvas = containerRef.current?.querySelector('canvas');
    if (!canvas) return;
    const url = (canvas as HTMLCanvasElement).toDataURL('image/png');
    const a = document.createElement('a');
    a.href = url;
    a.download = 'synapse-model.png';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  }, [activeUrl]);

  const isScene = Boolean(activeUrl && activeUrl.toLowerCase().endsWith('.glb'));
  const isStl = Boolean(activeUrl && activeUrl.toLowerCase().endsWith('.stl'));
  const previewLabels: Record<'scene' | 'ply' | 'stl', string> = {
    scene: viewportCopy.scene_preview,
    ply: viewportCopy.ply_preview,
    stl: viewportCopy.stl_preview,
  };

  // Adapt grid scale to current model size.
  const maxDim = dimensions
    ? Math.max(dimensions.sizeMM.x, dimensions.sizeMM.y, dimensions.sizeMM.z)
    : 60;
  const gridFade = Math.max(30, maxDim * 1.5);
  const gridSection = maxDim <= 40 ? 1 : maxDim <= 120 ? 2 : 5;
  const gridCell = gridSection / 10;

  const handleDimensionsCalculated = useCallback((dims: MeshDimensions) => {
    setDimensions(dims);
    onDimensionsChange?.(dims);
  }, [onDimensionsChange]);

  useEffect(() => {
    if (!activeUrl) {
      setDimensions(null);
      onDimensionsChange?.(null);
    }
  }, [activeUrl, onDimensionsChange]);

  return (
    <div ref={containerRef} className="relative h-full w-full overflow-hidden bg-[#09090b]">
      <Canvas shadows camera={{ position: [4, 4, 4], fov: 50 }} dpr={[1, 2]} gl={{ preserveDrawingBuffer: true }}>
        <color attach="background" args={['#0c0f1a']} />
        <ambientLight intensity={0.2} />
        <hemisphereLight args={['#b9d5ff', '#080c14', 0.7]} />
        <directionalLight position={[5, 8, 4]} intensity={1.5} castShadow />
        <directionalLight position={[-4, 1, -4]} intensity={0.35} color="#3050a0" />

        <Grid
          infiniteGrid
          fadeDistance={gridFade}
          sectionColor="#3b82f6"
          cellColor="#1e293b"
          sectionSize={gridSection}
          cellSize={gridCell}
        />

        <Suspense fallback={<Html center><div className="animate-pulse font-mono text-xs text-blue-500" aria-live="polite">{viewportCopy.loading}</div></Html>}>
          {activeUrl ? (
            isScene ? (
              <GLBModel
                url={activeUrl}
                viewMode={viewMode}
                onDimensionsCalculated={handleDimensionsCalculated}
              />
            ) : isStl ? (
              <STLModel
                url={activeUrl}
                viewMode={viewMode}
                onDimensionsCalculated={handleDimensionsCalculated}
              />
            ) : (
              <PLYModel
                url={activeUrl}
                viewMode={viewMode}
                onDimensionsCalculated={handleDimensionsCalculated}
              />
            )
          ) : (
            <Html center>
              <div className="flex flex-col items-center gap-3 select-none pointer-events-none">
                <div className="text-[11px] font-mono uppercase tracking-[0.25em] text-slate-500">{viewportCopy.no_model}</div>
                <div className="text-[10px] font-mono text-slate-700">{viewportCopy.enter_prompt}</div>
                <kbd className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-500">Ctrl+Enter</kbd>
              </div>
            </Html>
          )}
        </Suspense>

        <OrbitControls ref={orbitRef} makeDefault minPolarAngle={0} maxPolarAngle={Math.PI / 2} />
      </Canvas>

      <div className="absolute left-6 top-6 flex gap-2 rounded-lg border border-slate-800 bg-slate-900/80 p-1 backdrop-blur">
        <button
          onClick={() => setViewMode('solid')}
          aria-label={viewportCopy.solid}
          className={`rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider transition-all ${viewMode === 'solid' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'}`}
        >
          {viewportCopy.solid}
        </button>
        <button
          onClick={() => setViewMode('wire')}
          aria-label={viewportCopy.wireframe}
          className={`rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider transition-all ${viewMode === 'wire' ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'}`}
        >
          {viewportCopy.wireframe}
        </button>
        <button
          onClick={() => orbitRef.current?.reset()}
          aria-label={lang === 'tr' ? 'Görüşü Sıfırla' : 'Reset View'}
          className="rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 transition-all hover:text-white"
        >
          {lang === 'tr' ? 'Sıfırla' : 'Reset'}
        </button>
        <button
          onClick={handleScreenshot}
          disabled={!activeUrl}
          aria-label={lang === 'tr' ? 'Ekran Görüntüsü' : 'Screenshot'}
          title={lang === 'tr' ? 'Ekran Görüntüsü Al' : 'Take Screenshot'}
          className="rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider transition-all disabled:cursor-not-allowed disabled:opacity-30 text-slate-400 hover:text-white disabled:hover:text-slate-400"
        >
          {lang === 'tr' ? 'Ekran' : 'Shot'}
        </button>
        {stlUrl && (
          <a
            href={stlUrl}
            download="model.stl"
            aria-label={lang === 'tr' ? 'STL İndir' : 'Download STL'}
            title={lang === 'tr' ? 'STL İndir' : 'Download STL'}
            className="rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 transition-all hover:text-white"
          >
            ↓ STL
          </a>
        )}
      </div>

      {availablePreviewFormats.length > 1 && (
        <div className="absolute left-6 top-20 rounded-lg border border-slate-800 bg-slate-900/80 p-1 backdrop-blur">
          <div className="px-2 pb-1 pt-1 text-[9px] font-bold uppercase tracking-wider text-slate-500">
            {viewportCopy.preview_format}
          </div>
          <div className="flex gap-1">
            {availablePreviewFormats.map((format) => (
              <button
                key={format}
                type="button"
                onClick={() => onPreviewFormatChange?.(format)}
                aria-label={previewLabels[format]}
                className={`rounded px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider transition-all ${
                  activePreviewFormat === format ? 'bg-blue-600 text-white' : 'text-slate-400 hover:text-white'
                }`}
              >
                {format.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
      )}

      {activeUrl && <DimensionReadout dimensions={dimensions} />}
    </div>
  );
};

export default Viewport3D;

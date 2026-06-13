
export type Language = 'en' | 'tr';

export const translations = {
  en: {
    app_name: 'SynapseS1 AI',
    ai_panel: {
      title: 'TRELLIS Text-to-3D',
      engine: 'Generation Engine',
      local_weights: 'Model Size',
      prompt_label: 'Generation Prompt',
      prompt_placeholder: 'e.g., "a simple chess pawn" or "a phone stand with cable slot"...',
      image_input: 'IMAGE REFERENCE',
      generate_btn: 'GENERATE MESH'
    },
    mesh_panel: {
      title: 'Mesh Operations',
      auto_repair: 'Auto-Repair Tools',
      auto_finish: 'Auto Finish & Smooth',
      fix_manifold: 'Fix Non-Manifold',
      close_holes: 'Close Mesh Holes',
      recompute_normals: 'Recompute Normals',
      recommended: 'RECOMMENDED',
      optimization: 'Geometry Optimization',
      decimation: 'Decimation (Face Count)',
      smooth: 'Smoothing Factor',
      transform: 'Scale & Transformation',
      transform_tools: 'Client-Side Transform',
      scale_label: 'Scale Factor',
      uniform_scale: 'Uniform',
      mirror_label: 'Mirror Axis',
      add_base: 'Add Base Plate',
      base_thickness: 'Thickness (mm)',
      drill_hole: 'Drill Hole (CSG)',
      hole_diameter: 'Diameter (mm)',
      hole_axis: 'Axis',
      apply_transform: 'Apply & Download STL',
      no_stl: 'No STL file available. Generate a model first.',
      transform_ok: 'Transform applied — STL downloaded.',
    },
    slice_panel: {
      processing: 'Processing...'
    },
    viewport: {
      solid: 'Solid',
      wireframe: 'Wireframe',
      preview_format: 'Preview Format',
      loading: 'LOADING SCENE...',
      no_model: 'No Active Model',
      enter_prompt: 'Enter a prompt and press',
      glb_preview: 'GLB scene preview',
      mesh_preview: 'Mesh preview',
      scene_preview: 'Scene preview',
      ply_preview: 'PLY preview',
      stl_preview: 'STL preview'
    },
    system: {
      status_header: 'SYSTEM STATUS',
      backend_connected: 'Backend connected',
      backend_offline: 'Backend offline',
      engine: 'ENGINE',
      cpu_load: 'CPU LOAD',
      ram_usage: 'RAM USAGE',
      gpu: 'GPU',
      system_log: 'System Log',
      generating: 'GENERATING...'
    },
  },
  tr: {
    app_name: 'SynapseS1 AI',
    ai_panel: {
      title: 'TRELLIS Text-to-3D',
      engine: 'Uretim Motoru',
      local_weights: 'Model Boyutu',
      prompt_label: 'Uretim Komutu',
      prompt_placeholder: 'Orn: "basit bir sah piyonu" veya "kablo kanalli telefon standi"...',
      image_input: 'GORSEL REFERANS',
      generate_btn: 'MESH URET'
    },
    mesh_panel: {
      title: 'Mesh Islemleri',
      auto_repair: 'Otomatik Onarim',
      auto_finish: 'Oto Finish ve Yumusat',
      fix_manifold: 'Manifold Onar',
      close_holes: 'Delikleri Kapat',
      recompute_normals: 'Normalleri Hesapla',
      recommended: 'ONERILEN',
      optimization: 'Geometri Optimizasyonu',
      decimation: 'Decimation (Hedef Yuzey)',
      smooth: 'Yumusaklik',
      transform: 'Olcekleme',
      transform_tools: 'Istemci Tarafinda Donusum',
      scale_label: 'Olcek Faktoru',
      uniform_scale: 'Esit',
      mirror_label: 'Ayna Ekseni',
      add_base: 'Taban Plakasi Ekle',
      base_thickness: 'Kalinlik (mm)',
      drill_hole: 'Delik Ac (CSG)',
      hole_diameter: 'Cap (mm)',
      hole_axis: 'Eksen',
      apply_transform: 'Uygula ve STL Indir',
      no_stl: 'STL dosyasi yok. Once model uret.',
      transform_ok: 'Donusum uygulandi — STL indirildi.',
    },
    slice_panel: {
      processing: 'Isleniyor...'
    },
    viewport: {
      solid: 'Kati',
      wireframe: 'Tel Cerceve',
      preview_format: 'Onizleme Formati',
      loading: 'SAHNE YUKLENIYOR...',
      no_model: 'Aktif Model Yok',
      enter_prompt: 'Bir komut girin ve basin',
      glb_preview: 'GLB sahne onizleme',
      mesh_preview: 'Mesh onizleme',
      scene_preview: 'Sahne onizleme',
      ply_preview: 'PLY onizleme',
      stl_preview: 'STL onizleme'
    },
    system: {
      status_header: 'SISTEM DURUMU',
      backend_connected: 'Backend baglandi',
      backend_offline: 'Backend cevrimdisi',
      engine: 'MOTOR',
      cpu_load: 'CPU YUKU',
      ram_usage: 'RAM KULLANIMI',
      gpu: 'GPU',
      system_log: 'Sistem Kaydi',
      generating: 'OLUSTURULUYOR...'
    },
  }
};

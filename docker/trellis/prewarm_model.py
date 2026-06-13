from __future__ import annotations

import json
import os
import sys
import time

# Metin kodlayici TRELLIS paketine dahil degildir; pipeline.json'dan okunur,
# okunamazsa bu varsayilan kullanilir.
DEFAULT_TEXT_COND_MODEL = "openai/clip-vit-large-patch14"

# Uretimde kullanilmayan agirlik kopyalarini indirme (TF/Flax/ONNX);
# .bin ve .safetensors ikisi de kalir ki transformers hangisini isterse bulsun.
TEXT_COND_IGNORE_PATTERNS = ["*.h5", "*.msgpack", "*.onnx", "*.onnx_data"]


def _download_with_retries(repo_id: str, attempts: int, ignore_patterns=None) -> str | None:
    from huggingface_hub import snapshot_download

    print(f"[PREWARM] Indiriliyor/dogrulaniyor: {repo_id}", flush=True)
    for attempt in range(1, attempts + 1):
        try:
            snapshot_path = snapshot_download(
                repo_id=repo_id,
                max_workers=2,
                ignore_patterns=ignore_patterns,
            )
            print(f"[PREWARM] Hazir: {repo_id} -> {snapshot_path}", flush=True)
            return snapshot_path
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            print(
                f"[PREWARM] {repo_id} deneme {attempt}/{attempts} hata verdi: "
                f"{exc.__class__.__name__}: {exc}",
                flush=True,
            )
            if attempt < attempts:
                wait_seconds = min(15, 2 * attempt)
                print(f"[PREWARM] {wait_seconds} sn sonra kaldigi yerden devam edilecek...", flush=True)
                time.sleep(wait_seconds)
    return None


def _file_with_retries(repo_id: str, filename: str, attempts: int) -> bool:
    """Download a single file; resume is automatic via hf_hub_download's cache."""
    from huggingface_hub import hf_hub_download

    print(f"[PREWARM] Dosya indiriliyor: {repo_id}/{filename}", flush=True)
    for attempt in range(1, attempts + 1):
        try:
            hf_hub_download(repo_id=repo_id, filename=filename)
            print(f"[PREWARM] Hazir: {repo_id}/{filename}", flush=True)
            return True
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            print(
                f"[PREWARM] {repo_id}/{filename} deneme {attempt}/{attempts}: "
                f"{exc.__class__.__name__}: {exc}",
                flush=True,
            )
            if attempt < attempts:
                wait_seconds = min(15, 2 * attempt)
                print(f"[PREWARM] {wait_seconds} sn bekleyip tekrar denenecek...", flush=True)
                time.sleep(wait_seconds)
    return False


def _read_text_cond_model(snapshot_path: str) -> str:
    pipeline_json = os.path.join(snapshot_path, "pipeline.json")
    try:
        with open(pipeline_json, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        name = str(payload.get("args", {}).get("text_cond_model") or "").strip()
        if name:
            return name
    except Exception:
        pass
    return DEFAULT_TEXT_COND_MODEL


def _read_cross_repo_checkpoints(snapshot_path: str) -> list[tuple[str, str]]:
    """
    pipeline.json'daki modellerin bir kismi farkli HuggingFace depolarinda
    tutuluyor (ornegin JeffreyXiang/TRELLIS-image-large). Bu fonksiyon
    "owner/repo/path" bicimindeki tum model referanslarini okur ve her biri
    icin (repo_id, dosya_adi) ciftleri dondurur.
    """
    pipeline_json = os.path.join(snapshot_path, "pipeline.json")
    results: list[tuple[str, str]] = []
    try:
        with open(pipeline_json, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        models = payload.get("args", {}).get("models", {})
        for model_path in models.values():
            parts = model_path.split("/")
            if len(parts) >= 3:  # owner/repo/...path... bicimi
                repo_id = f"{parts[0]}/{parts[1]}"
                model_name = "/".join(parts[2:])
                results.append((repo_id, f"{model_name}.json"))
                results.append((repo_id, f"{model_name}.safetensors"))
    except Exception:
        pass
    return results


def main() -> None:
    model_name = (os.environ.get("SYNAPSES1_TRELLIS_MODEL") or "microsoft/TRELLIS-text-base").strip()

    # "set a HF_TOKEN" gibi bilgilendirme uyarilarini sustur; indirme
    # ilerlemesi (tqdm) bundan etkilenmez.
    os.environ.setdefault("HF_HUB_VERBOSITY", "error")

    # Xet protokolu bazi aglarda sonsuz stall ediyor; duz HTTP
    # ayni aglarda hizli ve guvenilir. Compose env'i bunu zaten ayarlar;
    # setdefault eski konteynerlerde de ayni davranisi garanti eder.
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

    # Sorunlu aglarda TLS el sikismasi ara ara zaman asimina ugruyor;
    # varsayilan 10 sn'lik baglanti zaman asimini genislet.
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "30")

    # hf_transfer etkin ama paket kurulu degilse standart indiriciye don;
    # aksi halde huggingface_hub indirme sirasinda hata firlatir.
    if os.environ.get("HF_HUB_ENABLE_HF_TRANSFER") == "1":
        try:
            import hf_transfer  # noqa: F401
        except ImportError:
            os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "0"

    # Aralikli TLS/baglanti hatalarinda pes etme: snapshot_download ve
    # hf_hub_download yarim kalan dosyalari kaldigi yerden surdurur.
    attempts = max(1, int(os.environ.get("SYNAPSES1_PREWARM_ATTEMPTS", "20")))

    # 1) Ana TRELLIS modelini indir.
    trellis_path = _download_with_retries(model_name, attempts)
    if trellis_path is None:
        print("[PREWARM] Tum denemeler tukendi; model uretim aninda indirilmeye calisilacak.", flush=True)
        sys.exit(1)

    # 2) pipeline.json'dan baska depolardaki checkpoint dosyalarini indir.
    #    (ornegin JeffreyXiang/TRELLIS-image-large/ckpts/*.safetensors)
    cross_repo = _read_cross_repo_checkpoints(trellis_path)
    if cross_repo:
        print(f"[PREWARM] {len(cross_repo)} dis-depo checkpoint dosyasi bulundu.", flush=True)
        failed = []
        for repo_id, filename in cross_repo:
            if not _file_with_retries(repo_id, filename, attempts):
                failed.append(f"{repo_id}/{filename}")
        if failed:
            print(f"[PREWARM] Asagidaki dosyalar indirilemedi:\n  " + "\n  ".join(failed), flush=True)
            sys.exit(1)

    # 3) Uretim aninda surpriz indirme kalmasin: metin kodlayiciyi da simdi indir.
    text_cond_model = _read_text_cond_model(trellis_path)
    text_cond_path = _download_with_retries(
        text_cond_model,
        attempts,
        ignore_patterns=TEXT_COND_IGNORE_PATTERNS,
    )
    if text_cond_path is None:
        print("[PREWARM] Metin kodlayici indirilemedi; uretim aninda tekrar denenecek.", flush=True)
        sys.exit(1)

    print("[PREWARM] Tum model onbellegi hazir.", flush=True)


if __name__ == "__main__":
    main()

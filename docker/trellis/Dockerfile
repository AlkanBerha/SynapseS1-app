FROM pytorch/pytorch:2.4.0-cuda12.1-cudnn9-devel

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/cache/huggingface \
    TRANSFORMERS_CACHE=/cache/huggingface \
    HUGGINGFACE_HUB_CACHE=/cache/huggingface/hub \
    SYNAPSES1_TRELLIS_RUNTIME=trellis_docker \
    SYNAPSES1_TRELLIS_TRANSPORT=docker \
    SYNAPSES1_TRELLIS_CONTAINER_WORKSPACE=/workspace \
    PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
    SPCONV_ALGO=native \
    HF_HUB_DISABLE_XET=1 \
    HF_HUB_ENABLE_HF_TRANSFER=1 \
    PYTHONPATH=/opt/trellis-src

# Varsayilan archive.ubuntu.com artik Cloudflare CDN arkasinda ve bazi
# aglarda (ozellikle bazi TR ISS'lerinde) hem HTTP hem TLS baglantilari
# bozuluyor ("Clearsigned file isn't valid" / TLS handshake hatalari).
# kernel.org aynasi HTTPS + Fastly CDN ile guvenilir calisiyor.
ARG UBUNTU_MIRROR=https://mirrors.edge.kernel.org/ubuntu
RUN sed -i "s|http://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g; s|http://security.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g" /etc/apt/sources.list && \
    apt-get update -o Acquire::Retries=3 && apt-get install -y --no-install-recommends \
    build-essential \
    git \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libegl1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/synapses1

COPY requirements_trellis_sidecar_docker.txt /opt/synapses1/requirements_trellis_sidecar_docker.txt
COPY trellis_runtime.py /opt/synapses1/trellis_runtime.py
COPY trellis_sidecar_service.py /opt/synapses1/trellis_sidecar_service.py
COPY docker/trellis/install_trellis.sh /opt/synapses1/docker/trellis/install_trellis.sh
COPY docker/trellis/install_gpu_extensions.sh /opt/synapses1/docker/trellis/install_gpu_extensions.sh
COPY docker/trellis/entrypoint.sh /opt/synapses1/docker/trellis/entrypoint.sh
COPY docker/trellis/prewarm_model.py /opt/synapses1/docker/trellis/prewarm_model.py

RUN python3 -m pip install --upgrade pip setuptools wheel && \
    python3 -m pip install --prefer-binary -r /opt/synapses1/requirements_trellis_sidecar_docker.txt

RUN chmod +x /opt/synapses1/docker/trellis/install_trellis.sh /opt/synapses1/docker/trellis/install_gpu_extensions.sh /opt/synapses1/docker/trellis/entrypoint.sh && \
    /opt/synapses1/docker/trellis/install_trellis.sh

EXPOSE 8567

ENTRYPOINT ["/opt/synapses1/docker/trellis/entrypoint.sh"]

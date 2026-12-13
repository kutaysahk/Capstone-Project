# TR-DABench sandbox image.
# Build from the agent folder:  docker build -t trdabench-sandbox:1.1 docker
# Library versions: docker/requirements.lock (pandas/pyarrow/openpyxl match data/requirements.txt).
FROM python:3.12.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock \
    && python -m compileall -q /usr/local/lib/python3.12

# Build the matplotlib font cache once. At runtime the root filesystem is
# read-only, so the harness copies this cache into MPLCONFIGDIR (/tmp/mpl)
# instead of rebuilding it in every container.
RUN mkdir -p /opt/mplcache \
    && MPLCONFIGDIR=/opt/mplcache python -c "import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt; from matplotlib import font_manager; font_manager.findfont('DejaVu Sans')" \
    && chmod -R a+rX /opt/mplcache

RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin sandbox \
    && mkdir -p /workspace/in /workspace/data /workspace/out /workspace/.harness /opt/harness

COPY executor_harness.py /opt/harness/executor_harness.py
RUN python -m py_compile /opt/harness/executor_harness.py && chmod -R a+rX /opt/harness

ENV HOME=/tmp \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/mpl \
    HARNESS_MPL_SEED=/opt/mplcache \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1

USER 1000:1000
WORKDIR /workspace/out
CMD ["python", "/opt/harness/executor_harness.py", "--daemon"]

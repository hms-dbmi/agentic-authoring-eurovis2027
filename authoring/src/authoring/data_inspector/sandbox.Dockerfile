# query_data's container: Python with the data libraries the agents are told about, no pip.
# Built by sandbox.py on first use.
FROM python:3.13-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libcurl4-openssl-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
RUN pip wheel --wheel-dir /wheels pandas==3.0.6 numpy==2.5.3 requests==2.34.2 pyBigWig==0.3.26 pysam==0.24.1

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libcurl4 && rm -rf /var/lib/apt/lists/*
COPY --from=build /wheels /wheels
RUN pip install --no-index /wheels/*.whl && rm -rf /wheels \
    && python -m pip uninstall -y pip && rm -rf /usr/local/lib/python3.13/ensurepip
COPY query_runner.py /runner/query_runner.py
USER 65534:65534
WORKDIR /tmp

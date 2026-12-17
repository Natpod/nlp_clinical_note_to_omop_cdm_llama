# Imagen para ejecutar en el entorno aislado.
#  La construcción NO descarga nada salvo la imagen base (la descarga el daemon de Docker, que usa
#  SU propia configuración de proxy: /etc/systemd/system/docker.service.d/http-proxy.conf).
#  Con registro espejo interno:  --build-arg BASE_IMAGE=registry.hospital.local/library/python:3.12-slim
#  Lado conectado:  docker build -f airgap/Dockerfile -t omop-nlp-airgap:0.4.0 .
#                   docker save omop-nlp-airgap:0.4.0 | gzip > omop-nlp-airgap-0.4.0.img.tar.gz
#  Lado air-gapped: docker load < omop-nlp-airgap-0.4.0.img.tar.gz
#                   docker run --rm --network none -e OMOP_NLP_SALT \
#                     -v /datos/notas:/app/data:ro -v /datos/athena:/app/vocab:ro -v /datos/salida:/app/output \
#                     omop-nlp-airgap:0.4.0
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 etl
WORKDIR /app
COPY omop_nlp/ omop_nlp/
COPY tests/ tests/
COPY tools/ tools/
COPY cloudera/ cloudera/
COPY run_pipeline.py config.json ./
COPY vocab/ vocab/
COPY cdm_spec/ cdm_spec/
COPY data/ data/
RUN python -m unittest discover -s tests && rm -rf output && chown -R etl /app
USER etl
ENTRYPOINT ["python", "run_pipeline.py", "--config", "config.json"]

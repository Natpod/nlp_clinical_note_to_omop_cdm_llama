# Imagen para ejecutar en el entorno aislado.
#  Lado conectado:  docker build -f airgap/Dockerfile -t omop-nlp-airgap:0.1.0 .
#                   docker save omop-nlp-airgap:0.1.0 | gzip > omop-nlp-airgap-0.1.0.img.tar.gz
#  Lado air-gapped: docker load < omop-nlp-airgap-0.1.0.img.tar.gz
#                   docker run --rm --network none -e OMOP_NLP_SALT \
#                     -v /datos/notas:/app/data:ro -v /datos/athena:/app/vocab:ro -v /datos/salida:/app/output \
#                     omop-nlp-airgap:0.1.0
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 etl
WORKDIR /app
COPY omop_nlp/ omop_nlp/
COPY tests/ tests/
COPY run_pipeline.py config.json ./
COPY vocab/ vocab/
COPY data/ data/
RUN python -m unittest discover -s tests && rm -rf output && chown -R etl /app
USER etl
ENTRYPOINT ["python", "run_pipeline.py", "--config", "config.json"]

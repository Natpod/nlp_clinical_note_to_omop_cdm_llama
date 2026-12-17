# LLM local opcional (sin red)

El extractor LLM es opcional; el pipeline funciona sin él (diccionario + reglas).
Cuando se activa, el LLM sólo propone menciones literales; la normalización a
concept_id siempre la hace el vocabulario OMOP local (sin códigos alucinados).

## Lado conectado
1. Descargar un binario de `llama.cpp` (`llama-server`) para la plataforma destino,
   o la imagen Docker de llama.cpp / vLLM (`docker save`).
2. Descargar un modelo instruct en formato GGUF con licencia compatible con su uso
   (p.ej. un modelo 7–9B cuantizado Q4_K_M, ~5 GB, que entienda español).
3. Calcular `sha256sum` del modelo y del binario e incluirlos en el bundle:
   `airgap/make_bundle.sh /ruta/athena /ruta/modelo.gguf`

## Lado air-gapped
```bash
./llama-server -m models/modelo.gguf --host 127.0.0.1 --port 8080 -c 8192
python3 run_pipeline.py --config config.json --llm
```
`config.json > llm.base_url` debe apuntar a loopback; un endpoint no local se rechaza
salvo `allow_non_local: true` (p.ej. un servidor GPU dentro de la misma red aislada).

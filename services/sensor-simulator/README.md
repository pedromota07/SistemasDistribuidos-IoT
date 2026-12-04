# Simulador de sensores ambientais

Grava temperatura em Celsius, umidade relativa em porcentagem e pressão atmosférica em pascals diretamente no InfluxDB 2.x, usando a biblioteca padrão do Python.

A cada `SENSOR_INTERVAL_SECONDS` segundos (padrão 5), o serviço valida três eventos e envia um lote de line protocol à API de escrita local. Cada grandeza tem UUID próprio. As três leituras do ciclo compartilham o identificador da estação e o mesmo timestamp UTC, obtido na origem.

Exemplo de evento (valores ilustrativos):

```json
{"event_id":"85f0d321-1dd9-40df-b637-5b0e103f7b98","sensor_id":"sensor-01","timestamp":"2026-11-16T14:32:05.123Z","tipo":"temperatura","valor":23.4,"unidade":"C","origem":"simulada"}
```

A temperatura segue um ciclo senoidal. A umidade varia em fase oposta e a pressão usa o dobro do período. Cada grandeza recebe ruído limitado e usa um gerador próprio.

| Variável | Configuração |
| --- | --- |
| `SENSOR_ID` | Identificador estável da estação, padrão `sensor-01` |
| `SENSOR_SCENARIO` | `temperado`, `quente-umido` ou `seco` |
| `SENSOR_SEED` | Semente do ruído, padrão `0` |
| `SENSOR_INTERVAL_SECONDS` | Intervalo de amostragem, a partir de 1 ms |
| `SENSOR_CYCLE_SECONDS` | Período de temperatura e umidade, padrão 86.400 s e pelo menos quatro intervalos de amostragem |

A mesma configuração reproduz a sequência de valores a partir da primeira amostra. Os timestamps e UUIDs são novos em cada execução. `SENSOR_BASE_VALUE`, `SENSOR_AMPLITUDE` e `SENSOR_NOISE` sobrescrevem os parâmetros de temperatura. Com `SENSOR_TYPE` explícito, o modo legado publica apenas essa grandeza e aceita `SENSOR_UNIT`.

**Persistência:** o ciclo só avança após HTTP 204. Em falhas temporárias, o mesmo lote é reenviado com UUID e timestamp originais e espera de até 30 s. O InfluxDB identifica o mesmo ponto por medição, tags e timestamp. O ciclo pendente é mantido em memória; encerrar o processo pode perdê-lo.

O destino é fixo: `http://influxdb:8086`, bucket `sensores`. O token tem apenas permissão de escrita nesse bucket. MQTT não é necessário.

```powershell
docker compose up -d --wait influxdb
python -B scripts/configurar_escrita_sensores.py
docker compose up -d --build --no-deps sensor-simulator
python -B scripts/test_sensor_e2e.py
```

Ao migrar uma instalação existente, construir primeiro a imagem; parar somente o produtor anterior, o ingestor e o Mosquitto (se a câmera legada não o utilizar). Não usar `down -v`. Os volumes e o esquema de leituras permanecem inalterados.

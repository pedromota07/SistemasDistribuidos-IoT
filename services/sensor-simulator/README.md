# Simulador de sensores ambientais

Publica temperatura em Celsius, umidade relativa em porcentagem e pressão atmosférica em pascals, usando Python e paho-mqtt.

A cada `SENSOR_INTERVAL_SECONDS` segundos (padrão 5), o serviço publica três eventos JSON no tópico `sensores/<SENSOR_ID>/leituras`, com QoS 1. Cada grandeza tem UUID próprio. As três leituras do ciclo compartilham o identificador da estação e o mesmo timestamp UTC, obtido na origem.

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

**QoS 1:** quando há retransmissão, o simulador reutiliza UUID, timestamp e conteúdo. O InfluxDB identifica o mesmo ponto pela medição, tags e timestamp.

**Reconexão:** o loop do paho-mqtt usa espera exponencial de 1 a 30 segundos. Após reconectar, o simulador conclui os envios pendentes em memória e retoma a cadência. A indisponibilidade pausa a amostragem, e um reinício perde o ciclo pendente.

Para trocar a simulação pelo sensor real, implemente outra versão de `ler_sensor()` em `app/sensor.py`, preservando o contrato JSON e o fluxo de publicação. A configuração atual é para testes locais; o Mosquitto ainda não possui autenticação.

Execute com `docker compose up -d --build sensor-simulator` na raiz do repositório. Confira `docker compose logs -f sensor-simulator`.

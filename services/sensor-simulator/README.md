# Simulador de sensor

Publica leituras de temperatura simuladas via MQTT, utilizando Python 3.11 e paho-mqtt 2.1.0.

O serviço produz um evento JSON a cada `SENSOR_INTERVAL_SECONDS` segundos, após confirmação do envio anterior, no tópico `sensores/<SENSOR_ID>/leituras`, com QoS 1. O relógio UTC é capturado na origem da leitura, não pelo broker.

Exemplo de evento (valores ilustrativos):

```json
{"event_id":"85f0d321-1dd9-40df-b637-5b0e103f7b98","sensor_id":"sensor-01","timestamp":"2026-11-16T14:32:05.123Z","tipo":"temperatura","valor":23.4,"unidade":"C"}
```

A leitura varia de maneira suave, usando uma tendência senoidal de dois minutos e ruído pequeno. O tipo, a unidade, o identificador e os parâmetros podem ser ajustados por ambiente; não representa uma grandeza fisicamente calibrada nem uma medição real.

**QoS 1:** exige confirmação do broker e permite entrega pelo menos uma vez. Pode haver duplicatas se a conexão cair durante a confirmação; `event_id` permitirá deduplicação no serviço de ingestão. QoS 0 poderia perder mensagens sem confirmação, enquanto QoS 2 adicionaria mais trocas de controle sem eliminar a necessidade de lidar com eventos repetidos em outras camadas.

**Reconexão:** o loop de rede do paho-mqtt utiliza espera exponencial de 1 a 30 segundos. Quando o broker fica indisponível, o simulador aguarda e tenta reenviar o mesmo evento; em reinícios do processo, não existe fila durável. Este é o limite da Etapa 1.

Para trocar a simulação pelo sensor real, implemente outra versão de `ler_sensor()` em `app/sensor.py`, preservando o contrato JSON e o fluxo de publicação. A configuração atual é para testes locais; o Mosquitto ainda não possui autenticação.

Execute com `docker compose up -d --build sensor-simulator` na raiz do repositório. Confira `docker compose logs -f sensor-simulator`.

# Ingestão de leituras MQTT no InfluxDB (legado)

O fluxo padrão é a escrita direta pelo simulador. Este serviço é opcional, para produtores MQTT externos.

O serviço `sensor-ingestor` recebe mensagens JSON de `sensores/+/leituras` (MQTT QoS 1), valida o contrato e grava no bucket `sensores` do InfluxDB OSS 2.x, utilizando o timestamp UTC recebido do produtor.

## Fluxo

1. O broker Mosquitto recebe o evento do produtor.
2. O consumidor possui uma sessão MQTT persistente (`clean_session=False`) e entrega a mensagem para uma fila de processamento local.
3. A estrutura é validada: tópico correspondente ao `sensor_id`, UUID, campos exigidos, UTC com milissegundos e valor numérico finito.
4. O worker envia o ponto ao InfluxDB pela API HTTP `/api/v2/write`, com confirmação síncrona (HTTP 204).
5. **Apenas após a escrita confirmada** o consumidor envia o ACK MQTT.

Uma mensagem inválida é descartada com aviso sem exibir seu conteúdo, recebendo ACK para evitar bloquear permanentemente a fila. Uma falha de escrita não recebe ACK e é tentada novamente com espera crescente até 30 segundos.

## Modelo de dados

O InfluxDB utiliza a medição `leitura_sensor`:

| Elemento | Conteúdo |
| --- | --- |
| tags | `sensor_id`, `tipo`, `unidade` e `origem=simulada` quando presente no evento |
| fields | `valor` (float), `event_id` (UUID como texto) |
| timestamp | UTC do próprio evento, com precisão de nanossegundos na API |

O contrato original também é aceito sem a propriedade `origem`. O UUID permanece como *field* para evitar uma série distinta por leitura. Como o InfluxDB identifica pontos pelo conjunto medição + tags + timestamp, republicar o mesmo evento preserva um único ponto. Dois eventos com as mesmas tags e timestamps podem se sobrescrever. Tipos distintos na mesma estação e no mesmo instante são pontos distintos.

A fila local possui limite de 256 mensagens. Se esse limite for atingido, o processo é encerrado, sem confirmar as mensagens pendentes; o Docker reinicia o serviço e o broker pode reenviar eventos da sessão persistente. A fila local não é durável entre reinícios do container. A sessão MQTT também depende da persistência do broker e não constitui solução universal para indisponibilidades muito longas.

## Execução e testes

Na raiz do projeto:

```powershell
docker compose up -d --wait influxdb
python -B scripts/configurar_escrita_sensores.py
docker compose --profile mqtt-legado up -d --build sensor-ingestor
docker compose logs -f sensor-ingestor
python -m unittest discover -s tests -v
```

O teste integrado antigo de MQTT está mantido como histórico, não faz parte da validação do fluxo direto. Não executar testes de interrupção em instalação compartilhada.

## Segurança

A execução opcional usa o mesmo token dedicado de escrita no bucket `sensores`, transmitido como `INFLUXDB_TOKEN`. O token administrativo não é entregue ao produtor nem ao ingestor. Não versionar tokens, chaves ou `.env`. O broker MQTT ainda aceita conexões anônimas somente no ambiente local.

A comunicação utiliza a rede privada `sd-net`; o consumidor não publica portas no host. A [API autenticada de consulta de sensores](../../docs/consulta_sensores.md) é um serviço separado, com credenciais de leitura para a origem configurada.

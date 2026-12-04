# Diagramas do projeto Sistemas Distribuídos IoT

## Estados da tarefa de análise de imagem

![Diagrama de estados da tarefa de análise de imagem](../images/v2_Tarefa_de_análise_de_imagem_DE.png)

## Fluxo de sensores vigente

```mermaid
sequenceDiagram
    participant S as Simulador
    participant I as InfluxDB (sensores)
    participant A as API
    participant P as Painel
    S->>I: POST /api/v2/write (3 leituras por ciclo)
    I-->>S: HTTP 204
    P->>A: Consulta autenticada por período
    A->>I: Consulta Flux somente leitura
    I-->>A: Leituras
    A-->>P: JSON
```

## Processamento de mensagens no ingestor (legado)

![Diagrama de estados do processamento de uma mensagem no ingestor](../images/DE_Processamento_de_uma_mensagem_no_sensor_ingestor.png)

## Ingestão de leituras de sensores por MQTT (legado)

![Diagrama de sequência da ingestão de leituras por MQTT e InfluxDB](../images/DS_Ingestão_de_leituras_do_sensor_(MQTT_InfluxDB).png)

## Login e consulta de sensores

![Diagrama de sequência do login e da consulta de sensores pela API](../images/DS_Login_humano_e_consulta_de_sensores_(via_API).png)

## Upload assíncrono e processamento com resiliência

![Upload assíncrono e processamento com resiliência](../images/MQTT_Sensor_geral_DS.png)

## Ciclo de vida da tarefa de análise

![Ciclo de vida da tarefa de análise](../images/MQTT_m2_Sensor_Ingestion_GERAL_DE.png)

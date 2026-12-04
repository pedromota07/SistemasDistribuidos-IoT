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

## Login e consulta de sensores

![Diagrama de sequência do login e da consulta de sensores pela API](../images/DS_Login_humano_e_consulta_de_sensores_(via_API).png)

## Upload e processamento de fotografias

```mermaid
sequenceDiagram
    participant B as Navegador
    participant A as API
    participant S as SeaweedFS
    participant P as PostgreSQL
    participant W as Worker de imagens
    B->>A: Upload autenticado
    A->>S: Armazenar original e conferir integridade
    A->>P: Confirmar foto e enfileirar análise
    A-->>B: Identificador da fotografia
    W->>P: Reservar tarefa
    W->>S: Obter original verificado
    W->>P: Persistir resultados YOLO/OCR
    B->>A: Consultar fotografia e resultado
    A-->>B: Metadados e análise
```

# Arquitetura vigente

A implementação separa API HTTP, banco de metadados, armazenamento de objetos e worker de inferência. Os [diagramas produzidos pela equipe](diagramas.md) detalham os fluxos de ingestão, consulta e processamento.

```mermaid
flowchart LR
    U[Cliente ou administrador] -->|JWT humano| A[FastAPI auth-api]
    A -->|Usuários, tarefas, resultados| P[(PostgreSQL)]
    A -->|S3 upload/GET por VersionId| S[(SeaweedFS)]
    P -->|Fila transacional| W[Worker de imagens]
    W -->|GET VersionId e SHA-256| S
    W --> YOLO[YOLOv8s] --> OCR[Tesseract por+eng]
    OCR -->|Persistência| P
    A -->|Consulta somente leitura; fonte pendente| I[(InfluxDB do professor)]
    CAM[Produtor de câmera] -->|S3 privado| S
    CAM -->|Evento MQTT QoS 1| M[Mosquitto]
    SP[Sensor simulado] --> M --> ING[Ingestor] --> IL[(InfluxDB local)]
```

## Fronteiras

**API:** login humano e gestão administrativa de usuários; upload autenticado, leitura dos originais e consulta dos resultados de imagens; consulta ao InfluxDB remoto somente leitura, quando a fonte estiver disponível. A API não executa inferência na requisição.

**PostgreSQL:** contas, fotos, reservas, tarefas e resultados. A confirmação do armazenamento e a criação da tarefa ocorrem na mesma transação. Não existe transação atômica entre S3 e SQL: reservas pendentes exigem recuperação explícita.

**SeaweedFS:** único backend de objetos. O código suporta o bucket anterior para leitura de registros históricos e um bucket protegido com Object Lock, VersionId e SHA-256. Não assumir retenção aplicada até confirmar política e versões no ambiente em questão.

**Worker:** baixa a versão original indicada pelo PostgreSQL, confere SHA-256 e processa YOLO/Tesseract. O resultado é único por `(foto_id, versao_pipeline)`. O worker não possui credencial de escrita S3 nem acesso administrativo.

**Câmera:** captura JPEG/PNG sintético ou via arquivo, grava no SeaweedFS e publica o evento MQTT. O evento ainda não vira linha em `app.fotografias`; seu ciclo é separado da API administrativa.

**Sensores:** o laboratório local com Mosquitto/InfluxDB é independente da futura fonte do professor. Nunca apontar o ingestor para a VPS do professor.

## Segurança e limites

- JWT humano: `cliente` consulta; `administrador` também faz upload e gerencia contas.
- OAuth2 de serviço é separado do JWT humano; no momento não há endpoint de negócio que aceite o token de serviço.
- Credenciais em `.env` e `.secrets/`, nunca no Git.
- Sem alta disponibilidade: implantação Docker de host único não substitui backup.
- Acesso remoto do grupo exige configuração e autorização; um pull não altera dados, buckets ou processos Docker.
- OCR condicionado à detecção do YOLO na configuração do professor (`OCR_SEM_DETECCAO=0`).
- A consulta integrada por período, a interface final e o proxy reverso ainda são futuras.

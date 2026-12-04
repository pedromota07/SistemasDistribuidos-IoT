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
    CAM[Celular ou notebook] -->|Upload autenticado| A
    SP[Sensor simulado] -->|HTTP write; token restrito| IL[(InfluxDB local: sensores)]
    A -->|Leitura autenticada| IL
    P -->|Fila de associação| SY[Sincronizador de metadados]
    SY -->|Consulta somente leitura| IL
    SY -->|Referências e horários; tokens próprios| IM[(InfluxDB: fotografias_metadados)]
```

## Fronteiras

**API:** login humano e gestão administrativa de usuários; upload autenticado, leitura dos originais e consulta dos resultados de imagens; consulta ao InfluxDB remoto somente leitura, quando a fonte estiver disponível. A API não executa inferência na requisição.

**PostgreSQL:** contas, fotos, reservas, tarefas e resultados. A confirmação do armazenamento e a criação da tarefa ocorrem na mesma transação. Não existe transação atômica entre S3 e SQL: reservas pendentes exigem recuperação explícita.

**SeaweedFS:** único backend de objetos. O código suporta o bucket anterior para leitura de registros históricos e um bucket protegido com Object Lock, VersionId e SHA-256. Não assumir retenção aplicada até confirmar política e versões no ambiente em questão.

**Worker:** baixa a versão original indicada pelo PostgreSQL, confere SHA-256 e processa YOLO/Tesseract. O resultado é único por `(foto_id, versao_pipeline)`. O worker não possui credencial de escrita S3 nem acesso administrativo.

**Câmera:** a interface captura pelo navegador ou seleciona JPEG/PNG. O upload autenticado registra a fotografia, preserva o original e enfileira o processamento.

**Sensores:** o simulador escreve em lote diretamente no bucket local `sensores`, com token restrito à escrita. A API utiliza uma credencial de leitura separada. Nunca gravar dados simulados no InfluxDB do professor.

**Metadados de fotografias:** o sincronizador consulta sensores, persiste a associação no PostgreSQL e replica suas referências para o bucket `fotografias_metadados`, usando tokens distintos de leitura e escrita. Os arquivos permanecem no SeaweedFS, e os resultados completos da análise permanecem no PostgreSQL.

O bucket `sensores` guarda a medição `leitura_sensor`: tags de estação, tipo, unidade e origem; campos `valor` e `event_id`. O bucket `fotografias_metadados` guarda referências temporais, integridade e estado da associação, sem bytes de imagem nem resultados completos de inferência. Os valores de leitura no snapshot são referências da associação calculada, não uma segunda fonte de telemetria. A repetição de identificadores, horários e estado permite confirmar a persistência e auditar a correlação; preservar o contrato entre API e sincronizador.

## Segurança e limites

- JWT humano: `cliente` consulta; `administrador` também faz upload e gerencia contas.
- OAuth2 de serviço é separado do JWT humano; no momento não há endpoint de negócio que aceite o token de serviço.
- Credenciais em `.env` e `.secrets/`, nunca no Git.
- Sem alta disponibilidade: implantação Docker de host único não substitui backup.
- Acesso remoto do grupo exige configuração e autorização; um pull não altera dados, buckets ou processos Docker.
- OCR condicionado à detecção do YOLO na configuração do professor (`OCR_SEM_DETECCAO=0`).
- A interface e a consulta integrada por período usam a API; o proxy reverso encaminha as requisições autenticadas.

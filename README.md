# Sistemas Distribuídos IoT
Sistema distribuído para monitoramento agrícola que combina uma API autenticada, armazenamento de fotografias e análise assíncrona de imagens. Uma API FastAPI (`auth-api`) autentica pessoas com JWT e papéis (`cliente` e `administrador`), recebe fotografias originais com horário de captura extraído do EXIF e consulta, somente para leitura, as medições dos sensores no InfluxDB do professor. Os metadados ficam no PostgreSQL e os arquivos originais no SeaweedFS (S3 privado).
Um worker separado, `analise-imagens`, processa as fotos em segundo plano com YOLOv8 e Tesseract, usando reserva de tarefas com expiração e retentativas, de modo que o upload nunca espera a inferência.

# **Diagramas:**
## 1) Diagrama de Sequência: Upload Assíncrono e Processamento com Resiliência
![1) Diagrama de Sequência: Upload Assíncrono e Processamento com Resiliência](images/MQTT_Sensor_geral_DS.png) 

## 2) Diagrama de Estado: Ciclo de Vida da Tarefa de Análise
![2) Diagrama de Estado: Ciclo de Vida da Tarefa de Análise](images/MQTT_m2_Sensor_Ingestion_GERAL_DE.png) 

[Diagramas:](images/diagramas.md) 

Backend de monitoramento agrícola que recebe fotografias, preserva os originais e disponibiliza os resultados de detecção e OCR por uma API autenticada. O projeto também inclui ingestão de telemetria via MQTT em laboratório e uma rota de leitura para uma fonte InfluxDB configurada.

## Funcionalidades

- Login com JWT, consulta da conta e gestão de usuários. O perfil `cliente` consulta dados e o `administrador` também cadastra contas e envia fotos.
- Envio e recuperação de JPEG e PNG de até 8 MiB, com verificação SHA-256. Quando o bucket protegido está configurado, a API recupera a versão original registrada.
- Análise assíncrona de imagens com YOLOv8s e Tesseract. Na configuração da disciplina, o OCR só é executado após detectar `cup`, `vase` ou `potted plant`.
- Consulta de sensores por intervalo de tempo e produtor de câmera opcional, com publicação de eventos MQTT após o envio da captura.

## Arquitetura

A **FastAPI** usa o **PostgreSQL** para contas, metadados e fila de análise, e o **SeaweedFS** para os arquivos. Um worker Python lê a fila, processa as fotos com **YOLOv8s** e **Tesseract** e grava os resultados no PostgreSQL. No laboratório de telemetria, o **Mosquitto** entrega os eventos ao ingestor, que persiste as leituras no **InfluxDB** local. O ambiente é gerenciado com **Docker Compose**. [Diagrama e responsabilidades dos serviços](docs/arquitetura_alvo.md).

## Executar localmente

Em um ambiente de desenvolvimento novo, abra o PowerShell na raiz do repositório com Python e Docker Compose disponíveis.

```powershell
python -B scripts/inicializar_ambiente_local.py
docker compose --profile infra-v2 up -d --wait metadata-db seaweedfs
docker compose --profile tools run --rm --build --no-deps migracao-usuarios
docker compose --profile infra-v2 up -d --build --no-deps --wait auth-api
```

Abra o [Swagger local](http://127.0.0.1:8000/docs). No banco novo, execute `python -B scripts/criar_administrador.py` para criar a primeira conta. Envie as credenciais em `POST /autenticacao/entrar` e informe o `access_token` em **Authorize**.

Para testar upload e análise, prepare o bucket de desenvolvimento e inicie o worker. Para atualizar uma instalação com dados, siga o procedimento de backup e implantação. [Armazenamento e worker](docs/operacao_armazenamento.md) · [Guia do ambiente da equipe](docs/guia_publicacao_deploy_equipe.md).

## API e documentação

- [Guia de integração da interface](docs/contratos.md) e [esquema OpenAPI local](http://127.0.0.1:8000/openapi.json).
- [Autenticação e perfis](docs/autenticacao.md) e [acesso compartilhado](docs/guia_publicacao_deploy_equipe.md#acesso-compartilhado-à-api).
- [Consulta de sensores](docs/consulta_sensores.md), [envio e leitura de fotografias](docs/fotografias.md) e [resultados de YOLO e OCR](docs/analise_imagens.md).

## Limites atuais

- O acesso ao InfluxDB do professor ainda está pendente. O laboratório usa dados simulados.
- A câmera grava no SeaweedFS e publica no MQTT. Suas capturas só entram na fila de análise quando enviadas pelo fluxo de upload da API.
- A interface e a listagem de fotografias por período ainda estão pendentes. O bucket protegido depende de implantação e retenção aprovadas no ambiente compartilhado.

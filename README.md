# Sistemas Distribuídos IoT

Sistema de monitoramento agrícola que recebe fotografias originais, processa imagens em segundo plano e consulta leituras de sensores por uma API autenticada.

## Funcionalidades

- Login com JWT, consulta da conta e gestão de usuários. O perfil `cliente` consulta dados e o `administrador` também cadastra contas e envia fotos.
- Envio e recuperação de JPEG e PNG de até 8 MiB, com verificação SHA-256. Quando o bucket protegido está configurado, a API recupera a versão original registrada.
- Análise assíncrona de imagens com YOLO-World v2-s e Tesseract. Na configuração da disciplina, o OCR só é executado após detectar `cup`, `vase` ou `potted plant`.
- Consulta de sensores por intervalo de tempo, captura pelo celular ou notebook e histórico integrado de fotografias e leituras ambientais.

## Arquitetura

A **FastAPI** usa o **PostgreSQL** para contas, metadados e fila de análise, e o **SeaweedFS** para os arquivos. Um worker Python lê a fila, processa as fotos com **YOLO-World v2-s** e **Tesseract** e grava os resultados no PostgreSQL. No laboratório de telemetria, o simulador grava diretamente no **InfluxDB** local; a API consulta com credencial somente de leitura. Os originais das fotografias ficam exclusivamente no SeaweedFS; metadados e resultados ficam no PostgreSQL, com metadados ambientais sincronizados em bucket separado do InfluxDB quando configurado. O ambiente é gerenciado com **Docker Compose**. [Arquitetura](docs/arquitetura_alvo.md) · [Diagramas do projeto](docs/diagramas.md).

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

Para iniciar apenas os sensores simulados:

```powershell
docker compose up -d --wait influxdb
python -B scripts/configurar_escrita_sensores.py
docker compose up -d --build --no-deps sensor-simulator
python -B scripts/test_sensor_e2e.py
```

O simulador grava diretamente no InfluxDB. [Simulador](services/sensor-simulator/README.md).

## API e documentação

- [Interface web](docs/interface_web.md): `docker compose --profile infra-v2 up -d --build --wait interface-web` e abra http://127.0.0.1:8080.
- [Guia de integração da interface](docs/contratos.md) e [esquema OpenAPI local](http://127.0.0.1:8000/openapi.json).
- [Autenticação e perfis](docs/autenticacao.md) e [acesso compartilhado](docs/guia_publicacao_deploy_equipe.md#acesso-compartilhado-à-api).
- [Consulta de sensores](docs/consulta_sensores.md), [envio e leitura de fotografias](docs/fotografias.md) e [resultados de YOLO e OCR](docs/analise_imagens.md).

## Testes

Com Docker Compose, execute as suítes unitárias dos serviços em um contêiner, sem iniciar a pilha.

```powershell
docker compose --profile tools run --rm --build --no-deps infra-validation
```

Os guias de autenticação, fotografias e análise referenciam os testes de integração. Para validar a interface com o InfluxDB local em funcionamento, execute `python -B scripts/validar_interface.py --sensores-reais` (requer dependências Playwright e Chromium; usa ambiente de prova isolado).

## Limites atuais

- O acesso ao InfluxDB do professor ainda está pendente. O laboratório usa dados simulados.
- A câmera do navegador envia a fotografia pela API autenticada; a API registra o original e enfileira a análise.
- A interface web mantém o token só em memória (15 min, sem renovação): recarregar a página exige novo login. O bucket protegido depende de implantação e retenção aprovadas no ambiente compartilhado.

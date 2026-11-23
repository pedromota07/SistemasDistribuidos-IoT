# Sistema Distribuído de Monitoramento IoT

> **Atualização de desenvolvimento (23/11/2026):** o produtor de câmera está migrando de MinIO para **SeaweedFS único**, em PR própria. O código novo preserva o evento MQTT, usa credenciais S3 de privilégio mínimo e mantém intactos volumes MinIO antigos. **Não equivale a implantação no computador do anfitrião**. Guia atual: [retirada MinIO](docs/retirada_minio.md) e [publicação/deploy](docs/guia_publicacao_deploy_equipe.md). As seções abaixo sobre MinIO descrevem **etapas históricas**, não a configuração da nova PR.

## Acessar a mesma base em equipe

Um computador da equipe hospeda a API, o PostgreSQL, o SeaweedFS e o worker. Quem estiver em
outra rede acessa essa API por HTTPS. Todas as contas consultam os dados do mesmo anfitrião.
Subir o Compose em outro clone cria um ambiente independente.

**No computador que já contém os dados**, mantenha o Docker e a API em execução. Na raiz
do projeto, confira a API local com `python -B scripts/compartilhar_api.py --verificar`.
No Windows, instale o Microsoft Dev Tunnels com `winget install --id Microsoft.devtunnel --exact`
e abra um novo PowerShell. Quando estiver pronto para autorizar o compartilhamento, execute:

```powershell
devtunnel user login -g
python -B scripts/compartilhar_api.py
```

O script verifica a API em loopback e usa `devtunnel create --repo` para vincular o túnel
temporário ao repositório privado `pedromota07/SistemasDistribuidos-IoT`. Ele confere o ID
GitHub do repositório e a permissão exclusiva de conexão antes de encaminhar a porta da API.
Envie à equipe o endereço HTTPS indicado em **Connect via browser**, acrescentando `/docs`
ao endereço do serviço. O computador e o terminal precisam ficar ativos. Ctrl+C encerra a
sessão, e uma nova execução pode gerar outro endereço.

**Para cada colaborador**, um administrador da aplicação cria uma conta com papel `cliente`
em `POST /usuarios`. O primeiro administrador pode ser criado no anfitrião com
`python -B scripts/criar_administrador.py`.

1. Abra o endereço HTTPS de `/docs` e entre no túnel com a conta GitHub que tem acesso ao projeto.
2. No Swagger, execute `POST /autenticacao/entrar` com o usuário e a senha **da aplicação**.
3. Copie o `access_token`, clique em **Authorize**, cole o token em **UsuarioHumano** e teste
   `GET /usuarios/eu`. Para consultar uma foto compartilhada, use o mesmo `foto_id` em
   `GET /api/fotografias/{foto_id}`. O envio de fotos exige papel `administrador`.

O túnel encaminha somente a API. Os volumes de dados e as credenciais ficam no anfitrião.
A consulta de sensores depende da fonte InfluxDB de leitura configurada nesse computador.
[Instalação do Dev Tunnels](https://learn.microsoft.com/azure/developer/dev-tunnels/get-started).

## Análise de imagens com YOLOv8 e Tesseract (pipeline v3)

Cada foto confirmada no SeaweedFS gera, **na mesma transação PostgreSQL**, uma tarefa de
análise. O worker separado `analise-imagens` (CPU, sem internet, S3 somente leitura) reclama
tarefas com reserva e expiração, confere o hash do original, executa **YOLOv8s** (classes COCO
`cup`, `vase`, `potted plant`) e **Tesseract** (`por+eng`). Por padrão, o worker procura texto
depois de detectar um objeto dessas classes. Os resultados
ficam em `app.resultados_analise`/`app.deteccoes_analise` e são lidos por
`GET /api/fotografias/{foto_id}/analise`, sem disparar inferência. O upload não espera a IA.

- [Análise de imagens: fluxo, modelo, lease, configuração e segurança](docs/analise_imagens.md).
- [Relatório de execução da Etapa 6](docs/relatorio_analise_imagens.md).
- [Diagnóstico da leitura de etiquetas e caracteres isolados](docs/relatorio_diagnostico_ocr.md).

Na Etapa 6 original passaram **161 testes unitários** (23 raiz, 94 `auth-api`, 8 câmera, 36 worker) e **30 de integração**
(9 autenticação/sensores, 9 fotografias, 12 análise), mais inferência **real** de YOLOv8 e
Tesseract persistida e consultada pela API.

```powershell
python -B scripts/inicializar_ambiente_local.py                      # gera .secrets/metadata-worker-password
docker compose --profile infra-v2 up -d --wait metadata-db seaweedfs
docker compose --profile tools build infra-validation
python -B scripts/validar_infraestrutura.py                          # prepara fotos-dev e verifica gravação/leitura
docker compose --profile tools build migracao-usuarios
docker compose --profile tools run --rm --no-deps migracao-usuarios  # aplica as migrações pendentes
docker compose --profile infra-v2 up -d --build --wait metadata-db seaweedfs auth-api analise-imagens
```

A imagem do worker tem cerca de 2,7 GB (PyTorch CPU) e o primeiro build demora alguns minutos.
O worker usa até 2 GiB de memória (`mem_limit`).

## Etapa 5 — fotografias originais com EXIF (19/11/2026)

A API recebe fotografias JPEG/PNG originais de **administradores** autenticados,
guarda os bytes inalterados no **SeaweedFS** (bucket privado `fotos-dev`) e os
metadados no **PostgreSQL** (`app.fotografias`), vinculados por `foto_id`, chave,
tamanho e SHA-256. O horário de captura vem do EXIF (`DateTimeOriginal` e
`OffsetTimeOriginal`); sem fuso, nada é presumido, e a hora de envio fica em campo
separado. Clientes e administradores consultam metadados e baixam o original pela
API, sem acesso S3 direto. YOLO/OCR **não** foram implementados.

- [Fotografias: rotas, validação, EXIF, consistência, configuração](docs/fotografias.md).
- [Relatório de execução da Etapa 5](docs/relatorio_fotografias.md).

Testes aprovados: **121 unitários** (23 raiz, 90 `auth-api`, 8 câmera) e **18 de
integração** (9 autenticação/sensores + 9 fotografias com PostgreSQL e SeaweedFS
reais), mais conferência de linha e objeto após reiniciar `metadata-db` e `seaweedfs`.

```powershell
# Gera os secrets da API (uploader/reader) sem sobrescrever os existentes
python -B scripts/inicializar_ambiente_local.py
# Aplica migrações pendentes (002 já existente, 003 fotografias) com a conta de migração
docker compose --profile tools build migracao-usuarios
docker compose --profile tools run --rm --no-deps migracao-usuarios
# Recria somente a API
docker compose --profile infra-v2 up -d --build --no-deps auth-api
# Testes: unidades, integração de fotografias (opcional: --reinicio) e regressão
docker compose --profile tools build infra-validation validacao-fotografias validacao-usuarios
docker compose --profile tools run --rm --no-deps infra-validation
python -B scripts/validar_fotografias.py
python -B scripts/validar_autenticacao.py
```

Exemplo (o `$token` vem do login de um administrador, como na seção da Etapa 4):

```powershell
curl.exe -s -X POST http://127.0.0.1:8000/api/fotografias -H "Authorization: Bearer $token" -F "arquivo=@foto.jpg;type=image/jpeg"
curl.exe -s -H "Authorization: Bearer $token" -o original.jpg "http://127.0.0.1:8000/api/fotografias/<foto_id>/arquivo"
```

## Etapa 4 — consulta de sensores somente leitura (19/11/2026)

A API existente oferece `GET /api/sensores/leituras?inicio=<RFC3339>&fim=<RFC3339>`
para pessoas autenticadas com papel `cliente` ou `administrador`. A rota consulta o
InfluxDB do professor **apenas** por `POST /api/v2/query`, com Flux montado pelo
servidor, intervalo `[inicio,fim)` em UTC (máximo padrão de 7 dias) e teto de
leituras. Cada leitura mantém instante, campo, valor (`null` se vazio) e tags.

- [Consulta de sensores: fluxo, contrato, configuração, testes e limitações](docs/consulta_sensores.md).
- [Relatório de execução da Etapa 4: evidências, testes, riscos e critérios](docs/relatorio_consulta_sensores.md).

**Conexão real: pendente de URL/organização/bucket/measurement/token read-only/rede.**
Sem essas variáveis no `.env` (`*_INFLUX_LEITURA`), a rota responde 503 e o login
continua funcionando. A validação usou fixture CSV e servidor HTTP local de teste.

Testes aprovados: **86 unitários** (22 raiz, 56 `auth-api`, 8 câmera) e **9 de
integração** com PostgreSQL isolado, incluindo login real → consulta → fonte local.

```powershell
# Suítes unitárias com dependências fixadas (sem acessar a VPS)
docker compose --profile tools build infra-validation
docker compose --profile tools run --rm --no-deps infra-validation
# Integração em banco PostgreSQL de prova separado
docker compose --profile tools build validacao-usuarios
python -B scripts/validar_autenticacao.py
# Recriar somente a API após alterar código ou .env
docker compose --profile infra-v2 up -d --build --no-deps auth-api
```

Exemplo de consumo (o token é obtido no login e nunca deve ser versionado):

```powershell
$credencial = Get-Credential -Message 'Login da API'
$corpo = @{ nome_usuario = $credencial.UserName; senha = $credencial.GetNetworkCredential().Password } | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/autenticacao/entrar -ContentType 'application/json' -Body $corpo).access_token
$parametros = 'inicio=2026-01-01T00:00:00-03:00&fim=2026-01-02T00:00:00-03:00'
Invoke-RestMethod "http://127.0.0.1:8000/api/sensores/leituras?$parametros" -Headers @{ Authorization = "Bearer $token" }
```

```bash
# Equivalente com curl; TOKEN vem do login, nunca de arquivo versionado.
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://127.0.0.1:8000/api/sensores/leituras?inicio=2026-01-01T03:00:00Z&fim=2026-01-02T03:00:00Z"
```

## Etapa 3 — autenticação humana (18–19/11/2026)

A API existente agora autentica pessoas com os papéis `cliente` e `administrador`,
usa bcrypt e persiste contas no PostgreSQL. O OAuth2 de aplicações permanece
separado. As rotas humanas são `/autenticacao/entrar`, `/usuarios/eu`, `/usuarios`
e `/usuarios/{identificador}`. JWT humano e de serviço não são intercambiáveis.

- [Autenticação: fluxo, contratos, migração, testes e limitações](docs/autenticacao.md).
- [Contratos implementados e propostas futuras](docs/contratos.md).
- [Arquitetura atual e evolução planejada](docs/arquitetura_alvo.md).

Foram aprovados **59 testes unitários e 8 de integração com PostgreSQL real**,
incluindo as 40 unidades anteriores. A migração foi aplicada à base local existente
e reexecutada com segurança. A API responde em `http://127.0.0.1:8000`; a base de
uso está sem usuários, aguardando o cadastro interativo do primeiro administrador.
As contas sintéticas estão somente no banco isolado de teste, mantido como prova.

No PowerShell, na raiz, após a preparação e migração descritas no documento:

```powershell
# Operador escolhe login/senha; senha sem eco, sem argumento ou valor padrão.
python -B scripts/criar_administrador.py
# Testes: mantêm os contêineres encerrados e criam um banco de prova separado.
$nomeTeste = 'testes-autenticacao-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $nomeTeste infra-validation
python -B scripts/validar_autenticacao.py
docker compose --profile infra-v2 --profile tools config --quiet
Invoke-RestMethod http://127.0.0.1:8000/health
```

`auth-api` agora pertence ao perfil `infra-v2` e depende do PostgreSQL.
Tokens legados emitidos antes da inclusão de `tipo=servico` devem ser emitidos
novamente. O novo segredo é `SEGREDO_JWT_USUARIOS`; o inicializador preserva os
valores anteriores. Não há conta administrativa ou senha predefinida.

Consulta ao professor, upload HTTP, EXIF, YOLO/Tesseract, consulta integrada,
Nginx e painel continuam futuros. Não foram feitos commit, merge ou push.
As seções a seguir são registros anteriores; os comandos atuais de autenticação,
build e migração estão em [docs/autenticacao.md](docs/autenticacao.md).

## Histórico da Etapa 2 — arquitetura e infraestrutura reproduzível (18/11/2026)

Esta seção descreve a etapa solicitada após o diagnóstico local. As seções antigas
“Etapas 0B–4” abaixo são o histórico anterior do repositório, com outra numeração.
Não execute os E2E antigos para validar esta etapa: eles podem escrever/excluir
dados ou reiniciar serviços legados.

- [Arquitetura-alvo e fronteiras](docs/arquitetura_alvo.md).
- [Contratos propostos para etapas 3–7](docs/contratos.md).
- [Decisão PostgreSQL/SeaweedFS e limites](docs/adr/0001-infraestrutura.md).
- [Relatório e resultados reais da Etapa 2](docs/relatorio_infraestrutura.md).

Foram adicionados SeaweedFS privado via S3 e PostgreSQL, opt-in no perfil
`infra-v2`, com rede interna e volumes próprios. MinIO e sua configuração continuam
preservados; a câmera ainda usa MinIO. Na conclusão da Etapa 2, login humano, upload HTTP, EXIF,
YOLOv8/Tesseract, leitor remoto, consulta temporal e Nginx não foram implementados.

### Preparar sem mostrar segredos

Abra o Docker Desktop e aguarde o Engine. No PowerShell, na raiz:

```powershell
git status --short --branch
docker context ls
docker info --format '{{.ServerVersion}}'
python -B scripts/inicializar_ambiente_local.py
git check-ignore .env .secrets/seaweed-s3.json
docker compose --profile infra-v2 --profile tools config --quiet
```

O gerador inspecionado cria `.env` somente se não existir; acrescenta variáveis
novas sem trocar valores existentes e cria `.secrets/` em arquivos exclusivos.
Reexecução idêntica preserva os arquivos. Divergência entre `.env` e segredo já
materializado interrompe a operação; não é mecanismo automático de rotação.
Os scripts de inicialização PostgreSQL também não redefinem contas em volume existente.

Variáveis novas exigidas pelo gerador (somente nomes):
`METADATA_ADMIN_PASSWORD`, `METADATA_APP_PASSWORD`,
`SEAWEED_ADMIN_ACCESS_KEY`, `SEAWEED_ADMIN_SECRET_KEY`,
`SEAWEED_UPLOAD_ACCESS_KEY`, `SEAWEED_UPLOAD_SECRET_KEY`,
`SEAWEED_READ_ACCESS_KEY`, `SEAWEED_READ_SECRET_KEY`.
As variáveis legadas continuam necessárias para interpolar o Compose completo:
`INFLUXDB_USERNAME`, `INFLUXDB_PASSWORD`, `INFLUXDB_ADMIN_TOKEN`, `INFLUXDB_ORG`,
`MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`, `AUTH_CLIENT_ID`, `AUTH_CLIENT_SECRET`,
`AUTH_JWT_SECRET`, `AUTH_ISSUER`, `AUTH_AUDIENCE`.

Não imprimir `.env`, `.secrets`, tokens, `docker inspect` completo nem
`docker compose config` sem `--quiet`. `.gitignore` e `.dockerignore` excluem os
segredos. O diretório deste projeto pode ser sincronizado pelo OneDrive; essas
exclusões de Git/Docker não desabilitam sincronização ou backups do usuário.

### Subir somente a infraestrutura nova

Antes de criar recursos, inventarie o estado. Os comandos abaixo acrescentam
somente os serviços nomeados, a rede `infra-v2-net` e os volumes
`seaweedfs_v2_data`/`metadata_v2_data`, prefixados pelo projeto Compose.

```powershell
docker ps -a --format '{{.Names}} | {{.Status}}'
docker volume ls --format '{{.Name}}'
docker compose --profile infra-v2 up -d --no-deps --no-recreate seaweedfs metadata-db
docker compose --profile infra-v2 ps -a
docker compose --profile tools build infra-validation
```

`--no-recreate` preserva contêineres existentes. Se a configuração mudar, não
force recriação: planeje a aplicação dessa mudança preservando dados. Não rode
`up` sem nomes, `down -v`, prune ou comandos de limpeza. Não monte o volume MinIO
nos serviços novos. O banco PostgreSQL não publica porta; o endpoint S3 testado
é `http://seaweedfs:8333` na rede interna. O vínculo loopback declarado para 8333
não foi publicado efetivamente por este Docker Engine na rede `internal`;
portanto os testes não dependem de acesso pelo host/navegador.

### Testes reproduzíveis sem exclusões

As unidades executam em Python 3.11, com as versões de auth/câmera e psycopg
declaradas nos arquivos de requisitos. As 28 dependências resolvidas, inclusive
transitivas, estão fixadas em `infra/validation/constraints.txt` para o runner;
o build também executa `pip check`. Não instalam pacotes no Python do host.
O contêiner é mantido após o teste, sem `--rm`; um nome único evita conflitos:

```powershell
$testeNome = 'etapa02-unit-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $testeNome infra-validation
```

O runner separa raiz, auth e câmera. Para o teste de armazenamento, revise antes
`scripts/validar_infraestrutura.py` e `scripts/testar_armazenamento.py`. Ele grava um PNG
sintético de 8×8 e uma linha SQL com UUID próprio. Não exclui dados nem contêineres.

```powershell
# Grava/le sem reiniciar:
python -B scripts/validar_infraestrutura.py

# Tambem testa persistencia: SOMENTE os dois servicos novos, apos verificar isolamento:
python -B scripts/validar_infraestrutura.py --restart-isolated
```

Antes do reinício, o validador confirma labels de desenvolvimento, nomes dos
volumes, rede exclusiva e ausência de montagem desses volumes por outros
contêineres. Recusa continuar se a verificação falhar. Após reinício, confere os
mesmos IDs de contêiner/volume, bytes, hash, metadados, privacidade e registro SQL.
O modo sem reinício registra persistência como `not_executed`; não equivale ao
teste completo. Evidências sem segredos ficam em `.local/etapa02-<uuid>.json`.
Objetos, linhas e contêineres de teste permanecem identificados; não há limpeza automática.

### Diagnosticar Docker com segurança

Na auditoria inicial, o sandbox não acessava `~/.docker/config.json` e caía no
pipe padrão. Fora dele, o contexto real era `desktop-linux`, mas o Desktop estava
parado. Iniciar o Docker Desktop recuperou o Engine sem mudar permissões. Se o
problema voltar, confira processo/GUI, contexto e `docker info` num PowerShell
normal. Não copie credenciais para o repositório nem use alterações amplas de ACL.
Não use reset de fábrica, remoção de VHD/volumes ou reinstalação como diagnóstico.
Iniciar o daemon pode retomar contêineres com política automática: inventarie antes
de iniciar novos serviços. Nenhuma operação desta etapa deve acessar a VPS do professor.

---

Projeto acadêmico colaborativo para integrar leituras de sensores, fotografias e resultados de análise por horário. O broker MQTT, o simulador, a ingestão no InfluxDB, o armazenamento de objetos, a API local de autenticação OAuth2/JWT e um produtor de imagens com metadados MQTT estão implementados. A integração com webcam física, a API de correlação e a visão computacional permanecem como etapas futuras.

## Arquitetura atual

Os serviços compartilham a rede Docker `sd-net` (bridge). Cada integrante executa sua própria instalação e utiliza seu próprio `.env`.

| Serviço | Função | Acesso no computador |
| --- | --- | --- |
| Mosquitto | Broker MQTT para publicação e assinatura | `127.0.0.1:1883` |
| Sensor simulado | Microsserviço Python 3.11 publicando leituras MQTT | Somente rede Docker |
| Ingestão MQTT | Consumidor Python que valida e persiste as leituras | Somente rede Docker |
| API de autenticação | Emite e valida JWT para serviços via OAuth2 client_credentials | <http://127.0.0.1:8000/docs> |
| Produtor de câmera | Imagem sintética ou arquivo JPEG/PNG → bucket privado `fotos` + evento MQTT | Somente rede Docker |
| InfluxDB OSS 2.7.12 | Séries temporais; bucket `sensores` | <http://127.0.0.1:8086> |
| MinIO | Objetos S3; bucket privado `fotos` | API: <http://127.0.0.1:9000> |
| Console MinIO | Administração e navegação pelos objetos | <http://127.0.0.1:9001> |
| `minio-init` | Cria `fotos` e remove permissões anônimas | Executa uma vez e termina com código 0 |

Na rede Docker, os serviços utilizam `mosquitto:1883`, `influxdb:8086` e `minio:9000`. O simulador publica eventos no tópico MQTT `sensores/<id>/leituras`. O serviço `sensor-ingestor` assina `sensores/+/leituras`, valida as mensagens e grava a medição `leitura_sensor` no bucket `sensores` do InfluxDB usando o horário original do produtor.

Os volumes nomeados são `mosquitto_data`, `influxdb_data`, `influxdb_config` e `minio_data`. O Compose acrescenta o nome do projeto aos recursos. As leituras dos sensores são armazenadas com timestamps UTC em nanossegundos; as imagens ficam no bucket privado `fotos` e são referenciadas pelos metadados MQTT.

## Pré-requisitos

- Docker Desktop em execução, com containers Linux e Docker Compose v2 ou superior.
- Python 3.10+ para gerar a configuração e executar os testes; os scripts usam somente a biblioteca padrão.
- Acesso ao Docker Hub e ao GitHub Container Registry (GHCR) para baixar as imagens.
- Portas locais 1883, 8000, 8086, 9000 e 9001 disponíveis.

O MinIO usa uma imagem comunitária, fixada por versão e digest. As versões efetivamente verificadas, a origem e as limitações estão em [docs/decisoes.md](docs/decisoes.md).

## Configuração local

Execute na raiz do repositório:

```powershell
python scripts/init_env.py
git check-ignore .env
docker compose config --quiet
```

O gerador lê `.env.example` e cria `.env` com senhas aleatórias de 256 bits e token de 512 bits, sem exibi-los. Se `.env` já existir, ele termina sem sobrescrever o arquivo. A execução que concluiu a etapa já corrigiu o `.env` local; não é necessário gerá-lo novamente nessa instalação.

| Variável | Finalidade |
| --- | --- |
| `INFLUXDB_USERNAME` | Usuário administrativo criado na inicialização |
| `INFLUXDB_PASSWORD` | Senha local desse usuário |
| `INFLUXDB_ADMIN_TOKEN` | Token administrativo para a API do InfluxDB |
| `INFLUXDB_ORG` | Organização à qual pertence o bucket `sensores` |
| `MINIO_ROOT_USER` | Usuário administrativo do MinIO |
| `MINIO_ROOT_PASSWORD` | Senha local do MinIO |
| `AUTH_CLIENT_ID` | Identificador do cliente OAuth2 local |
| `AUTH_CLIENT_SECRET` | Credencial secreta do cliente OAuth2 |
| `AUTH_JWT_SECRET` | Chave local de assinatura JWT HS256 |
| `AUTH_ISSUER` | Identificador do emissor dos tokens |
| `AUTH_AUDIENCE` | Identificador da API que recebe os tokens |

Todos são obrigatórios. Ajuste os nomes de usuário e a organização antes do primeiro início, se necessário. Use o gerador para senhas sem caracteres que exigiriam codificação na URL usada pelo cliente `mc`. Não use os valores demonstrativos das senhas e do token de `.env.example`.

As variáveis de setup do InfluxDB são aplicadas apenas quando o volume está vazio. Alterar `.env` depois não altera usuários, token, organização ou bucket existentes: mudanças devem ser realizadas no próprio InfluxDB. Mantenha o `.env` correspondente aos volumes e não o regenere para tentar recuperar acesso.

O `.env` fica excluído do Git. Não publique seu conteúdo nem a saída de `docker compose config` sem `--quiet`, pois essa saída inclui os valores resolvidos. Usuários com acesso ao Docker local podem inspecionar variáveis dos containers; esta configuração é destinada ao desenvolvimento local.

## Iniciar, acessar e encerrar

```powershell
docker compose config --quiet
docker compose up -d
docker compose ps -a
```

Após a inicialização, InfluxDB e MinIO devem apresentar `healthy`, Mosquitto deve estar em execução, e `minio-init` deve terminar com código 0. O helper aguarda o healthcheck do MinIO, cria `fotos` se necessário e aplica a política privada. Sua execução pode ser repetida sem apagar o bucket ou seus objetos:

```powershell
# Comando legado descontinuado: minio-init removido do Compose atual.
```

No InfluxDB, entre com `INFLUXDB_USERNAME` e `INFLUXDB_PASSWORD` e confira o bucket `sensores` na organização configurada. No console MinIO, use `MINIO_ROOT_USER` e `MINIO_ROOT_PASSWORD` e confira `fotos`. Leia esses valores somente no `.env` local.

Para parar temporariamente ou encerrar os containers preservando os volumes:

```powershell
docker compose stop
# Ou, para remover os containers e a rede do Compose, mantendo os dados:
docker compose down
```

Para iniciar novamente, use `docker compose up -d`. Não acrescente `-v` ao encerramento: isso removeria os volumes e seus dados. Volumes persistentes não substituem backups e não oferecem redundância entre máquinas.

## Validar MQTT manualmente

No primeiro terminal, deixe a assinatura aguardando:

```powershell
docker compose exec mosquitto mosquitto_sub -h localhost -t teste/sd
```

No segundo terminal:

```powershell
docker compose exec mosquitto mosquitto_pub -h localhost -t teste/sd -m validacao
```

O primeiro terminal deve receber `validacao`. Use `Ctrl+C` para encerrar a assinatura.

## Etapa 1 — Sensor simulado (Python + MQTT)

Inicie o produtor MQTT com o Compose:

```powershell
docker compose up -d --build sensor-simulator
docker compose logs -f sensor-simulator
```

O serviço aguarda o Mosquitto ficar saudável e publica no tópico `sensores/sensor-01/leituras` a cada cinco segundos, após confirmar o envio anterior. Os eventos contêm `event_id`, `sensor_id`, `timestamp` (UTC ISO 8601 com milissegundos), `tipo`, `valor` e `unidade`. Cada evento mantém um identificador próprio, importante para deduplicar uma entrega QoS 1 que seja repetida. O simulador utiliza temperatura com tendência suave e pequeno ruído, não medições reais.

Para acompanhar as mensagens, sem outros serviços Python:

```powershell
docker compose exec mosquitto mosquitto_sub -h localhost -t 'sensores/+/leituras' -v -C 3
```

Opcionalmente, altere no `.env` `SENSOR_ID`, `SENSOR_TYPE`, `SENSOR_UNIT`, `SENSOR_INTERVAL_SECONDS`, `SENSOR_BASE_VALUE`, `SENSOR_AMPLITUDE` e `SENSOR_NOISE` (padrões documentados no `.env.example`). Recrie o serviço após mudar parâmetros: `docker compose up -d --force-recreate sensor-simulator`.

Teste unitário local (Python 3.10+):

```powershell
python -m unittest discover -s tests -v
```

Teste de integração, incluindo publicação real e reconexão após reiniciar apenas o broker:

```powershell
python -u scripts/test_sensor_e2e.py --reconnect
```

O simulador possui reconexão MQTT com espera crescente de 1 a 30 s e confirma as publicações com QoS 1. Não guarda uma fila durável entre reinícios do processo. O contrato, as limitações e a substituição por um sensor real estão em [services/sensor-simulator/README.md](services/sensor-simulator/README.md).

**A Etapa 2 acrescentou a persistência dessas leituras no InfluxDB**, por meio de um consumidor independente.

### Validação da Etapa 1 — 16/11/2026

- Cinco testes unitários aprovados (modelo de leitura, formato, horário UTC, valores e variação suave).
- Container Python 3.11 criado e iniciado; usuário de execução sem privilégios de root (`uid=10001`).
- Três mensagens MQTT recebidas com JSON, `event_id` único e timestamps UTC válidos.
- Após reiniciar o Mosquitto, duas novas mensagens foram recebidas sem reiniciar manualmente o simulador.
- A suíte de regressão da infraestrutura da Etapa 0B passou, inclusive persistência após reinícios.
- `docker compose config --quiet` e auditoria de arquivos sensíveis passaram.

O teste de reconexão verifica um reinício real do broker, não uma indisponibilidade de rede de longa duração.

## Etapa 2 — Ingestão MQTT no InfluxDB

O serviço `sensor-ingestor` recebe eventos do tópico `sensores/+/leituras`, verifica o contrato JSON e grava cada leitura na medição `leitura_sensor` do bucket `sensores`.

O registro possui tags `sensor_id`, `tipo` e `unidade`; os fields são `valor` e `event_id`. O timestamp é preservado a partir do produtor, sem substituí-lo pelo horário de recebimento. O consumidor usa QoS 1 e ACK manual após a confirmação da escrita no InfluxDB.

```powershell
docker compose up -d --build sensor-ingestor
docker compose logs -f sensor-ingestor
python -m unittest discover -s tests -v
python -u scripts/test_ingestion_e2e.py
python -u scripts/test_ingestion_e2e.py --outage
```

**Atenção:** o teste `--outage` interrompe temporariamente o InfluxDB e depois o reinicia, sem remover volumes. O teste usa identificadores exclusivos e apaga apenas os próprios pontos.

No ambiente local, o consumidor recebe temporariamente o token administrativo do InfluxDB via `.env`. Antes de expor o sistema em rede, será necessário substituí-lo por um token com permissão exclusiva de escrita e configurar autenticação no broker. O consumidor não publica nenhuma porta no host.

Os limites de fila, retransmissão, idempotência e recuperação estão explicados em [services/sensor-ingestor/README.md](services/sensor-ingestor/README.md).

**Validação da Etapa 2 (16/11/2026):** 13 testes unitários aprovados; leitura real persistida via MQTT com timestamp e UUID; evento repetido sem duplicar ponto; JSON inválido isolado; escrita pendente recuperada após reiniciar o InfluxDB. A suíte de regressão da infraestrutura, incluindo persistência após reinicialização, também foi aprovada. Os testes integrados removeram apenas os registros exclusivos de cada execução.

## Etapa 3 — Autenticação de serviços OAuth2/JWT

O serviço `auth-api` implementa **OAuth2 client_credentials**, apropriado para autenticar aplicações entre si em um ambiente local. Ele emite JWT com assinatura HS256, expiração de 15 minutos, emissor e público específicos. O acesso à rota `/api/protegido` exige um Bearer JWT com escopo `sensores:ler`; `/api/administracao` exige o escopo `sensores:administrar`, não concedido ao cliente demonstrativo.

Na instalação atual, gere somente as variáveis novas no `.env` existente:

```powershell
python scripts/init_auth_env.py
docker compose config --quiet
docker compose up -d --build auth-api
docker compose ps
```

Para novas instalações, `python scripts/init_env.py` já cria todas as variáveis necessárias (bancos e autenticação), sem sobrescrever um `.env` existente.

Endpoints locais: <http://127.0.0.1:8000/health>, <http://127.0.0.1:8000/oauth/token> e [documentação interativa](http://127.0.0.1:8000/docs). O endpoint `POST /oauth/token` exige `grant_type=client_credentials` e credenciais via HTTP Basic. Nunca mostre ou envie as credenciais e o JWT ao GitHub ou aos logs.

```powershell
docker compose exec -T auth-api python -m unittest discover -s tests -v
python -u scripts/test_auth_e2e.py
```

Os testes validam assinatura, expiração, escopos, recusas de token ou cliente inválido e comportamento após reiniciar o container. Detalhes em [services/auth-api/README.md](services/auth-api/README.md).

**Validação da Etapa 3 — 16/11/2026:** 12 testes unitários de autenticação aprovados, incluindo expiração e validação de assinatura, emissor e público. O teste HTTP aprovou credenciais válidas e inválidas, grant e escopos recusados, recurso privado autorizado, acesso administrativo negado, token adulterado rejeitado, OpenAPI e persistência da validade após reiniciar o container. A regressão da infraestrutura anterior também passou.

**Limites:** esse fluxo não autentica pessoas e não protege automaticamente MQTT, MinIO ou InfluxDB. A API protegida atual é uma rota demonstrativa. Para login humano, será necessário um provedor OIDC com Authorization Code + PKCE. A versão local utiliza HTTP restrito a `127.0.0.1`, sem TLS, revogação de tokens, rotação automatizada de chaves ou controle de tentativas. Não deve ser exposta diretamente à internet.

## Etapa 4 histórica — Imagens no MinIO e metadados MQTT (substituída pelo SeaweedFS)

> Os comandos e resultados do MinIO nesta seção são registros de 16/11/2026. **Não execute os comandos de inicialização/reinício do MinIO no projeto novo**. A câmera atual usa SeaweedFS e o teste integrado atualizado está em `services/camera-producer/README.md`.

O serviço `camera-producer` gera uma cena sintética JPEG ou lê uma fotografia JPEG/PNG local, envia a imagem para o bucket privado `fotos` e somente após o upload confirmado publica os metadados no tópico `cameras/<camera_id>/capturas` com QoS 1. O evento inclui `event_id`, `camera_id`, horário UTC de captura, `object_key`, bucket, MIME, tamanho em bytes e SHA-256. O horário da captura permitirá relacionar a imagem às leituras do sensor em uma etapa posterior.

**A fonte padrão é simulada e não acessa uma câmera física.** Para usar uma fotografia real, coloque o arquivo em `camera-input/foto.jpg` (diretório ignorado pelo Git), configure `CAMERA_SOURCE=file` no `.env` e recrie o container. O nome e o intervalo da câmera também podem ser ajustados via `CAMERA_ID` e `CAMERA_INTERVAL_SECONDS`.

```powershell
docker compose up -d --build camera-producer
docker compose logs -f camera-producer
docker compose exec mosquitto mosquitto_sub -h localhost -t 'cameras/+/capturas' -v -C 2
docker compose exec -T camera-producer python -m unittest discover -s tests -v
python -B scripts/test_camera_e2e.py --executar  # teste atual em projeto isolado
```

O teste integrado utiliza identificadores exclusivos de câmera, sem alterar o serviço principal. Confere dois JPEGs sintéticos e um PNG carregado do diretório local, upload ao MinIO, anúncios MQTT, SHA-256, tamanho, MIME e acesso anônimo negado. Com `--persistence`, reinicia o MinIO e reinicializa o bucket. Na limpeza, exclui **somente os prefixos S3 temporários criados pelo teste**, preservando as fotografias da câmera principal.

**Validação da Etapa 4 (16/11/2026):** oito testes unitários da câmera aprovados; duas imagens JPEG sintéticas e uma imagem PNG de arquivo testadas de ponta a ponta, com verificação de SHA-256, tamanho e MIME; acesso anônimo recusado (HTTP 403); persistência comprovada após reinício do MinIO e execução do inicializador idempotente do bucket. O teste foi corrigido para usar câmeras isoladas e não remover dados do produtor principal. Os 25 testes unitários das Etapas 1–3 e as regressões de MQTT, ingestão no InfluxDB e autenticação também passaram.

Para interromper a produção periódica e evitar acúmulo de arquivos no MinIO: `docker compose stop camera-producer`.

**Limitações:** a imagem padrão é sintética; a integração direta com webcam do Windows não foi feita. A publicação MQTT pode ser repetida após falha e objetos sem anúncio podem surgir se o processo encerrar entre upload e publicação. O serviço usa credenciais administrativas do MinIO apenas no ambiente local; uma versão exposta em rede deverá usar credencial restrita de escrita. Leia [services/camera-producer/README.md](services/camera-producer/README.md) para detalhes.

## Testar buckets, acesso privado e persistência

Com os serviços iniciados:

```powershell
python -B scripts/test_infra.py  # diagnóstico atual, somente leitura
```

O teste valida a configuração, o estado dos serviços, os healthchecks do InfluxDB e do MinIO, a saída do helper, a rede compartilhada, os volumes e os vínculos de portas em loopback. Em seguida:

1. Publica e recebe uma mensagem MQTT com QoS 1.
2. Consulta a saúde HTTP do InfluxDB e lista `sensores` com autenticação na organização configurada.
3. Acessa a API e o console do MinIO, confirma `fotos` e sua política privada.
4. Grava e consulta um ponto com timestamp UTC e um objeto de teste com identificador exclusivo.
5. Confirma HTTP 403 para listagem, leitura e escrita anônimas no bucket.
6. Executa `minio-init` duas vezes e confirma que o objeto continua intacto.
7. Reinicia Mosquitto, InfluxDB e MinIO, sem remover volumes, e lê o mesmo ponto e o mesmo objeto. Confere novamente MQTT e o bloqueio da leitura anônima.
8. Remove somente o ponto e o objeto criados pela execução.

Sem `--persistence`, o teste não reinicia containers e informa que a persistência não foi exercitada. Em caso de falha, termina com código diferente de zero; os dados de teste podem permanecer identificados pelo ID impresso para investigação. O script não imprime senhas ou tokens. Se uma variável do terminal divergir do `.env`, ele interrompe o teste para evitar validar a instalação errada.

Confira também os logs localmente, sem compartilhar credenciais ou dumps de configuração:

```powershell
docker compose logs --tail 100 mosquitto influxdb minio minio-init
```

## Validação da Etapa 0B

Em 16/11/2026 foram executados com sucesso: validação do Compose; inicialização; healthchecks; publicação/assinatura MQTT antes e depois do reinício; endpoints HTTP; existência dos dois buckets; gravação e leitura autenticadas; negação de acesso anônimo; inicialização idempotente; persistência após reiniciar os três containers. Os dados exclusivos do teste foram removidos após a validação.

Os logs não apresentaram falhas operacionais relevantes. Foram observados o aviso de implantação MinIO com um único disco/nó, sem alta disponibilidade, e o aviso de argumento interno `nats-port` descontinuado no InfluxDB. Ambos estão registrados em [docs/decisoes.md](docs/decisoes.md).

## Segurança e próximos passos

Todas as portas publicadas ficam em `127.0.0.1`. O MQTT mantém a configuração anônima local da Etapa 0A; autenticação e ACLs deverão ser tratadas antes de uso em rede. O bucket `fotos` não permite acesso público. As credenciais administrativas dos bancos servem para configuração local; futuras aplicações deverão receber permissões apropriadas ao seu papel.

Concluído: infraestrutura MQTT, InfluxDB e MinIO; sensor simulado e ingestor MQTT; autenticação local entre serviços com OAuth2 client_credentials e JWT; produtor de imagens sintéticas ou arquivos JPEG/PNG com upload privado no MinIO e metadados MQTT. Pendentes: captura diretamente de webcam física, login de usuários por OIDC, API de correlação temporal e YOLO/Tesseract. Dashboard, frontend e CI/CD não foram implementados.

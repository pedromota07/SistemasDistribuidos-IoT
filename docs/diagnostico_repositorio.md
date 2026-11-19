# Etapa 1 — Diagnóstico local do Sistema Distribuído de Monitoramento Agrícola

> Registro histórico: preserva o estado observado na etapa original. A autenticação humana posterior está documentada em [autenticação](autenticacao.md).

Data: 18/11/2026 (America/Sao_Paulo). Repositório: <https://github.com/pedromota07/SistemasDistribuidos-IoT.git>.

## 1. Escopo, evidências e preservação

Este diagnóstico descreve o código efetivamente presente na `main`, commit `608ef263b02bc572cd0ea22ade2f1b5e3558b3e6`. Não pressupõe autenticador, projeto ou serviço externo desenvolvido por colegas. As expressões “Etapa 0B”, “Etapa 2”, “Etapa 3” e “Etapa 4” nos documentos antigos são marcos históricos do repositório; não significam que as próximas etapas da solicitação atual tenham sido iniciadas.

Foram inspecionados os 50 arquivos versionados por meio de inventário e leitura dos arquivos de código, testes, infraestrutura e documentação. O conteúdo de `.env.example` não foi exibido nem utilizado como credencial. Não há `.env` nesta cópia. Foram examinadas as instruções disponíveis nos diretórios ancestrais e procurados arquivos `AGENTS.md`; nenhum foi encontrado.

Nenhum serviço foi iniciado, parado, reiniciado ou removido. Nenhum banco foi acessado, inclusive o do professor. Não houve criação de credenciais, instalação de dependências, alteração de código de aplicação, exclusão de arquivos existentes, checkout, fetch, pull, commit, merge ou push. A única entrega criada no repositório é este relatório. Os testes executados usaram `python -B` para evitar criação de bytecode.

As afirmações abaixo distinguem três níveis de evidência:

- **Implementado:** comportamento identificado em arquivos e funções reais.
- **Verificado nesta sessão:** comando ou teste executado e resultado observado.
- **Não verificado em execução:** depende de serviços/dependências indisponíveis ou de operações excluídas do escopo.

Os sucessos de integração registrados em 16/11/2026 no README e em `docs/decisoes.md` são relatos históricos, não resultados desta inspeção. As afirmações históricas sobre registros de imagens, manutenção e versões de binários também não foram revalidadas externamente.

## 2. Ambiente e estado do Git

Diretório de trabalho: `C:\Users\hugok\OneDrive\Documentos\Rural\SD\SistemasDistribuidos-IoT`.

| Verificação | Resultado observado | Consequência |
| --- | --- | --- |
| `git --version` | `2.54.0.windows.1` | Git disponível |
| `docker --version` | `29.5.3`, build `d1c06ef` | CLI disponível; não comprova daemon funcionando |
| `docker compose version` | `v5.1.4` | Plugin Compose disponível |
| `python --version` | `3.14.3` | Diferente do Python `3.11-slim` declarado nos quatro Dockerfiles |
| `docker info --format '{{.ServerVersion}}'` | Falha: pipe `docker_engine` não encontrado | Daemon inacessível no contexto observado; contêineres, imagens e volumes não puderam ser inventariados |
| Configuração pessoal do Docker | Aviso de acesso negado a `~/.docker/config.json` | Restrição observada; não foi aberto esse arquivo nem alterada sua permissão |
| `.env` | Ausente; `git check-ignore .env` confirma regra de exclusão | Implantação local ainda não preparada nesta cópia |
| `git status --short --branch` inicial | `main...origin/main`, sem alterações | Trabalho anterior preservado; clone desnecessário |
| Origem | URL corresponde ao repositório solicitado | Não foi necessário trocar remoto |
| HEAD local, `origin/main` e main pública | Mesmo SHA completo indicado na seção 1 | Cópia atualizada em relação à main consultada |

As referências públicas foram consultadas com `git ls-remote --symref origin HEAD refs/heads/main refs/heads/master` e `git ls-remote --heads origin`. A rede restrita bloqueou as primeiras tentativas; as consultas somente leitura foram repetidas com autorização de execução fora do sandbox. Não alteram referências locais. O HEAD remoto aponta para `main`; não foi retornada branch `master`.

| Branch remota confirmada | Commit |
| --- | --- |
| `main` | `608ef26` |
| `feat/camera-minio-mqtt` | `927429f` |
| `feat/mqtt-influxdb-ingestion` | `676922d` |
| `feat/oauth2-jwt-auth` | `bc4c9a8` |
| `feat/sensor-simulator` | `4ce1418` |

A única branch local listada é `main`. As referências de acompanhamento locais coincidem com as branches públicas consultadas.

Últimos oito commits, todos datados de 16/11/2026:

| Commit | Mensagem |
| --- | --- |
| `608ef26` | Merge pull request #4 from pedromota07/feat/camera-minio-mqtt |
| `927429f` | test: isola testes da camera e preserva imagens |
| `6218cde` | feat: captura imagens e publica metadados via MQTT |
| `91e77c7` | Merge pull request #3: autenticacao OAuth2/JWT para servicos |
| `bc4c9a8` | feat: implementa autenticacao OAuth2 JWT para servicos |
| `4aa6f91` | Merge pull request #2: persistencia MQTT no InfluxDB |
| `676922d` | feat: persiste leituras MQTT no InfluxDB |
| `c89b1f5` | Merge pull request #1 from pedromota07/feat/sensor-simulator |

## 3. Estrutura do repositório

```text
/
├── README.md                         visão geral, execução e validações históricas
├── docker-compose.yml                oito serviços, rede e volumes
├── .env.example                      modelo de configuração versionado (valores não reproduzidos)
├── .gitignore                        segredos, fotos locais, caches e pesos excluídos
├── .gitattributes                    scripts .sh com finais de linha LF
├── docs/
│   ├── decisoes.md                    justificativas e limitações anteriores
│   └── diagnostico_repositorio.md   este relatório, novo e sem commit
├── infra/
│   ├── mosquitto/mosquitto.conf
│   └── minio/init.sh
├── services/
│   ├── sensor-simulator/app/          __init__.py, sensor.py, main.py
│   ├── sensor-ingestor/ingestion/     __init__.py, contract.py, influx.py, main.py
│   ├── auth-api/
│   │   ├── auth_service/             __init__.py, tokens.py, main.py
│   │   └── tests/test_tokens.py
│   └── camera-producer/
│       ├── camera_app/               __init__.py, capture.py, metadata.py, storage.py, main.py
│       └── tests/test_camera.py
├── tests/
│   ├── test_sensor.py
│   └── test_ingestion.py
└── scripts/
    ├── init_env.py
    ├── init_auth_env.py
    ├── test_infra.py
    ├── test_sensor_e2e.py
    ├── test_ingestion_e2e.py
    ├── test_auth_e2e.py
    └── test_camera_e2e.py
```

Cada um dos quatro diretórios de aplicação contém ainda `README.md`, `Dockerfile`, `.dockerignore` e `requirements.txt`. Os `__init__.py` identificam os pacotes, sem lógica adicional de serviço. Não foram encontrados frontend, migrations, pipeline CI/CD, configuração Nginx, coleção Bruno, serviço SeaweedFS ou módulos de processamento YOLO/Tesseract.

O diretório `camera-input/`, previsto no Compose e ignorado pelo Git, não estava presente no inventário da raiz. Não foi criado. O Compose o monta em `/input` somente para leitura; isso não é um endpoint de upload.

## 4. Arquitetura e comunicação

```mermaid
flowchart LR
    S[Sensor simulado] -->|JSON / MQTT QoS 1| M[Mosquitto]
    M -->|sensores/+/leituras| I[Sensor ingestor]
    I -->|POST /api/v2/write| D[(InfluxDB local: sensores)]
    C[Câmera: cena sintética ou arquivo] -->|put_object / S3| O[(MinIO: fotos)]
    C -->|Após upload: metadados MQTT| M
    M -.->|cameras/+/capturas| X[Consumidor de imagens ausente]
    A[Cliente de serviço] -->|HTTP Basic: POST /oauth/token| J[Auth API]
    A -->|Bearer JWT| J
    J --> R[Rotas demonstrativas protegidas]
```

São processos independentes que trocam mensagens ou requisições por rede. Isso permite, por exemplo, que o sensor publique sem conhecer a API do banco e que o ingestor cuide separadamente de validação e persistência. O desenho demonstra desacoplamento, falhas parciais, retentativas e confirmação de entrega, conceitos centrais de Sistemas Distribuídos.

O Compose reúne tudo em uma única rede bridge `sd-net`, em um host. Não há implantação em vários computadores, cluster, replicação ou alta disponibilidade configurados. Separar processos em contêineres não fornece essas propriedades automaticamente.

| Serviço do Compose | Interface e papel | Dados/destino |
| --- | --- | --- |
| `mosquitto` | Broker MQTT; host `127.0.0.1:1883`, rede interna `mosquitto:1883` | Distribui eventos aos assinantes; persistência em `mosquitto_data` |
| `sensor-simulator` | Produtor sem porta publicada | JSON em `sensores/<id>/leituras` |
| `sensor-ingestor` | Assinante MQTT sem porta publicada | Pontos em `influxdb:8086`, bucket `sensores` |
| `auth-api` | HTTP `127.0.0.1:8000`; FastAPI/Uvicorn | JWT e respostas demonstrativas; sem banco de usuários |
| `camera-producer` | Produtor sem porta publicada | Bytes para `minio:9000`; JSON em `cameras/<id>/capturas` |
| `influxdb` | API/UI local `127.0.0.1:8086` | Séries temporais; volumes `influxdb_data` e `influxdb_config` |
| `minio` | S3 `127.0.0.1:9000`, console `127.0.0.1:9001` | Objetos privados em `fotos`, volume `minio_data` |
| `minio-init` | Tarefa shell de inicialização, sem porta própria | Cria bucket e aplica política privada |

O console é parte do serviço MinIO, não um nono serviço. Os nomes dos volumes recebem o prefixo do projeto Compose. A existência de volumes declarados foi confirmada no arquivo; sua existência efetiva no daemon não foi verificada.

As dependências de inicialização estão explícitas em [docker-compose.yml](../docker-compose.yml): sensor aguarda Mosquitto saudável; ingestor aguarda Mosquitto e InfluxDB; câmera aguarda Mosquitto e o término bem-sucedido de `minio-init`; o inicializador aguarda MinIO saudável. Esses controles ordenam a partida, sem garantir disponibilidade permanente.

## 5. Funcionamento detalhado e exemplos do código

### 5.1 Sensor simulado: produzir um evento com identidade e horário

Em [sensor.py](../services/sensor-simulator/app/sensor.py), `SensorConfig` contém identidade, tipo, unidade, base, amplitude e ruído. `SensorSimulado.ler_sensor()` calcula:

```text
valor = base + amplitude × sen(2π × segundos / 120) + ruído uniforme
```

O resultado é arredondado para duas casas. O relógio monotônico mede o tempo decorrido da simulação; não é usado como data civil. `construir_evento()` usa data com fuso, converte para UTC, serializa milissegundos e gera UUID quando não é fornecido um identificador.

Exemplo presente nos testes, sem qualquer credencial:

```json
{
  "event_id": "f9c8a31f-dd46-4db0-9a53-d159f166333d",
  "sensor_id": "sensor-01",
  "timestamp": "2026-11-16T14:32:05.123Z",
  "tipo": "temperatura",
  "valor": 23.4,
  "unidade": "C"
}
```

Em [app/main.py](../services/sensor-simulator/app/main.py), `configuracao()` lê e valida parâmetros de ambiente. `executar()` conecta o cliente Paho MQTT 3.1.1, usa callbacks de conexão e publica o JSON com `qos=1, retain=False`. Aguarda confirmação com `wait_for_publish()`/`is_published()` e, somente depois, espera o intervalo configurado, cujo padrão é cinco segundos. Portanto, a cadência inclui também o tempo de entrega.

O cliente reconecta com espera de 1 a 30 segundos e mantém o mesmo evento durante as tentativas do laço. Essa memória é volátil. Nenhuma medição real é feita e não há fila em disco. O método `ler_sensor()` é um ponto claro de adaptação futura, preservando o contrato de mensagens.

### 5.2 MQTT/Mosquitto: intermediar produtores e consumidores

[mosquitto.conf](../infra/mosquitto/mosquitto.conf) define listener em `0.0.0.0:1883` dentro do contêiner, `allow_anonymous true` e persistência em `/mosquitto/data/`. O Compose publica a porta apenas no loopback do host. Isso limita o acesso externo pelo host, mas outros participantes da rede Docker continuam alcançando o broker.

O simulador publica em `sensores/sensor-01/leituras`; o ingestor assina `sensores/+/leituras`. O `+` corresponde a um nível do tópico, permitindo receber vários IDs sem alterar o consumidor. A câmera usa outro espaço de tópicos, `cameras/<id>/capturas`.

QoS 1 usa confirmação e pode entregar duplicatas. Há dois passos distintos: o broker confirmar o recebimento do produtor e o ingestor confirmar o recebimento da entrega do broker. A confirmação ao produtor não significa que o InfluxDB já gravou o dado. `retain=False` também significa que as publicações não são a “última leitura retida” para qualquer assinante futuro. Persistência do broker e sessão durável não constituem um catálogo consultável de todas as fotos.

### 5.3 Ingestor e InfluxDB: validar antes de persistir

[ingestion/main.py](../services/sensor-ingestor/ingestion/main.py), função `executar()`, cria cliente com ID fixo `sensor-ingestor`, `clean_session=False` e `manual_ack=True`. O callback `ao_mensagem()` exige QoS 1 e coloca a entrega numa `Queue(maxsize=256)`. Uma thread `consumidor()` processa sequencialmente essa fila.

`validar_evento()`, em [contract.py](../services/sensor-ingestor/ingestion/contract.py), exige:

- Tópico válido e `sensor_id` correspondente, com até 64 caracteres.
- Payload UTF-8 JSON não vazio e de até 2 KiB; rejeição de chaves repetidas.
- Exatamente os seis campos do contrato; UUID canônico.
- Timestamp UTC terminado em `Z`, com três casas de milissegundos e data válida.
- Número finito, excluindo booleanos; tipo/unidade em formato restrito de até 32 caracteres.

Mensagens inválidas recebem ACK e são descartadas com aviso. Não há fila de rejeitados. Para uma leitura válida, `gerar_line_protocol()` produz, por exemplo, a linha explicitamente verificada em `tests/test_ingestion.py`:

```text
leitura_sensor,sensor_id=sensor-01,tipo=temperatura,unidade=C valor=23.4,event_id="f9c8a31f-dd46-4db0-9a53-d159f166333d" 1794839525123000000
```

`EscritorInflux.gravar()`, em [influx.py](../services/sensor-ingestor/ingestion/influx.py), faz `POST /api/v2/write`, com organização, bucket e `precision=ns`, usando `urllib` e token de API. Só considera a escrita concluída ao receber HTTP 204. O consumidor envia ACK MQTT depois dessa confirmação. Falhas HTTP/rede são retentadas com espera crescente, até 30 segundos entre tentativas.

InfluxDB foi escolhido, conforme a arquitetura documentada, para guardar valores associados ao tempo. `sensor_id`, `tipo` e `unidade` são tags de organização da série; `valor` e `event_id` são fields. Guardar UUID como field evita criar uma série por evento. A API recebe nanossegundos, mas a informação temporal da origem tem resolução de milissegundos: a conversão não cria precisão adicional.

Repetir a mesma medição, tags e timestamp converge para o mesmo ponto conforme o modelo descrito no repositório. Isso não equivale a deduplicar UUID independentemente: dois eventos diferentes na mesma série e instante podem se sobrescrever. O teste unitário desta sessão comprovou a construção da requisição com HTTP simulado, não a gravação real no banco.

O destino atual é o **InfluxDB local do Compose**. Não existe adaptador de leitura do banco do professor. As consultas Flux em `scripts/test_ingestion_e2e.py` são verificações de teste, com credencial administrativa e limpeza de dados; não formam uma API de consulta disponível ao usuário.

### 5.4 FastAPI/JWT: autenticação de um cliente de serviço

[auth_service/main.py](../services/auth-api/auth_service/main.py) cria a aplicação FastAPI. `lifespan()` valida a configuração no início; `configuracao()` a mantém em cache. Não existe cadastro de pessoas, hash de senha de usuário ou repositório de contas.

| Método e rota | Função | Comportamento implementado |
| --- | --- | --- |
| `GET /health` | `health()` | Retorna status do processo; não testa bancos |
| `POST /oauth/token` | `obter_token()` | HTTP Basic + formulário `grant_type=client_credentials`; emite JWT |
| `GET /api/protegido` | `recurso_protegido()` | Exige Bearer com `sensores:ler`; devolve identificação/escopos |
| `GET /api/administracao` | `recurso_administrativo()` | Exige `sensores:administrar`, não concedido ao cliente configurado |
| `/docs`, `/openapi.json` | Geração do FastAPI | Documentação/esquema da API; não são consultas agrícolas |

`credencial_valida()` compara ID e segredo com `secrets.compare_digest`. Há apenas um cliente configurado por ambiente. `obter_token()` recusa credenciais inválidas, grants diferentes e escopos não concedidos; a resposta bem-sucedida inclui instruções de não armazenar o token em cache.

Em [tokens.py](../services/auth-api/auth_service/tokens.py), `emitir_token()` usa PyJWT/HS256, duração de 900 segundos, `iss`, `aud`, `sub`, `iat`, `nbf`, `exp`, `jti` e `scope`. `verificar_token()` restringe o algoritmo, exige essas claims e valida assinatura, emissor, público, tempos, sujeito e escopos. A presença de `jti` é exigida, mas seu formato UUID não é explicitamente validado na função.

`cliente_atual()` devolve HTTP 401 para token ausente/inválido e HTTP 403 para escopo insuficiente. Em termos didáticos, autenticação estabelece a identidade; autorização decide qual operação essa identidade pode fazer. Os escopos implementados demonstram a segunda parte, mas não são os papéis humanos “cliente” e “administrador”.

Não há chamada do simulador, ingestor ou câmera para essa API. O JWT não protege MQTT, InfluxDB ou MinIO. As rotas protegidas não consultam sensores nem imagens. Não existem revogação, rotação automática, refresh token ou limitação de tentativas implementados.

### 5.5 Câmera e MinIO: separar bytes de imagem de eventos

Em [camera_app/main.py](../services/camera-producer/camera_app/main.py), `configuracao()` escolhe `simulated` ou `file`, com intervalo padrão de 15 segundos. `executar()` marca `datetime.now(timezone.utc)` antes de gerar ou ler os bytes.

[capture.py](../services/camera-producer/camera_app/capture.py) oferece:

- `gerar_cena()`: desenha uma cena artificial de 640 × 360 pixels com Pillow e a salva em JPEG, com ID e horário desenhados. Não acessa uma câmera física.
- `carregar_arquivo()`: verifica existência e limite de 8 MiB, lê bytes, valida com Pillow e aceita somente JPEG/PNG. Retorna os bytes originais, sem recodificar a foto. Não lê EXIF.

No modo arquivo, o timestamp é o instante em que o produtor lê a imagem, **não a data da fotografia original**. O laço pode reler o mesmo arquivo continuamente, gerando novos UUIDs e objetos. Essa distinção é essencial para a futura consulta por período.

`criar_metadados()`, em [metadata.py](../services/camera-producer/camera_app/metadata.py), valida os dados e gera evento com UUID, câmera, UTC, bucket, chave, MIME, SHA-256, tamanho e origem. A chave segue `cameras/<camera_id>/<AAAA>/<MM>/<DD>/<uuid>.<ext>`. `serializar()` converte o dicionário para JSON.

`Armazenamento.enviar()`, em [storage.py](../services/camera-producer/camera_app/storage.py), usa `boto3.client('s3')`, assinatura S3v4, endereçamento por caminho e `put_object()`. Armazena bytes, `ContentType` e dois metadados de objeto: `event-id` e `sha256`. Não concede ACL pública. O bucket privado depende também da política aplicada pelo inicializador.

O produtor só publica o evento MQTT depois de `enviar()` retornar com sucesso. Durante retentativas mantém os mesmos bytes e chave. Isso evita anunciar normalmente uma imagem cujo upload ainda não terminou, mas não torna upload e evento uma transação: uma falha entre as duas operações pode deixar objeto sem anúncio. Também não há consumidor implementado para persistir o evento completo.

[infra/minio/init.sh](../infra/minio/init.sh) usa `mc mb --ignore-existing` para criar `fotos` e `mc anonymous set none` para retirar acesso anônimo. É um script com efeitos sobre o armazenamento, não uma simples checagem. Foi lido, não executado. O MinIO mantém fotos em volume local, com um único nó; não há replicação configurada.

Separar objetos grandes de mensagens pequenas evita transportar imagens inteiras pelo broker. O evento contém a referência que um consumidor futuro poderá usar. Atualmente existem bytes e metadados parciais no objeto, mas não um índice persistente completo de capturas ou resultados de análise.

## 6. Tecnologias e dependências declaradas

| Componente | Dependências/versões declaradas | Uso concreto |
| --- | --- | --- |
| Quatro aplicações | `python:3.11-slim` | Runtime dos contêineres; execução como UID/GID `10001:10001` |
| Sensor e ingestor | `paho-mqtt==2.1.0` | Publicação, assinatura, callbacks e confirmações MQTT |
| Ingestor | Biblioteca padrão: `json`, `queue`, `threading`, `urllib` | Validação, fila e escrita HTTP sem SDK Influx adicional |
| Auth API | `fastapi==0.144.0`, `uvicorn==0.38.0`, `PyJWT==2.15.1`, `python-multipart==0.0.20` | Rotas, servidor ASGI, assinatura/validação e formulário OAuth2 |
| Câmera | `boto3==1.40.76`, `Pillow==12.0.0`, `paho-mqtt==2.1.0` | S3, geração/validação de imagem, MQTT |
| Mosquitto | `eclipse-mosquitto:2` | Broker publish/subscribe |
| InfluxDB | `influxdb:2.7.12` | Banco local de séries temporais |
| MinIO e inicializador | `ghcr.io/intikhab49/minio-from-source:RELEASE.2025-10-15T17-29-55Z`, fixada por digest no Compose | API S3, console e cliente `mc` da imagem comunitária |
| Testes | `unittest`, `unittest.mock`; scripts com biblioteca padrão e CLI Docker | Unidades isoladas e integrações reais separadas |

Os arquivos `requirements.txt` fixam dependências diretas, sem lock completo ou hashes de transitivas. As tags de Python e Mosquitto não estão fixadas por digest. Fixar a imagem comunitária MinIO por digest identifica o artefato esperado, mas não comprova sua segurança nem disponibilidade atual.

Auth API e câmera usam filesystem somente leitura, `tmpfs /tmp` e `no-new-privileges` no Compose. Todos os quatro Dockerfiles desabilitam bytecode. A rede usa HTTP/MQTT sem TLS e credenciais por ambiente. O ingestor recebe o token administrativo do InfluxDB local; a câmera recebe as credenciais raiz MinIO. Não há armazenamento persistente de identidades humanas.

## 7. Testes e validações realmente observados

### 7.1 Inspeção prévia e efeitos colaterais

Antes de qualquer execução de testes, foram lidos os testes, módulos importados e scripts correspondentes. Nenhum entrypoint de aplicação foi iniciado.

| Arquivo/suíte existente | Cobertura pretendida e efeitos encontrados | Decisão nesta sessão |
| --- | --- | --- |
| `tests/test_sensor.py` | 5 testes puros de evento, UTC, valor finito e simulação determinística | Executado |
| `tests/test_ingestion.py` | 8 testes de contrato, Line Protocol e HTTP com `urlopen` substituído por mock | Executado, sem rede |
| `services/auth-api/tests/test_tokens.py` | 12 testes, segredos artificiais em memória; sem rede | Tentativa bloqueada no import por dependência ausente |
| `services/camera-producer/tests/test_camera.py` | 8 testes; imagens sintéticas e diretórios temporários próprios; cliente S3 substituído por mock | Tentativa bloqueada no import; nenhum caso executado |
| `scripts/test_sensor_e2e.py` | Assina MQTT real; `--reconnect` reinicia Mosquitto | Não executado: daemon inacessível; sem opção de reinício nesta etapa |
| `scripts/test_ingestion_e2e.py` | Publica eventos, consulta e exclui pontos próprios; `--outage` para/inicia InfluxDB | Não executado: mutações/exclusões e indisponibilidade induzida |
| `scripts/test_auth_e2e.py` | Lê configuração local, emite tokens e reinicia `auth-api` incondicionalmente | Não executado: ambiente indisponível e reinício |
| `scripts/test_camera_e2e.py` | Cria câmera temporária e PNG, grava objetos, remove prefixos próprios e arquivo; usa `--rm` e fallback `docker rm -f`; opção reinicia MinIO | Não executado: criação/remoção e possíveis reinícios |
| `scripts/test_infra.py` | Escreve/exclui ponto e objeto, executa inicializador com `--rm`; opção reinicia três serviços | Não executado: alterações em armazenamento e contêineres |
| `scripts/init_env.py` | Cria `.env` em modo exclusivo, gera segredos aleatórios | Não executado: diagnóstico não exige criar credenciais |
| `scripts/init_auth_env.py` | Acrescenta chaves ausentes ao `.env` | Não executado: arquivo ausente e sem necessidade de alteração |

Mesmo quando a limpeza de um E2E usa identificadores exclusivos, continua sendo uma exclusão. Por isso esses scripts não atendem às restrições desta etapa. Sua inspeção não foi tratada como aprovação do comportamento em execução.

### 7.2 Resultados da sessão

| Comando/verificação | Resultado efetivo | Limite da evidência |
| --- | --- | --- |
| `python -B -m unittest discover -s tests -v` na raiz | **13 testes passaram**, 0 falhas, código 0 | 5 sensor + 8 ingestão; não acessa broker ou banco |
| Mesmo comando em `services/auth-api` | Código 1: `ModuleNotFoundError: No module named 'fastapi'` | 12 casos não executados; o “1 test” do unittest é um erro de carregamento |
| Mesmo comando em `services/camera-producer` | Código 1: `ModuleNotFoundError: No module named 'boto3'` | 8 casos não executados; não é falha de uma operação S3 |
| AST dos arquivos Python versionados | **26 arquivos passaram** | Sem imports, rede ou escrita de bytecode; não valida funcionamento |
| AST com `feature_version=(3,11)` | **26 arquivos passaram** | Verifica gramática alvo; não executa runtime Python 3.11 |
| `docker compose config --quiet` sem configuração adicional | Falhou na interpolação: `INFLUXDB_ORG` sem valor | `.env` ausente; implantação real não validada |
| `docker compose config --quiet` com 11 valores fictícios obrigatórios somente no ambiente do subprocesso | **Código 0** | Validação estrutural; não valida credenciais, imagens, mounts, daemon nem serviços |
| `git diff --check` | Sem erros observados | Não substitui testes; relatório novo também foi conferido separadamente |
| Verificação exploratória produtor/ingestor, em memória | Evento padrão aceito; ID com 65 caracteres e tipo com espaço produzidos e recusados pelo ingestor | Confirma divergência de contratos sem publicar mensagens |

Na validação estrutural, todas as variáveis obrigatórias receberam o mesmo marcador fictício, sem valor de credencial. Nada foi gravado em `.env`; o ambiente do usuário não foi alterado. O aviso de acesso negado ao arquivo pessoal do Docker permaneceu mesmo com o retorno 0.

Inventário de dependências no Python local, consultado por metadados sem instalação: faltam `paho-mqtt`, `fastapi`, `boto3` e `botocore`. Foram encontrados `uvicorn 0.52.4`, `PyJWT 2.12.1`, `python-multipart 0.0.32` e `Pillow 12.3.0`, diferentes das versões fixadas no projeto. Não se conclui que as versões declaradas estejam erradas; o ambiente local é que não reproduz os Dockerfiles.

O inventário estático encontrou **33 métodos de teste unitário**: 13 executados com sucesso e 20 não executados por falhas de carregamento nas duas outras suítes. Não houve resultado E2E nesta sessão. Não foi medida cobertura de código. A descoberta na raiz não inclui automaticamente os testes internos de auth/câmera.

## 8. Problemas e riscos identificados

| Prioridade | Evidência | Impacto e encaminhamento para avaliação futura |
| --- | --- | --- |
| Alta para a próxima etapa | Não há cliente somente leitura do InfluxDB do professor; o existente chama `/api/v2/write` | Não reutilizar esse escritor com o endereço do professor. Criar fronteira de leitura separada e testar com dados locais/mocks |
| Alta | `client_credentials`, um cliente em ambiente e rotas demonstrativas | Não atende autenticação humana nem papéis cliente/administrador |
| Alta | Timestamp de câmera obtido antes de `carregar_arquivo()`, sem EXIF | Fotos antigas seriam correlacionadas pela hora de leitura; definir origem temporal e política de fuso |
| Alta | Evento completo de foto só vai ao MQTT; não há assinante para capturas | Falta índice durável para consulta, estados e resultados de processamento |
| Alta | MQTT anônimo; HTTP sem TLS; token administrativo Influx e credenciais raiz S3 nas aplicações | Separar permissões por serviço e por usuário antes de exposição além do laboratório |
| Média | `app/main.py::configuracao()` não limita ID a 64 nem tipo/unidade ao regex do ingestor | Configurações aceitas na origem geram mensagens descartadas. Reproduzido com ID de 65 caracteres e tipo com espaço |
| Média | Upload S3 e publicação MQTT são operações separadas | Objetos órfãos e eventos repetidos; definir recuperação e idempotência persistentes |
| Média | Fila de 256 em memória; `os._exit(75)` ao lotar; retentativa de todo HTTPError | Erros permanentes como 401/403 também bloqueiam o único worker; pode haver ciclo de reinícios. Comportamento inferido do código, não exercitado |
| Média | `EscritorInflux.gravar()` lança `RuntimeError` em resposta diferente de 204; worker não captura essa exceção | Resposta inesperada bem-sucedida pode encerrar worker/processo; falta teste desse caminho |
| Média | ID MQTT fixo `sensor-ingestor` | Replicar esse serviço sem mudar desenho de sessão pode provocar disputa pelo mesmo client ID; escala horizontal não está resolvida |
| Média | Idempotência por medição/tags/timestamp, UUID como field | Colisões no mesmo milissegundo e reenvios com timestamp alterado não têm deduplicação independente |
| Média | `retain=False`, produtores sem outbox, relógios locais | Entrega não é exatamente uma vez; perdas após encerramento e diferenças de relógio precisam ser consideradas na correlação |
| Média | Modo `file` relê continuamente; não há retenção de fotos definida | Mesmo arquivo pode ocupar vários objetos. Planejar limite/monitoramento sem apagar dados nesta etapa |
| Média | Dependências locais ausentes/divergentes, `.env` ausente, daemon inacessível | Não é possível afirmar que a pilha funcione neste computador a partir dos testes executados |
| Média | Imagem MinIO comunitária; transitivas sem lock; tags de base variáveis | Reprodutibilidade e cadeia de dependências precisam de revisão, sem alegar vulnerabilidade comprovada |
| Baixa | README do ingestor ainda diz que autenticação será implementada; README raiz contém referências a configuração local de outra execução | Atualizar documentação para separar estado do código, histórico e requisitos de uma nova instalação |

Há boas medidas já implementadas: UTC na origem, UUID, hash de imagem, rejeição de JSON ambíguo, limite de payload, validação de imagens, confirmação após escrita, portas em loopback e usuários não root nas aplicações. Elas reduzem problemas específicos, mas não suprem autenticação humana, durabilidade de workflow ou alta disponibilidade.

Faltam testes de vários caminhos de orquestração: fila cheia, falhas permanentes de escrita, queda entre upload e anúncio, concorrência de consumidores e perda/reenvio após encerramento. Isso é uma lacuna de cobertura identificada pela leitura, não uma prova de falha em todos esses cenários.

## 9. Comparação com o objetivo final

| Requisito final | Situação real | Reaproveitar/adaptar/construir |
| --- | --- | --- |
| Autenticação humana: cliente e administrador | **Ausente**; autenticação de serviço e autorização por escopos existem | Reaproveitar organização FastAPI e validação JWT; definir identidades, login e autorização por papel; não presumir outro autenticador |
| InfluxDB do professor somente leitura | **Ausente** | Construir adaptador de consulta isolado; aproveitar ideia de UTC/contratos e exemplos Flux apenas como referência, após conhecer versão/esquema autorizados |
| Upload autenticado de imagens originais | **Parcial**: leitura de arquivo preserva bytes e upload S3 existe, sem API humana/JWT | Reaproveitar validação, hash e envio; construir endpoint, associação ao usuário e autorização |
| SeaweedFS | **Ausente**; armazenamento atual é MinIO | Adaptar camada de armazenamento; validar compatibilidade da interface escolhida, política privada e persistência; não assumir troca direta comprovada |
| Data/hora EXIF | **Ausente** | Construir extração, normalização e política para EXIF sem fuso/ausente/inválido, preservando original |
| Persistência de metadados e resultados | **Parcial**: leituras no Influx, `event-id`/hash no objeto; evento completo só em MQTT; resultados inexistentes | Construir índice durável, estados, vínculos e esquema de resultados; tecnologia ainda não definida no repositório |
| Detecção YOLOv8 | **Ausente**: sem código, dependência ou modelo | Construir processamento, versionamento de modelo, saída e tratamento de falhas |
| OCR Tesseract | **Ausente**: sem integração, binário ou pacotes de idioma declarados | Construir OCR e persistir texto, origem e status |
| Consulta integrada por período | **Ausente**: rotas protegidas apenas demonstrativas | Construir consulta autorizada que correlacione sensores, fotos e resultados com semântica temporal definida |
| Nginx | **Ausente** | Definir proxy, rotas, limites de upload e configuração apropriada de transporte |
| Testes de API com Bruno | **Ausentes**: testes existentes são Python/unittest/E2E | Criar coleção versionada sem segredos com casos positivos e negativos |

Também não existem captura física, interface de usuário ou pipeline automatizado de entrega. Esses itens só devem entrar numa próxima etapa se estiverem no escopo acordado. Não é necessário confundir um dashboard futuro com a API de consulta exigida.

## 10. Recomendações e critérios de aceitação para a Etapa 2

Esta seção é uma proposta para a próxima etapa, **não uma implementação nem uma autorização para iniciá-la**. Recomenda-se começar por contratos, identidade e separação do banco externo, antes de acoplar visão computacional. O documento atual não escolhe um produto de autenticação ou banco de metadados inexistente no repositório.

| Frente proposta | Critério verificável de aceitação |
| --- | --- |
| Ambiente reproduzível | Registrar runtime e dependências; executar as 33 unidades no ambiente correspondente; validar Compose com configuração local privada; relatar separadamente E2E e unidades |
| Fronteira do InfluxDB do professor | Documentar versão, esquema, organização/bucket e contrato de leitura com informações autorizadas; adaptador sem caminho de escrita/delete/setup; testes por mock/fixture confirmam somente operações de consulta. Qualquer futura consulta real depende da autorização daquela etapa |
| Isolamento de dados | Manter escritor/simulador locais separados do adaptador externo; impedir que testes E2E mutantes usem o destino do professor |
| Identidade e autorização | Definir login humano e papéis; identidade persistente ou provedor explicitamente escolhido; testes de token ausente/inválido, cliente sem privilégio e administrador autorizado, com fronteira de acesso aos dados definida |
| Contratos | Harmonizar limites de produtor/ingestor; documentar versão de evento, IDs, unidades e campos; exemplos aceitos pela origem também devem ser aceitos pelo consumidor |
| Upload e objetos | Definir endpoint autenticado, MIME/tamanho e autorização; original recuperável com mesmo SHA-256; objeto privado em SeaweedFS validado num ambiente isolado antes de qualquer migração |
| Tempo da fotografia | Separar `captured_at` de `uploaded_at` e registrar origem do horário; casos EXIF válido, sem fuso, ausente e inválido; política explícita, sem atribuir falsamente a hora do upload à captura |
| Metadados e processamento | Definir armazenamento durável de imagem, proprietário, chave, hash, horários e estados; vínculo de resultados por ID; reprocessamento e evento duplicado sem perder rastreabilidade |
| YOLOv8 e Tesseract, se incluídos no escopo seguinte | Artefatos/modelos e versões documentados; amostras locais conhecidas; resultados associados ao original; falha de um processador registrada, sem apagar imagem nem impedir consulta de resultados disponíveis |
| Consulta por período | Definir intervalo, preferencialmente `[início, fim)`, UTC/fuso, filtros, paginação e autorização; testar limites, período vazio, formato inválido, dados incompletos e indisponibilidade de uma fonte |
| Nginx e Bruno, quando incluídos | Rotas e limites explícitos; coleção reproduzível sem credenciais versionadas; casos 401/403, upload inválido e consulta temporal, além do caminho de sucesso |
| Preservação e documentação | Não trocar/limpar volumes ou dados existentes sem plano específico; registrar comandos e resultados observados; revisar efeitos colaterais antes de executar testes de integração |

Para fechar o planejamento da Etapa 2, deve-se delimitar quais dessas frentes entrarão nela e quais ficarão para etapas posteriores. Critérios de aceitação não devem exigir alterar o banco do professor nem usar os scripts de escrita/limpeza existentes contra ele.

## 11. Conclusão técnica e didática

O repositório já contém uma base distribuída de telemetria: um produtor gera leituras, um broker as transporta e um consumidor independente valida e escreve no InfluxDB local. Contém também um produtor que separa imagens em armazenamento S3 e referências em MQTT, além de uma API que demonstra autenticação entre aplicações com JWT.

O elo agrícola integrado ainda falta: autenticar pessoas, consultar a fonte do professor somente para leitura, receber fotos por API, usar SeaweedFS, extrair horário real da imagem, manter metadados/resultados duráveis, executar YOLOv8/Tesseract e correlacionar tudo por período. A separação atual de módulos permite reaproveitar contratos, validações, hash, transporte e organização dos serviços, mas não permite declarar esses requisitos concluídos.

Nesta sessão, a evidência positiva é: main conferida no remoto, árvore inicialmente limpa, 13 unidades aprovadas, sintaxe de 26 arquivos aprovada e estrutura Compose válida com marcadores fictícios. As duas outras suítes ficaram bloqueadas por dependências; a pilha real e suas integrações não foram validadas. A Etapa 1 termina com este diagnóstico, sem avanço para a Etapa 2.

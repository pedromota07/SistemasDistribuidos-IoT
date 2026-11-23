# Arquitetura atual e evolução planejada

> **Atualização em PR de 23/11/2026:** o novo código do `camera-producer` escreve no SeaweedFS em vez de MinIO, sem alterar o contrato MQTT de captura. Os serviços `minio`/`minio-init` saem do Compose novo; volumes com fotografias antigas ficam intocados até inventário e cópia autorizada. Fotos da câmera ainda não alimentam automaticamente `app.fotografias`/YOLO. As descrições abaixo relativas a MinIO e à Etapa 2 são históricas. Leia [retirada do MinIO](retirada_minio.md).

Data: 18/11/2026. Base: [diagnóstico local](diagnostico_repositorio.md).
Atualização em 19/11/2026: SeaweedFS/PostgreSQL, autenticação humana, o adaptador remoto somente leitura (Etapa 4) o envio/leitura autenticados de fotografias com EXIF (Etapa 5) e a análise assíncrona com YOLOv8/Tesseract (Etapa 6) estão implementados. A conexão real com o InfluxDB do professor está **pendente de URL/organização/bucket/token/rede**; foi validada apenas com fixture e servidor HTTP local de teste. Consulta integrada por período e Nginx continuam propostas. Consulte [autenticação](autenticacao.md), [consulta de sensores](consulta_sensores.md) e [fotografias](fotografias.md).

## Fluxo humano existente

```mermaid
flowchart LR
    P[Pessoa no host] -->|HTTP loopback:8000| A[auth-api FastAPI]
    A -->|SQL parametrizado: metadata_app| B[(metadata-db PostgreSQL)]
    B -->|Conta, hash bcrypt, papel e versão| A
    A -->|JWT humano ou resposta autorizada| P
```

`main.entrar()` consulta a conta por `RepositorioUsuarios`, confere bcrypt e emite
JWT humano. `permissoes.obter_usuario_atual()` valida o token e o estado atual no
PostgreSQL; `exigir_administrador()` protege cadastro e alteração de contas.
`app.usuarios` persiste contas; `app.migracoes` registra a migração explícita.
O OAuth2 legado atende aplicações por rotas, chaves e audiências distintas.
O acesso aos objetos S3 ocorre apenas pelas rotas de fotografias descritas abaixo.

## Consulta de sensores existente

```mermaid
flowchart LR
    P[Cliente ou administrador] -->|GET /api/sensores/leituras + JWT humano| A[auth-api FastAPI]
    A -->|estado, papel e versão| B[(metadata-db PostgreSQL)]
    A --> L[cliente_influxdb.py - somente leitura]
    L -->|POST /api/v2/query, Flux do servidor, timeout| I[(InfluxDB do professor - pendente de credencial)]
    I -->|CSV anotado| L
    L -->|registros validados| A
    A -->|JSON UTC sem interpolação| P
```

`exigir_consulta_sensores()` reutiliza `obter_usuario_atual()`. `consulta_sensores.py`
valida o intervalo e define o contrato; `cliente_influxdb.py` é o único código que
fala com a fonte externa e não importa o ingestor. Sem as variáveis
`*_INFLUX_LEITURA`, a rota responde 503 e o restante da API continua funcionando.

## Fotografias existentes

```mermaid
flowchart LR
    AD[Administrador] -->|POST /api/fotografias + JWT + multipart| A[auth-api FastAPI]
    CL[Cliente ou administrador] -->|GET metadados / arquivo + JWT| A
    A -->|app.usuarios: papel e versão| B[(metadata-db PostgreSQL)]
    A -->|app.fotografias: reserva, estado, horário EXIF| B
    A -->|PUT If-None-Match: identidade uploader| S[(SeaweedFS fotos-dev)]
    A -->|GET e conferência SHA-256: identidade reader| S
```

`fotografias.py` lê o multipart em blocos e valida os bytes; `horario_captura.py`
interpreta o EXIF; `repositorio_fotografias.py` grava em `app.fotografias`;
`armazenamento_fotografias.py` fala S3 com duas identidades; `servico_fotografias.py`
coordena reserva → PUT condicional → conferência dos bytes via GET → confirmação. As pessoas nunca recebem credencial
S3: os bytes passam sempre pela API. Detalhes em [fotografias](fotografias.md).

## Análise de imagens existente

```mermaid
flowchart LR
    API[auth-api] -->|mesma transação: armazenado + tarefa| T[(app.tarefas_analise)]
    W[analise-imagens<br/>worker CPU, sem internet] -->|FOR UPDATE SKIP LOCKED + reserva| T
    W -->|GET + SHA-256: identidade reader| S[(SeaweedFS fotos-dev)]
    W --> Y[YOLOv8s COCO] -->|cup / vase / potted plant| O[Tesseract por+eng]
    W -->|resultado + detecções, se ainda dono da reserva| R[(app.resultados_analise<br/>app.deteccoes_analise)]
    T -.->|gatilho SECURITY DEFINER| F[(app.fotografias.estado_analise)]
    C[Cliente/Administrador] -->|GET /analise: só leitura| API
```

O worker é um processo separado (`services/analise-imagens`), com papel PostgreSQL
`metadata_worker` e somente a identidade S3 `reader`. O upload não espera a IA. Se o worker
cair, a reserva expira e outra réplica retoma; o resultado lógico é único por
`(foto_id, versao_pipeline)`. Detalhes em [análise de imagens](analise_imagens.md).

## Visão final planejada

```mermaid
flowchart LR
    U[Cliente ou administrador] -->|HTTPS - Etapa 8| N[Nginx planejado]
    N -->|HTTP interno| A[API FastAPI - Etapas 3 a 7]
    A -->|login, autorização, fotos e consultas| P[(PostgreSQL local)]
    A -->|S3 autenticado: bytes originais| S[(SeaweedFS local)]
    A --> R[Adaptador somente leitura - Etapa 4]
    R -->|consulta autorizada - nunca write/delete| I[(InfluxDB do professor)]
    P -->|tarefas persistentes e reservas| W[Worker de visão - implementado]
    W -->|S3: somente leitura| S
    W --> Y[YOLOv8 e Tesseract]
    Y -->|resultados e estados| P
    LS[Simulador local legado] --> M[Mosquitto legado]
    M --> LI[Ingestor legado]
    LI --> LD[(InfluxDB local de testes)]
    C[Câmera] -->|PUT condicional + GET conferido| S
    C -->|metadados de captura + VersionId opcional| M
```

O objetivo é manter **uma API de negócio e um worker**, além dos sistemas de armazenamento. Não há necessidade demonstrada de dividir login, upload, sensores e consulta em quatro novas APIs. Os dois produtores e o ingestor existentes permanecem como laboratório independente; não serão apontados para o professor.

## Fronteiras e reaproveitamento

| Componente | Responsabilidade e arquivos reaproveitados | Fronteira |
| --- | --- | --- |
| API FastAPI existente | `services/auth-api/auth_service/main.py` e `tokens.py`, módulos de usuários e consulta de sensores; fotos e consulta integrada ainda futuras | Não executar inferência pesada dentro da requisição; segredos de infraestrutura nunca são devolvidos ao cliente |
| Autorização humana implementada | Identidade persistente, conta ativa, versão do token e papel; propriedade de fotos ainda futura | OAuth2 `client_credentials` atual continua sendo autenticação de aplicação; não representa usuário humano |
| Adaptador remoto implementado | `cliente_influxdb.py` e `consulta_sensores.py`: intervalo UTC → Flux limitado → CSV anotado validado | Só `POST /api/v2/query`; sem write/delete/setup; token read-only dedicado; esquema real ainda a confirmar |
| SeaweedFS implementado | Guarda os bytes originais das fotografias em `fotos-dev/originais/<usuario_id>/<foto_id>.<ext>`; `infra/seaweedfs/filer.toml` persiste índice do filer | A API usa `uploader` (PUT condicional) e `reader` (GET com conferência dos bytes). No novo código da câmera, o PUT é condicional e a leitura confere SHA-256; a proteção completa de originais depende da implantação aprovada do bucket versionado/Object Lock, ainda não aplicada no anfitrião. |
| PostgreSQL implementado | Identidades, metadados de fotografias; tarefas e resultados futuros | `app.usuarios`, `app.migracoes` (Etapa 3) e `app.fotografias` (Etapa 5, migração 003); tarefas/resultados de análise ainda não existem |
| Worker implementado (`services/analise-imagens`) | Reclama tarefa, baixa e confere o original, executa YOLOv8/Tesseract em CPU, grava resultado | Rede interna sem internet; S3 `reader`; papel `metadata_worker` sem usuários/EXIF/DELETE; recusa iniciar com segredo de escrita |
| Câmera em migração | Captura/validação Pillow e SHA-256, escrita no SeaweedFS e anúncio MQTT QoS 1 | Não cadastra automaticamente linhas em PostgreSQL nem tarefas de análise; modo arquivo usa hora da leitura |
| Telemetria legada | `sensor.py`, `contract.py`, `influx.py` e transporte MQTT | Somente banco local; não corresponde ao adaptador remoto de consulta |
| Nginx planejado | Ponto de entrada HTTPS, encaminhamento à API e limites de upload | Somente Etapa 8; não incluído no Compose desta etapa |

Os limites de mensagens de sensor foram alinhados na origem nesta etapa, sem mudar o JSON válido. Mais detalhes em [contratos](contratos.md).

## Comunicação síncrona e assíncrona

Login, autorização, consulta de sensores e envio de fotografias já são síncronos na API, com limites e timeout. O envio responde depois de confirmar os bytes no SeaweedFS e o estado no PostgreSQL; a inserção da tarefa durável de análise na mesma transação ficará para a Etapa 6, sem esperar a visão computacional. Consultas poderão retornar análise ainda pendente.

YOLO/OCR são assíncronos (Etapa 6): a tabela `app.tarefas_analise` é escrita na mesma transação que torna a foto apta a processamento. Isso evita adicionar outro broker apenas para tarefas e evita depender da publicação MQTT volátil da câmera. O worker consultará tarefas com lock de linha, lease e tentativas limitadas; `FOR UPDATE SKIP LOCKED` é a estratégia proposta, a ser implementada/testada na Etapa 6.

Não há transação atômica entre S3 e PostgreSQL. A recuperação proposta é:

1. Reservar `foto_id`, identidade, hash e chave no PostgreSQL, em estado de upload reservado.
2. Gravar o original com chave estável; nova tentativa não deve sobrescrever conteúdo diferente.
3. Confirmar existência/hash e, numa única transação SQL, marcar upload armazenado e inserir tarefa única.
4. Se houver falha entre passos, um reconciliador verifica a reserva/objeto e retoma o trabalho. Não apaga automaticamente o original.
5. Processamento usa chave única por foto e versão de análise, lease e gravação transacional de resultado/estado. Um worker atrasado não pode concluir uma tentativa cujo lease expirou e foi assumido por outro.

Os passos 1–4 (reserva, PUT condicional, conferência, confirmação e reconciliação sem exclusão) foram implementados na Etapa 5; o passo 5 (reserva do worker, `FOR UPDATE SKIP LOCKED`, retentativas limitadas) foi implementado na Etapa 6. MQTT QoS 1 continua permitindo duplicatas; não oferece exatamente uma vez entre sistemas.

## Onde os dados ficam

| Dados | Persistência |
| --- | --- |
| Sensores reais do professor | Continuam na VPS; a API apenas consulta, sem cache local; nenhuma consulta real foi feita ainda |
| Sensores simulados | InfluxDB local legado, quando esse laboratório for iniciado |
| Fotos históricas do produtor antigo | Permanecem no volume `minio_data` anterior (não declarado no Compose novo), sem cópia ou exclusão |
| Novos objetos de desenvolvimento | `seaweedfs_v2_data:/data`, incluindo dados de volumes, master e índice `filerldb2` |
| Contas e metadados | `metadata_v2_data:/var/lib/postgresql/data`; `app.usuarios`, `app.migracoes`, `app.fotografias`, `app.tarefas_analise`, `app.resultados_analise` e `app.deteccoes_analise` implementados |
| Fotografias originais | `seaweedfs_v2_data`, bucket `fotos-dev`, prefixo `originais/`; testes em `testes/<uuid>/` |
| Prova de persistência desta etapa | Objeto em `fotos-dev/etapa02/<uuid>/original.png` e linha em `infra_validation.probes` |
| Credenciais locais | `.env` e `.secrets/`, ignorados por Git e pelo contexto de build |

## Isolamento e operação atual

`seaweedfs` e `metadata-db` pertencem ao perfil `infra-v2`, à rede interna `infra-v2-net` e a volumes exclusivos. Não participam de `sd-net`. `infra-validation`, perfil `tools`, alcança apenas a rede nova. Ele recebe credenciais S3 de teste e a conta operacional PostgreSQL; **não é uma aplicação de usuário nem um servidor HTTP**. `auth-api`, no perfil `infra-v2`, conecta `sd-net` e `infra-v2-net` sem publicar a porta do banco. Os comandos pontuais `migracao-usuarios` e `validacao-usuarios`, perfil `tools`, usam a rede interna e credenciais administrativas exclusivamente para migração/testes.

O PostgreSQL não publica porta no host. O Compose reserva SeaweedFS em `127.0.0.1:8333`; neste Engine, a rede `internal` deixou esse vínculo sem publicação efetiva. O acesso comprovado é `http://seaweedfs:8333` **dentro da rede nova**; não se depende de acesso pelo navegador/host. As interfaces internas de master/filer/volumes não são publicadas e devem permanecer inacessíveis a clientes não confiáveis. Na Etapa 8, somente o proxy/API deve receber tráfego externo.

O escritor legado mantém `http://influxdb:8086`; novos testes usam destinos fixos `seaweedfs` e `metadata-db` e recusam volumes compartilhados com outros contêineres. A conexão externa usa somente as variáveis `*_INFLUX_LEITURA` do `auth-api` (vazias por padrão), com credencial dedicada somente leitura, sem reutilizar `INFLUXDB_ADMIN_TOKEN`. O `auth-api` está em `sd-net`, que tem saída para a internet; a rota até a VPS ainda não foi testada.

Single-host Compose não equivale a cluster. Há um único nó SeaweedFS, PostgreSQL único, sem réplica, failover, backup automatizado ou tolerância à perda do disco. Persistência após reinício foi comprovada, não recuperação de desastre.

## Referências técnicas consultadas

- [SeaweedFS: gateway S3 e modo `server -s3`](https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API).
- [SeaweedFS: identidades, ações por bucket e bloqueio anônimo](https://github.com/seaweedfs/seaweedfs/wiki/S3-Credentials).
- [Release SeaweedFS 4.54](https://github.com/seaweedfs/seaweedfs/releases/tag/4.54).
- [Imagem oficial PostgreSQL: volumes, secrets e scripts de inicialização](https://hub.docker.com/_/postgres).

As fontes foram consultadas antes da implementação. As imagens efetivamente executadas e resultados estão no [relatório da Etapa 2](relatorio_infraestrutura.md).

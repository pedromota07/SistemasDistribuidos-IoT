# Etapa 5 — Fotografias originais: SeaweedFS, PostgreSQL e horário EXIF

> Relatório de execução. O contrato vigente está em [fotografias](fotografias.md). Este documento registra o que foi verificado, alterado e executado nesta sessão, com os resultados reais.

Data: 19/11/2026 (America/Sao_Paulo). Repositório: <https://github.com/pedromota07/SistemasDistribuidos-IoT.git>.

## 1. Escopo, evidências e preservação

Objetivo: na API FastAPI existente, permitir que um **administrador** envie uma fotografia original. A fotografia deve ser guardada sem alteração no **SeaweedFS**, registrada no **PostgreSQL** e ter o horário de captura extraído do **EXIF** sem inventar dados. Clientes e administradores consultam metadados e baixam o original pela API.

Fora do escopo, e **não implementado**: YOLO, Tesseract, fila de visão, consulta por período integrada aos sensores, Nginx e interface visual. O campo `estado_analise` existe e começa em `pendente`, o que **não significa que alguma análise ocorreu**.

Níveis de evidência:

- **Implementado:** comportamento identificado em arquivos e funções reais.
- **Verificado nesta sessão:** comando ou teste executado, com resultado observado.
- **Não verificado em execução:** dependente de acesso ou condição indisponível.

### 1.1 Checkpoint antes de qualquer alteração

O trabalho das Etapas 2 a 4 estava sem commit (14 arquivos versionados modificados, +711/−35 linhas, e 37 não rastreados). Sem fazer commit, stash ou reset, foi criado um checkpoint reprodutível em pasta ignorada pelo Git:

```text
.local/checkpoint-antes-fotografias-20261119T010808/
  HEAD.txt                       608ef263b02bc572cd0ea22ade2f1b5e3558b3e6
  alteracoes_versionadas.patch   git diff --binary
  nao_rastreados.tar             arquivos não rastreados (sem ignorados)
  nao_rastreados.txt, SHA256SUMS
```

Restauração: `git checkout 608ef26`, depois `git apply alteracoes_versionadas.patch` e `tar -xf nao_rastreados.tar`.

### 1.2 Operações com efeito realizadas

| Operação | Efeito | Justificativa |
| --- | --- | --- |
| `python -B scripts/inicializar_ambiente_local.py` | Criou `.secrets/seaweed-escrita-fotografias.json` e `.secrets/seaweed-leitura-fotografias.json`; conferiu que os segredos existentes batem com `.env`; nada sobrescrito | Dar à API só as identidades `uploader` e `reader` |
| `docker compose --profile tools run --rm --no-deps migracao-usuarios` (2×) | Migração **003** aplicada à base de uso `agricultura`, com `metadata_admin`; segunda execução só conferiu | Criar `app.fotografias` de forma aditiva |
| `docker compose ... build` de `infra-validation`, `migracao-usuarios`, `validacao-usuarios`, `validacao-fotografias`, `auth-api` | Imagens reconstruídas | Executar o código novo |
| `python -B scripts/validar_fotografias.py --reinicio` | Banco de prova `teste_fotografias_450f2dc6867245678a07c5518730186e`; objetos em `fotos-dev/testes/51715efb88434c43b00420686082905e/`; `docker compose restart metadata-db seaweedfs` | Integração real e prova de persistência; nada apagado |
| `python -B scripts/validar_autenticacao.py` | Banco de prova `teste_usuarios_adf99b0b2e7b490c94bc6f9874b3c9d8` | Regressão das Etapas 3 e 4 |
| `docker compose --profile infra-v2 up -d --build --no-deps --wait auth-api` | Somente `auth-api` recriado | Publicar as rotas novas |

**Não houve** commit, push, merge, stash, reset, clean, troca de branch, `down`, `-v` nem `--remove-orphans`. Nenhum objeto ou linha foi excluído. O MinIO legado, a câmera, o ingestor, o InfluxDB e a VPS do professor não foram tocados. Os scripts E2E antigos não foram executados. Nenhum usuário foi criado na base de uso, que continua sem contas.

## 2. Ambiente e estado do Git

| Verificação | Resultado |
| --- | --- |
| Branch / HEAD | `feat/etapa-02-arquitetura-infra` / `608ef26` (igual a `origin/main`) |
| Docker | Engine `29.5.3`, Compose `v5.1.4`; `auth-api`, `metadata-db` e `seaweedfs` saudáveis |
| `docker compose config --quiet` | OK, com e sem os perfis `infra-v2`/`tools` |
| Redes | `auth-api` em `sd-net` + `infra-v2-net`; `seaweedfs` e `metadata-db` só em `infra-v2-net` (interna) |
| Python do host | `3.14.3`, sem FastAPI/boto3; testes executados em contêiner Python `3.11.18` |
| Contêineres órfãos | O Compose avisa sobre contêineres parados de etapas anteriores (provas preservadas); não foram removidos |

## 3. Arquivos criados e modificados nesta etapa

| Arquivo | Situação | Conteúdo |
| --- | --- | --- |
| `services/auth-api/auth_service/fotografias.py` | Novo | Leitura multipart em blocos, validação Pillow, `FalhaFotografia`, modelo `FotografiaPublica` |
| `services/auth-api/auth_service/horario_captura.py` | Novo | Interpretação pura de `DateTimeOriginal`/`OffsetTimeOriginal`/`SubSecTimeOriginal` |
| `services/auth-api/auth_service/armazenamento_fotografias.py` | Novo | S3 com identidades de escrita e de leitura; PUT condicional, HEAD, GET |
| `services/auth-api/auth_service/repositorio_fotografias.py` | Novo | SQL parametrizado em `app.fotografias` |
| `services/auth-api/auth_service/servico_fotografias.py` | Novo | Reserva → PUT → HEAD → confirmação; retomada; reconciliação |
| `services/auth-api/auth_service/main.py` | Modificado | 3 rotas, tratamento de `FalhaFotografia`, registro seguro estendido |
| `services/auth-api/auth_service/permissoes.py` | Modificado | `exigir_consulta_fotografias` |
| `services/auth-api/auth_service/migracoes.py` | Modificado | Aplica todas as migrações `NNN_*.sql` em ordem; compatível com a anterior |
| `services/auth-api/requirements.txt` | Modificado | `boto3==1.40.76`, `Pillow==12.0.0` (mesmas versões da câmera e das restrições) |
| `infra/postgres/migracoes/003_criar_fotografias.sql` | Novo | Tabela, restrições, gatilho, índice e privilégios mínimos |
| `docker-compose.yml` | Modificado | Variáveis e secrets da API, dependência do SeaweedFS, serviço `validacao-fotografias` |
| `infra/validation/Dockerfile` | Modificado | Copia o novo teste de integração |
| `scripts/inicializar_ambiente_local.py` | Modificado | Gera os dois secrets da API |
| `scripts/validar_fotografias.py` | Novo | Executa a integração e, opcionalmente, o reinício com verificação |
| `.env.example` | Modificado | Nomes `BUCKET_FOTOGRAFIAS` e `PREFIXO_OBJETOS_FOTOGRAFIAS` (sem credenciais) |
| `services/auth-api/tests/test_fotografias.py` | Novo | 22 testes HTTP |
| `services/auth-api/tests/test_horario_captura.py` | Novo | 12 testes de EXIF |
| `services/auth-api/tests/apoio_imagens.py` | Novo | Gerador de imagens sintéticas |
| `infra/validation/test_integracao_fotografias.py` | Novo | 9 testes reais + modo de verificação pós-reinício |
| `infra/validation/test_integracao_usuarios.py` | Modificado | Teste de migração alterada adaptado à nova regra de nomes |
| `tests/test_configuracao_infraestrutura.py` | Modificado | +1 teste: a API não recebe a credencial `bootstrap` |
| `docs/fotografias.md` | Novo | Contrato |
| `docs/relatorio_fotografias.md` | Novo | Este relatório |
| `docs/contratos.md`, `docs/arquitetura_alvo.md`, `README.md` | Modificados | Etapa 5 implementada; nomes efetivos; fluxos |

O pacote `auth_service` e o diretório `services/auth-api` não foram renomeados. Não há arquivos com sufixos `etapa05`, `novo`, `v2` ou `final`.

## 4. Mapa de comunicação

```mermaid
flowchart LR
    AD[Administrador] -->|1 POST /api/fotografias<br/>JWT + multipart| API[auth-api FastAPI]
    CL[Cliente/Administrador] -->|GET metadados ou arquivo<br/>JWT| API
    API -->|2 papel, ativo, versão| PG[(PostgreSQL<br/>app.usuarios)]
    API -->|3 INSERT reservado<br/>6 UPDATE armazenado| FT[(PostgreSQL<br/>app.fotografias)]
    API -->|4 PUT If-None-Match:*<br/>identidade uploader| S3[(SeaweedFS<br/>fotos-dev)]
    API -->|5 HEAD / GET<br/>identidade reader| S3
    subgraph infra-v2-net [rede interna infra-v2-net]
      PG
      FT
      S3
    end
```

As pessoas falam apenas HTTP com a API, em `127.0.0.1:8000`. PostgreSQL e SeaweedFS ficam numa rede Docker interna, sem porta publicada efetiva. Só a API conhece as credenciais do banco e do S3, e cada identidade S3 faz um único papel.

## 5. Funcionamento detalhado

### 5.1 Autenticação antes do corpo

`enviar_fotografia()` em [main.py](../services/auth-api/auth_service/main.py) declara `Depends(exigir_administrador)` e recebe `Request` em vez de `UploadFile`. O FastAPI resolve as dependências antes de executar a função, então token ausente, inválido, expirado ou de serviço gera 401, e um cliente gera 403, **antes de qualquer leitura do corpo**. As rotas de leitura usam `exigir_consulta_fotografias` ([permissoes.py](../services/auth-api/auth_service/permissoes.py)). Toda a lógica de JWT continua em `tokens.py`/`permissoes.py`.

### 5.2 Recepção multipart com limite real

O FastAPI comum (`UploadFile`) guarda o arquivo inteiro num arquivo temporário antes de entregá-lo à rota, e não impõe limite às partes de arquivo. O `Content-Length` também não serve como proteção: pode faltar ou ser falso. `ler_fotografia_multipart()` ([fotografias.py](../services/auth-api/auth_service/fotografias.py)) faz assim:

1. exige `multipart/form-data` com `boundary`;
2. itera `request.stream()` e soma os bytes recebidos; acima de 8 MiB + 64 KiB, interrompe com 413;
3. alimenta o parser incremental `python_multipart.MultipartParser`; a parte de arquivo acima de 8 MiB também gera 413;
4. aceita exatamente **uma** parte, `name="arquivo"`, com `filename`; limita os cabeçalhos da parte a 8 KiB;
5. exige o fim correto da mensagem; um envio truncado gera 422.

O arquivo fica só em memória (≤ 8 MiB), compatível com o filesystem somente leitura do contêiner.

### 5.3 Validação pelos bytes

`validar_imagem()`:

1. O Pillow identifica o formato pelos bytes. Aceita `JPEG`, `MPO` (JPEG de celulares com várias imagens) e `PNG`; o resto gera 415.
2. O `Content-Type` da parte e a extensão do nome, se presentes, precisam corresponder ao formato real, senão 415. O nome não é usado para mais nada.
3. As dimensões vêm do cabeçalho, **antes de decodificar**: lados ≤ 12 000 px, total ≤ 40 MP, proporção ≤ 10:1. Fora disso, 422. Assim, um PNG de poucos bytes que declara 60 000 × 60 000 px é recusado sem alocar memória.
4. `verify()` confere estrutura e CRC; `load()` decodifica tudo e detecta truncamento. Falha em qualquer um gera 422.
5. O SHA-256 é calculado sobre os bytes recebidos. Os **mesmos bytes** vão para o S3: nada é redimensionado, recomprimido, reorientado ou despojado de EXIF.

### 5.4 Horário EXIF

[horario_captura.py](../services/auth-api/auth_service/horario_captura.py) é uma função pura e lê três etiquetas do IFD Exif:

```text
DateTimeOriginal   "2026:01:01 21:30:00"   → horário civil da captura
OffsetTimeOriginal "-03:00"                 → fuso daquele horário
SubSecTimeOriginal "25"                     → 0,25 s
=> exif_com_fuso, capturada_em_local 2026-01-01T21:30:00.250000,
   offset -03:00, capturada_em_utc 2026-01-02T00:30:00.250000Z
```

| Situação | `fonte_horario` | UTC preenchido? |
| --- | --- | --- |
| Data + offset válidos | `exif_com_fuso` | Sim |
| Data sem offset, ou offset ilegível/`-00:00` | `exif_sem_fuso` | **Não**: guarda só o horário civil |
| Sem EXIF, sem etiqueta, ou espaços/zeros (desconhecido) | `ausente` | Não |
| Data malformada/inexistente ou estrutura EXIF quebrada | `invalido` | Não |

`DateTime` (modificação do arquivo) e `DateTimeDigitized` (digitalização) são ignorados de propósito, porque não representam o momento da foto. GPS, número de série, lente e outras etiquetas pessoais não são lidos nem gravados; o teste `test_resposta_nao_expoe_gps_ou_aparelho` confirma. A origem temporal da câmera legada (`datetime.now()` na leitura) não foi reaproveitada como captura.

### 5.5 Persistência e migração

A convenção existente era `infra/postgres/migracoes/002_criar_usuarios.sql`, aplicada explicitamente por `auth_service.migracoes` com `metadata_admin` e registrada em `app.migracoes` com SHA-256. A nova migração segue essa convenção: `003_criar_fotografias.sql`. O `001-init.sh` não foi usado, porque só roda em volume vazio. `migracoes.py` passou a aplicar todos os arquivos `NNN_*.sql` em ordem. Uma versão já aplicada com conteúdo diferente bloqueia a execução, comportamento preservado e testado.

Garantias no banco, independentes da API:
- restrições de formato da chave S3, coerência `mime`/extensão, coerência dos campos de horário com `fonte_horario` e coerência dos estados;
- unicidade de `(usuario_id, chave_idempotencia)`;
- gatilho que impede voltar de `armazenado` e alterar metadados de origem;
- `metadata_app` com `SELECT`, `INSERT` e `UPDATE` **apenas** nas três colunas de estado de armazenamento, sem `DELETE`, DDL ou `UPDATE` em `estado_analise`.

### 5.6 SeaweedFS e identidades

A API recebe dois secrets, cada um com uma única identidade já existente desde a Etapa 2: `uploader` (`Write:fotos-dev`) e `reader` (`Read:fotos-dev`). O arquivo `seaweed-s3.json`, que contém também a `bootstrap` (Admin), **não** é montado na API; a lista de `/run/secrets` no contêiner vivo confirmou. [armazenamento_fotografias.py](../services/auth-api/auth_service/armazenamento_fotografias.py) não cria bucket, não altera política e não tem método de exclusão.

### 5.7 Consistência entre dois sistemas

PostgreSQL e S3 não participam de uma transação comum. O protocolo em [servico_fotografias.py](../services/auth-api/auth_service/servico_fotografias.py) segue cinco passos:

1. **Reserva**: INSERT com `estado_armazenamento='reservado'`, `foto_id`, chave, tamanho e hash.
2. **PUT condicional** (`If-None-Match: *`): nunca sobrescreve uma chave existente; se ela já existe, a resposta é 412.
3. **Conferência**: HEAD com a identidade `reader`, comparando `ContentLength` e o metadado `sha256`.
4. **Confirmação**: UPDATE para `armazenado`.
5. **Recuperação**: se 2 ou 3 falham, a linha vai para `erro`. Se 4 falha, a linha fica `reservado` e o objeto, íntegro, permanece. Repetir o envio com a mesma `Idempotency-Key` ou rodar a reconciliação conclui o registro. Nada é apagado para "esconder" o erro.

Na leitura (`/arquivo`), a API baixa o objeto e compara tamanho e SHA-256 com o PostgreSQL **antes** de responder. Uma divergência gera 500 `inconsistencia_armazenamento`, e os bytes adulterados não são entregues.

### 5.8 Erros e registros

Os erros têm `codigo` constante, `mensagem` genérica, `identificador_requisicao` e, quando útil, `foto_id`. Exceções do boto3, do psycopg e do parser nunca chegam à resposta. O log registra só recurso, método, estado, duração e identificador. Os testes conferem que o nome do arquivo, a chave S3, o token e o texto das exceções não aparecem; a varredura dos logs do `auth-api` não encontrou nenhum valor de segredo.

## 6. Explicação didática

**Por que as fotos vão para o SeaweedFS.** Uma fotografia é um objeto binário grande, lido inteiro e quase nunca alterado. Um armazenamento de objetos com interface S3 é feito para isso: guarda bytes por chave, escala em volume e não pesa no banco relacional. O SeaweedFS já estava configurado, privado e testado na Etapa 2, com identidades separadas de leitura e escrita.

**Por que os metadados ficam no PostgreSQL.** Quem enviou, quando, hash, tamanho, horário de captura e estado são dados estruturados que precisam de consultas, restrições, unicidade, chave estrangeira para `usuarios` e transações. O banco relacional garante isso, e o S3 não. A futura consulta por período e a fila de análise também dependem desses campos.

**Como a API liga os dois.** O `foto_id` (UUID gerado pelo servidor) aparece:
- na linha do PostgreSQL;
- na chave do objeto, `originais/<usuario_id>/<foto_id>.jpg`;
- nos metadados do objeto (`foto-id` e `sha256`).

Tamanho e SHA-256 ficam nos dois lados e são conferidos na gravação (HEAD) e na leitura (GET). Se um lado mudar, a API percebe.

**Por que EXIF e data de upload não são intercambiáveis.** `enviada_em` registra quando o servidor recebeu o arquivo; `DateTimeOriginal` registra quando a câmera fotografou. Uma foto tirada às 7 h na estufa pode ser enviada à noite, ou dias depois. Usar o upload como captura faria a foto ser associada às leituras de sensores erradas. Por isso:
- os campos são separados;
- sem EXIF, a captura fica `null`;
- sem fuso, o horário civil é guardado, mas não convertido para UTC, já que não se sabe se foi tirado em Brasília, em UTC ou noutro fuso.

## 7. Testes e resultados reais

### 7.1 Linha de base, antes de alterar código

`docker compose --profile tools run --rm --no-deps infra-validation`: **86 OK** (22 raiz, 56 `auth-api`, 8 câmera). Confirma o registro do relatório anterior antes da Etapa 5.

### 7.2 Unitários, depois

| Suíte | Testes | Resultado |
| --- | --- | --- |
| Raiz (`tests/`) | 23 (22 + 1 novo) | OK |
| `services/auth-api/tests` | 90 (56 + 22 fotografias + 12 EXIF) | OK |
| `services/camera-producer/tests` | 8 | OK |
| **Total** | **121** | **OK**, código 0 |

Durante o desenvolvimento, a primeira execução teve **1 falha**: `test_corrida_com_mesma_chave_resulta_em_uma_fotografia`. A causa estava no teste, não na API: `with TestClient(app)` dispara o lifespan, que exige as variáveis OAuth2 de produção. A correção foi usar `TestClient(app)` sem `with`, como os demais testes. A execução seguinte passou integralmente.

### 7.3 Integração real

| Comando | Resultado |
| --- | --- |
| `python -B scripts/validar_fotografias.py --reinicio` | **9/9 OK**; reinício executado, serviços saudáveis, `verificacao_pos_reinicio: true`, `volumes_preservados: true` |
| `python -B scripts/validar_autenticacao.py` | **9/9 OK**: login, papéis, revogação e consulta de sensores; recursos preservados |

| Teste de integração (fotografias) | O que comprova |
| --- | --- |
| `test_01_migracoes_aditivas_e_reexecucao` | `{2: True, 3: True}` e depois `{2: False, 3: False}` |
| `test_02_admin_envia_jpeg_com_fuso_e_bytes_identicos_no_s3` | Login real do administrador; linha `armazenado`; chave correta mesmo com nome `../../evil.jpg`; UTC correto; bytes e SHA-256 idênticos no S3 |
| `test_03_cliente_403_no_envio_e_le_metadados_e_original` | Cliente: 403 no envio sem gravar nada; 200 em metadados (sem chave/prefixo) e no download; 401 sem token; 404; PNG `exif_sem_fuso` com UTC nulo |
| `test_04_permissoes_s3_anonimo_leitor_e_escritor` | Tabela 7.4 |
| `test_05_falha_sql_apos_s3_e_retomada_idempotente` | Queda simulada do UPDATE: 503, linha `reservado`, objeto íntegro; repetição: 200, mesmo `foto_id`, `armazenado` |
| `test_06_reconciliacao_com_banco_real` | Reconciliação conclui a reserva no PostgreSQL real |
| `test_07_s3_indisponivel_registra_erro` | Endpoint fechado: 503 e linha `erro`/`armazenamento_indisponivel` |
| `test_08_corrida_com_mesma_chave` | 4 envios simultâneos: `[200, 200, 200, 201]`, 1 linha, 1 `foto_id` |
| `test_09_privilegios_minimos_e_integridade_no_banco` | Sem DELETE/DDL/UPDATE de hash ou análise; DELETE recusado; gatilho bloqueia regressão de estado; CHECK recusa horário incoerente |

Persistência: a foto `62c45511-8223-47ce-8311-09a31fe15799` (SHA-256 `9966c532…be14c`, 830 bytes) foi relida do PostgreSQL e do SeaweedFS **depois** de `docker compose restart metadata-db seaweedfs`, com hash idêntico.

### 7.4 Permissões S3 observadas

| Operação | HTTP | Interpretação |
| --- | --- | --- |
| Anônimo GET objeto / LIST / PUT | 403 / 403 / 403 | Bucket não é público |
| `reader` PUT / DELETE | 403 / 403 | Leitor não escreve nem exclui |
| `uploader` GET / LIST | 403 / 403 | Escritor não lê |
| `uploader` criar bucket / ler política / alterar política | 403 / 403 / 403 | Sem privilégio administrativo |
| `uploader` PUT condicional sobre chave existente | 412 | Original não é sobrescrito |
| `uploader` **DELETE** (chave inexistente) | **200** | **`Write` inclui exclusão**: a credencial não é "put-only" |

A sonda de exclusão usou uma chave inexistente; nenhum objeto foi removido.

### 7.5 Verificações no ambiente vivo

| Verificação | Resultado |
| --- | --- |
| `POST /api/fotografias` sem token e com token inválido | 401 / 401 |
| `GET` de metadados e de arquivo sem token | 401 / 401 |
| `GET /api/sensores/leituras` sem token (regressão) | 401 |
| OpenAPI | As 3 rotas novas presentes, além das anteriores |
| HEAD de chave inexistente pelo contêiner `auth-api` | `False`: rede, credencial `reader` e bucket funcionam |
| Reconciliação na base de uso | `{"concluidas": 0, "sem_objeto": 0, "falhas": 0}`: `app.fotografias` existe e a conta da API a lê |
| `/run/secrets` no `auth-api` | `metadata_app_password`, `seaweed_escrita_fotografias`, `seaweed_leitura_fotografias`, `segredo_jwt_usuarios`; **sem** `seaweed_s3` |
| Busca de valores de segredo em arquivos versionáveis e nos logs do `auth-api` | Nenhuma ocorrência |
| `git diff --check` | Sem problemas |

### 7.6 Não executado ou bloqueado

- **Upload pelo contêiner vivo com administrador real da base de uso:** a base de uso não tem contas e não foi criada nenhuma. O fluxo autenticado completo foi comprovado na integração, com o mesmo código, PostgreSQL e SeaweedFS reais e banco isolado.
- **Coleção Bruno:** não versionada; só um exemplo textual em `docs/fotografias.md`.
- **Corte de rede no meio do upload em ambiente real:** coberto por unidade (desconexão vira `envio_interrompido`) e pelo limite de fluxo; não foi provocado com tráfego real.
- **Scripts E2E antigos:** não executados (gravam e excluem dados ou reiniciam serviços legados).

## 8. Cenários de falha

| Cenário | Comportamento comprovado | Teste |
| --- | --- | --- |
| Arquivo > 8 MiB ou corpo sem `Content-Length`/com valor falso | 413 durante a leitura | `test_limite_exato_aceito_e_acima_rejeitado_413`, `test_corpo_grande_e_content_length_mentiroso` |
| Formato divergente, GIF, BMP, SVG, texto | 415, nada gravado | `test_formato_alegado_divergente_e_nao_suportado` |
| Truncado, CRC quebrado, vazio | 422 (ou 415 se o cabeçalho for ilegível) | `test_corrompido_vazio_e_truncado` |
| Bomba de descompressão / proporção | 422 sem decodificar | `test_dimensoes_desproporcionais_e_bomba_de_descompressao` |
| S3 indisponível | 503, linha `erro`, `foto_id` informado | unidade + `test_07` |
| PostgreSQL falha após o PUT | 503 `registro_pendente`; objeto mantido; retomada idempotente | unidade + `test_05`, `test_06` |
| Mesma chave, conteúdo diferente | 409 | `test_idempotencia_mesmo_conteudo_conflito_e_chave_invalida` |
| Corrida com mesma chave | 1 linha e 1 objeto | unidade + `test_08` |
| Objeto alterado no storage | Download recusado (500), sobrescrita recusada | `test_download_pendente_divergente_e_s3_indisponivel`, `test_objeto_existente_com_conteudo_diferente_nao_e_sobrescrito` |
| Reinício de banco e storage | Linha e objeto íntegros | `validar_fotografias.py --reinicio` |

## 9. Pendências e riscos

| Prioridade | Pendência | Encaminhamento |
| --- | --- | --- |
| Alta | `uploader` (`Write`) **pode excluir objetos** no SeaweedFS 4.54 | A API não chama DeleteObject (testado). Avaliar política de bucket com `Deny s3:DeleteObject`, ação mais granular, se suportada, ou versionamento, e **testar** antes de declarar "put-only" |
| Alta | Trabalho das Etapas 2–5 sem commit numa branch única | Separar em commits/PRs por etapa (decisão da equipe; checkpoint em `.local/`) |
| Média | Sem limitação de taxa nas rotas de fotografias | Limitar por usuário antes de exposição externa (Nginx/Etapa 8 ou middleware) |
| Média | Reconciliação é manual | Agendar ou integrar ao worker da Etapa 6 |
| Média | Tarefa de análise ainda não é criada na confirmação | Etapa 6: inserir a tarefa na mesma transação do `UPDATE armazenado` |
| Média | Bancos `teste_*` e objetos `testes/<uuid>/` acumulam | Mantidos como prova; definir política de limpeza autorizada |
| Baixa | Fonte de horário `informada` (digitada pelo usuário) não implementada | Avaliar na consulta integrada |
| Baixa | Erro genérico de banco responde "Serviço de usuários temporariamente indisponível" também nas rotas de fotografias | Mensagem mais neutra numa revisão futura |
| Baixa | Python do host sem dependências | Testes rodam em contêiner (documentado) |

## 10. Critérios de conclusão

| Critério | Situação | Evidência |
| --- | --- | --- |
| 1. Administrador envia JPEG/PNG; cliente recebe 403 | **Atendido** | `test_02`, `test_03`, unidades |
| 2. Metadados e objeto vinculados por `foto_id`, chave, tamanho e SHA-256 | **Atendido** | `test_02` (linha + metadados S3), restrições SQL |
| 3. Original recuperado autenticado com hash igual | **Atendido** | `test_03`, unidades de download |
| 4. EXIF com/sem fuso, ausente e inválido sem fabricar captura | **Atendido** | 12 unidades EXIF, `TestHorariosNaResposta`, `test_02`/`test_03` |
| 5. Durabilidade; falhas parciais explícitas e recuperáveis | **Atendido** | `test_05`–`test_07`, reinício verificado |
| 6. Sem bucket anônimo nem segredo em Git/log/resposta | **Atendido** | Tabela 7.4; varredura de segredos |
| 7. Testes novos e anteriores executados | **Atendido** | 121 unitários + 18 integração; linha de base 86 preservada |
| 8. Documentação completa, sem IA declarada | **Atendido** | `docs/fotografias.md`, este relatório, contratos/arquitetura/README |

**Conclusão: Etapa 5 concluída localmente.** A ressalva de segurança está registrada: a identidade de escrita do SeaweedFS também pode excluir objetos.

## 11. Próximos passos (não iniciados)

A Etapa 6 (análise com YOLOv8 e Tesseract) deverá:
- criar a tabela de tarefas com lease, inserida na mesma transação da confirmação do armazenamento;
- implementar um worker com S3 **somente leitura** (`reader`);
- gravar resultados versionados por `(foto_id, versao_pipeline)`;
- usar `estado_analise` com os valores já previstos.

Antes disso, convém resolver a exclusão permitida à identidade `uploader` e versionar o trabalho acumulado.

## 12. Conclusão técnica

O sistema agora separa **bytes** e **significado**:
- o SeaweedFS guarda o original intacto, privado e acessível só pela API;
- o PostgreSQL guarda quem enviou, quando chegou, quando foi capturado (se o EXIF permitir saber) e em que estado está;
- o `foto_id`, o tamanho e o SHA-256 amarram os dois lados.

Como não existe transação entre os dois sistemas, cada passo foi tornado repetível e verificável, e a falha parcial vira um estado explícito e recuperável, em vez de um objeto órfão silencioso ou de uma exclusão que esconderia o erro. A IA não foi iniciada.

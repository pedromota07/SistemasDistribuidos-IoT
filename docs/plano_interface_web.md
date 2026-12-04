# Plano da interface web — Etapa 0: auditoria de contratos

> Registro histórico de uma etapa anterior. Para a configuração vigente, consulte [Arquitetura](arquitetura_alvo.md).

Auditoria feita em 24/11/2026, somente leitura, sobre a `main` local. Nenhum código de frontend
foi criado e nenhum serviço, banco, volume ou objeto foi alterado.

## 1. Estado do repositório

| Item | Situação |
| --- | --- |
| Branch local | `main`, igual a `origin/main` (`e431b4e`), conferido com `git ls-remote` |
| Branch `Interface` citada no plano | **Não existe** no remoto nem localmente |
| Alterações locais | Apenas `docker-compose.override.yml` (não rastreado: API em `127.0.0.1:8001` e rede extra). Preservar |
| Stash / commits pendentes | Nenhum |
| Stack em execução | `auth-api`, `analise-imagens`, `metadata-db`, `seaweedfs`, `influxdb`, `mosquitto`, `sensor-ingestor`, todos saudáveis |
| OpenAPI | Extraído de `http://127.0.0.1:8001/openapi.json` (API 0.2.0) e conferido com o código |

Volume real no banco `agricultura`, contado com transação `READ ONLY`:

- 3 usuários: 1 administrador e 2 clientes, todos ativos.
- 30 fotografias armazenadas. Só 2 têm horário EXIF com fuso; as outras 28 têm `fonte_horario = ausente`.
- Tarefas por versão de pipeline: v1 com 6, v2 com 18, `v3-ocr-det` com 12 (versão ativa). Todas estão concluídas.

## 2. Inventário da API

Autenticação humana por `Authorization: Bearer <JWT>`. O JWT dura 15 minutos
(`TEMPO_EXPIRACAO_TOKEN_MINUTOS`, máximo 30) e não há renovação. Cada requisição relê no
banco se a conta está ativa e se o token ainda vale; mudar o papel ou desativar a conta
invalida o token na hora. `/oauth/token` é OAuth2 de serviço (`client_credentials`) e não
deve ser usado pela interface.

| Método e rota | Permissão | Resposta | Observações para a interface |
| --- | --- | --- | --- |
| `POST /autenticacao/entrar` | pública, com limite por IP (429 + `Retry-After: 60`) | `access_token`, `expires_in` | Corpo JSON `nome_usuario` e `senha`; 401 genérico |
| `GET /usuarios/eu` | autenticado | `UsuarioPublico` | Fonte do papel para o menu e as guardas de rota |
| `POST /usuarios` | administrador | `UsuarioPublico` (201), 409 se duplicado | Senha com 12 ou mais caracteres; papel `cliente` ou `administrador` |
| `PATCH /usuarios/{identificador}` | administrador | `UsuarioPublico`, 404, 409 | Exige `ativo` e `papel` juntos; o administrador não altera a si mesmo |
| `POST /api/fotografias` | administrador | `FotografiaPublica` (201; 200 em repetição idempotente) | Multipart com campo `arquivo`; JPEG ou PNG até 8 MiB; aceita `Idempotency-Key` (8 a 128 caracteres `[A-Za-z0-9_-]`) |
| `GET /api/fotografias/{foto_id}` | cliente ou administrador | `FotografiaPublica` | Separa `enviada_em`, `capturada_em_local`, `offset_captura`, `capturada_em_utc` e `fonte_horario` |
| `GET /api/fotografias/{foto_id}/analise?versao_pipeline=` | cliente ou administrador | `AnalisePublica` | Sem `versao_pipeline`, usa a versão ativa; caixas em pixels da imagem original |
| `GET /api/fotografias/{foto_id}/arquivo` | cliente ou administrador | bytes JPEG ou PNG | `Content-Disposition: attachment`, `ETag` (sha256) e CSP sandbox; carregar via `fetch` + Blob |
| `GET /api/sensores/leituras?inicio=&fim=` | cliente ou administrador | `RespostaSensores` | RFC 3339 com fuso obrigatório; janela de até 7 dias; até 1000 leituras (422 acima disso); sem paginação |
| `GET /health` | pública, fora do OpenAPI | `{"status":"ok"}` | Só indica que o processo da API responde |

Erros: o campo `detail` é texto ou um objeto `{codigo, mensagem, identificador_requisicao}`.
O cabeçalho `X-Identificador-Requisicao` aparece em fotografias e sensores. Validação
inválida devolve sempre `422 "Dados de entrada inválidos."`, sem detalhar o campo; os
formulários precisam validar no cliente com as mesmas regras. Falha do banco devolve 503.
**Não há CORS**: a interface precisa estar na mesma origem da API ou atrás de um proxy.

## 3. Matriz tela → endpoint → lacuna

| Tela | Endpoints existentes | Lacuna | Alteração prevista |
| --- | --- | --- | --- |
| Login | `POST /autenticacao/entrar`, `GET /usuarios/eu` | Sem renovação de token: com o token só em memória, o usuário volta ao login a cada recarga e a cada 15 min | Primeira versão: aviso de expiração com `expires_in` e novo login. Sessão persistente (cookie HttpOnly + CSRF) fica para uma etapa própria, se aprovada |
| Visão geral | nenhum agregador | Não há contagens de fotos, análises por estado, últimas tarefas nem disponibilidade | `GET /api/painel/resumo` (seção 4.2) |
| Sensores | `GET /api/sensores/leituras` | **A origem não está configurada** (as variáveis `*_INFLUX_LEITURA` estão vazias; a rota devolve 503 `origem_nao_configurada`). O InfluxDB local não pode ser lido pela API, ver R1 | Interface pronta para os estados 503, 422 e vazio. Decidir a fonte (seção 5) |
| Fotografias (galeria) | nenhum de listagem | **Não existe `GET /api/fotografias`**: sem os UUIDs, a galeria não tem como começar | `GET /api/fotografias` paginado (seção 4.1) |
| Miniaturas | `.../arquivo` (original até 8 MiB) | Uma galeria de 30 itens baixaria até 240 MiB | Primeira versão: carregar originais só na viewport, no máximo 4 por vez. Depois, se necessário: `GET .../miniatura` gerada sob demanda pela API |
| Upload | `POST /api/fotografias` | Nenhuma | Progresso real com `XMLHttpRequest.upload.onprogress`; `Idempotency-Key` gerada uma vez por arquivo e reutilizada nas novas tentativas |
| Detalhe da foto | `GET .../{id}`, `.../analise`, `.../arquivo` | (a) Sem lista das versões de pipeline com resultado. (b) Na versão ativa, 18 das 30 fotos aparecem `pendente` com tarefa nula, mesmo tendo resultado v2. (c) Overlay: as caixas estão nos pixels armazenados e a orientação EXIF não é exposta (R4) | Incluir `versoes_disponiveis` e `orientacao_exif` na listagem ou em `.../analise` |
| Histórico integrado | sensores + metadados de foto, separadamente | Sem consulta por período nos dois lados. Apenas 2 de 30 fotos têm horário de captura correlacionável | `GET /api/historico-integrado` (seção 4.3) |
| Administração | `POST /usuarios`, `PATCH /usuarios/{id}` | **Não existe `GET /usuarios`**: não há como listar contas nem obter o `identificador` usado no PATCH | `GET /usuarios` paginado, só para administrador (seção 4.4) |
| Estado operacional | `GET /health` | Sem estado do banco, do SeaweedFS, da origem de sensores nem do worker. O worker só tem healthcheck interno do Docker (`/tmp/worker-vivo`) e nenhum sinal de vida no banco | `GET /api/sistema/estado` (seção 4.5), com o worker como `desconhecido` enquanto não houver sinal de vida |

## 4. Endpoints novos propostos

Todos são de leitura, no `auth-api`, e não exigem migração de schema, salvo os índices indicados.
O papel `metadata_app` já tem `SELECT` nas tabelas envolvidas (`fotografias`, `usuarios`, `tarefas_analise`, `resultados_analise`, `deteccoes_analise`).

### 4.1 `GET /api/fotografias` (cliente e administrador)

- Parâmetros: `limite` (1 a 100, padrão 24), `cursor` (opaco), `ordenar=enviada_em|capturada_em_utc` (sempre decrescente, desempate por `foto_id`).
- Filtros opcionais: `estado_armazenamento`, `estado_analise` (da versão ativa) e o intervalo `inicio`/`fim` (RFC 3339 com fuso), aplicado sobre o campo de ordenação.
- Resposta: `itens` com os campos de `FotografiaPublica`, mais `estado_analise_versao` e `quantidade_deteccoes` da versão ativa. Inclui também `proximo_cursor`.
- Nunca devolve `chave_objeto`, `bucket_objeto`, `sha256` ou `chave_idempotencia`.
- Paginação por cursor (keyset), não por `OFFSET`. Junção com `tarefas_analise` e `resultados_analise` em uma única consulta, sem N+1.
- Índice novo: `(enviada_em DESC, foto_id)`. Ordenar por captura pede `(capturada_em_utc DESC, foto_id)` também. Os dois vêm em uma migração `007`, a única alteração de schema do plano.

### 4.2 `GET /api/painel/resumo` (cliente e administrador)

- Contagens de fotos por estado de armazenamento e por estado da análise na versão ativa; `versao_pipeline` ativa; últimas 10 tarefas, com `foto_id`, estado, `concluido_em` e `erro_codigo`.
- Sensores: não consulta o InfluxDB aqui. Devolve apenas se a origem está configurada; a tela de sensores faz a consulta.

### 4.3 `GET /api/historico-integrado` (cliente e administrador)

- Mesma janela e mesmas regras de `inicio`/`fim` dos sensores.
- Devolve, em blocos separados: as leituras (mesmo contrato e mesmos limites de `/api/sensores/leituras`); as fotos com `capturada_em_utc` dentro da janela; e as correspondências.
- Regra de correspondência explícita: para cada foto, a leitura mais próxima de cada campo, desde que `|Δt| ≤ tolerancia_segundos` (parâmetro, padrão 600, igual ao período de 10 min informado para a fonte do professor, ainda não confirmado). Empate fica com a leitura anterior. Nada é interpolado.
- Fotos `exif_sem_fuso`, `ausente` ou `invalido` aparecem em `fotos_sem_horario_confiavel`, nunca correlacionadas pelo `enviada_em`.
- Se a origem de sensores falhar, as fotos são devolvidas com `sensores: {estado: "indisponivel", codigo}`, sem 5xx no conjunto.

### 4.4 `GET /usuarios` (administrador)

- Paginado (`limite`, `cursor` por `criado_em`, `identificador`), com filtros `papel` e `ativo`.
- Devolve `UsuarioPublico`, sem hash de senha nem `versao_token`.
- Ativar e desativar já existe via `PATCH`; nenhuma operação nova.

### 4.5 `GET /api/sistema/estado` (administrador)

Cada componente vem como `{estado: saudavel|indisponivel|nao_configurado|desconhecido, verificado_em}`:

| Componente | Como verificar |
| --- | --- |
| `api` | Sempre `saudavel` se respondeu |
| `banco_metadados` | `SELECT 1` com timeout curto |
| `armazenamento_fotografias` | Leitura de metadados (`HEAD`) de um objeto já registrado, com a credencial de leitura que a API já usa |
| `origem_sensores` | `nao_configurado`, ou um teste leve com timeout. Precisa de limite de frequência para não sobrecarregar o servidor do professor |
| `worker_analise` | `desconhecido`; informar só a última conclusão de tarefa (`max(concluido_em)`) como observação, sem inferir que o worker está vivo. Um sinal de vida real exigiria uma tabela nova, fora deste plano |

Sem DSNs, hosts, chaves, nomes de bucket ou mensagens de exceção na resposta.

## 5. Riscos e decisões pendentes

| # | Risco ou decisão | Impacto | Recomendação |
| --- | --- | --- | --- |
| R1 | O ingestor local grava `leitura_sensor` com tags `sensor_id`, `tipo` e `unidade` e um único campo `valor`. A API espera um campo por variável (`temperature`, `humidity`, `pressure`, `rssi`). Além disso, `ConfiguracaoLeitura` exige HTTPS fora do loopback, o que recusa `http://influxdb:8086` | A tela de sensores não tem dados locais. Os dados do simulador não podem ser exibidos sem mudar o backend | **Decisão sua**: (a) aguardar as credenciais do InfluxDB do professor; ou (b) criar um adaptador local de leitura, somente leitura, com origem rotulada `simulada`, para o esquema `leitura_sensor`. Essa opção mexe no backend e precisa de aprovação |
| R2 | Token de 15 min sem renovação, mantido só em memória | Novo login a cada recarga e a cada 15 min | Aceitar na primeira versão; avaliar cookie HttpOnly + CSRF em etapa separada |
| R3 | 28 de 30 fotos sem EXIF | O histórico integrado terá poucas correspondências | Mostrar a ausência de forma explícita. Para validar, enviar fotos com `OffsetTimeOriginal` |
| R4 | **Confirmado**: as caixas e `largura`/`altura` estão nos pixels **armazenados**, sem rotação EXIF (`processador_imagens.py`: o detector roda no original; o OCR é que orienta a imagem). O navegador exibe `<img>` já girado (`image-orientation: from-image`), e a API **não expõe** a tag Orientation | Em fotos de celular com Orientation 5 a 8, as caixas ficam desalinhadas | Expor `orientacao_exif` (1 a 8) em `FotografiaPublica` ou em `.../analise`. A interface desenha a imagem crua (`image-orientation: none`) num canvas e aplica a mesma transformação à imagem e às caixas. Testar com foto de orientação 6 |
| R5 | Versão ativa `v3-ocr-det` tem resultado só para 12 fotos; a reconciliação automática exige `RECONCILIAR_TAREFAS_ANALISE=1` | A galeria mostraria 18 fotos como pendentes | A interface mostra a versão consultada e permite trocar entre versões existentes (exige `versoes_disponiveis`); nenhum reprocessamento automático |
| R6 | A câmera grava no SeaweedFS e publica no MQTT, mas não cria linha em `app.fotografias` | Fotos da câmera não aparecem na galeria | Fora de escopo. Documentar na interface que a galeria mostra fotos enviadas pela API |
| R7 | O 422 genérico da API não aponta o campo inválido | Mensagens de formulário pobres | Validar no cliente (Zod) com as mesmas regras: login `[a-z0-9_.-]{3,64}`, senha de 1 a 72 bytes no login e 12 ou mais caracteres na criação |
| R8 | Nginx na mesma origem | A API hoje publica `127.0.0.1:8000` (ou 8001 com o override). `compartilhar_api.py` expõe a API pelo Dev Tunnels | O serviço `interface-web` publica uma porta e faz proxy de `/autenticacao`, `/usuarios`, `/api` e `/health`. `/docs` e `/openapi.json` só em desenvolvimento. Decidir se o túnel passa a apontar para o Nginx |
| R9 | Teste pré-existente: o `infra-validation` não copia `docker-compose.yml` | Uma falha na suíte raiz | Corrigir em separado (`COPY docker-compose.yml ./`), com aprovação |

## 6. Sequência proposta

1. **Etapa 0 (esta)**: aprovar a matriz e decidir R1, R2 e R8.
2. **Backend mínimo para a interface**: `GET /api/fotografias`, `GET /usuarios`, `versoes_disponiveis`, `orientacao_exif`, migração `007` com índices, testes na suíte `auth-api`.
3. **Etapa 1**: `services/interface-web` (Vite, React e TypeScript), login e guardas de rota.
4. **Etapa 3** antes da 2 se R1 continuar sem solução: galeria, upload e visualizador já têm dados reais.
5. **Etapas 2, 4 e 5** conforme a fonte de sensores, o histórico integrado e o estado operacional forem liberados.
6. **Etapa 6**: Nginx, Playwright e documentação.

Fontes conferidas: `services/auth-api/auth_service/*.py`, `infra/postgres/migracoes/002–006`,
`docker-compose.yml`, `docker-compose.override.yml`, `services/sensor-ingestor/ingestion/contract.py`,
`services/camera-producer/camera_app/`, `docs/contratos.md`, `docs/consulta_sensores.md`,
`docs/arquitetura_alvo.md`, `README.md` e o OpenAPI em execução.

## 7. Situação da implementação (branch local `interface`, 24/11/2026)

Todas as etapas foram implementadas localmente. Operação e detalhes: [interface_web.md](interface_web.md).

| Item do plano | Situação |
| --- | --- |
| Branch `interface` | Criada localmente a partir de `main` (`e431b4e`); sem commit nem push |
| 4.1 `GET /api/fotografias` | Implementado (cursor, filtros, versão ativa, sem N+1) |
| 4.2 `GET /api/painel/resumo` | Implementado |
| 4.3 `GET /api/historico-integrado` | Implementado com a regra da seção 4.3 |
| 4.4 `GET /usuarios` | Implementado |
| 4.5 `GET /api/sistema/estado` | Implementado; worker sempre `desconhecido` |
| `versoes_disponiveis` | Em `.../analise` (tarefas) e na listagem (resultados) |
| `orientacao_exif` (R4) | Resolvido no cliente: a interface lê a tag dos bytes baixados e transforma imagem e caixas; nenhuma mudança de schema |
| R1 fonte de sensores | Adaptador somente leitura `ORIGEM_INFLUX_LEITURA=simulada` + `ESQUEMA_INFLUX_LEITURA=leitura_sensor`. O bucket local está vazio e o simulador está parado; nenhum token foi criado |
| R2 sessão | Token em memória, aviso de minutos restantes, volta à rota após novo login |
| R8 proxy | Serviço `interface-web` (Nginx, `127.0.0.1:8080`) na mesma origem; túnel do `compartilhar_api.py` não alterado |
| Migração `007` | Só índices; aplicada apenas nos bancos de prova, não no banco `agricultura` |
| Serviços em execução | `auth-api` e worker não foram recriados; a interface não foi iniciada no Compose principal |

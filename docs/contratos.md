# Contratos ativos da API

Todos os endpoints de negócio usam JWT **humano**, emitido por `POST /autenticacao/entrar`. Usuários têm papel `cliente` ou `administrador`. Token de serviço emitido por `POST /oauth/token` é separado e não autoriza as rotas humanas; não existem rotas demonstrativas de negócio.

| Método e rota | Permissão | Contrato principal |
| --- | --- | --- |
| `POST /autenticacao/entrar` | Público com usuário e senha | Retorna `access_token`, `token_type`, `expires_in` |
| `GET /usuarios/eu` | Cliente/administrador | Conta atual, sem hash nem segredo |
| `POST /usuarios` | Administrador | Cadastro de conta; 409 em duplicação |
| `PATCH /usuarios/{identificador}` | Administrador | Alteração de estado/papel; revoga token anterior |
| `POST /api/fotografias` | Administrador | Multipart JPEG/PNG até 8 MiB; `Idempotency-Key` opcional |
| `GET /api/fotografias/{foto_id}` | Cliente/administrador | Metadados e estados |
| `GET /api/fotografias/{foto_id}/arquivo` | Cliente/administrador | Bytes originais e hash |
| `GET /api/fotografias/{foto_id}/analise` | Cliente/administrador | Versão, detecções, OCR e estados persistidos |
| `GET /api/sensores/leituras` | Cliente/administrador | `inicio`/`fim` com fuso, leitura somente de origem configurada; campo `origem` (`remota` ou `simulada`) |
| `GET /usuarios` | Administrador | Contas paginadas por cursor (`limite`, `cursor`, `papel`, `ativo`), sem hash |
| `GET /api/fotografias` | Cliente/administrador | Galeria paginada por cursor; filtros de estado e período; estado da análise principal; sem chave S3 |
| `GET /api/painel/resumo` | Cliente/administrador | Contagens reais por estado, fonte de horário e últimas tarefas |
| `GET /api/historico-integrado` | Cliente/administrador | Sensores + fotos do período e correlação explícita por horário EXIF com fuso |
| `GET /api/sistema/estado` | Administrador | Estado sanitizado dos componentes; worker sempre `desconhecido` (sem sinal de vida) |

A fonte real do InfluxDB do professor ainda não está disponível. Sem configuração válida, o endpoint de sensores informa indisponibilidade; não inventa medições.

## Integração da interface

Use a URL base do ambiente autorizado. No ambiente local, ela é `http://127.0.0.1:8000`. `/docs` permite experimentar os endpoints, e `/openapi.json` fornece o esquema de rotas e respostas. No navegador, use a mesma origem da API ou um proxy de desenvolvimento que encaminhe as chamadas para ela. A API atual não configura CORS para uma origem separada. [Acesso local e compartilhado](guia_publicacao_deploy_equipe.md#acesso-compartilhado-à-api).

1. Envie `{"nome_usuario":"…","senha":"…"}` como JSON em `POST /autenticacao/entrar`. Use `Authorization: Bearer <access_token>` nas chamadas autenticadas. `GET /usuarios/eu` informa o perfil ativo e permite exibir as ações correspondentes. [Autenticação e permissões](autenticacao.md).
2. Para sensores, envie `inicio` e `fim` no formato RFC 3339 com fuso. Trate a resposta vazia como ausência de leituras no intervalo e `503` como indisponibilidade da fonte. [Parâmetros, unidades e exemplo de resposta](consulta_sensores.md#contrato-http).
3. Para enviar uma foto, use `multipart/form-data` com o campo `arquivo`. Guarde o `foto_id` devolvido. Se usar `Idempotency-Key`, conserve a chave ao repetir o envio do mesmo arquivo. `201` indica criação e `200` indica repetição confirmada. Os metadados retornam JSON. A rota `/arquivo` entrega bytes e exige o cabeçalho Bearer, inclusive para exibir a imagem no navegador. [Exemplos de upload e download](fotografias.md#rotas).
4. Liste as fotos com `GET /api/fotografias?limite=24` e siga `proximo_cursor` até `null`. Com `ordenar=capturada_em_utc`, só entram fotos com EXIF com fuso.
5. Consulte `/api/fotografias/{foto_id}/analise` pelo UUID. `versoes_disponiveis` lista as versões com tarefa para a foto. Enquanto a tarefa ainda não produziu um resultado, `resultado` pode ser nulo. Para o histórico, passe `?versao_pipeline=<id_exato>`. O estado OCR `sem_texto` indica que a análise terminou sem reconhecer texto. [Estados e exemplo de resposta](analise_imagens.md#rota-de-consulta).

Use o código HTTP para orientar a interface. `401` indica sessão inválida ou expirada, `403` indica permissão insuficiente e `422` indica entrada inválida. No login, `429` inclui `Retry-After`. O campo JSON `detail` pode ser uma mensagem ou um objeto com `codigo`, `mensagem` e `identificador_requisicao`. [Erros de fotografias](fotografias.md#erros) · [Erros de sensores](consulta_sensores.md#erros).

## Fotografias e análise

- Originais guardados no SeaweedFS, relacionados ao PostgreSQL. No bucket protegido, a API salva `bucket` + `VersionId` + SHA-256, evitando entregar a versão mais recente incorreta.
- Tarefas YOLO/Tesseract são criadas na confirmação do upload e processadas assincronamente. O worker não possui credenciais S3 de escrita.
- Perfil padrão compartilhado por API e worker: `yoloworld-s-categorias-r2-ocr-det`. O OCR exige uma detecção válida de copo, planta em vaso ou vaso de planta. Os registros históricos conservam sua versão e seu modo de OCR.
- Estados incluem `reservado`, `armazenado`, `nao_analisada`, `pendente`, `processando`, `concluido` e `erro`, conforme recurso.
- Análise principal (galeria, detalhe, resumo e histórico usam a mesma consulta, `auth_service/analise_principal.py`):
  1. resultado concluído da configuração ativa; 2. resultado concluído mais recente de outra versão
  (`concluido_em` e `tarefa_id` decrescentes); 3. tarefa em processamento com reserva válida; 4. tarefa pendente
  (ou com reserva expirada); 5. erro; sem tarefa, `nao_analisada`. Tarefa `concluido` sem resultado persistido é
  apresentada como `erro` (`resultado_ausente`). Se o principal é histórico e a configuração ativa tem tarefa em curso,
  `GET /api/fotografias/{id}/analise` informa `reprocessamento` sem trocar o resultado principal. Consultas GET não
  criam tarefas; `versao_pipeline` na consulta continua disponível para auditoria de uma versão exata.

## Sensores

Janela temporal `[inicio,fim)` em UTC, com fuso obrigatório e teto de leituras. Campos e unidades só podem ser considerados reais quando forem confirmados pela fonte remota; dados locais de laboratório são simulações.

## Captura de câmera

O navegador envia JPEG/PNG pelo mesmo endpoint autenticado de fotografias, com horário declarado de captura quando disponível. O registro e a tarefa de análise seguem o contrato de upload.

## Interface web

A interface (`services/interface-web`) consome somente estas rotas, na mesma origem, por um Nginx. Detalhes de telas, regras e operação: [interface_web.md](interface_web.md).

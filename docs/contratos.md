# Contratos — autenticação implementada e propostas futuras

Atualização: 19/11/2026. A autenticação humana da Etapa 3 e a consulta temporal de sensores da Etapa 4 (`GET /api/sensores/leituras`) estão implementadas, assim como o envio e a leitura autenticados de fotografias da Etapa 5 (`/api/fotografias`) e a análise assíncrona com YOLOv8/Tesseract da Etapa 6 (`/api/fotografias/{foto_id}/analise`). A conexão real com o InfluxDB do professor está pendente de credenciais. A consulta integrada por período abaixo continua proposta; não são endpoints disponíveis. O OAuth2 de aplicação permanece separado.

## Convenções propostas para as operações futuras

- JSON UTF-8; identificadores UUID canônicos; timestamps de instantes em ISO 8601 UTC com `Z`.
- Intervalos temporais: `[inicio,fim)`, início inclusivo e fim exclusivo, `inicio < fim`. Exigir fuso explícito na entrada, normalizar para UTC; não interpretar horário ingênuo como UTC silenciosamente.
- Proposta inicial: limite de 31 dias por consulta; página padrão de 50, máximo de 100; limites sujeitos a validação com o volume real de dados.
- Erros com código estável, mensagem segura e ID de correlação, sem senha, token, string de conexão, caminho privado ou resposta bruta do banco.
- HTTP 401: identidade/token ausente, inválido ou expirado. HTTP 403: identidade válida sem permissão. 409: conflito de idempotência/estado. 413: arquivo acima do limite. 415: formato não aceito. 422: entrada estrutural/temporal inválida. 503: dependência indisponível.

## Etapa 3 — login humano e autorização implementados

Contas locais em `app.usuarios` no PostgreSQL. A identidade é `identificador`
UUID e o login é `nome_usuario`, não e-mail. `client_id` continua sendo uma
aplicação do OAuth2 legado. O contrato completo está em [autenticação](autenticacao.md).

| Operação implementada | Entrada | Saída/regra |
| --- | --- | --- |
| `POST /autenticacao/entrar` | `nome_usuario`, `senha` | 200: `access_token`, `token_type`, `expires_in`; 401 inválido/inativo; 429 excesso de tentativas |
| `GET /usuarios/eu` | Bearer humano | UUID, login, papel, estado e datas públicos; nunca hash ou versão interna |
| `POST /usuarios` | Administrador; `nome_usuario`, `senha`, `papel` opcional | 201; padrão `cliente`; 409 duplicado; cliente recebe 403 |
| `PATCH /usuarios/{identificador}` | Administrador; `ativo` e `papel` obrigatórios | 200; 404 inexistente; 409 ao alterar a própria conta |

Senhas: bcrypt custo 12; mínimo de 12 caracteres e máximo de 72 bytes UTF-8.
Login normalizado, único, de 3–64 caracteres ASCII. Sem cadastro público.
JWT humano: `sub`, `iss`, `aud`, `iat`, `nbf`, `exp`, `jti`, `tipo=usuario`,
`papel`, `versao`; chave e audiência próprias, validade padrão de 15 minutos.
Estado, versão e papel atuais são consultados no banco. Alterações de estado
ou papel revogam tokens anteriores, inclusive após reativação da conta.
O legado exige `tipo=servico`; tokens anteriores devem ser reemitidos.

Os erros de autenticação usam `detail` genérico, sem eco de entradas sensíveis.
Código próprio de erro e ID de correlação existem apenas nas falhas da consulta
de sensores; para as demais rotas são propostas futuras.
Os papéis desta etapa não concedem acesso direto ao banco, S3 ou InfluxDB.

| Recurso | Cliente | Administrador |
| --- | --- | --- |
| Consulta de sensores (implementada) | Somente leitura autorizada | Mesma restrição de leitura |
| Fotografias (implementado) | Consulta de metadados e download | Envio, consulta e download |
| InfluxDB do professor | Sem escrita | Sem escrita |

## Etapa 4 — consulta de sensores implementada

Contrato completo, exemplos e testes em [consulta de sensores](consulta_sensores.md).

| Operação implementada | Entrada | Saída/regra |
| --- | --- | --- |
| `GET /api/sensores/leituras` | Bearer humano (`cliente` ou `administrador`); `inicio`, `fim` RFC3339 com fuso | 200: `leituras[]` de `{instante, campo, valor, marcadores}`, `quantidade`, `limite`, `campos_ausentes`, `unidades`, `identificador_requisicao`; 401; 403; 422; 502/503/504 com `codigo` estável |

- Intervalo `[inicio,fim)` convertido para UTC com precisão de nanossegundo; janela máxima configurável (padrão 7 dias, teto 31), substituindo a proposta inicial de 31 dias.
- Sem paginação nesta versão: o teto de leituras é do servidor (padrão 1000) e, se excedido, retorna 422 sem dados parciais. A proposta de `proximo_cursor` fica para quando houver volume real conhecido.
- Um registro por `(instante, campo, marcadores)`: medições em instantes diferentes nunca são fundidas. Valor vazio é `null`; campo sem registros aparece em `campos_ausentes`; nada é interpolado.
- Filtro opcional por dispositivo não foi implementado: as tags reais do professor não são conhecidas. As tags string retornadas aparecem em `marcadores`.
- Os erros de origem já usam `codigo` e `identificador_requisicao`, cabeçalho `X-Identificador-Requisicao` e `Cache-Control: no-store`.

**Esquema do professor ainda não confirmado.** `temperature`, `humidity`, `pressure` e `rssi` são os fields permitidos. Bucket, measurement, tags, tipos e unidades vêm de configuração privada. Unidades só são declaradas com `UNIDADES_INFLUX_CONFIRMADAS=true`. O adaptador só chama `POST /api/v2/query`, monta o Flux no servidor e não tem setup, write ou delete.

## Etapa 5 — fotografias originais implementadas

Contrato completo em [fotografias](fotografias.md); execução em [relatório de fotografias](relatorio_fotografias.md).

| Operação implementada | Entrada | Saída/regra |
| --- | --- | --- |
| `POST /api/fotografias` | Bearer humano `administrador`; multipart, campo `arquivo`; `Idempotency-Key` opcional | 201 + `Location`; 200 em repetição idempotente; 401; 403 cliente; 409; 413; 415; 422; 500; 503 |
| `GET /api/fotografias/{foto_id}` | Bearer `cliente` ou `administrador` | Metadados sem chave S3/credencial; 404 inexistente |
| `GET /api/fotografias/{foto_id}/arquivo` | Bearer `cliente` ou `administrador` | Bytes originais via API, conferidos por tamanho e SHA-256; 409 se ainda não armazenado |

- JPEG/PNG até **8 MiB**, formato conferido pelos bytes (Pillow), lados ≤ 12 000 px, ≤ 40 MP, proporção ≤ 10:1; original nunca recodificado.
- `usuario_id` vem do token; o nome do arquivo não compõe a chave. Chave: `<prefixo>/<usuario_id>/<foto_id>.<ext>` (prefixo padrão `originais`; testes usam `testes/<uuid>/originais`).
- Horário: `fonte_horario` ∈ `exif_com_fuso`, `exif_sem_fuso`, `ausente`, `invalido`; `capturada_em_local` (civil, sem fuso), `offset_captura`, `capturada_em_utc` (só com offset confiável). `enviada_em` é separado e nunca substitui a captura.
- Estados: `estado_armazenamento` ∈ `reservado`, `armazenado`, `erro`; `estado_analise` ∈ `pendente`, `processando`, `concluido`, `erro` (sempre `pendente` nesta etapa; nenhuma análise existe).
- Nomes em relação à proposta anterior: `capturada_em_fonte` → `fonte_horario`; `capturada_em` → `capturada_em_utc`; `capturada_em_offset` → `offset_captura`; `upload_status` → `estado_armazenamento`; `status` → `estado_analise`; `object_key`/`content_type`/`size_bytes` → `chave_objeto`/`mime`/`tamanho_bytes`. Fonte `informada` (horário digitado pelo usuário) não foi implementada.

## Etapa 6 — análise de imagens implementada

Contrato completo em [análise de imagens](analise_imagens.md); execução em [relatório da análise](relatorio_analise_imagens.md).

| Operação implementada | Entrada | Saída/regra |
| --- | --- | --- |
| Enfileiramento (interno) | Confirmação `estado_armazenamento='armazenado'` | Tarefa `(foto_id, versao_pipeline)` inserida na **mesma transação**; idempotente |
| Worker `analise-imagens` | Tarefa reclamada com reserva | YOLOv8 (`cup`, `vase`, `potted plant`) e Tesseract (v3: também sem detecção, `OCR_SEM_DETECCAO=1`); resultado persistido |
| `GET /api/fotografias/{foto_id}/analise` | Bearer `cliente` ou `administrador` | Estado da análise, tarefa (tentativas, horários, `erro_codigo`) e resultado; 401; 404; 422 |

- Estados: `pendente → processando → concluido`; falha transitória volta a `pendente` com backoff; permanente ou tentativas esgotadas → `erro`. Reserva vencida permite retomada por outro worker.
- Detecção: `classe`, `confianca` em `[0,1]`, `caixa={x_min,y_min,x_max,y_max}` em pixels do original armazenado (na v2 a inferência roda em pé e as caixas são convertidas de volta), modelo e SHA-256 dos pesos, limiar e tamanho de inferência.
- OCR: `estado_ocr` ∈ `nao_executado`, `texto_encontrado`, `sem_texto`, `erro`, na imagem inteira e por região; `motivo_ocr` ∈ `sem_deteccao_relevante` (só com `OCR_SEM_DETECCAO=0`), `limite_regioes_ocr` quando `nao_executado`, senão `null`; palavras com confiança abaixo do limiar descartadas; caractere isolado só com leituras concordantes (`--psm 10` e `--psm 8`, confiança ≥ 85); texto vazio não é erro. Na v3 o texto de uma região inclui o texto localizado dentro da sua caixa.
- `concluido` exige detecção e OCR bem-sucedidos. Erro de OCR na última tentativa grava as detecções com `estado_ocr='erro'` e termina a tarefa em `erro`/`ocr_falhou` (falha parcial explícita).
- `UNIQUE(foto_id, versao_pipeline)`: nova versão gera análise distinta; repetição não duplica resultado. Conclusão só vale se o worker ainda for dono da reserva.
- Nomes em relação à proposta anterior: `deteccao_status`/`ocr_status` → `estado_ocr` por imagem e por região; lease → `dono_reserva`/`reserva_expira_em`; a tabela de tarefas é `app.tarefas_analise`.

## Etapa 7 — consulta integrada por período

Entrada: intervalo UTC `[inicio,fim)`, `referencia_temporal=captura|envio`, filtros autorizados e cursor opaco. Padrão proposto `captura`; fotos sem instante de captura conhecido não entram silenciosamente nesse filtro. A resposta informa quantos registros não puderam ser classificados temporalmente ou oferece consulta explícita dos desconhecidos. A referência `envio` usa `enviada_em` e deixa isso claro.

A medição do sensor e a captura da foto são instantes diferentes. A proposta inicial retorna coleções de amostras e fotos no intervalo, com resultados disponíveis, sem fingir igualdade entre timestamps. Uma associação por proximidade exige tolerância explícita, unidade temporal e regra de desempate, a validar depois de conhecer a frequência das amostras. Não interpolar nem gerar leituras como se fossem medidas reais.

Paginação estável de fotos por `(horario_referencia,foto_id)` e de amostras pelo contrato da fonte; cursores separados se a resposta trouxer as duas coleções. Nunca carregar imagens binárias em listagens. Respostas incluem estado da análise e indicação explícita de fonte indisponível; uma falha remota não deve virar lista vazia indistinguível de “nenhum dado”. Decidir na implementação entre resposta parcial declarada e HTTP 503, com teste de ambas as fontes.

## Idempotência e falhas entre sistemas

Idempotência lógica por `foto_id`, vinculada ao usuário e ao hash. Uma chave de idempotência do cliente pode mapear a esse ID; repetição com mesmos bytes retorna o mesmo recurso, com bytes diferentes resulta em 409. Não deduplicar automaticamente fotos de usuários diferentes apenas porque hashes coincidem.

**Implementado na Etapa 5:** `Idempotency-Key` por usuário (`UNIQUE(usuario_id, chave_idempotencia)`), reserva SQL → PUT condicional → HEAD → confirmação, e reconciliação manual (`python -m auth_service.servico_fotografias`) que conclui reservas com objeto íntegro, sem apagar nada. Implementado na Etapa 6: a tarefa de análise é inserida na mesma transação da confirmação (`marcar_armazenada`). Reservas de upload, confirmação de objeto e tarefa SQL seguem o protocolo descrito na [arquitetura](arquitetura_alvo.md). Não existe transação S3/SQL. Nenhum retorno de sucesso deve ocorrer antes do registro durável da tarefa. Exclusão/migração de fotos antigas está fora desta etapa.

## Contrato legado de sensores: correção implementada nesta etapa

O ingestor exige ID `[A-Za-z0-9_-]{1,64}` e tipo/unidade `[A-Za-z0-9_.%/-]{1,32}`. Antes, o produtor aceitava IDs sem esse limite e tipo/unidade com espaços; o consumidor descartava essas mensagens. A correção mínima acrescenta validação a `SensorConfig.__post_init__`, utilizada pela configuração do produtor.

O JSON não muda: `event_id`, `sensor_id`, `timestamp`, `tipo`, `valor`, `unidade`. Configurações válidas continuam válidas; entradas que o consumidor recusaria agora falham antes de publicar. Três testes novos exercitam limites e incompatibilidades, incluindo passagem do evento gerado pelo produtor pelo validador real do ingestor.

Limite preservado: `construir_evento()` aceita `event_id` fornecido pelo chamador sem validação própria; o fluxo real gera UUID e o ingestor o valida. A unidade antiga usa `e-001` como identificador artificial. Não foi ampliado o escopo da correção para alterar esse teste ou redesenhar o protocolo.

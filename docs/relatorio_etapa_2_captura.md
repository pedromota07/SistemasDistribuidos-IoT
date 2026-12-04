# Relatório da Etapa 2 — Captura de fotografias por webcam e celular

Este relatório não contém segredos, tokens, endereços privados da tailnet nem imagens privadas.
Endereços aparecem como `https://<anfitriao>.<tailnet>.ts.net`.

## 1. Diagnóstico do código inicial

**Estado do repositório.** A cópia local estava na branch `interface` (`b62e12b`), dois commits atrás
de `origin/main` (`8456256`, “Etapa 1: sensores simulados e painel de monitoramento”). O commit de
referência só existia no remoto; foi obtido com `git fetch` (atualiza apenas referências remotas). Não
houve `pull`, `checkout`, `reset`, `commit` nem `push`.

A diferença `HEAD..origin/main` (24 arquivos) trata de sensores/InfluxDB e não altera o módulo de
fotografias. Há sobreposição com esta etapa apenas em arquivos gerados ou compartilhados
(`services/interface-web/openapi.json`, `src/api/esquema.d.ts`, `src/api/consultas.ts`) e em
`services/auth-api/tests/test_interface_web.py`, que já tinha uma alteração local não versionada
(teste de origem remota do InfluxDB). As funcionalidades de que a Etapa 2 depende (rotas de
fotografias, SeaweedFS, worker, galeria) estão presentes na versão local, então a etapa foi
implementada sobre ela. A forma segura de atualizar está na seção 11.

**Contratos existentes (preservados).**

- `POST /api/fotografias`: só `administrador`; multipart com uma única parte `arquivo`, lida em
  blocos com limite de 8 MiB (sem `UploadFile`); validação pelos bytes (JPEG/PNG), UUID gerado
  pelo servidor, SHA-256 dos bytes recebidos, `Idempotency-Key`, PUT condicional no SeaweedFS,
  conferência e enfileiramento da análise na mesma transação.
- Horário: `fonte_horario` ∈ {`exif_com_fuso`, `exif_sem_fuso`, `ausente`, `invalido`} a partir de
  `DateTimeOriginal`/`OffsetTimeOriginal`/`SubSecTimeOriginal`; `enviada_em` = recebimento.
- `capturada_em_utc` é usado como “horário confiável” por: correlação foto × sensor
  (`historico_integrado.py`), ordenação `ordenar=capturada_em_utc`, `fotografias_no_periodo` e o
  índice parcial da migração `007`.
- Gatilho `proteger_fotografia`: metadados de origem imutáveis; `metadata_app` sem `UPDATE` nessas
  colunas; `metadata_worker` sem acesso a horários.

**Problemas encontrados.**

- Nginx: `Permissions-Policy "camera=()"` no servidor bloquearia a câmera. Hoje ele não chegava ao
  documento HTML (o `location /` redefine `add_header` e não o repetia), o que era incoerente.
- Galeria sem atualização automática: uma foto enviada pelo celular só aparecia no notebook após
  ação manual.
- Validação local só pelo `File.type`: arquivos sem tipo (comum em navegadores móveis) eram
  recusados e HEIC/HEIF recebia mensagem genérica.
- O banco em uso tinha as migrações `002`–`006` aplicadas; a `007` (somente índices) estava pendente.

## 2. Arquivos criados e modificados

**Criados**

| Arquivo | Conteúdo |
| --- | --- |
| `infra/postgres/migracoes/008_horario_captura_navegador.sql` | Colunas `captura_declarada_utc` e `offset_captura_declarada`, nova fonte, restrições e gatilho |
| `services/auth-api/tests/test_captura_navegador.py` | 17 testes de backend da etapa |
| `services/interface-web/src/componentes/CapturaCamera.tsx` | Diálogo de captura (câmera, pré-visualização, envio) |
| `services/interface-web/src/util/camera.ts` | `getUserMedia`, classificação de erros, captura do quadro, encerramento de trilhas |
| `services/interface-web/src/util/arquivos.ts` | Validação por assinatura de bytes, HEIC/HEIF, limite de 8 MiB |
| `services/interface-web/src/api/envioFotografias.ts` | Envio único (galeria e câmera) para `POST /api/fotografias` |
| `services/interface-web/testes/captura.test.tsx` | 18 testes de frontend da etapa |
| `docs/relatorio_etapa_2_captura.md` | Este relatório |

**Modificados**

| Arquivo | Mudança |
| --- | --- |
| `services/auth-api/auth_service/horario_captura.py` | Fonte `navegador_declarado`; validação RFC 3339, fuso e plausibilidade; combinação EXIF × declarado |
| `services/auth-api/auth_service/fotografias.py` | Campos públicos novos; nome do cabeçalho |
| `services/auth-api/auth_service/servico_fotografias.py` | Validação do horário declarado; repetição idempotente recusa horário diferente |
| `services/auth-api/auth_service/rotas_fotografias.py` | Cabeçalho opcional `X-Horario-Captura-Declarado` (documentado no OpenAPI) |
| `services/auth-api/auth_service/repositorio_fotografias.py` | Colunas novas no `INSERT` |
| `services/auth-api/auth_service/consulta_painel.py` | Colunas novas na galeria/histórico |
| `infra/validation/test_integracao_fotografias.py` | `test_10`: captura com PostgreSQL e SeaweedFS reais, migração `008`, restrições |
| `services/interface-web/nginx/interface-web.conf` | `camera=(self)` no servidor e no documento HTML |
| `services/interface-web/src/componentes/EnvioFotografias.tsx` | Botão “Selecionar arquivos” abre o seletor; validação por bytes; envio compartilhado |
| `services/interface-web/src/paginas/Fotografias.tsx` | Ações “Capturar foto” e “Selecionar arquivos”; horário declarado no cartão; indicação da atualização |
| `services/interface-web/src/paginas/DetalheFotografia.tsx` | Metadados do horário declarado; aviso de não correlação |
| `services/interface-web/src/api/consultas.ts` | Polling da galeria (15 s, aba visível) e ao voltar à aba; armazenamento `reservado` acompanhado no detalhe |
| `services/interface-web/src/util/datas.ts`, `src/util/rotulos.ts` | Formatação no fuso declarado; rótulos e códigos de erro novos |
| `services/interface-web/openapi.json`, `src/api/esquema.d.ts` | Regenerados a partir da API |
| `services/interface-web/playwright.config.ts`, `e2e/interface.spec.ts` | Câmera simulada do Chromium; cenário celular → notebook; captura processada pelo worker |
| `docs/fotografias.md`, `docs/interface_web.md` | Contrato, horários, segurança, testes e limitações |

## 3. Funcionalidades implementadas

- **Capturar foto** (administrador), na página de fotografias:
  - permissão pedida só após o clique; estado “Aguardando permissão…”;
  - vídeo ao vivo (`playsInline`, `muted`), câmera traseira preferida (`facingMode: {ideal: "environment"}`,
    até 1920 × 1080), alternância de câmera quando há mais de uma, espelhamento só na frontal;
  - recusa de restrição (`OverconstrainedError`) cai para `video: true`;
  - **Fotografar** → pré-visualização → **Enviar fotografia**, **Fotografar novamente** ou **Cancelar**;
  - trilhas encerradas ao capturar, cancelar, fechar, trocar de página (desmontagem), ocultar a aba
    e quando a permissão chega depois de cancelado;
  - mensagens próprias para sem suporte, HTTP inseguro, permissão negada, câmera ausente, câmera
    ocupada e falha;
  - alternativa nativa `<input type="file" accept="image/jpeg,image/png" capture="environment">`
    (aplicativo de câmera do aparelho), enviada como arquivo comum, sem horário declarado;
  - quadro codificado em JPEG (`canvas.toBlob`, qualidade 0,92 reduzida só se passar de 8 MiB) e
    enviado como `Blob` no multipart existente — sem Base64 e sem armazenamento no navegador;
  - progresso real (`XMLHttpRequest.upload`), cancelamento do envio, nova tentativa com a mesma
    `Idempotency-Key` e o mesmo horário; recusas definitivas não oferecem reenvio.
- **Selecionar arquivos**: abre o seletor do sistema (galeria do celular), vários arquivos, bytes
  originais enviados sem conversão; validação local por assinatura (JPEG/PNG), coerência com tipo e
  extensão, arquivo vazio, 8 MiB; HEIC/HEIF recusado com instrução (“Mais Compatível” no iPhone).
  Nenhuma conversão é feita.
- **Horário de captura** com fonte própria `navegador_declarado` (seção 5).
- **Galeria entre aparelhos**: atualização a cada 15 s só com a aba visível, nova consulta ao voltar à
  aba e ao reconectar; filtros, ordenação e páginas carregadas são preservados; reflete foto nova,
  armazenamento, estado da análise e quantidade de detecções.

## 4. Alterações no contrato da API

Somente aditivas, na mesma rota (nenhuma API nova de fotografias, nenhum armazenamento paralelo):

- `POST /api/fotografias` aceita o cabeçalho opcional `X-Horario-Captura-Declarado` (RFC 3339 com
  fuso). Sem ele, o comportamento é idêntico ao anterior. O parser multipart não mudou.
- `FotografiaPublica` (`POST`, `GET /api/fotografias/{id}`) e `ItemFotografia` (`GET /api/fotografias`,
  histórico integrado) ganham `captura_declarada_utc` e `offset_captura_declarada` (opcionais,
  `null` por padrão) e o valor `navegador_declarado` em `fonte_horario`.
- Erros 422 novos: `horario_declarado_invalido`, `horario_declarado_implausivel`,
  `horario_captura_contraditorio`. 409 `idempotencia_conflitante` passa a cobrir também a
  repetição com outra informação de horário.
- Autenticação JWT, autorização (`cliente` só consulta; envio só `administrador`), UUID do servidor,
  SHA-256, `Idempotency-Key`, SeaweedFS protegido, enfileiramento transacional e worker: sem mudança.

## 5. Alterações no modelo de horários

| `fonte_horario` | Origem | Campos preenchidos |
| --- | --- | --- |
| `exif_com_fuso` | EXIF com `OffsetTimeOriginal` | `capturada_em_local`, `offset_captura`, `capturada_em_utc` |
| `exif_sem_fuso` | EXIF sem fuso | `capturada_em_local` |
| `navegador_declarado` | Câmera da interface, relógio do aparelho no instante do quadro | `captura_declarada_utc`, `offset_captura_declarada` |
| `ausente` | Sem horário no arquivo e sem declaração | — |
| `invalido` | EXIF malformado | — |
| (todas) | Recebimento pelo servidor | `enviada_em` |

Decisões:

- O horário declarado fica em **colunas separadas**. `capturada_em_*` continua significando
  exclusivamente horário lido do arquivo, então correlação com sensores, ordenação por captura,
  `fotografias_no_periodo` e o índice da `007` não passam a tratar o relógio do aparelho como EXIF
  verificado. No histórico integrado essas fotos aparecem entre as “sem horário confiável”. A
  política de confiança fica explicitamente para a Etapa 3.
- O instante é lido com `new Date()` imediatamente antes de `drawImage`, e não no envio; o teste
  confirma que um envio 10 minutos depois mantém o instante do quadro.
- Validação no servidor (dado não confiável): RFC 3339 estrito com fuso obrigatório; fuso entre
  `-12:00` e `+14:00`, minutos 00/15/30/45; `-00:00` recusado; até 5 min no futuro e até 24 h antes
  do recebimento; o arquivo não pode ter horário EXIF (um quadro de canvas não tem).
- Galeria: nunca recebe horário declarado; `File.lastModified`, seleção e envio não são captura.
- Idempotência: a repetição com a mesma chave devolve o registro original; horário diferente (ou
  cabeçalho presente/ausente em relação ao primeiro envio) → 409, sem alterar nada. A
  plausibilidade é verificada só na criação, então a retomada de um envio antigo continua possível.

## 6. Migrações

`008_horario_captura_navegador.sql` (aditiva, transacional, aplicada pelo executor existente):

- `ADD COLUMN captura_declarada_utc timestamptz`, `ADD COLUMN offset_captura_declarada text`;
- remove a restrição de domínio anônima de `fonte_horario` (localizada pela coluna, exigindo
  exatamente uma) e cria `fotografia_fonte_horario_valida` com o novo valor;
- cria `fotografia_captura_declarada_consistente` (fonte ⇔ instante; instante ⇔ offset; formato
  do offset). A restrição `CASE` da `003` continua valendo e obriga `capturada_em_*` nulos;
- `CREATE OR REPLACE` do gatilho `proteger_fotografia` incluindo as colunas novas;
- nenhuma linha é alterada; `metadata_app` continua sem `UPDATE` nelas; o worker não as lê.

Migrações antigas não foram modificadas. Aplicação no ambiente local: ver seção 8.

## 7. Testes automatizados e resultados

| Suíte | Resultado |
| --- | --- |
| Backend `auth-api` (`unittest`, imagem de validação) | **135 aprovados** (118 anteriores + 17 novos) |
| Integração de fotografias (PostgreSQL e SeaweedFS reais, banco de prova) | **10 aprovados**, incluindo `test_10` (migração `008`, restrições, privilégios, imutabilidade, bytes idênticos) |
| Frontend Vitest | **34 aprovados** (16 anteriores + 18 novos); `tsc -b --noEmit` sem erros |
| E2E Playwright (`scripts/validar_interface.py`) | **14 aprovados** (fase 1: 6; fase 2: 8); worker real processou 3 fotografias (`yolov8s-coco-tesseract-v3-ocr-det`); migrações 002–008 aplicadas no banco de prova |

Cobertura pedida → testes:

- Frontend 1–11: `testes/captura.test.tsx` (disponibilidade, HTTP inseguro, permissão pendente/
  concedida/negada, câmera ocupada/ausente, fallback de restrição, captura e pré-visualização,
  horário do quadro, encerramento das trilhas em 5 situações, seleção com validação por bytes/HEIC/
  vazio/8 MiB, progresso, reenvio idempotente com a mesma chave e o mesmo horário, polling e
  retorno à aba, atributos de vídeo para iOS). A responsividade é verificada no E2E (Pixel 7).
- Backend 1–10: `tests/test_captura_navegador.py` + `infra/validation/test_integracao_fotografias.py::test_10`.
- Ponta a ponta: captura → pré-visualização → envio → armazenamento → listagem em outro contexto →
  worker real → análise concluída, com a câmera simulada do Chromium.

## 8. Testes físicos executados

Nenhum teste com dispositivo físico foi executado nesta sessão: não havia celular nem operação
manual do navegador disponível para quem implementou. O que foi verificado no ambiente real:

- Migrações `007` e `008` aplicadas no banco local `agricultura` pelo executor oficial
  (`migracao-usuarios`); 002–006 conferidas sem alteração; as 44 fotografias existentes mantêm
  suas fontes (`ausente` 42, `exif_com_fuso` 2).
- `auth-api` e `interface-web` reconstruídos e recriados (somente esses dois serviços), ambos `healthy`.
- Pela URL HTTPS privada do Tailscale (`tailscale serve`, tailnet only, sem funnel): documento com
  `Permissions-Policy: camera=(self), …` e CSP inalterada; `/api/fotografias` na mesma origem
  respondendo 401 sem token, inclusive para `POST` com o cabeçalho de horário.
- Captura automatizada com a câmera simulada do Chromium num celular emulado (Pixel 7) e galeria
  em outro contexto de navegador (E2E da seção 7).

## 9. Testes que ainda dependem de dispositivos

**Pendente de validação física:** cenário distribuído com celular real pela URL HTTPS do Tailscale
(Android Chrome e iOS Safari), webcam física do notebook e captura com câmera traseira real.

Roteiro:

1. No notebook A (anfitrião), com Docker e Tailscale ativos, confira `tailscale serve status`: a raiz
   `/` deve apontar para a interface (`127.0.0.1:8080`) e a URL ser `https://<anfitriao>.<tailnet>.ts.net`
   (tailnet only). Não use `tailscale funnel`.
2. No notebook A, abra a URL HTTPS, entre como **cliente** ou **administrador** e deixe
   **Fotografias** aberta.
3. No celular com o Tailscale conectado à mesma tailnet, abra a mesma URL HTTPS (não use IP/HTTP:
   a câmera exige contexto seguro) e entre como **administrador**.
4. Toque em **Capturar foto** e permita a câmera. Confirme que a câmera traseira foi escolhida.
5. **Fotografar** → confira a pré-visualização → **Enviar fotografia**. Deve aparecer “Fotografia enviada”.
6. Sem recarregar o notebook, a foto deve surgir na galeria em até ~15 s, com “Aguardando processamento”
   e a captura marcada “· navegador”.
7. Aguarde o worker: o cartão passa a “Concluída” com a quantidade de detecções; no detalhe, veja as
   caixas YOLO e o OCR.
8. No detalhe, “Fonte do horário” = “Declarado pelo navegador” e “Captura (declarada pelo navegador)”
   igual ao horário do celular no momento da foto (não o do envio); “Envio (servidor)” separado.
9. Repita com **Selecionar arquivos** escolhendo uma foto da galeria do celular: fonte deve ser EXIF
   (ou “Sem horário de captura”), nunca “Declarado pelo navegador”. No iPhone, uma foto HEIC é
   transcodificada pelo Safari para JPEG ao escolher pelo seletor (`accept` só JPEG/PNG); se chegar
   como HEIC, a interface recusa com instrução.
10. Negue a permissão uma vez para conferir a mensagem e o botão “Abrir câmera do aparelho”.
11. Feche o diálogo e confirme que o indicador de câmera do aparelho apaga.

## 10. Limitações conhecidas

- O horário declarado depende do relógio e do fuso do aparelho; o servidor só recusa valores fora
  de −24 h/+5 min do recebimento. Ele não tem a garantia de proveniência de um EXIF.
- O quadro do canvas é um JPEG novo, sem EXIF (inclusive sem orientação), na resolução que o
  navegador entrega ao `getUserMedia` (pedido ideal 1920 × 1080). Para resolução máxima e EXIF do
  sensor, use o aplicativo de câmera e **Selecionar arquivos** (ou “Abrir câmera do aparelho”).
- iOS Safari: o vídeo exige `playsInline`/`muted` (atendido); a permissão pode ser pedida de novo a
  cada abertura da câmera, conforme a política do Safari.
- HEIC/HEIF não é aceito pela API (contrato atual). Quando o Safari transcodifica para JPEG ao
  selecionar, o arquivo enviado é o JPEG entregue pelo navegador, não o HEIC original do aparelho.
- O polling refaz todas as páginas já carregadas da galeria a cada 15 s com a aba visível; com muitas
  páginas abertas o custo cresce linearmente. Sem WebSockets, por decisão desta etapa.
- Correlação de fotos `navegador_declarado` com sensores: não feita (Etapa 3).
- Banco local: a `007` (índices) estava pendente e foi aplicada junto com a `008` (seção 8).

## 11. Procedimento para executar e validar

**Atualizar a cópia local com a `main` sem perder alterações** (não executado automaticamente):

```powershell
git status                                   # confira o que é local
git stash push --include-untracked -m "etapa-2-local"
git merge --ff-only origin/main              # interface avança para 8456256 (sem merge commit)
git stash pop                                # reaplica; resolva conflitos se aparecerem
```

Conflitos prováveis só em arquivos gerados: se `openapi.json`/`esquema.d.ts` conflitarem, aceite
qualquer lado e gere de novo a partir da API (abaixo). Em `test_interface_web.py` e `consultas.ts`
as alterações estão em trechos diferentes.

**Testes**

```powershell
# Backend (imagem de validação tem as dependências de teste)
docker run --rm --network none -v "${PWD}/services/auth-api:/w:ro" -v "${PWD}/infra/postgres/migracoes:/migracoes:ro" `
  -w /w -e PYTHONPATH=/w --entrypoint python sistemasdistribuidos-iot-infra-validation:latest -B -m unittest discover -s tests -t tests
# Integração real (banco e prefixo de prova; nada é apagado)
docker compose --profile tools run --rm --no-deps validacao-fotografias
# Frontend
cd services/interface-web; npm test; npx tsc -b --noEmit; cd ../..
# Ponta a ponta com câmera simulada e worker real
python -B scripts/validar_interface.py
```

**Implantar no ambiente local**

```powershell
docker compose --profile tools run --rm migracao-usuarios       # aplica 007 e 008; idempotente
docker compose --profile infra-v2 up -d --build --no-deps auth-api interface-web
```

A migração precisa vir antes da nova API (a API nova grava as colunas novas); a API antiga funciona
com o esquema novo. Neste ambiente os dois comandos acima já foram executados (seção 8).

Para regenerar o contrato do frontend após mudanças na API (PowerShell, na raiz):

```powershell
docker run --rm --network none -v "${PWD}/services/auth-api:/w:ro" -w /w -e PYTHONPATH=/w --entrypoint python `
  sistemasdistribuidos-iot-infra-validation:latest -B -c "import json,sys; from auth_service.main import app; sys.stdout.reconfigure(encoding='utf-8'); print(json.dumps(app.openapi(), ensure_ascii=False, indent=1))" `
  | Out-File -Encoding utf8NoBOM services/interface-web/openapi.json   # PowerShell 7; no 5.1, gere pelo Git Bash
cd services/interface-web; npm run tipos-api
```

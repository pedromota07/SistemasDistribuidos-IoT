# Interface web de monitoramento agrícola

Aplicação web para login, visão geral, sensores, fotografias e análises YOLO/Tesseract, histórico
integrado, administração de contas e estado operacional. Ela usa apenas a API (`auth-api`); o
navegador nunca acessa PostgreSQL, SeaweedFS, InfluxDB nem Docker.

## Acesso dos colaboradores

Conecte o Tailscale, abra a URL HTTPS do site enviada pelo anfitrião e entre com sua conta da API.
Todos usam a mesma instalação. O perfil da conta define as ações disponíveis. Para consultar o painel,
os colaboradores só precisam do navegador e do acesso à rede privada do anfitrião.

## Como subir no anfitrião

```powershell
docker compose --profile infra-v2 up -d --build --wait auth-api interface-web
```

Abra http://127.0.0.1:8080. A porta pode ser trocada com `PORTA_INTERFACE_WEB`. A primeira conta
de administrador continua sendo criada com `python -B scripts/criar_administrador.py`.

A API precisa estar na versão desta branch, porque a interface usa as rotas novas da seção
[Rotas](#rotas-usadas). O índice de listagem (migração `007`, só índices) é aplicado com
`docker compose --profile tools run --rm --build --no-deps migracao-usuarios`. As rotas funcionam
sem ele; o índice só evita varredura completa quando houver muitas fotos.

Desenvolvimento, com recarga automática e proxy para a API:

```powershell
cd services/interface-web
npm ci
$env:ALVO_API = "http://127.0.0.1:8000"   # ou 8001, se houver override local
npm run dev                                # http://127.0.0.1:5173
```

Para desenvolver em outro computador com os dados da equipe, conecte o Tailscale e defina
`ALVO_API` como a URL HTTPS privada do anfitrião, sem `/docs`, antes de iniciar o Vite.
O proxy encaminha as chamadas de login e de dados para esse endereço com verificação TLS.
As operações de cadastro e envio de fotos feitas assim gravam na base compartilhada.

### Publicar o site na rede privada

No PowerShell do anfitrião, descubra as portas de loopback da API e da interface pelo Compose.
Os comandos abaixo mantêm os links anteriores do Swagger, do esquema e do OAuth na mesma origem.

```powershell
$portaApi = (docker compose port auth-api 8000).Split(':')[-1]
$portaSite = (docker compose port interface-web 8080).Split(':')[-1]
$tailscale = (Get-Command tailscale.exe -ErrorAction SilentlyContinue).Source
if (-not $tailscale) { $tailscale = "$env:ProgramFiles\Tailscale\tailscale.exe" }
foreach ($rota in @('/docs', '/redoc', '/openapi.json', '/oauth/token')) {
    & $tailscale serve --bg --https=443 "--set-path=$rota" "http://127.0.0.1:$portaApi$rota"
    if ($LASTEXITCODE -ne 0) { throw "Falha ao configurar $rota" }
}
& $tailscale serve --bg --https=443 "http://127.0.0.1:$portaSite"
& $tailscale serve status
```

Envie a URL marcada como `tailnet only`. A raiz abre o site, `/health` verifica a API e
`/docs` abre o Swagger. O anfitrião precisa manter a máquina, o Docker e o Tailscale ligados.

## Arquitetura

| Parte | Escolha |
| --- | --- |
| Base | React 18, TypeScript estrito, Vite 5 |
| Estilo | Tailwind CSS (tons de ardósia, um destaque azul-petróleo), Radix Dialog, ícones Lucide só com função |
| Dados | TanStack Query (cache, polling limitado, paginação por cursor) |
| Formulários | React Hook Form + Zod, com as mesmas regras da API |
| Gráficos | Apache ECharts, carregado sob demanda só nas telas de sensores e histórico |
| Tipos da API | Gerados do OpenAPI (`npm run tipos-api` → `src/api/esquema.d.ts`); só as 3 rotas sem `response_model` têm tipos escritos à mão em `src/api/tipos.ts` |
| Entrega | Build estático em `nginxinc/nginx-unprivileged`, porta 8080, sistema de arquivos somente leitura |

O Nginx serve o build e encaminha `/api/`, `/autenticacao/`, `/usuarios` e `/health` para a API na
mesma origem, então não há CORS. `/docs`, `/redoc` e `/openapi.json` devolvem 404 pela interface e
continuam disponíveis pela porta direta da API. No endereço privado, o Tailscale encaminha essas
rotas diretamente para a API. O Nginx envia CSP restritiva (`script-src 'self'`,
`connect-src 'self'`, `img-src 'self' blob: data:`), `X-Frame-Options: DENY`, `nosniff`,
`Referrer-Policy: no-referrer` e `Permissions-Policy: camera=(self), microphone=(), geolocation=()`
(câmera liberada só para a própria origem, inclusive no documento HTML, para a captura de fotos).
`getUserMedia` exige contexto seguro: funciona pela URL HTTPS do Tailscale e por `127.0.0.1`/`localhost`,
nunca por HTTP em outro endereço. O corpo de envio é limitado a 9 MiB, para comportar um arquivo de
8 MiB mais o multipart.

### Sessão

O token de acesso fica **só em memória**, nunca em `localStorage`, `sessionStorage` ou cookie. A API
emite tokens de 15 minutos sem renovação; por isso, recarregar a página ou chegar ao fim dos 15 minutos
exige novo login. O topo mostra os minutos restantes. Qualquer `401` encerra a sessão e a tela de login
informa "Sessão expirada". Depois do login, o usuário volta à rota em que estava. Sessão persistente
exigiria cookie HttpOnly + proteção CSRF na API, o que fica para uma etapa própria.

## Telas

| Tela | Perfil | Conteúdo | Rotas |
| --- | --- | --- | --- |
| Login | todos | Validação local igual à da API, mensagens de 401/429 | `POST /autenticacao/entrar`, `GET /usuarios/eu` |
| Visão geral | todos | Contagens reais por estado, fonte do horário, origem dos sensores, últimas tarefas | `GET /api/painel/resumo` |
| Sensores | todos | Período em horário local (enviado em RFC 3339 com fuso), um gráfico por campo, tabela paginada, CSV, origem, unidades confirmadas ou não, atualização manual ou a cada 1 ou 5 min | `GET /api/sensores/leituras` |
| Fotografias | todos | Galeria com cursor, filtros de estado e período, ordenação por envio ou captura; miniaturas baixadas só quando entram na tela; atualização automática a cada 15 s com a aba visível e ao voltar à aba (fotos enviadas por outro aparelho, armazenamento e análise) | `GET /api/fotografias`, `.../arquivo` |
| Capturar foto | administrador | Câmera do notebook ou do celular (`getUserMedia`, traseira preferida), pré-visualização, Fotografar novamente / Enviar fotografia / Cancelar, progresso, nova tentativa com a mesma chave; alternativa nativa `input capture` quando a câmera pela página não está disponível | `POST /api/fotografias` (+ `X-Horario-Captura-Declarado`) |
| Selecionar arquivos | administrador | Abre o seletor do sistema (galeria do celular); vários arquivos; validação local pelos bytes (JPEG/PNG, até 8 MiB, HEIC/HEIF recusado com instrução), progresso real, `Idempotency-Key` por arquivo, envio sequencial | `POST /api/fotografias` |
| Detalhe | todos | Imagem com caixas YOLO, escore, OCR por região e da imagem, motivo de OCR não executado, tarefa, tentativas e erro, troca de versão do pipeline, metadados de captura e envio, download do original | `GET /api/fotografias/{id}`, `.../analise`, `.../arquivo` |
| Histórico integrado | todos | Gráficos com marcas nos horários de captura, tabela foto × leitura com a diferença de tempo, fotos sem horário confiável à parte | `GET /api/historico-integrado` |
| Usuários | administrador | Lista com filtros, criação, ativação/desativação e troca de papel com confirmação; a própria conta não pode ser alterada | `GET/POST /usuarios`, `PATCH /usuarios/{id}` |
| Estado operacional | administrador | Estado de cada componente com horário da verificação; falhas recentes de análise | `GET /api/sistema/estado`, `GET /api/painel/resumo` |

Estados sempre aparecem com texto e ícone, nunca só com cor. Sem dados, a tela diz o motivo real:
"Sem dados no período", "Origem dos sensores não configurada", "Aguardando processamento",
"Não analisada" etc. Em erro, a tela mostra o código HTTP, o `codigo` da API e o
identificador da requisição, para rastreio nos logs.

### Horários

- Todos os instantes vêm da API em UTC e são exibidos no fuso do navegador, com o deslocamento ao lado (`20/11/2026 09:00:00 (UTC-03:00)`).
- A captura vem do EXIF: com fuso, aparece convertida e também como horário civil original; sem fuso, aparece como horário civil com o aviso "fuso não informado", sem conversão.
- Fotos tiradas pela câmera da interface mostram a captura "declarada pelo navegador" (relógio do aparelho no instante do quadro, no fuso do aparelho), com a fonte "Declarado pelo navegador". Não são correlacionadas automaticamente com sensores.
- Envio (`enviada_em`, servidor) e processamento (`concluido_em` da tarefa) aparecem separados da captura.

### Caixas YOLO e orientação EXIF

O worker grava caixas, `largura` e `altura` nos **pixels armazenados**, sem aplicar a rotação EXIF.
A interface lê a tag Orientation dos próprios bytes baixados (`src/util/orientacao.ts`), desenha a
imagem crua num canvas (`createImageBitmap(..., {imageOrientation: "none"})`) aplicando a
transformação da orientação, e aplica a mesma transformação às caixas, desenhadas em SVG com o
mesmo `viewBox`. Assim as caixas acompanham qualquer tamanho de tela e orientação de 1 a 8. Se o
navegador já tiver aplicado a rotação (dimensões trocadas), a transformação não é aplicada de novo.

### Acompanhamento da análise

Depois do envio, o detalhe consulta a análise a cada 4 s até `concluido` ou `erro`, por no máximo
10 minutos, e então para e oferece "Consultar novamente". Sem tarefa na versão consultada, não há
polling: a consulta não dispara processamento.

## Rotas usadas

As rotas novas desta etapa são todas de leitura. Nenhuma altera schema, além da migração `007`, que só cria índices.

| Rota | Regras |
| --- | --- |
| `GET /api/fotografias` | `limite` 1 a 100 (padrão 24); `cursor` opaco; `ordenar=enviada_em\|capturada_em_utc` (decrescente, desempate por `foto_id`); filtros `estado_armazenamento`, `estado_analise` (da análise principal), `inicio`/`fim` RFC 3339 com fuso. Uma consulta por página, sem N+1. Devolve `quantidade_deteccoes`, `texto_ocr_encontrado` e `versoes_disponiveis` (versões com resultado). Nunca devolve chave S3, bucket, hash ou chave de idempotência. |
| `GET /usuarios` | Só administrador; paginação por (`criado_em`, `identificador`); filtros `papel`, `ativo`. |
| `GET /api/fotografias/{id}/analise` | Campo novo `versoes_disponiveis` (versões com tarefa, mais recente primeiro). |
| `GET /api/painel/resumo` | Contagens por estado de armazenamento, por estado da análise principal e por fonte de horário; 10 tarefas atualizadas mais recentemente; só informa se a origem de sensores está configurada, sem consultá-la. |
| `GET /api/historico-integrado` | Mesma janela de `/api/sensores/leituras`; `tolerancia_segundos` de 0 a 3600 (padrão 600). As leituras são buscadas com a tolerância de margem nas bordas. Fotos com `capturada_em_utc` no período (até 200) e fotos sem horário confiável enviadas no período (até 200, não correlacionadas). Falha da origem não derruba a resposta: `sensores.estado` = `nao_configurado` ou `indisponivel`, com `codigo`. |
| `GET /api/sistema/estado` | Só administrador. `api`; `banco_metadados` (`SELECT 1`); `armazenamento_fotografias` (`HEAD` do último objeto com a credencial de leitura); `origem_sensores` (consulta de 1 minuto, ou `nao_configurado`); `worker_analise` sempre `desconhecido`, com a última conclusão e a fila apenas como observação. Resultado reaproveitado por 15 s. Sem hosts, DSNs, nomes de bucket ou mensagens de exceção. |

**Regra de correlação (histórico):** para cada foto com `capturada_em_utc` e cada campo, vale a
leitura com o menor |Δt| desde que |Δt| ≤ tolerância; em empate, a leitura anterior à captura. Valores
nulos são ignorados e nada é interpolado. Fotos `exif_sem_fuso`, `ausente` ou `invalido` nunca são
correlacionadas, porque o horário de envio não é horário de captura. Fotos `navegador_declarado`
(câmera da interface) seguem `CORRELACIONAR_HORARIO_NAVEGADOR` (padrão `1`) e são marcadas como
`declarado_navegador` em `confiabilidade_horario`. A resposta inclui `sincronizacao` (estado da
associação persistida por foto, na versão de política vigente) e `politica_horario.persistencia`.

## Fonte de sensores

| Variável | Valores |
| --- | --- |
| `ORIGEM_INFLUX_LEITURA` | `remota` (padrão; InfluxDB do professor, HTTPS obrigatório) ou `simulada` (InfluxDB local do Compose; HTTP permitido só para o host `influxdb`) |
| `ESQUEMA_INFLUX_LEITURA` | `campo_por_variavel` (padrão; campos `temperature`, `humidity`, `pressure`, `rssi`) ou `leitura_sensor` (esquema do ingestor local: campo `valor` e tag `tipo` `temperatura`/`umidade`/`pressao`/`rssi`, convertidos no Flux para os mesmos campos) |

Para ver os dados do simulador local, todos estes passos são do operador e nenhum foi executado nesta etapa:

1. Ligue o simulador: `docker compose up -d sensor-simulator`.
2. Crie no InfluxDB local um token **somente leitura** do bucket `sensores`. Não use o token administrativo.
3. No `.env`, defina:
   - `URL_INFLUX_LEITURA=http://influxdb:8086`
   - `ORGANIZACAO_INFLUX_LEITURA`
   - `BUCKET_INFLUX_LEITURA=sensores`
   - `MEDICAO_INFLUX_LEITURA=leitura_sensor`
   - `TOKEN_INFLUX_LEITURA`
   - `ORIGEM_INFLUX_LEITURA=simulada`
   - `ESQUEMA_INFLUX_LEITURA=leitura_sensor`
4. Recrie a API.

A interface rotula essa origem como "Simulada (InfluxDB local)".

## Testes

| Comando | O que cobre |
| --- | --- |
| `npm test` (em `services/interface-web`) | 34 testes Vitest + Testing Library: orientação EXIF e transformação de caixas (1, 3, 6, 8), datas e fuso, cliente HTTP (token em memória, 401 encerra a sessão, erros estruturados), CSV e séries sem nulos, validação de envio, login, guarda por papel, 401 durante o uso, estados "origem não configurada", galeria vazia e histórico sem origem; e, em `testes/captura.test.tsx` (câmera, canvas e XHR simulados): câmera indisponível, HTTP inseguro, permissão pendente/concedida/negada, câmera ocupada/ausente, fallback sem câmera traseira, captura e pré-visualização, horário do quadro (não do envio), encerramento de trilhas (captura, cancelar, desmontar, aba oculta, permissão tardia), progresso, reenvio com a mesma chave e o mesmo horário, recusa definitiva, `input capture`, seleção com validação por bytes/HEIC/8 MiB, atualização periódica e ao voltar à aba |
| `npx tsc -p tsconfig.json --noEmit` | Tipos estritos |
| Suíte `auth-api` (`python -B -m unittest discover -s tests -t tests`) | 135 testes (17 em `test_captura_navegador.py`: formato/fuso/plausibilidade do horário declarado, EXIF nunca substituído, contradição EXIF × declarado, idempotência, permissões, persistência), e incluindo `test_interface_web.py`: listagem e cursor, filtros e validação, usuários paginados só para administrador, resumo, estado (worker desconhecido, sem segredos), histórico com e sem origem, falha da origem, correlação (mais próxima, empate anterior, tolerância, nulos), fonte simulada (HTTP só para `influxdb`, mapeamento de tipos) |
| `python -B scripts/validar_interface.py` | Ponta a ponta com Playwright (Chromium) em ambiente de prova: banco `teste_interface_<hex>`, prefixo `testes/<hex>/`, API e Nginx temporários em `127.0.0.1:8090` e worker real entre as fases. Os contêineres temporários são removidos ao final; banco e objetos de prova permanecem, como nas demais validações |

Com `--sensores-reais`, a API de prova consulta o InfluxDB existente em modo somente leitura; são verificadas as três grandezas, unidades e correspondência temporal com a captura. O sincronizador escreve os metadados de prova em um InfluxDB efêmero, sem modificar as leituras existentes. A câmera Chromium é simulada; a apresentação exige validação adicional com câmera física no notebook anfitrião.

O teste ponta a ponta cobre:

- **Segurança e autorização:**
  - cabeçalhos de segurança;
  - `/docs` com 404;
  - 401 sem token;
  - 403 do backend para envio de cliente;
  - arquivo inacessível sem token.
- **Administrador:**
  - login inválido;
  - cadastro de conta com validação;
  - envio de 2 JPEG com progresso, mais 1 GIF recusado no cliente;
  - captura pela câmera simulada do Chromium num celular emulado (Pixel 7), com pré-visualização, envio e metadados "Declarado pelo navegador"; a foto aparece na galeria aberta em outro contexto (notebook) sem recarregar; o worker real processa a captura.
- **Cliente:** sem envio e sem administração.
- **Sessão:** recarga de rota interna exige novo login e volta ao destino.
- **Análise e imagem:**
  - análise concluída pelo worker real;
  - caixas dentro da imagem;
  - foto com Orientation 6 com `viewBox` igual ao canvas girado;
  - horário de captura com fuso.
- **Telas de consulta:**
  - histórico com a foto e sensores não configurados ou leituras do InfluxDB, conforme o modo;
  - galeria por captura;
  - estado operacional sanitizado.
- **Gráfico:** renderizado com uma resposta no formato do contrato. É a única rota interceptada, e só nesse teste.
- **Layout:** móvel (390 px) sem rolagem horizontal.

## Limitações conhecidas

- **Limite de login compartilhado:** atrás do Nginx, a API vê todas as tentativas de login vindas do mesmo IP, porque roda com `--no-proxy-headers`. O limite de 10 tentativas por minuto passa a ser compartilhado por todos os usuários da interface. Para separar por cliente, seria preciso habilitar `--proxy-headers --forwarded-allow-ips=<ip do nginx>`, mudança da API não feita aqui.
- **Miniaturas:** a galeria baixa o original (até 8 MiB) de cada miniatura visível. Com muitas fotos, vale criar uma rota de miniatura gerada pela API.
- **Câmera:** fotos da câmera gravadas direto no SeaweedFS não aparecem, porque não viram linha em `app.fotografias`.
- **Câmera pelo navegador:** o horário declarado vem do relógio do aparelho (sem a garantia de um EXIF); a foto do canvas é um JPEG novo, sem EXIF, na resolução entregue pelo `getUserMedia` (até 1920 × 1080 pedido). Para resolução máxima e EXIF, use o aplicativo de câmera e "Selecionar arquivos". Ver [relatório da Etapa 2](relatorio_etapa_2_captura.md).
- **Worker:** não há sinal de vida dele no banco, então o estado operacional nunca o declara saudável.
- **Origem remota:** a do professor continua pendente de credenciais.

## Monitoramento ambiental

A visão geral consulta leituras brutas dos últimos 15 minutos e atualiza a cada cinco segundos enquanto a aba estiver ativa, quando a origem estiver configurada. Os valores exibem o horário da medição, sem preencher lacunas. O alerta visual indica a última leitura de temperatura superior a 50 °C, apenas com unidade Celsius confirmada e dados brutos. Não é notificação em segundo plano nem alarme de segurança; médias não disparam alertas. A tela de sensores começa com atualização a cada cinco segundos e permite modo manual. A pressão em Pa é apresentada em hPa nos indicadores e gráficos; os dados originais e CSV permanecem inalterados. O histórico integrado usa miniaturas autenticadas e marcas de horário, sem duplicar os arquivos.

### Fonte de sensores da equipe

Quando a API consulta por HTTPS o simulador no notebook responsável pelo InfluxDB, a origem continua sendo **simulada** (mesmo com transporte remoto). Após confirmar as tags de unidade `C`, `%` e `Pa` no bucket `sensores`, configure no ambiente da API e do sincronizador:

```dotenv
ORIGEM_INFLUX_LEITURA=simulada
ESQUEMA_INFLUX_LEITURA=leitura_sensor
CAMPOS_INFLUX_LEITURA=temperature,humidity,pressure
UNIDADES_INFLUX_CONFIRMADAS=true
```

Preserve URL HTTPS, organização, bucket, medição, token de leitura e demais credenciais já configurados. Não aplique esta configuração a uma fonte real sem validar seu esquema e unidades. O cartão RSSI não é exibido quando o campo não tem dados. A ausência de horário de captura é apresentada como uma única mensagem, não como uma tabela de valores vazios. Os detalhes de proveniência, versão e sincronização continuam acessíveis. O upload de arquivo sem EXIF e sem declaração original não permite associação temporal; a captura pela interface registra o horário automaticamente. Não usar horário de envio como captura.

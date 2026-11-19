# Etapa 4 — Consulta temporal de sensores com InfluxDB somente leitura

> Relatório de execução. O contrato vigente da rota, a configuração e as instruções de uso estão em [consulta de sensores](consulta_sensores.md). Este documento registra o que foi verificado, executado e alterado nesta sessão.

Data: 19/11/2026 (America/Sao_Paulo). Repositório: <https://github.com/pedromota07/SistemasDistribuidos-IoT.git>.

## 1. Escopo, evidências e preservação

O objetivo desta etapa foi oferecer uma API autenticada de consulta temporal às medições do InfluxDB 2 do professor, com acesso **exclusivamente de leitura**, testes automatizados e documentação. A rota foi incorporada à API FastAPI existente (`services/auth-api`), sem criar contêiner novo.

**Origem do código.** Ao iniciar a sessão, os módulos `cliente_influxdb.py` e `consulta_sensores.py`, a rota em `main.py`, a dependência `exigir_consulta_sensores`, os testes `test_cliente_influxdb.py` e `test_consulta_sensores.py`, a fixture `tests/dados/leituras.csv` e as variáveis `*_INFLUX_LEITURA` no Compose e no `.env.example` **já existiam no working tree, sem commit**, produzidos em sessão anterior. Esse código foi lido integralmente, conferido contra os requisitos e executado. As contribuições novas desta sessão foram:

- Um teste de integração ponta a ponta em `infra/validation/test_integracao_usuarios.py`.
- O documento `docs/consulta_sensores.md` e este relatório.
- Atualizações em `docs/contratos.md`, `docs/arquitetura_alvo.md` e `README.md`, que não mencionavam a rota.

Níveis de evidência usados neste relatório:

- **Implementado:** comportamento identificado em arquivos e funções reais.
- **Verificado nesta sessão:** comando ou teste executado, com resultado observado.
- **Não verificado em execução:** depende de informações ou acessos indisponíveis, ou de operações excluídas do escopo.

**Preservação.** Nenhuma requisição foi enviada ao InfluxDB do professor, e nenhuma credencial real dele foi usada ou criada. Não houve `git reset`, `clean`, `checkout`, `pull`, `commit`, `merge` ou `push`, nem `docker compose down`, `-v` ou `--remove-orphans`. Os scripts E2E antigos não foram executados. As únicas operações com efeito em Docker foram:

| Operação | Efeito | Justificativa |
| --- | --- | --- |
| `docker compose --profile tools build infra-validation` e `build validacao-usuarios` | Imagens de teste reconstruídas com o código atual | Executar as suítes com as dependências fixadas |
| `docker compose --profile infra-v2 up -d --build --no-deps --wait auth-api` | Somente o contêiner `auth-api` reconstruído e recriado; volumes e demais serviços intocados | O contêiner em execução era de imagem anterior, sem a rota |
| `python -B scripts/validar_autenticacao.py` | Criou o banco de prova isolado `teste_usuarios_24234d64eff241e9bc61a8f047f7c1b4` (mantido) e a evidência `.local/validacao-autenticacao-50872c7e853c4ea0bbc2b5512b8542cf.json` (ignorada pelo Git) | Validador oficial da Etapa 3; confere que PostgreSQL e SeaweedFS ficaram inalterados |

## 2. Ambiente e estado do Git

Diretório de trabalho: `C:\Users\hugok\OneDrive\Documentos\Rural\SD\SistemasDistribuidos-IoT`.

| Verificação | Resultado observado | Consequência |
| --- | --- | --- |
| `git --version` | `2.54.0.windows.1` | Git disponível |
| `docker --version` | `29.5.3`, build `d1c06ef` | CLI disponível |
| `docker compose version` | `v5.1.4` | Plugin Compose disponível |
| Daemon Docker | Acessível; `auth-api`, `seaweedfs` e `metadata-db` em execução e `healthy` | Diferente da Etapa 1, a pilha `infra-v2` pôde ser exercitada |
| `python --version` (host) | `3.14.3`, sem `fastapi` nem `boto3` | Suítes da API e da câmera executadas em contêiner Python `3.11.18` |
| Branch | `feat/etapa-02-arquitetura-infra` | Trabalho das Etapas 2–4 acumulado sem commit |
| HEAD | `608ef263b02bc572cd0ea22ade2f1b5e3558b3e6` (16/11/2026) | Mesmo commit-base do diagnóstico da Etapa 1 |
| `.env` e `.secrets/` | Presentes; `git check-ignore` confirma exclusão de `.env`, `.secrets/` e `.local/` | Segredos locais fora do Git; conteúdo não exibido |

Estado do working tree antes e depois desta sessão: 14 arquivos versionados modificados e diversos arquivos novos não rastreados das Etapas 2–4. Arquivos alterados ou criados **nesta sessão**:

| Arquivo | Situação |
| --- | --- |
| `infra/validation/test_integracao_usuarios.py` | Alterado nesta sessão (arquivo da Etapa 3, ainda não rastreado pelo Git): novo teste ponta a ponta e imports correspondentes |
| `docs/consulta_sensores.md` | Novo |
| `docs/relatorio_consulta_sensores.md` | Novo (este relatório) |
| `docs/contratos.md` | Atualizado: seção da Etapa 4 passou de proposta a implementada |
| `docs/arquitetura_alvo.md` | Atualizado: fluxo da consulta, fronteiras e local dos dados |
| `README.md` | Atualizado: seção de estado atual, comandos e exemplos sem token real |

## 3. Estrutura relevante

```text
/
├── docker-compose.yml                 auth-api recebe as variáveis *_INFLUX_LEITURA (vazias por padrão)
├── .env.example                       nomes e placeholders; nenhuma credencial real
├── docs/
│   ├── consulta_sensores.md           contrato, configuração, testes e limitações (novo)
│   ├── relatorio_consulta_sensores.md este relatório (novo)
│   ├── contratos.md                   seção Etapa 4 atualizada
│   └── arquitetura_alvo.md            fluxo da consulta acrescentado
├── infra/validation/
│   └── test_integracao_usuarios.py    + teste login real → rota → fonte local
└── services/
    ├── auth-api/
    │   ├── auth_service/
    │   │   ├── consulta_sensores.py   96 linhas: datas, intervalo, modelos, resposta
    │   │   ├── cliente_influxdb.py    236 linhas: configuração, Flux, HTTP, parser CSV
    │   │   ├── permissoes.py          exigir_consulta_sensores()
    │   │   └── main.py                rota, tratamento de falhas, registro seguro
    │   └── tests/
    │       ├── test_cliente_influxdb.py   15 testes do adaptador
    │       ├── test_consulta_sensores.py  12 testes HTTP
    │       └── dados/leituras.csv         fixture sintética (2 tabelas, 1 nulo)
    └── sensor-ingestor/               escritor local: NÃO alterado
```

## 4. Arquitetura e comunicação

```mermaid
flowchart LR
    P[Cliente ou administrador] -->|GET /api/sensores/leituras + JWT humano| A[auth-api FastAPI]
    A -->|estado, papel e versão do token| B[(metadata-db PostgreSQL)]
    A --> L[cliente_influxdb.py - somente leitura]
    L -->|POST /api/v2/query, Flux montado no servidor| I[(InfluxDB do professor)]
    I -->|CSV anotado| L
    L -->|registros validados| A
    A -->|JSON UTC sem interpolação| P
    S[Simulador] -->|MQTT| M[Mosquitto] --> G[Ingestor] -->|POST /api/v2/write| D[(InfluxDB local de laboratório)]
```

Há dois caminhos independentes até o InfluxDB. O **ingestor** escreve no banco **local** com o token administrativo local e não foi modificado. O **adaptador de leitura** consulta o banco **do professor** com um token próprio somente leitura. Os dois não compartilham código, variáveis de ambiente nem credenciais: o adaptador não importa o pacote `ingestion`, e os testes confirmam que `INFLUXDB_ADMIN_TOKEN` não é aproveitado quando faltam as variáveis de leitura.

A chamada é síncrona: a requisição HTTP do usuário aguarda a resposta do InfluxDB, com prazo máximo configurado. Do ponto de vista de Sistemas Distribuídos, a API passa a depender de um serviço remoto fora do seu controle. Por isso a falha remota é tratada como resultado explícito (502, 503 ou 504), nunca como uma lista vazia que pareceria "não há dados".

## 5. Funcionamento detalhado e exemplos do código

### 5.1 Autenticação e autorização reaproveitadas

A rota `consultar_leituras()` em [main.py](../services/auth-api/auth_service/main.py#L84) declara `Depends(exigir_consulta_sensores)`. Em [permissoes.py](../services/auth-api/auth_service/permissoes.py#L40), essa função depende de `obter_usuario_atual()`, a mesma usada por `/usuarios/eu`, que:

1. exige Bearer e valida assinatura, emissor, audiência, validade e claims do JWT humano (`tokens.verificar_token_usuario`);
2. consulta no PostgreSQL se a conta existe, está ativa e tem a mesma `versao_token`; caso contrário, devolve 401;
3. só então verifica o papel: `cliente` ou `administrador` seguem; qualquer outro valor recebe 403.

Tokens OAuth2 de serviço (`tipo=servico`) são assinados com outra chave e audiência e são recusados com 401. Não foi criado um segundo mecanismo de login.

### 5.2 Datas, fusos e intervalo `[inicio, fim)`

Em [consulta_sensores.py](../services/auth-api/auth_service/consulta_sensores.py#L23), `instante_em_nanos()` aceita apenas o formato

```text
AAAA-MM-DDTHH:MM:SS[.até 9 dígitos](Z | ±HH:MM)
```

e converte para nanossegundos desde a época Unix, em UTC, sem perder a fração (o `datetime` do Python guarda só microssegundos, por isso a fração é somada separadamente). São recusados: data sem fuso, `-00:00` (fuso desconhecido pela RFC 3339), offsets impossíveis como `+03:99`, datas inexistentes como 30/02, números epoch e texto arbitrário.

`IntervaloConsulta.criar()` exige `0 < fim − inicio ≤ janela`. A janela vem de `JANELA_CONSULTA_DIAS` (padrão 7, teto 31). Exemplo verificado em teste: `2025-12-31T21:00:00-03:00` e `2026-01-01T02:20:00+02:00` viram `[2026-01-01T00:00:00Z, 2026-01-01T00:20:00Z)`.

A rota também recusa com 422 parâmetros repetidos (`inicio` duas vezes) e qualquer parâmetro extra, como `limite` ou `flux`, porque o modelo `ParametrosConsulta` usa `extra="forbid"`.

### 5.3 Construção segura da consulta Flux

O usuário nunca envia texto Flux. `construir_consulta()` em [cliente_influxdb.py](../services/auth-api/auth_service/cliente_influxdb.py#L89) monta, com bucket, measurement e campos vindos da configuração do servidor:

```text
from(bucket: "bucket_teste")
  |> range(start: 2026-01-01T00:00:00Z, stop: 2026-01-02T00:00:00Z)
  |> filter(fn: (r) => r._measurement == "medidas_teste")
  |> filter(fn: (r) => r._field == "temperature" or r._field == "humidity" or r._field == "pressure" or r._field == "rssi")
  |> limit(n: 1001)
```

Defesas contra injeção: `ConfiguracaoLeitura.__post_init__()` aceita organização, bucket e measurement só com letras, dígitos, `_`, `.`, `-` e espaço, o que impede aspas, `|>` e `${…}`. Os valores ainda são serializados como strings JSON. As datas são geradas a partir de inteiros. Os campos precisam pertencer a `temperature`, `humidity`, `pressure` e `rssi`. O `range` do Flux já é semiaberto, `start ≤ _time < stop`, igual ao contrato.

### 5.4 Transporte HTTP somente de consulta

`ClienteInfluxLeitura.consultar_medicoes()` faz **uma única** requisição:

```text
POST {URL_INFLUX_LEITURA}/api/v2/query?org=<organização>
Authorization: Token <TOKEN_INFLUX_LEITURA>
Content-Type: application/json
Accept: application/csv
corpo: {"query": "...", "type": "flux", "dialect": {"header": true, "annotations": ["datatype","group","default"], "dateTimeFormat": "RFC3339Nano"}}
```

Esse POST é o endpoint de **consulta** documentado do InfluxDB OSS 2, não de escrita. Não há no módulo nenhum código para `/api/v2/write`, `/api/v2/delete`, buckets, usuários ou setup. Outras proteções:

- A URL precisa ser HTTPS, exceto loopback de teste, sem usuário/senha, caminho, query ou fragmento.
- Proxies do ambiente são ignorados (`ProxyHandler({})`) e redirecionamentos são recusados (`RecusarRedirecionamento`), para o token não ser reenviado a outro destino.
- Há timeout de socket e prazo total (`TEMPO_LIMITE_INFLUX_SEGUNDOS`, padrão 10, teto 30), leitura em blocos com teto de bytes (`LIMITE_RESPOSTA_INFLUX_BYTES`, padrão 2 MiB) e exigência de `Content-Type` CSV sem compressão.
- Não há retentativa. Uma falha resulta em erro imediato, sem laço infinito contra o servidor do professor.

### 5.5 Interpretação do CSV anotado

O InfluxDB devolve o resultado Flux como CSV com linhas de anotação (`#datatype`, `#group`, `#default`), cabeçalho e uma linha por `(_time, _field)`, podendo haver várias tabelas separadas por linha em branco. Trecho da fixture usada nos testes (dados sintéticos):

```text
#datatype,string,long,dateTime:RFC3339,double,string,string,string
#group,false,false,false,false,true,true,true
#default,_result,,,,,,
,result,table,_time,_value,_field,_measurement,dispositivo
,,0,2026-01-01T00:00:00Z,23.5,temperature,medidas_teste,estufa-a
,,0,2026-01-01T00:10:00.000000001Z,,temperature,medidas_teste,estufa-a
```

`_interpretar_csv()` é estrito:

- exige as três anotações, com o mesmo número de colunas do cabeçalho;
- aplica `#default` a células vazias;
- converte `_value` conforme `double`, `long` ou `unsignedLong`, recusando NaN, infinito e estouro;
- recusa measurement ou campo diferentes dos configurados e instantes fora de `[inicio, fim)`;
- trata a tabela de erro do Flux (`,error,reference`) como falha, mesmo depois de dados parciais;
- trata um bloco interrompido após as anotações como resposta inválida, não como vazio.

Colunas extras do tipo string (tags) são devolvidas em `marcadores`. Se o total ultrapassar `LIMITE_LEITURAS`, a consulta falha com 422 em vez de devolver um resultado truncado que pareceria completo.

### 5.6 Formato da resposta

Foi escolhido um registro por medição, no formato `campo/valor`. A alternativa, uma linha por horário com colunas `temperature`, `humidity` etc., foi descartada: na fixture, `pressure` chega às `00:00:01` e os demais às `00:00:00`. Agrupar por horário fundiria medições diferentes ou obrigaria a preencher colunas com valores inventados.

```json
{
  "inicio": "2026-01-01T00:00:00Z",
  "fim": "2026-01-01T00:20:00Z",
  "leituras": [
    {"instante": "2026-01-01T00:00:00Z", "campo": "temperature", "valor": 23.5, "marcadores": {"dispositivo": "estufa-a"}},
    {"instante": "2026-01-01T00:00:01Z", "campo": "pressure", "valor": 101325, "marcadores": {"dispositivo": "estufa-b"}},
    {"instante": "2026-01-01T00:10:00.000000001Z", "campo": "temperature", "valor": null, "marcadores": {"dispositivo": "estufa-a"}}
  ],
  "quantidade": 3,
  "limite": 1000,
  "campos_consultados": ["temperature", "humidity", "pressure", "rssi"],
  "campos_ausentes": ["humidity", "rssi"],
  "unidades": {"temperature": null, "humidity": null, "pressure": null, "rssi": null},
  "unidades_confirmadas": false,
  "identificador_requisicao": "3f1d0c9e-0000-4000-8000-000000000000"
}
```

Valores fictícios. Um valor vazio é `null`, nunca zero; um campo sem registros aparece em `campos_ausentes`; um período sem dados devolve 200 com lista vazia. As unidades °C, % e Pa só são declaradas com `UNIDADES_INFLUX_CONFIRMADAS=true`, porque o esquema do professor não foi confirmado.

### 5.7 Erros e registro seguro

Falhas do adaptador são `FalhaConsulta(codigo, estado_http)`, com códigos constantes que nunca carregam texto da resposta externa:

| HTTP | Códigos |
| --- | --- |
| 422 | `limite_leituras_excedido` (e entradas inválidas, com `detail` genérico) |
| 502 | `resposta_externa_invalida`, `formato_externo_invalido`, `resposta_externa_inesperada`, `resposta_externa_excessiva`, `erro_parcial_origem`, `erro_http_origem` |
| 503 | `origem_nao_configurada`, `configuracao_invalida`, `origem_indisponivel`, `acesso_origem_recusado` (401/403 do InfluxDB), `erro_http_origem` (429/503) |
| 504 | `tempo_externo_excedido` |

O middleware `registrar_consulta()` ([main.py](../services/auth-api/auth_service/main.py#L57)) gera um UUID por requisição, devolve-o em `X-Identificador-Requisicao`, define `Cache-Control: no-store` e registra apenas `estado`, `duracao_ms` e `identificador`. Os testes confirmam que token, URL da origem e corpo da resposta externa não aparecem na resposta nem no log.

## 6. Tecnologias e dependências

| Componente | Versão/recurso | Uso nesta etapa |
| --- | --- | --- |
| FastAPI | `0.144.0` (já declarado) | Rota, dependências de segurança, validação de parâmetros |
| Pydantic | transitiva do FastAPI | `ParametrosConsulta` com `extra="forbid"`, modelos de resposta |
| PyJWT | `2.15.1` (já declarado) | Validação do JWT humano existente |
| psycopg | `3.2.13` (já declarado) | Estado atual da conta no PostgreSQL |
| Biblioteca padrão | `urllib.request`, `csv`, `json`, `http.server` (testes) | Cliente HTTP, parser CSV, servidor de teste em loopback |
| InfluxDB OSS 2 | API `POST /api/v2/query` com Flux | Única operação remota |

Nenhuma dependência nova foi adicionada; `requirements.txt` não mudou nesta etapa. O cliente oficial `influxdb-client` não foi usado: um único POST não justifica a dependência, e a biblioteca padrão permite controlar tamanho máximo, proxies e redirecionamentos.

## 7. Testes e validações realmente observados

### 7.1 Inspeção prévia e efeitos colaterais

| Arquivo/suíte | Cobertura e efeitos | Decisão |
| --- | --- | --- |
| `tests/` (raiz) | 22 testes puros de sensor, ingestão, administração e configuração | Executado no host e no contêiner |
| `services/auth-api/tests/` | 56 testes, incluindo 15 do adaptador e 12 da rota; HTTP simulado e servidor em `127.0.0.1` | Executado no contêiner |
| `services/camera-producer/tests/` | 8 testes com S3 simulado | Executado no contêiner |
| `infra/validation/test_integracao_usuarios.py` | 9 testes; cria banco PostgreSQL de prova exclusivo, sem excluir nada | Executado via `scripts/validar_autenticacao.py` |
| `scripts/test_*_e2e.py`, `scripts/test_infra.py` | Gravam/excluem dados ou reiniciam serviços | **Não executados** |
| InfluxDB do professor | Fonte externa | **Não acessado** |

### 7.2 Resultados da sessão

| Comando/verificação | Resultado efetivo | Limite da evidência |
| --- | --- | --- |
| `python -B scripts/executar_testes_unitarios.py` no host | Raiz: **22 OK**. `auth-api`: erro de import (`fastapi` ausente). Câmera: erro de import (`boto3` ausente) | Ambiente do host não reproduz os Dockerfiles |
| `docker compose --profile tools run --rm --no-deps infra-validation` | **86 OK**: raiz 22, `auth-api` 56, câmera 8; código 0 | Python 3.11.18 com dependências fixadas; sem rede externa |
| `python -B scripts/validar_autenticacao.py` | **9/9 OK**, `sucesso: true`, `recursos_preservados: true`, código 0 | PostgreSQL real em banco isolado; InfluxDB substituído por servidor HTTP local |
| `docker compose config --quiet` | Código 0 | Validação estrutural |
| `docker compose --profile infra-v2 --profile tools config --quiet` | Código 0 | Inclui perfis opcionais |
| `curl` na rota antes de recriar `auth-api` | 404; rota ausente no OpenAPI | Confirmou que o contêiner rodava imagem antiga |
| `curl` na rota depois de recriar `auth-api` | **401** sem token e **401** com token inválido; rota presente no OpenAPI; `/health` 200 | Sem credencial humana real: o acesso autorizado no contêiner vivo não foi exercitado (ver 7.3) |
| Busca por padrões de token em `docs/` e `README.md` | Nenhuma ocorrência | Verificação textual |

O teste novo, `test_consulta_sensores_com_login_real_e_fonte_local_de_teste`:

1. cria uma conta `cliente` no banco isolado e usa o administrador de teste;
2. faz login real pela rota `/autenticacao/entrar`, com senha verificada por bcrypt;
3. sobe um servidor HTTP em `127.0.0.1` que devolve a fixture e registra método, caminho e consulta;
4. configura o adaptador **pelas mesmas variáveis de ambiente de produção**;
5. confirma, para os dois papéis, status 200, intervalo normalizado em UTC, 5 leituras, nenhum campo ausente, o registro de `pressure` em `00:00:01Z` com valor `101325` e a presença de `null`;
6. confirma 401 sem token;
7. confirma que o servidor recebeu exatamente 2 requisições, todas `POST /api/v2/query`, com `range` em UTC.

Casos cobertos pelas 27 unidades da consulta:

| Requisito | Teste(s) |
| --- | --- |
| Leitura válida dos quatro campos com horários conhecidos | `test_leitura_tabelas_multiplas_nulos_campos_e_series`, `test_cliente_e_administrador_leem_fixture_sem_fundir_instantes` |
| Fuso e limites exatos de `[inicio, fim)` em nanossegundos | `test_fuso_e_nanos_preservados`, `test_limites_exatos_inicio_inclusivo_fim_exclusivo`, `test_janela_exata_sete_dias_aceita` |
| Vazio, campo ausente, tabelas múltiplas, erro parcial | `test_periodo_sem_dados_e_cabecalho_vazio`, `test_ausencia_de_campos_nao_vira_zero`, `test_resposta_vazia_explicita`, `test_erro_csv_apos_resultado_parcial_nao_retorna_sucesso` |
| 401 (ausente, inválido, expirado, serviço, conta inativa), 403, dois papéis | `test_ausente_expirado_adulterado_servico_e_conta_inativa_401`, `test_papel_nao_autorizado_403_sem_criar_terceiro_papel_real` |
| Intervalos inválidos, grandes e pedidos ilimitados | `test_intervalos_invalidos_sem_acesso_remoto`, `test_rejeita_limite_usuario_flux_datas_duplicadas_ou_ausentes`, `test_limite_global_recusa_resultado_incompleto`, `test_limites_configuraveis_tem_tetos` |
| Timeout, rede, 401/403/429/5xx/redirecionamento da origem, sem vazar segredos | `test_timeout_rede_e_http_externos_tratados`, `test_tipo_tamanho_estado_e_prazo_da_resposta`, `test_erros_e_logs_nao_revelam_corpo_token_ou_url` |
| Somente endpoint de consulta, sem métodos de escrita | `test_chama_somente_post_query_sem_retentativa`, `test_http_real_loopback_e_redirecionamento_recusado` |
| Injeção e configuração insegura | `test_configuracao_rejeita_injecao_url_e_valores_inseguros`, `test_configuracao_ausente_nao_reutiliza_token_local` |

### 7.3 O que não foi verificado em execução

- **Conexão real com o professor:** **pendente de URL/organização/bucket/measurement/token read-only/rede**. Esquema, unidades, tags e frequência de 10 minutos continuam como hipóteses do PDF.
- **Acesso autorizado no contêiner em execução:** a base de uso não tem credencial conhecida nesta sessão, e não foi criada conta nela. Mesmo com login, a rota responderia 503 `origem_nao_configurada`, porque as variáveis de leitura estão vazias. O caminho autorizado foi comprovado no teste de integração com PostgreSQL real.
- **403 com dados reais nesta rota:** o banco só admite `cliente` e `administrador`, e ambos têm permissão. A defesa foi testada em unidade, simulando um papel inválido.
- **Saída de rede do contêiner até a VPS:** não testada.
- **Cobertura de código:** não medida.

## 8. Problemas e riscos identificados

| Prioridade | Evidência | Impacto e encaminhamento |
| --- | --- | --- |
| Alta | Conexão real não validada | Antes de declarar a integração concluída, obter credencial read-only, executar uma consulta curta e conferir esquema, tipos e unidades |
| Alta | Trabalho das Etapas 2, 3 e 4 sem commit numa única branch | Risco de perda e revisão difícil. Recomenda-se separar em commits/PRs por etapa (decisão da equipe; nada foi commitado) |
| Média | A rota não tem limitação de taxa; o limitador existente cobre só o login | Um usuário autenticado pode disparar muitas consultas contra o servidor do professor. Avaliar limite por usuário antes de expor fora do laboratório |
| Média | `limit(n)` do Flux vale por tabela (série); o teto global é aplicado no parser | A origem pode enviar até `LIMITE+1` linhas por série antes da recusa; o teto de bytes limita o impacto |
| Média | Sem paginação; o teto de leituras força intervalos menores | Com 4 campos a cada 10 min, 7 dias ≈ 1 008 linhas por campo, 4 032 no total, acima do teto global padrão de 1000. Ajustar `LIMITE_LEITURAS` ou criar paginação/agregação quando o volume real for conhecido |
| Média | Regex de bucket/measurement recusa caracteres como `/` ou acentos | Se os nomes reais usarem esses caracteres, a configuração será recusada (503), não ignorada; ajustar a regra com segurança |
| Média | Apenas um measurement por configuração | Se o professor separar sensores em vários measurements, será preciso estender o contrato |
| Baixa | `unidades.rssi` é sempre `null` | Intencional: RSSI é intensidade de sinal, sem unidade confirmada (geralmente dBm) |
| Baixa | Bancos `teste_usuarios_*` acumulam a cada validação | Preservados como prova, por decisão da Etapa 3; ocupam espaço local |
| Baixa | Python do host sem dependências | Testes da API só rodam em contêiner; documentado no README |

Boas medidas já presentes: consulta montada no servidor, credencial separada do escritor, HTTPS obrigatório, recusa de redirecionamento, prazo e tamanho limitados, ausência de retentativa, parser estrito, nanossegundos preservados, nulos explícitos e mensagens de erro sem segredos.

## 9. Comparação com os critérios de conclusão

| Critério | Situação | Evidência |
| --- | --- | --- |
| Autenticação humana da Etapa 3 existe e está validada | **Atendido** | Integração 9/9 com PostgreSQL real; 401 no contêiner vivo |
| Rota protegida retorna leituras de fixture/local de teste com esquema e horários corretos | **Atendido** | `test_consulta_sensores_com_login_real_e_fonte_local_de_teste` e 12 testes HTTP |
| Adaptador usa apenas a API de consulta | **Atendido** | Testes de método/caminho, servidor loopback e ausência de métodos de escrita |
| Intervalos, fusos, campos ausentes, falhas e autorização testados | **Atendido** | 27 unidades da consulta, todas aprovadas |
| Suítes antigas continuam passando | **Atendido** | 86 unidades e 9 integrações aprovadas |
| Nenhum segredo ou dado do professor modificado | **Atendido** | Nenhum acesso à VPS; `.env`/`.secrets` ignorados; busca textual sem tokens |
| Estado da conexão real explicitado | **Pendente de URL/organização/bucket/measurement/token/rede** | Documentado aqui, em `consulta_sensores.md`, `arquitetura_alvo.md` e `README.md` |

**Conclusão: integração concluída localmente; conexão real pendente.**

## 10. Recomendações e próximos passos

Esta seção é proposta, **não implementação nem autorização para iniciar a Etapa 5**.

| Frente | Critério verificável |
| --- | --- |
| Ativar a fonte real | Preencher as variáveis `*_INFLUX_LEITURA` no `.env` privado; recriar só `auth-api`; consulta de 1 hora retorna 200 com campos e horários coerentes; token confirmado sem permissão de escrita |
| Confirmar esquema | Registrar bucket, measurement, tags, tipos e unidades informados pelo professor; só então `UNIDADES_INFLUX_CONFIRMADAS=true` |
| Limites de uso | Definir `LIMITE_LEITURAS` compatível com 7 dias de dados reais, ou paginação; limitar requisições por usuário |
| Controle de versão | Separar o trabalho das Etapas 2–4 em commits revisáveis antes de avançar |
| Etapa 5: upload autenticado | Endpoint multipart protegido pelo JWT humano; JPEG/PNG até 8 MiB conferidos pelos bytes; SHA-256 no servidor; original privado no SeaweedFS em `originais/<usuario_id>/<foto_id>.<ext>`; metadados no PostgreSQL |
| Etapa 5: EXIF | Separar `capturada_em` de `enviada_em`; testar EXIF com fuso, sem fuso, ausente e inválido, sem atribuir a hora do envio à captura, conforme `docs/contratos.md` |

## 11. Conclusão técnica e didática

O repositório passou a ter um **caminho de leitura** separado do **caminho de escrita**. O ingestor continua gravando dados simulados no InfluxDB local. A API, por sua vez, permite que uma pessoa autenticada consulte um período de medições numa fonte externa, sem poder alterá-la.

Os conceitos de Sistemas Distribuídos exercitados foram:
- **Fronteira de confiança:** o servidor monta a consulta; o usuário só fornece datas validadas.
- **Menor privilégio:** token somente leitura, distinto do token administrativo local.
- **Falha parcial:** timeout, indisponibilidade e resposta inválida viram códigos explícitos, nunca dados vazios ou inventados.
- **Semântica temporal precisa:** fuso obrigatório, UTC, nanossegundos e intervalo semiaberto.

Evidência positiva desta sessão: 86 testes unitários e 9 de integração aprovados, Compose válido, rota publicada no contêiner recriado e respondendo 401 sem credencial. A conexão real com o InfluxDB do professor **não foi realizada** e depende das informações listadas na seção 9. A Etapa 4 termina com este relatório, sem avanço automático para a Etapa 5.

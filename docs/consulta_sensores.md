# Consulta temporal de sensores (somente leitura)

A API consulta a origem InfluxDB configurada com credenciais de leitura. A conexão à fonte do professor depende da URL, organização, bucket, measurement, token e acesso de rede.

## Fluxo de uma requisição

```mermaid
sequenceDiagram
    participant P as Pessoa (cliente ou administrador)
    participant A as auth-api FastAPI
    participant B as PostgreSQL (app.usuarios)
    participant L as cliente_influxdb.py (leitor)
    participant I as InfluxDB do professor
    P->>A: GET /api/sensores/leituras?inicio&fim + Bearer humano
    A->>A: permissoes.obter_usuario_atual: assinatura, emissor, audiência, validade
    A->>B: estado, papel e versão atuais da conta
    A->>A: exigir_consulta_sensores (cliente|administrador) → 403 se não
    A->>A: IntervaloConsulta.criar: fuso explícito, UTC, [inicio,fim), janela → 422
    A->>L: consultar_serie(intervalo, resolucao)
    L->>I: POST /api/v2/query (Flux montado pelo servidor, timeout, sem retentativa)
    I-->>L: CSV anotado (#datatype, #group, #default)
    L-->>A: registros validados ou FalhaConsulta (502/503/504)
    A-->>P: JSON + X-Identificador-Requisicao + Cache-Control: no-store
```

Em texto: usuário autenticado → FastAPI → adaptador de leitura → InfluxDB do
professor → resposta JSON. Autenticação e autorização reutilizam
`permissoes.py` e `tokens.py` da Etapa 3; não há segundo mecanismo de login.
Tokens OAuth2 de serviço (`tipo=servico`) são recusados com 401 nesta rota.

## Arquivos

| Arquivo | Responsabilidade |
| --- | --- |
| `services/auth-api/auth_service/consulta_sensores.py` | Contrato: conversão RFC3339 → nanossegundos UTC, `IntervaloConsulta`, modelos Pydantic, `montar_resposta`, `FalhaConsulta` |
| `services/auth-api/auth_service/cliente_influxdb.py` | Adaptador remoto: `ConfiguracaoLeitura` (ambiente), `construir_consulta`, `ClienteInfluxLeitura.consultar_medicoes`, `interpretar_csv` |
| `services/auth-api/auth_service/permissoes.py` | `exigir_consulta_sensores` (cliente e administrador) |
| `services/auth-api/auth_service/main.py` | Rota, tratamento de `FalhaConsulta`, registro seguro (estado, duração, identificador) |
| `services/auth-api/tests/test_cliente_influxdb.py` | 15 testes do adaptador e do parser CSV |
| `services/auth-api/tests/test_consulta_sensores.py` | 12 testes HTTP com o verificador JWT real |
| `services/auth-api/tests/dados/leituras.csv` | Fixture sintética de CSV anotado com duas tabelas e nulo |
| `infra/validation/test_integracao_usuarios.py` | Teste ponta a ponta: login real no PostgreSQL isolado → rota → adaptador → fonte HTTP local |

O simulador do laboratório (`services/sensor-simulator`) escreve diretamente no InfluxDB e roda separadamente do
leitor. A rota fica na API existente para evitar outro contêiner
apenas para uma consulta; o prefixo `/api/sensores` separa recursos de negócio
das rotas de conta (`/autenticacao`, `/usuarios`).

## Contrato HTTP

`GET /api/sensores/leituras?inicio=<RFC3339>&fim=<RFC3339>&resolucao=auto`

- `inicio` e `fim` são obrigatórios, uma ocorrência cada, no formato
  `AAAA-MM-DDTHH:MM:SS[.fração até 9 dígitos](Z|±HH:MM)`. Datas sem fuso,
  `-00:00`, offsets impossíveis, datas inexistentes e epoch numérico → 422.
- Conversão para UTC com precisão de nanossegundo; intervalo semiaberto
  `[inicio, fim)`; `inicio >= fim` → 422.
- Janela máxima: `JANELA_CONSULTA_DIAS` (padrão 7, teto 31). Exatamente 7 dias
  é aceito; 7 dias + 1 ns é recusado.
- `resolucao` aceita `auto` (padrão), `bruta` ou `agregada`. Em `auto`, a API
  responde com dados brutos quando cabem e consulta médias quando excedem o teto
  do servidor (`LIMITE_LEITURAS`, padrão 1000, teto 10000). Em `bruta`, um período
  acima do limite recebe 422. Em `agregada`, a API usa médias mesmo em períodos curtos.
- A resposta indica `resolucao: "bruta"` com `agregacao: null`, ou
  `resolucao: "agregada"` com `agregacao: {"metodo":"media","janela_segundos":...}`.
  Cada média agrupa por campo todas as leituras da sua janela, com timestamp no
  início da janela e sem preencher lacunas. O InfluxDB conserva os pontos originais.
  No histórico, a associação com fotos usa as leituras brutas mais próximas da captura.

### Formato escolhido: um registro por `campo/valor`

O Flux devolve uma linha por `(_time, _field)`. Os campos podem chegar em
instantes diferentes e de séries (tags) diferentes. Agrupar por timestamp
fundiria medições distintas, ou exigiria inventar valores para preencher
colunas. Por isso cada registro mantém o próprio `instante`, `campo`, `valor`
e `marcadores` (tags string do InfluxDB, por exemplo um identificador de
dispositivo). Ordenação estável: instante, campo, marcadores.

Exemplo com valores **fictícios**:

```json
{
  "inicio": "2026-01-01T00:00:00Z",
  "fim": "2026-01-01T00:20:00Z",
  "leituras": [
    {"instante": "2026-01-01T00:00:00Z", "campo": "humidity", "valor": 75, "marcadores": {"dispositivo": "estufa-a"}},
    {"instante": "2026-01-01T00:00:00Z", "campo": "temperature", "valor": 23.5, "marcadores": {"dispositivo": "estufa-a"}},
    {"instante": "2026-01-01T00:00:01Z", "campo": "pressure", "valor": 101325, "marcadores": {"dispositivo": "estufa-b"}},
    {"instante": "2026-01-01T00:10:00.000000001Z", "campo": "temperature", "valor": null, "marcadores": {"dispositivo": "estufa-a"}}
  ],
  "quantidade": 4,
  "limite": 1000,
  "campos_consultados": ["temperature", "humidity", "pressure", "rssi"],
  "campos_ausentes": ["rssi"],
  "unidades": {"temperature": null, "humidity": null, "pressure": null, "rssi": null},
  "unidades_confirmadas": false,
  "identificador_requisicao": "3f1d0c9e-0000-4000-8000-000000000000"
}
```

- `valor: null` representa valor vazio na origem; nunca vira zero e nada é
  interpolado. Um campo sem nenhum registro aparece em `campos_ausentes`.
- Período sem dados: 200 com `leituras: []`, `quantidade: 0`.
- A fonte configurada como `simulada` com esquema `leitura_sensor` usa °C, % e Pa
  por padrão. A tag de Celsius é `C`; o gráfico apresenta pressão em hPa quando a origem informa Pa. API e CSV preservam a unidade original. Para a fonte remota,
  defina `UNIDADES_INFLUX_CONFIRMADAS=true` apenas após confirmar essas unidades.
- No painel, a opção **A cada 5 s** atualiza a janela móvel dos atalhos recentes.
  Datas preenchidas manualmente fixam o intervalo.

### Erros

| HTTP | Situação | `detail` |
| --- | --- | --- |
| 401 | Bearer ausente, inválido, expirado, de serviço, conta inativa ou revogada | Mensagem genérica |
| 403 | Papel sem permissão de consulta | Mensagem genérica |
| 422 | Datas/intervalo inválidos, parâmetro extra ou repetido | Mensagem genérica |
| 422 | `limite_leituras_excedido` | `codigo`, mensagem, `identificador_requisicao` |
| 502 | `resposta_externa_invalida`, `formato_externo_invalido`, `resposta_externa_inesperada`, `resposta_externa_excessiva`, `erro_parcial_origem`, `erro_http_origem` (5xx/outros) | idem |
| 503 | `origem_nao_configurada`, `configuracao_invalida`, `origem_indisponivel`, `acesso_origem_recusado` (401/403 do InfluxDB), `erro_http_origem` (429/503) | idem |
| 504 | `tempo_externo_excedido` | idem |

Nenhuma resposta ou log contém token, URL da fonte ou corpo da resposta externa.
O log registra apenas `estado`, `duracao_ms` e `identificador`.

## Adaptador exclusivamente de leitura

- Única chamada: `POST {URL}/api/v2/query?org=<organização>` (API de consulta
  Flux do InfluxDB OSS 2), cabeçalho `Authorization: Token …`, dialeto CSV com
  anotações `datatype`, `group`, `default` e datas RFC3339. Não há código para
  `/api/v2/write`, `/api/v2/delete`, buckets, usuários ou setup; os testes
  verificam método, caminho e ausência de métodos de escrita.
- Consulta montada pelo servidor:
  `from(bucket) |> range(start, stop) |> filter(_measurement) |> filter(_field in campos) |> limit(n: LIMITE+1)`.
  Bucket, measurement e campos vêm da configuração, validados por expressão
  regular conservadora e serializados como strings JSON; datas são geradas a
  partir de inteiros. O cliente HTTP não fornece nenhum texto Flux.
- Segurança de transporte: HTTPS obrigatório, exceto loopback de teste; URL sem
  credenciais, caminho, query ou fragmento; proxies do ambiente ignorados;
  redirecionamentos recusados (o token não é reenviado a outro destino).
- Timeout por operação e prazo total (`TEMPO_LIMITE_INFLUX_SEGUNDOS`, padrão
  10, teto 30), tamanho máximo da resposta (`LIMITE_RESPOSTA_INFLUX_BYTES`), e
  uma única tentativa, sem retentativa.
- Parser estrito: anotações obrigatórias e coerentes, tabelas múltiplas,
  `#default`, tipos `double/long/unsignedLong`, NaN/Infinity recusados,
  measurement/campo fora do configurado recusados, instante fora de
  `[inicio,fim)` recusado, tabela de erro do Flux (mesmo após dados parciais) →
  502, bloco truncado → 502.
- Não usa o cliente Python oficial (`influxdb-client`) para não acrescentar
  dependência à API só para um POST; a biblioteca padrão basta e permite
  limitar tamanho e redirecionamentos.

## Configuração (somente nomes)

Definidas em `.env` (privado) e repassadas pelo `docker-compose.yml` ao
`auth-api`. Por padrão estão vazias: o login funciona e a consulta responde 503
`origem_nao_configurada`.

| Variável | Uso |
| --- | --- |
| `URL_INFLUX_LEITURA` | Base HTTPS do InfluxDB do professor |
| `ORGANIZACAO_INFLUX_LEITURA` | Organização |
| `BUCKET_INFLUX_LEITURA` | Bucket (o PDF sugere `horticultura`; **a confirmar**) |
| `MEDICAO_INFLUX_LEITURA` | Measurement (o PDF sugere `measurements`; **a confirmar**) |
| `TOKEN_INFLUX_LEITURA` | Token **somente leitura** do bucket; nunca `INFLUXDB_ADMIN_TOKEN` |
| `CAMPOS_INFLUX_LEITURA` | Subconjunto de `temperature,humidity,pressure,rssi` |
| `JANELA_CONSULTA_DIAS`, `LIMITE_LEITURAS` | Limites da consulta |
| `TEMPO_LIMITE_INFLUX_SEGUNDOS`, `LIMITE_RESPOSTA_INFLUX_BYTES` | Limites de rede |
| `UNIDADES_INFLUX_CONFIRMADAS` | `true` só após confirmar unidades |
| `ORIGEM_INFLUX_LEITURA` | `remota` (padrão, HTTPS) ou `simulada` (InfluxDB local do Compose; HTTP só para o host `influxdb`). Devolvido no campo `origem` da resposta |
| `ESQUEMA_INFLUX_LEITURA` | `campo_por_variavel` (padrão) ou `leitura_sensor` (esquema do ingestor local: campo `valor`, tag `tipo` convertida para `temperature`/`humidity`/`pressure`/`rssi`) |

Depois de preencher o `.env`, recriar somente a API:
`docker compose --profile infra-v2 up -d --build --no-deps auth-api`.

## Por que InfluxDB, e escritor × leitor

O InfluxDB é um banco de séries temporais: indexa por tempo, organiza por
measurement/tags/fields e responde a consultas por intervalo de forma eficiente,
o que combina com sensores amostrados periodicamente. No projeto há dois papéis
separados:

- **Simulador local (escritor)**: `services/sensor-simulator` grava as três
  grandezas em lote no InfluxDB local com token somente de escrita no bucket
  `sensores`. O contrato e o line protocol permanecem compatíveis; o ingestor
  MQTT fica no perfil opcional `mqtt-legado`.
- **Leitor externo**: `cliente_influxdb.py` apenas **consulta** o InfluxDB do
  professor, com token read-only próprio. Não escreve, não cria nem apaga nada.

## Testes

Os testes unitários da API cobrem autenticação, conversão de fusos, limites do intervalo, CSV anotado e falhas da origem. `scripts/validar_autenticacao.py` exercita a rota com login real, PostgreSQL e uma fonte de teste local. Execute as integrações em ambiente isolado.

## Limitações

- Conexão real: **pendente de URL/organização/bucket/measurement/token/rede**.
  Esquema, unidades, tags e frequência (10 min) do professor não foram
  confirmados.
- Sem paginação: o teto de leituras força intervalos menores. Com o volume real,
  avaliar cursor ou agregação explícita (`aggregateWindow`) como opção separada.
- O `limit(n)` do Flux é por tabela; o teto global é aplicado no parser, ou seja,
  a origem pode enviar até `LIMITE+1` linhas por série antes da recusa.

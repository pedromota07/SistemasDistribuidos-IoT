# Integração da FastAPI com o InfluxDB remoto via Tailscale

> Registro histórico de uma etapa anterior. Para a configuração vigente, consulte [Arquitetura](arquitetura_alvo.md).

Relatório de 24/11/2026, feito no computador A (branch local `interface`). Nenhuma credencial
aparece neste documento. O endereço do colaborador B é citado como `https://<host-b>.<tailnet>.ts.net`.

**Situação: integração concluída.** A FastAPI do computador A consulta, somente para leitura, o
InfluxDB do colaborador B pela tailnet, com TLS verificado. A rota `GET /api/sensores/leituras`
devolve as medições reais do `sensor-01` com `origem: "remota"`. Os testes A a G passaram, com a
ressalva do teste B descrita na seção 5.

## 1. Arquitetura

```
Computador A (Docker Desktop + Tailscale)                 Computador B (Docker + Tailscale)
┌──────────────────────────────────────────┐              ┌───────────────────────────────┐
│ interface-web (Nginx) ──► auth-api        │   tailnet    │ InfluxDB 2.7.12 (bucket       │
│   FastAPI ──HTTPS + token só leitura──────┼─────────────►│ sensores) ◄── ingestor ◄──    │
│   PostgreSQL · SeaweedFS · worker YOLO/OCR│  WireGuard   │ MQTT ◄── simulador sensor-01  │
│   InfluxDB local (laboratório, separado)  │              │ HTTPS só na tailnet           │
└──────────────────────────────────────────┘              └───────────────────────────────┘
```

- **Antes:** a rota `GET /api/sensores/leituras` devolvia 503 `origem_nao_configurada`.
- **Depois:** a mesma rota consulta, somente para leitura, o InfluxDB de B pela tailnet. Não há replicação nem Docker Engine compartilhado; o InfluxDB local de A continua independente.

## 2. Diagnóstico de rede (executado)

| Teste | Windows (A) | Contêiner `auth-api` (A) |
| --- | --- | --- |
| Serviço Tailscale | `Running` (CLI fora do PATH) | — |
| DNS (MagicDNS) | resolve para um endereço 100.64.0.0/10 | resolve para o mesmo endereço |
| TCP 443 | ok | ok |
| TLS + `GET /health` | HTTP 200, `status: pass`, v2.7.12, certificado verificado (`ssl_verify_result=0`) | HTTP 200, `status: pass`, `ssl.create_default_context()` |

O Docker Desktop encaminha o DNS e o tráfego dos contêineres pela interface do Tailscale no Windows.
**Nenhuma correção de rede foi necessária:** sem `network_mode: host`, sem proxy, sem desativar TLS. O
`auth-api` sai pela rede `sd-net`, que não é interna.

## 3. Código e configuração encontrados

A integração **não exigiu código novo de consulta**. O código atual já tinha:

- `cliente_influxdb.py`: consulta Flux por `POST /api/v2/query`, somente leitura, sem seguir redirecionamentos, com limites de tempo, bytes e leituras. Exige HTTPS fora do loopback.
- `ESQUEMA_INFLUX_LEITURA=leitura_sensor`: adaptador para o esquema do ingestor, que filtra `_field == "valor"` e converte a tag `tipo` (`temperatura`, `umidade`, `pressao`, `rssi`) nos campos públicos (`temperature`, `humidity`, `pressure`, `rssi`). O contrato da API é preservado e o banco de B não é alterado.
- `ORIGEM_INFLUX_LEITURA=remota|simulada`: devolvido no campo `origem` da resposta. Não há fallback automático entre fontes.
- Tags `sensor_id`, `tipo` e `unidade` devolvidas em `marcadores` de cada leitura.
- Unidades só são declaradas quando `UNIDADES_INFLUX_CONFIRMADAS=true`.

Configuração da fonte remota (nomes reais usados pelo backend):

| Variável | Valor para B |
| --- | --- |
| `URL_INFLUX_LEITURA` | `https://<host-b>.<tailnet>.ts.net` |
| `ORGANIZACAO_INFLUX_LEITURA` | `sistemas_distribuidos` |
| `BUCKET_INFLUX_LEITURA` | `sensores` |
| `MEDICAO_INFLUX_LEITURA` | `leitura_sensor` |
| `TOKEN_INFLUX_LEITURA` | token só de leitura de B, **só no `.env`**, que é ignorado pelo Git |
| `ORIGEM_INFLUX_LEITURA` | `remota` |
| `ESQUEMA_INFLUX_LEITURA` | `leitura_sensor` |

Esquema informado por B: measurement `leitura_sensor`, campo `valor`, tags `sensor_id`, `tipo`, `unidade`.
Ele coincide com o contrato do ingestor do repositório (`services/sensor-ingestor/ingestion/contract.py`).
**O esquema real ainda não foi conferido no banco:** isso depende do token. O script da seção 4 lista
as séries reais antes de gravar qualquer configuração.

## 4. Arquivos alterados nesta etapa

| Arquivo | Alteração |
| --- | --- |
| `scripts/configurar_influx_remoto.py` (novo) | Lê o token sem eco (`getpass`) ou de variável do processo, nunca de argumentos, e executa o diagnóstico. Só grava as 7 variáveis no `.env` (com `--gravar`) se todas as etapas passarem |
| `scripts/validar_integracao_influx.py` (novo) | Executa os testes B a F após a configuração. A consulta direta a B (só leitura) e a mesma janela pela FastAPI real, num contêiner temporário com banco de prova, são comparadas ponto a ponto (instante e valor). Também testa a medição nova e as falhas controladas: token incorreto e host inexistente em contêineres isolados. O token só existe em memória e num arquivo temporário apagado logo após o `docker run` |
| `services/auth-api/tests/test_interface_web.py` | Teste da combinação origem remota + `leitura_sensor`; recusa HTTP e URL com caminho |
| `docs/relatorio_integracao_tailscale_influxdb.md` | Este relatório |

O diagnóstico do script, em ordem:

1. DNS.
2. TCP 443.
3. TLS + `/health`.
4. Leitura: lista as measurements do bucket.
5. Esquema real: séries `_field`/`tipo`/`sensor_id`/`unidade`, com contagem e último ponto em 7 dias.
6. Exigências: falha se não houver `_field=valor` com `tipo=temperatura` ou `sensor_id=sensor-01`.

Nenhuma requisição é feita ao endpoint de escrita de B. A sondagem com corpo vazio da versão anterior
foi removida, pela regra de não tocar em escrita. A ausência de permissão de escrita fica como
**declarada por B, não verificada** a partir de A.

Sem alteração em `docker-compose.yml`: as variáveis `ORIGEM_INFLUX_LEITURA` e `ESQUEMA_INFLUX_LEITURA`
já estão repassadas ao `auth-api`.

## 5. Testes (24/11/2026, horários em UTC)

**Esquema real lido em B**, pelo `configurar_influx_remoto.py`, nos últimos 7 dias:

- O bucket `sensores` tem uma única measurement, `leitura_sensor`.
- Há 4 séries:

| `_field` | `tipo` | `sensor_id` | `unidade` | Pontos | Último ponto |
| --- | --- | --- | --- | --- | --- |
| `valor` | `temperatura` | `sensor-01` | `C` | 1597 | 14:19:41.897Z = 24.04 |
| `event_id` | `temperatura` | `sensor-01` | `C` | 1597 | (UUID do evento, texto) |
| `valor` | `temperatura` | `validacao-consol-a1284a75` | `C` | 1 | 03:39:34.592Z = 37.25 |
| `event_id` | `temperatura` | `validacao-consol-a1284a75` | `C` | 1 | (UUID) |

O adaptador lê só `_field = "valor"`, então `event_id` (texto) é ignorado. As tags `sensor_id`,
`tipo` e `unidade` vão em `marcadores`. Instantes e valores não são alterados.

| Teste | Resultado | Evidência |
| --- | --- | --- |
| A — conectividade (Windows e contêiner) | **Aprovado** | DNS, TCP 443, TLS verificado, `/health` = `pass` |
| B — autorização de leitura | **Aprovado (leitura)** | A consulta Flux foi aceita com o token. A falta de permissão de escrita é **declarada por B e não verificada**, porque nenhuma requisição ao endpoint de escrita é permitida |
| C — leitura direta | **Aprovado** | 14:04:55–14:19:55: 180 pontos de `sensor-01`. Primeiro 14:04:55.386Z = 23.79 C; último 14:19:51.900Z = 23.26 C |
| D — `GET /api/sensores/leituras` autenticado | **Aprovado** | Mesma janela: HTTP 200, `origem=remota`, `quantidade=180`, os **180 pontos idênticos** aos do teste C em instante e valor, `campo=temperature`, `marcadores={sensor_id: sensor-01, tipo: temperatura, unidade: C}`. Rodado com login de prova em contêiner temporário da mesma imagem e configuração |
| D′ — serviço `auth-api` real | **Aprovado** | Depois da recriação, o próprio contêiner consultou B: 120 leituras em 10 min, última 14:21:56.967Z = 22.91 C. A rota real exige JWT (401 sem token), também pela interface (`:8080`) |
| E — medição nova | **Aprovado** | 14:20:21.915Z = 21.91 apareceu em B e foi devolvida pela API |
| F — falhas | **Aprovado** | Intervalo sem fuso → 422. Sem JWT → 401. Período sem dados (2020) → 200 com `quantidade: 0`. Janela de 6 h → 200, porque havia menos de 1000 pontos. Token incorreto → 503 `acesso_origem_recusado`. Host inexistente → 503 `origem_indisponivel` |
| G — regressão | **Aprovado** | Raiz 32 OK; `auth-api` 118 OK; câmera 12 OK; análise de imagens 68 OK (5 pulados, já existentes) |

Na resposta, `campos_ausentes` lista `humidity`, `pressure` e `rssi`, porque B só publica
temperatura. É a resposta factual: nenhum valor é inventado.

**Estado final do `auth-api`:** recriado só ele, com `--force-recreate`, sem rebuild e às 14:21 UTC.
Está `healthy`. Configuração carregada: host `*.ts.net`, HTTPS, org `sistemas_distribuidos`, bucket `sensores`,
measurement `leitura_sensor`, `origem=remota`, `esquema=leitura_sensor`, token definido.
PostgreSQL, SeaweedFS, worker, InfluxDB local, MQTT e interface não foram recriados.

**Segurança:**

- O token só existe no `.env`, que é ignorado pelo Git. A busca no repositório não o encontrou em nenhum outro arquivo.
- Os logs da API não mencionam o token.
- **Problema:** o token foi colado no histórico do chat de desenvolvimento.
- **Solução recomendada:** B gera um token novo só de leitura, revoga este e A roda de novo `configurar_influx_remoto.py --gravar` + recriação da `auth-api`.

## 6. Como concluir (no computador A)

```powershell
# 1) Validar e gravar (o token é pedido sem eco; nada é escrito no InfluxDB de B)
python -B scripts/configurar_influx_remoto.py --url https://<host-b>.<tailnet>.ts.net --gravar
# 2) Testes B–F (leitura em B, API temporária com banco de prova; nada é escrito em B)
python -B scripts/validar_integracao_influx.py --minutos 15
# 3) Recriar só a API real (sem rebuild; volumes, worker e banco intactos)
docker compose --profile infra-v2 up -d --no-deps --force-recreate --wait auth-api
```

Swagger (`http://127.0.0.1:8001/docs` com o override local):

1. `POST /autenticacao/entrar` → copie `access_token` → **Authorize**.
2. `GET /api/sensores/leituras` com `inicio=2026-11-24T00:00:00-03:00` e `fim=2026-11-25T00:00:00-03:00`.
3. Esperado:
   - `origem: "remota"`;
   - leituras `campo: "temperature"` com `marcadores.sensor_id = "sensor-01"`;
   - `quantidade` maior que 0.

Os valores devem coincidir com a consulta direta da etapa 5 do script.

A interface web (`http://127.0.0.1:8080/sensores`) passa a mostrar a origem "Remota" sem nenhuma mudança.

## 7. Limitações e disponibilidade

- **Disponibilidade:** a fonte depende de o computador B estar ligado, na tailnet e com o InfluxDB ativo. Se não estiver, a API responde 503 `origem_indisponivel` ou 504 `tempo_externo_excedido` e não troca de fonte.
- **Tempo de resposta:** cada consulta atravessa a tailnet. O limite é de 10 s (`TEMPO_LIMITE_INFLUX_SEGUNDOS`).
- **Limite de leituras:** com o simulador a cada 5 s, um dia rende cerca de 17 mil pontos, acima do teto de 1000 (422 `limite_leituras_excedido`). Para períodos longos é preciso reduzir o intervalo, aumentar `LIMITE_LEITURAS` (até 10000) ou, numa etapa futura, agregar com `aggregateWindow`.
- **Unidades:** a tag `unidade` vem do simulador (`C`). `UNIDADES_INFLUX_CONFIRMADAS` continua `false` até a unidade ser confirmada.
- **Token:** o token fica no `.env` de A, como os demais segredos locais, e aparece em `docker inspect` do contêiner, assim como os outros tokens da API.

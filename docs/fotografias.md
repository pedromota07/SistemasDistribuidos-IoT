# Fotografias originais: envio, armazenamento e horário EXIF

A API recebe JPEG e PNG e preserva os bytes originais no SeaweedFS. O PostgreSQL mantém o horário de captura, o hash e o estado do armazenamento. Ao confirmar o upload, a API registra a tarefa assíncrona de [análise de imagens](analise_imagens.md) na mesma transação.

## Rotas

| Método e rota | Quem | Resultado |
| --- | --- | --- |
| `POST /api/fotografias` | `administrador` | 201 + `Location` (nova) ou 200 (repetição idempotente) com metadados |
| `GET /api/fotografias/{foto_id}` | `cliente` ou `administrador` | 200 com metadados; nunca chave S3, URL interna ou credencial |
| `GET /api/fotografias/{foto_id}/arquivo` | `cliente` ou `administrador` | 200 com os bytes originais, encaminhados pela API |

Política de leitura: qualquer pessoa autenticada com papel `cliente` ou
`administrador` lê qualquer fotografia (as fotos são do projeto, enviadas por
administradores). A autenticação ocorre antes da busca: quem não está
autenticado recebe 401 e não descobre se o `foto_id` existe.

### Envio

`multipart/form-data` com **uma** parte de arquivo chamada `arquivo`.
Cabeçalho opcional `Idempotency-Key` (8–128 caracteres `A-Z a-z 0-9 _ -`).

Cabeçalho opcional `X-Horario-Captura-Declarado`, **somente** para um quadro capturado pela
câmera na interface web (canvas → JPEG, sem EXIF): instante do quadro pelo relógio do aparelho,
em RFC 3339 com fuso explícito, por exemplo `2026-12-02T14:03:21.120-03:00`. O parser multipart
não muda (continua aceitando uma única parte `arquivo`, lida em blocos com limite de 8 MiB). Ver
[Horário declarado pelo navegador](#horário-declarado-pelo-navegador).

```bash
# TOKEN vem do login (/autenticacao/entrar) de um administrador; nunca versionar.
curl -s -X POST http://127.0.0.1:8000/api/fotografias \
  -H "Authorization: Bearer $TOKEN" \
  -H "Idempotency-Key: estufa-a-2026-01-01-001" \
  -F "arquivo=@foto.jpg;type=image/jpeg"

curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/fotografias/<foto_id>
curl -s -H "Authorization: Bearer $TOKEN" -o original.jpg http://127.0.0.1:8000/api/fotografias/<foto_id>/arquivo
```

Bruno (coleção ainda não versionada; equivalente):

```text
post { url: {{base}}/api/fotografias  body: multipartForm  auth: bearer }
auth:bearer { token: {{token_administrador}} }      # variável de ambiente local do Bruno, fora do Git
body:multipart-form { arquivo: @file(foto.jpg) }
```

Resposta (valores **fictícios**):

```json
{
  "foto_id": "6f1c2a7e-0000-4000-8000-000000000001",
  "usuario_id": "0b3d9c11-0000-4000-8000-000000000002",
  "mime": "image/jpeg",
  "tamanho_bytes": 2483021,
  "sha256": "9966c532af8daaf2d5db00df81b07e69586e73be39275c7a385b35f92afbe14c",
  "largura": 4032,
  "altura": 3024,
  "enviada_em": "2026-01-02T12:00:03.412000Z",
  "fonte_horario": "exif_com_fuso",
  "capturada_em_local": "2026-01-01T21:30:00.250000",
  "offset_captura": "-03:00",
  "capturada_em_utc": "2026-01-02T00:30:00.250000Z",
  "estado_armazenamento": "armazenado",
  "estado_analise": "pendente",
  "versao_objeto": null,
  "arquivo": "/api/fotografias/6f1c2a7e-0000-4000-8000-000000000001/arquivo"
}
```

Em uploads protegidos, `versao_objeto` contém o `VersionId` do original guardado. Para fotografias legadas, o campo é nulo.

O download responde com `Content-Type` validado, `Content-Disposition:
attachment; filename="<foto_id>.<ext>"`, `ETag` = SHA-256, `Repr-Digest`
(RFC 9530), `X-Content-Type-Options: nosniff`, `Content-Security-Policy:
default-src 'none'; sandbox` e `Cache-Control: no-store`.

## Validação do arquivo

| Regra | Limite/comportamento |
| --- | --- |
| Tamanho | Até **8 MiB** (8 388 608 bytes) por arquivo; corpo total até 8 MiB + 64 KiB |
| Leitura | Fluxo lido em blocos e interrompido ao ultrapassar o limite (413), mesmo sem `Content-Length` ou com valor falso |
| Formato | Pillow identifica pelos bytes: JPEG (inclui MPO de celulares) ou PNG; demais → 415 |
| Coerência | `Content-Type` da parte e extensão do nome, se informados, precisam corresponder aos bytes → senão 415 |
| Dimensões | Cada lado ≤ 12 000 px; total ≤ 40 MP; proporção ≤ 10:1; conferidas no cabeçalho **antes** de decodificar (proteção contra bomba de descompressão) → 422 |
| Integridade | `verify()` (estrutura/CRC) e `load()` (decodificação completa) → arquivo truncado ou corrompido → 422 |
| Preservação | Os bytes armazenados são exatamente os recebidos: sem redimensionar, recomprimir, reorientar ou remover EXIF |

O nome enviado nunca forma caminho local ou chave S3, e não é gravado nem
registrado em log. A chave é gerada pelo servidor:
`<PREFIXO_OBJETOS_FOTOGRAFIAS>/<usuario_id>/<foto_id>.<jpg|png>`.

Por que não `UploadFile`: o Starlette grava a parte de arquivo inteira em um
`SpooledTemporaryFile` (memória até 1 MiB, depois `/tmp`) antes de entregar à
rota, sem limite de tamanho para arquivos. O leitor próprio usa o parser
incremental do `python-multipart` sobre `request.stream()` e mantém no máximo
8 MiB em memória, compatível com o contêiner somente leitura.

## Horário de captura (EXIF)

Função isolada `horario_captura.extrair_horario_captura()`. Lê apenas
`DateTimeOriginal`, `OffsetTimeOriginal` e `SubSecTimeOriginal` do IFD Exif.

| `fonte_horario` | Quando | `capturada_em_local` | `offset_captura` | `capturada_em_utc` |
| --- | --- | --- | --- | --- |
| `exif_com_fuso` | Data válida e offset `±HH:MM` válido | horário civil | ex. `-03:00` | convertido para UTC |
| `exif_sem_fuso` | Data válida sem offset (ou offset ilegível/`-00:00`) | horário civil | `null` | **`null`** |
| `ausente` | Sem EXIF, sem a etiqueta ou valor “desconhecido” (espaços/zeros) | `null` | `null` | `null` |
| `invalido` | Data malformada/inexistente ou estrutura EXIF corrompida | `null` | `null` | `null` |
| `navegador_declarado` | Quadro da câmera da interface com `X-Horario-Captura-Declarado` válido (ver abaixo) | `null` | `null` | `null` |

- `enviada_em` é sempre o instante UTC de recebimento pelo servidor, em campo
  próprio. **Nunca é copiado para os campos de captura.**
- Sem offset, nada é presumido (nem UTC, nem Brasília).
- `DateTime` (modificação) e `DateTimeDigitized` (digitalização) não são
  tratados como captura. GPS, número de série, modelo, lente e outros dados
  pessoais não são lidos, gravados ou registrados. O arquivo original continua
  com seu EXIF, pois não é alterado.
- Frações além de microssegundos são truncadas; fração inválida é ignorada
  sem descartar a data.

### Horário declarado pelo navegador

Uma foto tirada pela câmera na interface é um JPEG gerado do canvas, **sem EXIF**. No instante em
que o quadro é copiado do vídeo, a interface registra o relógio do aparelho e o envia em
`X-Horario-Captura-Declarado`. A API trata esse valor como dado não confiável:

| Verificação | Resultado se falhar |
| --- | --- |
| RFC 3339 estrito: `AAAA-MM-DDTHH:MM:SS[.fração]` + `Z` ou `±HH:MM`, ASCII, até 40 caracteres | 422 `horario_declarado_invalido` |
| Fuso real: de `-12:00` a `+14:00`, minutos `00/15/30/45`; `-00:00` (fuso desconhecido) recusado | 422 `horario_declarado_invalido` |
| Plausibilidade: até 5 min no futuro e até 24 h antes do recebimento (`enviada_em`) | 422 `horario_declarado_implausivel` |
| O arquivo não pode ter horário EXIF (`exif_com_fuso`, `exif_sem_fuso` ou `invalido`) | 422 `horario_captura_contraditorio` |

Aceito, o registro fica com `fonte_horario = "navegador_declarado"`, `captura_declarada_utc`
(instante em UTC) e `offset_captura_declarada` (fuso informado; `Z` vira `+00:00`). Os campos
`capturada_em_*` continuam `null`: eles significam **somente** horário lido do arquivo. Sem o
cabeçalho, o comportamento é o anterior. Fotos da galeria do celular nunca recebem horário
declarado: `File.lastModified`, o horário de seleção e o de envio não são usados como captura.

**Correlação com sensores:** regida pela política temporal da Etapa 3 (seção abaixo). Fotos
`navegador_declarado` são correlacionadas somente com `CORRELACIONAR_HORARIO_NAVEGADOR=1` (padrão) e
sempre identificadas como `declarado_navegador`, nunca como horário verificado. Fotos
`exif_sem_fuso`, `ausente` ou `invalido` nunca são correlacionadas e aparecem à parte; `enviada_em`
nunca substitui o horário de captura.

## Associação ambiental persistida (Etapa 3)

Cada foto armazenada recebe, na mesma transação, uma linha em `app.associacoes_temporais`
(migração `009`). O serviço `sincronizador-metadados` (perfil Compose `metadados`) processa essa fila:

1. espera `captura + tolerância + estabilização` para que as leituras posteriores já existam;
2. lê as leituras **brutas** de temperatura, umidade e pressão em `captura ± tolerância` (credencial
   somente leitura do bucket `sensores`);
3. escolhe, por grandeza, a leitura de menor |Δt| até a tolerância (empate: a anterior; nulos ignorados;
   sem média ou interpolação) e guarda o snapshot no PostgreSQL (imutável);
4. grava o snapshot no **bucket de metadados** (`associacao_fotografia`, tags `foto_id`, `versao_politica`,
   `grandeza`) com a credencial **só de escrita**, lê de volta com a credencial **só de leitura**, confere e
   só então marca `sincronizado`. HTTP 204 não basta: sem a credencial de leitura a tarefa fica `pendente`
   com `leitura_confirmacao_nao_configurada` (os pontos reenviados têm a mesma identidade).

| Parâmetro | Padrão | Efeito |
| --- | --- | --- |
| `TOLERANCIA_ASSOCIACAO_SEGUNDOS` | 600 | Janela da leitura mais próxima |
| `CORRELACIONAR_HORARIO_NAVEGADOR` | 1 | Usa `navegador_declarado` (marcado `declarado_navegador`, nunca como verificado) |
| `ESPERA_ESTABILIZACAO_SEGUNDOS` | 60 | Atraso após `captura + tolerância` |

A versão da associação (`assoc-v1-t600-nav`) deriva desses valores: mudá-los cria outra versão, sem
apagar a anterior. Fotos `exif_sem_fuso`, `ausente` e `invalido` ficam `horario_nao_utilizavel`, sem leituras.
Falhas de sensores ou do InfluxDB deixam a linha `pendente` com `erro_codigo` e nova tentativa (30 s a 1 h);
a foto e o arquivo nunca são afetados. Consulta: `GET /api/fotografias/{id}/associacao-ambiental`
(`?verificar_influx=true` confere os pontos no bucket). Validação: `python -B scripts/validar_metadados_influx.py`.

**Ordem de implantação:** a API nova cria a linha da fila na transação do upload, portanto a migração
`009` precisa ser aplicada **antes** de reconstruir a `auth-api` (a API anterior funciona com o esquema
novo). O `sincronizador-metadados` só deve subir depois que o responsável pelo InfluxDB criar o bucket
de metadados e duas credenciais restritas a ele: uma só de escrita (`.secrets/influx-metadados-escrita`, apenas
o sincronizador) e outra só de leitura (`.secrets/influx-metadados-leitura`, sincronizador e API). Grave-as com
`python -B scripts/configurar_credenciais_metadados.py` (sem eco; confere por consulta que nenhuma lê o bucket
de sensores). O inicializador local cria os arquivos vazios para o Compose e preserva credenciais já
configuradas. A API pode iniciar enquanto o destino de metadados aguarda configuração.
Observação: o InfluxDB 2.x responde 404 (não 403) a consultas de um token sem leitura no bucket.

## Persistência e consistência

Tabela `app.fotografias` (migração `infra/postgres/migracoes/003_criar_fotografias.sql`):
`foto_id` (PK), `usuario_id` (FK `app.usuarios`), `chave_objeto` (única),
`mime`, `tamanho_bytes`, `sha256`, `largura`, `altura`, `enviada_em`,
`fonte_horario`, `capturada_em_local`, `offset_captura`, `capturada_em_utc`,
`captura_declarada_utc`, `offset_captura_declarada` (migração `008`),
`estado_armazenamento`, `erro_armazenamento`, `armazenado_em`,
`estado_analise`, `chave_idempotencia`, `criado_em`, `atualizado_em`.

Restrições no banco: chave no formato do servidor e coerente com `mime`;
combinação de campos de horário coerente com `fonte_horario` (incluindo
`fotografia_captura_declarada_consistente`, da migração `008`); `armazenado`
⇔ `armazenado_em`; `erro` ⇔ `erro_armazenamento`; `UNIQUE(usuario_id,
chave_idempotencia)`. O gatilho `proteger_fotografia` impede voltar de
`armazenado` para pendente e alterar metadados de origem.

Privilégios de `metadata_app`: `SELECT`, `INSERT` e `UPDATE` somente em
`estado_armazenamento`, `armazenado_em`, `erro_armazenamento`. Sem `DELETE`,
sem DDL, sem `UPDATE` em `estado_analise` (atualizado só pelo gatilho da tarefa de análise,
migração 004). A migração usa `metadata_admin`.

Fluxo entre PostgreSQL e SeaweedFS (não há transação distribuída):

```mermaid
sequenceDiagram
    participant A as Administrador
    participant API as auth-api
    participant P as PostgreSQL
    participant S as SeaweedFS (S3)
    A->>API: POST /api/fotografias (JWT + multipart)
    API->>API: valida bytes, SHA-256, EXIF
    API->>P: INSERT estado=reservado
    API->>S: PUT If-None-Match:* (identidade uploader)
    API->>S: GET: tamanho, metadados e SHA-256 dos bytes (identidade reader)
    API->>P: UPDATE estado=armazenado
    API-->>A: 201 + metadados
```

| Falha | Estado resultante | Recuperação |
| --- | --- | --- |
| Validação | Nada gravado | Corrigir arquivo |
| INSERT | Nada gravado (503) | Repetir |
| PUT/GET (S3 fora) | Linha `erro` (503, `foto_id` na resposta) | Repetir com a mesma `Idempotency-Key` |
| Objeto existente com outro conteúdo | Linha `erro`, objeto **não** sobrescrito (500) | Investigação manual |
| UPDATE final | Objeto íntegro, linha `reservado` (503 `registro_pendente`) | Repetir com a mesma chave, ou reconciliação |

Para reservas legadas, a reconciliação da API confirma o objeto no bucket original quando seus dados correspondem à reserva.

```powershell
docker compose --profile infra-v2 exec auth-api python -B -m auth_service.servico_fotografias
```

Para reservas protegidas com `registro_pendente`, use a [reconciliação por UUID](operacao_armazenamento.md#recuperação-de-reservas-protegidas).

Idempotência: mesma `Idempotency-Key` + mesmos bytes → mesma foto (200); mesma
chave + bytes diferentes → 409; mesma chave + mesmos bytes com outra informação
de horário (outro `X-Horario-Captura-Declarado`, ou cabeçalho presente/ausente
em relação ao primeiro envio) → 409, sem alterar o registro original; envios concorrentes com a mesma chave → uma
linha e um objeto. Sem chave, dois envios iguais geram duas fotos (não há
deduplicação automática por hash). Não há garantia “exactly once”.

## Erros

`detail` = `{codigo, mensagem, identificador_requisicao[, foto_id]}`.

| HTTP | `codigo` |
| --- | --- |
| 401 | Token ausente, inválido, expirado, de serviço, conta inativa (mensagem genérica) |
| 403 | Cliente tentando enviar |
| 404 | `fotografia_inexistente` |
| 409 | `idempotencia_conflitante`, `armazenamento_pendente` (download antes da confirmação) |
| 413 | `arquivo_grande` |
| 415 | `tipo_requisicao_invalido`, `formato_nao_suportado`, `formato_divergente` |
| 422 | `multipart_invalido`, `arquivo_vazio`, `imagem_corrompida`, `dimensoes_nao_permitidas`, `chave_idempotencia_invalida`, `envio_interrompido`, `horario_declarado_invalido`, `horario_declarado_implausivel`, `horario_captura_contraditorio`; UUID malformado |
| 500 | `inconsistencia_armazenamento`, `objeto_ausente`, `inconsistencia_interna` |
| 503 | `armazenamento_indisponivel`, `armazenamento_nao_configurado`, `registro_pendente`; banco indisponível |

O log registra só recurso, método, estado, duração e identificador; nunca token,
nome do arquivo, chave S3 ou mensagem do SDK/SQL.

## Configuração (somente nomes)

| Nome | Uso |
| --- | --- |
| `ENDPOINT_S3_FOTOGRAFIAS` | Gateway S3 interno (`http://seaweedfs:8333` na rede `infra-v2-net`) |
| `BUCKET_FOTOGRAFIAS` | Bucket legado privado (padrão `fotos-dev`) |
| `BUCKET_FOTOGRAFIAS_PROTEGIDAS` e `RETENCAO_FOTOGRAFIAS_DIAS` | Bucket protegido para novos uploads e prazo explícito da retenção |
| `PREFIXO_OBJETOS_FOTOGRAFIAS` | Prefixo das chaves (padrão `originais`) |
| Secret `seaweed_escrita_fotografias` | Identidade `uploader` com `Write` para o destino dos novos uploads |
| Secret `seaweed_leitura_fotografias` | Identidade `reader` com `Read` nos buckets lidos pela API |

Os dois secrets são gerados em `.secrets/` por
`python -B scripts/inicializar_ambiente_local.py`, a partir de
`SEAWEED_UPLOAD_*` e `SEAWEED_READ_*`; a identidade administrativa `bootstrap`
não é montada na API.

## Proteção e testes

No bucket protegido, a [migração 006](../infra/postgres/migracoes/006_referencias_versionadas_fotografias.sql) registra o bucket e o `VersionId` e impede a troca da referência confirmada. A API confirma tamanho, metadados, SHA-256 e retenção COMPLIANCE ativa após o PUT condicional. O download, a repetição idempotente e o worker usam a versão registrada. Fotografias legadas conservam `versao_objeto` nulo e são lidas no bucket original.

O Object Lock atua durante a retenção da versão. A [política do bucket](../infra/validation/politica_bucket_fotografias.py) complementa essa proteção. Em exclusões S3 em lote, a recusa aparece no resultado por item, inclusive quando a resposta HTTP é 200. O [guia de armazenamento](operacao_armazenamento.md) cobre a configuração, o backup e a recuperação.

Os testes da API cobrem validação de imagens, horário EXIF, idempotência e verificação do original. O [validador de integração](../scripts/validar_fotografias.py) usa PostgreSQL e SeaweedFS em um ambiente de teste.

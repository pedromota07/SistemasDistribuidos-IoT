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

- `enviada_em` é sempre o instante UTC de recebimento pelo servidor, em campo
  próprio. **Nunca é copiado para os campos de captura.**
- Sem offset, nada é presumido (nem UTC, nem Brasília).
- `DateTime` (modificação) e `DateTimeDigitized` (digitalização) não são
  tratados como captura. GPS, número de série, modelo, lente e outros dados
  pessoais não são lidos, gravados ou registrados. O arquivo original continua
  com seu EXIF, pois não é alterado.
- Frações além de microssegundos são truncadas; fração inválida é ignorada
  sem descartar a data.

**Correlação futura com sensores:** usar somente `capturada_em_utc`. Fotos
`exif_sem_fuso`, `ausente` ou `invalido` não entram silenciosamente num filtro
por captura; a consulta deverá listá-las à parte ou permitir, de forma explícita
e identificada na resposta, usar `enviada_em` como referência.

## Persistência e consistência

Tabela `app.fotografias` (migração `infra/postgres/migracoes/003_criar_fotografias.sql`):
`foto_id` (PK), `usuario_id` (FK `app.usuarios`), `chave_objeto` (única),
`mime`, `tamanho_bytes`, `sha256`, `largura`, `altura`, `enviada_em`,
`fonte_horario`, `capturada_em_local`, `offset_captura`, `capturada_em_utc`,
`estado_armazenamento`, `erro_armazenamento`, `armazenado_em`,
`estado_analise`, `chave_idempotencia`, `criado_em`, `atualizado_em`.

Restrições no banco: chave no formato do servidor e coerente com `mime`;
combinação de campos de horário coerente com `fonte_horario`; `armazenado`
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
chave + bytes diferentes → 409; envios concorrentes com a mesma chave → uma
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
| 422 | `multipart_invalido`, `arquivo_vazio`, `imagem_corrompida`, `dimensoes_nao_permitidas`, `chave_idempotencia_invalida`, `envio_interrompido`; UUID malformado |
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

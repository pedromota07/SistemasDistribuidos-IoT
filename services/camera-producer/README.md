# Serviço de câmera — SeaweedFS + MQTT

O `camera-producer` grava fotografias sintéticas ou arquivos JPEG/PNG num **bucket privado do SeaweedFS** e publica o evento de captura no Mosquitto **somente depois de validar os bytes armazenados**. O armazenamento MinIO não é utilizado.

## Fontes e limites

- `CAMERA_SOURCE=simulated`: cena JPEG sintética 640×360, com data e ID da câmera (não é a webcam física).
- `CAMERA_SOURCE=file`: lê um JPEG/PNG de `camera-input/` montado em `/input` somente leitura, com validação Pillow.
- Até 8 MiB por imagem. O horário do evento é o da captura/leitura e mantém UTC explícito.

## Configuração e privilégios

A câmera está no perfil Docker Compose **opt-in `camera`**, nas redes `sd-net` (MQTT) e `infra-v2-net` (SeaweedFS). A API permanece independente.

| Variável | Padrão | Finalidade |
| --- | --- | --- |
| `CAMERA_ID` | `camera-01` | ID da câmera |
| `CAMERA_SOURCE` | `simulated` | `simulated` ou `file` |
| `CAMERA_INTERVAL_SECONDS` | `15` | Intervalo entre capturas |
| `CAMERA_INPUT_FILE` | `/input/foto.jpg` | Caminho no contêiner |
| `CAMERA_BUCKET` | Bucket protegido se configurado; senão bucket legado do SeaweedFS | Destino da câmera |
| `BUCKET_FOTOGRAFIAS_PROTEGIDAS` | Vazio antes do corte | Exige `VersionId` real quando ativo |

A câmera recebe **somente** `seaweed_escrita_fotografias` (PUT) e `seaweed_leitura_fotografias` (GET/validação) via Docker secrets. Ela não recebe `seaweed_s3` administrativo nem credenciais PostgreSQL/JWT. Não configura buckets nem políticas. O bucket precisa existir e as permissões devem ser preparadas em uma implantação autorizada.

O upload usa `If-None-Match: *` para não sobrescrever a chave existente. Recuperação de PUT com resposta perdida só é aceita se os bytes, o tamanho, os metadados e a identidade do evento no objeto coincidirem. No bucket protegido, exige um `VersionId` real. **Quando uma versão diferente substitui a versão atual, a câmera não trata o GET atual como confirmação do evento**.

## Contrato MQTT

Tópico `cameras/<camera_id>/capturas`, QoS 1. Exemplo de evento:

```json
{
  "event_id": "b491eb99-0a3d-4f76-ab79-26b4d87cd975",
  "camera_id": "camera-01",
  "timestamp": "2026-11-16T13:12:01.003Z",
  "bucket": "fotos-dev",
  "object_key": "cameras/camera-01/2026/11/16/b491eb99-0a3d-4f76-ab79-26b4d87cd975.jpg",
  "content_type": "image/jpeg",
  "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "size_bytes": 13920,
  "source": "simulada"
}
```

`version_id` é campo **opcional**, adicionado quando o gateway informa a versão (obrigatório no modo protegido). O valor `sha256` do exemplo é ilustrativo; no evento real é calculado sobre os bytes. O consumidor de MQTT deve aceitar campos adicionais e deduplicar por `event_id`.

**Limite conhecido:** eventos de câmera não são automaticamente linhas da tabela `app.fotografias` nem geram tarefa YOLO/OCR. A API de upload e o worker continuam com o próprio fluxo transacional, com autenticação administrativa. Integrar eventos MQTT ao PostgreSQL é uma tarefa separada, não coberta pela retirada do MinIO.

## Validar sem mexer nos dados existentes

No repositório, para validar o contrato e a integração no projeto descartável:

```powershell
docker compose --profile infra-v2 --profile tools config --quiet
docker compose --profile tools build infra-validation
docker compose --profile tools run --rm --no-deps infra-validation
python -B scripts/test_camera_e2e.py --executar
```

O E2E cria um projeto Compose **novo**, com SeaweedFS e Mosquitto próprios e um bucket de laboratório com Object Lock COMPLIANCE de um dia, captura duas imagens sintéticas, verifica MQTT, VersionId real, integridade e acesso anônimo negado. **Os volumes do laboratório são preservados para auditoria** e os contêineres do teste são parados ao final. Não executa no projeto principal.

Para iniciar o serviço real depois da aprovação do corte:

```powershell
docker compose --profile infra-v2 --profile camera up -d --build --no-deps camera-producer
docker compose --profile infra-v2 --profile camera logs --tail=100 camera-producer
```

O exemplo com `--no-deps` pressupõe Mosquitto e SeaweedFS já saudáveis no mesmo projeto. **Não execute antes de confirmar o bucket e as permissões no computador anfitrião**. Interrompa a produção contínua quando não for necessária com `docker compose --profile camera stop camera-producer`. O perfil `camera` não inicia automaticamente ao subir apenas `infra-v2`, evitando ocupar o armazenamento protegido sem solicitação.

## Dados antigos e disponibilidade

A retirada dos serviços MinIO do novo Compose não apaga arquivos ou volumes MinIO antigos. **Nenhuma migração retroativa foi executada**. Antes de desligar uma implantação que possua fotos no MinIO, inventariar cada objeto, realizar backup e planejar cópia verificada para o SeaweedFS. Consulte `docs/retirada_minio.md`.

Se a câmera parar depois do upload e antes da publicação, o evento pode ficar órfão; se o MQTT confirmar em dúvida, uma publicação pode ser repetida. QoS 1 não equivale a exatamente uma vez. Não há fila local persistente para reemissão após reinício.

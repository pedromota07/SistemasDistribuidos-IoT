# Serviço de câmera — Etapa 4

O `camera-producer` produz uma imagem, armazena o conteúdo no bucket **privado** `fotos` do MinIO e, **somente depois do upload confirmado**, publica um evento JSON pelo MQTT com QoS 1 no tópico `cameras/<camera_id>/capturas`.

## Fontes de captura

- `CAMERA_SOURCE=simulated` (padrão): gera uma cena sintética JPEG de 640×360 pixels, com identificador e data/hora UTC na imagem. É uma simulação didática, **não uma fotografia de webcam**.
- `CAMERA_SOURCE=file`: lê uma fotografia JPEG ou PNG já existente em `camera-input/foto.jpg` no host. O diretório é montado somente para leitura em `/input` no container e está excluído do Git. Valida se o conteúdo é realmente uma imagem e limita a 8 MiB.

O acesso à webcam nativa do Windows não está implementado nesta etapa, pois o Docker Desktop não disponibiliza automaticamente a câmera física ao container. O módulo de captura pode ser substituído futuramente por uma integração com o hardware.

## Configuração

As variáveis opcionais do `.env` são:

| Variável | Padrão | Finalidade |
| --- | --- | --- |
| `CAMERA_ID` | `camera-01` | Identificador único da fonte |
| `CAMERA_SOURCE` | `simulated` | `simulated` ou `file` |
| `CAMERA_INTERVAL_SECONDS` | `15` | Pausa após publicação confirmada |
| `CAMERA_INPUT_FILE` | `/input/foto.jpg` | Caminho interno no container |

A alteração exige recriar o container: `docker compose up -d --force-recreate camera-producer`. Em modo `file`, coloque sua fotografia em `camera-input/foto.jpg` antes de iniciar. Para um PNG, configure também `CAMERA_INPUT_FILE=/input/foto.png` e coloque o arquivo correspondente na pasta `camera-input`. **Não envie fotografias reais ao GitHub**.

## Contrato de evento

Exemplo ilustrativo:

```json
{
  "event_id": "b491eb99-0a3d-4f76-ab79-26b4d87cd975",
  "camera_id": "camera-01",
  "timestamp": "2026-11-16T13:12:01.003Z",
  "bucket": "fotos",
  "object_key": "cameras/camera-01/2026/11/16/b491eb99-0a3d-4f76-ab79-26b4d87cd975.jpg",
  "content_type": "image/jpeg",
  "sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "size_bytes": 13920,
  "source": "simulada"
}
```

O evento real contém SHA-256 hexadecimal de 64 caracteres e tamanho exato. O `timestamp` representa o instante da **captura** em UTC, não o horário do upload ou do recebimento MQTT. O caminho contém câmera, data e UUID, permitindo rastrear a fotografia sem expor o conteúdo publicamente. O `event_id` e o `sha256` permitem verificar integridade e deduplicar eventos em módulos futuros.

## Executar e testar

Na raiz:

```powershell
docker compose up -d --build camera-producer
docker compose logs -f camera-producer
docker compose exec mosquitto mosquitto_sub -h localhost -t 'cameras/+/capturas' -v -C 2
docker compose exec -T camera-producer python -m unittest discover -s tests -v
python -u scripts/test_camera_e2e.py --persistence
```

O teste integrado inicia **câmeras temporárias com identificadores exclusivos**, sem alterar a câmera principal. Ele recebe duas mensagens JPEG sintéticas e uma mensagem PNG obtida de um arquivo de teste local, recupera os bytes armazenados no MinIO, compara SHA-256, tamanho e tipo MIME e verifica HTTP 403 para acessos anônimos. Com `--persistence`, reinicia o MinIO e executa novamente `minio-init`. Ao encerrar, remove apenas os prefixos S3 criados para os testes e o PNG temporário; **nunca remove objetos da câmera principal**.

Para interromper a geração contínua e evitar acúmulo no volume: `docker compose stop camera-producer`.

## Consistência e segurança

- O upload S3 é feito antes do anúncio MQTT. Se houver falha temporária de MinIO, o mesmo conteúdo e chave serão reenviados após espera crescente; se houver falha MQTT, o mesmo evento será publicado novamente.
- O MinIO usa os mecanismos de acesso privado do bucket, sem concessão de ACL pública. O serviço não expõe portas e roda sem privilégios de root.
- **Limite conhecido:** em caso de encerramento do processo após upload e antes do anúncio MQTT, pode existir um objeto sem evento correspondente (*órfão*). Não há fila persistente para retomar essa publicação após reinício. Essa melhoria poderá ser feita se o escopo da disciplina exigir garantias mais fortes.
- Nesta etapa, o produtor utiliza temporariamente as credenciais administrativas do MinIO do `.env` local. Antes de uso externo, criar uma conta S3 dedicada, com permissão somente de escrita no prefixo necessário, e manter as credenciais fora do Git.
- O módulo não implementa reconhecimento de imagem, YOLO, Tesseract, detecção de objetos ou correlação temporal; são etapas posteriores.

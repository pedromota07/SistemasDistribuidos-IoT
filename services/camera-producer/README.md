# Produtor de câmera — SeaweedFS e MQTT

A câmera gera cenas JPEG sintéticas (`CAMERA_SOURCE=simulated`) ou lê arquivos JPEG/PNG de `camera-input/` (`CAMERA_SOURCE=file`). As fotografias, limitadas a 8 MiB, são gravadas no **SeaweedFS privado** e só depois anunciadas no MQTT, tópico `cameras/<camera_id>/capturas`, QoS 1.

## Segurança

O produtor tem identidades S3 distintas de escrita e leitura, sem acesso administrativo. Faz `PUT If-None-Match: *`, verifica bytes e SHA-256 após escrita, exige `VersionId` em bucket protegido e recusa concluir upload divergente. O bucket e a retenção devem estar previamente configurados; a câmera não os cria.

## Iniciar intencionalmente

O serviço está no perfil opt-in `camera`, para não acumular objetos durante o início comum da infraestrutura. Após confirmar Mosquitto, SeaweedFS, bucket, segredos e espaço:

```powershell
docker compose --profile infra-v2 --profile camera up -d --build --no-deps camera-producer
docker compose --profile camera logs --tail=100 camera-producer
docker compose --profile camera stop camera-producer
```

Configurações: `CAMERA_ID`, `CAMERA_SOURCE`, `CAMERA_INTERVAL_SECONDS`, `CAMERA_INPUT_FILE`, bucket SeaweedFS e perfil de segurança conforme o Compose.

## Validar em isolamento

```powershell
docker compose --profile tools build infra-validation
docker compose --profile tools run --rm --no-deps infra-validation
python -B scripts/test_camera_e2e.py --executar
```

O E2E cria outro projeto Docker, gera duas fotos sintéticas, verifica mensagem MQTT, `VersionId`, SHA-256 e leitura anônima negada; preserva volumes do ensaio.

## Limite atual

Eventos MQTT não criam linhas em `app.fotografias` nem tarefas YOLO/OCR. O produtor pode deixar um objeto sem anúncio se encerrar entre o upload e a publicação; QoS 1 permite repetição. A integração transacional com o backend é trabalho separado.

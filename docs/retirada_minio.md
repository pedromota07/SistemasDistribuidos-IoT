# Retirada do MinIO — mudança de código, não exclusão de dados

## Situação e alcance

O Compose novo não contém os serviços `minio` e `minio-init`; o produtor de câmera (perfil opt-in `camera`) passa a enviar imagens diretamente ao **SeaweedFS**, usando duas credenciais S3 limitadas (escrita e leitura). Sensores, InfluxDB local, Mosquitto, FastAPI, PostgreSQL e YOLO/Tesseract permanecem.

Essa alteração de código **não transporta os objetos já existentes no MinIO**. O volume `<projeto>_minio_data` permanece no Docker se já existir. Retirar sua declaração do Compose não é autorização para excluí-lo.

O consumidor de eventos de câmera recebe o mesmo tópico `cameras/<camera_id>/capturas` e os mesmos campos obrigatórios, mas o campo `bucket` muda para o SeaweedFS e `version_id` pode ser acrescentado. Produtores em bucket protegido exigem `VersionId` não nulo.

**Limite:** fotos enviadas pelo produtor e publicadas via MQTT não se tornam, por isso, fotografias registradas no PostgreSQL ou analisadas pelo worker. A API continua responsável pelo seu próprio upload autenticado/transacional. Não existe sincronização automática do evento de câmera com `app.fotografias`.

## Preparação de infraestrutura antes de ligar a câmera

1. Confirmar qual computador hospeda dados reais e qual projeto Compose ele usa. No levantamento local de 23/11/2026, o banco de testes estava vazio; o anfitrião do Hugo não foi inventariado.
2. Inventariar `<projeto>_minio_data`, buckets, nomes das chaves, tamanho, número de objetos e SHA-256 da origem. Não publicar o inventário de fotografias privadas.
3. Fazer backup consistente de MinIO legado, PostgreSQL e SeaweedFS; testar restauração em volumes novos, separados do anfitrião.
4. Preparar e conferir o bucket SeaweedFS de destino e a política de acesso, com capacidade suficiente. Para o bucket protegido, aplicar antes a implantação aprovada da migração 006/Object Lock/retenção. Não reproduzir automaticamente o prazo de 3 dias dos testes.
5. Conferir as credenciais `seaweed_escrita_fotografias` e `seaweed_leitura_fotografias` no anfitrião sem imprimi-las; no modo protegido, ambas devem alcançar o bucket correto.
6. Parar ordenadamente o produtor de câmera antigo, evitando capturas novas durante a troca. Não usar `down -v`, `--remove-orphans` ou `prune`.
7. Atualizar os arquivos de código via Git e reconstruir apenas `camera-producer` após verificar que Mosquitto e SeaweedFS estão saudáveis. Se houver rollback, reativar a versão anterior somente com um plano explícito de recuperação dos objetos.
8. Gerar **uma captura sintética de canário**, conferir o evento QoS 1, baixar o objeto com a identidade `reader`, validar SHA-256, MIME, bytes e `VersionId` se aplicável. Parar o produtor e conferir ausência de objetos anônimos.
9. Manter o volume MinIO antigo preservado até a cópia retroativa ser inventariada, autorizada, validada e recuperável.

## Cópia retroativa (pendente de autorização)

A migração de objetos antigos deve ser uma ferramenta executada **fora do fluxo normal da câmera**, com acesso somente leitura à origem. Procedimento proposto, sem execução automática:

- Para cada chave antiga em `fotos`, registrar bucket, chave, bytes, tipo, SHA-256, tamanho e evento de câmera correlato (se existir). Tratar órfãos, duplicações e inconsistências separadamente.
- Copiar os bytes para uma chave única no novo bucket do SeaweedFS, sem sobrescrita (`If-None-Match: *`).
- Recuperar o `VersionId` original, reler essa versão e validar SHA-256 e retenção quando o destino tiver Object Lock.
- Gerar manifesto de mapeamento `origem (bucket/chave) → destino (bucket/chave/VersionId)` com identificadores de evento, hash e estado de migração; preservar em área privada, fora do Git.
- Não reescrever mensagens MQTT históricas e não inserir linhas em `app.fotografias` fingindo que o upload passou pelo fluxo administrativo. Uma importação formal para PostgreSQL exigiria um contrato e uma transação próprios.
- Após validação por amostragem e recuperação em clone, obter autorização separada para desativar definitivamente a instância MinIO antiga. **Nunca excluir volumes antigos automaticamente.**

## GitHub e atualização de outros computadores

A branch de migração da câmera é `feat/camera-seaweedfs-sem-minio`, construída sobre `feat/fotografias-protegidas-ocr-v3`. A primeira PR deve ser revisada antes da segunda. `git pull` baixa os arquivos, mas não recria contêineres, não altera buckets existentes, não aplica migrações e não transporta fotografias/segredos.

Em ambiente novo, `scripts/init_env.py` não gera mais credenciais MinIO. Em ambiente antigo, variáveis `MINIO_*` eventualmente existentes em `.env` podem ser deixadas intactas até uma limpeza de configuração aprovada: o Compose novo não precisa delas.

## Testes

- Unitários e mocks: `docker compose --profile tools build infra-validation` e `docker compose --profile tools run --rm --no-deps infra-validation`.
- Prova integrada independente: `python -B scripts/test_camera_e2e.py --executar` cria um projeto Docker próprio com Mosquitto e SeaweedFS, sem o MinIO.
- A prova não usa o banco do Hugo nem a implantação principal, deixa os volumes de laboratório preservados e interrompe os serviços de teste.
- Auditoria de estado sem alteração: `python -B scripts/test_infra.py`.

A configuração/código novo é uma alteração **de fonte**, não uma autorização para implantação imediata no anfitrião com dados reais.

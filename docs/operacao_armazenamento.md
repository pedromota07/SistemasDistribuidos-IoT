# SeaweedFS — armazenamento e preservação de dados

## Estado atual

SeaweedFS é o **único serviço de objetos definido no Compose atual**. O produtor de câmera e a API usam suas credenciais S3 limitadas; a API ainda coordena reservas e tarefas por PostgreSQL.

A definição do Compose não apaga volumes Docker que tenham sido criados antes. Se um anfitrião tiver objetos de uma implantação anterior, **não desativar nem excluir seu volume sem inventário, backup e conferência de integridade**. A cópia de fotografias legadas exige inventário e migração próprios.

## Segurança das fotografias

No bucket protegido, habilitar versionamento e Object Lock COMPLIANCE **na criação do bucket**, com retenção aprovada. O upload deve usar PUT condicional. Após confirmação, o banco registra `bucket`, `VersionId`, tamanho, SHA-256 e tarefa em transação. A API e o worker leem aquela versão específica; um GET sem `VersionId` não oferece a mesma garantia.

Durante a retenção, Object Lock protege a versão contra exclusão nas operações ensaiadas, mas não substitui backup nem impede a existência de versões mais recentes. Nunca copiar o prazo de retenção curto de laboratório para um anfitrião sem revisão de capacidade.

## Desenvolvimento local

Em um ambiente novo com os padrões do README, use a sonda abaixo para criar o bucket privado `fotos-dev` se estiver ausente. Ela grava um objeto sintético e um registro de teste. O comando é para o ambiente de desenvolvimento descartável.

```powershell
docker compose --profile tools run --rm --build --no-deps infra-validation python -B scripts/testar_armazenamento.py write --run-id ([guid]::NewGuid().ToString())
docker compose --profile infra-v2 up -d --build --no-deps --wait analise-imagens
```

Para ensaiar o fluxo versionado, use um ambiente novo com as variáveis abaixo definidas antes de gerar os secrets. Ao preparar `.env` a partir de `.env.example`, troque os valores de exemplo de `AUTH_CLIENT_SECRET`, `AUTH_JWT_SECRET`, `INFLUXDB_PASSWORD` e `INFLUXDB_ADMIN_TOKEN` por segredos privados fortes. Em seguida, escolha um nome novo em `BUCKET_FOTOGRAFIAS_PROTEGIDAS`, preencha `RETENCAO_FOTOGRAFIAS_DIAS` e dimensione `SEAWEEDFS_VOLUME_MAX` para as coleções do ambiente. [Variáveis de exemplo](../.env.example).

Com PostgreSQL e SeaweedFS ativos, rode a manutenção no projeto de desenvolvimento. O comando prepara e confere o bucket protegido e sua política.

```powershell
docker compose --profile tools run --rm --build --no-deps manutencao-fotografias preparar
docker compose --profile infra-v2 up -d --build --no-deps --wait auth-api analise-imagens
```

Prepare o destino protegido antes de enviar fotografias. Para a avaliação do OCR, mantenha `OCR_SEM_DETECCAO=0` com a mesma configuração na API e no worker. [Versões e funcionamento do OCR](analise_imagens.md#versões-e-reprocessamento).

## Implantação

1. Inspecionar somente leitura: imagens Docker, volumes existentes, buckets, chaves e quantidade de objetos; identificar o host que possui dados reais.
2. Dimensionar espaço, limites de volumes e retenção. O laboratório local não dimensiona o host de outro integrante.
3. Fazer backup consistente de PostgreSQL/SeaweedFS e testar restauração isolada.
4. Combine a janela com a equipe. Preserve o bucket legado, aplique a migração SQL 006 e verifique o bucket novo com `manutencao-fotografias verificar`. Restrinja `uploader` à escrita no destino e `reader` à leitura dos buckets usados pela API. Configure API e worker com o mesmo modo de OCR.
5. Validar uma nova foto sintética end-to-end; confirmar SHA-256/VersionId no banco e nos leitores.
6. Para fotos antigas, somente após autorização: inventariar fonte, copiar com nova chave sem sobrescrita, confirmar SHA-256 e registrar manifesto privado origem/destino/VersionId. Nunca apagar a fonte antes de provar restauração.

## Recuperação de reservas protegidas

Quando o objeto existe e a confirmação no banco falhou, o reenvio idempotente pode retornar `503 registro_pendente`. Execute a manutenção com o UUID da reserva no projeto Compose da instalação.

```powershell
docker compose --profile tools run --rm --no-deps manutencao-fotografias reconciliar UUID_DA_FOTO
```

A manutenção valida a chave exata, metadados, bytes, SHA-256 e retenção. A busca é limitada a dez páginas de versões. A confirmação exige uma única versão compatível e enfileira a análise na mesma transação. Busca inconclusiva ou mais de uma candidata mantém a reserva em aberto. A credencial administrativa é exclusiva do contêiner de manutenção.

## Câmera

A câmera está em perfil opt-in `camera`. Ela envia S3, verifica os bytes e publica `cameras/<camera_id>/capturas` no MQTT QoS 1. A mensagem inclui `version_id` quando o bucket é versionado. O evento da câmera não gera automaticamente registro de usuário ou tarefa YOLO/OCR.

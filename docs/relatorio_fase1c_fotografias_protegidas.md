# Fase 1C — Object Lock e VersionId das fotografias

Trabalho local sobre o estado da Fase 1, com base em `dfeead4`. O ambiente de teste foi o projeto Docker `fase1capi20261123`, com SeaweedFS 4.54, PostgreSQL 17, FastAPI e worker reais. Os secrets e volumes do laboratório foram criados separadamente.

**FASE 1C APROVADA** no ambiente isolado.

## Implementação

- A migração `006_referencias_versionadas_fotografias.sql` adiciona `bucket_objeto` e `versao_objeto`. As linhas legadas conservam os dois campos nulos. Uma reserva protegida fixa o bucket. O banco exige um ID de versão válido para concluir essa reserva e impede a troca posterior da referência. O worker recebeu leitura das duas colunas.
- O upload continua usando `If-None-Match: *`. Em modo protegido, captura o `VersionId` devolvido pelo PUT e confirma essa versão com tamanho, metadados, SHA-256 dos bytes e retenção `COMPLIANCE` ativa pelo prazo configurado. A resposta da API inclui `versao_objeto`, com valor nulo para fotografias legadas.
- A confirmação grava a versão e enfileira a análise na mesma transação. A repetição idempotente de uma foto concluída confere a versão já registrada. API e worker usam esse ID nas leituras protegidas e validam o SHA-256. O GET por chave continua atendendo as linhas legadas no bucket configurado para elas.
- Se o PUT já tiver ocorrido e a reserva ainda estiver sem versão no banco, a repetição devolve 503 `registro_pendente`. A ferramenta de manutenção lista as versões da chave exata e aceita uma única candidata com referência, metadados, bytes e retenção válidos. A escolha ambígua deixa a reserva em aberto. O comando exige um UUID e usa a credencial administrativa apenas no contêiner de manutenção.
- Com as duas variáveis de proteção ausentes, a API funciona em modo legado. A implantação protegida exige `BUCKET_FOTOGRAFIAS_PROTEGIDAS` e `RETENCAO_FOTOGRAFIAS_DIAS` explícitos. O worker lê a referência por fotografia e conserva a configuração legada para linhas sem referência.

## Arquivos modificados nesta fase

| Área | Arquivos |
| --- | --- |
| Configuração | `.env.example`, `docker-compose.yml`, `scripts/inicializar_ambiente_local.py` |
| Migração nova | `infra/postgres/migracoes/006_referencias_versionadas_fotografias.sql` |
| Manutenção | `infra/validation/manutencao_fotografias.py` |
| API | `services/auth-api/auth_service/{armazenamento_fotografias,fotografias,repositorio_fotografias,servico_fotografias}.py` |
| Worker | `services/analise-imagens/analise_imagens/{leitor_fotografias,repositorio_analises}.py` |
| Testes | `services/auth-api/tests/test_fotografias.py`, `services/analise-imagens/tests/test_leitor_e_configuracao.py`, `tests/test_configuracao_infraestrutura.py`, `infra/validation/{test_integracao_analises,test_integracao_fotografias}.py` |
| Documentação | Este relatório |

## Testes e segurança

| Prova | Resultado |
| --- | --- |
| Suítes unitárias | 104 da API, 68 do worker e 31 da configuração aprovados |
| Provisionamento | Bucket descartável criado e verificado com versionamento ativo, retenção `COMPLIANCE` de **três dias** e política de exclusão. Prazo ausente e configuração divergente foram recusados. Repetir `preparar` confirmou a configuração |
| Migração e legado | Foi criada uma fotografia legada com 002–005. A migração 006 foi aplicada depois. A API devolveu os bytes originais e versão nula, com data de armazenamento preservada e zero tarefas para essa foto |
| Upload e banco | HTTP 201 devolveu um `VersionId` real. O PostgreSQL gravou o mesmo ID e uma tarefa. A tentativa de trocar esse ID no banco foi recusada |
| PUT direto | O GET comum do SeaweedFS passou a entregar outros bytes do mesmo tamanho. Via API, o download e o replay idempotente mantiveram o original, o SHA-256 e a referência registrados |
| Exclusão | DELETE da versão protegida pelo `uploader` retornou 403. O lote retornou HTTP 200 com `AccessDenied` no item. O GET da versão original continuou íntegro |
| Falha SQL | Uma falha injetada no INSERT da tarefa reverteu a confirmação inteira. A reserva ficou sem versão e sem tarefa. O replay devolveu 503. A manutenção recuperou a versão original, apesar de já existir versão mais recente com metadados que alegavam o SHA-256 original. Repetir a manutenção manteve uma só tarefa |
| Ambiguidade | Duas versões com bytes e metadados válidos para a mesma reserva foram recusadas. A referência continuou nula e nenhuma tarefa foi criada |
| Worker e OCR | A versão `yolov8s-coco-tesseract-v3-ocr-det` detectou `cup` e retornou `CASA` nas duas fotos cujas versões mais recentes já haviam sido substituídas. Uma tarefa seletiva em `yolov8s-coco-tesseract-v3-ocr-sempre` também retornou `CASA` e foi lida pela consulta versionada da API |
| SHA-256 divergente | Uma foto sintética com a versão correta e SHA-256 divergente foi recusada pela API e pelo worker. A tarefa terminou com `objeto_divergente` e sem resultado de inferência |

A execução intermediária revelou dois problemas. O limite original de oito volumes deixou a coleção protegida sem capacidade, causando HTTP 503. O limite agora é configurável e a repetição do teste usou 24 apenas no laboratório, preservando seus volumes. A comparação inicial do prazo também rejeitou um upload legítimo porque o SeaweedFS começou a retenção antes de publicar `LastModified`. A verificação usa o horário de recebimento gravado antes do PUT e confirma que a retenção ainda está ativa.

[Evidência HTTP, PostgreSQL e worker](../.local/fase1c-20261123/prova/evidencia-fluxo.json). [Consulta do OCR alternativo](../.local/fase1c-20261123/prova/evidencia-ocr-alternativo.json). [Log da prova HTTP](../.local/fase1c-20261123/prova-http.log). [Conferência de integridade do workspace](../.local/fase1c-20261123/integridade.json).

## Implantação posterior, após autorização

1. Preserve `BUCKET_FOTOGRAFIAS` como o nome do bucket legado. Escolha um nome novo em `BUCKET_FOTOGRAFIAS_PROTEGIDAS` e defina `RETENCAO_FOTOGRAFIAS_DIAS` com o número inteiro positivo aprovado. Dimensione `SEAWEEDFS_VOLUME_MAX` para as duas coleções e para o volume de fotos retidas. Os valores de laboratório serviram apenas à prova.
2. Preserve as credenciais e ajuste a configuração S3 revisada para que `uploader` tenha `Write` no destino protegido e `reader` leia o legado e o protegido. O `bootstrap` utiliza `Admin`, `Read` e `List` no destino novo. O inicializador gera essa matriz em instalação nova e recusa sobrescrever secrets divergentes. Em instalação existente, revise e aplique a configuração separadamente após autorização. Caso seja necessário recriar o contêiner SeaweedFS para carregar a configuração, use o mesmo projeto Compose e preserve os volumes.
3. Construa as imagens e prepare o bucket **novo**. O comando recusa um destino com configuração divergente. Use os mesmos argumentos de projeto e arquivos Compose do anfitrião em todas as chamadas.

```powershell
docker compose --profile tools build manutencao-fotografias migracao-usuarios
docker compose --profile infra-v2 build auth-api analise-imagens
docker compose --profile tools run --rm --no-deps manutencao-fotografias preparar
docker compose --profile tools run --rm --no-deps manutencao-fotografias verificar
docker compose --profile tools run --rm --no-deps migracao-usuarios
```

4. Com a migração conferida, recrie a API e o worker com as configurações alinhadas. Mantenha `RECONCILIAR_TAREFAS_ANALISE=0` para conservar o processamento seletivo. Valide um upload descartável, seu download, o SHA-256 e a análise pelo UUID antes de liberar novos uploads.

```powershell
docker compose --profile infra-v2 up -d --no-deps --no-build --wait auth-api analise-imagens
```

5. Para recuperar uma reserva específica com `registro_pendente`, confirme seu UUID e execute:

```powershell
docker compose --profile tools run --rm --no-deps manutencao-fotografias reconciliar UUID_DA_FOTO
```

## Limites

A sonda cobriu operações S3 durante a retenção ativa. O GET comum ainda pode apontar para outra versão. A aplicação permanece vinculada ao ID registrado. A recuperação faz uma busca limitada a dez páginas de versões para a chave da reserva. Uma busca inconclusiva mantém a referência em aberto. Após expirar a retenção, a política de exclusão precisa continuar vigente. Perda física dos volumes e expiração da retenção ficaram fora da prova.

As fotos legadas persistem no bucket original e conservam o fluxo de leitura anterior. A proteção retroativa delas exigirá uma operação separada e autorizada. As migrações 002–005, o HEAD, o `.env` e os `.secrets` principais tiveram os hashes conferidos. A execução usou os volumes e buckets da cópia de teste.

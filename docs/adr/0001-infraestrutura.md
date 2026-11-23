# ADR 0001 — PostgreSQL e SeaweedFS

**Status:** adotada no código do projeto.

## Decisão

Usar PostgreSQL 17 para contas, fotografias, tarefas, estados e resultados; SeaweedFS 4.54 como armazenamento privado dos bytes originais. A API e o worker acessam o armazenamento por credenciais S3 separadas.

A fila de análise é persistida no PostgreSQL e usa reservas/locks de linha. Não é necessário adicionar outro broker de tarefas além do Mosquitto já usado na telemetria.

## Integridade e retenção

O upload da API usa chave única e PUT condicional, confirma os bytes por SHA-256 e grava referência ao `VersionId` recebido no banco. O worker e a leitura HTTP usam essa referência para recuperar o original. Um bucket novo pode usar versionamento, Object Lock COMPLIANCE e política que nega exclusão durante retenção.

A disponibilidade dessa proteção em cada anfitrião só é confirmada após criação e validação do bucket, migração SQL apropriada, backup restaurável e testes reais. Bloqueio de exclusão não impede que uma nova versão se torne a mais recente; por isso o `VersionId` registrado é indispensável.

## Limites

Um único contêiner SeaweedFS, um PostgreSQL e volumes locais não constituem alta disponibilidade. Planejamento de capacidade e restauração efetiva são pré-condições de implantação persistente. Segredos não são versionados nem impressos.

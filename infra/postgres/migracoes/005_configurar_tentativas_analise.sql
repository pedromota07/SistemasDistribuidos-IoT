-- Permite definir o limite na criação, sem alterar tarefas que já existem.
-- Migrações já aplicadas permanecem intactas para preservar seus checksums.
GRANT INSERT (maximo_tentativas) ON app.tarefas_analise TO metadata_app, metadata_worker;

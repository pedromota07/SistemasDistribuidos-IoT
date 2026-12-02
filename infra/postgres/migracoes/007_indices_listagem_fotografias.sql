-- Índices para a listagem paginada por cursor (GET /api/fotografias) e para o histórico integrado.
-- Somente índices: nenhuma coluna, dado ou permissão alterados.
CREATE INDEX IF NOT EXISTS fotografias_listagem_envio ON app.fotografias (enviada_em DESC, foto_id DESC);
CREATE INDEX IF NOT EXISTS fotografias_listagem_captura ON app.fotografias (capturada_em_utc DESC, foto_id DESC)
    WHERE capturada_em_utc IS NOT NULL;
CREATE INDEX IF NOT EXISTS tarefas_analise_por_foto ON app.tarefas_analise (foto_id, criado_em DESC);
CREATE INDEX IF NOT EXISTS usuarios_listagem ON app.usuarios (criado_em, identificador);

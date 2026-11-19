-- Migração aditiva: metadados das fotografias originais guardadas no SeaweedFS.
-- Executada explicitamente pela conta metadata_admin (auth_service.migracoes), nunca pelo initdb.
CREATE TABLE app.fotografias (
    foto_id uuid PRIMARY KEY,
    usuario_id uuid NOT NULL REFERENCES app.usuarios(identificador),
    chave_objeto text NOT NULL UNIQUE,
    mime text NOT NULL CHECK (mime IN ('image/jpeg', 'image/png')),
    tamanho_bytes integer NOT NULL CHECK (tamanho_bytes BETWEEN 1 AND 8388608),
    sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    largura integer NOT NULL CHECK (largura > 0),
    altura integer NOT NULL CHECK (altura > 0),
    -- Instante de recebimento pelo servidor (UTC). Não é horário de captura.
    enviada_em timestamptz NOT NULL,
    -- Origem do horário de captura e seus três componentes, todos opcionais.
    fonte_horario text NOT NULL CHECK (fonte_horario IN ('exif_com_fuso', 'exif_sem_fuso', 'ausente', 'invalido')),
    capturada_em_local timestamp(6) without time zone,
    offset_captura text CHECK (offset_captura ~ '^[+-][0-9]{2}:[0-9]{2}$'),
    capturada_em_utc timestamptz,
    estado_armazenamento text NOT NULL DEFAULT 'reservado'
        CHECK (estado_armazenamento IN ('reservado', 'armazenado', 'erro')),
    erro_armazenamento text CHECK (erro_armazenamento ~ '^[a-z_]{1,64}$'),
    armazenado_em timestamptz,
    -- Estado futuro da análise (YOLO/OCR ainda não existem). 'pendente' NÃO significa analisada.
    estado_analise text NOT NULL DEFAULT 'pendente'
        CHECK (estado_analise IN ('pendente', 'processando', 'concluido', 'erro')),
    chave_idempotencia text CHECK (chave_idempotencia ~ '^[A-Za-z0-9_-]{8,128}$'),
    criado_em timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (usuario_id, chave_idempotencia),
    -- Chave controlada pelo servidor: <prefixo>/<usuario_id>/<foto_id>.<ext>
    CHECK (chave_objeto ~ ('^[a-z0-9][a-z0-9/-]*/' || usuario_id::text || '/' || foto_id::text || '[.](jpg|png)$')),
    CHECK ((mime = 'image/jpeg') = (chave_objeto LIKE '%.jpg')),
    CHECK (CASE fonte_horario
        WHEN 'exif_com_fuso' THEN capturada_em_local IS NOT NULL AND offset_captura IS NOT NULL AND capturada_em_utc IS NOT NULL
        WHEN 'exif_sem_fuso' THEN capturada_em_local IS NOT NULL AND offset_captura IS NULL AND capturada_em_utc IS NULL
        ELSE capturada_em_local IS NULL AND offset_captura IS NULL AND capturada_em_utc IS NULL END),
    CHECK ((estado_armazenamento = 'armazenado') = (armazenado_em IS NOT NULL)),
    CHECK ((estado_armazenamento = 'erro') = (erro_armazenamento IS NOT NULL))
);

CREATE INDEX fotografias_pendentes ON app.fotografias (criado_em)
    WHERE estado_armazenamento <> 'armazenado';

CREATE FUNCTION app.proteger_fotografia() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.estado_armazenamento = 'armazenado' AND NEW.estado_armazenamento <> 'armazenado' THEN
        RAISE EXCEPTION 'Fotografia armazenada não volta a estado pendente.';
    END IF;
    IF (NEW.foto_id, NEW.usuario_id, NEW.chave_objeto, NEW.mime, NEW.tamanho_bytes, NEW.sha256,
        NEW.enviada_em, NEW.fonte_horario, NEW.capturada_em_local, NEW.offset_captura, NEW.capturada_em_utc)
       IS DISTINCT FROM
       (OLD.foto_id, OLD.usuario_id, OLD.chave_objeto, OLD.mime, OLD.tamanho_bytes, OLD.sha256,
        OLD.enviada_em, OLD.fonte_horario, OLD.capturada_em_local, OLD.offset_captura, OLD.capturada_em_utc) THEN
        RAISE EXCEPTION 'Metadados de origem da fotografia são imutáveis.';
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER proteger_fotografia BEFORE UPDATE ON app.fotografias
FOR EACH ROW EXECUTE FUNCTION app.proteger_fotografia();

-- Privilégio mínimo: sem DELETE, sem DDL, UPDATE só nas colunas de estado do armazenamento.
GRANT SELECT, INSERT ON app.fotografias TO metadata_app;
GRANT UPDATE (estado_armazenamento, armazenado_em, erro_armazenamento) ON app.fotografias TO metadata_app;

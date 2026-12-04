-- Migração aditiva (Etapa 2): horário de captura declarado pelo navegador.
--
-- Fotografias tiradas pela câmera na interface web não têm EXIF; o navegador informa o instante
-- do quadro pelo relógio do aparelho. Esse valor é guardado em colunas PRÓPRIAS, com a fonte
-- 'navegador_declarado', e nunca em capturada_em_*, que continuam significando exclusivamente
-- horário lido do arquivo. Assim, correlação com sensores, ordenação por captura e índices que
-- usam capturada_em_utc não passam a tratar o relógio do aparelho como EXIF verificado.
--
-- Registros existentes não são alterados: as colunas novas ficam NULL e as fontes antigas
-- continuam válidas. Nenhuma linha é reescrita.

ALTER TABLE app.fotografias
    ADD COLUMN captura_declarada_utc timestamptz,
    ADD COLUMN offset_captura_declarada text;

-- A restrição de domínio de fonte_horario foi criada sem nome explícito na migração 003
-- (nome gerado: fotografias_fonte_horario_check). Ela é localizada pela coluna que verifica,
-- e não pelo nome, e precisa ser exatamente uma.
DO $$
DECLARE
    coluna smallint;
    nomes text[];
BEGIN
    SELECT attnum INTO STRICT coluna FROM pg_attribute
     WHERE attrelid = 'app.fotografias'::regclass AND attname = 'fonte_horario' AND NOT attisdropped;
    SELECT array_agg(conname) INTO nomes FROM pg_constraint
     WHERE conrelid = 'app.fotografias'::regclass AND contype = 'c' AND conkey = ARRAY[coluna];
    IF coalesce(array_length(nomes, 1), 0) <> 1 THEN
        RAISE EXCEPTION 'Esperada uma única restrição de domínio em fonte_horario.';
    END IF;
    EXECUTE format('ALTER TABLE app.fotografias DROP CONSTRAINT %I', nomes[1]);
END;
$$;

ALTER TABLE app.fotografias
    ADD CONSTRAINT fotografia_fonte_horario_valida CHECK (fonte_horario IN (
        'exif_com_fuso', 'exif_sem_fuso', 'ausente', 'invalido', 'navegador_declarado')),
    -- A restrição da migração 003 (CASE fonte_horario ... ELSE tudo NULL) continua valendo e já
    -- obriga capturada_em_* a ficarem NULL para 'navegador_declarado'.
    ADD CONSTRAINT fotografia_captura_declarada_consistente CHECK (
        (offset_captura_declarada IS NULL OR offset_captura_declarada ~ '^[+-][0-9]{2}:[0-9]{2}$')
        AND ((fonte_horario = 'navegador_declarado') = (captura_declarada_utc IS NOT NULL))
        AND ((captura_declarada_utc IS NULL) = (offset_captura_declarada IS NULL))
    );

-- Imutabilidade: o horário declarado entra no conjunto de metadados de origem protegidos.
CREATE OR REPLACE FUNCTION app.proteger_fotografia() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.estado_armazenamento = 'armazenado' AND NEW.estado_armazenamento <> 'armazenado' THEN
        RAISE EXCEPTION 'Fotografia armazenada não volta a estado pendente.';
    END IF;
    IF (NEW.foto_id, NEW.usuario_id, NEW.chave_objeto, NEW.mime, NEW.tamanho_bytes, NEW.sha256,
        NEW.enviada_em, NEW.fonte_horario, NEW.capturada_em_local, NEW.offset_captura, NEW.capturada_em_utc,
        NEW.captura_declarada_utc, NEW.offset_captura_declarada)
       IS DISTINCT FROM
       (OLD.foto_id, OLD.usuario_id, OLD.chave_objeto, OLD.mime, OLD.tamanho_bytes, OLD.sha256,
        OLD.enviada_em, OLD.fonte_horario, OLD.capturada_em_local, OLD.offset_captura, OLD.capturada_em_utc,
        OLD.captura_declarada_utc, OLD.offset_captura_declarada) THEN
        RAISE EXCEPTION 'Metadados de origem da fotografia são imutáveis.';
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END;
$$;

-- Privilégios: metadata_app já tem SELECT/INSERT na tabela inteira (vale para as colunas novas) e
-- nenhum UPDATE nelas. metadata_worker continua sem acesso a horários (concessão por coluna).

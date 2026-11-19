-- Migração aditiva: fila durável de análise (YOLOv8 + Tesseract) e resultados.
-- Executada por metadata_admin via auth_service.migracoes; não altera migrações anteriores.

-- Papel próprio e limitado do worker (papéis são do cluster: criação idempotente).
-- A senha NÃO fica aqui: é definida pelo executor de migrações a partir de um secret.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metadata_worker') THEN
        CREATE ROLE metadata_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO metadata_worker', current_database());
END;
$$;
GRANT USAGE ON SCHEMA app TO metadata_worker;

CREATE TABLE app.tarefas_analise (
    tarefa_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    foto_id uuid NOT NULL REFERENCES app.fotografias(foto_id),
    versao_pipeline text NOT NULL CHECK (versao_pipeline ~ '^[a-z0-9][a-z0-9._-]{0,63}$'),
    estado text NOT NULL DEFAULT 'pendente' CHECK (estado IN ('pendente', 'processando', 'concluido', 'erro')),
    tentativas integer NOT NULL DEFAULT 0 CHECK (tentativas >= 0),
    maximo_tentativas integer NOT NULL DEFAULT 3 CHECK (maximo_tentativas BETWEEN 1 AND 10),
    proxima_execucao timestamptz NOT NULL DEFAULT now(),
    dono_reserva text CHECK (dono_reserva ~ '^[A-Za-z0-9._:-]{1,128}$'),
    reserva_expira_em timestamptz,
    erro_codigo text CHECK (erro_codigo ~ '^[a-z_]{1,64}$'),
    criado_em timestamptz NOT NULL DEFAULT now(),
    iniciado_em timestamptz,
    concluido_em timestamptz,
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (foto_id, versao_pipeline),
    CHECK (tentativas <= maximo_tentativas),
    CHECK ((estado = 'processando') = (dono_reserva IS NOT NULL AND reserva_expira_em IS NOT NULL)),
    CHECK ((estado IN ('concluido', 'erro')) = (concluido_em IS NOT NULL)),
    CHECK (estado <> 'erro' OR erro_codigo IS NOT NULL)
);

CREATE INDEX tarefas_analise_disponiveis ON app.tarefas_analise (versao_pipeline, proxima_execucao)
    WHERE estado = 'pendente';
CREATE INDEX tarefas_analise_reservas ON app.tarefas_analise (reserva_expira_em)
    WHERE estado = 'processando';

CREATE TABLE app.resultados_analise (
    resultado_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    foto_id uuid NOT NULL,
    versao_pipeline text NOT NULL,
    modelo text NOT NULL CHECK (modelo ~ '^[A-Za-z0-9._-]{1,64}$'),
    modelo_sha256 char(64) NOT NULL CHECK (modelo_sha256 ~ '^[0-9a-f]{64}$'),
    limiar_confianca real NOT NULL CHECK (limiar_confianca > 0 AND limiar_confianca < 1),
    tamanho_inferencia integer NOT NULL CHECK (tamanho_inferencia BETWEEN 32 AND 4096),
    classes_interesse text[] NOT NULL,
    largura integer NOT NULL CHECK (largura > 0),
    altura integer NOT NULL CHECK (altura > 0),
    -- OCR da imagem inteira, executado só quando houve detecção relevante.
    estado_ocr text NOT NULL CHECK (estado_ocr IN ('nao_executado', 'texto_encontrado', 'sem_texto', 'erro')),
    texto_ocr text CHECK (char_length(texto_ocr) <= 10000),
    idiomas_ocr text CHECK (idiomas_ocr ~ '^[a-z_+]{1,64}$'),
    versao_tesseract text CHECK (char_length(versao_tesseract) <= 64),
    duracao_ms integer NOT NULL CHECK (duracao_ms >= 0),
    processado_por text NOT NULL CHECK (processado_por ~ '^[A-Za-z0-9._:-]{1,128}$'),
    concluido_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (foto_id, versao_pipeline),
    FOREIGN KEY (foto_id, versao_pipeline) REFERENCES app.tarefas_analise(foto_id, versao_pipeline),
    CHECK ((estado_ocr = 'texto_encontrado') = (texto_ocr IS NOT NULL AND texto_ocr <> '')),
    CHECK (estado_ocr IN ('texto_encontrado', 'sem_texto', 'erro') OR (idiomas_ocr IS NULL AND texto_ocr IS NULL))
);

CREATE TABLE app.deteccoes_analise (
    foto_id uuid NOT NULL,
    versao_pipeline text NOT NULL,
    indice smallint NOT NULL CHECK (indice BETWEEN 0 AND 299),
    classe text NOT NULL CHECK (classe ~ '^[a-z][a-z ]{0,39}$'),
    confianca real NOT NULL CHECK (confianca >= 0 AND confianca <= 1),
    -- Caixa em pixels da imagem armazenada (sem rotação EXIF): [x_min, y_min, x_max, y_max].
    x_min real NOT NULL, y_min real NOT NULL, x_max real NOT NULL, y_max real NOT NULL,
    estado_ocr text NOT NULL CHECK (estado_ocr IN ('nao_executado', 'texto_encontrado', 'sem_texto', 'erro')),
    texto_ocr text CHECK (char_length(texto_ocr) <= 10000),
    PRIMARY KEY (foto_id, versao_pipeline, indice),
    FOREIGN KEY (foto_id, versao_pipeline) REFERENCES app.resultados_analise(foto_id, versao_pipeline),
    CHECK (x_min >= 0 AND y_min >= 0 AND x_min < x_max AND y_min < y_max),
    CHECK ((estado_ocr = 'texto_encontrado') = (texto_ocr IS NOT NULL AND texto_ocr <> ''))
);

-- Tarefa concluída é imutável; identidade da tarefa nunca muda.
CREATE FUNCTION app.proteger_tarefa_analise() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.tarefa_id, NEW.foto_id, NEW.versao_pipeline) IS DISTINCT FROM (OLD.tarefa_id, OLD.foto_id, OLD.versao_pipeline) THEN
        RAISE EXCEPTION 'Identidade da tarefa de análise é imutável.';
    END IF;
    IF OLD.estado = 'concluido' AND NEW IS DISTINCT FROM OLD THEN
        RAISE EXCEPTION 'Tarefa de análise concluída é imutável.';
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END;
$$;
CREATE TRIGGER proteger_tarefa_analise BEFORE UPDATE ON app.tarefas_analise
FOR EACH ROW EXECUTE FUNCTION app.proteger_tarefa_analise();

-- Estado visível em app.fotografias acompanha a tarefa na MESMA transação.
-- SECURITY DEFINER (dono metadata_admin, search_path fixo): nenhuma conta de aplicação
-- precisa de UPDATE direto em fotografias.estado_analise.
CREATE FUNCTION app.sincronizar_estado_analise() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, app AS $$
BEGIN
    UPDATE app.fotografias SET estado_analise = NEW.estado
     WHERE foto_id = NEW.foto_id AND estado_analise IS DISTINCT FROM NEW.estado;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION app.sincronizar_estado_analise() FROM PUBLIC;
CREATE TRIGGER sincronizar_estado_analise AFTER INSERT OR UPDATE OF estado ON app.tarefas_analise
FOR EACH ROW EXECUTE FUNCTION app.sincronizar_estado_analise();

-- API (metadata_app): enfileira na confirmação do armazenamento e lê resultados.
GRANT SELECT ON app.tarefas_analise, app.resultados_analise, app.deteccoes_analise TO metadata_app;
GRANT INSERT (foto_id, versao_pipeline) ON app.tarefas_analise TO metadata_app;

-- Worker (metadata_worker): sem acesso a usuários, horários EXIF ou dono da foto.
GRANT SELECT (foto_id, chave_objeto, mime, tamanho_bytes, sha256, largura, altura, estado_armazenamento)
    ON app.fotografias TO metadata_worker;
GRANT SELECT ON app.tarefas_analise, app.resultados_analise, app.deteccoes_analise TO metadata_worker;
GRANT INSERT (foto_id, versao_pipeline) ON app.tarefas_analise TO metadata_worker;
GRANT UPDATE (estado, tentativas, proxima_execucao, dono_reserva, reserva_expira_em, erro_codigo, iniciado_em, concluido_em)
    ON app.tarefas_analise TO metadata_worker;
GRANT INSERT ON app.resultados_analise, app.deteccoes_analise TO metadata_worker;

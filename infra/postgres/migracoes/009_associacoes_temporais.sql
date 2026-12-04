-- Migração aditiva (Etapa 3): outbox persistente da associação ambiental das fotografias.
--
-- Uma linha por (foto_id, versao_politica). Ela é criada na MESMA transação que confirma o
-- armazenamento da foto (outbox transacional) e processada por um sincronizador independente:
--   pendente → processando → (snapshot calculado e guardado aqui) → sincronizado no InfluxDB.
-- O snapshot (resultado) é imutável depois de calculado: novas tentativas reenviam o mesmo
-- conteúdo, nunca uma associação diferente. Mudar a política gera outra versão (outra linha).
-- Nenhuma linha existente é alterada; fotos antigas entram pela reconciliação do sincronizador.

CREATE TABLE app.associacoes_temporais (
    associacao_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    foto_id uuid NOT NULL REFERENCES app.fotografias(foto_id),
    versao_politica text NOT NULL CHECK (versao_politica ~ '^[a-z0-9][a-z0-9._-]{0,63}$'),
    estado text NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente', 'processando', 'sincronizado', 'erro')),
    tentativas integer NOT NULL DEFAULT 0 CHECK (tentativas >= 0),
    proxima_execucao timestamptz NOT NULL DEFAULT now(),
    dono_reserva text CHECK (dono_reserva ~ '^[A-Za-z0-9._:-]{1,128}$'),
    reserva_expira_em timestamptz,
    erro_codigo text CHECK (erro_codigo ~ '^[a-z_]{1,64}$'),
    calculado_em timestamptz,
    resultado jsonb,
    sincronizado_em timestamptz,
    criado_em timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    UNIQUE (foto_id, versao_politica),
    CHECK ((resultado IS NULL) = (calculado_em IS NULL)),
    CHECK (resultado IS NULL OR jsonb_typeof(resultado) = 'object'),
    CHECK ((estado = 'sincronizado') = (sincronizado_em IS NOT NULL)),
    CHECK (estado <> 'sincronizado' OR resultado IS NOT NULL),
    CHECK ((estado = 'processando') = (dono_reserva IS NOT NULL AND reserva_expira_em IS NOT NULL)),
    CHECK (estado <> 'erro' OR erro_codigo IS NOT NULL)
);

CREATE INDEX associacoes_temporais_disponiveis ON app.associacoes_temporais (proxima_execucao)
    WHERE estado = 'pendente';
CREATE INDEX associacoes_temporais_reservas ON app.associacoes_temporais (reserva_expira_em)
    WHERE estado = 'processando';

CREATE FUNCTION app.proteger_associacao_temporal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.associacao_id, NEW.foto_id, NEW.versao_politica, NEW.criado_em)
       IS DISTINCT FROM (OLD.associacao_id, OLD.foto_id, OLD.versao_politica, OLD.criado_em) THEN
        RAISE EXCEPTION 'Identidade da associação é imutável.';
    END IF;
    IF OLD.calculado_em IS NOT NULL AND (NEW.calculado_em, NEW.resultado) IS DISTINCT FROM (OLD.calculado_em, OLD.resultado) THEN
        RAISE EXCEPTION 'Snapshot da associação é imutável; mude a política para gerar outra versão.';
    END IF;
    IF OLD.estado = 'sincronizado' AND NEW.estado <> 'sincronizado' THEN
        RAISE EXCEPTION 'Associação sincronizada não volta a pendente.';
    END IF;
    NEW.atualizado_em := now();
    RETURN NEW;
END;
$$;

CREATE TRIGGER proteger_associacao_temporal BEFORE UPDATE ON app.associacoes_temporais
    FOR EACH ROW EXECUTE FUNCTION app.proteger_associacao_temporal();

-- metadata_app (API e sincronizador): sem DELETE, sem DDL; UPDATE só nas colunas de controle.
-- metadata_worker (análise de imagens) não recebe acesso.
GRANT SELECT, INSERT ON app.associacoes_temporais TO metadata_app;
GRANT UPDATE (estado, tentativas, proxima_execucao, dono_reserva, reserva_expira_em, erro_codigo,
              calculado_em, resultado, sincronizado_em) ON app.associacoes_temporais TO metadata_app;

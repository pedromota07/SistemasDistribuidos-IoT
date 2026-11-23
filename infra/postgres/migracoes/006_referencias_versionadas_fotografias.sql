-- Fotografias legadas conservam ambas as colunas nulas.
ALTER TABLE app.fotografias
    ADD COLUMN bucket_objeto text,
    ADD COLUMN versao_objeto text,
    ADD CONSTRAINT fotografia_referencia_s3_consistente CHECK (
        (bucket_objeto IS NULL AND versao_objeto IS NULL)
        OR (
            bucket_objeto IS NOT NULL
            AND bucket_objeto ~ '^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$'
            AND ((estado_armazenamento = 'armazenado') = (versao_objeto IS NOT NULL))
            AND (versao_objeto IS NULL OR (
                char_length(versao_objeto) BETWEEN 1 AND 1024
                AND versao_objeto = btrim(versao_objeto)
                AND versao_objeto <> 'null'
            ))
        )
    );

CREATE FUNCTION app.proteger_referencia_fotografia() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.bucket_objeto IS DISTINCT FROM OLD.bucket_objeto
       OR (OLD.versao_objeto IS NOT NULL AND NEW.versao_objeto IS DISTINCT FROM OLD.versao_objeto) THEN
        RAISE EXCEPTION 'A referência S3 da fotografia é imutável.';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER proteger_referencia_fotografia BEFORE UPDATE OF bucket_objeto, versao_objeto ON app.fotografias
    FOR EACH ROW EXECUTE FUNCTION app.proteger_referencia_fotografia();

GRANT UPDATE (versao_objeto) ON app.fotografias TO metadata_app;
GRANT SELECT (bucket_objeto, versao_objeto) ON app.fotografias TO metadata_worker;

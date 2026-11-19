-- Executada explicitamente em transacao; nao pelo initdb de volume vazio.
CREATE TABLE app.usuarios (
    identificador uuid PRIMARY KEY,
    nome_usuario varchar(64) NOT NULL UNIQUE,
    senha_hash text NOT NULL,
    papel text NOT NULL DEFAULT 'cliente' CHECK (papel IN ('cliente', 'administrador')),
    ativo boolean NOT NULL DEFAULT true,
    versao_token integer NOT NULL DEFAULT 1 CHECK (versao_token > 0),
    criado_em timestamptz NOT NULL DEFAULT now(),
    atualizado_em timestamptz NOT NULL DEFAULT now(),
    CHECK (nome_usuario ~ '^[a-z0-9_.-]{3,64}$'),
    CHECK (senha_hash ~ '^\$2b\$12\$[./A-Za-z0-9]{53}$')
);

CREATE FUNCTION app.atualizar_estado_usuario() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.atualizado_em := now();
    IF (NEW.ativo, NEW.papel, NEW.senha_hash) IS DISTINCT FROM (OLD.ativo, OLD.papel, OLD.senha_hash) THEN
        NEW.versao_token := OLD.versao_token + 1;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER atualizar_estado_usuario BEFORE UPDATE ON app.usuarios
FOR EACH ROW EXECUTE FUNCTION app.atualizar_estado_usuario();

GRANT SELECT, INSERT ON app.usuarios TO metadata_app;
GRANT UPDATE (ativo, papel) ON app.usuarios TO metadata_app;

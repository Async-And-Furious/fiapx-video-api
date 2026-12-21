BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> 0001

CREATE TABLE video (
    id UUID NOT NULL, 
    user_id VARCHAR(64) NOT NULL, 
    nome_original VARCHAR(255) NOT NULL, 
    status VARCHAR(20) NOT NULL, 
    chave_video VARCHAR(1024) NOT NULL, 
    chave_zip VARCHAR(1024), 
    qtd_frames INTEGER, 
    mensagem_erro VARCHAR(300), 
    notificado_em TIMESTAMP WITH TIME ZONE, 
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    CONSTRAINT ck_video_status CHECK (status IN ('AGUARDANDO_UPLOAD', 'NA_FILA', 'PROCESSANDO', 'CONCLUIDO', 'ERRO'))
);

CREATE INDEX ix_video_user_id_criado_em ON video (user_id, criado_em);

INSERT INTO alembic_version (version_num) VALUES ('0001') RETURNING alembic_version.version_num;

COMMIT;


CREATE TABLE credenciais_usuario (
    usuario_id VARCHAR(128) NOT NULL PRIMARY KEY REFERENCES usuarios(id) ON DELETE RESTRICT,
    senha_hash VARCHAR(256) NOT NULL,
    atualizada_em VARCHAR(40) NOT NULL
);
CREATE TABLE sessoes_autenticadas (
    token_sha256 VARCHAR(64) NOT NULL PRIMARY KEY,
    usuario_id VARCHAR(128) NOT NULL REFERENCES usuarios(id) ON DELETE RESTRICT,
    criada_em VARCHAR(40) NOT NULL,
    expira_em VARCHAR(40) NOT NULL,
    CONSTRAINT ck_token_sha256_sha256 CHECK (length(token_sha256) = 64 AND token_sha256 NOT GLOB '*[^0-9a-f]*'),
    CONSTRAINT ck_sessao_expiracao CHECK (expira_em > criada_em)
);
CREATE TABLE limites_login (
    chave VARCHAR(64) NOT NULL PRIMARY KEY,
    falhas INTEGER NOT NULL,
    janela_em VARCHAR(40) NOT NULL,
    CONSTRAINT ck_chave_sha256 CHECK (length(chave) = 64 AND chave NOT GLOB '*[^0-9a-f]*'),
    CONSTRAINT ck_login_falhas CHECK (falhas >= 0)
);

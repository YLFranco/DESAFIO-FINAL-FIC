-- API05 baseline v1: preservar esta migracao; evoluir com uma nova versao.

CREATE TABLE contadores_protocolo (
	nome VARCHAR(128) NOT NULL, 
	valor INTEGER NOT NULL, 
	PRIMARY KEY (nome), 
	CONSTRAINT ck_nome_identificador CHECK (length(trim(nome)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_contador_nao_negativo CHECK (valor >= 0)
);

CREATE TABLE schema_migrations (
	versao INTEGER NOT NULL, 
	checksum VARCHAR(64) NOT NULL, 
	aplicada_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_checksum_sha256 CHECK (length(checksum) = 64 AND checksum NOT GLOB '*[^0-9a-f]*')
);

CREATE TABLE usuarios (
	id VARCHAR(128) NOT NULL, 
	nome TEXT NOT NULL, 
	ativo BOOLEAN NOT NULL, 
	criado_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_nome_nao_vazio CHECK (length(trim(nome)) > 0), 
	CHECK (ativo IN (0, 1))
);

CREATE TABLE versoes_gerenciais (
	id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	payload JSON NOT NULL, 
	criado_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id, versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object')
);

CREATE TABLE idempotencias (
	id INTEGER NOT NULL, 
	titular_id VARCHAR(128) NOT NULL, 
	operacao VARCHAR(128) NOT NULL, 
	chave VARCHAR(128) NOT NULL, 
	payload_sha256 VARCHAR(64) NOT NULL, 
	resultado JSON NOT NULL, 
	concluida_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_idempotencia_titular_operacao_chave UNIQUE (titular_id, operacao, chave), 
	CONSTRAINT ck_operacao_identificador CHECK (length(trim(operacao)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_chave_identificador CHECK (length(trim(chave)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_sha256_sha256 CHECK (length(payload_sha256) = 64 AND payload_sha256 NOT GLOB '*[^0-9a-f]*'), 
	CONSTRAINT ck_resultado_objeto_json CHECK (json_valid(resultado) AND json_type(resultado) = 'object'), 
	FOREIGN KEY(titular_id) REFERENCES usuarios (id) ON DELETE RESTRICT
);

CREATE TABLE papeis_usuario (
	usuario_id VARCHAR(128) NOT NULL, 
	perfil VARCHAR(18) NOT NULL, 
	PRIMARY KEY (usuario_id, perfil), 
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE RESTRICT, 
	CONSTRAINT perfil_usuario CHECK (perfil IN ('cidadao', 'revisor_individual', 'gestor', 'curador'))
);

CREATE TABLE vinculos_usuario (
	titular_id VARCHAR(128) NOT NULL, 
	solicitante_id VARCHAR(128) NOT NULL, 
	vinculo VARCHAR(17) NOT NULL, 
	verificado BOOLEAN NOT NULL, 
	ativo BOOLEAN NOT NULL, 
	PRIMARY KEY (titular_id, solicitante_id, vinculo), 
	CONSTRAINT ck_vinculo_identidades CHECK ((vinculo = 'estudante_maior' AND titular_id = solicitante_id) OR (vinculo <> 'estudante_maior' AND titular_id <> solicitante_id)), 
	FOREIGN KEY(titular_id) REFERENCES usuarios (id) ON DELETE RESTRICT, 
	FOREIGN KEY(solicitante_id) REFERENCES usuarios (id) ON DELETE RESTRICT, 
	CONSTRAINT tipo_vinculo CHECK (vinculo IN ('estudante_maior', 'responsavel_legal', 'representante')), 
	CHECK (verificado IN (0, 1)), 
	CHECK (ativo IN (0, 1))
);

CREATE TABLE revisoes_gerenciais (
	artefato_id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	revisor_id VARCHAR(128) NOT NULL, 
	perfil VARCHAR(32) NOT NULL, 
	decisao VARCHAR(24) NOT NULL, 
	instante VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (artefato_id, versao), 
	FOREIGN KEY(artefato_id, versao) REFERENCES versoes_gerenciais (id, versao) ON DELETE RESTRICT, 
	FOREIGN KEY(revisor_id, perfil) REFERENCES papeis_usuario (usuario_id, perfil) ON DELETE RESTRICT, 
	CONSTRAINT ck_revisor_gerencial CHECK (perfil = 'gestor'), 
	CONSTRAINT ck_gerencial_sem_complemento CHECK (decisao <> 'solicitar_complementacao'), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	CONSTRAINT decisao_gerencial CHECK (decisao IN ('aprovada', 'reprovada', 'solicitar_correcao', 'solicitar_complementacao'))
);

CREATE TABLE solicitacoes (
	protocolo VARCHAR(128) NOT NULL, 
	numero INTEGER NOT NULL, 
	titular_id VARCHAR(128) NOT NULL, 
	solicitante_id VARCHAR(128) NOT NULL, 
	vinculo VARCHAR(17) NOT NULL, 
	categoria VARCHAR(16) NOT NULL, 
	ano_letivo INTEGER, 
	mensagem TEXT NOT NULL, 
	chave_idempotencia VARCHAR(128) NOT NULL, 
	situacao VARCHAR(25) NOT NULL, 
	versao INTEGER NOT NULL, 
	criada_em VARCHAR(40) NOT NULL, 
	atualizada_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (protocolo), 
	FOREIGN KEY(titular_id, solicitante_id, vinculo) REFERENCES vinculos_usuario (titular_id, solicitante_id, vinculo) ON DELETE RESTRICT, 
	CONSTRAINT uq_solicitacao_titular_chave UNIQUE (titular_id, chave_idempotencia), 
	CONSTRAINT uq_solicitacao_protocolo_titular UNIQUE (protocolo, titular_id), 
	CONSTRAINT ck_numero_positivo CHECK (numero >= 1), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_protocolo_laboratorio CHECK (substr(protocolo,1,8) = 'LAB-EDU-' AND length(protocolo) BETWEEN 12 AND 128 AND substr(protocolo,9) NOT GLOB '*[^0-9]*'), 
	CONSTRAINT ck_datas_solicitacao CHECK (atualizada_em >= criada_em), 
	CONSTRAINT ck_mensagem_nao_vazio CHECK (length(trim(mensagem)) > 0), 
	CONSTRAINT ck_chave_idempotencia_identificador CHECK (length(trim(chave_idempotencia)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_ano_letivo CHECK (ano_letivo IS NULL OR ano_letivo BETWEEN 1 AND 9999), 
	CONSTRAINT ck_categoria_exige_ano CHECK (categoria NOT IN ('SED01','SED02','SED03','SED10') OR ano_letivo IS NOT NULL), 
	UNIQUE (numero), 
	CONSTRAINT vinculo_solicitacao CHECK (vinculo IN ('estudante_maior', 'responsavel_legal', 'representante')), 
	CONSTRAINT categoria_solicitacao CHECK (categoria IN ('SED01', 'SED02', 'SED03', 'SED04', 'SED05', 'SED06', 'SED07', 'SED08', 'SED09', 'SED10', 'NAO_CLASSIFICADA')), 
	CONSTRAINT situacao_solicitacao CHECK (situacao IN ('recebida', 'em_processamento', 'aguardando_complementacao', 'aguardando_revisao', 'aprovada', 'reprovada', 'em_correcao', 'respondida', 'erro_processamento'))
);

CREATE TABLE anexos (
	id VARCHAR(128) NOT NULL, 
	protocolo VARCHAR(128) NOT NULL, 
	formato VARCHAR(16) NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	tamanho_bytes INTEGER NOT NULL, 
	payload JSON NOT NULL, 
	recebido_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_anexo_formato UNIQUE (id, formato), 
	CONSTRAINT ck_anexo_tamanho CHECK (tamanho_bytes > 0), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_sha256_sha256 CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	FOREIGN KEY(protocolo) REFERENCES solicitacoes (protocolo) ON DELETE RESTRICT, 
	CONSTRAINT formato_anexo CHECK (formato IN ('texto', 'audio', 'pdf_textual', 'pdf_digitalizado', 'docx', 'json', 'xlsx', 'csv'))
);

CREATE TABLE entregas_gerenciais (
	id VARCHAR(128) NOT NULL, 
	artefato_id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	payload JSON NOT NULL, 
	publicada_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(artefato_id, versao) REFERENCES revisoes_gerenciais (artefato_id, versao) ON DELETE RESTRICT, 
	CONSTRAINT uq_entrega_gerencial_versao UNIQUE (artefato_id, versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object')
);

CREATE TABLE eventos (
	id INTEGER NOT NULL, 
	protocolo VARCHAR(128), 
	ator_id VARCHAR(128), 
	tipo VARCHAR(128) NOT NULL, 
	detalhes JSON NOT NULL, 
	instante VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_tipo_identificador CHECK (length(trim(tipo)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_detalhes_objeto_json CHECK (json_valid(detalhes) AND json_type(detalhes) = 'object'), 
	FOREIGN KEY(protocolo) REFERENCES solicitacoes (protocolo) ON DELETE RESTRICT, 
	FOREIGN KEY(ator_id) REFERENCES usuarios (id) ON DELETE RESTRICT
);

CREATE TABLE versoes_individuais (
	id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	protocolo VARCHAR(128) NOT NULL, 
	categoria VARCHAR(16) NOT NULL, 
	ano_letivo INTEGER, 
	payload JSON NOT NULL, 
	criada_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id, versao), 
	CONSTRAINT uq_versao_individual_protocolo UNIQUE (id, versao, protocolo), 
	CONSTRAINT uq_versao_individual_por_solicitacao UNIQUE (protocolo, versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	CONSTRAINT ck_ano_letivo CHECK (ano_letivo IS NULL OR ano_letivo BETWEEN 1 AND 9999), 
	CONSTRAINT ck_categoria_exige_ano CHECK (categoria NOT IN ('SED01','SED02','SED03','SED10') OR ano_letivo IS NOT NULL), 
	FOREIGN KEY(protocolo) REFERENCES solicitacoes (protocolo) ON DELETE RESTRICT, 
	CONSTRAINT categoria_versao_individual CHECK (categoria IN ('SED01', 'SED02', 'SED03', 'SED04', 'SED05', 'SED06', 'SED07', 'SED08', 'SED09', 'SED10', 'NAO_CLASSIFICADA'))
);

CREATE TABLE extracoes (
	id VARCHAR(128) NOT NULL, 
	anexo_id VARCHAR(128) NOT NULL, 
	formato VARCHAR(16) NOT NULL, 
	versao INTEGER NOT NULL, 
	payload JSON NOT NULL, 
	extraida_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(anexo_id, formato) REFERENCES anexos (id, formato) ON DELETE RESTRICT, 
	CONSTRAINT uq_extracao_anexo_versao UNIQUE (anexo_id, versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	CONSTRAINT formato_extracao CHECK (formato IN ('texto', 'audio', 'pdf_textual', 'pdf_digitalizado', 'docx', 'json', 'xlsx', 'csv'))
);

CREATE TABLE revisoes_individuais (
	artefato_id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	protocolo VARCHAR(128) NOT NULL, 
	revisor_id VARCHAR(128) NOT NULL, 
	perfil VARCHAR(32) NOT NULL, 
	decisao VARCHAR(24) NOT NULL, 
	instante VARCHAR(40) NOT NULL, 
	payload JSON NOT NULL, 
	PRIMARY KEY (artefato_id, versao), 
	FOREIGN KEY(artefato_id, versao, protocolo) REFERENCES versoes_individuais (id, versao, protocolo) ON DELETE RESTRICT, 
	FOREIGN KEY(revisor_id, perfil) REFERENCES papeis_usuario (usuario_id, perfil) ON DELETE RESTRICT, 
	CONSTRAINT ck_revisor_individual CHECK (perfil = 'revisor_individual'), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	CONSTRAINT decisao_individual CHECK (decisao IN ('aprovada', 'reprovada', 'solicitar_correcao', 'solicitar_complementacao'))
);

CREATE TABLE entregas_individuais (
	id VARCHAR(128) NOT NULL, 
	artefato_id VARCHAR(128) NOT NULL, 
	versao INTEGER NOT NULL, 
	protocolo VARCHAR(128) NOT NULL, 
	titular_id VARCHAR(128) NOT NULL, 
	payload JSON NOT NULL, 
	entregue_em VARCHAR(40) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(protocolo, titular_id) REFERENCES solicitacoes (protocolo, titular_id) ON DELETE RESTRICT, 
	FOREIGN KEY(artefato_id, versao) REFERENCES revisoes_individuais (artefato_id, versao) ON DELETE RESTRICT, 
	FOREIGN KEY(artefato_id, versao, protocolo) REFERENCES versoes_individuais (id, versao, protocolo) ON DELETE RESTRICT, 
	CONSTRAINT uq_entrega_individual_versao UNIQUE (artefato_id, versao), 
	CONSTRAINT ck_versao_positiva CHECK (versao >= 1), 
	CONSTRAINT ck_id_identificador CHECK (length(trim(id)) BETWEEN 1 AND 128), 
	CONSTRAINT ck_payload_objeto_json CHECK (json_valid(payload) AND json_type(payload) = 'object'), 
	FOREIGN KEY(titular_id) REFERENCES usuarios (id) ON DELETE RESTRICT
);

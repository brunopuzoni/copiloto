CREATE EXTENSION IF NOT EXISTS vector;
-- A tabela chunks não fica aqui: é criada por copiloto.store.ensure_schema, porque a
-- dimensão do vetor depende do modelo de embedding configurado (hoje 384).

/* ============================================================================
   Credenciais (tela Credenciais). Pode rodar mais de uma vez: só cria o que falta.
   Rode no mesmo banco das tabelas PY_ (depois do criar_banco.sql).
   ============================================================================ */

-- Uma linha por credencial. A senha NUNCA fica aberta aqui:
--   provedor 'windows' -> segredo_cifrado = senha cifrada com ORQ_CHAVE_CREDENCIAIS
--   provedor 'azure'   -> segredo_cifrado = NULL (a senha fica no Azure Key Vault)
IF OBJECT_ID('dbo.PY_Credencial') IS NULL
CREATE TABLE dbo.PY_Credencial (
    id              INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_PY_Credencial PRIMARY KEY,
    nome            VARCHAR(60)    NOT NULL CONSTRAINT UQ_PY_Credencial_nome UNIQUE,
    descricao       NVARCHAR(300)  NULL,
    provedor        VARCHAR(10)    NOT NULL CONSTRAINT CK_PY_Credencial_provedor CHECK (provedor IN ('windows', 'azure')),
    usuario         NVARCHAR(256)  NULL,
    segredo_cifrado VARCHAR(MAX)   NULL,
    versao          INT            NOT NULL CONSTRAINT DF_PY_Credencial_versao DEFAULT 1,
    criado_em       DATETIME2      NOT NULL CONSTRAINT DF_PY_Credencial_criado DEFAULT SYSDATETIME(),
    atualizado_em   DATETIME2      NOT NULL CONSTRAINT DF_PY_Credencial_atualizado DEFAULT SYSDATETIME(),
    atualizado_por  VARCHAR(100)   NULL
);
GO

-- Situação de cada credencial 'windows' em cada runner (gravada pelo worker a cada sincronização)
IF OBJECT_ID('dbo.PY_CredencialSync') IS NULL
CREATE TABLE dbo.PY_CredencialSync (
    credencial_id   INT           NOT NULL REFERENCES dbo.PY_Credencial(id) ON DELETE CASCADE,
    worker          VARCHAR(100)  NOT NULL,
    versao          INT           NULL,       -- versão gravada no cofre do Windows desta VM
    sincronizado_em DATETIME2     NOT NULL,   -- última verificação
    erro            NVARCHAR(500) NULL,
    CONSTRAINT PK_PY_CredencialSync PRIMARY KEY (credencial_id, worker)
);
GO

-- Conferência
SELECT t.name AS tabela, c.name AS coluna, TYPE_NAME(c.user_type_id) AS tipo
FROM sys.tables t JOIN sys.columns c ON c.object_id = t.object_id
WHERE t.name IN ('PY_Credencial', 'PY_CredencialSync')
ORDER BY t.name, c.column_id;

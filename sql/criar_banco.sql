/* ============================================================================
   Orquestrador de Robôs — criação do banco

   Cria as 6 tabelas do orquestrador (prefixo PY_):
     PY_Robo           robôs cadastrados
     PY_RoboParametro  informações pedidas no formulário de cada robô
     PY_Agendamento    quando cada robô roda
     PY_FilaExecucao   cada execução (fila, andamento e histórico)
     PY_Usuario        quem entra no front e o perfil (admin / visualizador)
     PY_UsuarioRobo    robôs que cada visualizador pode ver, executar e agendar

   Pode ser rodado mais de uma vez: só cria o que ainda não existe.
   Também serve para um banco da versão 1: acrescenta as colunas e índices novos da V2.
   ============================================================================ */

-- Troque pelo nome do seu banco
USE RPA;
GO

/* ----------------------------------------------------------------------------
   PY_Robo — cadastro dos robôs
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_Robo') IS NULL
CREATE TABLE dbo.PY_Robo (
    id                  INT IDENTITY PRIMARY KEY,
    nome                VARCHAR(100)  UNIQUE,          -- "nomebot" do bootstrap: pasta bots\<nome>
    ativo               BIT           DEFAULT 1,       -- 0 = não executa (nem manual, nem agenda)
    max_concorrencia    INT           DEFAULT 1,       -- execuções simultâneas permitidas (todas as VMs)
    timeout_min         INT           DEFAULT 60,      -- passou disso o processo é morto (TIMEOUT)
    caminho_repositorio NVARCHAR(500) NULL,            -- URL do repositório Git; o bootstrap clona/atualiza
    tag                 VARCHAR(50)   NULL,            -- runner que pode executar (ORQ_TAGS do worker); NULL = qualquer um
    ambiente            VARCHAR(3)    NULL,            -- "ambiente" do bootstrap (DEV/QAS/PRD); NULL = ORQ_AMBIENTE do worker
    branch              VARCHAR(100)  NULL,            -- "branch" do bootstrap; NULL = branch padrão do repositório
    executar_bot        BIT           NOT NULL CONSTRAINT DF_PY_Robo_executar_bot DEFAULT 1  -- "executar_bot" do bootstrap
);
GO

/* ----------------------------------------------------------------------------
   PY_RoboParametro — informações pedidas no formulário ao executar/agendar
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_RoboParametro') IS NULL
CREATE TABLE dbo.PY_RoboParametro (
    id          INT IDENTITY PRIMARY KEY,
    robo_id     INT           NOT NULL REFERENCES dbo.PY_Robo(id) ON DELETE CASCADE,
    chave       VARCHAR(50)   NOT NULL,                -- nome da chave no JSON (o que o robô lê)
    rotulo      NVARCHAR(100) NOT NULL,                -- texto exibido ao usuário
    tipo        VARCHAR(20)   NOT NULL
                CONSTRAINT CK_PY_RoboParametro_tipo CHECK (tipo IN ('texto','numero','data','booleano','lista')),
    obrigatorio BIT           NOT NULL DEFAULT 0,
    padrao      NVARCHAR(200) NULL,                    -- valor inicial; para data, 'HOJE'
    opcoes      NVARCHAR(MAX) NULL,                    -- tipo lista: 'valor=Rótulo;valor2=Rótulo 2'
    ajuda       NVARCHAR(300) NULL,                    -- dica exibida abaixo do campo
    ordem       INT           NOT NULL DEFAULT 0,
    CONSTRAINT UQ_PY_RoboParametro UNIQUE (robo_id, chave)
);
GO

/* ----------------------------------------------------------------------------
   PY_Agendamento — quando cada robô roda (dias + horário + intervalo)
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_Agendamento') IS NULL
CREATE TABLE dbo.PY_Agendamento (
    id               INT IDENTITY PRIMARY KEY,
    robo_id          INT           REFERENCES dbo.PY_Robo(id),
    dias             VARCHAR(50)   NULL,               -- 'SEG-SEX', 'SEG,QUA,SEX', 'TODOS', 'FDS'
    horario          VARCHAR(20)   NULL,               -- '09:00' ou '08:00-18:00'
    intervalo        VARCHAR(10)   NULL,               -- '15min', '1h', '1h30'
    parametros       NVARCHAR(MAX) NULL,               -- JSON copiado para cada execução
    ativo            BIT           DEFAULT 1,
    proxima_execucao DATETIME2     NULL,               -- calculada pelo worker (fuso ORQ_FUSO)
    descricao        NVARCHAR(200) NULL                -- como o worker entendeu a regra (ou 'ERRO: ...')
);
GO

/* ----------------------------------------------------------------------------
   PY_FilaExecucao — cada execução (pedida, rodando ou finalizada)
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_FilaExecucao') IS NULL
CREATE TABLE dbo.PY_FilaExecucao (
    id                  BIGINT IDENTITY PRIMARY KEY,
    robo_id             INT            REFERENCES dbo.PY_Robo(id),
    origem              VARCHAR(20),                   -- 'MANUAL' | 'AGENDA'
    solicitado_por      VARCHAR(100),
    parametros          NVARCHAR(MAX),                 -- JSON do formulário
    status              VARCHAR(20)    DEFAULT 'PENDENTE', -- PENDENTE/EXECUTANDO/SUCESSO/ERRO/CANCELADO/TIMEOUT
    worker              VARCHAR(100),                  -- máquina que executou
    pid                 INT,
    ultimo_sinal        DATETIME2,                     -- sinal de vida: o worker atualiza a cada ~10 s enquanto roda
    inicio              DATETIME2,
    fim                 DATETIME2,
    exit_code           INT,
    criado_em           DATETIME2      DEFAULT SYSDATETIME(),
    cancelar_solicitado BIT            NOT NULL DEFAULT 0,
    log_arquivo         NVARCHAR(400)  NULL,           -- caminho do log completo da execução
    mensagem            NVARCHAR(2000) NULL,           -- motivo de erro/cancelamento/timeout
    agendamento_id      INT            NULL,           -- agendamento que gerou (origem AGENDA)
    resultado           NVARCHAR(MAX)  NULL,           -- JSON de retorno do bootstrap
    log_texto           NVARCHAR(MAX)  NULL            -- final do log, copiado pelo worker (o front lê daqui)
);
GO

/* ----------------------------------------------------------------------------
   PY_Usuario — quem entra no front (login) e o que pode fazer
     admin         vê e altera tudo
     visualizador  só consulta
   O primeiro administrador é criado com: python api\criar_usuario.py <login> "<nome>"
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_Usuario') IS NULL
CREATE TABLE dbo.PY_Usuario (
    id            INT IDENTITY PRIMARY KEY,
    login         VARCHAR(100)  NOT NULL UNIQUE,      -- sempre em minúsculas
    nome          NVARCHAR(150) NOT NULL,
    perfil        VARCHAR(20)   NOT NULL DEFAULT 'visualizador'
                  CONSTRAINT CK_PY_Usuario_perfil CHECK (perfil IN ('admin', 'visualizador')),
    senha_hash    VARCHAR(300)  NOT NULL,             -- PBKDF2-SHA256 com sal (nunca a senha)
    ativo         BIT           NOT NULL DEFAULT 1,
    criado_em     DATETIME2     NOT NULL DEFAULT SYSDATETIME(),
    ultimo_acesso DATETIME2     NULL
);
GO

/* ----------------------------------------------------------------------------
   PY_UsuarioRobo — permissões por robô (só para o perfil visualizador;
   o administrador vê e faz tudo). Sem linha = o usuário não vê o robô.
   ---------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PY_UsuarioRobo') IS NULL
CREATE TABLE dbo.PY_UsuarioRobo (
    usuario_id    INT NOT NULL REFERENCES dbo.PY_Usuario(id) ON DELETE CASCADE,
    robo_id       INT NOT NULL REFERENCES dbo.PY_Robo(id) ON DELETE CASCADE,
    pode_ver      BIT NOT NULL DEFAULT 1,   -- execuções, log, fila e agendamentos do robô
    pode_executar BIT NOT NULL DEFAULT 0,   -- executar agora, reexecutar e cancelar
    pode_agendar  BIT NOT NULL DEFAULT 0,   -- criar, ativar/desativar e excluir agendamentos
    CONSTRAINT PK_PY_UsuarioRobo PRIMARY KEY (usuario_id, robo_id)
);
GO

/* ----------------------------------------------------------------------------
   Banco já existente (versão 1 ou tabelas criadas por um script mais antigo):
   acrescenta toda coluna que estiver faltando. Não apaga nem altera dados.
   ---------------------------------------------------------------------------- */
IF COL_LENGTH('dbo.PY_Robo', 'ativo') IS NULL ALTER TABLE dbo.PY_Robo ADD ativo BIT NOT NULL CONSTRAINT DF_PY_Robo_ativo DEFAULT 1;
IF COL_LENGTH('dbo.PY_Robo', 'max_concorrencia') IS NULL ALTER TABLE dbo.PY_Robo ADD max_concorrencia INT NOT NULL CONSTRAINT DF_PY_Robo_max DEFAULT 1;
IF COL_LENGTH('dbo.PY_Robo', 'timeout_min') IS NULL ALTER TABLE dbo.PY_Robo ADD timeout_min INT NOT NULL CONSTRAINT DF_PY_Robo_timeout DEFAULT 60;
IF COL_LENGTH('dbo.PY_Robo', 'caminho_repositorio') IS NULL ALTER TABLE dbo.PY_Robo ADD caminho_repositorio NVARCHAR(500) NULL;
IF COL_LENGTH('dbo.PY_Robo', 'tag') IS NULL ALTER TABLE dbo.PY_Robo ADD tag VARCHAR(50) NULL;
GO
IF COL_LENGTH('dbo.PY_RoboParametro', 'obrigatorio') IS NULL ALTER TABLE dbo.PY_RoboParametro ADD obrigatorio BIT NOT NULL CONSTRAINT DF_PY_RoboParametro_obrig DEFAULT 0;
IF COL_LENGTH('dbo.PY_RoboParametro', 'padrao') IS NULL ALTER TABLE dbo.PY_RoboParametro ADD padrao NVARCHAR(200) NULL;
IF COL_LENGTH('dbo.PY_RoboParametro', 'opcoes') IS NULL ALTER TABLE dbo.PY_RoboParametro ADD opcoes NVARCHAR(MAX) NULL;
IF COL_LENGTH('dbo.PY_RoboParametro', 'ajuda') IS NULL ALTER TABLE dbo.PY_RoboParametro ADD ajuda NVARCHAR(300) NULL;
IF COL_LENGTH('dbo.PY_RoboParametro', 'ordem') IS NULL ALTER TABLE dbo.PY_RoboParametro ADD ordem INT NOT NULL CONSTRAINT DF_PY_RoboParametro_ordem DEFAULT 0;
GO
IF COL_LENGTH('dbo.PY_Agendamento', 'dias') IS NULL ALTER TABLE dbo.PY_Agendamento ADD dias VARCHAR(50) NULL;
IF COL_LENGTH('dbo.PY_Agendamento', 'horario') IS NULL ALTER TABLE dbo.PY_Agendamento ADD horario VARCHAR(20) NULL;
IF COL_LENGTH('dbo.PY_Agendamento', 'intervalo') IS NULL ALTER TABLE dbo.PY_Agendamento ADD intervalo VARCHAR(10) NULL;
IF COL_LENGTH('dbo.PY_Agendamento', 'parametros') IS NULL ALTER TABLE dbo.PY_Agendamento ADD parametros NVARCHAR(MAX) NULL;
IF COL_LENGTH('dbo.PY_Agendamento', 'ativo') IS NULL ALTER TABLE dbo.PY_Agendamento ADD ativo BIT NOT NULL CONSTRAINT DF_PY_Agendamento_ativo DEFAULT 1;
IF COL_LENGTH('dbo.PY_Agendamento', 'proxima_execucao') IS NULL ALTER TABLE dbo.PY_Agendamento ADD proxima_execucao DATETIME2 NULL;
IF COL_LENGTH('dbo.PY_Agendamento', 'descricao') IS NULL ALTER TABLE dbo.PY_Agendamento ADD descricao NVARCHAR(200) NULL;
GO
IF COL_LENGTH('dbo.PY_FilaExecucao', 'origem') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD origem VARCHAR(20) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'solicitado_por') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD solicitado_por VARCHAR(100) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'parametros') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD parametros NVARCHAR(MAX) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'status') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD status VARCHAR(20) NULL CONSTRAINT DF_PY_FilaExecucao_status DEFAULT 'PENDENTE';
IF COL_LENGTH('dbo.PY_FilaExecucao', 'worker') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD worker VARCHAR(100) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'pid') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD pid INT NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'ultimo_sinal') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD ultimo_sinal DATETIME2 NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'inicio') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD inicio DATETIME2 NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'fim') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD fim DATETIME2 NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'exit_code') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD exit_code INT NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'criado_em') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD criado_em DATETIME2 NULL CONSTRAINT DF_PY_FilaExecucao_criado DEFAULT SYSDATETIME();
IF COL_LENGTH('dbo.PY_FilaExecucao', 'cancelar_solicitado') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD cancelar_solicitado BIT NOT NULL CONSTRAINT DF_PY_FilaExecucao_cancelar DEFAULT 0;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'log_arquivo') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD log_arquivo NVARCHAR(400) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'mensagem') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD mensagem NVARCHAR(2000) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'agendamento_id') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD agendamento_id INT NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'resultado') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD resultado NVARCHAR(MAX) NULL;
IF COL_LENGTH('dbo.PY_FilaExecucao', 'log_texto') IS NULL ALTER TABLE dbo.PY_FilaExecucao ADD log_texto NVARCHAR(MAX) NULL;
GO
IF COL_LENGTH('dbo.PY_Usuario', 'ativo') IS NULL ALTER TABLE dbo.PY_Usuario ADD ativo BIT NOT NULL CONSTRAINT DF_PY_Usuario_ativo DEFAULT 1;
IF COL_LENGTH('dbo.PY_Usuario', 'criado_em') IS NULL ALTER TABLE dbo.PY_Usuario ADD criado_em DATETIME2 NOT NULL CONSTRAINT DF_PY_Usuario_criado DEFAULT SYSDATETIME();
IF COL_LENGTH('dbo.PY_Usuario', 'ultimo_acesso') IS NULL ALTER TABLE dbo.PY_Usuario ADD ultimo_acesso DATETIME2 NULL;
GO

/* ----------------------------------------------------------------------------
   Campos do bootstrap no cadastro do robô (ambiente, branch, executar_bot).
   Robôs que tinham essas chaves como "informações pedidas ao executar" têm o
   valor padrão copiado para as colunas novas, e o campo livre é removido.
   ---------------------------------------------------------------------------- */
IF COL_LENGTH('dbo.PY_Robo', 'ambiente') IS NULL
    ALTER TABLE dbo.PY_Robo ADD ambiente VARCHAR(3) NULL;
IF COL_LENGTH('dbo.PY_Robo', 'branch') IS NULL
    ALTER TABLE dbo.PY_Robo ADD branch VARCHAR(100) NULL;
IF COL_LENGTH('dbo.PY_Robo', 'executar_bot') IS NULL
    ALTER TABLE dbo.PY_Robo ADD executar_bot BIT NOT NULL CONSTRAINT DF_PY_Robo_executar_bot DEFAULT 1;
GO
IF OBJECT_ID('dbo.CK_PY_Robo_ambiente') IS NULL
    ALTER TABLE dbo.PY_Robo ADD CONSTRAINT CK_PY_Robo_ambiente CHECK (ambiente IS NULL OR ambiente IN ('DEV', 'QAS', 'PRD'));
GO
UPDATE r SET ambiente = UPPER(LTRIM(RTRIM(p.padrao)))
FROM dbo.PY_Robo r JOIN dbo.PY_RoboParametro p ON p.robo_id = r.id AND p.chave = 'ambiente'
WHERE r.ambiente IS NULL AND UPPER(LTRIM(RTRIM(p.padrao))) IN ('DEV', 'QAS', 'PRD');
UPDATE r SET branch = LEFT(LTRIM(RTRIM(p.padrao)), 100)
FROM dbo.PY_Robo r JOIN dbo.PY_RoboParametro p ON p.robo_id = r.id AND p.chave = 'branch'
WHERE r.branch IS NULL AND NULLIF(LTRIM(RTRIM(p.padrao)), '') IS NOT NULL;
UPDATE r SET executar_bot = 0
FROM dbo.PY_Robo r JOIN dbo.PY_RoboParametro p ON p.robo_id = r.id AND p.chave = 'executar_bot'
WHERE LOWER(LTRIM(RTRIM(p.padrao))) IN ('false', '0', 'nao', 'não');
UPDATE r SET caminho_repositorio = LTRIM(RTRIM(p.padrao))
FROM dbo.PY_Robo r JOIN dbo.PY_RoboParametro p ON p.robo_id = r.id AND p.chave = 'caminho_repositorio'
WHERE NULLIF(r.caminho_repositorio, '') IS NULL AND NULLIF(LTRIM(RTRIM(p.padrao)), '') IS NOT NULL;
DELETE FROM dbo.PY_RoboParametro
WHERE chave IN ('ambiente', 'branch', 'executar_bot', 'caminho_repositorio', 'nomebot');
GO

-- Índice usado pelo claim da fila e pela contagem de execuções em andamento
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_PY_FilaExecucao_status_criado' AND object_id = OBJECT_ID('dbo.PY_FilaExecucao'))
    CREATE INDEX IX_PY_FilaExecucao_status_criado ON dbo.PY_FilaExecucao (status, criado_em) INCLUDE (robo_id);
GO

-- Usado pelo agendador para não enfileirar de novo um agendamento que ainda tem execução PENDENTE
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_PY_FilaExecucao_agendamento_status' AND object_id = OBJECT_ID('dbo.PY_FilaExecucao'))
    CREATE INDEX IX_PY_FilaExecucao_agendamento_status ON dbo.PY_FilaExecucao (agendamento_id, status);
GO

-- Histórico por robô (aba Robôs, filtro de Execuções)
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_PY_FilaExecucao_robo' AND object_id = OBJECT_ID('dbo.PY_FilaExecucao'))
    CREATE INDEX IX_PY_FilaExecucao_robo ON dbo.PY_FilaExecucao (robo_id, id DESC) INCLUDE (status, fim);
GO

/* ----------------------------------------------------------------------------
   Opcional (recomendado): impedir JSON inválido gravado direto no banco
   ----------------------------------------------------------------------------
ALTER TABLE dbo.PY_FilaExecucao ADD CONSTRAINT CK_PY_FilaExecucao_parametros_json
    CHECK (parametros IS NULL OR ISJSON(parametros) = 1);
ALTER TABLE dbo.PY_Agendamento ADD CONSTRAINT CK_PY_Agendamento_parametros_json
    CHECK (parametros IS NULL OR ISJSON(parametros) = 1);
*/

-- Conferência: lista as tabelas e colunas criadas
SELECT t.name AS tabela, c.column_id, c.name AS coluna, TYPE_NAME(c.user_type_id) AS tipo, c.max_length, c.is_nullable
FROM sys.tables t JOIN sys.columns c ON c.object_id = t.object_id
WHERE t.name IN ('PY_Robo', 'PY_RoboParametro', 'PY_Agendamento', 'PY_FilaExecucao', 'PY_Usuario', 'PY_UsuarioRobo')
ORDER BY t.name, c.column_id;

"""
bootstrap_hypera.py
Ponto de entrada padrao para executar robos Python. Chamado pelo Automation Anywhere
(funcao "executar") ou pelo orquestrador (linha de comando). NAO muda entre robos:
o que muda e a pasta bots/<nomebot>/.

Fluxo de cada execucao:
1. Recebe um JSON: ambiente, nomebot, executar_bot, caminho_repositorio, branch, parametros
2. Clona ou atualiza o codigo do robo a partir do Azure DevOps (caminho_repositorio)
3. Cria (ou reaproveita) um venv isolado para o robo: bots/<nomebot>/.venv
4. Instala bots/<nomebot>/requirements.txt a partir do repositorio pip interno
5. Executa bots/<nomebot>/main.py <ambiente> <parametros> com o python do venv
6. Devolve um JSON com status "sucesso" ou "falha"

Isolar em venv por robo evita conflito de versao de lib entre robos diferentes
rodando na mesma VM (ex: robo A precisa de selenium 4.15, robo B de selenium 4.21).

Log: um arquivo por dia (logs/app_DDMMAAAA.log); cada execucao e acrescentada no arquivo do dia.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import time
import venv
from datetime import datetime
from urllib.parse import urlparse, parse_qs, unquote

# ------------------------------------------------------------------ configuracao
BASE_DIR = r"C:\RPA\Python"
BOTS_DIR = os.path.join(BASE_DIR, "bots")          # bots/<nomebot>: codigo do robo + .venv
REPOS_DIR = os.path.join(BOTS_DIR, "_repos")       # clones de repositorios com varios robos (subpasta)
LOG_DIR = os.path.join(BASE_DIR, "logs")

REPOSITORIO_PIP = r"\\flsprd09\Grupos\Tecnologia da Informacao\Repositório_Python\windows"

LOG_RETENCAO_DIAS = 30                              # logs app_*.log mais antigos que isso sao apagados
AMBIENTES_VALIDOS = ("DEV", "QAS", "PRD")              # mesmos nomes das branches dos robos

# ------------------------------------------------------------------ logs
os.makedirs(LOG_DIR, exist_ok=True)

log = logging.getLogger("bootstrap")
log.setLevel(logging.INFO)
log.propagate = False                               # evita duplicar mensagens via logger raiz
FORMATO_LOG = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

if not log.handlers:                                # console: um so, mesmo se o modulo for reimportado
    _console = logging.StreamHandler()
    _console.setFormatter(FORMATO_LOG)
    log.addHandler(_console)


def iniciar_log_execucao() -> logging.FileHandler:
    """Abre o log do dia (logs/app_DDMMAAAA.log) em modo de acrescentar.
    O arquivo e aberto a cada execucao: assim, se o AA mantiver a sessao Python aberta
    de um dia para o outro, cada execucao vai para o arquivo do dia certo."""
    caminho = os.path.join(LOG_DIR, datetime.now().strftime("app_%d%m%Y.log"))
    handler = logging.FileHandler(caminho, mode="a", encoding="utf-8")
    handler.setFormatter(FORMATO_LOG)
    log.addHandler(handler)
    log.info("=" * 100)                             # separa as execucoes dentro do arquivo do dia
    return handler


def encerrar_log_execucao(handler: logging.FileHandler) -> None:
    log.removeHandler(handler)
    handler.close()


def limpar_logs_antigos() -> None:
    """Apaga os app_*.log com mais de LOG_RETENCAO_DIAS dias."""
    limite = time.time() - LOG_RETENCAO_DIAS * 86400
    for nome in os.listdir(LOG_DIR):
        if nome.startswith("app_") and nome.endswith(".log"):
            caminho = os.path.join(LOG_DIR, nome)
            try:
                if os.path.getmtime(caminho) < limite:
                    os.remove(caminho)
            except OSError:
                pass                                # arquivo em uso ou ja removido: tenta na proxima


# ------------------------------------------------------------------ git
def rodar_git(args: list, cwd: str = None, descricao: str = "git") -> str:
    """Executa um comando git. Em erro, levanta RuntimeError com a mensagem do proprio git.
    GIT_TERMINAL_PROMPT=0: se faltar credencial, falha na hora em vez de esperar alguem digitar."""
    env_git = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    resultado = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env_git,
    )
    if resultado.returncode != 0:
        saida = (resultado.stderr or resultado.stdout or "").strip().splitlines()
        erros = [l for l in saida if l.lower().startswith(("fatal:", "error:"))]
        raise RuntimeError(f"{descricao} falhou: {' | '.join(erros or saida[-1:] or ['sem detalhes'])}")
    return resultado.stdout


def parse_caminho_repositorio(caminho_repositorio: str):
    """
    Aceita dois formatos de URL do Azure DevOps:
    1) .../_git/Repo?path=/automacoes/eco_bot   (formato com query string)
    2) .../_git/Repo/automacoes/eco_bot          (formato com path direto)
    Retorna (url_clone, subpasta). subpasta = None quando o repositorio e do proprio robo.
    """
    parsed = urlparse(caminho_repositorio)

    query = parse_qs(parsed.query)
    path_param = query.get("path", [None])[0]

    if path_param:
        url_clone = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        subpasta = unquote(path_param).strip("/") or None
    else:
        partes = parsed.path.split("/_git/")
        if len(partes) == 2:
            base = partes[0]
            resto = partes[1].split("/", 1)
            nome_repo = resto[0]
            subpasta = resto[1].strip("/") if len(resto) > 1 else None
            url_clone = f"{parsed.scheme}://{parsed.netloc}{base}/_git/{nome_repo}"
        else:
            url_clone = caminho_repositorio
            subpasta = None

    return url_clone, (subpasta or None)


def repo_existe(pasta: str) -> bool:
    """Verifica se ja existe um clone Git valido na pasta."""
    return os.path.isdir(os.path.join(pasta, ".git"))


def _url_sem_usuario(url: str) -> str:
    """'https://org@dev.azure.com/...' e 'https://dev.azure.com/...' são o mesmo repositório."""
    p = urlparse(url)
    return p._replace(netloc=p.netloc.split("@")[-1]).geturl() if p.netloc else url


def alinhar_origem(pasta: str, url_clone: str) -> None:
    """Se o repositório do robô foi renomeado ou movido (caminho_repositorio mudou no cadastro),
    aponta o 'origin' do clone que já existe para a URL nova antes de atualizar."""
    atual = rodar_git(["remote", "get-url", "origin"], cwd=pasta, descricao="Ler o remote origin").strip()
    if _url_sem_usuario(atual).rstrip("/").lower() != _url_sem_usuario(url_clone).rstrip("/").lower():
        log.info(f"[bootstrap] Repositorio mudou de endereco: {atual} -> {url_clone}. Atualizando o origin.")
        rodar_git(["remote", "set-url", "origin", url_clone], cwd=pasta, descricao="Atualizar o remote origin")


def atualizar_repo(pasta: str, branch: str = None) -> None:
    """Atualiza um clone existente. Se 'branch' for informada, garante que o repo esteja nela."""
    log.info(f"[bootstrap] Repositorio ja existe em {pasta}, atualizando.")
    if branch:
        rodar_git(["fetch", "origin", branch], cwd=pasta, descricao=f"Buscar a branch '{branch}'")
        rodar_git(["checkout", branch], cwd=pasta, descricao=f"Mudar para a branch '{branch}'")
    rodar_git(["pull"], cwd=pasta, descricao="Atualizar o repositorio (git pull)")
    log.info(f"[bootstrap] Repositorio atualizado em {pasta}.")


def clonar_repo(url_clone: str, pasta: str, branch: str = None, subpasta: str = None) -> None:
    """Clona o repositorio. Com subpasta, usa sparse checkout (baixa so aquela pasta)."""
    if os.path.exists(pasta):
        log.info(f"[bootstrap] Pasta existe sem clone valido, removendo: {pasta}")
        shutil.rmtree(pasta)
    os.makedirs(os.path.dirname(pasta), exist_ok=True)

    log.info(f"[bootstrap] Clonando | Repo={url_clone} | Subpasta={subpasta or '(raiz)'} | Branch={branch or '(padrao)'}")
    comando = ["clone"]
    if subpasta:
        comando += ["--filter=blob:none", "--no-checkout"]
    if branch:
        comando += ["--branch", branch]
    rodar_git(comando + [url_clone, pasta], descricao="Clonar o repositorio")

    if subpasta:
        rodar_git(["sparse-checkout", "init", "--cone"], cwd=pasta, descricao="Configurar sparse checkout")
        rodar_git(["sparse-checkout", "set", subpasta], cwd=pasta, descricao="Selecionar a subpasta")
        rodar_git(["checkout"] + ([branch] if branch else []), cwd=pasta, descricao="Checkout")


def sincronizar_subpasta(pasta_repo: str, subpasta: str, pasta_bot: str) -> None:
    """Copia o conteudo da subpasta do repositorio para bots/<nomebot>.
    Sobrescreve os arquivos do robo; mantem o que nao vem do repositorio (.venv, saidas do robo)."""
    origem = os.path.join(pasta_repo, *subpasta.split("/"))
    if not os.path.isdir(origem):
        raise FileNotFoundError(f"A pasta '{subpasta}' nao foi encontrada no repositorio. Verifique o caminho.")
    log.info(f"[bootstrap] Copiando '{subpasta}' para {pasta_bot}")
    shutil.copytree(origem, pasta_bot, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git"))


def garantir_bot(caminho_repositorio: str, pasta_bot: str, branch: str = None) -> None:
    """Deixa o codigo do robo atualizado em bots/<nomebot>.

    - Repositorio do proprio robo (sem subpasta): o clone fica direto em bots/<nomebot>.
    - Repositorio com varios robos (com subpasta): o clone fica em bots/_repos/<nomebot>
      (sparse checkout, so a subpasta) e o conteudo da subpasta e copiado para bots/<nomebot>.
      Assim o git nunca ve arquivos movidos e o 'git pull' funciona em todas as execucoes.
    """
    url_clone, subpasta = parse_caminho_repositorio(caminho_repositorio)
    log.info(f"[bootstrap] URL clone={url_clone} | Subpasta={subpasta or '(raiz)'} | Branch={branch or '(padrao)'}")

    if not subpasta:
        if repo_existe(pasta_bot):
            alinhar_origem(pasta_bot, url_clone)
            atualizar_repo(pasta_bot, branch)
        else:
            clonar_repo(url_clone, pasta_bot, branch)
        return

    pasta_repo = os.path.join(REPOS_DIR, os.path.basename(pasta_bot))
    if repo_existe(pasta_repo):
        alinhar_origem(pasta_repo, url_clone)
        rodar_git(["sparse-checkout", "set", subpasta], cwd=pasta_repo, descricao="Selecionar a subpasta")
        atualizar_repo(pasta_repo, branch)
    else:
        clonar_repo(url_clone, pasta_repo, branch, subpasta)

    # Layout antigo (clone direto em bots/<nomebot> com conteudo movido): o .git de la nao serve mais
    git_antigo = os.path.join(pasta_bot, ".git")
    if os.path.isdir(git_antigo):
        shutil.rmtree(git_antigo, ignore_errors=True)

    sincronizar_subpasta(pasta_repo, subpasta, pasta_bot)


# ------------------------------------------------------------------ venv e dependencias
def diretorio_bot(nome_bot: str) -> str:
    pasta = os.path.join(BOTS_DIR, nome_bot)
    os.makedirs(pasta, exist_ok=True)
    return pasta


def diretorio_venv(nome_bot: str) -> str:
    return os.path.join(diretorio_bot(nome_bot), ".venv")


def diretorio_python_venv(nome_bot: str) -> str:
    venv_dir = diretorio_venv(nome_bot)
    if os.name == "nt":
        return os.path.join(venv_dir, "Scripts", "python.exe")
    return os.path.join(venv_dir, "bin", "python")


def garantir_venv(nome_bot: str) -> None:
    """Equivalente a 'python -m venv', mas via API (venv.EnvBuilder) - cria so se nao existir."""
    venv_dir = diretorio_venv(nome_bot)
    if os.path.exists(diretorio_python_venv(nome_bot)):
        log.info(f"[bootstrap] venv de '{nome_bot}' ja existe, reutilizando.")
        return
    log.info(f"[bootstrap] Criando venv para '{nome_bot}' em {venv_dir}...")
    venv.EnvBuilder(with_pip=True).create(venv_dir)
    log.info("[bootstrap] venv criado.")


def instalar_dependencias(nome_bot: str) -> None:
    """Garante o venv e instala o requirements.txt a partir do repositorio pip interno."""
    garantir_venv(nome_bot)

    requirements_path = os.path.join(diretorio_bot(nome_bot), "requirements.txt")
    if not os.path.exists(requirements_path):
        log.info(f"[bootstrap] requirements.txt nao encontrado para '{nome_bot}', pulando instalacao.")
        return

    if not os.path.isdir(REPOSITORIO_PIP):
        raise FileNotFoundError(f"Repositorio pip interno inacessivel: {REPOSITORIO_PIP}")

    log.info(f"[bootstrap] Instalando dependencias de '{nome_bot}' (repositorio interno)...")
    resultado = subprocess.run([
        diretorio_python_venv(nome_bot), "-m", "pip", "install", "-r", requirements_path,
        "--no-index",
        "--find-links", REPOSITORIO_PIP,
        "--disable-pip-version-check",
    ], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if resultado.returncode != 0:
        log.error(f"[bootstrap] pip falhou para '{nome_bot}':\n{resultado.stdout}\n{resultado.stderr}")
        ultima = (resultado.stderr or "").strip().splitlines()[-1:] or ["sem detalhes"]
        raise RuntimeError(f"pip install falhou para '{nome_bot}': {ultima[0]}")

    log.info(f"[bootstrap] Dependencias de '{nome_bot}' instaladas com sucesso!")


# ------------------------------------------------------------------ execucao do robo
def rodar_bot(nome_bot: str, ambiente: str, params: str) -> tuple:
    """Executa bots/<nomebot>/main.py <ambiente> <params> com o python do venv.
    Devolve (codigo_saida, stdout). Codigo != 0 so vira excecao se o robo nao
    deixou resposta no stdout; senao quem decide e o status do JSON do robo."""
    main_path = os.path.join(diretorio_bot(nome_bot), "main.py")
    if not os.path.exists(main_path):
        raise FileNotFoundError(f"main.py nao encontrado em bots/{nome_bot}/")

    log.info(f"[bootstrap] Executando '{nome_bot}' (ambiente={ambiente})...")

    # O robo escreve e o bootstrap le sempre em UTF-8 (independe da codificacao padrao do Windows)
    env_bot = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    resultado = subprocess.run(
        [diretorio_python_venv(nome_bot), main_path, ambiente, params],
        cwd=diretorio_bot(nome_bot),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env_bot,
    )

    resposta = (resultado.stdout or "").strip()
    erro_tecnico = (resultado.stderr or "").strip()

    if erro_tecnico:
        log.info(f"[bootstrap] stderr de '{nome_bot}':\n{erro_tecnico}")

    if resposta:
        log.info(f"[bootstrap] stdout de '{nome_bot}':\n{resposta}")

    if not resposta:
        detalhe = f": {erro_tecnico.splitlines()[-1]}" if erro_tecnico else ""
        if resultado.returncode != 0:
            raise RuntimeError(f"Bot '{nome_bot}' terminou com erro (codigo {resultado.returncode}){detalhe}")
        raise RuntimeError(f"Bot '{nome_bot}' terminou sem produzir uma resposta no stdout.")

    log.info(f"[bootstrap] '{nome_bot}' terminou com codigo {resultado.returncode}.")
    return resultado.returncode, resposta


def executar(params: str) -> str:
    """
    Chamada pelo AA: 'Python script: Execute function "executar" with parameter $vParams$'.
    params: JSON com
      ambiente            DEV | QAS | PRD (padrao DEV)
      nomebot             nome da pasta do robo em bots/ (obrigatorio)
      executar_bot        "True" | "False" (False = so atualiza codigo e dependencias)
      caminho_repositorio URL do Azure DevOps (vazio = usa o codigo que ja esta na maquina)
      branch              opcional; vazio = branch padrao do repositorio
      parametros          objeto repassado ao main.py do robo
    Retorna JSON: {"status": "sucesso"|"falha", "bot", "ambiente", "mensagem", "resposta", "log"}
    """
    handler = iniciar_log_execucao()
    limpar_logs_antigos()
    ambiente = None
    nome_bot = None
    resposta = None
    try:
        log.info(f"[bootstrap] Iniciando bootstrap com parametros: {params}")
        dados = json.loads(params)
        ambiente = str(dados.get("ambiente") or "DEV").strip().upper()
        nome_bot = (dados.get("nomebot") or "").strip()
        rodar = str(dados.get("executar_bot", "True")).strip().lower() == "true"
        caminho_git = (dados.get("caminho_repositorio") or "").strip()
        branch = (dados.get("branch") or "").strip() or None
        parametros = json.dumps(dados.get("parametros") or {}, ensure_ascii=False)

        if ambiente not in AMBIENTES_VALIDOS:
            raise ValueError(f"Ambiente informado ({ambiente}) nao e valido. Valores permitidos: {', '.join(AMBIENTES_VALIDOS)}")
        if not nome_bot:
            raise ValueError('Campo "nomebot" nao informado na entrada JSON.')

        log.info(
            f"[bootstrap] Ambiente={ambiente} | Bot={nome_bot} | ExecutarBot={rodar} "
            f"| Caminho Git={caminho_git or '(nao informado)'} | Branch={branch or '(padrao)'}"
        )

        if caminho_git:
            garantir_bot(caminho_git, diretorio_bot(nome_bot), branch)

        instalar_dependencias(nome_bot)

        if rodar:
            codigo, saida = rodar_bot(nome_bot, ambiente, parametros)
            try:
                resposta = json.loads(saida.splitlines()[-1])
            except json.JSONDecodeError as erro:
                raise RuntimeError(
                    f"Bot '{nome_bot}' (codigo {codigo}) retornou um JSON invalido na ultima linha do stdout."
                ) from erro

            # O robo decide o resultado: status "falha" no JSON ou codigo de saida != 0 => bootstrap falha
            status_bot = str(resposta.get("status", "")).strip().lower() if isinstance(resposta, dict) else ""
            if status_bot == "falha" or codigo != 0:
                mensagem_bot = resposta.get("message") or resposta.get("mensagem") if isinstance(resposta, dict) else None
                raise RuntimeError(
                    f"Bot '{nome_bot}' retornou falha (codigo {codigo})"
                    + (f": {mensagem_bot}" if mensagem_bot else "")
                )
            log.info(f"[bootstrap] Rodou com sucesso Bot={nome_bot} no Ambiente={ambiente}")

        payload = {
            "status": "sucesso",
            "bot": nome_bot,
            "ambiente": ambiente,
            "mensagem": "Bootstrap concluido com sucesso.",
            "resposta": resposta,
        }

    except Exception as e:
        log.error(f"[bootstrap] Erro ao executar bootstrap: {e}", exc_info=resposta is None)
        payload = {
            "status": "falha",
            "bot": nome_bot,
            "ambiente": ambiente,
            "mensagem": str(e),
            "resposta": resposta,   # JSON do robo, quando ele chegou a responder (ex.: pendencias)
        }

    payload["log"] = handler.baseFilename
    log.info(f"[bootstrap] Payload de retorno: {payload}")
    encerrar_log_execucao(handler)
    return json.dumps(payload, ensure_ascii=False)


if __name__ == "__main__":
    # Orquestrador: o JSON chega como 1o argumento (ou na variavel ORQ_BOOTSTRAP_JSON).
    # Sem nada: usa o parametro de teste local abaixo.
    if len(sys.argv) > 1 and sys.argv[1].lstrip().startswith("{"):
        parametro = sys.argv[1]
    elif os.getenv("ORQ_BOOTSTRAP_JSON"):
        parametro = os.environ["ORQ_BOOTSTRAP_JSON"]
    else:
        parametro = '{"ambiente": "DEV", "nomebot": "EcoBot", "executar_bot": "True", "branch": "DEV", "caminho_repositorio": "https://hypera@dev.azure.com/hypera/Repositorio_Automacoes_Python/_git/EcoBot"}'

    resposta = executar(parametro)
    print(f"Bootstrap finalizado com status: {resposta}", flush=True)

    # Codigo de saida: 0 = sucesso, 1 = falha (o orquestrador usa isso para marcar SUCESSO/ERRO)
    sys.exit(0 if json.loads(resposta).get("status") == "sucesso" else 1)

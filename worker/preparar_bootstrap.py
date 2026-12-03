"""Garante que o bootstrap (ORQ_BOOTSTRAP) existe no runner, baixando do Git quando falta.

Roda sozinho quando o worker inicia. Também pode ser chamado à mão, na instalação de um runner:

    env\\Scripts\\python worker\\preparar_bootstrap.py

Configuração (worker\\.env):
    ORQ_BOOTSTRAP           caminho do bootstrap no runner (ex.: C:\\RPA\\Python\\bootstrap.py)
    ORQ_BOOTSTRAP_REPO      URL do repositório Git do bootstrap. Vazio = não baixa nada.
    ORQ_BOOTSTRAP_BRANCH    branch a usar (padrão: main). Ex.: DEV, QAS, main
    ORQ_BOOTSTRAP_ATUALIZAR 1 = além de baixar quando falta, faz git pull a cada início do worker

O repositório é baixado na pasta do ORQ_BOOTSTRAP (a pasta raiz, onde também ficam bots\\ e logs\\).
Se a pasta já tiver outros arquivos, o clone é feito ali mesmo (git init + fetch), sem apagar nada
que não esteja no repositório.
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

from config import CFG

log = logging.getLogger("bootstrap")


def _git(args: list[str], cwd: Path | None = None) -> str:
    """Roda um comando git. GIT_TERMINAL_PROMPT=0: sem credencial, falha na hora em vez de travar o serviço."""
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    if r.returncode != 0:
        linhas = (r.stderr or r.stdout or "").strip().splitlines()
        erros = [l for l in linhas if l.lower().startswith(("fatal:", "error:", "remote:"))]
        raise RuntimeError(f"git {args[0]} falhou: {' | '.join(erros or linhas[-1:] or ['sem detalhes'])}")
    return r.stdout


def _baixar(repo: str, branch: str, pasta: Path) -> None:
    if not pasta.exists() or not any(pasta.iterdir()):
        log.info("Clonando o bootstrap de %s (branch %s) em %s", repo, branch, pasta)
        pasta.parent.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--branch", branch, repo, str(pasta)])
        return
    # Pasta já existe com outras coisas (bots\, logs\...): transforma em clone sem apagar o que não é do repositório
    if not (pasta / ".git").is_dir():
        log.info("Pasta %s já existe: baixando o bootstrap dentro dela (git init + fetch)", pasta)
        _git(["init"], cwd=pasta)
        _git(["remote", "add", "origin", repo], cwd=pasta)
    else:
        _git(["remote", "set-url", "origin", repo], cwd=pasta)
    _git(["fetch", "origin", f"{branch}:refs/remotes/origin/{branch}"], cwd=pasta)
    _git(["checkout", "-f", "-B", branch, f"origin/{branch}"], cwd=pasta)
    _git(["branch", f"--set-upstream-to=origin/{branch}", branch], cwd=pasta)


def garantir_bootstrap() -> bool:
    """True se o bootstrap está no lugar ao final. Nunca levanta exceção: o worker segue rodando
    (sem bootstrap as execuções terminam em ERRO com a mensagem do motivo)."""
    arquivo = Path(CFG.bootstrap)
    pasta = arquivo.parent
    repo, branch = CFG.bootstrap_repo, CFG.bootstrap_branch
    try:
        if arquivo.is_file():
            if repo and CFG.bootstrap_atualizar and (pasta / ".git").is_dir():
                log.info("Atualizando o bootstrap (git pull, branch %s)", branch)
                _git(["remote", "set-url", "origin", repo], cwd=pasta)
                _git(["fetch", "origin", f"{branch}:refs/remotes/origin/{branch}"], cwd=pasta)
                _git(["checkout", "-B", branch, f"origin/{branch}"], cwd=pasta)
            log.info("Bootstrap encontrado: %s", arquivo)
            return True
        if not repo:
            log.error("Bootstrap não encontrado em %s e ORQ_BOOTSTRAP_REPO está vazio: "
                      "copie o bootstrap para lá ou informe o repositório no worker\\.env", arquivo)
            return False
        _baixar(repo, branch, pasta)
    except Exception as e:  # noqa: BLE001 - qualquer falha vira log, o worker não cai por isso
        log.error("Não foi possível baixar/atualizar o bootstrap: %s", e)
        return arquivo.is_file()

    if arquivo.is_file():
        log.info("Bootstrap baixado: %s (branch %s)", arquivo, branch)
        return True
    achados = sorted(p.name for p in pasta.glob("*.py"))
    log.error("Repositório baixado, mas %s não existe. Arquivos .py na pasta: %s. "
              "Ajuste ORQ_BOOTSTRAP para o nome certo.", arquivo.name, ", ".join(achados) or "nenhum")
    return False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    raise SystemExit(0 if garantir_bootstrap() else 1)

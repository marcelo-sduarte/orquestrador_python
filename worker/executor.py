"""Executa um job: chama o bootstrap.py, envia sinal de vida, trata cancelamento e timeout."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from datetime import datetime

import db
from config import CFG
from processos import matar_arvore

log = logging.getLogger("executor")

# Chaves do próprio bootstrap: se aparecerem nos parâmetros do formulário, vão para o topo do JSON
CHAVES_BOOTSTRAP = ("ambiente", "executar_bot", "caminho_repositorio", "branch")


def executar(job: db.Job, parar) -> None:
    CFG.pasta_logs.mkdir(parents=True, exist_ok=True)
    arq_log = CFG.pasta_logs / f"{datetime.now():%Y%m%d}_{job.robo_nome}_{job.id}.log"

    try:
        params_robo = json.loads(job.parametros or "{}")
    except json.JSONDecodeError as e:
        db.finalizar(job.id, "ERRO", None, f"parametros não é JSON válido: {e}")
        return

    # JSON no formato que o bootstrap espera (o mesmo que o Automation Anywhere envia).
    # Valores do topo, do mais fraco para o mais forte: worker (.env) < cadastro do robô <
    # o que foi escolhido na execução/agendamento (combos do bootstrap, que vêm em "parametros").
    # O resto de "parametros" são os parâmetros próprios do robô (o bootstrap repassa ao main.py).
    topo = {
        "ambiente": job.ambiente or CFG.ambiente,
        "nomebot": job.robo_nome,
        "executar_bot": "True" if job.executar_bot else "False",
        "caminho_repositorio": job.caminho_repositorio or "",
    }
    if job.branch:
        topo["branch"] = job.branch
    params_robo = dict(params_robo) if isinstance(params_robo, dict) else {}
    for chave in CHAVES_BOOTSTRAP:
        if chave in params_robo and str(params_robo[chave]).strip() != "":
            valor = params_robo.pop(chave)
            topo[chave] = str(valor) if chave == "executar_bot" else valor
    entrada_bootstrap = json.dumps({**topo, "parametros": params_robo}, ensure_ascii=False)

    env = os.environ.copy()
    env.update({
        "ORQ_EXECUCAO_ID": str(job.id),
        "ORQ_ROBO": job.robo_nome,
        "ORQ_PARAMS": job.parametros or "{}",      # só os parâmetros do robô
        "ORQ_BOOTSTRAP_JSON": entrada_bootstrap,    # JSON completo do bootstrap
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",  # log aparece em tempo real no arquivo
    })

    # Caminho errado no worker\.env vira mensagem clara (em vez de só "WinError 2")
    faltando = [f"{nome}={caminho}" for nome, caminho in (("ORQ_PYTHON", CFG.python_exe), ("ORQ_BOOTSTRAP", CFG.bootstrap))
                if not os.path.isfile(caminho)]
    if faltando:
        db.finalizar(job.id, "ERRO", None, "Arquivo não encontrado neste runner: " + " | ".join(faltando)
                     + ". Corrija o worker\\.env e reinicie o worker.")
        return

    # O JSON também vai como 1º argumento (subprocess cuida das aspas no Windows)
    cmd = [CFG.python_exe, CFG.bootstrap, entrada_bootstrap]
    log.info("Job %s: iniciando %s %s | %s", job.id, CFG.python_exe, CFG.bootstrap, entrada_bootstrap)

    with open(arq_log, "w", encoding="utf-8", errors="replace") as saida:
        try:
            # executa o bootstrap (que chama o main.py do robô). O processo filho é monitorado abaixo.
            proc = subprocess.Popen(
                cmd, stdout=saida, stderr=subprocess.STDOUT, env=env,
                cwd=os.path.dirname(CFG.bootstrap) or None,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except OSError as e:
            db.finalizar(job.id, "ERRO", None, f"Falha ao iniciar processo: {e}")
            return

        limite = time.monotonic() + job.timeout_min * 60
        status, mensagem = None, None
        pid_registrado = False
        proximo_log = time.monotonic() + CFG.log_parcial_s

        # A partir daqui o robô está rodando: nenhuma exceção pode sair deste bloco deixando o
        # processo sem supervisão. Erro inesperado => mata a árvore do robô antes de propagar.
        try:
            while proc.poll() is None:
                # Banco fora do ar não derruba a supervisão: tenta de novo no próximo ciclo
                if not pid_registrado:
                    try:
                        db.registrar_inicio(job.id, proc.pid, str(arq_log))
                        pid_registrado = True
                    except Exception:
                        log.exception("Job %s: falha ao registrar o pid %s (tenta de novo)", job.id, proc.pid)

                try:
                    cancelar, status_banco = db.sinal_de_vida_e_cancelamento(job.id)
                except Exception:
                    log.exception("Job %s: falha ao gravar o sinal de vida", job.id)
                    cancelar, status_banco = False, "EXECUTANDO"

                if cancelar:
                    status, mensagem = "CANCELADO", "Cancelado pelo usuário"
                elif status_banco != "EXECUTANDO":
                    # Marcada como órfã (ficou sem sinal de vida, ex.: banco fora): a vaga do robô já foi
                    # liberada e outra execução pode começar. Encerra esta para não rodar em duplicidade.
                    status, mensagem = "ERRO", ("Encerrado: execução tinha sido marcada como órfã "
                                                f"(status {status_banco}) enquanto o banco estava fora")
                elif time.monotonic() > limite:
                    status, mensagem = "TIMEOUT", f"Excedeu {job.timeout_min} min"
                elif parar.is_set():
                    status, mensagem = "ERRO", "Worker encerrado durante a execução"

                # Log parcial no banco: o front acompanha a execução de qualquer runner
                if not status and time.monotonic() >= proximo_log:
                    proximo_log = time.monotonic() + CFG.log_parcial_s
                    try:
                        saida.flush()
                        db.salvar_log(job.id, ler_final(arq_log, LOG_PARCIAL_MAX))
                    except Exception:
                        log.exception("Job %s: falha ao copiar o log parcial para o banco", job.id)

                if status:
                    log.warning("Job %s: %s — matando processo %s", job.id, mensagem, proc.pid)
                    matar_arvore(proc.pid)
                    break

                try:
                    proc.wait(timeout=CFG.intervalo_sinal_s)
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            log.exception("Job %s: erro inesperado na supervisão — matando processo %s", job.id, proc.pid)
            matar_arvore(proc.pid)
            raise

        exit_code = proc.wait()

    retorno = ler_retorno_bootstrap(arq_log)
    resultado = json.dumps(retorno, ensure_ascii=False) if retorno else None

    if status is not None:
        exit_code = None  # processo foi morto pelo worker; o código de saída não significa nada
    else:
        status = "SUCESSO" if exit_code == 0 else "ERRO"
        # O retorno do bootstrap manda: "falha" vira ERRO mesmo se o processo saiu com 0
        if retorno and str(retorno.get("status", "")).lower() == "falha":
            status = "ERRO"
        if status == "ERRO":
            mensagem = (retorno or {}).get("mensagem") or _ultimas_linhas(arq_log)
    _finalizar_com_retentativa(job.id, status, exit_code, mensagem, resultado, parar,
                               log_texto=ler_final(arq_log, LOG_FINAL_MAX))
    log.info("Job %s finalizado: %s (exit %s)", job.id, status, exit_code)


def _finalizar_com_retentativa(job_id, status, exit_code, mensagem, resultado, parar,
                               log_texto: str | None = None, tentativas: int = 6) -> None:
    """O robô já terminou: se o banco estiver fora, tenta gravar o resultado mais algumas vezes
    em vez de perder o status (a linha ficaria EXECUTANDO até virar órfã)."""
    for n in range(1, tentativas + 1):
        try:
            db.finalizar(job_id, status, exit_code, mensagem, resultado, log_texto)
            return
        except Exception:
            if n == tentativas:
                raise
            log.exception("Job %s: falha ao gravar o resultado (tentativa %s/%s)", job_id, n, tentativas)
            parar.wait(CFG.intervalo_sinal_s)


LOG_PARCIAL_MAX = 256 * 1024     # durante a execução: só o final do log vai para o banco
LOG_FINAL_MAX = 1024 * 1024      # ao terminar


def ler_final(caminho, max_bytes: int) -> str | None:
    """Final do arquivo de log (até max_bytes), em texto. None se não der para ler."""
    try:
        with open(caminho, "rb") as f:
            f.seek(0, os.SEEK_END)
            tamanho = f.tell()
            f.seek(max(0, tamanho - max_bytes))
            texto = f.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    return ("... (início do log omitido)\n" + texto) if tamanho > max_bytes else texto


def ler_retorno_bootstrap(caminho) -> dict | None:
    """Procura, de baixo para cima, a última linha do log com um JSON que tenha "status"
    (o bootstrap imprime: 'Bootstrap finalizado com status: {...}')."""
    try:
        with open(caminho, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))  # só o final do arquivo
            linhas = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for linha in reversed(linhas):
        inicio = linha.find("{")
        if inicio < 0:
            continue
        try:
            dados = json.loads(linha[inicio:])
        except json.JSONDecodeError:
            continue
        if isinstance(dados, dict) and "status" in dados:
            return dados
    return None


def _ultimas_linhas(caminho, n: int = 15) -> str:
    try:
        with open(caminho, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""

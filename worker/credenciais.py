"""Sincroniza as credenciais 'windows' do banco com o Gerenciador de Credenciais desta VM.

A cada ORQ_CREDENCIAIS_S segundos (padrão 60):
  * grava/atualiza no cofre do Windows as credenciais 'windows' cadastradas na tela Credenciais
  * apaga do cofre as que foram excluídas ou passaram para o Azure
  * registra em PY_CredencialSync se deu certo nesta VM (a tela mostra por runner)

O cofre é o do usuário que roda o serviço do worker. Os robôs são processos filhos do worker
(mesmo usuário), então leem a credencial com orq_credenciais.obter_credencial("NOME").

Ligado em worker.py com credenciais.iniciar(parar).
"""
from __future__ import annotations

import logging
import os
import threading

import cofre
import db
from config import CFG

log = logging.getLogger("credenciais")

# Tira a chave do ambiente: os robôs herdam o ambiente do worker e não devem conseguir decifrar o banco
CHAVE = os.environ.pop("ORQ_CHAVE_CREDENCIAIS", "").strip()
INTERVALO_S = max(15, int(os.getenv("ORQ_CREDENCIAIS_S", "60")))

SQL_UPSERT = """
MERGE PY_CredencialSync AS s
USING (SELECT ? AS credencial_id, ? AS worker) AS n
   ON s.credencial_id = n.credencial_id AND s.worker = n.worker
WHEN MATCHED THEN UPDATE SET versao = ?, sincronizado_em = SYSDATETIME(), erro = ?
WHEN NOT MATCHED THEN INSERT (credencial_id, worker, versao, sincronizado_em, erro)
     VALUES (n.credencial_id, n.worker, ?, SYSDATETIME(), ?);
"""

_avisado: set[str] = set()


def _avisar_uma_vez(chave: str, msg: str, *args) -> None:
    if chave not in _avisado:
        _avisado.add(chave)
        log.warning(msg, *args)


def sincronizar() -> None:
    with db.conexao() as con:
        cur = con.cursor()
        cur.execute("SELECT id, nome, usuario, segredo_cifrado, versao FROM PY_Credencial WHERE provedor = 'windows'")
        credenciais = cur.fetchall()

    if not cofre.WINDOWS:
        if credenciais:
            _avisar_uma_vez("so", "Credenciais 'windows' cadastradas, mas este worker não roda no Windows: ignoradas")
        return

    problema_chave = cofre.chave_valida(CHAVE) if credenciais else None
    resultados: list[tuple[int, int | None, str | None]] = []
    for cid, nome, usuario, cifrado, versao in credenciais:
        alvo = cofre.alvo_windows(nome)
        try:
            if problema_chave:
                raise ValueError(problema_chave)
            senha = cofre.decifrar(CHAVE, cifrado or "")
            desejado = (usuario or "", senha)
            if cofre.ler_windows(alvo) != desejado:  # só regrava se mudou
                cofre.gravar_windows(alvo, *desejado)
                log.info("Credencial %s gravada no cofre do Windows (versão %s)", nome, versao)
            resultados.append((cid, versao, None))
        except Exception as e:
            _avisar_uma_vez(f"{nome}:{versao}:{e}", "Credencial %s não sincronizada: %s", nome, e)
            resultados.append((cid, None, str(e)[:500]))

    # Remove do cofre o que não é mais 'windows' (excluída na tela ou passou para o Azure)
    validos = {cofre.alvo_windows(nome).lower() for _, nome, *_ in credenciais}
    for alvo in cofre.listar_windows():
        if alvo.lower() not in validos:
            cofre.apagar_windows(alvo)
            log.info("Credencial %s removida do cofre do Windows", alvo)

    with db.conexao() as con:
        cur = con.cursor()
        for cid, versao, erro in resultados:
            cur.execute(SQL_UPSERT, cid, CFG.worker_nome, versao, erro, versao, erro)


def iniciar(parar: threading.Event) -> threading.Thread:
    """Thread em segundo plano; para junto com o worker."""

    def laco():
        while not parar.is_set():
            try:
                sincronizar()
            except Exception as e:
                if "42S02" in str(e):  # tabela não existe: banco sem o sql/credenciais.sql
                    _avisar_uma_vez("sem_tabela", "Tabelas de credenciais não existem no banco: rode sql/credenciais.sql "
                                    "(a sincronização de credenciais fica parada até lá; o resto do worker funciona)")
                else:
                    log.exception("Falha ao sincronizar credenciais (banco indisponível?) — tentando de novo")
            parar.wait(INTERVALO_S)

    t = threading.Thread(target=laco, name="credenciais", daemon=True)
    t.start()
    return t

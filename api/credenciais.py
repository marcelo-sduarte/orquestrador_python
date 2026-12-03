"""Tela Credenciais (só administrador): cadastro de usuário/senha que os robôs usam.

A senha nunca volta para o front nem aparece em log. Onde ela fica depende do provedor
escolhido em cada credencial (veja comum/cofre.py):

* windows - cifrada no banco; cada worker grava no Gerenciador de Credenciais da sua VM
* azure   - gravada direto no Azure Key Vault; o banco guarda só nome e usuário

Ligado ao app em main.py com credenciais.registrar(app).
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Body, FastAPI, Request
from fastapi.responses import JSONResponse

import config  # noqa: F401  (carrega o api/.env antes de ler as variáveis abaixo)
import cofre
import db

# Lida uma vez; o worker usa a mesma chave para decifrar
CHAVE = os.getenv("ORQ_CHAVE_CREDENCIAIS", "").strip()

router = APIRouter(prefix="/api/credenciais", tags=["Credenciais"])


class ErroCredencial(Exception):
    def __init__(self, status: int, mensagem: str):
        self.status, self.mensagem = status, mensagem


def registrar(app: FastAPI) -> None:
    """Chame em main.py ANTES de montar o front (app.mount('/', ...))."""
    app.include_router(router)
    app.add_exception_handler(ErroCredencial, lambda _r, e: JSONResponse({"erro": e.mensagem}, status_code=e.status))


def _dt(col: str) -> str:
    return f"CONVERT(varchar(19), {col}, 120)"


def _provedores() -> dict:
    return {
        "windows": cofre.chave_valida(CHAVE),
        "azure": cofre.azure_indisponivel(),
    }


@router.get("/provedores", summary="Quais provedores estão configurados neste servidor (e o motivo se não estiverem)")
def provedores():
    motivos = _provedores()
    return {
        "prefixo": cofre.prefixo(),
        "windows": {"disponivel": motivos["windows"] is None, "motivo": motivos["windows"]},
        "azure": {"disponivel": motivos["azure"] is None, "motivo": motivos["azure"],
                  "key_vault": cofre.url_key_vault() or None},
    }


@router.get("", summary="Listar credenciais (sem as senhas) e a sincronização nos runners")
def listar():
    linhas = db.query(f"""SELECT id, nome, descricao, provedor, usuario, versao,
                                 {_dt('atualizado_em')} AS atualizado_em, atualizado_por
                          FROM PY_Credencial ORDER BY nome""")
    sync = db.query(f"""SELECT credencial_id, worker, versao, {_dt('sincronizado_em')} AS sincronizado_em, erro
                        FROM PY_CredencialSync ORDER BY worker""")
    for c in linhas:
        c["runners"] = [
            {"worker": s["worker"], "sincronizado_em": s["sincronizado_em"], "erro": s["erro"],
             "atualizado": s["versao"] == c["versao"]}
            for s in sync if s["credencial_id"] == c["id"]
        ] if c["provedor"] == "windows" else []
        c["alvo"] = cofre.alvo_windows(c["nome"]) if c["provedor"] == "windows" else cofre.segredo_azure(c["nome"])
    return linhas


def _validar(body: dict, atual: dict | None) -> dict:
    provedor = str(body.get("provedor") or "").strip().lower()
    if provedor not in cofre.PROVEDORES:
        raise ErroCredencial(400, "Escolha o provedor: windows ou azure")
    if (motivo := _provedores()[provedor]):
        raise ErroCredencial(400, f"Provedor {provedor} indisponível neste servidor: {motivo}")

    usuario = str(body.get("usuario") or "").strip()
    descricao = str(body.get("descricao") or "").strip()
    senha = body.get("senha")
    senha = "" if senha is None else str(senha)
    if len(usuario) > 256:
        raise ErroCredencial(400, "Usuário: no máximo 256 caracteres")
    if len(descricao) > 300:
        raise ErroCredencial(400, "Descrição: no máximo 300 caracteres")
    if len(senha) > cofre.SENHA_MAX:
        raise ErroCredencial(400, f"Senha: no máximo {cofre.SENHA_MAX} caracteres")
    # A senha antiga não é lida de volta: é obrigatória ao criar e ao trocar de provedor
    if not senha and (atual is None or atual["provedor"] != provedor):
        raise ErroCredencial(400, "Informe a senha" if atual is None else "Ao trocar de provedor, informe a senha de novo")

    d = {"provedor": provedor, "usuario": usuario or None, "descricao": descricao or None, "senha": senha or None}
    if atual is None:
        nome = str(body.get("nome") or "").strip()
        if not cofre.NOME_VALIDO.match(nome):
            raise ErroCredencial(400, "Nome: 2 a 60 caracteres, só letras, números e hífen (ex.: SAP-PRD)")
        d["nome"] = nome
    return d


def _gravar_no_provedor(nome: str, d: dict, atual: dict | None) -> str | None:
    """Grava a senha onde ela deve ficar. Devolve o valor da coluna segredo_cifrado."""
    if d["provedor"] == "azure":
        if d["senha"]:
            cofre.gravar_azure(nome, d["usuario"] or "", d["senha"])
        elif atual and (d["usuario"] or None) != (atual["usuario"] or None):
            # Só o usuário mudou: regrava no Key Vault mantendo a senha que já está lá
            lido = cofre.ler_azure(nome)
            if lido is None:
                raise ErroCredencial(409, "O segredo não existe mais no Key Vault: informe a senha de novo")
            cofre.gravar_azure(nome, d["usuario"] or "", lido[1])
        return None
    if d["senha"]:
        return cofre.cifrar(CHAVE, d["senha"])
    return atual["segredo_cifrado"] if atual else None


@router.post("", status_code=201, summary="Criar credencial")
def criar(request: Request, body: dict = Body(default={})):
    d = _validar(body, None)
    if db.um("SELECT id FROM PY_Credencial WHERE nome = ?", d["nome"]):
        raise ErroCredencial(409, f'Já existe a credencial "{d["nome"]}"')
    try:
        cifrado = _gravar_no_provedor(d["nome"], d, None)
    except ErroCredencial:
        raise
    except Exception as e:
        raise ErroCredencial(502, f"Falha ao gravar no {d['provedor']}: {e}") from None
    return db.um("""INSERT INTO PY_Credencial (nome, descricao, provedor, usuario, segredo_cifrado, atualizado_por)
                    OUTPUT inserted.id VALUES (?, ?, ?, ?, ?, ?)""",
                 d["nome"], d["descricao"], d["provedor"], d["usuario"], cifrado, request.state.usuario["login"])


@router.put("/{cid}", summary="Editar credencial (senha vazia = mantém a atual)")
def salvar(cid: int, request: Request, body: dict = Body(default={})):
    atual = db.um("SELECT id, nome, provedor, usuario, segredo_cifrado FROM PY_Credencial WHERE id = ?", cid)
    if not atual:
        raise ErroCredencial(404, "Credencial não encontrada")
    d = _validar(body, atual)
    try:
        cifrado = _gravar_no_provedor(atual["nome"], d, atual)
    except ErroCredencial:
        raise
    except Exception as e:
        raise ErroCredencial(502, f"Falha ao gravar no {d['provedor']}: {e}") from None

    # versao sobe quando o que está nos runners precisa mudar: os workers regravam e a tela mostra quem já pegou
    db.query("""UPDATE PY_Credencial
                SET descricao = ?, provedor = ?, usuario = ?, segredo_cifrado = ?, versao = versao + 1,
                    atualizado_em = SYSDATETIME(), atualizado_por = ?
                WHERE id = ?""",
             d["descricao"], d["provedor"], d["usuario"], cifrado, request.state.usuario["login"], cid)
    if atual["provedor"] != d["provedor"]:
        db.query("DELETE FROM PY_CredencialSync WHERE credencial_id = ?", cid)
        if atual["provedor"] == "azure":
            _apagar_azure_sem_falhar(atual["nome"])
        # saiu do windows: cada worker apaga a cópia local na próxima sincronização
    return {"ok": True}


def _apagar_azure_sem_falhar(nome: str) -> str | None:
    try:
        cofre.apagar_azure(nome)
        return None
    except Exception as e:  # o cadastro sai mesmo assim; o segredo pode ser apagado no portal
        return f"Não foi possível apagar o segredo {cofre.segredo_azure(nome)} do Key Vault: {e}"


@router.delete("/{cid}", summary="Excluir credencial (Windows: os workers apagam a cópia local; Azure: vai para a lixeira do Key Vault)")
def excluir(cid: int):
    atual = db.um("SELECT nome, provedor FROM PY_Credencial WHERE id = ?", cid)
    if not atual:
        raise ErroCredencial(404, "Credencial não encontrada")
    aviso = _apagar_azure_sem_falhar(atual["nome"]) if atual["provedor"] == "azure" else None
    db.query("DELETE FROM PY_Credencial WHERE id = ?", cid)
    return {"ok": True, "aviso": aviso}

"""Credenciais do orquestrador: onde a senha fica guardada.

Dois provedores, escolhidos por credencial na tela Credenciais:

* windows - a senha vai para o Gerenciador de Credenciais do Windows de cada runner.
  A API guarda a senha cifrada no banco (chave ORQ_CHAVE_CREDENCIAIS) e o worker de cada VM
  decifra e grava no cofre do Windows do usuário que roda o serviço. O robô lê de lá.
* azure - a senha vai direto para o Azure Key Vault (ORQ_AZURE_KEYVAULT_URL).
  O banco guarda só o nome e o usuário; o robô lê do Key Vault.

Usado pela API e pelo worker (os dois colocam ../comum no sys.path).
Sem bibliotecas obrigatórias: cryptography só para o provedor windows,
azure-identity + azure-keyvault-secrets só para o provedor azure.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys

PROVEDORES = ("windows", "azure")

# Nome da credencial: vira o alvo no Windows e o nome do segredo no Key Vault,
# que só aceita letras, números e hífen.
NOME_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{1,59}$")
SENHA_MAX = 1000  # o Windows aceita até 2560 bytes (1280 caracteres em UTF-16)


def prefixo() -> str:
    """Prefixo dos alvos (Windows) e segredos (Key Vault). Igual na API, nos workers e nos robôs."""
    p = os.getenv("ORQ_CREDENCIAL_PREFIXO", "Orquestrador").strip() or "Orquestrador"
    return re.sub(r"[^A-Za-z0-9-]", "-", p)


def alvo_windows(nome: str) -> str:
    return f"{prefixo()}/{nome}"


def segredo_azure(nome: str) -> str:
    return f"{prefixo()}-{nome}"


# ------------------------------------------------------------------ cifra (provedor windows, no banco)
def _fernet(chave: str):
    from cryptography.fernet import Fernet  # import aqui: só quem usa o provedor windows precisa

    return Fernet(chave.encode())


def chave_valida(chave: str) -> str | None:
    """None se a chave serve; senão, o motivo (mostrado na tela)."""
    if not chave:
        return "ORQ_CHAVE_CREDENCIAIS não configurada no .env"
    try:
        _fernet(chave)
    except ImportError:
        return "Biblioteca cryptography não instalada (pip install cryptography)"
    except Exception:
        return "ORQ_CHAVE_CREDENCIAIS inválida: gere com o comando do README"
    return None


def cifrar(chave: str, senha: str) -> str:
    return _fernet(chave).encrypt(senha.encode("utf-8")).decode("ascii")


def decifrar(chave: str, token: str) -> str:
    from cryptography.fernet import InvalidToken

    try:
        return _fernet(chave).decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        raise ValueError("Não foi possível decifrar: ORQ_CHAVE_CREDENCIAIS deste worker é diferente da API") from None


# ------------------------------------------------------------------ Gerenciador de Credenciais do Windows
WINDOWS = sys.platform == "win32"

if WINDOWS:
    from ctypes import wintypes

    _CRED_TYPE_GENERIC = 1
    _CRED_PERSIST_LOCAL_MACHINE = 2  # continua lá depois de reiniciar / fazer logoff
    _ERROR_NOT_FOUND = 1168

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", _FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _PCRED = ctypes.POINTER(_CREDENTIAL)
    _advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_PCRED)]
    _advapi.CredReadW.restype = wintypes.BOOL
    _advapi.CredWriteW.argtypes = [_PCRED, wintypes.DWORD]
    _advapi.CredWriteW.restype = wintypes.BOOL
    _advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi.CredDeleteW.restype = wintypes.BOOL
    _advapi.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                       ctypes.POINTER(ctypes.POINTER(_PCRED))]
    _advapi.CredEnumerateW.restype = wintypes.BOOL
    _advapi.CredFree.argtypes = [ctypes.c_void_p]
    _advapi.CredFree.restype = None


def _erro_windows(acao: str) -> OSError:
    codigo = ctypes.get_last_error()
    return OSError(codigo, f"{acao}: {ctypes.FormatError(codigo).strip()}")


def ler_windows(alvo: str) -> tuple[str, str] | None:
    """(usuario, senha) gravados no cofre do Windows, ou None se não existir."""
    if not WINDOWS:
        raise OSError("O Gerenciador de Credenciais só existe no Windows")
    p = _PCRED()
    if not _advapi.CredReadW(alvo, _CRED_TYPE_GENERIC, 0, ctypes.byref(p)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return None
        raise _erro_windows(f"Falha ao ler {alvo}")
    try:
        c = p.contents
        blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
        return (c.UserName or "", blob.decode("utf-16-le"))
    finally:
        _advapi.CredFree(p)


def gravar_windows(alvo: str, usuario: str, senha: str) -> None:
    if not WINDOWS:
        raise OSError("O Gerenciador de Credenciais só existe no Windows")
    dados = senha.encode("utf-16-le")  # mesmo formato do cmdkey e da biblioteca keyring
    buf = (ctypes.c_ubyte * len(dados)).from_buffer_copy(dados) if dados else None
    c = _CREDENTIAL()
    c.Type = _CRED_TYPE_GENERIC
    c.TargetName = alvo
    c.Comment = "Gerenciada pelo orquestrador: altere pela tela Credenciais"
    c.CredentialBlobSize = len(dados)
    c.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)) if buf else None
    c.Persist = _CRED_PERSIST_LOCAL_MACHINE
    c.UserName = usuario or None
    if not _advapi.CredWriteW(ctypes.byref(c), 0):
        raise _erro_windows(f"Falha ao gravar {alvo}")


def apagar_windows(alvo: str) -> bool:
    if not WINDOWS:
        return False
    if _advapi.CredDeleteW(alvo, _CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == _ERROR_NOT_FOUND:
        return False
    raise _erro_windows(f"Falha ao apagar {alvo}")


def listar_windows() -> list[str]:
    """Alvos do orquestrador gravados neste cofre (Prefixo/*)."""
    if not WINDOWS:
        return []
    qtd = wintypes.DWORD()
    lista = ctypes.POINTER(_PCRED)()
    if not _advapi.CredEnumerateW(f"{prefixo()}/*", 0, ctypes.byref(qtd), ctypes.byref(lista)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return []
        raise _erro_windows("Falha ao listar as credenciais")
    try:
        return [lista[i].contents.TargetName for i in range(qtd.value)]
    finally:
        _advapi.CredFree(lista)


# ------------------------------------------------------------------ Azure Key Vault
def url_key_vault() -> str:
    return os.getenv("ORQ_AZURE_KEYVAULT_URL", "").strip()


def azure_indisponivel() -> str | None:
    """None se o provedor azure pode ser usado; senão, o motivo."""
    if not url_key_vault():
        return "ORQ_AZURE_KEYVAULT_URL não configurada no .env"
    try:
        import azure.identity  # noqa: F401
        import azure.keyvault.secrets  # noqa: F401
    except ImportError:
        return "Bibliotecas do Azure não instaladas (pip install azure-identity azure-keyvault-secrets)"
    return None


_cliente_azure = None


def _azure():
    """Cliente do Key Vault. Autenticação pelo DefaultAzureCredential: identidade gerenciada da VM,
    variáveis AZURE_TENANT_ID / AZURE_CLIENT_ID / AZURE_CLIENT_SECRET, ou az login."""
    global _cliente_azure
    if _cliente_azure is None:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient

        _cliente_azure = SecretClient(vault_url=url_key_vault(), credential=DefaultAzureCredential())
    return _cliente_azure


def gravar_azure(nome: str, usuario: str, senha: str) -> None:
    from azure.core.exceptions import ResourceExistsError

    segredo = segredo_azure(nome)
    valor = json.dumps({"usuario": usuario, "senha": senha})
    tags = {"origem": "orquestrador", "credencial": nome}
    try:
        _azure().set_secret(segredo, valor, content_type="application/json", tags=tags)
    except ResourceExistsError:
        # Segredo com esse nome foi excluído e está na lixeira do Key Vault (soft-delete): recupera e grava
        _azure().begin_recover_deleted_secret(segredo).wait()
        _azure().set_secret(segredo, valor, content_type="application/json", tags=tags)


def ler_azure(nome: str) -> tuple[str, str] | None:
    from azure.core.exceptions import ResourceNotFoundError

    try:
        valor = _azure().get_secret(segredo_azure(nome)).value or ""
    except ResourceNotFoundError:
        return None
    d = json.loads(valor)
    return (d.get("usuario") or "", d.get("senha") or "")


def apagar_azure(nome: str) -> None:
    from azure.core.exceptions import ResourceNotFoundError

    try:
        _azure().begin_delete_secret(segredo_azure(nome)).wait()  # vai para a lixeira do Key Vault
    except ResourceNotFoundError:
        pass

"""Leitura das credenciais do orquestrador dentro do robô. Arquivo único: copie para o projeto do robô.

    from orq_credenciais import obter_credencial

    cred = obter_credencial("SAP-PRD")      # nome cadastrado na tela Credenciais
    login(cred.usuario, cred.senha)

Procura primeiro no Gerenciador de Credenciais do Windows (provedor windows, sem biblioteca extra)
e depois no Azure Key Vault (provedor azure), se ORQ_AZURE_KEYVAULT_URL estiver definida.
O robô herda essa variável do worker; para rodar fora do orquestrador, defina-a no ambiente.
Para o Azure, o venv do robô precisa de: pip install azure-identity azure-keyvault-secrets

Nunca escreva cred.senha em log ou print.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
from dataclasses import dataclass, field

__all__ = ["Credencial", "CredencialNaoEncontrada", "obter_credencial"]


@dataclass(frozen=True)
class Credencial:
    nome: str
    usuario: str
    senha: str = field(repr=False)  # não aparece em print/log do objeto
    provedor: str = ""


class CredencialNaoEncontrada(LookupError):
    pass


def _prefixo() -> str:
    p = os.getenv("ORQ_CREDENCIAL_PREFIXO", "Orquestrador").strip() or "Orquestrador"
    return re.sub(r"[^A-Za-z0-9-]", "-", p)


def _ler_windows(alvo: str) -> tuple[str, str] | None:
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]

    p = ctypes.POINTER(CREDENTIAL)()
    if not advapi.CredReadW(alvo, 1, 0, ctypes.byref(p)):  # 1 = CRED_TYPE_GENERIC
        if ctypes.get_last_error() == 1168:                # ERROR_NOT_FOUND
            return None
        raise OSError(ctypes.get_last_error(), f"Falha ao ler {alvo} do Gerenciador de Credenciais")
    try:
        c = p.contents
        blob = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
        return (c.UserName or "", blob.decode("utf-16-le"))
    finally:
        advapi.CredFree(p)


def _ler_azure(segredo: str) -> tuple[str, str] | None:
    url = os.getenv("ORQ_AZURE_KEYVAULT_URL", "").strip()
    if not url:
        return None
    try:
        from azure.core.exceptions import ResourceNotFoundError
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError:
        raise RuntimeError("Credencial no Azure: instale no venv do robô azure-identity e azure-keyvault-secrets") from None
    try:
        valor = SecretClient(vault_url=url, credential=DefaultAzureCredential()).get_secret(segredo).value or ""
    except ResourceNotFoundError:
        return None
    d = json.loads(valor)
    return (d.get("usuario") or "", d.get("senha") or "")


_cache: dict[str, Credencial] = {}


def obter_credencial(nome: str) -> Credencial:
    """Usuário e senha da credencial cadastrada no orquestrador com esse nome."""
    if nome in _cache:
        return _cache[nome]
    achou = _ler_windows(f"{_prefixo()}/{nome}")
    provedor = "windows"
    if achou is None:
        achou = _ler_azure(f"{_prefixo()}-{nome}")
        provedor = "azure"
    if achou is None:
        raise CredencialNaoEncontrada(
            f'Credencial "{nome}" não encontrada. Confira o nome na tela Credenciais; se for Windows, '
            f"veja se este runner já sincronizou; se for Azure, se ORQ_AZURE_KEYVAULT_URL está definida.")
    _cache[nome] = Credencial(nome, achou[0], achou[1], provedor)
    return _cache[nome]

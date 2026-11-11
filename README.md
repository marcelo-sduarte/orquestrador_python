<<<<<<< HEAD
# Bootstrap de robôs Python (`bootstrap_hypera.py`)

Ponto de entrada único para executar robôs Python nas VMs. Ele é o mesmo para todos os robôs:
a cada execução, **baixa ou atualiza o código do robô no Azure DevOps, prepara um ambiente Python
isolado, instala as dependências e roda o robô**, devolvendo um JSON com o resultado.

Pode ser chamado:
- pelo **Automation Anywhere** (função `executar`), ou
- pelo **orquestrador** / linha de comando (`python bootstrap_hypera.py '<json>'`).

---

## Sumário

1. [Como funciona](#1-como-funciona)
2. [Pré-requisitos](#2-pré-requisitos)
3. [Instalação](#3-instalação)
4. [Entrada (JSON)](#4-entrada-json)
5. [Saída (JSON)](#5-saída-json)
6. [Como chamar](#6-como-chamar)
7. [O que o robô precisa ter](#7-o-que-o-robô-precisa-ter)
8. [Repositório do robô](#8-repositório-do-robô)
9. [Logs](#9-logs)
10. [Estrutura de pastas na VM](#10-estrutura-de-pastas-na-vm)
11. [Configuração](#11-configuração)
12. [Problemas comuns](#12-problemas-comuns)

---

## 1. Como funciona

```
JSON de entrada
   │
   ├─ 1. clona ou atualiza o código do robô (git)        → C:\RPA\Python\bots\<nomebot>
   ├─ 2. cria o venv do robô, se não existir              → bots\<nomebot>\.venv
   ├─ 3. instala o requirements.txt (repositório interno) → \\flsprd09\...\Repositório_Python\windows
   ├─ 4. roda: .venv\Scripts\python.exe main.py <ambiente> <parametros>
   └─ 5. lê a última linha do stdout do robô (JSON) e devolve o resultado
```

Cada robô tem o **próprio venv**. Assim, robôs diferentes na mesma VM podem usar versões diferentes
da mesma biblioteca (ex.: robô A com selenium 4.15, robô B com selenium 4.21).

---

## 2. Pré-requisitos

| Item | Observação |
|---|---|
| Windows | VM onde os robôs rodam |
| Python 3.10+ | É o Python que roda o bootstrap e cria os venvs dos robôs |
| Git | No PATH (`git --version`), com acesso ao Azure DevOps já configurado (Git Credential Manager ou PAT) |
| Acesso à pasta de rede | `\\flsprd09\Grupos\Tecnologia da Informacao\Repositório_Python\windows`, com os pacotes (wheels) usados pelos robôs |
| Pasta `C:\RPA\Python` | Criada automaticamente na primeira execução (o usuário que roda precisa de permissão de escrita) |

O bootstrap usa **só a biblioteca padrão** do Python: não há nada para instalar nele.

---

## 3. Instalação

1. Copie `bootstrap_hypera.py` para a VM (ex.: `C:\RPA\bootstrap\bootstrap_hypera.py`).
2. Confira o acesso ao Azure DevOps sem pedir senha:
   ```bat
   git ls-remote https://hypera@dev.azure.com/hypera/Repositorio_Automacoes_Python/_git/EcoBot
   ```
   Se pedir login, faça uma vez manualmente (o Git Credential Manager guarda a credencial).
   O bootstrap **não espera digitação**: sem credencial, ele falha na hora com a mensagem do git.
3. Confira o acesso ao repositório de pacotes:
   ```bat
   dir "\\flsprd09\Grupos\Tecnologia da Informacao\Repositório_Python\windows"
   ```
4. Teste com o JSON de exemplo que está no final do arquivo:
   ```bat
   python C:\RPA\bootstrap\bootstrap_hypera.py
   ```
   A última linha mostra `Bootstrap finalizado com status: {...}` e o log fica em `C:\RPA\Python\logs`.

---

## 4. Entrada (JSON)

```json
{
  "ambiente": "DEV",
  "nomebot": "EcoBot",
  "executar_bot": "True",
  "caminho_repositorio": "https://hypera@dev.azure.com/hypera/Repositorio_Automacoes_Python/_git/EcoBot",
  "branch": "DEV",
  "parametros": { "data": "2026-11-10", "cliente": "TAESA" }
}
```

| Campo | Obrigatório | Descrição |
|---|---|---|
| `nomebot` | sim | Nome do robô = nome da pasta em `C:\RPA\Python\bots\` |
| `ambiente` | não | `DEV`, `HML` ou `PROD` (padrão `DEV`). Passado ao robô como 1º argumento |
| `executar_bot` | não | `"True"` (padrão) roda o robô. `"False"` só atualiza código e dependências |
| `caminho_repositorio` | não | URL do Azure DevOps. Vazio = usa o código que já está na pasta do robô |
| `branch` | não | Branch a usar. Vazio = branch padrão do repositório |
| `parametros` | não | Objeto repassado ao robô como 2º argumento (texto JSON) |

---

## 5. Saída (JSON)

**Sucesso**
```json
{
  "status": "sucesso",
  "bot": "EcoBot",
  "ambiente": "DEV",
  "mensagem": "Bootstrap concluido com sucesso.",
  "resposta": { "...": "o JSON devolvido pelo robô" },
  "log": "C:\\RPA\\Python\\logs\\app_11112026_120500.log"
}
```

**Falha**
```json
{
  "status": "falha",
  "bot": "EcoBot",
  "ambiente": "DEV",
  "mensagem": "Clonar o repositorio falhou: fatal: Remote branch DEV not found in upstream origin",
  "log": "C:\\RPA\\Python\\logs\\app_11112026_120500.log"
}
```

Erros durante a execução (git, pip, robô, parâmetros) não viram exceção para quem chama: voltam como
`"status": "falha"`, com a mensagem e o caminho do log da execução.

---

## 6. Como chamar

### Automation Anywhere
1. **Python script: Open** apontando para `bootstrap_hypera.py`.
2. **Python script: Execute function** → função `executar`, parâmetro `$vParams$` (o JSON de entrada).
3. O retorno (texto JSON) vai para uma variável. Verifique `status`.

Cada chamada gera um log próprio, mesmo quando o AA reaproveita a mesma sessão Python.

### Linha de comando / orquestrador
```bat
python bootstrap_hypera.py "{\"nomebot\": \"EcoBot\", \"ambiente\": \"DEV\"}"
```
- O JSON vem no 1º argumento ou na variável de ambiente `ORQ_BOOTSTRAP_JSON`.
- Sem nenhum dos dois, usa o JSON de teste do final do arquivo.
- A última linha impressa é `Bootstrap finalizado com status: {...}`.
- **Código de saída:** `0` = sucesso, `1` = falha.

---

## 7. O que o robô precisa ter

Na pasta do robô (raiz do repositório dele, ou a subpasta indicada no caminho):

```
main.py            obrigatório
requirements.txt   opcional — sem ele, o venv é criado vazio
```

O `main.py` recebe:
- `sys.argv[1]` → ambiente (`DEV`, `HML`, `PROD`)
- `sys.argv[2]` → parâmetros (texto JSON)

E precisa:
- imprimir na **última linha do stdout** um JSON com o resultado (é o que vira `resposta`);
- terminar com **código 0** em sucesso. Qualquer outro código vira falha, com a última linha do stderr na mensagem.

```python
import json
import sys

def main():
    ambiente = sys.argv[1] if len(sys.argv) > 1 else "DEV"
    params = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}

    # ... trabalho do robô (logs e prints intermediários podem ir para stderr ou stdout) ...

    print(json.dumps({"processados": 42, "ambiente": ambiente}, ensure_ascii=False))

if __name__ == "__main__":
    main()
```

- O robô roda com a pasta dele como diretório atual.
- Entrada e saída são sempre em **UTF-8** (acentos funcionam).
- Tudo o que o robô escreve no stderr é copiado para o log do bootstrap.
- O ambiente Python do robô fica em `.venv` — a pasta `.env` fica livre para um arquivo de configuração do robô.

---

## 8. Repositório do robô

O `caminho_repositorio` aceita dois formatos:

| Formato | Exemplo | Comportamento |
|---|---|---|
| **Repositório do próprio robô** | `.../_git/EcoBot` | Clone em `bots\<nomebot>`. Nas próximas execuções: `git fetch` + `checkout <branch>` + `git pull` |
| **Repositório com vários robôs** (subpasta) | `.../_git/Repositorio_Automacoes_Python/automacoes/eco_bot` ou `.../_git/Repositorio_Automacoes_Python?path=/automacoes/eco_bot` | Clone parcial (só a subpasta) em `bots\_repos\<nomebot>`; o conteúdo da subpasta é **copiado** para `bots\<nomebot>` a cada execução |

No formato com subpasta:
- O clone usa *sparse checkout*: baixa só a pasta do robô, não o repositório inteiro.
- A cópia **sobrescreve** os arquivos do robô e **mantém** o que não veio do repositório
  (`.venv`, arquivos gerados pelo robô).
- Um arquivo removido do repositório continua na pasta do robô até ser apagado manualmente
  (ou apague a pasta `bots\<nomebot>` para uma cópia limpa).

Para ver as branches que existem:
```bat
git ls-remote --heads https://hypera@dev.azure.com/hypera/Repositorio_Automacoes_Python/_git/EcoBot
```

---

## 9. Logs

- Pasta: `C:\RPA\Python\logs`
- **Um arquivo por execução:** `app_DDMMAAAA_HHMMSS.log` — ex.: `app_11112026_143052.log`
  (duas execuções no mesmo segundo geram `..._2.log`).
- O caminho do log da execução volta no campo `log` da resposta.
- Logs com mais de **30 dias** são apagados automaticamente no início de cada execução.
- Conteúdo: parâmetros recebidos, git, criação do venv, instalação de pacotes (com a saída do pip em
  caso de erro), stderr do robô, resultado e o JSON de retorno.

---

## 10. Estrutura de pastas na VM

```
C:\RPA\Python\
├── bots\
│   ├── EcoBot\               ← repositório próprio: clone git aqui
│   │   ├── .git\
│   │   ├── .venv\            ← ambiente Python do robô
│   │   ├── main.py
│   │   └── requirements.txt
│   ├── OutroBot\             ← robô de repositório com vários robôs: cópia da subpasta
│   │   ├── .venv\
│   │   └── main.py
│   └── _repos\
│       └── OutroBot\         ← clone parcial do repositório com vários robôs
└── logs\
    └── app_11112026_143052.log
```

---

## 11. Configuração

No início do `bootstrap_hypera.py`:

| Constante | Padrão | Descrição |
|---|---|---|
| `BASE_DIR` | `C:\RPA\Python` | Pasta base (bots e logs) |
| `REPOSITORIO_PIP` | `\\flsprd09\...\Repositório_Python\windows` | Pasta com os pacotes Python. A instalação usa `--no-index --find-links` (não acessa a internet) |
| `LOG_RETENCAO_DIAS` | `30` | Dias de retenção dos logs |
| `AMBIENTES_VALIDOS` | `DEV`, `HML`, `PROD` | Valores aceitos em `ambiente` |

---

## 12. Problemas comuns

| Mensagem | Causa / solução |
|---|---|
| `Remote branch X not found in upstream origin` | A branch não existe nesse repositório. Confira com `git ls-remote --heads <url>` ou deixe `branch` vazio |
| `could not read Username` / `Authentication failed` | Usuário da VM sem credencial do Azure DevOps. Faça um `git ls-remote <url>` manualmente uma vez |
| `A pasta '...' nao foi encontrada no repositorio` | Subpasta errada no `caminho_repositorio` (confira o caminho na branch usada) |
| `Repositorio pip interno inacessivel` | Sem acesso à pasta de rede `REPOSITORIO_PIP` com o usuário que roda o bootstrap |
| `pip install falhou ... No matching distribution found for X` | O pacote/versão do `requirements.txt` não está na pasta de rede. Peça a inclusão do wheel ou ajuste a versão |
| `main.py nao encontrado em bots/<nome>/` | `nomebot` diferente da pasta, ou repositório sem `main.py` na raiz/subpasta |
| `Bot '...' terminou com erro (codigo N): ...` | O robô falhou; a última linha do stderr está na mensagem e o stderr completo no log |
| `Bot '...' retornou um JSON invalido na ultima linha do stdout` | A última linha impressa pelo robô não é JSON. Garanta que o `print(json.dumps(...))` seja o último |
| `Bot '...' terminou sem produzir uma resposta no stdout` | O robô não imprimiu nada no stdout |
| Robô roda código antigo (repositório com vários robôs) | Arquivo removido do repositório ainda na pasta: apague `bots\<nomebot>` e execute de novo |
=======
# Introduction 
TODO: Give a short introduction of your project. Let this section explain the objectives or the motivation behind this project. 

# Getting Started
TODO: Guide users through getting your code up and running on their own system. In this section you can talk about:
1.	Installation process
2.	Software dependencies
3.	Latest releases
4.	API references

# Build and Test
TODO: Describe and show how to build your code and run the tests. 

# Contribute
TODO: Explain how other users and developers can contribute to make your code better. 

If you want to learn more about creating good readme files then refer the following [guidelines](https://docs.microsoft.com/en-us/azure/devops/repos/git/create-a-readme?view=azure-devops). You can also seek inspiration from the below readme files:
- [ASP.NET Core](https://github.com/aspnet/Home)
- [Visual Studio Code](https://github.com/Microsoft/vscode)
- [Chakra Core](https://github.com/Microsoft/ChakraCore)
>>>>>>> 10c72e01a857961edf1cfececd007bb9ed207a5d

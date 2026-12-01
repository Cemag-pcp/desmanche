"""Cliente mínimo do Google Sheets — lê as linhas da planilha de "desmanche"
(aba "Página1"), compartilhada com o usuário de serviço robo-695
(mesma conta de serviço usada em outros projetos do automacao_adm).

As credenciais vêm soltas do .env (type, project_id, private_key, ...), não
de um service_account.json separado — mesmo padrão de baixa_cte/sheets_client.py.
"""

import os
from pathlib import Path

import gspread
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

PLANILHA_ID = "1TCQ2t2dqme1M5XetBMp9E_kvvKvMy76NM44li0uF81o"
ABA = "Página1"

# Colunas localizadas PELO NOME do cabeçalho (não pela posição): em
# 01/12/2026 o usuário inseriu "Etapa Origem" na coluna G e a leitura por
# posição fixa (Chave=G, Status=H) passaria a gravar "ok" em cima da Chave.
# Cada linha é uma transferência de recurso entre depósitos — sai Qt Origem
# de Recurso Origem no Depósito Origem, entra Qt Destino de Recurso Destino
# no Depósito Destino.
#   Chave  = os dois valores do campo "Chave" (readonly, auto-gerado pelo
#            Innovaro ao clicar "Inserir") das linhas de saída e de entrada,
#            juntos numa célula (separados por " / ").
#   Status = "ok" depois que o Innovaro confirma a gravação; linha com "ok"
#            é pulada em buscar_transferencias().
COLUNAS = {
    "deposito_origem": "deposito origem",
    "deposito_destino": "deposito destino",
    "recurso_origem": "recurso origem",
    "recurso_destino": "recurso destino",
    "qt_origem": "qt origem",
    "qt_destino": "qt destino",
    "etapa_origem": "etapa origem",
    "chave": "chave",
    "status": "status",
}
OPCIONAIS = {"etapa_origem"}


def _normalizar(texto: str) -> str:
    import unicodedata
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().split())


def _mapa_colunas(cabecalho: list) -> dict:
    """{campo: índice 1-based} a partir da linha de cabeçalho."""
    normal = [_normalizar(c) for c in cabecalho]
    mapa = {}
    for campo, nome in COLUNAS.items():
        if nome in normal:
            mapa[campo] = normal.index(nome) + 1
        elif campo not in OPCIONAIS:
            raise RuntimeError(f"Coluna '{nome}' não encontrada no cabeçalho da planilha: {cabecalho}")
    return mapa


_SCOPES = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]


def _credenciais() -> Credentials:
    info = {
        "type": os.getenv("type"),
        "project_id": os.getenv("project_id"),
        "private_key_id": os.getenv("private_key_id"),
        "private_key": os.getenv("private_key", "").replace("\\n", "\n"),
        "client_email": os.getenv("client_email"),
        "client_id": os.getenv("client_id"),
        "auth_uri": os.getenv("auth_uri"),
        "token_uri": os.getenv("token_uri"),
        "universe_domain": os.getenv("universe_domain"),
    }
    return Credentials.from_service_account_info(info, scopes=_SCOPES)


def abrir_aba():
    gc = gspread.authorize(_credenciais())
    return gc.open_by_key(PLANILHA_ID).worksheet(ABA)


def buscar_transferencias() -> list:
    """Lê as linhas de dados PENDENTES da aba "Página1" (pula as que já têm
    "ok" na coluna Status) e devolve uma lista de dicts: "linha_sheet"
    (número da linha na planilha, 1-based — usar em marcar_concluida()),
    "deposito_origem", "deposito_destino", "recurso_origem",
    "recurso_destino", "qt_origem", "qt_destino", "etapa_origem" (vazio se a
    coluna não existir/estiver em branco). Linhas totalmente vazias são
    ignoradas."""
    aba = abrir_aba()
    valores = aba.get_all_values()
    if not valores:
        return []
    col = _mapa_colunas(valores[0])

    def celula(linha, campo):
        i = col.get(campo)
        return linha[i - 1].strip() if i and len(linha) >= i else ""

    linhas = []
    for indice, linha in enumerate(valores[1:], start=2):
        if not any(c.strip() for c in linha):
            continue
        if celula(linha, "status").lower() == "ok":
            continue
        item = {"linha_sheet": indice}
        for campo in COLUNAS:
            if campo not in ("chave", "status"):
                item[campo] = celula(linha, campo)
        linhas.append(item)
    return linhas


def marcar_concluida(linha_sheet: int, chave_origem: str = "", chave_entrada: str = "") -> None:
    """Grava "ok" na coluna Status da linha indicada e as duas Chaves (saída
    e entrada, separadas por " / ") na coluna Chave — chamado depois que o
    Innovaro confirma a gravação (innovaro_desmanche.estagio3_gravar)."""
    aba = abrir_aba()
    col = _mapa_colunas(aba.row_values(1))
    celulas = [gspread.Cell(linha_sheet, col["status"], "ok")]
    if chave_origem or chave_entrada:
        celulas.append(gspread.Cell(linha_sheet, col["chave"], f"{chave_origem} / {chave_entrada}"))
    aba.update_cells(celulas)

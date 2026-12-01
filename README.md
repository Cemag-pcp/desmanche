# desmanche

Automação do Innovaro (Estoque > Transferência > **Transferência simples de
recurso**): lê as linhas pendentes da planilha Google de desmanche e lança cada
transferência como duas movimentações de depósito (saída na origem + entrada no
destino).

## Planilha (aba "Página1")

Colunas localizadas pelo nome do cabeçalho:

| Coluna | Uso |
|---|---|
| Deposito Origem / Deposito Destino | Depósito de cada linha |
| Recurso Origem / Recurso Destino | Recurso de cada linha |
| Qt Origem / Qt Destino | Quantidade de cada linha |
| Etapa Origem | Campo Etapa da linha de saída (opcional) |
| Chave | Gravada pelo robô: chaves de saída / entrada |
| Status | Gravada pelo robô: `ok` (linha com `ok` é pulada) |

A data da movimentação vem de `DESMANCHE_DATA_MOVIMENTACAO` (padrão 30/11/2026).

## Uso

1. `pip install -r requirements.txt` e Google Chrome instalado.
2. Copie `.env.example` para `.env` e preencha (Innovaro + service account).
3. `python interface.py`:
   - **Ler planilha** — lista as pendentes (não abre o Innovaro);
   - **Testar login + abrir tela** — só abre a tela;
   - **Processar** — sem "Gravar de verdade" preenche a 1ª linha e deixa
     aberto para revisão; com ele, grava todas e marca `ok` na planilha.

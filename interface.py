"""
Interface Tkinter do projeto "desmanche" (2026-10-19):

  1. "Ler planilha": busca as linhas PENDENTES da aba "Página1" (sem "ok"
     na coluna G — Deposito Origem/Destino, Recurso Origem/Destino, Qt
     Origem/Destino) via sheets_client.buscar_transferencias() e lista no
     log. Não abre o Innovaro, só confere o que tem pra processar.
  2. "Testar login + abrir tela": loga no Innovaro e abre a tela
     "Transferência simples de recurso" (Estoque > Transferência) pela
     pesquisa global do sistema — innovaro_desmanche.estagio1_abrir_transferencia().
     Não preenche nenhum campo; o navegador fica aberto no final pra inspeção.
  3. "Processar" (linha(s) pendente(s)): sem o checkbox "Gravar de
     verdade", processa só a 1ª linha pendente (preenche as 2 linhas da
     grade "Movimentações de Depósito" — saída + entrada — e deixa aberto
     pra revisão manual, sem marcar nada na planilha). Com o checkbox
     marcado (confirmação extra antes), processa TODAS as linhas
     pendentes em sequência: preenche, clica Gravar, confirma o modal e
     marca "ok" na coluna G de cada uma (sheets_client.marcar_concluida)
     antes de passar pra próxima — para no primeiro erro.

Cada etapa roda numa thread separada (Playwright/API bloqueiam) e o log
chega na janela por uma fila lida pelo thread principal do Tkinter — mesmo
padrão usado em baixa_cte/interface.py.
"""

import queue
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext

from playwright.sync_api import sync_playwright

import innovaro_desmanche as innovaro
import sheets_client

FIM_DO_LOG = object()


def etapa_ler_planilha(fila: queue.Queue) -> None:
    log = fila.put
    try:
        linhas = sheets_client.buscar_transferencias()
        if not linhas:
            log("Nenhuma linha pendente na aba 'Página1' (vazia, só cabeçalho, ou tudo já marcado 'ok').")
        else:
            log(f"{len(linhas)} linha(s) pendente(s):")
            for i, linha in enumerate(linhas, start=1):
                log(
                    f"  {i}. {linha['recurso_origem']} ({linha['qt_origem']}) "
                    f"[{linha['deposito_origem']}] -> "
                    f"{linha['recurso_destino']} ({linha['qt_destino']}) "
                    f"[{linha['deposito_destino']}]"
                )
    except Exception as erro:
        log(f"ERRO: {erro}")
    finally:
        fila.put(FIM_DO_LOG)


def etapa_testar_login(fila: queue.Queue) -> None:
    log = fila.put
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False, slow_mo=innovaro.SLOW_MO)
            context = browser.new_context(viewport={"width": 1600, "height": 900})
            page = context.new_page()

            try:
                log("Fazendo login...")
                innovaro.login(page)
                log("Login concluído.")

                innovaro.estagio1_abrir_transferencia(page, log=log)
                log("Tela aberta. Confira no navegador e feche a janela quando terminar.")
            except Exception as erro:
                log(f"ERRO: {erro}")

            # Navegador fica aberto pra inspeção — só termina quando o
            # usuário fechar a janela (mesmo padrão de baixa_cte/interface.py).
            while browser.is_connected():
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    break
    except Exception as erro:
        log(f"ERRO: {erro}")
    finally:
        fila.put(FIM_DO_LOG)


def _descricao_transferencia(transferencia: dict) -> str:
    return (
        f"{transferencia['recurso_origem']} ({transferencia['qt_origem']}) "
        f"[{transferencia['deposito_origem']}] -> "
        f"{transferencia['recurso_destino']} ({transferencia['qt_destino']}) "
        f"[{transferencia['deposito_destino']}]"
    )


def etapa_processar_primeira_linha(gravar_de_verdade: bool, fila: queue.Queue) -> None:
    """Sem gravar de verdade (`gravar_de_verdade=False`): processa só a 1ª
    linha pendente e deixa o navegador aberto pra revisão manual (não marca
    nada na planilha — sem gravação não há progresso de verdade pra
    registrar).

    Gravando de verdade (`gravar_de_verdade=True`): processa TODAS as
    linhas pendentes em sequência, uma de cada vez — abre a tela de novo
    (estagio1) pra cada uma, preenche, grava, confirma o modal de sucesso e
    marca "ok" na coluna G dessa linha (sheets_client.marcar_concluida)
    antes de passar pra próxima (pedido do usuário 2026-10-19). Para no
    primeiro erro (não segue gravando linhas se uma falhar), mas deixa o
    navegador aberto pra inspeção."""
    log = fila.put
    try:
        linhas = sheets_client.buscar_transferencias()
        if not linhas:
            log("Nenhuma linha pendente na aba 'Página1' — nada pra processar.")
            return

        if not gravar_de_verdade:
            linhas = linhas[:1]
        log(f"{len(linhas)} linha(s) pendente(s) a processar.")

        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=False, slow_mo=innovaro.SLOW_MO)
            context = browser.new_context(viewport={"width": 1600, "height": 900})
            page = context.new_page()

            try:
                log("Fazendo login...")
                innovaro.login(page)
                log("Login concluído.")

                for indice, transferencia in enumerate(linhas, start=1):
                    log(f"--- Linha {indice}/{len(linhas)} (planilha linha {transferencia['linha_sheet']}): {_descricao_transferencia(transferencia)} ---")

                    innovaro.estagio1_abrir_transferencia(page, log=log)
                    log("Tela aberta.")

                    chaves = innovaro.estagio2_lancar_transferencia(page, transferencia, log=log)

                    if gravar_de_verdade:
                        log("Gravando de verdade no Innovaro...")
                        innovaro.estagio3_gravar(page, log=log)
                        sheets_client.marcar_concluida(
                            transferencia["linha_sheet"],
                            chave_origem=chaves.get("chave_origem", ""),
                            chave_entrada=chaves.get("chave_entrada", ""),
                        )
                        log(f"Linha {transferencia['linha_sheet']} marcada 'ok' na planilha (chaves {chaves['chave_origem']} / {chaves['chave_entrada']}).")
            except Exception as erro:
                log(f"ERRO: {erro}")

            # Navegador fica aberto pra revisão — só termina quando o
            # usuário fechar a janela.
            while browser.is_connected():
                try:
                    page.wait_for_timeout(1000)
                except Exception:
                    break
    except Exception as erro:
        log(f"ERRO: {erro}")
    finally:
        fila.put(FIM_DO_LOG)


class Interface:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("desmanche")
        self.fila: queue.Queue = queue.Queue()
        self.botoes: list = []

        quadro = tk.Frame(root, padx=10, pady=10)
        quadro.pack(fill="both", expand=True)

        q1 = tk.LabelFrame(quadro, text="1. Planilha de controle (aba 'Página1')", padx=8, pady=6)
        q1.pack(fill="x")
        self._botao(q1, "Ler planilha", self.ao_ler_planilha).grid(row=0, column=0, sticky="w")

        q2 = tk.LabelFrame(quadro, text="2. Innovaro — etapa base (login + abrir tela)", padx=8, pady=6)
        q2.pack(fill="x", pady=(8, 0))
        self._botao(q2, "Testar login + abrir tela", self.ao_testar_login).grid(row=0, column=0, sticky="w")
        tk.Label(
            q2,
            text=(
                "Abre 'Transferência simples de recurso' (Estoque > Transferência) pela pesquisa "
                "global. Ainda não preenche nada — só confirma que acha a tela certa."
            ),
            wraplength=560,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        q3 = tk.LabelFrame(quadro, text="3. Processar linha(s) pendente(s) da planilha", padx=8, pady=6)
        q3.pack(fill="x", pady=(8, 0))
        self._botao(q3, "Processar", self.ao_processar_primeira_linha).grid(row=0, column=0, sticky="w")
        tk.Label(
            q3,
            text=(
                "Sem 'Gravar de verdade': processa só a 1ª linha pendente e deixa aberto pra revisão. "
                "Com 'Gravar de verdade': processa TODAS as linhas pendentes em sequência, marcando "
                "'ok' na coluna G de cada uma após gravar com sucesso (pula as já marcadas 'ok')."
            ),
            wraplength=560,
            justify="left",
        ).grid(row=1, column=0, sticky="w", pady=(4, 0))

        self.var_gravar = tk.BooleanVar(value=False)
        tk.Checkbutton(
            q3,
            text="⚠ Gravar de verdade no Innovaro (lança a movimentação no estoque — sem como desfazer pelo app)",
            variable=self.var_gravar,
            fg="#a01a1a",
        ).grid(row=2, column=0, sticky="w", pady=(4, 0))

        self.log = scrolledtext.ScrolledText(quadro, width=100, height=26, state="disabled")
        self.log.pack(fill="both", expand=True, pady=(10, 0))

    def _botao(self, pai, texto, comando) -> tk.Button:
        botao = tk.Button(pai, text=texto, command=comando)
        self.botoes.append(botao)
        return botao

    def escrever_log(self, texto: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", texto + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _iniciar(self, alvo, args: tuple) -> None:
        for botao in self.botoes:
            botao.config(state="disabled")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        threading.Thread(target=alvo, args=args, daemon=True).start()
        self.root.after(100, self.checar_fila)

    def ao_ler_planilha(self) -> None:
        self._iniciar(etapa_ler_planilha, (self.fila,))

    def ao_testar_login(self) -> None:
        self._iniciar(etapa_testar_login, (self.fila,))

    def ao_processar_primeira_linha(self) -> None:
        gravar = self.var_gravar.get()
        if gravar:
            pergunta = (
                "⚠ ATENÇÃO: isso vai GRAVAR de verdade a movimentação no estoque do Innovaro — "
                "não tem como desfazer pelo app (precisaria de estorno manual). Confirma?"
            )
            if not messagebox.askyesno("Confirmar gravação real", pergunta):
                return
        self._iniciar(etapa_processar_primeira_linha, (gravar, self.fila))

    def checar_fila(self) -> None:
        try:
            while True:
                item = self.fila.get_nowait()
                if item is FIM_DO_LOG:
                    for botao in self.botoes:
                        botao.config(state="normal")
                    self.escrever_log("--- fim ---")
                    return
                self.escrever_log(str(item))
        except queue.Empty:
            pass
        self.root.after(100, self.checar_fila)


def main() -> None:
    root = tk.Tk()
    Interface(root)
    root.mainloop()


if __name__ == "__main__":
    main()

"""
Automação do ERP Innovaro — "desmanche": lê linhas da planilha de controle
(sheets_client.buscar_transferencias) e, pra cada uma, deve fazer uma
transferência simples de recurso entre depósitos (sai Qt Origem de Recurso
Origem no Depósito Origem, entra Qt Destino de Recurso Destino no Depósito
Destino).

Tela do Innovaro (confirmado pelo usuário 2026-10-19):
  - Nome do processo: "Transferência simples de recurso"
  - Caminho/breadcrumb: "Estoque > Transferência"

ETAPA BASE (esta versão): só login + busca/abertura da tela pela pesquisa
global do sistema — ainda NÃO preenche nenhum campo da transferência (isso
vem depois, quando os campos da tela forem mapeados). Segue os mesmos
padrões já confirmados em baixa_cte/innovaro_pedido.py (que documenta tudo
isso em detalhe, ver BOAS_PRATICAS_INNOVARO_PLAYWRIGHT.md):
  - Chrome instalado (não o Chromium do Playwright).
  - Conteúdo útil dentro de iframe.
  - Pesquisa global via `keyboard.type()` (não `.fill()` — não dispara a
    busca).
  - Espera "inteligente" pela barra de progresso global fora do iframe
    (fica com a classe `mdc-linear-progress--closed` quando ocioso), nunca
    por `time.sleep()` fixo.
"""

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import Page, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeout

import cdp_helpers as cdp_h

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

ERP_URL = os.getenv("INNOVARO_URL", "http://192.168.3.140/sistema")
ERP_USER = os.getenv("INNOVARO_USERNAME", "")
ERP_PASS = os.getenv("INNOVARO_PASSWORD", "")
SLOW_MO = int(os.getenv("INNOVARO_SLOW_MO_MS", "250"))

DATA_MOVIMENTACAO = os.getenv("DESMANCHE_DATA_MOVIMENTACAO", "30/11/2026")
# A página do Innovaro chega a congelar >30s (confirmado 01/12/2026: até
# screenshot dava timeout), principalmente com outro robô rodando no mesmo
# PC. 15s pro "Inserir" habilitar era pouco -> "continuou desabilitado".
TIMEOUT_INSERIR_MS = int(os.getenv("DESMANCHE_TIMEOUT_INSERIR_MS", "90000"))


def _so_digitos(texto: str) -> str:
    return "".join(c for c in str(texto) if c.isdigit())


NOME_PROCESSO = "Transferência simples de recurso"
CAMINHO_PROCESSO = "Estoque > Transferência"


def login(page: Page) -> None:
    page.goto(ERP_URL, wait_until="domcontentloaded")
    page.wait_for_timeout(1000)
    page.get_by_role("textbox", name="Usuário").fill(ERP_USER)
    page.get_by_role("textbox", name="Senha").fill(ERP_PASS)
    page.get_by_role("button", name="Entrar", exact=True).click()
    page.get_by_role("button", name="Menu", exact=True).wait_for(timeout=30000)


def aguardar_modal_progresso_fechar(page: Page, timeout_ms: int = 30000) -> None:
    """Espera o modal de carregamento (`section.wf-progress-dialog__content`
    — ex.: "Criando índice da tabela 'TABELA' (CODIGO)", "Montando
    tabela...", rótulo varia, por isso identificado pela classe do
    componente, não pelo texto) fechar sozinho, SE ele estiver aberto. Pode
    aparecer depois de preencher qualquer campo (confirmado ao vivo
    2026-10-22, mesmo comportamento documentado em
    baixa_cte/innovaro_pedido.py). Não é erro se não aparecer — timeout
    curto só pra checar."""
    modal = page.locator(".wf-progress-dialog__content")
    try:
        modal.first.wait_for(state="visible", timeout=1500)
    except PlaywrightTimeout:
        return
    modal.first.wait_for(state="hidden", timeout=timeout_ms)


def aguardar_erp_pronto(page: Page, wait_ms: int = 500, timeout_ms: int = 60000) -> None:
    """Espera 'inteligente': ocupado -> ocioso via barra de progresso
    global (fora do iframe), não um time.sleep() fixo. Ver seção 7b do
    BOAS_PRATICAS_INNOVARO_PLAYWRIGHT.md. Também espera o modal de
    carregamento fechar (ver aguardar_modal_progresso_fechar) — assim todo
    call site já existente ganha esse tratamento sem precisar mudar nada."""
    page.wait_for_load_state("domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except Exception:
        pass

    barra = page.locator('[role="progressbar"]').first
    inicio = time.time()
    while (time.time() - inicio) * 1000 < timeout_ms:
        if barra.count() == 0:
            break
        classes = barra.get_attribute("class") or ""
        if "mdc-linear-progress--closed" in classes:
            break
        page.wait_for_timeout(300)
    else:
        raise TimeoutError("ERP não terminou de processar dentro do tempo esperado.")

    aguardar_modal_progresso_fechar(page)

    if wait_ms > 0:
        page.wait_for_timeout(wait_ms)


def abrir_pesquisa_sistema(page: Page) -> None:
    campo = page.get_by_role("textbox", name="Pesquisa do sistema")
    if campo.is_visible():
        return
    page.get_by_role("button", name="Pesquisar", exact=True).click()
    campo.wait_for(state="visible", timeout=10000)


def pesquisar_no_sistema(page: Page, termo: str) -> None:
    """`.fill()` não dispara a busca (só o `keyboard.type()` real
    atualiza os resultados) — ver seção 23 do BOAS_PRATICAS_INNOVARO_PLAYWRIGHT.md."""
    abrir_pesquisa_sistema(page)
    campo = page.get_by_role("textbox", name="Pesquisa do sistema")
    campo.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")
    page.wait_for_timeout(200)
    page.keyboard.type(termo, delay=40)
    page.wait_for_timeout(1500)  # debounce — resultado vem por rede


def abrir_resultado_pesquisa(page: Page, nome_processo: str, caminho_exato: str, timeout_ms: int = 15000) -> None:
    item = page.get_by_role("listitem").filter(
        has=page.get_by_text(re.compile(re.escape(nome_processo), re.IGNORECASE))
    ).filter(
        has=page.get_by_text(caminho_exato, exact=True)
    )
    item.first.wait_for(state="visible", timeout=timeout_ms)
    item.first.click()


def estagio1_abrir_transferencia(page: Page, log=print) -> None:
    """Etapa base: pesquisa "Transferência simples de recurso" na busca
    global do sistema e abre o resultado certo (breadcrumb "Estoque >
    Transferência" — existem outras telas de transferência parecidas, por
    isso confere o caminho exato, não só o nome). Pressupõe login() já
    feito."""
    log(f'Pesquisando "{NOME_PROCESSO}"...')
    pesquisar_no_sistema(page, NOME_PROCESSO)

    log(f'Abrindo resultado ("{CAMINHO_PROCESSO}")...')
    abrir_resultado_pesquisa(page, NOME_PROCESSO, CAMINHO_PROCESSO)
    aguardar_erp_pronto(page, wait_ms=1500)
    log("Tela de transferência aberta.")


# ---------------------------------------------------------------------------
# 2o estágio: grade "Movimentações de Depósito" — 1 linha = 1 movimento (um
# depósito + um recurso só, não par origem/destino). Confirmado ao vivo
# 2026-10-19, rodando o diagnóstico contra o ERP real: pra cada transferência
# da planilha (que tem origem E destino), lança-se 2 linhas nessa grade — uma
# de saída (Depósito/Recurso/Qt Origem, campo "Movimentação" = "Origem") e
# outra de entrada (Depósito/Recurso/Qt Destino, "Movimentação" = "Destino").
# Confirmado também com o usuário: o checkbox "Desmontagem" da grade NÃO é
# marcado por essa automação (apesar do nome do projeto); "Chave" e "Classe"
# (marcados como obrigatórios * na tela) ficam em branco — só tentar
# "Confirmar" e ver se o Innovaro resolve sozinho.
# ---------------------------------------------------------------------------

GRADE_MOVIMENTACOES = "Movimentações de Depósito"


def clicar_botao_da_grade(page: Page, cdp, titulo_grade: str, aria_label: str, timeout_ms: int = 15000) -> None:
    """Clica num botão (Inserir, Confirmar, etc.) da barra de título da
    grade identificada por `titulo_grade` (texto exato de
    `span.wf-grid__title`). Espera o botão ficar habilitado antes de clicar
    (até `timeout_ms`) — `btn.click()` via JS, diferente do `.click()` do
    Playwright, não lança erro nenhum num botão `disabled`: a chamada
    simplesmente não faz nada, silenciosamente (mesmo problema já visto em
    baixa_cte/innovaro_pedido.py)."""
    candidatos = cdp_h.find_all_nodes(
        cdp, lambda tag, attrs: tag == "SPAN" and attrs.get("class", "") == "wf-grid__title"
    )
    alvo = None
    for candidato in candidatos:
        obj = cdp.send("DOM.resolveNode", {"nodeId": candidato["nodeId"]})["object"]
        texto = cdp.send("Runtime.callFunctionOn", {
            "objectId": obj["objectId"],
            "functionDeclaration": "function() { return this.textContent.trim(); }",
            "returnByValue": True,
        })["result"]["value"]
        if texto == titulo_grade:
            alvo = candidato
            break
    if alvo is None:
        raise RuntimeError(f"Grade '{titulo_grade}' não encontrada.")

    obj = cdp.send("DOM.resolveNode", {"nodeId": alvo["nodeId"]})["object"]

    def status_botao() -> str:
        return cdp.send("Runtime.callFunctionOn", {
            "objectId": obj["objectId"],
            "functionDeclaration": """function(ariaLabel) {
                const bar = this.closest('.wf-grid-title-bar');
                const btn = bar ? [...bar.querySelectorAll('button')].find(b => b.getAttribute('aria-label') === ariaLabel) : null;
                if (!btn) return 'NAO_ENCONTRADO';
                return btn.disabled ? 'DESABILITADO' : 'ok';
            }""",
            "arguments": [{"value": aria_label}],
            "returnByValue": True,
        })["result"]["value"]

    inicio = time.time()
    status = status_botao()
    while status == "DESABILITADO" and (time.time() - inicio) * 1000 < timeout_ms:
        page.wait_for_timeout(300)
        status = status_botao()

    if status == "NAO_ENCONTRADO":
        raise RuntimeError(f"Botão '{aria_label}' não encontrado na grade '{titulo_grade}'.")
    if status == "DESABILITADO":
        raise RuntimeError(
            f"Botão '{aria_label}' da grade '{titulo_grade}' continuou desabilitado "
            f"depois de {timeout_ms}ms — clique não foi feito."
        )

    resultado = cdp.send("Runtime.callFunctionOn", {
        "objectId": obj["objectId"],
        "functionDeclaration": """function(ariaLabel) {
            const bar = this.closest('.wf-grid-title-bar');
            const btn = bar ? [...bar.querySelectorAll('button')].find(b => b.getAttribute('aria-label') === ariaLabel) : null;
            if (!btn) return 'NAO_ENCONTRADO';
            btn.scrollIntoView({block: 'center'});
            btn.click();
            return 'ok';
        }""",
        "arguments": [{"value": aria_label}],
        "returnByValue": True,
    })["result"]["value"]
    if resultado != "ok":
        raise RuntimeError(f"Botão '{aria_label}' não encontrado na grade '{titulo_grade}'.")


def preencher_campo_por_name(
    page: Page,
    cdp,
    name_attr: str,
    valor: str,
    tecla_confirmacao: str = "Tab",
    tentativas: int = 2,
    lookup: bool = False,
) -> str:
    """Localiza o campo pelo atributo `name` (via CDP, Shadow DOM fechado) —
    o PRIMEIRO que achar, por isso só funciona com segurança no modo
    cartão da grade (um campo de cada `name` por vez; ver
    clicar_botao_da_grade(..., "Alternar modo de visão da grade") em
    estagio2_lancar_transferencia) — e digita via teclado real. Mesmo
    mecanismo de baixa_cte/innovaro_pedido.py.

    `lookup=True` (Depósito, Recurso): campos de busca — digita palavra
    por palavra com pausas maiores, dando tempo da busca debounced por
    rede resolver pro registro certo."""

    def combina(tag, attrs):
        return attrs.get("name") == name_attr

    for tentativa in range(1, tentativas + 1):
        node = cdp_h.find_node(cdp, combina)
        if node is None:
            for _ in range(10):
                page.wait_for_timeout(1000)
                node = cdp_h.find_node(cdp, combina)
                if node is not None:
                    break
            if node is None:
                raise RuntimeError(f"Campo com name='{name_attr}' não encontrado (tela mudou?).")

        cdp_h.focus_node(cdp, node)
        page.wait_for_timeout(150)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        page.wait_for_timeout(200)

        # Pausa curta depois de cada palavra mesmo fora do modo lookup —
        # sem isso, texto livre longo (várias palavras) perde espaço no
        # meio do caminho (confirmado ao vivo 2026-10-22 em
        # baixa_cte/innovaro_pedido.py, mesmo mecanismo reaproveitado aqui).
        palavras = str(valor).split(" ")
        for indice, palavra in enumerate(palavras):
            if indice > 0:
                page.keyboard.type(" ", delay=60)
                page.wait_for_timeout(300 if lookup else 120)
            page.keyboard.type(palavra, delay=60 if lookup else 50)
            page.wait_for_timeout(1000 if lookup else 120)
        page.wait_for_timeout(800)

        if tecla_confirmacao:
            page.keyboard.press(tecla_confirmacao)
        aguardar_erp_pronto(page, wait_ms=1200)

        valor_final = cdp_h.read_value(cdp, node)
        if valor_final or not tecla_confirmacao or tentativa == tentativas:
            return valor_final
        page.wait_for_timeout(1500)

    return valor_final


def ler_campo_por_name(page: Page, cdp, name_attr: str) -> str:
    """Só LÊ o valor atual de um campo pelo `name` (sem digitar nada) — pro
    campo "Chave" (readonly, auto-gerado pelo Innovaro ao clicar Inserir),
    pedido pelo usuário 2026-10-19 pra guardar na planilha e rastrear qual
    registro do Innovaro corresponde a cada linha."""
    node = cdp_h.find_node(cdp, lambda tag, attrs: attrs.get("name") == name_attr)
    if node is None:
        raise RuntimeError(f"Campo com name='{name_attr}' não encontrado.")
    return cdp_h.read_value(cdp, node)


# ---------------------------------------------------------------------------
# Custo MAT (pedido do usuário 01/12/2026): quando Depósito Origem e Depósito
# Destino são DIFERENTES, copia o "Custo MAT" da linha de origem (que o
# Innovaro preenche NEGATIVO) pra linha de destino, com valor POSITIVO.
# O `name` do campo ainda não foi confirmado ao vivo — por isso o campo é
# localizado pelo aria-label (contém "Custo MAT") ou pelo name definido em
# DESMANCHE_CAMPO_CUSTO_MAT no .env, se precisar forçar. Se não achar, rode
# `python innovaro_desmanche.py --diag` e veja o name certo no dump.
# ---------------------------------------------------------------------------

CAMPO_CUSTO_MAT = os.getenv("DESMANCHE_CAMPO_CUSTO_MAT", "")


def _normalizar(texto) -> str:
    return " ".join(str(texto or "").split()).upper()


def depositos_diferentes(transferencia: dict) -> bool:
    return _normalizar(transferencia["deposito_origem"]) != _normalizar(transferencia["deposito_destino"])


def _name_do_campo_custo_mat(cdp) -> str:
    if CAMPO_CUSTO_MAT:
        return CAMPO_CUSTO_MAT
    alvo = re.compile(r"custo\s*mat", re.IGNORECASE)
    node = cdp_h.find_node(
        cdp,
        lambda tag, attrs: tag in ("INPUT", "TEXTAREA")
        and (alvo.search(attrs.get("aria-label", "")) or alvo.search(attrs.get("name", ""))),
    )
    if node is None or not cdp_h.node_attrs(node).get("name"):
        raise RuntimeError(
            'Campo "Custo MAT" não encontrado na tela. Rode "python innovaro_desmanche.py --diag" '
            "e coloque o name do campo em DESMANCHE_CAMPO_CUSTO_MAT no .env."
        )
    return cdp_h.node_attrs(node)["name"]


def _custo_positivo(valor: str) -> str:
    """'-1.234,56' -> '1234,56' (sem sinal e sem separador de milhar, pra
    digitação não ser mal interpretada pelo campo numérico)."""
    texto = str(valor or "").strip().replace(" ", "")
    texto = texto.lstrip("-").rstrip("-").replace("(", "").replace(")", "")
    return texto.replace(".", "")


def _num_br(valor) -> float:
    """'1.234,56' / '-1234,56' -> float (0.0 se vazio/inválido)."""
    texto = str(valor or "").strip().replace(" ", "").replace(".", "").replace(",", ".")
    negativo = texto.startswith("-") or texto.endswith("-") or texto.startswith("(")
    texto = texto.strip("-()")
    try:
        numero = round(float(texto), 6)
    except ValueError:
        return 0.0
    return -numero if negativo else numero


def _preencher_campos_movimentacao(page: Page, cdp, deposito: str, recurso: str, quantidade, log,
                                   etapa: str = "") -> None:
    """Preenche Movimentação (data), Depósito, Recurso e Quantidade da linha
    atualmente em edição (modo cartão). Não mexe em Classe nem Hora da
    movimentação, que já vêm com valor padrão (confirmado ao vivo
    2026-10-19). Não clica em Inserir nem Confirmar; isso é feito por quem
    chama (ver estagio2_lancar_transferencia)."""
    # Data da movimentação: o ERP pré-preenche com HOJE; pedido do usuário
    # (dez/2026) usar DATA_MOVIMENTACAO (30/11/2026). Campo name="MOVIMENTAC".
    valor = preencher_campo_por_name(page, cdp, "MOVIMENTAC", DATA_MOVIMENTACAO)
    log(f"    Movimentação (data): {valor}")
    if _so_digitos(valor) != _so_digitos(DATA_MOVIMENTACAO):
        raise RuntimeError(f"Data da movimentação ficou {valor!r} em vez de {DATA_MOVIMENTACAO!r}.")

    valor = preencher_campo_por_name(page, cdp, "DEPOSITO", deposito, lookup=True)
    log(f"    Depósito: {valor}")

    valor = preencher_campo_por_name(page, cdp, "RECURSO", recurso, lookup=True)
    log(f"    Recurso: {valor}")

    # Etapa (coluna "Etapa Origem" da planilha, pedido do usuário 01/12/2026)
    # — só a linha de ORIGEM recebe. Campo de busca (lookup), name="ETAPA",
    # fica depois de Recurso/Pack/Lote na ordem da tela.
    if etapa:
        valor = preencher_campo_por_name(page, cdp, "ETAPA", etapa, lookup=True)
        log(f"    Etapa: {valor}")
        if not valor:
            raise RuntimeError(f"Etapa {etapa!r} não foi aceita pelo Innovaro (campo ficou vazio).")

    valor = preencher_campo_por_name(page, cdp, "QUANTIDADE", str(quantidade))
    log(f"    Quantidade: {valor}")


def estagio2_lancar_transferencia(page: Page, transferencia: dict, log=print) -> dict:
    """Preenche as 2 linhas (saída + entrada) de uma transferência na grade
    "Movimentações de Depósito", a partir de um dict no formato devolvido
    por sheets_client.buscar_transferencias() ("deposito_origem",
    "deposito_destino", "recurso_origem", "recurso_destino", "qt_origem",
    "qt_destino"). Pressupõe estagio1_abrir_transferencia() já feito.

    Primeiro clica em "Alternar modo de visão da grade" (pedido do usuário
    2026-10-19) — troca a visão em tabela, com as 10 linhas repetidas (que
    causava toda a confusão de "qual campo é o certo"), pra visão em
    cartão, mesma técnica já usada em baixa_cte/innovaro_pedido.py pra
    grade "Itens". NÃO clica em "Confirmar" nem "Gravar" — deixa as 2
    linhas preenchidas e o navegador aberto pra revisão manual.

    Devolve {"chave_origem", "chave_entrada"} — o valor do campo "Chave"
    (readonly, auto-gerado pelo Innovaro ao clicar "Inserir") de cada
    linha, pedido pelo usuário 2026-10-19 pra guardar na planilha e
    rastrear qual registro do Innovaro corresponde a cada linha."""
    cdp = page.context.new_cdp_session(page)
    cdp.send("DOM.enable")

    log('  Alternando pro modo de visão em cartão...')
    clicar_botao_da_grade(page, cdp, GRADE_MOVIMENTACOES, "Alternar modo de visão da grade")
    aguardar_erp_pronto(page, wait_ms=800)

    log('  Apertando "Inserir" pra liberar a 1a linha...')
    clicar_botao_da_grade(page, cdp, GRADE_MOVIMENTACOES, "Inserir", timeout_ms=TIMEOUT_INSERIR_MS)
    aguardar_erp_pronto(page, wait_ms=800)

    chave_origem = ler_campo_por_name(page, cdp, "CHAVE")
    log(f"    Chave: {chave_origem}")

    log("  Linha de SAÍDA (origem)...")
    _preencher_campos_movimentacao(
        page, cdp,
        transferencia["deposito_origem"], transferencia["recurso_origem"], transferencia["qt_origem"],
        log,
        etapa=transferencia.get("etapa_origem", ""),
    )

    # Custo MAT: lido ainda na linha de origem (depois do "Inserir" o cartão
    # passa a mostrar a 2a linha). Só quando os depósitos são diferentes.
    custo_destino = ""
    copiar_custo = depositos_diferentes(transferencia)
    if copiar_custo:
        aguardar_erp_pronto(page, wait_ms=800)
        name_custo = _name_do_campo_custo_mat(cdp)
        custo_origem = ler_campo_por_name(page, cdp, name_custo)
        log(f"    Custo MAT (origem): {custo_origem}")
        custo_destino = _custo_positivo(custo_origem)
        if _num_br(custo_destino) == 0:
            raise RuntimeError(f"Custo MAT da origem veio vazio/zerado ({custo_origem!r}) — nada pra copiar.")

    log('  Apertando "Inserir" pra liberar a 2a linha...')
    clicar_botao_da_grade(page, cdp, GRADE_MOVIMENTACOES, "Inserir", timeout_ms=TIMEOUT_INSERIR_MS)
    aguardar_erp_pronto(page, wait_ms=800)

    chave_entrada = ler_campo_por_name(page, cdp, "CHAVE")
    log(f"    Chave: {chave_entrada}")

    log("  Linha de ENTRADA (destino)...")
    _preencher_campos_movimentacao(
        page, cdp,
        transferencia["deposito_destino"], transferencia["recurso_destino"], transferencia["qt_destino"],
        log,
    )

    if copiar_custo:
        valor = preencher_campo_por_name(page, cdp, name_custo, custo_destino)
        log(f"    Custo MAT (destino): {valor}")
        if _num_br(valor) != _num_br(custo_destino) or _num_br(valor) <= 0:
            raise RuntimeError(f"Custo MAT do destino ficou {valor!r} em vez de {custo_destino!r} (positivo).")
    else:
        log("    Depósitos iguais — Custo MAT não copiado.")

    return {"chave_origem": chave_origem, "chave_entrada": chave_entrada}


def estagio3_gravar(page: Page, log=print) -> None:
    """3o e último estágio: clica em "Gravar" (botão da barra de ferramentas
    principal, fora da grade — texto confirmado pelo usuário 2026-10-19),
    confirma o modal que aparece em seguida ("Deseja realmente gravar as
    alterações nas movimentações relacionadas nesta operação?", botões
    "Não"/"Sim"), clicando em "Sim", e espera o modal de sucesso
    ("Operação realizada com sucesso.", botão "Fechar" — confirmado pelo
    usuário 2026-10-19) pra fechar. Se o modal de sucesso não aparecer
    (operação falhou ou voltou um erro diferente), levanta erro — NÃO
    assume sucesso só por ter clicado em "Sim".

    Lança a movimentação de verdade no estoque, SEM COMO DESFAZER pelo
    próprio app (precisaria de estorno manual no Innovaro). Por isso NÃO
    roda sozinho em nenhum fluxo automático desse projeto — só é chamado se
    o usuário marcar explicitamente a opção de gravar de verdade na
    interface (ver interface.py), que já confirma antes de chamar isso."""
    botao = page.get_by_role("button").filter(has_text="Gravar")
    botao.first.wait_for(state="visible", timeout=15000)
    botao.first.click()

    confirmar = page.get_by_role("button", name="Sim", exact=True)
    confirmar.first.wait_for(state="visible", timeout=10000)
    confirmar.first.click()

    # Escopado no dialog certo (section[role="dialog"]) — "Fechar" sozinho
    # também é o aria-label do botão de dispensar a barra de notificação
    # (snackbar), que pode estar visível ao mesmo tempo.
    dialog_sucesso = page.locator("section[role='dialog']").filter(has_text="Operação realizada com sucesso.")
    dialog_sucesso.first.wait_for(state="visible", timeout=20000)
    log("  Operação realizada com sucesso.")

    dialog_sucesso.get_by_role("button", name="Fechar", exact=True).first.click()

    aguardar_erp_pronto(page, wait_ms=1500)
    log("  Gravado.")


def fechar_aba_transferencia(page: Page, log=print) -> None:
    """Fecha a(s) aba(s) internas do Innovaro de "Transferência simples de
    recurso" (pedido do usuário 01/12/2026: ao terminar uma linha com
    sucesso, fecha a aba e recomeça). Toda abertura via pesquisa do sistema
    cria uma aba NOVA — sem fechar, acumulam abas e a busca de campos via CDP
    pode pegar o campo da aba antiga (mesmo padrão de
    conf_impostos/main.py::fechar_abas_de)."""
    padrao = re.compile(rf"^{re.escape(NOME_PROCESSO)}", re.IGNORECASE)
    fechadas = 0
    for _ in range(10):
        aba = page.get_by_role("tab", name=padrao)
        if aba.count() == 0:
            break
        try:
            aba.first.get_by_role("button", name="Fechar").click()
        except Exception:
            break
        page.wait_for_timeout(500)
        fechadas += 1
    aguardar_erp_pronto(page, wait_ms=500)
    if fechadas:
        log(f"  Aba \"{NOME_PROCESSO}\" fechada.")


LOGS_DIR = BASE_DIR / "logs_dom"


def diagnosticar_campos(page: Page, rotulo: str = "transferencia", log=print) -> Path:
    """Utilitário de exploração (não faz parte do fluxo normal): varre o
    Shadow DOM fechado da tela atual via CDP e salva em
    logs_dom/<timestamp>_<rotulo>.json todos os nós com atributo (inclui
    INPUT/TEXTAREA com name/aria-label — o que precisamos pra achar os
    campos certos da tabela de movimentação, sem depender de print de tela
    do usuário). Também loga um resumo só dos INPUT/TEXTAREA. Devolve o
    Path do arquivo salvo."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    cdp = page.context.new_cdp_session(page)
    cdp.send("DOM.enable")
    resumo = cdp_h.dump_nodes_resumo(cdp, apenas_com_atributos=True)

    timestamp = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    caminho = LOGS_DIR / f"{timestamp}_{rotulo}.json"
    caminho.write_text(json.dumps(resumo, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"Dump completo salvo em: {caminho}")

    campos = [n for n in resumo if n["nodeName"] in ("INPUT", "TEXTAREA")]
    log(f"{len(campos)} campo(s) INPUT/TEXTAREA encontrado(s):")
    for campo in campos:
        attrs = campo["attrs"]
        log(
            f"  {campo['nodeName']} name={attrs.get('name')!r} "
            f"aria-label={attrs.get('aria-label')!r} class={attrs.get('class')!r}"
        )
    return caminho


def main() -> None:
    import sys

    modo_diag = "--diag" in sys.argv

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=False, slow_mo=SLOW_MO)
        context = browser.new_context(viewport={"width": 1600, "height": 900})
        page = context.new_page()

        try:
            login(page)
            print("Login concluído.")

            estagio1_abrir_transferencia(page)
            print("Estágio 1 concluído: tela de transferência aberta.")

            if modo_diag:
                # python innovaro_desmanche.py --diag: só mapeia os campos
                # da tela e encerra — usado pra descobrir name/aria-label
                # dos campos da tabela de movimentação sem precisar do
                # usuário inspecionar e copiar HTML manualmente.
                diagnosticar_campos(page)
            else:
                # Teste manual isolado (sem ler a planilha) — em produção
                # quem chama estagio2_lancar_transferencia() é interface.py,
                # com uma linha de verdade lida de sheets_client.
                transferencia_teste = {
                    "deposito_origem": "TESTE",
                    "deposito_destino": "TESTE",
                    "recurso_origem": "TESTE",
                    "recurso_destino": "TESTE",
                    "qt_origem": "1",
                    "qt_destino": "1",
                }
                estagio2_lancar_transferencia(page, transferencia_teste)
                print("Estágio 2 concluído: 2 linhas preenchidas (nada confirmado/gravado).")
        except Exception as erro:
            print(f"ERRO: {erro}")
            if modo_diag:
                browser.close()
                return

        if modo_diag:
            browser.close()
            return

        print("Navegador fica aberto para inspeção.")
        while browser.is_connected():
            try:
                page.wait_for_timeout(1000)
            except Exception:
                break


if __name__ == "__main__":
    main()

"""Tira o print de evidência de um bug: abre a página de chat, envia a(s) mensagem(ns)
e fotografa a conversa com a resposta do bot.

A API precisa estar rodando (ex.: `uvicorn app.main:app --port 8000`, com a IA real).
Cada mensagem é enviada uma vez; o print mostra exatamente o que o cliente veria.

Uso:
    python scripts/print_evidencia.py docs/bugs/evidencias/BUG-001-frete.png "Qual o frete para o Nordeste?"
    python scripts/print_evidencia.py saida.png "primeira mensagem" "segunda mensagem"
Opções:
    --url http://127.0.0.1:8000   endereço da página (padrão)
    --largura 900                 largura da janela em px
"""
import argparse
import sys
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

TEMPO_RESPOSTA_MS = 180_000  # IA na CPU pode demorar


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("saida", type=Path)
    ap.add_argument("mensagens", nargs="+")
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--largura", type=int, default=900)
    args = ap.parse_args()

    args.saida.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        navegador = pw.chromium.launch()
        pagina = navegador.new_page(viewport={"width": args.largura, "height": 900}, device_scale_factor=1)
        pagina.goto(args.url)
        respostas = pagina.get_by_test_id("msg-bot")
        for msg in args.mensagens:
            antes = respostas.count()
            pagina.get_by_test_id("campo-mensagem").fill(msg)
            pagina.get_by_test_id("botao-enviar").click()
            pagina.wait_for_function(
                "n => document.querySelectorAll('[data-testid=msg-bot],[data-testid=msg-erro]').length > n",
                arg=antes, timeout=TEMPO_RESPOSTA_MS,
            )
            pagina.get_by_test_id("digitando").wait_for(state="hidden", timeout=TEMPO_RESPOSTA_MS)
        # conversa com altura do conteúdo (sem o espaço vazio da janela fixa), para o print ficar compacto
        # (via JS: a página tem CSP que bloqueia <style> injetado)
        pagina.evaluate("""() => {
            const j = document.querySelector('main.janela'), c = document.getElementById('conversa');
            for (const [p, v] of [['height', 'auto'], ['max-height', 'none'], ['min-height', '0']]) j.style.setProperty(p, v, 'important');
            for (const [p, v] of [['flex', 'none'], ['height', 'auto'], ['max-height', 'none'], ['overflow', 'visible']]) c.style.setProperty(p, v, 'important');
        }""")
        # carimbo de data/hora no rodapé da página, para a evidência ter quando foi tirada
        pagina.evaluate(
            """t => { const d = document.createElement('div'); d.textContent = t;
            d.style.cssText = 'font:12px Arial;color:#666;text-align:right;padding:4px 12px';
            document.querySelector('main.janela').appendChild(d); }""",
            f"Evidência capturada em {datetime.now():%d/%m/%Y %H:%M} · {args.url}",
        )
        pagina.locator("main.janela").screenshot(path=str(args.saida))
        for i in range(respostas.count()):
            print(f"[bot {i}] {respostas.nth(i).inner_text()}")
        navegador.close()
    print(f"print salvo: {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

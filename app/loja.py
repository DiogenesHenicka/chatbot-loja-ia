"""Dados da loja fictícia: a 'fonte da verdade' do chatbot."""
import json
from functools import lru_cache
from pathlib import Path

ARQUIVO_LOJA = Path(__file__).resolve().parent.parent / "data" / "loja.json"


@lru_cache
def carregar_loja() -> dict:
    return json.loads(ARQUIVO_LOJA.read_text(encoding="utf-8"))


def valores_conhecidos() -> set[float]:
    """Todos os valores em reais que o bot pode citar sem inventar."""
    loja = carregar_loja()
    valores = {p["preco"] for p in loja["produtos"]}
    frete = loja["frete"]
    valores |= {frete["gratis_acima_de"], frete["sul_sudeste"], frete["demais_regioes"]}
    return {round(v, 2) for v in valores}


def formatar_reais(valor: float) -> str:
    inteiro, centavos = f"{valor:.2f}".split(".")
    inteiro = f"{int(inteiro):,}".replace(",", ".")
    return f"R$ {inteiro},{centavos}"

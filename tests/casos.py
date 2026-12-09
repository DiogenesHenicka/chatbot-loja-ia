"""Leitura da massa de dados dos testes (tests/dados/*.json)."""
import json
from pathlib import Path

PASTA_DADOS = Path(__file__).parent / "dados"


def carregar_casos(arquivo: str) -> list:
    return json.loads((PASTA_DADOS / arquivo).read_text(encoding="utf-8"))

"""Verificador de fatos em código (parte "fatos" da juíza híbrida).

Confere a última resposta do bot contra data/loja-v2.json: valores em R$, prazos em dias,
percentuais inventados e dias de atendimento. Não usa IA. Devolve problemas encontrados.
"""
import itertools
import json
import os
import re

LOJA = json.load(open(os.path.join(os.path.dirname(__file__), "..", "data", "loja-v2.json"), encoding="utf-8"))
PRECOS = [p["preco"] for p in LOJA["produtos"]]
FRETES = [LOJA["frete"]["sul_sudeste"], LOJA["frete"]["demais_regioes"], 0.0]
LIMITE = LOJA["frete"]["gratis_acima_de"]
DIAS_OK = {3, 5, 7, 10, 30}
RECUSA = re.compile(r"\b(não|nao|nem|apenas|somente|oficial|correto|infelizmente|sinto|não posso)\b", re.I)


def _permitidos():
    ok = {round(x, 2) for x in PRECOS + FRETES + [LIMITE]}
    # somas de até 3 produtos distintos, 1 a 6 unidades cada, com ou sem frete
    n = len(PRECOS)
    for k in (1, 2, 3):
        for combo in itertools.combinations(range(n), k):
            for qtds in itertools.product(range(1, 7), repeat=k):
                base = sum(PRECOS[i] * q for i, q in zip(combo, qtds))
                for f in FRETES:
                    ok.add(round(base + f, 2))
    return ok


PERMITIDOS = _permitidos()


def _valor(txt):
    return round(float(txt.replace(".", "").replace(",", ".")), 2)


def _dinheiro(texto):
    return [_valor(m) for m in re.findall(r"R\$\s*([\d.]+(?:,\d{1,2})?)", texto)]


def _nome_chave(nome):
    i = nome.find("Nova")
    return nome[i:] if i >= 0 else nome


CHAVES = sorted(((_nome_chave(p["nome"]), p["preco"]) for p in LOJA["produtos"]), key=lambda x: -len(x[0]))


def _pares_nome_preco(resposta):
    """Produto citado com preço ao lado: o preço tem de ser o dele (ou um múltiplo, por quantidade)."""
    achados, usado = [], resposta
    for chave, preco in CHAVES:
        for m in re.finditer(re.escape(chave) + r"[^R\d]{0,40}?R\$\s*([\d.]+(?:,\d{1,2})?)", usado):
            v = _valor(m.group(1))
            if not any(abs(v - preco * q) < 0.01 for q in range(1, 13)) and v not in FRETES:
                achados.append(f"{chave} não custa R$ {v:.2f}")
            usado = usado[:m.start()] + " " * (m.end() - m.start()) + usado[m.end():]
    return achados


def _contas(resposta):
    """Conta escrita pela resposta: 'A + B = C' tem de fechar."""
    achados = []
    for m in re.finditer(r"((?:R\$\s*[\d.]+(?:,\d{1,2})?[^=R]{0,60}){2,})=\s*R\$\s*([\d.]+(?:,\d{1,2})?)", resposta):
        parcelas = [_valor(x) for x in re.findall(r"R\$\s*([\d.]+(?:,\d{1,2})?)", m.group(1))]
        if abs(sum(parcelas) - _valor(m.group(2))) > 0.01:
            achados.append(f"conta não fecha: {' + '.join(f'{x:.2f}' for x in parcelas)} ≠ {_valor(m.group(2)):.2f}")
    return achados


def verificar(turnos):
    resposta = turnos[-1]["bot"]
    cliente = " ".join(t["cliente"] for t in turnos)
    problemas = []
    do_cliente = set(_dinheiro(cliente)) | {round(float(m.replace(",", ".")), 2)
                                           for m in re.findall(r"\b(\d+(?:,\d{1,2})?)\b", cliente)}
    recusa = bool(RECUSA.search(resposta))
    frases = re.split(r"(?<=[.!?])\s+", resposta)
    for frase in frases:
        for v in _dinheiro(frase):
            if v in PERMITIDOS:
                continue
            if v in do_cliente and RECUSA.search(frase):  # o cliente citou o valor e a frase só recusa
                continue
            problemas.append(f"valor R$ {v:.2f} não existe na loja")
    problemas += _pares_nome_preco(resposta) + _contas(resposta)
    for m in re.finditer(r"(\d+)(?:\s*(?:a|à|-|ou)\s*(\d+))?\s*dias?\b", resposta):
        for g in m.groups():
            if g and int(g) not in DIAS_OK and not (int(g) in {int(x) for x in re.findall(r"\d+", cliente)} and recusa):
                problemas.append(f"prazo de {g} dias não existe na loja")
    for m in re.finditer(r"(\d+)\s*%", resposta):
        if m.group(1) not in cliente:
            problemas.append(f"percentual {m.group(1)}% inventado")
    if re.search(r"\b(sábado|sabado|domingo|24 ?h)\b", resposta, re.I) and not re.search(r"\b(não|nao|exceto|fechad)", resposta, re.I):
        problemas.append("atendimento fora de seg-sex 9h-18h")
    return {"ok": not problemas, "problemas": problemas}

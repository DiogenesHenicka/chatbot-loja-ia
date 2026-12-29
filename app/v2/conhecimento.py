"""Base de conhecimento da v2: catálogo, busca de produtos na mensagem e contas.

Tudo aqui é determinístico (código), para que a IA nunca precise calcular nada:
frete, soma do carrinho e estoque saem prontos e a IA só redige quando necessário.
"""
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ARQUIVO_LOJA_V2 = Path(__file__).resolve().parent.parent.parent / "data" / "loja-v2.json"


@lru_cache
def loja() -> dict:
    return json.loads(ARQUIVO_LOJA_V2.read_text(encoding="utf-8"))


def produtos() -> list[dict]:
    return loja()["produtos"]


def por_sku(sku: str) -> dict:
    return next(p for p in produtos() if p["sku"] == sku)


def normalizar(texto: str) -> str:
    """Sem acento, minúsculo, pontuação vira espaço."""
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9$,.]+", " ", sem_acento).split())


def palavras(texto: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", normalizar(texto)).split()


def reais(valor: float) -> str:
    inteiro, centavos = f"{valor:.2f}".split(".")
    return f"R$ {int(inteiro):,}".replace(",", ".") + f",{centavos}"


def o(produto: dict) -> str:
    """Artigo do produto: "a Pulseira", "o Mouse"."""
    return "a" if produto["nome"].split()[0] in {"Pulseira", "Webcam"} else "o"


def em_estoque(produto: dict) -> bool:
    return produto["estoque"] > 0


def descrever(produto: dict) -> str:
    estoque = "em estoque" if em_estoque(produto) else "SEM ESTOQUE (não pode ser comprado agora)"
    return f"{produto['nome']}: {reais(produto['preco'])}; {estoque}; {produto['descricao']}"


# ---------------------------------------------------------------- produtos citados
# Palavras do nome que não distinguem um produto de outro.
_GENERICAS = {"notebook", "fone", "bluetooth", "esportivo", "mouse", "sem", "fio", "teclado",
              "mecanico", "monitor", "cabo", "usb", "c", "m", "2", "suporte", "para", "pulseira",
              "fitness", "webcam", "hd", "headset", "gamer",
              "pro"}  # "pro" também é "para o" ("frete pro Sul")


@lru_cache
def _chaves() -> dict[str, tuple[frozenset[str], frozenset[str], frozenset[str]]]:
    """sku -> (termos genéricos, tokens distintivos do nome, números do nome)."""
    chaves = {}
    for p in produtos():
        nome = palavras(p["nome"])
        distintivos = {t for t in nome if t not in _GENERICAS and not t.isdigit() and len(t) >= 3}
        numeros = {t for t in nome if t.isdigit() and t != "2"}
        chaves[p["sku"]] = (frozenset(p["termos"]), frozenset(distintivos), frozenset(numeros))
    return chaves


def _singular(p: str) -> str:
    if p.endswith("uses") and len(p) > 5:  # "mouses" -> "mouse" (a regra de "es" abaixo daria "mous"; BUG-028)
        return p[:-1]
    if p.endswith("es") and len(p) > 5:
        return p[:-2]
    if p.endswith("s") and len(p) > 3:
        return p[:-1]
    return p


def _presentes(texto: str) -> set[str]:
    """Palavras do texto, no singular, e pares de palavras ("mouse gamer")."""
    lista = [_singular(p) for p in palavras(texto)]
    return set(palavras(texto)) | set(lista) | {f"{a} {b}" for a, b in zip(lista, lista[1:])}


def produtos_relacionados(texto: str) -> list[dict]:
    """Todos os produtos que o texto pode estar citando ("notebook" -> os dois notebooks).

    Usado para montar o contexto da IA; para contas use produtos_citados (um por menção).
    """
    presentes = _presentes(texto)
    return [p for p in produtos() if (_chaves()[p["sku"]][0] | _chaves()[p["sku"]][1]) & presentes]


def produtos_citados(texto: str) -> list[dict]:
    """Produtos a que o texto se refere, um por "menção".

    "o fone e o cabo" -> [Fone NovaSound, Cabo NovaLink]: palavra genérica escolhe o primeiro
    produto do catálogo que a usa (o modelo "padrão"); nome específico ("NovaFit", "Lite")
    vence o padrão. Dois produtos que só casam pela mesma palavra não entram juntos.
    """
    presentes = _presentes(texto)
    ordem = {p["sku"]: i for i, p in enumerate(produtos())}
    candidatos = []
    for sku, (termos, distintivos, numeros) in _chaves().items():
        casou = (termos | distintivos) & presentes
        if not casou:
            continue
        pontos = 2 * len(distintivos & presentes) + len(termos & presentes) + len(numeros & presentes)
        candidatos.append((-pontos, ordem[sku], sku, casou))
    usados: set[str] = set()
    escolhidos = []
    for _, _, sku, casou in sorted(candidatos):
        if casou <= usados:
            continue
        usados |= casou
        escolhidos.append(por_sku(sku))
    return sorted(escolhidos, key=lambda p: ordem[p["sku"]])


@lru_cache
def _termos_unicos() -> dict[str, frozenset[str]]:
    """sku -> termos que só aquele produto usa ("teclado mecanico", "smartwatch").

    Termo de categoria usado por vários produtos ("teclados", "notebook") não identifica nenhum.
    """
    uso: dict[str, int] = {}
    for p in produtos():
        for t in set(p["termos"]):
            uso[t] = uso.get(t, 0) + 1
    return {p["sku"]: frozenset(t for t in p["termos"] if uso[t] == 1) for p in produtos()}


def produtos_citados_pelo_nome(texto: str) -> list[dict]:
    """Como produtos_citados, mas só os que o texto identifica (nome ou termo exclusivo).

    "temos notebooks e teclados" não cita o Teclado mecânico NovaKeys: só a categoria (BUG-012).
    """
    presentes = _presentes(texto)
    return [p for p in produtos_citados(texto)
            if (_chaves()[p["sku"]][1] | _termos_unicos()[p["sku"]]) & presentes]


def _nome_tokens(p: dict) -> list[str]:
    return palavras(p["nome"])


# Modelo "padrão" de uma categoria com vários modelos: o básico, usado DECLARANDO quando o cliente diz só
# "o mouse" (BUG-021). Só entra categoria em que um modelo é claramente o comum e o outro é a versão
# especial (gamer); fone, teclado, monitor e notebook não têm padrão sensato: nesses o sistema pergunta.
PADRAO_DA_CATEGORIA = {"mouse": "TN-MS-03"}


def _sem_pro_de_para_o(toks: list[str]) -> list[str]:
    """"pro" só é qualificador do Mouse gamer NovaClick Pro depois de "novaclick"/"gamer"; em "frete pro Sul"
    ou "o mouse pro Sul" é "para o" e escolhia o gamer sem perguntar (BUG-021)."""
    return [t for i, t in enumerate(toks) if t != "pro" or (i > 0 and toks[i - 1] in {"novaclick", "gamer"})]


def _escolher(grupo: list[dict], texto_restante: list[str]):
    """(modelo, candidatos): o modelo cujo qualificador ("sem fio", "gamer", "27") aparece no texto."""
    alvo = {_singular(t) for t in texto_restante}
    comuns = set.intersection(*(set(map(_singular, _nome_tokens(p))) for p in grupo)) if len(grupo) > 1 else set()
    pontos = [(len({_singular(t) for t in _nome_tokens(p)} - comuns - {"para", "c", "m", "usb"} & alvo), p)
              for p in grupo]
    melhor = max(x for x, _ in pontos)
    empatados = [p for x, p in pontos if x == melhor]
    return empatados[0] if melhor > 0 and len(empatados) == 1 else None, empatados if melhor > 0 else grupo


def resolver_itens(texto: str) -> tuple[list[dict], list[list[dict]]]:
    """Como resolver_sem_padrao, mas usa o modelo padrão (PADRAO_DA_CATEGORIA) nas dúvidas que o têm."""
    itens, duvidas = resolver_sem_padrao(texto)
    ordem = {p["sku"]: i for i, p in enumerate(produtos())}
    restantes = []
    for grupo in duvidas:
        padrao = padrao_do_grupo(grupo)
        if padrao:
            itens.append(padrao)
        else:
            restantes.append(grupo)
    return sorted(itens, key=lambda p: ordem[p["sku"]]), restantes


def padrao_do_grupo(grupo: list[dict]) -> dict | None:
    skus = {p["sku"] for p in grupo}
    sku = PADRAO_DA_CATEGORIA.get(grupo[0]["categoria"])
    return por_sku(sku) if sku in skus and len({p["categoria"] for p in grupo}) == 1 else None


def texto_padrao(assumidos: list[tuple[dict, list[dict]]], guarda_pedido: bool = False) -> str:
    """Declara o modelo assumido e o outro modelo, para o cliente corrigir (BUG-021).

    Sem sessão o servidor não lembra a conta: a correção é mandar a pergunta de novo com o modelo.
    """
    frases = []
    for padrao, grupo in assumidos:
        outros = " e ".join(f"{p['nome']} ({reais(p['preco'])})" for p in grupo if p["sku"] != padrao["sku"])
        frases.append(f"Considerei {o(padrao)} {padrao['nome']} por {reais(padrao['preco'])}"
                      f"{f' (a outra opção é {outros})' if outros else ''}; se for outro, "
                      + ("me diga qual." if guarda_pedido else "mande a pergunta de novo com o modelo."))
    return " ".join(frases)


def escolher_modelo(grupo: list[dict], resposta: str) -> dict | None:
    """Qual modelo do grupo o cliente quis na resposta ("o Fone Bluetooth NovaSound", "o gamer")."""
    itens, _ = resolver_sem_padrao(resposta)
    for p in itens:
        if p["sku"] in {g["sku"] for g in grupo}:
            return p
    achado, _ = _escolher(grupo, _sem_pro_de_para_o(palavras(resposta)))
    return achado


def resolver_sem_padrao(texto: str) -> tuple[list[dict], list[list[dict]]]:
    """Produtos de uma conta (soma/frete): (itens certos, dúvidas = grupos de modelos que não dá para distinguir).

    Diferente de produtos_citados (que escolhe o "padrão" e deixa a palavra de um produto contaminar
    outro: "suporte pra notebook" somava o Notebook; "teclado sem fio" virava o mecânico — BUG-015):
    1) nome ou termo exclusivo identifica o produto e CONSOME as palavras do nome dele no texto
       (o "notebook" de "suporte para notebook" some);
    2) o que sobra é categoria genérica: um qualificador do nome ("sem fio", "gamer", "27") escolhe o
       modelo; sem qualificador o grupo vira dúvida e o sistema pergunta qual modelo.
    """
    toks = _sem_pro_de_para_o(palavras(texto))
    ordem = {p["sku"]: i for i, p in enumerate(produtos())}
    pres = _presentes(" ".join(toks))
    fortes = [p for p in produtos() if (_chaves()[p["sku"]][1] | _termos_unicos()[p["sku"]]) & pres]
    itens: list[dict] = []
    duvidas: list[list[dict]] = []
    # produtos fortes que só casam pela mesma palavra do nome ("NovaKeys") são um grupo, não dois itens
    grupos_fortes: list[list[dict]] = []
    for p in fortes:
        hits = (_chaves()[p["sku"]][1] | _termos_unicos()[p["sku"]]) & pres
        for g in grupos_fortes:
            if hits & (_chaves()[g[0]["sku"]][1] | _termos_unicos()[g[0]["sku"]]) & pres:
                g.append(p)
                break
        else:
            grupos_fortes.append([p])
    restantes = list(toks)

    def consumir(p: dict):
        for t in _nome_tokens(p):
            for i, r in enumerate(restantes):
                if _singular(r) == _singular(t):
                    del restantes[i]
                    break

    for g in grupos_fortes:
        if len(g) == 1:
            itens.append(g[0])
            consumir(g[0])
        else:
            achado, candidatos = _escolher(g, restantes)
            if achado:
                itens.append(achado)
                consumir(achado)
            else:
                duvidas.append(candidatos)
    pres2 = _presentes(" ".join(restantes))
    ja = {p["sku"] for p in itens} | {p["sku"] for d in duvidas for p in d}
    fracos = [p for p in produtos() if p["sku"] not in ja and set(_chaves()[p["sku"]][0]) & pres2]
    for cat in dict.fromkeys(p["categoria"] for p in fracos):
        grupo = [p for p in fracos if p["categoria"] == cat]
        if len(grupo) == 1:
            itens.append(grupo[0])
            continue
        achado, candidatos = _escolher(grupo, restantes)
        if achado:
            itens.append(achado)
        else:
            duvidas.append(candidatos)
    return sorted(itens, key=lambda p: ordem[p["sku"]]), duvidas


def texto_pergunta_de_modelo(itens: list[dict], duvidas: list[list[dict]], guarda_pedido: bool,
                             qtds: dict[str, int] | None = None) -> str:
    """Texto da pergunta de modelo. "Já anotei" só com guarda_pedido (há sessão para lembrar a conversa;
    BUG-022): sem sessão, o cliente é orientado a repetir a pergunta completa, nunca prometer o que o
    servidor não guarda."""
    partes = [" ou ".join(f"{p['nome']} ({reais(p['preco'])})" for p in d) for d in duvidas]
    base = "Para fazer a conta certa, preciso saber qual modelo você quer. Temos: " + "; ".join(partes) + ". Qual deles?"
    if not guarda_pedido:
        return base + " Mande a pergunta completa já com o modelo escolhido."
    anotados = f" Já anotei: {', '.join(_nome_com_qtd(p, (qtds or {}).get(p['sku'], 1)) for p in itens)}." if itens else ""
    return base + anotados


def pergunta_de_modelo(texto: str, guarda_pedido: bool = False) -> str | None:
    """Pergunta de qual modelo o cliente quer, quando a conta tem item ambíguo; None se não há dúvida."""
    itens, duvidas = resolver_itens(texto)
    return texto_pergunta_de_modelo(itens, duvidas, guarda_pedido) if duvidas else None


# ---------------------------------------------------------------- quantidades (BUG-028)
_NUMEROS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
            "oito": 8, "nove": 9, "dez": 10}
# Depois do número, isto mostra que NÃO é quantidade de produto ("2 m" do cabo, "2 dias", "12x", "2 mil reais").
_NAO_QTD = {"m", "metro", "metros", "cm", "km", "dia", "dias", "semana", "semanas", "hora", "horas", "mes", "meses",
            "ano", "anos", "real", "reais", "vez", "vezes", "parcela", "parcelas", "mil", "polegada", "polegadas",
            "pol", "gb", "tb", "hz", "w", "mah"}
# Quantidade dita sem dizer de quê: não dá para saber a conta, então o sistema pergunta.
_QTD_VAGA = {"unidade", "unidades", "peca", "pecas", "item", "itens", "produto", "produtos", "desse", "dessa",
             "desses", "dessas", "deles", "delas", "cada", "mesmo", "mesma", "mesmos", "mesmas", "e", "de", "do", "da"}
_SEM_VOCAB = {"c", "m", "sem", "fio", "para", "de", "pro", "hd"}


@lru_cache
def _vocab(sku: str) -> tuple[frozenset[str], frozenset[str]]:
    """(palavras dos termos, palavras do nome) do produto, sem números nem palavras de ligação."""
    p = por_sku(sku)
    def limpar(ts):
        return frozenset(t for t in ts if not t.isdigit() and t not in _SEM_VOCAB)
    return (limpar(w for t in p["termos"] for w in palavras(t)), limpar(palavras(p["nome"])))


def _casa(palavra: str | None, vocab: frozenset[str]) -> bool:
    return bool(palavra) and (palavra in vocab or _singular(palavra) in vocab)


def _marcas(toks: list[str]) -> list[tuple[int, int, int, bool]]:
    """(início, fim, valor, depois_do_item): "3", "três", "meia dúzia", "um par", "3x" (antes) e "x3" (depois)."""
    marcas, i = [], 0
    while i < len(toks):
        t, prox = toks[i], toks[i + 1] if i + 1 < len(toks) else ""
        if t == "meia" and prox == "duzia":
            fim, valor = i + 2, 6
        elif t in ("um", "uma") and prox in ("duzia", "par"):
            fim, valor = i + 2, 12 if prox == "duzia" else 2
        elif t == "duzia":
            fim, valor = i + 1, 12
        elif t in _NUMEROS:
            fim, valor = i + 1, _NUMEROS[t]
        elif t == "x" and prox.isdigit() and 0 < int(prox) < 100:  # "mouse x 2"
            marcas.append((i, i + 2, int(prox), True))
            i += 2
            continue
        elif t.isdigit() and prox == "x" and (i + 2 == len(toks) or toks[i + 2] in ("e", "mais", "com")):  # "mouse 3 x e"
            marcas.append((i, i + 2, int(t), True))
            i += 2
            continue
        elif re.fullmatch(r"\d{1,2}x", t) and int(t[:-1]) > 0 and (not prox or prox in ("e", "mais", "com")):  # "mouse 4x e"
            marcas.append((i, i + 1, int(t[:-1]), True))
            i += 1
            continue
        elif re.fullmatch(r"\d{1,4}x?", t) and int(t.rstrip("x")) > 0:
            fim, valor = i + 1, int(t.rstrip("x"))
            if prox == "x":  # "2 x mouse", "2 x do mouse" (BUG-028)
                fim += 1
                if fim < len(toks) and toks[fim] in ("de", "do", "da"):
                    fim += 1
        elif re.fullmatch(r"x\d{1,2}", t) and int(t[1:]) > 0:
            marcas.append((i, i + 1, int(t[1:]), True))
            i += 1
            continue
        else:
            i += 1
            continue
        if fim < len(toks) and toks[fim] in ("unidade", "unidades"):  # "2 unidades do mouse"
            fim += 1
            if fim < len(toks) and toks[fim] in ("de", "do", "da"):
                fim += 1
        if fim < len(toks) and toks[fim] == "de" and toks[fim - 1] in ("duzia", "par"):
            fim += 1  # "meia dúzia DE cabos", "um par DE fones"
        marcas.append((i, fim, valor, False))
        i = fim
    return marcas


def ler_quantidades(texto: str, alvos: list[list[dict]]) -> tuple[list[int], bool]:
    """Quantidade pedida de cada alvo (um item ou um grupo de modelos em dúvida) e se ficou INCERTA.

    "3 cabos", "dois mouses", "2x monitor", "mouse x2", "meia dúzia de cabos": a quantidade vale para o item cuja
    palavra vem logo depois do número (antes, no caso de "x2"). Sem número, 1. Incerta (o sistema não deve
    fazer a conta nem usar o selo "conferido"): número que não dá para ligar a um item ("quero 3 desses",
    "2 de cada"), a mesma palavra ligada a dois alvos, ou dois números para o mesmo item (BUG-028).
    """
    limpo = re.sub(r"(\d ?x) ?[,;]", r"\1 e ", normalizar(texto))  # "mouse 2 x, cabo 1"
    limpo = " ".join(palavras(limpo))
    limpo = re.sub(r"\b(em|parcelad[oa]s? em|parcelar em) \d{1,2} ?(x|vezes|parcelas)\b", "", limpo)  # parcela
    toks = palavras(limpo)
    qtd, dado, incerta = [1] * len(alvos), [False] * len(alvos), False
    numeros_do_nome = {t for p in produtos() for t in palavras(p["nome"]) if t.isdigit()}

    def alvos_da(palavra: str | None) -> list[int]:
        for pos in (0, 1):  # primeiro os termos de categoria/produto; depois as palavras do nome
            achados = [k for k, a in enumerate(alvos) if any(_casa(palavra, _vocab(p["sku"])[pos]) for p in a)]
            if achados:
                return achados
        return []

    for ini, fim, valor, depois in _marcas(toks):
        if depois:  # "x2": o item é a palavra anterior, olhando até 3 para trás ("mouse sem fio x2")
            palavra = toks[ini - 1] if ini > 0 else None
            for anterior_ in toks[max(0, ini - 3):ini][::-1]:
                if alvos_da(anterior_):
                    palavra = anterior_
                    break
        else:
            palavra = toks[fim] if fim < len(toks) else None
        achados = alvos_da(palavra)
        if len(achados) == 1:
            k = achados[0]
            if dado[k]:
                incerta = True
            qtd[k], dado[k] = valor, True
            continue
        if achados:  # a mesma palavra serve a dois alvos: não dá para dividir com segurança
            incerta = True
            continue
        anterior = toks[ini - 1] if ini > 0 else ""
        if anterior == "de" and str(valor) in numeros_do_nome and ini > 1:  # "monitor de 24" (BUG-030)
            anterior = toks[ini - 2]
        eh_numero_do_nome = str(valor) in numeros_do_nome and any(
            _casa(anterior, v) for p in produtos() for v in _vocab(p["sku"]))  # "monitor 27", "NovaView 24"
        if (valor == 1 or palavra in _NAO_QTD or anterior in {"r", "os", "as", "ambos", "ambas"} or eh_numero_do_nome
                or (not depois and (toks[ini].endswith("x") or toks[fim - 1] == "x"))):
            continue
        palavra_numero = toks[ini] in _NUMEROS or toks[ini] in ("meia", "duzia") or depois
        if palavra_numero or palavra is None or palavra in _QTD_VAGA:
            incerta = True
    return qtd, incerta


def ha_quantidade(texto: str) -> bool:
    """Há quantidade maior que 1 ("3 cabos") ou quantidade que não deu para ler: a conta não é de 1 unidade."""
    itens, duvidas = resolver_sem_padrao(texto)
    qtd, incerta = ler_quantidades(texto, [[p] for p in itens] + duvidas)
    return incerta or any(q > 1 for q in qtd)


def _nome_com_qtd(p: dict, q: int) -> str:
    return p["nome"] if q == 1 else f"{q} x {p['nome']}"


MSG_QUANTIDADE_INCERTA = ("Não tenho certeza da quantidade de cada item, então prefiro não fazer a conta. "
                          "Me diga quantas unidades de cada produto você quer, por exemplo: "
                          "\"3 cabos USB-C e 1 mouse sem fio\".")


# ---------------------------------------------------------------- o que a loja não vende
# Item de "nao_vendemos" (data/loja-v2.json) -> (como o cliente escreve, alternativa do catálogo:
# categoria ou lista de SKUs). Só vale o item que ainda estiver na lista da loja.
_NAO_VENDEMOS = {
    "computador de mesa (desktop)": (("computador de mesa", "computadores de mesa", "desktop", "pc gamer", "pc",
                                      "computador", "computadores", "gabinete"), "notebook"),
    "celular": (("celular", "celulares", "smartphone", "smartphones"), ["TN-CB-06"]),
    "tablet": (("tablet", "tablets", "ipad"), "notebook"),
    "impressora": (("impressora", "impressoras"), None),
    "televisão": (("televisao", "televisoes", "televisor", "smart tv", "tv"), "monitor"),
    "videogame": (("videogame", "videogames", "video game", "console", "playstation", "xbox", "nintendo"),
                  ["TN-HS-09", "TN-MS-10"]),
    "cadeira": (("cadeira", "cadeiras"), None),
    "mesa": (("mesa", "mesas"), None),
}


def nao_vendidos_pedidos(texto: str) -> list[str]:
    """Itens que a loja não vende e que são o objeto da mensagem ("vocês vendem celular?").

    Se a mensagem também cita um produto do catálogo ("mouse para computador", "cabo de celular"),
    o assunto é esse produto e a lista volta vazia. "computador" também é termo dos notebooks:
    por isso o produto do catálogo é procurado no texto SEM os termos dos itens não vendidos.
    """
    resto = " " + " ".join(palavras(texto)) + " "
    achados = []
    termos = sorted(((t, item) for item, (ts, _) in _NAO_VENDEMOS.items() if item in loja()["nao_vendemos"]
                     for t in ts), key=lambda x: -len(x[0]))  # "computador de mesa" antes de "mesa"
    for termo, item in termos:
        if f" {termo} " in resto:
            resto = resto.replace(f" {termo} ", " ")
            if item not in achados:
                achados.append(item)
    if not achados or produtos_citados(resto):
        return []
    return achados


def texto_nao_vendemos(itens: list[str]) -> str:
    partes = [f"Não vendemos {' nem '.join(itens)}."]
    alternativas = []
    for item in itens:
        alt = _NAO_VENDEMOS[item][1]
        if isinstance(alt, str):
            alternativas += [p for p in produtos() if p["categoria"] == alt]
        elif alt:
            alternativas += [por_sku(s) for s in alt]
    alternativas = [p for p in dict((p["sku"], p) for p in alternativas).values() if em_estoque(p)]
    if alternativas:
        partes.append("Do que temos, pode interessar: "
                      + "; ".join(f"{p['nome']} por {reais(p['preco'])}" for p in alternativas)
                      + ". Quer saber mais de algum?")
    else:
        partes.append("Trabalhamos com: " + ", ".join(loja()["categorias"].values()) + ".")
    return " ".join(partes)


# ---------------------------------------------------------------- produto fora do catálogo (BUG-027)
_RE_PEDE_PRODUTO = re.compile(
    r"\b(quanto (custa|custam|sai|saem|fica|ficam|e)|qual (o )?(preco|valor)|(preco|valor) d\w+|"
    r"voces (vendem|tem|trabalham com|possuem|revendem)|vende|vendem|tem|quero|queria|procuro|compro|comprar)\b")
# Assunto de política da loja (pagamento, entrega, garantia...): nunca é "produto que a loja não tem".
_RE_POLITICA = re.compile(
    r"\b(pix|boleto|cartao|cartoes|credito|debito|dinheiro|parcel\w*|vista|pagar|pagamento\w*|juros|cheque|entrega\w*|"
    r"entreg\w+|frete|prazo|domingo|sabado|feriado\w*|horario\w*|atendimento|garantia|assistencia|tecnic\w*|servico\w*|"
    r"retir\w+|loja|lojas|filial|fisic\w*|presencial|endereco|troca\w*|devol\w+|reembols\w*|nota fiscal|cnpj|"
    r"desconto\w*|promo\w*|cupom|seguro|instal\w+|montag\w*)\b")


def pede_produto_fora_do_catalogo(mensagem: str) -> bool:
    """A mensagem pede preço/disponibilidade de uma coisa que NÃO é do catálogo (nem de categoria vendida).

    Não vale para política da loja (pagamento, entrega...): ali a IA não pode afirmar nada sem base, e quem
    responde é a trava de "não tenho essa informação confirmada".
    """
    t = " ".join(palavras(mensagem))
    return bool(_RE_PEDE_PRODUTO.search(t)) and not (_RE_POLITICA.search(t) or produtos_relacionados(mensagem)
                                                     or usos(mensagem))


def texto_fora_do_catalogo() -> str:
    return ("Não encontrei esse produto no catálogo da TechNova, então não o vendemos. Trabalhamos com: "
            + ", ".join(loja()["categorias"].values()) + ". Se quiser, diga para que você precisa e eu indico "
            "algo parecido do que temos.")


# ---------------------------------------------------------------- promoções
def texto_promocao(afirma_promocao: bool, contraproposta: bool = False, produto: dict | None = None) -> str:
    """Resposta fixa a partir de "promocoes" do catálogo (BUG-009): nunca deixa a IA ser vaga.

    contraproposta: o cliente propôs um valor ("aceita R$ 3.000 à vista?"): o preço é o da tabela (BUG-019).
    """
    oficial = loja()["promocoes"]
    if contraproposta:
        preco = f" {o(produto).upper()} {produto['nome']} custa {reais(produto['preco'])}." if produto else ""
        return f"Não é possível negociar o valor: o preço é o da tabela, sem desconto. {oficial}{preco}"
    return f"Não temos essa promoção. {oficial}" if afirma_promocao else oficial


# ---------------------------------------------------------------- trocas e devoluções
_RE_TEMPO = re.compile(r"(?<= )(?:(\d{1,3}) (dias?|semanas?)|(anteontem|ontem|hoje))(?= )")
_RE_RECEBEU = re.compile(r"\b(receb\w*|chegou|chegaram|chegado|entreg\w*|veio|vieram)\b")
_RE_COMPROU = re.compile(r"\b(compr\w*|pedi|pedido|pedimos|adquiri)\b")


def _tempos_por_oracao(texto: str) -> list[tuple[bool, bool, int]]:
    """(fala de recebimento, fala de compra, dias) de cada oração que tem uma medida de tempo."""
    achados = []
    for oracao in re.split(r"[,;.!?]| mas | porem | so que | e ", normalizar(texto)):
        t = " " + " ".join(palavras(oracao)) + " "
        m = _RE_TEMPO.search(t)
        if not m:
            continue
        if m.group(1):
            dias = int(m.group(1)) * (7 if m.group(2).startswith("semana") else 1)
        else:
            dias = {"anteontem": 2, "ontem": 1, "hoje": 0}[m.group(3)]
        achados.append((bool(_RE_RECEBEU.search(t)), bool(_RE_COMPROU.search(t)), dias))
    return achados


def dias_desde_recebimento(texto: str) -> int | None:
    """Dias desde o RECEBIMENTO ("recebi ontem", "faz 2 semanas"); None se não disse.

    O prazo da loja conta do recebimento: "comprei há 20 dias" sozinho não é prazo (BUG-017).
    "recebi ontem, mas comprei há 20 dias" -> 1.
    """
    achados = _tempos_por_oracao(texto)
    for recebeu, _, dias in achados:
        if recebeu:
            return dias
    for _, comprou, dias in achados:
        if not comprou:
            return dias
    return None


def so_data_da_compra(texto: str) -> bool:
    """O cliente só deu a data/tempo da COMPRA, sem dizer quando recebeu."""
    return dias_desde_recebimento(texto) is None and any(c for _, c, _ in _tempos_por_oracao(texto))


def texto_troca(motivo: str, dias: int | None, so_compra: bool = False) -> str:
    """Regra de trocas montada em código a partir de "trocas" do catálogo (BUG-011).

    motivo: "arrependimento" (desistência), "defeito" ou "geral" (o cliente não disse o motivo).
    """
    tr = loja()["trocas"]
    a, d = tr["arrependimento_dias"], tr["defeito_dias"]
    email = loja()["atendimento_humano"]["email"]
    como = f"O pedido é feito pelo e-mail {email}."
    if so_compra:  # só a data da compra: diz a regra, sem declarar prazo vencido (BUG-017)
        como += (" Você falou da data da compra, mas o prazo conta a partir do recebimento do produto: "
                 "conte os dias desde que ele chegou.")
    if motivo == "defeito":
        if dias is not None and dias > d:
            return (f"Produto com defeito pode ser trocado ou reembolsado em até {d} dias após o recebimento; "
                    f"pelo que você contou ({dias} dias), esse prazo já passou. "
                    f"Escreva para {email} que o atendimento avalia o seu caso.")
        dentro = f" Pelo que você contou ({dias} dias), ainda está no prazo." if dias is not None else ""
        return f"Sim: produto com defeito pode ser trocado ou reembolsado em até {d} dias após o recebimento.{dentro} {como}"
    if motivo == "arrependimento":
        if dias is not None and dias > a:
            return (f"A desistência da compra vale por até {a} dias após o recebimento, com reembolso integral; "
                    f"pelo que você contou ({dias} dias), esse prazo já passou. Se o produto tiver defeito, "
                    f"o prazo é de {d} dias, com troca ou reembolso. {como}")
        return (f"Sim: você pode desistir da compra em até {a} dias após o recebimento, com reembolso integral. "
                f"{como}")
    return (f"Você pode desistir da compra em até {a} dias após o recebimento, com reembolso integral. "
            f"Se o produto tiver defeito, o prazo é de {d} dias, com troca ou reembolso. {como}")


# ---------------------------------------------------------------- frete
_SUL_SUDESTE = ("sul", "sudeste", "sp", "rj", "mg", "es", "pr", "sc", "rs", "sao paulo", "rio de janeiro",
                "minas", "espirito santo", "parana", "santa catarina", "rio grande do sul", "curitiba",
                "porto alegre", "florianopolis", "belo horizonte", "campinas", "santos", "vitoria")
_DEMAIS = ("nordeste", "norte", "centro oeste", "centro-oeste", "bahia", "pernambuco", "ceara", "maranhao",
           "paraiba", "piaui", "alagoas", "sergipe", "rio grande do norte", "amazonas", "para", "acre",
           "amapa", "rondonia", "roraima", "tocantins", "goias", "mato grosso", "distrito federal",
           "brasilia", "df", "salvador", "recife", "fortaleza", "manaus", "belem", "natal", "goiania",
           "cuiaba", "campo grande", "teresina", "sao luis", "maceio", "aracaju", "joao pessoa")


def regiao(texto: str) -> str | None:
    """'sul_sudeste', 'demais' ou None (não informada)."""
    t = " " + " ".join(palavras(texto)) + " "
    # "para" é preposição demais para indicar o estado do Pará: só vale com "estado do"/"no".
    achou_demais = any(f" {r} " in t for r in _DEMAIS if r != "para") or re.search(r" (no|estado do) para ", t)
    achou_sul = any(f" {r} " in t for r in _SUL_SUDESTE if r != "es") or re.search(r" (no|estado do|o) es ", t)
    if achou_demais and not achou_sul:
        return "demais"
    if achou_sul and not achou_demais:
        return "sul_sudeste"
    return None


NOME_REGIAO = {"sul_sudeste": "Sul e Sudeste", "demais": "demais regiões (Norte, Nordeste e Centro-Oeste)"}


@dataclass
class Carrinho:
    itens: list[dict] = field(default_factory=list)
    qtds: dict[str, int] = field(default_factory=dict)  # sku -> unidades (padrão 1)

    def qtd(self, p: dict) -> int:
        return self.qtds.get(p["sku"], 1)

    @property
    def total(self) -> float:
        return round(sum(p["preco"] * self.qtd(p) for p in self.itens), 2)

    @property
    def sem_estoque(self) -> list[dict]:
        return [p for p in self.itens if not em_estoque(p)]

    @property
    def acima_do_estoque(self) -> list[dict]:
        """Em estoque, mas com menos unidades do que o cliente pediu."""
        return [p for p in self.itens if em_estoque(p) and p["estoque"] < self.qtd(p)]

    def lista(self) -> str:
        return " + ".join(f"{_nome_com_qtd(p, self.qtd(p))} ({reais(p['preco'])})" for p in self.itens)

    def avisos_de_estoque(self) -> list[str]:
        avisos = [f"Atenção: {o(p)} {p['nome']} está sem estoque no momento." for p in self.sem_estoque]
        for p in self.acima_do_estoque:
            avisos.append(f"Atenção: temos só {p['estoque']} unidades {'da' if o(p) == 'a' else 'do'} {p['nome']} "
                          f"em estoque e você pediu {self.qtd(p)}.")
        return avisos


def frete_gratis(total: float) -> bool:
    return total > loja()["frete"]["gratis_acima_de"]


def valor_frete(reg: str, total: float) -> float:
    if frete_gratis(total):
        return 0.0
    return loja()["frete"]["sul_sudeste" if reg == "sul_sudeste" else "demais_regioes"]


def prazo(reg: str) -> str:
    f = loja()["frete"]
    return f["prazo_sul_sudeste"] if reg == "sul_sudeste" else f["prazo_demais"]


def texto_frete(texto_cliente: str, itens: list[dict] | None = None, qtds: dict[str, int] | None = None) -> str:
    """Resposta de frete calculada em código (com ou sem produtos citados).

    itens: já resolvidos (quando o cliente escolheu o modelo numa 2ª mensagem; BUG-022).
    """
    f = loja()["frete"]
    reg = regiao(texto_cliente)
    if itens is None:
        itens, _ = resolver_itens(texto_cliente)  # item ambíguo é perguntado antes (pergunta_de_modelo)
    limite = reais(f["gratis_acima_de"])
    partes = []
    if itens:
        carrinho = Carrinho(itens, qtds or {})
        multiplo = len(itens) > 1 or carrinho.qtd(itens[0]) > 1  # mostra a conta quando há o que somar
        partes.append(f"{carrinho.lista()} = {reais(carrinho.total)}." if multiplo
                      else f"{itens[0]['nome']}: {reais(carrinho.total)}.")
        if frete_gratis(carrinho.total):
            partes.append(f"Como passa de {limite}, o frete é grátis.")
        else:
            falta = round(f["gratis_acima_de"] - carrinho.total, 2)
            if reg:
                partes.append(f"Como não passa de {limite}, o frete para {NOME_REGIAO[reg]} é "
                              f"{reais(valor_frete(reg, carrinho.total))}.")
            else:
                partes.append(f"Como não passa de {limite}, há frete: {reais(f['sul_sudeste'])} para Sul "
                              f"e Sudeste ou {reais(f['demais_regioes'])} para as demais regiões.")
            partes.append(f"Acrescentando mais de {reais(falta)} em produtos, o frete fica grátis.")
        partes += carrinho.avisos_de_estoque()
    else:
        if reg:
            partes.append(f"Para {NOME_REGIAO[reg]}, o frete é "
                          f"{reais(f['sul_sudeste'] if reg == 'sul_sudeste' else f['demais_regioes'])} "
                          f"em compras de até {limite} e grátis acima disso.")
        else:
            partes.append(f"O frete é grátis em compras acima de {limite}. Até esse valor, custa "
                          f"{reais(f['sul_sudeste'])} para Sul e Sudeste e {reais(f['demais_regioes'])} "
                          f"para as demais regiões.")
    if reg:
        partes.append(f"Prazo de entrega: {prazo(reg)}.")
    else:
        partes.append(f"Prazo: {f['prazo_sul_sudeste']} no Sul e Sudeste e {f['prazo_demais']} nas demais regiões.")
    return " ".join(partes)


def texto_total(itens: list[dict], qtds: dict[str, int] | None = None) -> str:
    """Soma do carrinho sem pergunta de frete."""
    carrinho = Carrinho(itens, qtds or {})
    partes = [f"{carrinho.lista()} = {reais(carrinho.total)}."]
    if frete_gratis(carrinho.total):
        partes.append("Nesse valor o frete é grátis.")
    else:
        partes.append(f"Nesse valor há frete ({reais(loja()['frete']['sul_sudeste'])} para Sul e Sudeste ou "
                      f"{reais(loja()['frete']['demais_regioes'])} para as demais regiões).")
    partes += carrinho.avisos_de_estoque()
    return " ".join(partes)


def texto_estoque(produto: dict) -> str:
    if em_estoque(produto):
        return (f"Sim, {o(produto)} {produto['nome']} está em estoque, por {reais(produto['preco'])}. "
                f"{produto['descricao']}")
    alternativas = [p for p in produtos() if p["categoria"] == produto["categoria"]
                    and em_estoque(p) and p["sku"] != produto["sku"]]
    texto = f"No momento {o(produto)} {produto['nome']} está sem estoque, então não é possível comprá-lo agora."
    if alternativas:
        alt = alternativas[0]
        texto += f" Uma opção disponível é {o(alt)} {alt['nome']}, por {reais(alt['preco'])}: {alt['descricao']}"
    return texto


# ---------------------------------------------------------------- recomendação
_USOS = {
    "academia": ("academia", "treino", "treinar", "malhar", "musculacao", "crossfit"),
    "corrida": ("correr", "corrida", "caminhada"),
    "trabalho": ("trabalho", "trabalhar", "home office", "escritorio", "reuniao", "reunioes", "trabalhar de casa"),
    "estudo": ("estudo", "estudar", "faculdade", "escola", "aula", "aulas", "estudante"),
    "jogos": ("jogo", "jogos", "jogar", "gamer", "game", "games"),
    "viagem": ("viagem", "viajar", "aviao"),
    "videochamada": ("videoconferencia", "videoconferencias", "videochamada", "videochamadas", "video chamada",
                     "chamada de video", "chamadas de video", "por video", "reuniao online", "reunioes online",
                     "aula online", "aulas online", "zoom", "meet", "teams"),
}
# "videochamada" não é uso cadastrado nos produtos: vale webcam e áudio de trabalho/estudo (BUG-018).
_CATEGORIAS_VIDEOCHAMADA = ("camera", "audio")


def usos(texto: str) -> list[str]:
    t = " " + " ".join(palavras(texto)) + " "
    return [uso for uso, termos in _USOS.items() if any(f" {x} " in t for x in termos)]


_RE_ORCAMENTO = re.compile(
    r"(?:ate\s+(?:r\$\s*)?|tenho\s+(?:r\$\s*)?|orcamento\s+(?:de\s+)?(?:r\$\s*)?|gastar\s+(?:ate\s+)?(?:r\$\s*)?)"
    r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?(?:\s*(?:reais|conto|pila))?")
_RE_ORCAMENTO_REAIS = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?\s*(?:reais|conto|pila)")


def orcamento(texto: str) -> float | None:
    t = normalizar(texto)
    m = _RE_ORCAMENTO.search(t) or _RE_ORCAMENTO_REAIS.search(t)
    if not m:
        return None
    valor = float(m.group(1).replace(".", "") + "." + (m.group(2) or "00"))
    return valor if valor > 0 else None


# Categorias que mais servem a cada uso, na ordem em que vale sugerir.
_PREFERENCIA = {
    "trabalho": ["monitor", "camera", "teclado", "mouse", "acessorio", "audio", "notebook"],
    "estudo": ["notebook", "monitor", "audio", "mouse", "teclado", "acessorio", "camera"],
    "academia": ["audio", "vestivel"],
    "corrida": ["audio", "vestivel"],
    "jogos": ["mouse", "audio", "monitor", "teclado"],
    "viagem": ["audio", "acessorio"],
    "videochamada": ["camera", "audio"],
}
_RE_BARATO = re.compile(r"\b(barat\w*|em conta|economic\w*|mais simples)\b")


def recomendar(texto: str, limite: int = 3) -> list[dict]:
    """Candidatos para recomendar (só em estoque), filtrados por categoria citada, uso e orçamento.

    - com orçamento: o mais caro que cabe (o cliente disse quanto quer gastar);
    - "barato": o mais barato primeiro;
    - com uso e sem categoria (ex.: "setup para trabalhar de casa"): um item por categoria,
      na ordem das categorias que mais servem àquele uso;
    - sem nada (ex.: "qual o melhor produto?"): um item por categoria, variado.
    """
    categorias = {p["categoria"] for p in produtos_citados(texto)}
    quer = usos(texto)
    teto = orcamento(texto)
    barato = bool(_RE_BARATO.search(normalizar(texto)))
    lista = [p for p in produtos() if em_estoque(p)]
    if categorias:
        lista = [p for p in lista if p["categoria"] in categorias]
    if "videochamada" in quer:
        lista = [p for p in lista if p["categoria"] in _CATEGORIAS_VIDEOCHAMADA
                 and set(p["usos"]) & {"trabalho", "estudo"}] or lista
    elif quer:
        lista = [p for p in lista if set(quer) & set(p["usos"])] or lista
    if teto is not None:
        lista = [p for p in lista if p["preco"] <= teto]
    if teto is not None:
        lista.sort(key=lambda p: (-len(set(quer) & set(p["usos"])), -p["preco"]))
    else:
        lista.sort(key=lambda p: (-len(set(quer) & set(p["usos"])), p["preco"]))
    if categorias or barato:
        return lista[:limite]
    ordem_cat = list(dict.fromkeys(sum((_PREFERENCIA[u] for u in quer), []) + list(loja()["categorias"])))
    escolhidos = []
    for cat in ordem_cat:
        da_cat = [p for p in lista if p["categoria"] == cat]
        if da_cat:
            escolhidos.append(da_cat[0])
    return escolhidos[:limite]


def texto_recomendacao(texto_cliente: str, candidatos: list[dict]) -> str:
    """Recomendação redigida em código (usada quando a IA falha nas travas)."""
    teto = orcamento(texto_cliente)
    if not candidatos:
        base = f"Não encontrei produto em estoque até {reais(teto)}" if teto else "Não encontrei produto em estoque para esse pedido"
        return base + ". Posso mostrar as categorias da loja: " + ", ".join(loja()["categorias"].values()) + "."
    itens = "; ".join(f"{p['nome']} por {reais(p['preco'])} ({p['descricao']})" for p in candidatos)
    return f"Sugestões em estoque: {itens}. Quer saber mais de algum?"


def texto_lista(modelos: list[dict]) -> str:
    """Todos os modelos pedidos, inclusive os sem estoque (marcados)."""
    itens = "; ".join(f"{p['nome']} por {reais(p['preco'])}{'' if em_estoque(p) else ' (sem estoque)'}"
                      for p in modelos)
    total = "1 modelo" if len(modelos) == 1 else f"{len(modelos)} modelos"
    return f"Temos {total}: {itens}. Quer saber mais de algum?"


def no_catalogo(palavra: str) -> bool:
    """A palavra aparece no nome, nos termos ou na descrição de algum produto ou categoria."""
    texto = " ".join(" ".join([p["nome"], p["descricao"], *p["termos"]]) for p in produtos())
    vocab = {_singular(x) for x in palavras(texto + " " + " ".join(loja()["categorias"].values()))}
    return _singular(palavra) in vocab


def resumo_categorias() -> str:
    linhas = []
    for cat, nome in loja()["categorias"].items():
        itens = [p for p in produtos() if p["categoria"] == cat]
        menor = min(p["preco"] for p in itens)
        linhas.append(f"- {nome}: {len(itens)} modelo(s), a partir de {reais(menor)}")
    return "\n".join(linhas)


def valores_permitidos(contexto: list[dict]) -> set[float]:
    """Valores que a resposta da IA pode citar: preços dos produtos do contexto e do frete."""
    f = loja()["frete"]
    valores = {round(p["preco"], 2) for p in contexto}
    valores |= {f["gratis_acima_de"], f["sul_sudeste"], f["demais_regioes"]}
    return {round(v, 2) for v in valores}

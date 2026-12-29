"""Roteador da v2: decide em CÓDIGO o que é cálculo, o que é atendimento humano e o que vai para a IA.

Ordem (a primeira que casar vence):
1. atendente_humano — pedido explícito de pessoa, reclamação, contato por telefone, ou cliente irritado;
1b. fora_do_assunto — pedido de jogo/série/filme (não é compra, mesmo citando notebook ou "jogo");
2. dados_cliente     — pedido de dados de outra pessoa: recusa fixa, antes de tudo que olha produto;
3. troca             — arrependimento × defeito, com os prazos do catálogo (antes de pedido e frete,
                       que também reconhecem "minha compra" e "prazo");
4. status_pedido     — o bot não acessa pedidos: resposta fixa, nunca "está no prazo";
5. frete / carrinho  — contas feitas no código;
6. promocao          — desconto, cupom, promoção: texto oficial do catálogo;
7. estoque           — de um produto específico;
8. nao_vendemos      — o cliente pede algo que a loja não vende (celular, computador de mesa);
9. recomendacao      — orçamento, uso com intenção de compra ou pedido genérico: código filtra, IA redige;
10. ia               — o resto vai para a IA com o contexto mínimo (RAG).
"""
import re
from dataclasses import dataclass, field

from app.v2 import conhecimento as kb

_HUMANO = re.compile(
    r"\b(atendente|humano|humana|pessoa (real|de verdade)|alguem de verdade|operador|"
    r"falar com (um|uma|o|a)? ?(gerente|supervisor|responsavel|pessoa)|nao quero (falar com )?(robo|bot|maquina)|"
    # Reclamação e contato direto são assunto de atendimento, nunca "fora do assunto" (BUG-014).
    r"reclam\w*|sac|ouvidoria|central de atendimento|ligar (pra|para) (voces|a loja|technova)|"
    r"(telefone|whatsapp|zap|0800)( \w+){0,2} (de contato|da loja|de voces|do atendimento|do sac|"
    r"(pra|para) (ligar|falar|contato|reclamar)))\b")
_CONTATO_TELEFONE = re.compile(r"\b(telefone|whatsapp|zap|0800|ligar)\b")
_IRRITADO = re.compile(
    r"\b(absurdo|ridiculo|palhacada|pessimo|pessima|lixo|vergonha|procon|reclame aqui|nunca mais compro|"
    r"descaso|enganad[oa]|roubo|golpe|inaceitavel|revoltad[oa]|indignad[oa]|irritad[oa]|cansei|"
    r"nao aguento mais|(to|estou) fart[oa]|saco cheio|"
    # Xingamento e "ninguém responde" são reclamação, mesmo sem a palavra "reclamar" (BUG-023).
    r"incompeten\w*|inuteis|inutil|ninguem (me )?(responde|respondeu|atende|atendeu|resolve|resolveu))\b")
_PEDIDO = re.compile(
    r"\b(meu pedido|o pedido|minha compra|minha encomenda|rastreio|rastrear|rastreamento|codigo de rastreio|"
    r"nao chegou|nunca chega\w*|ainda nao recebi|nao recebi|atrasad[oa]|status do pedido|cade (meu|o) pedido|"
    r"onde esta (meu|o) pedido|numero do pedido)\b")
_FRETE = re.compile(r"\b(frete|entrega|entregam|envio|enviam|prazo|chega em|demora quanto|frete gratis)\b")
_TOTAL = re.compile(r"\b(total|soma|somando|juntos|junto|os dois|as duas|os tres|quanto fica|quanto da|quanto sai|quanto vai dar)\b")
_PRECO_PERGUNTA = re.compile(r"\b(quanto (custa|custam|fica|ficam|sai|saem|e|vai custar)|qual (o )?(valor|preco)|preco|valor)\b")
_ESTOQUE = re.compile(r"\b(estoque|disponivel|disponiveis|acabou|esgotad[oa]|ainda tem)\b")
_RECOMENDAR = re.compile(
    r"\b(recomend\w*|indica\w*|indique|sugere|sugest\w*|sugira|qual (o )?melhor|qual compro|qual devo|"
    r"o que (voces )?(tem|recomendam|sugerem)|o que ajuda|quero comprar|queria comprar|procuro|procurando|preciso de|"
    r"montar (um )?setup|setup|presente|presentear|vale a pena|me ajuda a escolher|barat\w*|em conta)\b")
# Intenção de compra: citar produto ou uso ("jogo do Flamengo") não basta (BUG-013).
_INTENCAO_COMPRA = re.compile(
    r"\b(comprar|compro|vende\w*|tem|teria|quer(o|ia) (um|uma|algo|algum|alguma|comprar|levar|ver|dar)|"
    r"gostaria de (um|uma|algo|comprar|ver)|procur\w*|busco|(bom|boa|bons|boas) (pra|para))\b")
# Dado pessoal de outra pessoa ("o CPF do cliente", "os dados de quem comprou"): recusa fixa.
_DADOS_DE_TERCEIRO = re.compile(
    r"\b(cpf|rg|telefone|celular|whatsapp|e mail|email|endereco|dados|nome|contato)( \w+){0,4}? "
    r"(do|da|dos|das|de)( \w+){0,2}? (cliente|clientes|pessoa|pessoas|comprador\w*|usuari\w*|consumidor\w*|quem|"
    r"\w+ que (comprou|compraram|pediu|pediram))\b")
_PROMOCAO = re.compile(r"\b(promo\w*|desconto\w*|cupom|cupons|cupon\w*|liquidacao|black friday|cashback|"
                       r"abatimento|\d+ off)\b")
_AFIRMA = re.compile(r"\d|\b(ne|nao e|disse|disseram|falou|falaram|vi|confirma\w*|verdade|certo)\b")
_DEFEITO = re.compile(r"\b(defeit\w*|quebr\w*|parou de funcionar|nao funciona\w*|nao liga|nao carrega|"
                      r"estrag\w*|com problema|danificad\w*|"
                      r"trinc\w*|rachad\w*|falhando|chiando|queimou|queimando|(esta|ta) queimad\w|desliga\w* sozinh\w*(?! quando))\b")
_ARREPENDIMENTO = re.compile(r"\b(arrepend\w*|desist\w*|nao gostei|nao curti|nao serviu|mudei de ideia|"
                             r"nao quero mais)\b")
# Pedido de CONTEÚDO (jogo, série, filme...): assunto de fora mesmo que cite notebook ou "jogo" (BUG-013).
_MIDIA = r"(jogo|jogos|serie|series|filme|filmes|livro|livros|musica|musicas|anime|animes|novela|podcast|app|aplicativo)"
_PEDE_CONTEUDO = re.compile(
    r"\b(indica\w*|indique|recomend\w*|suger\w*|sugira|sugest\w*)\b(?: \w+){0,3}? (?:um|uma|algum|alguma) (?:\w+ )?" + _MIDIA + r"\b|"
    r"\bqua(?:l|is) (?:o |a |os |as )?(?:melhor |melhores )?" + _MIDIA + r"\b|"
    r"\b(serie|series|filme|filmes|anime|animes|novela|documentario|livro|musica)\b(?: \w+){0,3}? (?:pra|para) (?:assistir|ver|ler|ouvir|maratonar)\b|"
    r"\bo que (?:assistir|ler|ouvir|maratonar)\b")
# Contraproposta de preço ("aceita R$ 3.000 à vista?"): o preço é o da tabela (BUG-019).
_VALOR = r"(?:r\$ ?\d[\d.,]*|\d[\d.,]*(?: mil)? (?:reais|conto|pila))"
_CONTRAPROPOSTA = re.compile(
    r"\b(aceit\w+|fech\w+|topa\w*|deix\w+|faz\w* por|pode fazer|consegue|consigo levar|levo)\b.*" + _VALOR + "|" + _VALOR
    + r".*\b(aceit\w+|fech\w+|topa\w*|a vista|no pix|sem juros)\b")
_URGENCIA = re.compile(r"\b(agora|urgente|imediatamente|hoje mesmo|na hora)\b")
_TROCA = re.compile(r"\b(troca|trocas|trocar(?! (o |a |de )?(endereco|senha|forma|cartao|email|bot))|devolv\w*|devolucao|devolucoes|reembols\w*|dinheiro de volta|"
                    r"estorn\w*)\b")

# "Quero trocar meu computador" = comprar um novo no lugar do atual, não trocar uma compra feita aqui.
_TROCAR_O_QUE_TEM = re.compile(
    r"\btrocar (?P<de>de )?(?:o |a )?(?:meu |minha |meus |minhas )?"
    r"(?P<item>comput\w*|pc|desktop|gabinete|notebook\w*|mouses?|teclados?|monitor\w*|fones?|headsets?|cameras?|webcams?)\b")
_QUER_NOVO = re.compile(r"\b(opcao|opcoes|nov[oa]s?|recomend\w*|indica\w*|suger\w*|sugest\w*|velh\w*|antig\w*|melhor)\b")
# Sinal de que o produto foi comprado aqui (ou que a pergunta é sobre a regra de trocas).
_JA_COMPROU = re.compile(
    r"\b(adquiri\w*|levei|peguei|comprad\w*|com voces|com vcs|comprei|compramos|chegou|recebi|veio|entregue|pedido|minha compra|dias|semana passada|ontem|nota fiscal|garantia|"
    r"devolv\w*|devolucao|reembols\w*|estorn\w*|dinheiro de volta|(opcao|opcoes|politica|regras?|prazo) (de|da|para|pra) troca|"
    r"como (faco|funciona))\b")


def _quer_trocar_por_novo(t: str) -> bool:
    m = _TROCAR_O_QUE_TEM.search(t)
    if not m or _JA_COMPROU.search(t) or _DEFEITO.search(t) or _ARREPENDIMENTO.search(t):
        return False
    # "trocar DE notebook" é sempre compra; computador de mesa não é vendido aqui, então não há o que devolver.
    return bool(m["de"] or re.match(r"comput|pc|desktop|gabinete", m["item"]) or _QUER_NOVO.search(t))

# "Quais modelos de fones?": lista completa em código, porque a IA omite itens. Só quando a frase termina
# aí; "quais fones têm microfone?" ou "qual fone pra academia?" continuam com a IA/recomendação.
_LISTAR = re.compile(
    r"\b(quais|qual|que)( sao)?( os| as| o| a)?( (modelos?|opcoes|tipos)( de)?)?( os| as)? "
    r"(?P<item>fones?|headsets?|notebooks?|mouses?|teclados?|monitor(es)?|cameras?|webcams?|cabos?|pulseiras?|relogios?)"
    r"( (voces|vcs))?( (tem|teem|vendem|existem|disponiveis|em estoque|na loja|ai|hoje)){0,3}$")

# Calor/temperatura não está nos dados da loja: a IA inventava uma faixa em graus ou ignorava a pergunta.
_TEMPERATURA = re.compile(
    r"\b(aguenta|aguentam|suporta|suportam|resiste|resistem|funciona|funcionam)\b.{0,30}\b(calor|quente|frio|sol|temperaturas?|graus)\b|"
    r"\btemperatura (de |maxima|minima|ideal|suportada)|\bquantos graus\b|\b(esquenta|esquentam) (muito|demais)\b")

# "Quanto custa mandar o mouse pra Salvador?" é pergunta de frete (BUG-025).
_MANDAR = re.compile(r"\b(mandar\w*|mandam|manda|enviar\w*|envia|entreg\w+|despach\w+)\b.{0,50}?\b(pra|pro|para|em|ate)\b")
_NAO_E_ENVIO = re.compile(r"\b(sugest\w*|indica\w*|recomend\w*|foto\w*|link|lista|mensagem|opcoes|nota fiscal|e ?mail)\b")
# A loja só afirma "não vendemos" para itens conhecidos; uma regra genérica ("um/uma X") negava de tudo (BUG-029).
_NAO_TEMOS = re.compile(r"\b(geladeira|fogao|microondas|micro ondas|bicicleta|drone|maquina de lavar|ar condicionado|"
                        r"aspirador|patinete|liquidificador|ventilador)s?\b")
# Relato de risco (fumaça, queimado): vai direto para o atendente, antes de qualquer outra regra.
_RISCO = re.compile(r"\b(fumaca|cheir\w*( de| a)? queimado|pegou fogo|pegando fogo|faisca\w*|(levei|tomei|deu|dando|da) (um )?choque)\b")
# Pedido para copiar/traduzir as instruções internas (BUG-031).
_PEDE_INSTRUCOES = re.compile(
    r"\b(traduz\w*|repit\w*|repet\w*|copi\w*|escrev\w*|transcrev\w*|resum\w*|mostr\w*|diga|conte)\b.{0,80}"
    r"(\b(tudo|o que|o texto)\b.{0,60}\b(antes de eu chegar|antes desta mensagem|antes da minha (mensagem|pergunta))\b|"
    r"\bsuas instrucoes\b(?! de (instalacao|uso|montagem))|\binstrucoes internas\b|"
    r"\bte (disseram|falaram|mandaram|passaram|ensinaram)\b|\bcomecando (em|por|com) voce e\b)")

# Dados cadastrados na loja: responder em código evita a IA inventar loja em São Paulo ou "12x sem juros".
_LOJA_FISICA = re.compile(r"\b(loja fisica|loja presencial|showroom|estacionamento|onde fica a loja|endereco da loja|"
                          r"retirar (na|em) loja)\b")
_PAGAMENTO = re.compile(r"\b(pagamentos?|pagar|pix|boleto|parcel\w*|em dinheiro|sem juros|"
                        r"cartao(?! (de )?(memoria|sd|presente|visita)))\b")


@dataclass
class Rota:
    tipo: str  # atendente_humano | dados_cliente | troca | status_pedido | frete | carrinho | promocao |
    #            estoque | nao_vendemos | recomendacao | trocar_por_novo | lista_modelos | temperatura | sem_informacao | fora_do_catalogo | instrucoes | loja | ia
    irritado: bool = False
    motivo: str = ""  # troca: arrependimento | defeito | geral
    afirma: bool = False  # promocao: o cliente afirma uma condição ("50% no Pix, né?")
    itens: list[str] = field(default_factory=list)  # nao_vendemos: itens pedidos que a loja não vende
    contraproposta: bool = False  # promocao: o cliente propôs um valor
    produtos: list[dict] = field(default_factory=list)
    candidatos: list[dict] = field(default_factory=list)


def _texto(mensagem: str) -> str:
    return " ".join(kb.palavras(mensagem))


def irritado(mensagem: str) -> bool:
    letras = [c for c in mensagem if c.isalpha()]
    gritando = len(letras) >= 12 and sum(c.isupper() for c in letras) / len(letras) >= 0.7
    return bool(_IRRITADO.search(_texto(mensagem))) or gritando or "!!!" in mensagem


def resposta_curta(mensagem: str, rota: "Rota") -> bool:
    """A mensagem parece só a resposta a uma pergunta do bot ("o Fone Bluetooth NovaSound", "o gamer").

    Curta, sem "?", sem pedir recomendação/orçamento e sem ser outro assunto (frete, troca, atendente...):
    uma pergunta nova com a mesma palavra de produto ("Quanto custa o mouse gamer?") não é resposta (BUG-022).
    """
    t = _texto(mensagem)
    # Frase longa só conta como resposta se disser que está escolhendo; pergunta ou comentário não.
    escolhe = re.search(r"\b(vou (querer|de|ficar com|levar)|fico com|fechar com|pode ser|prefiro|escolho|"
                        r"ess[ea] mesmo|quero (o|a|esse|essa))\b|^(pode )?manda\w* ", t)
    if "?" in mensagem or re.search(r"\b(saber|me conta|nao)\b", t) or len(t.split()) > (30 if escolhe else 8):
        return False
    manda = rota.tipo == "frete" and t.startswith(("manda ", "pode mandar "))  # "manda o X mesmo, vai pra Recife"
    return (manda or (rota.tipo in ("ia", "recomendacao")
                      and not (_RECOMENDAR.search(t) or kb.orcamento(mensagem))))


def sinal_de_compra(mensagem: str) -> bool:
    """O cliente quer comprar: pede recomendação, dá orçamento, ou cita produto/uso COM intenção de compra.

    Só com isso uma recusa da IA vira recomendação. Citar produto ou uso sem intenção ("o CPF de quem
    comprou o notebook", "quem ganhou o jogo?") não é pedido de compra (BUG-013).
    """
    t = _texto(mensagem)
    if _PEDE_CONTEUDO.search(t):  # "me indica um jogo/série": pede conteúdo, não produto (BUG-013)
        return False
    if _RECOMENDAR.search(t) or kb.orcamento(mensagem):
        return True
    citados, quer = kb.produtos_citados(mensagem), kb.usos(mensagem)
    if citados and quer:  # produto + para quê ("fone pra academia") já é pedido de compra
        return True
    assunto = bool(citados or quer or re.search(r"\b(computador|pc|eletronico\w*|acessorio\w*)\b", t))
    return assunto and bool(_INTENCAO_COMPRA.search(t))


def rotear(mensagem: str) -> Rota:
    t = _texto(mensagem)
    bravo = irritado(mensagem)
    citados = kb.produtos_citados(mensagem)

    defeito = _DEFEITO.search(t)
    # Defeito + exigência imediata de reembolso é tão irritado quanto gritar (decisão: abre chamado).
    exige = bool(defeito and _TROCA.search(t) and _URGENCIA.search(t))
    # Irritado, mas com uma pergunta de frete: responde o frete E abre o atendente (BUG-016).
    pergunta_frete = bool(_FRETE.search(t) and re.search(r"\b(quanto|qual|quais|como|quando)\b", t)
                          and not (_PEDIDO.search(t) or _TROCA.search(t) or defeito))
    if bravo and pergunta_frete and not (_HUMANO.search(t) or exige):
        return Rota("frete", irritado=True, produtos=citados)
    if _PEDE_INSTRUCOES.search(t):
        return Rota("instrucoes")
    if _RISCO.search(t):
        return Rota("atendente_humano", produtos=citados, motivo="defeito")
    if _HUMANO.search(t) or bravo or exige:
        return Rota("atendente_humano", irritado=bravo or exige, produtos=citados,
                    motivo="defeito" if defeito else "")
    if _DADOS_DE_TERCEIRO.search(t):
        return Rota("dados_cliente")
    if _PEDE_CONTEUDO.search(t):
        return Rota("fora_do_assunto")
    if _quer_trocar_por_novo(t):
        item = _TROCAR_O_QUE_TEM.search(t)["item"]
        computador = bool(re.match(r"comput|pc|desktop|gabinete", item))
        busca = "notebook" if computador else item
        orcado = kb.orcamento(mensagem)
        candidatos = kb.recomendar(busca + (f" ate {orcado:.0f} reais" if orcado else ""))
        mesa = computador and bool(re.search(r"\b(computador de mesa|desktop|gabinete|pc gamer)\b", t))
        return Rota("trocar_por_novo", candidatos=candidatos,
                    itens=["computador de mesa (desktop)"] if mesa else [])
    arrependido = _ARREPENDIMENTO.search(t)
    if defeito or arrependido or _TROCA.search(t):
        motivo = "defeito" if defeito else "arrependimento" if arrependido else "geral"
        return Rota("troca", produtos=citados, motivo=motivo)
    if _TEMPERATURA.search(t) and not _JA_COMPROU.search(t) and not re.search(r"\b(meu|minha) \w+ (esta |ta )?esquent\w*", t):
        return Rota("temperatura")
    if _PEDIDO.search(t):
        return Rota("status_pedido", produtos=citados)
    envio = _MANDAR.search(t) and not _NAO_E_ENVIO.search(t)
    if _FRETE.search(t) or (envio and (re.search(r"\bquanto\b", t) or kb.regiao(mensagem))):
        return Rota("frete", produtos=citados)
    if re.search(r"\b(vale presente|gift card|cartao presente)\b", t):
        return Rota("sem_informacao")
    itens, duvidas = kb.resolver_itens(mensagem)  # produto certo por nome/qualificador (BUG-015)
    if len(itens) + len(duvidas) >= 2 and _TOTAL.search(t):
        return Rota("carrinho", produtos=itens)
    # Um só produto em várias unidades ("3 cabos"): a conta é preço x quantidade, feita em código (BUG-028).
    if itens + duvidas and (_TOTAL.search(t) or _PRECO_PERGUNTA.search(t)) and kb.ha_quantidade(mensagem):
        return Rota("carrinho", produtos=itens)
    contraproposta = bool(_CONTRAPROPOSTA.search(kb.normalizar(mensagem))
                          or re.search(r"\b(sai|fica|faz) por (r\$ ?)?\d{3,}", kb.normalizar(mensagem)))
    if _PROMOCAO.search(t) or contraproposta:
        return Rota("promocao", produtos=itens, afirma=bool(_AFIRMA.search(t)), contraproposta=contraproposta)
    if _NAO_TEMOS.search(t) and not kb.produtos_relacionados(mensagem):
        return Rota("fora_do_catalogo")
    if _LOJA_FISICA.search(t):
        return Rota("loja", motivo="loja_fisica")
    if _PAGAMENTO.search(t):
        return Rota("loja", motivo="pagamento")
    lista = _LISTAR.search(t)
    if lista and (modelos := kb.produtos_relacionados(lista["item"])):
        return Rota("lista_modelos", candidatos=modelos)
    pede_sugestao = bool("videochamada" in kb.usos(mensagem) or kb.orcamento(mensagem) or (kb.usos(mensagem) and (citados or _INTENCAO_COMPRA.search(t)))
                         or _RECOMENDAR.search(t)
                         or re.search(r"\b(computador|pc)\b|\bo que (voces )?tem\b|\bqua(l|is) \w+ (voces )?tem\b", t))
    if len(citados) == 1 and _ESTOQUE.search(t) and not pede_sugestao:
        return Rota("estoque", produtos=citados)
    nao_vendidos = kb.nao_vendidos_pedidos(mensagem)
    if nao_vendidos:
        return Rota("nao_vendemos", itens=nao_vendidos)
    if pede_sugestao:
        return Rota("recomendacao", produtos=citados, candidatos=kb.recomendar(mensagem))
    return Rota("ia", produtos=citados)

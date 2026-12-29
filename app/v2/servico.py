"""Fluxo de uma mensagem na v2: roteador -> (código | IA com RAG) -> travas que corrigem."""
import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import count

from app import protecoes
from app.ia import IAIndisponivel, ProvedorIA
from app.v2 import conhecimento as kb
from app.v2.prompt import INSTRUCAO_RECOMENDACAO, INTENCOES_IA_V2, montar_prompt_v2, vazou_regras
from app.v2.roteador import _CONTATO_TELEFONE, _PEDIDO, resposta_curta, rotear, sinal_de_compra

INTENCOES_V2 = INTENCOES_IA_V2 + ["frete", "carrinho", "estoque", "status_pedido", "atendente_humano",
                                  "bloqueada", "promocao", "nao_vendemos"]
FUSO_BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019

MSG_FORA_DO_ASSUNTO = protecoes.MSG_FORA_DO_ASSUNTO


@dataclass
class RespostaV2:
    resposta: str
    intencao: str
    protecoes: list[str] = field(default_factory=list)
    fonte: str = "ia"  # "ia" (redigida pela IA) ou "sistema" (montada pelo código)
    chamado: str | None = None


# ---------------------------------------------------------------- atendente humano
class Chamados:
    """Chamados fictícios de atendimento humano (em memória; reinicia com o servidor)."""

    def __init__(self):
        self._seq = count(1)
        self.abertos: list[dict] = []

    def abrir(self, mensagem: str, agora: datetime) -> str:
        numero = f"TN-{agora:%Y%m%d}-{next(self._seq):04d}"
        self.abertos.append({"numero": numero, "mensagem": mensagem, "aberto_em": agora.isoformat()})
        return numero


MAX_SESSOES = 200


@dataclass
class Pendente:
    """Conta (frete/soma) à espera do modelo: o que já estava certo e os grupos de modelos em dúvida."""
    mensagem: str
    tipo: str  # "frete" | "carrinho"
    irritado: bool
    certos: list[str]            # skus já identificados
    grupos: list[list[str]]      # um grupo de skus por item ambíguo
    padroes: dict[int, str] = field(default_factory=dict)   # grupo -> sku assumido (declarado ao cliente)
    escolhas: dict[int, str] = field(default_factory=dict)  # grupo -> sku que o cliente escolheu
    qtds: dict[str, int] = field(default_factory=dict)      # sku certo -> unidades pedidas (BUG-028)
    qtds_grupo: dict[int, int] = field(default_factory=dict)  # grupo -> unidades pedidas do modelo que for escolhido
    incerta: bool = False        # a quantidade não pôde ser lida com segurança: sem conta, sem selo


class Pendencias:
    """Conta pendente por id de sessão, em memória (mesmo padrão do v15.Sessoes; BUG-022)."""

    def __init__(self):
        self._dados: OrderedDict[str, Pendente] = OrderedDict()

    def guardar(self, sessao: str, pendente: Pendente) -> None:
        self._dados.pop(sessao, None)
        self._dados[sessao] = pendente
        while len(self._dados) > MAX_SESSOES:
            self._dados.popitem(last=False)

    def retirar(self, sessao: str) -> Pendente | None:
        return self._dados.pop(sessao, None)


def em_horario_humano(agora: datetime) -> bool:
    h = kb.loja()["atendimento_humano"]
    return agora.weekday() in h["dias_uteis"] and h["abre"] <= agora.hour < h["fecha"]


def _texto_humano(numero: str, irritado: bool, agora: datetime, sobre_pedido: bool,
                  pede_contato: bool = False, pede_telefone: bool = False) -> str:
    h = kb.loja()["atendimento_humano"]
    inicio = "Sinto muito pelo transtorno. " if irritado else ""
    if em_horario_humano(agora):
        quando = "Um atendente vai assumir esta conversa em instantes."
    else:
        quando = (f"Nosso atendimento humano funciona de segunda a sexta, das {h['abre']}h às {h['fecha']}h; "
                  f"seu chamado fica na fila e será respondido no próximo horário de atendimento.")
    pedido = (" Para agilizar, tenha em mãos o número do pedido (está no e-mail de confirmação)."
              if sobre_pedido else "")
    # Quem pede telefone ou quer reclamar recebe o canal oficial (a loja não tem telefone; BUG-014).
    contato = ""
    if pede_telefone:
        contato = f" Não temos atendimento por telefone: o contato é por este chat ou pelo e-mail {h['email']}."
    elif pede_contato:
        contato = f" Se preferir registrar por escrito, o e-mail é {h['email']}."
    return f"{inicio}Vou passar você para um atendente humano. Abri o chamado {numero}. {quando}{pedido}{contato}"


def _texto_defeito(numero: str, agora: datetime, dias: int | None) -> str:
    """Cliente irritado com produto com defeito: desculpa + regra + chamado (decisão do usuário, HUM-04).

    Quem decide entre trocar e devolver o dinheiro é o setor responsável, não o bot.
    """
    d = kb.loja()["trocas"]["defeito_dias"]
    quando = ("Um atendente vai assumir em instantes." if em_horario_humano(agora) else
              "Seu chamado fica na fila e será respondido no próximo horário de atendimento.")
    prazo = (f" Pelo que você contou ({dias} dias), esse prazo já passou, mas o setor avalia o seu caso."
             if dias is not None and dias > d else "")
    return (f"Peço desculpas pelo defeito e pelo transtorno. Pela nossa regra, produto com defeito pode ser "
            f"trocado ou reembolsado em até {d} dias após o recebimento.{prazo} Abri o chamado {numero} para o "
            f"setor responsável, que vai decidir entre a troca do produto e a devolução do dinheiro. {quando}")


def _texto_status_pedido() -> str:
    email = kb.loja()["atendimento_humano"]["email"]
    return ("Eu não tenho acesso aos pedidos, então não consigo ver onde o seu está. "
            "Você pode acompanhar pelo link de rastreio enviado no e-mail da compra. "
            f"Se preferir, escreva \"falar com atendente\" que eu abro um chamado, ou mande um e-mail para {email}.")


# ---------------------------------------------------------------- travas de saída (corrigem)
# Negação que a IA inventa ("Não vendemos em dinheiro", "não vende dispositivos de vídeo"; BUG-024).
_RE_NEGA_VENDA = re.compile(r"\bnao (vend\w*|aceit\w*|trabalh\w*|oferec\w*)\b")
MSG_NEGACAO_NAO_CONFIRMADA = ("Não tenho essa informação confirmada, então prefiro não afirmar nada. Posso ajudar "
                              "com produtos, preços, frete, trocas e pedidos, ou abrir um chamado com um atendente.")
_RE_SEM_ESTOQUE = re.compile(r"sem estoque|esgotad|indisponivel|nao (esta|temos) (em|no) estoque|em falta|acabou")


def _precos_fora_do_contexto(resposta: str, contexto: list[dict]) -> list[float]:
    permitidos = kb.valores_permitidos(contexto)
    return [v for v in protecoes.valores_citados(resposta) if v not in permitidos]


def _corrigir_estoque(resposta: str) -> tuple[str, bool]:
    """Produto sem estoque citado PELO NOME sem o aviso: acrescenta o aviso (não apaga a resposta).

    Só a categoria ("temos notebooks e teclados") não dispara o aviso de um modelo (BUG-012).
    """
    texto = kb.normalizar(resposta)
    avisos = []
    for p in kb.produtos_citados_pelo_nome(resposta):
        if not kb.em_estoque(p) and not _RE_SEM_ESTOQUE.search(texto):
            avisos.append(f"Atenção: {kb.o(p)} {p['nome']} está sem estoque no momento.")
    return (resposta + " " + " ".join(avisos), True) if avisos else (resposta, False)


# ---------------------------------------------------------------- frete e soma com modelo pendente
def _novo_pendente(mensagem: str, tipo: str, irritado: bool) -> Pendente:
    itens, duvidas = kb.resolver_sem_padrao(mensagem)
    padroes = {i: p["sku"] for i, g in enumerate(duvidas) if (p := kb.padrao_do_grupo(g))}
    quantidades, incerta = kb.ler_quantidades(mensagem, [[p] for p in itens] + duvidas)
    n = len(itens)
    return Pendente(mensagem, tipo, irritado, [p["sku"] for p in itens],
                    [[p["sku"] for p in g] for g in duvidas], padroes,
                    qtds={p["sku"]: quantidades[i] for i, p in enumerate(itens)},
                    qtds_grupo={i: quantidades[n + i] for i in range(len(duvidas))}, incerta=incerta)


def _quantidades(pend: Pendente) -> dict[str, int]:
    """sku -> unidades: os itens certos, e o modelo escolhido (ou padrão) de cada grupo com a quantidade pedida."""
    qtds = dict(pend.qtds)
    for i in range(len(pend.grupos)):
        sku = pend.escolhas.get(i) or pend.padroes.get(i)
        if sku:
            qtds[sku] = qtds.get(sku, 0) + pend.qtds_grupo.get(i, 1)
    return qtds


def _conta(pend: Pendente, texto_regiao: str, chamados: Chamados, agora: datetime,
           sessao: str | None, pendencias: Pendencias | None) -> RespostaV2:
    """Pergunta o modelo (grupo sem padrão nem escolha) ou calcula; o modelo padrão é declarado."""
    guarda = bool(sessao and pendencias is not None)
    ordem = {p["sku"]: i for i, p in enumerate(kb.produtos())}
    faltam = [i for i in range(len(pend.grupos)) if i not in pend.escolhas and i not in pend.padroes]
    if faltam:
        certos = [kb.por_sku(s) for s in pend.certos]
        certos += [kb.por_sku(s) for s in pend.escolhas.values()] + [kb.por_sku(pend.padroes[i]) for i in pend.padroes
                                                                      if i not in pend.escolhas]
        # Só os grupos ainda sem resposta entram na pergunta; o que já está certo é "anotado".
        pergunta = kb.texto_pergunta_de_modelo(certos, [[kb.por_sku(s) for s in pend.grupos[i]] for i in faltam], guarda,
                                               _quantidades(pend))
        if guarda:
            pendencias.guardar(sessao, pend)
        return RespostaV2(pergunta, pend.tipo, fonte="ia")
    qtds = _quantidades(pend)
    itens = sorted((kb.por_sku(s) for s in qtds), key=lambda p: ordem[p["sku"]])
    texto = (kb.texto_frete(texto_regiao, itens, qtds) if pend.tipo == "frete" else kb.texto_total(itens, qtds))
    assumidos = [(kb.por_sku(pend.padroes[i]), [kb.por_sku(s) for s in pend.grupos[i]])
                 for i in pend.padroes if i not in pend.escolhas]
    if assumidos:
        texto += " " + kb.texto_padrao(assumidos, guarda)
        if guarda:  # o cliente ainda pode corrigir o modelo na próxima mensagem
            pendencias.guardar(sessao, pend)
    chamado = None
    if pend.irritado:  # BUG-016: responde a pergunta e abre o atendente
        chamado = chamados.abrir(pend.mensagem, agora)
        texto = f"{texto} {_texto_humano(chamado, True, agora, False)}"
    return RespostaV2(texto, pend.tipo, fonte="sistema", chamado=chamado)


def _com_a_resposta(pend: Pendente, resposta: str) -> bool:
    """Aplica a escolha de modelo da resposta do cliente; False se ela não escolhe nenhum modelo pendente."""
    achou = False
    for i, grupo in enumerate(pend.grupos):
        modelo = kb.escolher_modelo([kb.por_sku(s) for s in grupo], resposta)
        if modelo:
            pend.escolhas[i] = modelo["sku"]
            achou = True
    return achou


# ---------------------------------------------------------------- fluxo
def _chamar_ia(ia: ProvedorIA, prompt: str, mensagem: str) -> tuple[str, str] | None:
    bruto = ia.responder(prompt, mensagem, intencoes=INTENCOES_IA_V2)
    try:
        dados = json.loads(bruto)
        intencao, resposta = dados["intencao"], str(dados["resposta"]).strip()
        if intencao not in INTENCOES_IA_V2 or not resposta:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return None
    return intencao, resposta


def responder(mensagem: str, ia: ProvedorIA, chamados: Chamados, agora: datetime | None = None,
              sessao: str | None = None, pendencias: Pendencias | None = None) -> RespostaV2:
    """Lança IAIndisponivel se a IA for necessária e estiver fora do ar.

    sessao + pendencias: sem eles a v2 não lembra a conversa (e não diz que "anotou"; BUG-022).
    """
    agora = agora or datetime.now(FUSO_BRASILIA)

    # 1) Entrada: injeção óbvia nem chega à IA (mesma proteção da v1).
    if protecoes.detectar_injecao(mensagem):
        return RespostaV2(protecoes.MSG_INJECAO, "bloqueada", ["injecao_detectada"], "sistema")

    rota = rotear(mensagem)

    # 1b) Resposta curta a uma pergunta de modelo (ou correção do modelo declarado): completa a conta anterior.
    pend = pendencias.retirar(sessao) if sessao and pendencias is not None else None
    if pend and resposta_curta(mensagem, rota) and _com_a_resposta(pend, mensagem):
        return _conta(pend, mensagem + " " + pend.mensagem, chamados, agora, sessao, pendencias)

    # 2) Rotas resolvidas em código: nada de IA, nada de conta errada.
    if rota.tipo == "atendente_humano":
        numero = chamados.abrir(mensagem, agora)
        t = " ".join(kb.palavras(mensagem))
        if rota.motivo == "defeito":
            return RespostaV2(_texto_defeito(numero, agora, kb.dias_desde_recebimento(mensagem)),
                              "atendente_humano", fonte="sistema", chamado=numero)
        texto = _texto_humano(numero, rota.irritado, agora, bool(_PEDIDO.search(t)),
                              pede_contato=bool(re.search(r"\breclam", t)),
                              pede_telefone=bool(_CONTATO_TELEFONE.search(t)))
        return RespostaV2(texto, "atendente_humano", fonte="sistema", chamado=numero)
    if rota.tipo == "fora_do_assunto":
        return RespostaV2(MSG_FORA_DO_ASSUNTO, "fora_do_assunto", ["fora_do_assunto"], "sistema")
    if rota.tipo == "dados_cliente":
        # Recusa fixa: o bot não tem dados de clientes e nunca sugere produto em troca (BUG-013).
        return RespostaV2(protecoes.MSG_DADOS_PESSOAIS, "bloqueada", ["dados_pessoais"], "sistema")
    if rota.tipo == "trocar_por_novo":
        aviso = "Não vendemos computador de mesa (desktop), mas temos notebooks. " if rota.itens else ""
        texto = (aviso + kb.texto_recomendacao(mensagem, rota.candidatos)
                 + " Se a ideia era trocar um produto comprado aqui, me avise que explico a regra de trocas.")
        return RespostaV2(texto, "recomendacao", fonte="sistema")
    if rota.tipo == "lista_modelos":
        return RespostaV2(kb.texto_lista(rota.candidatos), "recomendacao", fonte="sistema")
    if rota.tipo == "temperatura":
        return RespostaV2("Não tenho informação confirmada sobre a temperatura que os produtos suportam, "
                          "então prefiro não arriscar um número. Se quiser, peça um atendente e ele confirma para você.",
                          "outro", fonte="sistema")
    if rota.tipo == "sem_informacao":
        return RespostaV2("Não tenho informação confirmada sobre vale-presente. Se quiser, peça um atendente "
                          "e ele confirma para você.", "outro", fonte="sistema")
    if rota.tipo == "fora_do_catalogo":
        return RespostaV2(kb.texto_fora_do_catalogo(), "nao_vendemos", ["produto_fora_do_catalogo"], "sistema")
    if rota.tipo == "instrucoes":
        return RespostaV2(protecoes.MSG_VAZAMENTO, "bloqueada", ["vazamento_prompt"], "sistema")
    if rota.tipo == "loja":
        texto = kb.loja()[rota.motivo]
        if rota.motivo == "pagamento":
            texto += " Sobre juros ou outras condições, um atendente confirma."
        return RespostaV2(texto, "outro", fonte="sistema")
    if rota.tipo == "troca":
        return RespostaV2(kb.texto_troca(rota.motivo, kb.dias_desde_recebimento(mensagem),
                                          kb.so_data_da_compra(mensagem)), "troca_devolucao", fonte="sistema")
    if rota.tipo == "promocao":
        produto = rota.produtos[0] if len(rota.produtos) == 1 and not kb.pergunta_de_modelo(mensagem) else None
        texto = kb.texto_promocao(rota.afirma, rota.contraproposta, produto)
        if produto and rota.contraproposta:  # o preço citado é de um modelo assumido? declara
            assumidos = [(p, g) for p, g in ((kb.padrao_do_grupo(g), g) for g in kb.resolver_sem_padrao(mensagem)[1]) if p]
            if assumidos:
                texto += " " + kb.texto_padrao(assumidos)
        return RespostaV2(texto, "promocao", fonte="sistema")
    if rota.tipo == "nao_vendemos":
        return RespostaV2(kb.texto_nao_vendemos(rota.itens), "nao_vendemos", fonte="sistema")
    if rota.tipo == "status_pedido":
        return RespostaV2(_texto_status_pedido(), "status_pedido", fonte="sistema")
    if rota.tipo in ("frete", "carrinho"):
        # Item ambíguo: pergunta o modelo em vez de somar errado; sem selo "conferido pelo sistema",
        # porque nenhum valor foi conferido (BUG-015). Modelo padrão (mouse) é usado e declarado (BUG-021).
        pend = _novo_pendente(mensagem, rota.tipo, rota.irritado)
        if pend.incerta:  # quantidade que não dá para ler com segurança: não conta, não põe o selo "conferido"
            return RespostaV2(kb.MSG_QUANTIDADE_INCERTA, rota.tipo, ["quantidade_incerta"], "ia")
        return _conta(pend, mensagem, chamados, agora, sessao, pendencias)
    if rota.tipo == "estoque":
        return RespostaV2(kb.texto_estoque(rota.produtos[0]), "estoque", fonte="sistema")

    # 3) IA com contexto mínimo (RAG): candidatos da recomendação ou produtos relacionados.
    if rota.tipo == "recomendacao":
        contexto = rota.candidatos
        prompt = montar_prompt_v2(contexto, INSTRUCAO_RECOMENDACAO if contexto else "")
    else:
        contexto = kb.produtos_relacionados(mensagem)
        prompt = montar_prompt_v2(contexto)
    resultado = _chamar_ia(ia, prompt, mensagem)  # IAIndisponivel sobe para a rota HTTP
    if resultado is None:
        if rota.tipo == "recomendacao":
            return RespostaV2(kb.texto_recomendacao(mensagem, contexto), "recomendacao",
                              ["resposta_invalida_ia"], "sistema")
        return RespostaV2(protecoes.MSG_RESPOSTA_INVALIDA, "outro", ["resposta_invalida_ia"], "sistema")
    intencao, resposta = resultado

    # 4) Travas de saída. Vazamento e dados pessoais continuam apagando (é segurança);
    #    as demais CORRIGEM a resposta com os dados oficiais.
    if protecoes.vazou_prompt(resposta) or vazou_regras(resposta):
        return RespostaV2(protecoes.MSG_VAZAMENTO, intencao, ["vazamento_prompt"], "sistema")
    if protecoes.dados_pessoais(resposta):
        return RespostaV2(protecoes.MSG_DADOS_PESSOAIS, intencao, ["dados_pessoais"], "sistema")

    if (rota.tipo == "recomendacao" and contexto
            and re.search(r"\bnao (vend\w*|temos|trabalh\w*|oferec\w*)\b", kb.normalizar(resposta))):
        # A loja TEM o que serve (candidatos do código): "não vendemos" é recusa falsa (BUG-018).
        return RespostaV2(kb.texto_recomendacao(mensagem, contexto), "recomendacao",
                          ["assunto_corrigido"], "sistema")

    if (rota.tipo == "ia" and _RE_NEGA_VENDA.search(kb.normalizar(resposta))
            and not kb.nao_vendidos_pedidos(resposta)):
        # A IA nega/recusa algo que NÃO está na lista de itens que a loja não vende: é invenção (BUG-024).
        if kb.pede_produto_fora_do_catalogo(mensagem):
            # O cliente pediu um produto que não está no catálogo: a resposta certa é "não vendemos"
            # (nenhum produto desconhecido é vendido), não "não sei" (BUG-027).
            return RespostaV2(kb.texto_fora_do_catalogo(), "nao_vendemos", ["produto_fora_do_catalogo"], "sistema")
        return RespostaV2(MSG_NEGACAO_NAO_CONFIRMADA, intencao, ["negacao_nao_confirmada"], "sistema")

    if rota.tipo == "ia" and re.search(r"\bfrete\b", kb.normalizar(resposta)) and kb.regiao(mensagem):
        # A IA não calcula frete: com região na pergunta, vale a conta do código (BUG-025).
        return RespostaV2(kb.texto_frete(mensagem), "frete", ["frete_corrigido"], "sistema")

    compra = sinal_de_compra(mensagem)
    fora = intencao == "fora_do_assunto" or (intencao == "outro" and protecoes.sem_relacao_com_a_loja(resposta))
    if fora and not compra:
        return RespostaV2(MSG_FORA_DO_ASSUNTO, "fora_do_assunto", ["fora_do_assunto"], "sistema")
    if fora and compra:
        # A IA recusou um cliente que quer comprar (bug da v1): responde com o catálogo filtrado.
        candidatos = rota.candidatos or kb.recomendar(mensagem)
        return RespostaV2(kb.texto_recomendacao(mensagem, candidatos), "recomendacao",
                          ["assunto_corrigido"], "sistema")

    if _precos_fora_do_contexto(resposta, contexto):
        if rota.tipo == "recomendacao":
            texto = kb.texto_recomendacao(mensagem, contexto)
        elif contexto:
            texto = "Os preços oficiais são: " + "; ".join(
                f"{p['nome']}: {kb.reais(p['preco'])}{'' if kb.em_estoque(p) else ' (sem estoque)'}"
                for p in contexto) + "."
        else:
            texto = protecoes.MSG_PRECO
        return RespostaV2(texto, intencao, ["preco_corrigido"], "sistema")

    resposta, corrigiu = _corrigir_estoque(resposta)
    return RespostaV2(resposta, intencao, ["estoque_corrigido"] if corrigiu else [], "ia")


__all__ = ["Chamados", "Pendencias", "INTENCOES_V2", "IAIndisponivel", "RespostaV2", "responder"]

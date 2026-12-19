"""Bot aprimorado (v2).

Diferenças em relação à v1 (app/main.py, rota /chat, congelada):
- catálogo maior com categorias e usos (data/loja-v2.json);
- fatos calculados em CÓDIGO, não pela IA: frete, soma do carrinho, estoque;
- recomendação por orçamento e uso: o código filtra o catálogo e a IA só redige (RAG);
- passar para atendente humano (chamado fictício) quando o cliente pede ou está irritado;
- prompt menor, só com o que interessa à pergunta, e com exemplos (few-shot);
- travas de saída que corrigem a resposta em vez de apagá-la.
"""

# Servidor do jogo Vinte e Um (blackjack) - FastAPI
# Fichas sao ficticias, sem dinheiro real. Salas ficam em memoria.
import os
import random
import secrets
import string
import threading
import uuid
from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

FICHAS_INICIAIS = 1000
APOSTA_PADRAO = 50
APOSTA_MINIMA = 10
MAX_JOGADORES = 4
NAIPES = ["copas", "ouros", "paus", "espadas"]
VALORES = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
NOMES_ROBOS = ["Robo Rafa", "Robo Bia", "Robo Leo", "Robo Nina"]


@dataclass
class Carta:
    valor: str
    naipe: str


@dataclass
class Jogador:
    id: str
    nome: str
    eh_robo: bool = False
    fichas: int = FICHAS_INICIAIS
    aposta: int = 0
    mao: list = field(default_factory=list)
    estado: str = "esperando"  # esperando|apostou|jogando|parou|estourou|blackjack|ganhou|perdeu|empatou


@dataclass
class Sala:
    codigo: str
    jogadores: list = field(default_factory=list)
    banca_mao: list = field(default_factory=list)
    baralho: list = field(default_factory=list)
    fase: str = "espera"  # espera|apostas|jogando|banca|fim
    vez_id: str = None
    mensagem: str = "Sala criada. Compartilhe o codigo ou inicie a partida."


salas = {}
trava = threading.Lock()
app = FastAPI(title="Vinte e Um - servidor")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class EntradaNome(BaseModel):
    nome: str = "Jogador"


class EntradaAcao(BaseModel):
    jogador_id: str
    acao: str
    valor: int = None


# ---------- regras basicas ----------

def pontos(mao):
    total = 0
    ases = 0
    for carta in mao:
        if carta.valor == "A":
            ases += 1
            total += 11
        elif carta.valor in ("J", "Q", "K"):
            total += 10
        else:
            total += int(carta.valor)
    while total > 21 and ases:
        total -= 10
        ases -= 1
    return total


def eh_blackjack(mao):
    return len(mao) == 2 and pontos(mao) == 21


def novo_baralho():
    baralho = [Carta(v, n) for n in NAIPES for v in VALORES]
    random.shuffle(baralho)
    return baralho


def comprar(sala):
    if not sala.baralho:
        sala.baralho = novo_baralho()
    return sala.baralho.pop()


def limpar_nome(nome):
    nome = (nome or "").strip()[:20]
    return nome or "Jogador"


def buscar_sala(codigo):
    sala = salas.get((codigo or "").strip().upper())
    if sala is None:
        raise HTTPException(404, "Sala nao encontrada. Confira o codigo.")
    return sala


def buscar_jogador(sala, jogador_id):
    for jogador in sala.jogadores:
        if jogador.id == jogador_id:
            return jogador
    raise HTTPException(403, "Jogador nao esta nesta sala.")


def serializar(sala):
    revelar = sala.fase == "fim"
    if revelar or len(sala.banca_mao) < 2:
        banca_mao = [{"valor": c.valor, "naipe": c.naipe} for c in sala.banca_mao]
        banca_pontos = pontos(sala.banca_mao)
    else:
        primeira = sala.banca_mao[0]
        banca_mao = [
            {"valor": primeira.valor, "naipe": primeira.naipe},
            {"valor": "?", "naipe": "?"},
        ]
        banca_pontos = pontos([primeira])  # so a carta visivel
    return {
        "codigo": sala.codigo,
        "fase": sala.fase,
        "jogadores": [
            {
                "id": j.id,
                "nome": j.nome,
                "eh_robo": j.eh_robo,
                "fichas": j.fichas,
                "aposta": j.aposta,
                "mao": [{"valor": c.valor, "naipe": c.naipe} for c in j.mao],
                "pontos": pontos(j.mao),
                "estado": j.estado,
            }
            for j in sala.jogadores
        ],
        "banca": {"mao": banca_mao, "pontos": banca_pontos},
        "vez_id": sala.vez_id,
        "mensagem": sala.mensagem,
    }


# ---------- fluxo da partida ----------

def completar_robos(sala):
    while len(sala.jogadores) < MAX_JOGADORES:
        nome = NOMES_ROBOS[len([j for j in sala.jogadores if j.eh_robo]) % len(NOMES_ROBOS)]
        sala.jogadores.append(Jogador(id=uuid.uuid4().hex[:12], nome=nome, eh_robo=True))


def recarregar_se_zerado(jogador):
    if jogador.fichas <= 0:
        jogador.fichas = FICHAS_INICIAIS


def apostar(jogador, valor):
    recarregar_se_zerado(jogador)
    valor = APOSTA_PADRAO if not valor else int(valor)
    valor = max(min(APOSTA_MINIMA, jogador.fichas), min(valor, jogador.fichas))
    jogador.aposta = valor
    jogador.fichas -= valor
    jogador.estado = "apostou"


def robos_apostam(sala):
    for jogador in sala.jogadores:
        if jogador.eh_robo and jogador.aposta == 0:
            apostar(jogador, random.choice([25, 50, 50, 50, 100]))


def abrir_apostas(sala, mensagem):
    for jogador in sala.jogadores:
        recarregar_se_zerado(jogador)
        jogador.aposta = 0
        jogador.mao = []
        jogador.estado = "esperando"
    sala.banca_mao = []
    sala.vez_id = None
    sala.fase = "apostas"
    robos_apostam(sala)
    sala.mensagem = mensagem


def distribuir(sala):
    sala.baralho = novo_baralho()
    for _ in range(2):
        for jogador in sala.jogadores:
            jogador.mao.append(comprar(sala))
        sala.banca_mao.append(comprar(sala))
    for jogador in sala.jogadores:
        jogador.estado = "blackjack" if eh_blackjack(jogador.mao) else "jogando"
    sala.fase = "jogando"
    sala.mensagem = "Cartas na mesa. Boa sorte!"
    if eh_blackjack(sala.banca_mao):
        liquidar(sala)  # banca com blackjack: revela e acerta na hora
    else:
        definir_vez(sala)


def pedir_carta(sala, jogador):
    jogador.mao.append(comprar(sala))
    total = pontos(jogador.mao)
    if total > 21:
        jogador.estado = "estourou"
    elif total == 21:
        jogador.estado = "parou"


def dobrar(sala, jogador):
    jogador.fichas -= jogador.aposta
    jogador.aposta *= 2
    pedir_carta(sala, jogador)
    if jogador.estado == "jogando":
        jogador.estado = "parou"


def jogar_robo(sala, jogador):
    # Estrategia simples: dobra com 10/11, compra ate 16, para com 17 ou mais.
    while jogador.estado == "jogando":
        total = pontos(jogador.mao)
        if len(jogador.mao) == 2 and total in (10, 11) and jogador.fichas >= jogador.aposta:
            dobrar(sala, jogador)
        elif total < 17:
            pedir_carta(sala, jogador)
        else:
            jogador.estado = "parou"


def definir_vez(sala):
    while True:
        atual = next((j for j in sala.jogadores if j.estado == "jogando"), None)
        if atual is None:
            jogar_banca(sala)
            return
        if atual.eh_robo:
            sala.vez_id = atual.id
            jogar_robo(sala, atual)
            continue
        sala.vez_id = atual.id
        sala.mensagem = f"Vez de {atual.nome}."
        return


def jogar_banca(sala):
    sala.fase = "banca"
    sala.vez_id = None
    vivos = [j for j in sala.jogadores if j.estado in ("parou", "blackjack")]
    so_blackjack = vivos and all(j.estado == "blackjack" for j in vivos)
    if vivos and not so_blackjack:
        while pontos(sala.banca_mao) < 17:  # banca compra ate 17 e para
            sala.banca_mao.append(comprar(sala))
    liquidar(sala)


def liquidar(sala):
    banca_pontos = pontos(sala.banca_mao)
    banca_blackjack = eh_blackjack(sala.banca_mao)
    banca_estourou = banca_pontos > 21
    partes = []
    for jogador in sala.jogadores:
        total = pontos(jogador.mao)
        if jogador.estado == "estourou" or total > 21:
            jogador.estado = "estourou"
            partes.append(f"{jogador.nome} estourou")
        elif eh_blackjack(jogador.mao):
            if banca_blackjack:
                jogador.estado = "empatou"
                jogador.fichas += jogador.aposta
                partes.append(f"{jogador.nome} empatou (blackjack dos dois)")
            else:
                jogador.estado = "blackjack"
                jogador.fichas += jogador.aposta + (jogador.aposta * 3) // 2  # paga 3:2
                partes.append(f"{jogador.nome} fez BLACKJACK")
        elif banca_blackjack or (not banca_estourou and total < banca_pontos):
            jogador.estado = "perdeu"
            partes.append(f"{jogador.nome} perdeu")
        elif banca_estourou or total > banca_pontos:
            jogador.estado = "ganhou"
            jogador.fichas += jogador.aposta * 2
            partes.append(f"{jogador.nome} ganhou")
        else:
            jogador.estado = "empatou"
            jogador.fichas += jogador.aposta  # empate devolve a aposta
            partes.append(f"{jogador.nome} empatou")
    sala.fase = "fim"
    sala.vez_id = None
    sala.mensagem = f"Banca fez {banca_pontos}. " + "; ".join(partes) + "."


def aplicar_acao(sala, jogador, acao, valor):
    if acao == "completar_robos":
        if sala.fase not in ("espera", "apostas"):
            raise HTTPException(409, "So da para completar com robos antes da rodada.")
        completar_robos(sala)
        if sala.fase == "apostas":
            robos_apostam(sala)
        sala.mensagem = "Mesa completa com robos."
    elif acao == "iniciar":
        if sala.fase != "espera":
            raise HTTPException(409, "A partida ja comecou.")
        completar_robos(sala)
        abrir_apostas(sala, "Faca sua aposta para comecar a rodada.")
    elif acao == "apostar":
        if sala.fase != "apostas":
            raise HTTPException(409, "Agora nao e hora de apostar.")
        if jogador.aposta > 0:
            raise HTTPException(409, "Voce ja apostou nesta rodada.")
        apostar(jogador, valor)
        sala.mensagem = f"{jogador.nome} apostou {jogador.aposta} fichas."
        if all(j.aposta > 0 for j in sala.jogadores):
            distribuir(sala)
    elif acao in ("pedir", "parar", "dobrar"):
        if sala.fase != "jogando" or sala.vez_id != jogador.id or jogador.estado != "jogando":
            raise HTTPException(409, "Nao e a sua vez.")
        if acao == "pedir":
            pedir_carta(sala, jogador)
        elif acao == "parar":
            jogador.estado = "parou"
        else:
            if len(jogador.mao) != 2:
                raise HTTPException(409, "So da para dobrar com as 2 primeiras cartas.")
            if jogador.fichas < jogador.aposta:
                raise HTTPException(409, "Fichas insuficientes para dobrar.")
            dobrar(sala, jogador)
        definir_vez(sala)
    elif acao == "nova_rodada":
        if sala.fase != "fim":
            raise HTTPException(409, "A rodada ainda nao terminou.")
        abrir_apostas(sala, "Nova rodada: faca sua aposta.")
    else:
        raise HTTPException(400, f"Acao desconhecida: {acao}")


# ---------- rotas ----------

@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/")
def raiz():
    return {"ok": True, "jogo": "vinte-e-um", "salas": len(salas)}


@app.post("/salas")
def criar_sala(entrada: EntradaNome):
    with trava:
        letras = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"
        codigo = "".join(secrets.choice(letras) for _ in range(4))
        while codigo in salas:
            codigo = "".join(secrets.choice(letras) for _ in range(4))
        jogador = Jogador(id=uuid.uuid4().hex[:12], nome=limpar_nome(entrada.nome))
        sala = Sala(codigo=codigo, jogadores=[jogador])
        salas[codigo] = sala
        return {"codigo": codigo, "jogador_id": jogador.id, "estado": serializar(sala)}


@app.post("/salas/{codigo}/entrar")
def entrar_sala(codigo: str, entrada: EntradaNome):
    with trava:
        sala = buscar_sala(codigo)
        if len(sala.jogadores) >= MAX_JOGADORES:
            raise HTTPException(409, "Sala cheia (maximo de 4 jogadores).")
        if sala.fase not in ("espera", "fim"):
            raise HTTPException(409, "A partida ja comecou. Espere a proxima rodada.")
        jogador = Jogador(id=uuid.uuid4().hex[:12], nome=limpar_nome(entrada.nome))
        sala.jogadores.append(jogador)
        sala.mensagem = f"{jogador.nome} entrou na sala."
        return {"codigo": sala.codigo, "jogador_id": jogador.id, "estado": serializar(sala)}


@app.get("/salas/{codigo}/estado")
def estado_sala(codigo: str, jogador_id: str = ""):
    with trava:
        sala = buscar_sala(codigo)
        if jogador_id:
            buscar_jogador(sala, jogador_id)
        return serializar(sala)


@app.post("/salas/{codigo}/acao")
def acao_sala(codigo: str, entrada: EntradaAcao):
    with trava:
        sala = buscar_sala(codigo)
        jogador = buscar_jogador(sala, entrada.jogador_id)
        aplicar_acao(sala, jogador, entrada.acao, entrada.valor)
        return serializar(sala)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8768")))

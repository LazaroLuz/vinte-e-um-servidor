# Servidor do jogo Vinte e Um de mesa - FastAPI
# Regra: todos entram com a MESMA aposta num pote unico; maior ponto
# ate 21 leva o pote, empate no maior divide, estourou perde. Sem banca.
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
    estado: str = "esperando"  # esperando|aguardando|apostou|jogando|parou|estourou|ganhou|dividiu|perdeu|sem_fichas
    premio: int = 0  # fichas recebidas do pote no fim da rodada
    aguardando: bool = False  # entrou durante a rodada: joga so na proxima
    sai_na_proxima: bool = False  # robo com lugar reservado para quem aguarda
    substitui_id: str = None  # robo cujo LUGAR esta pessoa ocupa (sem herdar nada)


@dataclass
class Sala:
    codigo: str
    jogadores: list = field(default_factory=list)
    baralho: list = field(default_factory=list)
    aposta_rodada: int = 0  # valor igual que todos colocam no pote
    fase: str = "espera"  # espera|apostas|jogando|fim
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


def pote_da_sala(sala):
    return sum(j.aposta for j in sala.jogadores)


def serializar(sala, espectador_id=None):
    # Cartas dos outros ficam escondidas durante a rodada: o servidor so
    # manda versos e a quantidade, sem valor/naipe/pontos. Revela tudo
    # apenas no fim (showdown). Cada um ve as proprias cartas sempre.
    revelar_tudo = sala.fase == "fim"
    jogadores = []
    for j in sala.jogadores:
        pode_ver = revelar_tudo or (espectador_id is not None and j.id == espectador_id)
        if pode_ver:
            mao = [{"valor": c.valor, "naipe": c.naipe} for c in j.mao]
            pontos_jogador = pontos(j.mao)
            estado = j.estado
        else:
            mao = [{"valor": "?", "naipe": ""} for _ in j.mao]
            pontos_jogador = None
            # "estourou" entregaria que passou de 21; vira so "parou".
            estado = "parou" if j.estado == "estourou" else j.estado
        jogadores.append({
            "id": j.id,
            "nome": j.nome,
            "eh_robo": j.eh_robo,
            "fichas": j.fichas,
            "aposta": j.aposta,
            "premio": j.premio,
            "mao": mao,
            "qtd_cartas": len(j.mao),
            "cartas_ocultas": not pode_ver and len(j.mao) > 0,
            "pontos": pontos_jogador,
            "estado": estado,
            "aguardando": j.aguardando,
            "entra_na_proxima": j.aguardando,
            "sai_na_proxima": j.sai_na_proxima,
            # Sem fichas suficientes: fora da rodada, assiste sem cartas.
            "sem_fichas": j.estado == "sem_fichas",
            "fora_da_rodada": j.estado == "sem_fichas",
            "pode_recarregar": (
                not j.eh_robo and j.aposta == 0
                and sala.fase in ("espera", "apostas", "fim")
                and j.fichas < max(sala.aposta_rodada, APOSTA_MINIMA)
            ),
        })
    return {
        "codigo": sala.codigo,
        "fase": sala.fase,
        "pote": pote_da_sala(sala),
        "aposta_rodada": sala.aposta_rodada,
        "jogadores": jogadores,
        # Compatibilidade com cliente antigo: nao existe mais banca.
        "banca": {"mao": [], "pontos": 0},
        "vez_id": sala.vez_id,
        "mensagem": sala.mensagem,
    }


# ---------- fluxo da partida ----------

def jogadores_da_mesa(sala):
    return [j for j in sala.jogadores if not j.aguardando]


def completar_robos(sala):
    # Quem esta aguardando tem prioridade: nao entra robo no lugar dele.
    while len(jogadores_da_mesa(sala)) < MAX_JOGADORES and not any(
        j.aguardando for j in sala.jogadores
    ):
        nome = NOMES_ROBOS[len([j for j in sala.jogadores if j.eh_robo]) % len(NOMES_ROBOS)]
        sala.jogadores.append(Jogador(id=uuid.uuid4().hex[:12], nome=nome, eh_robo=True))


def preparar_proxima_rodada(sala):
    """Robo reservado sai e quem aguardava senta no lugar dele.

    A pessoa entra com as fichas iniciais proprias: nao herda fichas,
    cartas nem pontos do robo.
    """
    sala.jogadores = [
        j for j in sala.jogadores if not (j.eh_robo and j.sai_na_proxima)
    ]
    lugares = MAX_JOGADORES - len(jogadores_da_mesa(sala))
    for jogador in sala.jogadores:
        if jogador.aguardando and lugares > 0:
            jogador.substitui_id = None
            jogador.aguardando = False
            jogador.estado = "esperando"
            lugares -= 1


def apostar(jogador, valor):
    # Todos entram com o mesmo valor. Quem nao tem fichas suficientes NAO
    # joga a rodada (nada de completar saldo escondido): fica de fora
    # assistindo, sem cartas e sem entrar no pote.
    valor = APOSTA_PADRAO if not valor else int(valor)
    valor = max(APOSTA_MINIMA, valor)
    if jogador.fichas < valor:
        jogador.aposta = 0
        jogador.estado = "sem_fichas"
        return False
    jogador.aposta = valor
    jogador.fichas -= valor
    jogador.estado = "apostou"
    return True


def marcar_sem_fichas(sala):
    """Com a entrada definida, quem nao alcanca o valor fica fora da rodada."""
    if sala.aposta_rodada <= 0:
        return []
    fora = []
    for jogador in jogadores_da_mesa(sala):
        if jogador.aposta == 0 and jogador.fichas < sala.aposta_rodada:
            if jogador.estado != "sem_fichas":
                fora.append(jogador.nome)
            jogador.estado = "sem_fichas"
    return fora


def robos_apostam(sala):
    # Robo entra com o mesmo valor que a mesa definiu, se tiver fichas.
    if sala.aposta_rodada <= 0:
        return
    for jogador in sala.jogadores:
        if jogador.eh_robo and jogador.aposta == 0 and not jogador.aguardando:
            apostar(jogador, sala.aposta_rodada)


def talvez_distribuir(sala):
    """Distribui quando todos que PODEM jogar ja entraram no pote.

    Quem esta sem fichas nao trava a rodada nem recebe cartas.
    """
    if sala.fase != "apostas" or sala.aposta_rodada <= 0:
        return False
    mesa = jogadores_da_mesa(sala)
    apostadores = [j for j in mesa if j.aposta > 0]
    pendentes = [j for j in mesa if j.aposta == 0 and j.estado != "sem_fichas"]
    if apostadores and not pendentes:
        distribuir(sala)
        return True
    return False


def abrir_apostas(sala, mensagem):
    preparar_proxima_rodada(sala)
    for jogador in sala.jogadores:
        if jogador.aguardando:
            jogador.aposta = 0
            jogador.premio = 0
            jogador.mao = []
            jogador.estado = "aguardando"
            continue
        jogador.aposta = 0
        jogador.premio = 0
        jogador.mao = []
        if jogador.eh_robo and jogador.fichas < APOSTA_MINIMA:
            # Robo recarrega sozinho entre rodadas (equivalente ao botao
            # Recarregar da pessoa); com saldo parcial, joga se alcancar.
            jogador.fichas = FICHAS_INICIAIS
        # Pessoa zerada/sem saldo minimo nao recarrega escondido: fica
        # marcada sem fichas ate usar Recarregar entre rodadas.
        jogador.estado = (
            "sem_fichas" if jogador.fichas < APOSTA_MINIMA else "esperando"
        )
    sala.aposta_rodada = 0
    sala.vez_id = None
    sala.fase = "apostas"
    sala.mensagem = mensagem


def distribuir(sala):
    sala.baralho = novo_baralho()
    # So quem entrou no pote recebe cartas; sem fichas assiste de fora.
    jogadores = [j for j in jogadores_da_mesa(sala) if j.aposta > 0]
    for jogador in jogadores_da_mesa(sala):
        if jogador.aposta == 0:
            jogador.mao = []
            jogador.estado = "sem_fichas"
    for _ in range(2):
        for jogador in jogadores:
            jogador.mao.append(comprar(sala))
    for jogador in jogadores:
        # 21 de cara ja para, mas os outros ainda jogam: podem empatar em 21.
        jogador.estado = "parou" if pontos(jogador.mao) == 21 else "jogando"
    sala.fase = "jogando"
    sala.mensagem = f"Cartas na mesa. Pote de {pote_da_sala(sala)} fichas: maior ponto leva!"
    definir_vez(sala)


def pedir_carta(sala, jogador):
    jogador.mao.append(comprar(sala))
    total = pontos(jogador.mao)
    if total > 21:
        jogador.estado = "estourou"
    elif total == 21:
        jogador.estado = "parou"


def jogar_robo(sala, jogador):
    # Estrategia simples: compra ate 16, para com 17 ou mais.
    while jogador.estado == "jogando":
        if pontos(jogador.mao) < 17:
            pedir_carta(sala, jogador)
        else:
            jogador.estado = "parou"


def definir_vez(sala):
    while True:
        atual = next((j for j in sala.jogadores if j.estado == "jogando"), None)
        if atual is None:
            liquidar(sala)
            return
        if atual.eh_robo:
            sala.vez_id = atual.id
            jogar_robo(sala, atual)
            continue
        sala.vez_id = atual.id
        sala.mensagem = f"Vez de {atual.nome}."
        return


def avisar_quem_aguarda(sala):
    nomes = [j.nome for j in sala.jogadores if j.aguardando]
    if nomes:
        sala.mensagem += (
            f" {' e '.join(nomes)} entra na proxima rodada "
            "no lugar de um robo."
        )


def liquidar(sala):
    """Pote unico: maior ponto ate 21 leva; empate no maior divide."""
    pote = pote_da_sala(sala)
    vivos = []
    for jogador in jogadores_da_mesa(sala):
        if jogador.aposta == 0:
            jogador.estado = "sem_fichas"
            continue
        total = pontos(jogador.mao)
        if total > 21:
            jogador.estado = "estourou"
        else:
            vivos.append((total, jogador))
    sala.fase = "fim"
    sala.vez_id = None
    if not vivos:
        # Todo mundo estourou: ninguem leva, devolve a aposta de cada um.
        for jogador in jogadores_da_mesa(sala):
            if jogador.aposta > 0:
                jogador.fichas += jogador.aposta
                jogador.premio = jogador.aposta
        sala.mensagem = "Todo mundo estourou! Ninguem levou o pote e as apostas foram devolvidas."
        avisar_quem_aguarda(sala)
        return
    maior = max(total for total, _ in vivos)
    vencedores = [j for total, j in vivos if total == maior]
    parte, resto = divmod(pote, len(vencedores))
    for indice, jogador in enumerate(vencedores):
        # Resto indivisivel vai de 1 em 1 para os primeiros, sem sumir ficha.
        jogador.premio = parte + (1 if indice < resto else 0)
        jogador.fichas += jogador.premio
        jogador.estado = "ganhou" if len(vencedores) == 1 else "dividiu"
    for total, jogador in vivos:
        if jogador not in vencedores:
            jogador.estado = "perdeu"
    nomes = " e ".join(j.nome for j in vencedores)
    if len(vencedores) == 1:
        sala.mensagem = f"{nomes} fez {maior} e levou o pote de {pote} fichas!"
    else:
        sala.mensagem = (
            f"Empate em {maior}! {nomes} dividiram o pote de {pote} fichas "
            f"({parte} para cada um)."
        )
    avisar_quem_aguarda(sala)


def aplicar_acao(sala, jogador, acao, valor):
    if jogador.aguardando and acao not in ("nova_rodada", "recarregar"):
        raise HTTPException(
            409, "Voce esta assistindo esta rodada e entra na proxima, no lugar de um robo."
        )
    if acao == "completar_robos":
        if sala.fase not in ("espera", "apostas"):
            raise HTTPException(409, "So da para completar com robos antes da rodada.")
        completar_robos(sala)
        if sala.fase == "apostas":
            robos_apostam(sala)
            marcar_sem_fichas(sala)
        sala.mensagem = "Mesa completa com robos."
        talvez_distribuir(sala)
    elif acao == "iniciar":
        if sala.fase != "espera":
            raise HTTPException(409, "A partida ja comecou.")
        completar_robos(sala)
        abrir_apostas(sala, "Quanto vale a rodada? Todos entram com o mesmo valor no pote.")
    elif acao == "recarregar":
        # Entre rodadas, quem ficou sem fichas recarrega para o inicial.
        if sala.fase == "jogando":
            raise HTTPException(409, "Recarregar so entre rodadas.")
        if jogador.aposta > 0:
            raise HTTPException(409, "Voce ja esta no pote desta rodada.")
        limite = max(sala.aposta_rodada, APOSTA_MINIMA)
        if jogador.fichas >= limite:
            raise HTTPException(
                409, f"Voce tem {jogador.fichas} fichas, nao precisa recarregar."
            )
        jogador.fichas = FICHAS_INICIAIS
        jogador.estado = "esperando"
        sala.mensagem = (
            f"{jogador.nome} recarregou para {FICHAS_INICIAIS} fichas."
        )
    elif acao == "apostar":
        if sala.fase != "apostas":
            raise HTTPException(409, "Agora nao e hora de apostar.")
        if jogador.aposta > 0:
            raise HTTPException(409, "Voce ja entrou no pote nesta rodada.")
        if sala.aposta_rodada <= 0:
            # Primeiro a apostar define o valor igual para toda a mesa,
            # mas nao pode passar das proprias fichas.
            valor_rodada = max(APOSTA_MINIMA, int(valor or APOSTA_PADRAO))
            if jogador.fichas < valor_rodada:
                jogador.estado = "sem_fichas"
                raise HTTPException(
                    409,
                    f"Voce so tem {jogador.fichas} fichas: a entrada nao pode "
                    "passar disso. Recarregue ou escolha um valor menor.",
                )
            sala.aposta_rodada = valor_rodada
        if jogador.fichas < sala.aposta_rodada:
            jogador.estado = "sem_fichas"
            raise HTTPException(
                409,
                f"Voce so tem {jogador.fichas} fichas e a entrada e "
                f"{sala.aposta_rodada}: nesta rodada voce fica de fora "
                "assistindo. Recarregue entre rodadas para voltar.",
            )
        apostar(jogador, sala.aposta_rodada)
        robos_apostam(sala)
        fora = marcar_sem_fichas(sala)
        sala.mensagem = (
            f"{jogador.nome} entrou com {jogador.aposta} fichas. "
            f"Pote em {pote_da_sala(sala)} fichas."
        )
        if fora:
            sala.mensagem += (
                f" Sem fichas para a entrada, fica de fora: {', '.join(fora)}."
            )
        talvez_distribuir(sala)
    elif acao == "dobrar":
        raise HTTPException(409, "Nesta regra nao tem dobrar: todos entram igual no pote.")
    elif acao in ("pedir", "parar"):
        if sala.fase != "jogando" or sala.vez_id != jogador.id or jogador.estado != "jogando":
            raise HTTPException(409, "Nao e a sua vez.")
        if acao == "pedir":
            pedir_carta(sala, jogador)
        else:
            jogador.estado = "parou"
        definir_vez(sala)
    elif acao == "nova_rodada":
        if sala.fase != "fim":
            raise HTTPException(409, "A rodada ainda nao terminou.")
        abrir_apostas(sala, "Nova rodada: quanto vale? Todos entram igual no pote.")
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
        return {"codigo": codigo, "jogador_id": jogador.id, "estado": serializar(sala, jogador.id)}


@app.post("/salas/{codigo}/entrar")
def entrar_sala(codigo: str, entrada: EntradaNome):
    with trava:
        sala = buscar_sala(codigo)
        jogador = Jogador(id=uuid.uuid4().hex[:12], nome=limpar_nome(entrada.nome))
        mesa = jogadores_da_mesa(sala)

        if sala.fase == "jogando":
            # Rodada em andamento: assiste sem ver cartas alheias e senta
            # na proxima. Se a mesa esta completa, reserva o lugar de um robo
            # (ele termina esta rodada, para nao mexer no pote nem nas cartas).
            if len(mesa) >= MAX_JOGADORES:
                robo = next(
                    (j for j in mesa if j.eh_robo and not j.sai_na_proxima), None
                )
                if robo is None:
                    raise HTTPException(
                        409, "Sala cheia de pessoas (maximo de 4 jogadores)."
                    )
                robo.sai_na_proxima = True
                jogador.substitui_id = robo.id
                jogador.aguardando = True
                jogador.estado = "aguardando"
                sala.jogadores.append(jogador)
                sala.mensagem = (
                    f"{jogador.nome} entrou assistindo e joga na proxima rodada "
                    f"no lugar de {robo.nome}, com as fichas iniciais dela."
                )
            else:
                jogador.aguardando = True
                jogador.estado = "aguardando"
                sala.jogadores.append(jogador)
                sala.mensagem = (
                    f"{jogador.nome} entrou assistindo e joga na proxima rodada."
                )
            return {
                "codigo": sala.codigo,
                "jogador_id": jogador.id,
                "estado": serializar(sala, jogador.id),
            }

        # Rodada nao comecou (espera/apostas/fim): entra na hora. Mesa
        # completa com robo? A pessoa tira um robo e fica no lugar dele.
        if len(mesa) >= MAX_JOGADORES:
            indice = next(
                (i for i, j in enumerate(sala.jogadores) if j.eh_robo), None
            )
            if indice is None:
                raise HTTPException(
                    409, "Sala cheia de pessoas (maximo de 4 jogadores)."
                )
            robo = sala.jogadores[indice]
            # Fichas iniciais proprias; nada do robo (fichas/cartas/pontos) vem junto.
            sala.jogadores[indice] = jogador
            if sala.fase == "apostas" and sala.aposta_rodada > 0:
                sala.mensagem = (
                    f"{jogador.nome} entrou no lugar de {robo.nome} com "
                    f"{jogador.fichas} fichas iniciais. "
                    f"Para jogar esta rodada, entre no pote com "
                    f"{sala.aposta_rodada} fichas."
                )
            else:
                sala.mensagem = (
                    f"{jogador.nome} entrou no lugar de {robo.nome} com "
                    f"{jogador.fichas} fichas iniciais."
                )
        else:
            sala.jogadores.append(jogador)
            if sala.fase == "apostas" and sala.aposta_rodada > 0:
                sala.mensagem = (
                    f"{jogador.nome} entrou na sala. Para jogar esta rodada, "
                    f"entre no pote com {sala.aposta_rodada} fichas."
                )
            else:
                sala.mensagem = f"{jogador.nome} entrou na sala."
        if sala.fase == "apostas":
            # Quem entrou sem alcancar a entrada fica de fora, sem travar.
            marcar_sem_fichas(sala)
            talvez_distribuir(sala)
        return {"codigo": sala.codigo, "jogador_id": jogador.id, "estado": serializar(sala, jogador.id)}


@app.get("/salas/{codigo}/estado")
def estado_sala(codigo: str, jogador_id: str = ""):
    with trava:
        sala = buscar_sala(codigo)
        if jogador_id:
            buscar_jogador(sala, jogador_id)
        return serializar(sala, jogador_id or None)


@app.post("/salas/{codigo}/acao")
def acao_sala(codigo: str, entrada: EntradaAcao):
    with trava:
        sala = buscar_sala(codigo)
        jogador = buscar_jogador(sala, entrada.jogador_id)
        aplicar_acao(sala, jogador, entrada.acao, entrada.valor)
        return serializar(sala, jogador.id)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8768")))

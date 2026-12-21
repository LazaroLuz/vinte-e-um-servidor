# Vinte e Um - servidor (FastAPI)

Servidor do jogo de cartas Vinte e Um (pote unico) para os clientes Flet (PC)
e Kotlin (celular). Fichas ficticias, sem dinheiro real. As salas ficam em
memoria: se o servidor reiniciar, as salas somem (normal no plano gratis).

## Rodar no PC (porta 8768)

```powershell
cd G:\Projetos_VsCode\vinte-e-um-servidor
uv venv
uv pip install -r requirements.txt
.venv\Scripts\python main.py
```

Servidor em `http://localhost:8768` (teste: `http://localhost:8768/healthz`).
Para mudar a porta: variavel de ambiente `PORT`.

## Teste automatizado

```powershell
.venv\Scripts\python test_jogo.py
```

Testa a logica (maior ponto leva o pote, empate em 21/18 divide,
todo mundo estourou devolve, apostas iguais)
e o fluxo HTTP completo (criar sala, iniciar, apostar, parar, fim, nova rodada).

## Publicar no Render (gratis, sem cartao)

1. Subir esta pasta para um repositorio no GitHub.
2. No Render: New > Blueprint, escolher o repositorio (ele le o `render.yaml`).
3. O servico `vinte-e-um-lazaro` sobe e ganha uma URL publica
   (ex.: `https://vinte-e-um-lazaro.onrender.com`).

## Contrato da API

| Rota | Corpo | Retorno |
|---|---|---|
| `GET /healthz` | - | `{"ok": true}` |
| `POST /salas` | `{"nome": "Lazaro"}` | `{"codigo", "jogador_id", "estado"}` |
| `POST /salas/{codigo}/entrar` | `{"nome": "Luana"}` | `{"codigo", "jogador_id", "estado"}` |
| `GET /salas/{codigo}/estado?jogador_id=...` | - | `estado` |
| `POST /salas/{codigo}/acao` | `{"jogador_id", "acao", "valor"}` | `estado` |

Acoes: `iniciar`, `apostar` (usa `valor`; o primeiro a apostar define a
entrada igual da rodada), `pedir`, `parar`, `nova_rodada`, `completar_robos`.

Estado:

```json
{
  "codigo": "AB3D",
  "fase": "espera | apostas | jogando | fim",
  "pote": 200,
  "aposta_rodada": 50,
  "jogadores": [
    {"id": "...", "nome": "Lazaro", "eh_robo": false, "fichas": 950,
     "aposta": 50, "premio": 0, "mao": [{"valor": "A", "naipe": "copas"}],
     "pontos": 11, "estado": "jogando"}
  ],
  "vez_id": "...",
  "mensagem": "Vez de Lazaro."
}
```

- Carta: `valor` em `A,2..10,J,Q,K`; `naipe` em `copas/ouros/paus/espadas`.
- `pote` e a soma das apostas iguais de todos; `aposta_rodada` e a entrada
  que cada um coloca. `premio` e quanto o jogador recebeu do pote no fim.
- `jogadores[].estado`: `esperando`, `apostou`, `jogando`, `parou`,
  `estourou`, `ganhou`, `dividiu`, `perdeu`, `sem_fichas`, `aguardando`.
- Erros: `404` sala nao encontrada, `403` jogador fora da sala,
  `409` acao fora de hora (ex.: nao e sua vez, sala cheia), com `detail` em texto.

## Regras (vinte e um de mesa, sem banca)

- Ate 4 jogadores por sala; robos completam a mesa (`completar_robos` ou ao
  `iniciar`). Para jogar com gente, a pessoa entra pelo codigo **antes** de iniciar.
- 1000 fichas iniciais (ficticias). Todos entram com a **mesma aposta** num
  pote unico: quem aposta primeiro define o valor da rodada e os outros
  acompanham (robo acompanha sozinho). A entrada nao pode passar das
  fichas de quem define. Quem nao tem fichas suficientes para a entrada
  **nao joga a rodada**: fica de fora assistindo, sem cartas e fora do
  pote (estado `sem_fichas`), sem travar os outros. Entre rodadas,
  `recarregar` volta o saldo para 1000 (robo zerado recarrega sozinho).
- Na sua vez: `pedir` carta ou `parar`. Passou de 21, estourou e perdeu.
- No fim, o **maior ponto ate 21 leva o pote inteiro**. Empate no maior
  (21 a 21, 18 a 18...) **divide o pote** entre os empatados.
- Se todo mundo estourar, ninguem leva e as apostas sao devolvidas.
- Robos jogam sozinhos: compram ate 16, param com 17+.
- Pessoa entrando em mesa completa com robos tira um robo e fica no lugar
  dele, com as fichas iniciais proprias (nao herda fichas/cartas/pontos do
  robo). Antes da rodada a troca e na hora; no meio da rodada ela assiste
  sem ver cartas alheias e senta na proxima.
- `nova_rodada` volta para as apostas.

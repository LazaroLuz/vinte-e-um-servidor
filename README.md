# Vinte e Um - servidor (FastAPI)

Servidor do jogo de cartas Vinte e Um (blackjack) para os clientes Flet (PC)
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

Testa a logica (pontos, blackjack 3:2, dobrar, empate, banca estourando)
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

Acoes: `iniciar`, `apostar` (usa `valor`; padrao 50), `pedir`, `parar`,
`dobrar`, `nova_rodada`, `completar_robos`.

Estado:

```json
{
  "codigo": "AB3D",
  "fase": "espera | apostas | jogando | banca | fim",
  "jogadores": [
    {"id": "...", "nome": "Lazaro", "eh_robo": false, "fichas": 950,
     "aposta": 50, "mao": [{"valor": "A", "naipe": "copas"}],
     "pontos": 11, "estado": "jogando"}
  ],
  "banca": {"mao": [{"valor": "K", "naipe": "paus"}, {"valor": "?", "naipe": "?"}], "pontos": 10},
  "vez_id": "...",
  "mensagem": "Vez de Lazaro."
}
```

- Carta: `valor` em `A,2..10,J,Q,K`; `naipe` em `copas/ouros/paus/espadas`.
- A segunda carta da banca vem oculta (`?`) ate a fase `fim`; enquanto oculta,
  `banca.pontos` e so o valor da carta visivel.
- `jogadores[].estado`: `esperando`, `apostou`, `jogando`, `parou`,
  `estourou`, `blackjack`, `ganhou`, `perdeu`, `empatou`.
- `fichas` e o saldo fora da aposta: apostar desconta, ganhar devolve a
  aposta + o lucro, empatar devolve a aposta.
- Erros: `404` sala nao encontrada, `403` jogador fora da sala,
  `409` acao fora de hora (ex.: nao e sua vez, sala cheia), com `detail` em texto.

## Regras

- Ate 4 jogadores por sala; robos completam a mesa (`completar_robos` ou ao
  `iniciar`). Para jogar com gente, a pessoa entra pelo codigo **antes** de iniciar.
- 1000 fichas iniciais; aposta padrao 50 (minima 10, no maximo o saldo).
- `pedir`, `parar` e `dobrar` (dobrar so com as 2 primeiras cartas: dobra a
  aposta, compra 1 carta e para).
- Blackjack paga 3:2; vitoria comum paga 1:1; empate devolve a aposta;
  estourou, perdeu.
- Banca compra ate 17 e para (para tambem no 17 com As).
- Robos apostam e jogam sozinhos: dobram com 10/11, compram ate 16, param com 17+.
- `nova_rodada` volta para as apostas; quem zerou as fichas recarrega 1000.

# MC Log Dashboard

Painel web para transformar os logs do seu servidor Minecraft (vanilla / Fabric)
em relatórios: tempo de jogo por jogador, linha do chat, conquistas, e um
raio-x das inicializações do servidor (pra te ajudar a achar erro de boot).

Roda num container na mesma máquina do servidor, lendo a pasta `logs/` direto
do disco — não precisa subir arquivo nenhum.

Funciona tanto com o log puro do Minecraft/Fabric (`latest.log`,
`2024-06-10-1.log.gz`) quanto com o log gerado pelo **painel AMP**
(`AMPLOG_2026-11-23_00-00-00.log`) — detecta o formato sozinho, sem precisar
configurar nada. Isso inclui o jeito que o AMP retransmite o chat
(`Jogador: mensagem`, diferente do `<Jogador> mensagem` do vanilla puro).

## O que ele mostra

- **Tempo de jogo**: calculado juntando os eventos de "entrou"/"saiu" de cada
  jogador. Jogador ainda conectado aparece como "ainda online".
- **Conversas**: todas as mensagens do chat, com contagem por jogador. É um
  resumo estatístico (quem falou mais, quando) — não um resumo gerado por IA.
- **Conquistas**: toda conquista, meta ou desafio que algum jogador completou.
- **Inicialização**: cada tentativa de subir o servidor, se deu certo, quanto
  tempo levou, e a lista de avisos/erros que apareceram durante o boot. Boot
  que nunca termina (sem a linha "Done...") é marcado como falho.
- **Eventos**: lista crua de tudo, pra quando você quiser caçar algo
  específico.
- **Links úteis**: uma lista simples que você mesmo vai preenchendo (painel do
  servidor, wiki, etc). Fica salva em `data/links.json`, sobrevive a reinícios
  do container.

Tudo isso pode ser filtrado por data, por tipo de evento e por jogador.

## Antes de rodar: onde ficam os logs do seu servidor

O Minecraft guarda os logs numa pasta chamada `logs/`, dentro da pasta do
servidor — é lá que ficam o `latest.log` e os arquivos antigos
(`2024-06-10-1.log.gz`, por exemplo). Você vai apontar o dashboard pra essa
pasta.

## Como rodar

Pré-requisito: [Docker](https://docs.docker.com/get-docker/) instalado na
mesma máquina do servidor (com o plugin `docker compose`, que já vem junto na
instalação atual do Docker).

1. Copie esta pasta (`mc-log-dashboard/`) pra máquina do servidor.
2. Abra `docker-compose.yml` e troque esta linha:

   ```yaml
   - /caminho/para/seu/servidor/logs:/app/logs:ro
   ```

   pelo caminho real da pasta `logs` do seu servidor. Exemplos:

   - Linux: `/home/voce/meu-servidor/logs:/app/logs:ro`
   - Windows (Docker Desktop): `C:/Users/voce/meu-servidor/logs:/app/logs:ro`

3. Na pasta do projeto, rode:

   ```bash
   docker compose up -d --build
   ```

4. Descubra a porta que o Docker escolheu e acesse:

   ```bash
   docker compose port mc-log-dashboard 8000
   # exemplo de saida: 0.0.0.0:49153
   ```

   Acesse **http://localhost:49153** (use o número retornado acima; se estiver
   em outro computador da rede, troque `localhost` pelo IP da máquina).
   O `docker compose ps` também mostra a porta na coluna `PORTS`.

   A porta é escolhida automaticamente para não conflitar com outros
   containers. Se quiser fixar uma (ex.: 8090), troque no
   `docker-compose.yml` por `- "8090:8000"`.

Pra ver os dados atualizarem depois que o servidor gerar mais logs, clique em
**"Atualizar logs"** no canto superior direito do site — ele relê a pasta na
hora, sem precisar reiniciar o container.

Pra parar: `docker compose down`. Os links que você salvou continuam na pasta
`data/` depois disso.

## Testando antes de usar os logs de verdade

Incluí uma pasta `sample-logs/` com dois arquivos de exemplo (um dia normal de
jogo e um boot que falha por erro de mod). Se quiser só experimentar o site
antes de apontar pro servidor real, troque o volume no `docker-compose.yml`
por:

```yaml
- ./sample-logs:/app/logs:ro
```

## Limitações que vale saber (sou bem direto aqui pra não te pegar de surpresa)

- **Data do `latest.log`**: como esse arquivo não tem a data no nome, o
  dashboard usa a data da última modificação dele como aproximação. Funciona
  bem no dia a dia; só fica estranho se você importar um `latest.log` muito
  antigo e parado.
- **Detecção de morte** (`Fulano foi morto por...`) é baseada em frases
  comuns do jogo — cobre a grande maioria dos casos, mas pode deixar passar
  alguma mensagem de mod customizado.
- **Erros de inicialização**: o site não sabe *corrigir* o erro, só te mostra
  exatamente a(s) linha(s) de aviso/erro que apareceram naquele boot, pra você
  pesquisar ou me perguntar depois.
- O parser reconhece o formato padrão do Minecraft/Fabric
  (`[14:02:11] [Server thread/INFO]: ...`) e o formato do painel AMP
  (`[05:04:47] [Minecraft:sh170 Info/48] : ...`), já testado com logs reais
  de um servidor AMP. Se você usa outro painel/launcher e alguma linha não
  aparecer no site, me manda um trecho real do log que eu ajusto o parser.

## Estrutura do projeto

```
mc-log-dashboard/
├── docker-compose.yml   <- edite o caminho dos logs aqui
├── Dockerfile
├── requirements.txt
├── backend/
│   ├── main.py           <- API (FastAPI)
│   └── parser.py         <- le e interpreta os arquivos de log
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── app.js
├── data/
│   └── links.json        <- seus links salvos
└── sample-logs/          <- logs de exemplo pra testar
```

## Se quiser mexer depois

- Adicionar outro tipo de evento: dá pra estender `backend/parser.py`
  (função `_classify_message`) e os filtros do frontend em
  `frontend/app.js` (lista `TYPES`).
- Rodar fora do Docker pra testar rápido (a partir da raiz do projeto):
  ```bash
  pip install -r requirements.txt
  uvicorn backend.main:app --reload
  ```
  Por padrão ele usa `sample-logs/` e `data/` do próprio projeto. Para
  apontar para outra pasta de logs:
  ```bash
  MC_LOGS_DIR=../sample-logs uvicorn backend.main:app --reload
  ```
  Acesse em <http://127.0.0.1:8000>.

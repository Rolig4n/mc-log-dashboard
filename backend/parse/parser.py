"""
Parser de logs do servidor Minecraft (vanilla / Fabric).

Le os arquivos da pasta de logs (latest.log + arquivos rotacionados
*.log.gz / *.log) e transforma cada linha relevante em um "evento"
estruturado, usado depois pela API para montar os relatorios.
"""
from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, date, time, timedelta
from pathlib import Path
from typing import Optional


# ---------------------------------------------------------------------------
# Padroes de linha
# ---------------------------------------------------------------------------
#
# Dois "dialetos" de log precisam ser aceitos:
#
# 1) Minecraft/Fabric puro:   [14:02:11] [Server thread/INFO]: mensagem
# 2) Painel AMP (CubeCoders): o Minecraft real continua no formato (1), mas o
#    AMP intercala linhas suas, com colchetes no mesmo estilo porem sem nivel
#    de log (apenas um numero de worker) e as vezes sem "/" nenhum, alem de
#    espacos variaveis antes dos dois-pontos:
#      [05:04:47] [Minecraft:sh170 Info/48] : Server woken from sleep...
#      [00:00:00] [System Activity/19]   : Creating Backup: Scheduled Backup
#      [00:00:00] [Core Info] : Rollover from previous log file: ...
#    O chat tambem chega retransmitido pelo AMP, num thread com "Chat" no
#    nome, e SEM os sinais <> do vanilla:
#      [15:27:03] [Core:sh170 Chat/21]   : Jose_Ze: Pilantra
#
# O regex abaixo so separa timestamp / conteudo-dos-colchetes / resto da
# linha; quem decide o que e thread e o que e nivel de log e _split_thread_level.
LINE_RE = re.compile(r"^\[(\d{2}:\d{2}:\d{2})\]\s*\[([^\]]+)\]\s*:?\s*(.*)$")

LOG_LEVEL_WORDS = {"INFO", "WARN", "ERROR", "FATAL", "DEBUG", "TRACE"}

# arquivos rotacionados do Minecraft puro: 2024-06-10-1.log.gz / 2024-06-10-1.log
ROTATED_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d+)\.log(\.gz)?$")

# arquivos do painel AMP: AMPLOG_2026-11-23_00-00-00.log (nome antigo) ou
# AMPLOG_2026-11-23 00-00-00.log (formato real, com espaco antes da hora)
AMP_NAME_RE = re.compile(
    r"^AMPLOG_(\d{4}-\d{2}-\d{2})[ _]\d{2}-\d{2}-\d{2}\.log(\.gz)?$",
    re.IGNORECASE,
)

CHAT_RE = re.compile(r"^<([^>]+)>\s?(.*)$")                 # vanilla: <Jogador> msg
AMP_CHAT_RE = re.compile(r"^([^:]+): (.*)$")                  # AMP:     Jogador: msg
JOIN_RE = re.compile(r"^(.+?) joined the game$")
LEAVE_RE = re.compile(r"^(.+?) left the game$")
ADVANCEMENT_RE = re.compile(
    r"^(.+?) has (made the advancement|reached the goal|completed the challenge) \[(.+?)\]$"
)
STARTING_RE = re.compile(r"^Starting minecraft server version")
DONE_RE = re.compile(r"^Done \(([\d.]+)s\)! For help")
STOPPING_RE = re.compile(r"^Stopping (the )?server$")


def _split_thread_level(bracket_content: str) -> tuple[str, str]:
    """Separa o conteudo de um colchete em (thread, nivel).

    No Minecraft puro o colchete e sempre "Thread/NIVEL". No AMP, varias
    linhas do proprio painel usam "Nome/numero-do-worker" (sem nivel de log
    algum) ou nem tem "/" nenhum. So tratamos o que vem depois da ultima "/"
    como nivel se for de fato uma palavra de nivel conhecida; caso contrario
    devolvemos o conteudo inteiro como thread e assumimos nivel INFO, pra
    nunca confundir um ID de worker com ERROR/WARN/FATAL.
    """
    if "/" in bracket_content:
        thread, maybe_level = bracket_content.rsplit("/", 1)
        if maybe_level.strip().upper() in LOG_LEVEL_WORDS:
            return thread.strip(), maybe_level.strip().upper()
    return bracket_content.strip(), "INFO"

ADVANCEMENT_KIND_PT = {
    "made the advancement": "conquista",
    "reached the goal": "meta",
    "completed the challenge": "desafio",
}

# frases comuns de morte (lista pratica, nao exaustiva)
DEATH_HINTS = (
    " was slain by", " was shot by", " was killed by", " drowned",
    " fell from a high place", " fell off", " blew up", " was blown up",
    " burned to death", " went up in flames", " tried to swim in lava",
    " suffocated", " starved to death", " hit the ground too hard",
    " was pricked to death", " was squashed by", " withered away",
    " was struck by lightning", " froze to death", " experienced kinetic energy",
)


@dataclass
class Event:
    ts: datetime
    type: str            # chat | join | leave | advancement | death | error | server
    player: Optional[str] = None
    message: str = ""
    level: str = "INFO"   # INFO | WARN | ERROR | FATAL
    extra: dict = field(default_factory=dict)
    source_file: str = ""
    startup_batch: Optional[int] = None  # agrupa erros de uma mesma tentativa de boot

    def to_dict(self):
        d = asdict(self)
        d["ts"] = self.ts.isoformat()
        return d


@dataclass
class StartupAttempt:
    file: str
    batch: int
    start_ts: Optional[datetime]
    done_ts: Optional[datetime]
    success: bool
    seconds: Optional[float]
    problems: list

    def to_dict(self):
        return {
            "file": self.file,
            "batch": self.batch,
            "start_ts": self.start_ts.isoformat() if self.start_ts else None,
            "done_ts": self.done_ts.isoformat() if self.done_ts else None,
            "success": self.success,
            "seconds": self.seconds,
            "problem_count": len(self.problems),
            "problems": [p.to_dict() for p in self.problems],
        }


def _file_date_info(path: Path) -> tuple[date, Optional[str]]:
    """Descobre a data 'base' do arquivo e, quando precisou usar mtime, um aviso.

    A data vem sempre do nome (AMP ou rotacionado do vanilla). Somente
    `latest.log` e aceito sem data no nome; qualquer outro nome cai no mtime
    como estimativa e gera aviso, para nao esconder datas erradas.
    """
    m = AMP_NAME_RE.match(path.name)
    if m:
        return datetime.strptime(m.group(1), "%Y-%m-%d").date(), None
    m = ROTATED_NAME_RE.match(path.name)
    if m:
        return datetime.strptime(m.group(1), "%Y-%m-%d").date(), None
    fallback = datetime.fromtimestamp(path.stat().st_mtime).date()
    if path.name.lower() == "latest.log":
        return fallback, None
    return fallback, f"nome de arquivo sem data reconhecida: {path.name} (usando mtime)"


def _file_date(path: Path) -> date:
    """Descobre a data 'base' de um arquivo de log a partir do nome."""
    return _file_date_info(path)[0]


def _open_text(path: Path):
    # utf-8-sig descarta o BOM (\ufeff) que o AMP grava no inicio do
    # arquivo; em arquivos sem BOM se comporta como utf-8 normal.
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8-sig", errors="replace")
    return open(path, "rt", encoding="utf-8-sig", errors="replace")


def discover_log_files(logs_dir: Path) -> list[Path]:
    files = list(logs_dir.glob("*.log")) + list(logs_dir.glob("*.log.gz"))

    def sort_key(p: Path):
        try:
            d = _file_date(p)
        except Exception:
            d = date.min
        is_latest = 1 if p.name == "latest.log" else 0
        return (d, is_latest, p.name)

    return sorted(files, key=sort_key)


def _classify_message(thread: str, message: str):
    """Retorna (tipo, player, extra) a partir da mensagem ja sem timestamp/nivel.

    `thread` e usado so para reconhecer o chat retransmitido pelo AMP
    (threads com "Chat" no nome, mensagem "Jogador: texto" sem <>).
    """
    m = CHAT_RE.match(message)
    if m:
        return "chat", m.group(1), {"text": m.group(2)}

    if "chat" in thread.lower():
        m = AMP_CHAT_RE.match(message)
        if m:
            return "chat", m.group(1).strip(), {"text": m.group(2)}

    m = JOIN_RE.match(message)
    if m:
        return "join", m.group(1), {}

    m = LEAVE_RE.match(message)
    if m:
        return "leave", m.group(1), {}

    m = ADVANCEMENT_RE.match(message)
    if m:
        player, kind, name = m.groups()
        return "advancement", player, {
            "kind": ADVANCEMENT_KIND_PT.get(kind, kind),
            "name": name,
        }

    for hint in DEATH_HINTS:
        idx = message.find(hint)
        if idx > 0:
            player = message[:idx]
            # nomes de jogador no Minecraft nao tem espaco; evita falso
            # positivo pegando apenas a ultima "palavra" antes do hint
            if " " not in player and 1 <= len(player) <= 16:
                return "death", player, {"text": message}

    return None, None, {}


def parse_logs_with_stats(
    logs_dir: Path,
) -> tuple[list[Event], list[StartupAttempt], list[str], dict]:
    """Le todos os arquivos de log da pasta e retorna:
    - lista de eventos ordenada cronologicamente
    - lista de tentativas de inicializacao (boot) com seus problemas
    - lista de avisos do proprio parser (arquivos ilegiveis etc.)
    - estatisticas do parsing (ex.: eventos duplicados ignorados)
    """
    events: list[Event] = []
    startups: list[StartupAttempt] = []
    parser_warnings: list[str] = []
    seen_events: set[tuple] = set()
    seen_startups: set[tuple] = set()
    dup_count = 0

    def add_event(ev: Event) -> bool:
        """Adiciona o evento se ainda nao foi visto e diz se entrou.

        Arquivos rotacionados do AMP se sobrepoem em restarts, entao a mesma
        linha pode aparecer em dois arquivos. A chave e exatamente a
        identidade do evento; a primeira ocorrencia vence.
        """
        nonlocal dup_count
        key = (ev.ts, ev.type, ev.player, ev.message, ev.level)
        if key in seen_events:
            dup_count += 1
            return False
        seen_events.add(key)
        events.append(ev)
        return True

    for path in discover_log_files(logs_dir):
        try:
            base_date, date_warning = _file_date_info(path)
        except Exception as e:
            parser_warnings.append(f"Nao foi possivel determinar a data de {path.name}: {e}")
            continue
        if date_warning:
            parser_warnings.append(date_warning)

        current_boot: Optional[StartupAttempt] = None
        boot_counter = 0
        last_time: Optional[time] = None
        day_offset = 0  # incrementa se o relogio "voltar" (virada de meia-noite dentro do arquivo)
        unreadable = False

        try:
            with _open_text(path) as f:
                for raw_line in f:
                    raw_line = raw_line.rstrip("\n")
                    m = LINE_RE.match(raw_line)
                    if not m:
                        continue  # linha de continuacao (stack trace etc.) - ignorada no MVP

                    time_str, bracket_content, message = m.groups()
                    thread, level = _split_thread_level(bracket_content)
                    h, mi, s = (int(x) for x in time_str.split(":"))
                    t = time(h, mi, s)
                    if last_time is not None and t < last_time:
                        day_offset += 1
                    last_time = t

                    ts = datetime.combine(base_date + timedelta(days=day_offset), t)
                    level = level.upper()

                    # --- deteccao de boot (inicializacao) ---
                    if STARTING_RE.match(message):
                        boot_counter += 1
                        attempt = StartupAttempt(
                            file=path.name, batch=boot_counter, start_ts=ts,
                            done_ts=None, success=False, seconds=None, problems=[],
                        )
                        startup_key = (attempt.file, attempt.batch, attempt.start_ts)
                        if startup_key in seen_startups:
                            # defensivo: mesmo boot repetido nao entra duas vezes
                            current_boot = None
                        else:
                            seen_startups.add(startup_key)
                            startups.append(attempt)
                            current_boot = attempt
                    elif current_boot is not None:
                        dm = DONE_RE.match(message)
                        if dm:
                            current_boot.done_ts = ts
                            current_boot.success = True
                            current_boot.seconds = float(dm.group(1))
                            current_boot = None  # fecha a janela de boot

                    # --- evento de erro/aviso (sempre registrado) ---
                    if level in ("WARN", "ERROR", "FATAL"):
                        ev = Event(
                            ts=ts, type="error", player=None, message=message,
                            level=level, source_file=path.name,
                            startup_batch=current_boot.batch if current_boot else None,
                        )
                        if add_event(ev) and current_boot is not None:
                            current_boot.problems.append(ev)
                        continue

                    if STOPPING_RE.match(message):
                        add_event(Event(
                            ts=ts, type="server", player=None,
                            message="Servidor parado", level="INFO",
                            source_file=path.name,
                        ))
                        continue

                    if DONE_RE.match(message):
                        add_event(Event(
                            ts=ts, type="server", player=None,
                            message=f"Servidor iniciado ({message})", level="INFO",
                            source_file=path.name,
                        ))
                        continue

                    # --- classificacao de jogo (chat/join/leave/conquista/morte) ---
                    kind, player, extra = _classify_message(thread, message)
                    if kind:
                        add_event(Event(
                            ts=ts, type=kind, player=player, message=message,
                            level="INFO", extra=extra, source_file=path.name,
                        ))
        except Exception as e:
            unreadable = True
            parser_warnings.append(f"Erro ao ler {path.name}: {e}")

        if current_boot is not None and not unreadable:
            # arquivo acabou no meio de um boot: trata como falha (crash ou log cortado)
            current_boot.success = False

    if dup_count:
        parser_warnings.append(f"{dup_count} eventos duplicados ignorados")

    events.sort(key=lambda e: e.ts)
    stats = {"duplicate_events": dup_count}
    return events, startups, parser_warnings, stats


def parse_logs(logs_dir: Path) -> tuple[list[Event], list[StartupAttempt], list[str]]:
    """API publica: igual a parse_logs_with_stats, sem as estatisticas."""
    events, startups, parser_warnings, _stats = parse_logs_with_stats(logs_dir)
    return events, startups, parser_warnings


# ---------------------------------------------------------------------------
# Calculo de tempo de jogo
# ---------------------------------------------------------------------------

@dataclass
class Session:
    player: str
    start: datetime
    end: Optional[datetime]
    open_ended: bool = False

    @property
    def duration_seconds(self) -> float:
        end = self.end or self.start
        return max(0.0, (end - self.start).total_seconds())


def compute_sessions(events: list[Event]) -> list[Session]:
    """Casa eventos de join/leave em sessoes de jogo por jogador."""
    pending: dict[str, datetime] = {}
    sessions: list[Session] = []

    for ev in events:
        if ev.type == "join" and ev.player:
            # join duplicado sem leave anterior: fecha a sessao anterior no
            # instante deste novo join (evita perder o tempo ja contado)
            if ev.player in pending:
                sessions.append(Session(ev.player, pending[ev.player], ev.ts))
            pending[ev.player] = ev.ts
        elif ev.type == "leave" and ev.player:
            start = pending.pop(ev.player, None)
            if start is not None:
                sessions.append(Session(ev.player, start, ev.ts))
            # leave sem join correspondente (log comeca no meio de uma
            # sessao) -> ignorado no MVP, nao ha inicio conhecido

    # sessoes que nunca tiveram leave (jogador ainda online / servidor caiu)
    for player, start in pending.items():
        sessions.append(Session(player, start, None, open_ended=True))

    return sessions

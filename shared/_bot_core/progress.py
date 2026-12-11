"""Retro dino hurdle-jumping progress indicator, duration formatting, and token usage helpers."""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import unicodedata
from typing import Any, TextIO

_ANSI_RE = re.compile(r"\x1b\][^\x1b]*(?:\x1b\\|\x07)|\x1b\[[0-9;?]*[ -/]*[@-~]")

_RESET = "\x1b[0m"
_DIM = "\x1b[2m"
_CYAN = "\x1b[36m"
_GREEN = "\x1b[32m"
_RED = "\x1b[31m"
_BOLD_GREEN = "\x1b[1;32m"
_BOLD_YELLOW = "\x1b[1;33m"
_BOLD_CYAN = "\x1b[1;36m"
_BOLD_RED = "\x1b[1;31m"


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def display_width(text: str) -> int:
    """Return monospace terminal column width of *text*, ignoring ANSI escapes."""
    clean = _strip_ansi(text)
    total = 0
    for ch in clean:
        if unicodedata.category(ch) in ("Mn", "Cf"):
            continue
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            total += 2
        else:
            total += 1
    return total


def format_duration(seconds: float) -> str:
    """Format elapsed seconds concisely (e.g. '4.2s' or '1m05.3s')."""
    sec = max(0.0, float(seconds))
    if sec < 60.0:
        return f"{sec:.1f}s"
    mins = int(sec // 60)
    rem = sec - mins * 60.0
    return f"{mins}m{rem:04.1f}s"


def estimate_tokens(text: str) -> int:
    """Heuristically estimate token count (~1.5/CJK char + ~0.25/other char)."""
    if not text:
        return 0
    cjk = 0
    other = 0
    for ch in text:
        code = ord(ch)
        if (
            0x4E00 <= code <= 0x9FFF
            or 0x3000 <= code <= 0x303F
            or 0xFF00 <= code <= 0xFFEF
        ):
            cjk += 1
        else:
            other += 1
    return max(1, int(round(cjk * 1.5 + other / 4.0)))


def as_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def merge_token_usage(usages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Aggregate exact/estimated token usage dicts across multiple drafted views."""
    valid = [u for u in usages if isinstance(u, dict) and u]
    if not valid:
        return None
    inp = sum(as_int(u.get("input_tokens")) for u in valid)
    out = sum(as_int(u.get("output_tokens")) for u in valid)
    think = sum(as_int(u.get("thinking_tokens")) for u in valid)
    cache = sum(as_int(u.get("cache_read_tokens")) for u in valid)
    total = sum(as_int(u.get("total_tokens")) for u in valid) or (inp + out + think)
    if total <= 0 and inp <= 0 and out <= 0:
        return None
    cost = sum(float(u.get("cost_usd") or 0.0) for u in valid)
    merged: dict[str, Any] = {
        "input_tokens": inp,
        "output_tokens": out,
        "thinking_tokens": think,
        "cache_read_tokens": cache,
        "total_tokens": total,
        "estimated": any(bool(u.get("estimated")) for u in valid),
    }
    if cost > 0.0:
        merged["cost_usd"] = round(cost, 6)
    return merged


def format_token_usage(usage: dict[str, Any] | None) -> str:
    """Format token telemetry cleanly, preserving exact vs estimated distinction."""
    if not isinstance(usage, dict) or not usage:
        return ""
    inp = as_int(usage.get("input_tokens"))
    out = as_int(usage.get("output_tokens"))
    think = as_int(usage.get("thinking_tokens"))
    cache = as_int(usage.get("cache_read_tokens"))
    total = as_int(usage.get("total_tokens")) or (inp + out + think)
    if total <= 0 and inp <= 0 and out <= 0:
        return ""
    if usage.get("estimated"):
        return f"Tokens ~{total:,} (估算: in ~{inp:,} / out ~{out:,})"
    extras: list[str] = []
    if think > 0:
        extras.append(f"think {think:,}")
    if cache > 0:
        extras.append(f"cache {cache:,}")
    cost = float(usage.get("cost_usd") or 0.0)
    if cost > 0.0:
        extras.append(f"${cost:.4f}")
    tail = (" · " + " · ".join(extras)) if extras else ""
    return f"Tokens {total:,} (in {inp:,} / out {out:,}{tail})"


def _place_text(
    buf: list[tuple[str, str]],
    col: int,
    text: str,
    ansi: str = "",
) -> None:
    """Overlay *text* starting at display column *col* onto *buf* (1-cell slots).

    Full-width characters occupy 2 slots (rendered char followed by empty sentinel "").
    """
    pos = col
    width = len(buf)
    for ch in text:
        if unicodedata.category(ch) in ("Mn", "Cf"):
            continue
        w = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if pos < 0:
            pos += w
            continue
        if pos + w > width:
            break
        if w == 2:
            if pos > 0 and buf[pos][0] == "":
                buf[pos - 1] = (" ", "")
            buf[pos] = (ch, ansi)
            buf[pos + 1] = ("", "")
        else:
            if buf[pos][0] == "" and pos > 0:
                buf[pos - 1] = (" ", "")
            if pos + 1 < width and display_width(buf[pos][0]) == 2:
                buf[pos + 1] = (" ", "")
            buf[pos] = (ch, ansi)
        pos += w


def _render_cells(buf: list[tuple[str, str]], *, color: bool) -> str:
    parts: list[str] = []
    cur_ansi = ""
    for ch, ansi in buf:
        if ch == "":
            continue
        eff = ansi if color else ""
        if eff != cur_ansi:
            if cur_ansi:
                parts.append(_RESET)
            if eff:
                parts.append(eff)
            cur_ansi = eff
        parts.append(ch)
    if cur_ansi:
        parts.append(_RESET)
    return "".join(parts).rstrip()


def _track_geometry(n_stages: int) -> tuple[list[int], int, int]:
    """Return (hurdle_centers, flag_col, track_width) strictly <= 72 display columns."""
    n = max(1, int(n_stages))
    if n == 1:
        return [26], 48, 54
    if n == 2:
        return [18, 42], 58, 64
    if n == 3:
        return [14, 34, 54], 66, 70
    centers = [10 + i * 10 for i in range(n)]
    flag_col = min(69, centers[-1] + 8)
    width = min(72, flag_col + 5)
    return centers, flag_col, width


class HurdleProgress:
    """Retro dino hurdle-jumping progress bar with stage timings & token telemetry."""

    def __init__(
        self,
        title: str,
        stages: list[tuple[str, str]],
        *,
        stream: TextIO | None = None,
        animate: bool | None = None,
        color: bool = True,
        enabled: bool = True,
        fps: float = 10.0,
    ) -> None:
        self.title = title
        self.stages = list(stages) or [("run", "1.执行")]
        self.stream: TextIO = sys.stderr if stream is None else stream
        self.enabled = bool(enabled)
        self.color = bool(color)
        self.fps = max(2.0, float(fps))
        if animate is None:
            no_anim = os.environ.get("BOT_NO_ANIM", "").strip().lower() in ("1", "true", "yes")
            self.animate = (
                self.enabled
                and bool(getattr(self.stream, "isatty", lambda: False)())
                and self.color
                and os.environ.get("NO_COLOR") is None
                and os.environ.get("TERM") != "dumb"
                and not no_anim
            )
        else:
            self.animate = bool(animate) and self.enabled

        self.hurdle_centers, self.flag_col, self.track_width = _track_geometry(len(self.stages))
        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._drawn_lines = 0
        self._cursor_hidden = False
        self._finished = False

        now = time.monotonic()
        self._start_t = now
        self._tick = 0
        self._active_idx: int | None = None
        self._detail = ""
        self._jump_x: int | None = None
        self._jump_y = 0
        self._dino_x = 2
        self._statuses = ["pending"] * len(self.stages)
        self._stage_starts: list[float | None] = [None] * len(self.stages)
        self._stage_durations: list[float | None] = [None] * len(self.stages)

    def __enter__(self) -> HurdleProgress:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if not self._finished:
            self.finish(failed=exc_type is not None)
        return False

    def _runway_x_for_tick(self, stage_idx: int, tick: int) -> int:
        left_bound = 2 if stage_idx == 0 else (self.hurdle_centers[stage_idx - 1] + 3)
        right_bound = max(left_bound, self.hurdle_centers[stage_idx] - 7)
        span = right_bound - left_bound
        if span <= 0:
            return left_bound
        cycle = 2 * span
        pos = tick % cycle
        offset = pos if pos <= span else (cycle - pos)
        return left_bound + offset

    def _stage_elapsed(self, idx: int, now: float) -> float | None:
        if self._stage_durations[idx] is not None:
            return self._stage_durations[idx]
        if self._statuses[idx] == "running" and self._stage_starts[idx] is not None:
            return max(0.0, now - self._stage_starts[idx])
        return None

    def _caption_for_stage(self, idx: int, now: float, *, compact: bool) -> tuple[str, str]:
        _, label = self.stages[idx]
        st = self._statuses[idx]
        dur = self._stage_elapsed(idx, now)
        if st == "done":
            sym, ansi = "✓", _GREEN
        elif st == "running":
            sym, ansi = "▸", _BOLD_YELLOW
        elif st == "skipped":
            sym, ansi = "-", _CYAN
        elif st == "failed":
            sym, ansi = "✗", _RED
        else:
            sym, ansi = "○", _DIM

        if compact:
            short_lbl = label.split(".", 1)[-1]
            dur_txt = f"{int(round(dur))}s" if dur is not None else ""
            text = f"{sym}{short_lbl}{dur_txt}"
        else:
            dur_txt = f" {format_duration(dur)}" if dur is not None else ""
            text = f"{sym}{label}{dur_txt}"
        return text, ansi

    def _render_captions_line(self, now: float) -> str:
        n = len(self.stages)
        compact = n >= 4
        buf = [(" ", "") for _ in range(self.track_width)]
        for i, center in enumerate(self.hurdle_centers):
            cap, ansi = self._caption_for_stage(i, now, compact=compact)
            w = display_width(cap)
            min_col = 0 if i == 0 else ((self.hurdle_centers[i - 1] + center) // 2 + 1)
            max_end = self.track_width if i == n - 1 else ((center + self.hurdle_centers[i + 1]) // 2)
            col = center - (w // 2)
            col = max(min_col, min(col, max_end - w))
            if col >= 0:
                _place_text(buf, col, cap, ansi)
        return _render_cells(buf, color=self.color)

    def _draw_hurdle(
        self,
        buf: list[tuple[str, str]],
        center: int,
        status: str,
    ) -> None:
        if status == "done":
            gly, ansi = "|✓|", _BOLD_GREEN
        elif status == "running":
            gly, ansi = "|#|", _BOLD_YELLOW
        elif status == "skipped":
            gly, ansi = "|-|", _CYAN
        elif status == "failed":
            gly, ansi = "|x|", _BOLD_RED
        else:
            gly, ansi = "| |", _DIM
        _place_text(buf, center - 1, gly, ansi)

    def render_frame(self, *, now: float | None = None) -> list[str]:
        """Render the 6-line retro dino hurdle frame (max width <= 72 cols)."""
        cur_t = time.monotonic() if now is None else now
        with self._lock:
            total_elapsed = max(0.0, cur_t - self._start_t)
            detail = self._detail or "准备中..."
            tick = self._tick
            jump_x = self._jump_x
            jump_y = self._jump_y
            dino_x = self._dino_x
            if jump_x is not None:
                dx = jump_x
                jy = jump_y
            else:
                dx = dino_x
                jy = 0

            header_plain = f"▸ [{self.title}] {format_duration(total_elapsed)} · {detail}"
            if self.color:
                header = f"{_BOLD_YELLOW}▸{_RESET} {_BOLD_CYAN}[{self.title}]{_RESET} {format_duration(total_elapsed)} · {detail}"
            else:
                header = header_plain

            air_buf = [(" ", "") for _ in range(self.track_width)]
            upper_buf = [(" ", "") for _ in range(self.track_width)]
            ground_buf = [(" ", "") for _ in range(self.track_width)]
            floor_buf = [("─", _DIM) for _ in range(self.track_width)]

            # Floor markers & ground hurdles
            for i, center in enumerate(self.hurdle_centers):
                self._draw_hurdle(ground_buf, center, self._statuses[i])
                _place_text(floor_buf, center - 1, "┴─┴", _DIM)

            # Mario flagpole at finish line
            _place_text(upper_buf, self.flag_col, "|", _BOLD_YELLOW)
            _place_text(upper_buf, self.flag_col + 1, ">", _BOLD_RED)
            _place_text(ground_buf, self.flag_col, "||", _BOLD_YELLOW)
            _place_text(floor_buf, self.flag_col, "┴┴", _DIM)

            # Retro dino sprite
            dino_head = "o_>"
            if jy >= 1:
                _place_text(air_buf, dx + 2, dino_head, _BOLD_GREEN)
                _place_text(upper_buf, dx, "\\_/^^", _BOLD_GREEN)
            else:
                legs = "\\_/|/" if (tick % 2 == 0) else "\\_/|\\"
                _place_text(upper_buf, dx + 2, dino_head, _BOLD_GREEN)
                _place_text(ground_buf, dx, legs, _BOLD_GREEN)

            return [
                header,
                _render_cells(air_buf, color=self.color),
                _render_cells(upper_buf, color=self.color),
                _render_cells(ground_buf, color=self.color),
                _render_cells(floor_buf, color=self.color),
                self._render_captions_line(cur_t),
            ]

    def render_final(
        self,
        *,
        usage: dict[str, Any] | None = None,
        backend: str = "",
        failed: bool = False,
        now: float | None = None,
    ) -> list[str]:
        """Render the compact 3-line completion summary (victory track + timings + tokens)."""
        cur_t = time.monotonic() if now is None else now
        with self._lock:
            total_elapsed = max(0.0, cur_t - self._start_t)
            track_buf = [("─", _DIM) for _ in range(self.track_width)]
            for i, center in enumerate(self.hurdle_centers):
                st = self._statuses[i]
                if st not in ("done", "skipped", "failed"):
                    st = "failed" if failed else "done"
                    self._statuses[i] = st
                self._draw_hurdle(track_buf, center, st)
            _place_text(track_buf, self.flag_col, "|", _BOLD_YELLOW)
            _place_text(track_buf, self.flag_col + 1, ">", _BOLD_RED)
            dino_pose = "x_>" if failed else "o_>"
            dino_ansi = _BOLD_RED if failed else _BOLD_GREEN
            _place_text(track_buf, max(0, self.flag_col - 4), dino_pose, dino_ansi)

            captions_line = self._render_captions_line(cur_t)

            sym = "✗" if failed else "✓"
            usage_txt = format_token_usage(usage)
            parts = [f"总耗时 {format_duration(total_elapsed)}"]
            if usage_txt:
                parts.append(usage_txt)
            if backend:
                parts.append(backend)
            stats_line_plain = f"{sym} [{self.title}] " + " · ".join(parts)
            if self.color:
                sym_c = f"{_BOLD_RED}✗{_RESET}" if failed else f"{_BOLD_GREEN}✓{_RESET}"
                stats_line = f"{sym_c} {_BOLD_CYAN}[{self.title}]{_RESET} " + " · ".join(parts)
            else:
                stats_line = stats_line_plain

            return [
                _render_cells(track_buf, color=self.color),
                captions_line,
                stats_line,
            ]

    def _emit_frame(self, lines: list[str]) -> None:
        if not self.animate:
            return
        with self._io_lock:
            buf: list[str] = []
            if not self._cursor_hidden:
                buf.append("\x1b[?25l")
                self._cursor_hidden = True
            if self._drawn_lines > 0:
                buf.append(f"\x1b[{self._drawn_lines}A")
            for ln in lines:
                buf.append(f"\x1b[2K{ln}\n")
            self.stream.write("".join(buf))
            self.stream.flush()
            self._drawn_lines = len(lines)

    def _ticker_loop(self) -> None:
        interval = 1.0 / self.fps
        while not self._stop_evt.wait(interval):
            with self._lock:
                if self._finished:
                    break
                self._tick += 1
                if self._active_idx is not None and self._jump_x is None:
                    self._dino_x = self._runway_x_for_tick(self._active_idx, self._tick)
            self._emit_frame(self.render_frame())

    def start_stage(self, index: int, detail: str = "") -> None:
        if not self.enabled or index < 0 or index >= len(self.stages):
            return
        now = time.monotonic()
        with self._lock:
            self._active_idx = index
            self._statuses[index] = "running"
            if self._stage_starts[index] is None:
                self._stage_starts[index] = now
            self._stage_durations[index] = None
            self._jump_x = None
            self._jump_y = 0
            self._dino_x = self._runway_x_for_tick(index, self._tick)
            if detail:
                self._detail = detail
        if self.animate:
            self._emit_frame(self.render_frame(now=now))
            if self._thread is None or not self._thread.is_alive():
                self._stop_evt.clear()
                self._thread = threading.Thread(target=self._ticker_loop, daemon=True)
                self._thread.start()

    def update_detail(self, detail: str) -> None:
        with self._lock:
            self._detail = detail

    def complete_stage(self, index: int, *, status: str = "done", detail: str = "") -> None:
        if not self.enabled or index < 0 or index >= len(self.stages):
            return
        now = time.monotonic()
        with self._lock:
            started = self._stage_starts[index]
            if started is not None and self._stage_durations[index] is None:
                self._stage_durations[index] = max(0.0, now - started)
            self._statuses[index] = status
            if detail:
                self._detail = detail
            center = self.hurdle_centers[index]
            next_x = center + 3 if index + 1 < len(self.stages) else max(0, self.flag_col - 4)

        if self.animate and status in ("done", "skipped"):
            jump_frames = (
                (max(0, center - 4), 1),
                (max(0, center - 1), 1),
                (min(self.track_width - 5, center + 1), 1),
                (min(self.track_width - 5, next_x), 0),
            )
            for jx, jy in jump_frames:
                if self._finished:
                    break
                with self._lock:
                    self._jump_x = jx
                    self._jump_y = jy
                    self._tick += 1
                self._emit_frame(self.render_frame())
                time.sleep(0.06)
        with self._lock:
            self._jump_x = None
            self._jump_y = 0
            self._dino_x = min(max(0, self.track_width - 5), next_x)
            if self._active_idx == index:
                self._active_idx = None

    def finish(
        self,
        *,
        usage: dict[str, Any] | None = None,
        backend: str = "",
        failed: bool = False,
    ) -> None:
        if self._finished:
            return
        now = time.monotonic()
        with self._lock:
            self._finished = True
            for i in range(len(self.stages)):
                if self._statuses[i] == "running":
                    if self._stage_starts[i] is not None and self._stage_durations[i] is None:
                        self._stage_durations[i] = max(0.0, now - self._stage_starts[i])
                    self._statuses[i] = "failed" if failed else "done"
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)

        if not self.enabled:
            return

        if self.animate:
            with self._io_lock:
                try:
                    final_lines = self.render_final(usage=usage, backend=backend, failed=failed, now=now)
                    buf: list[str] = []
                    if self._drawn_lines > 0:
                        buf.append(f"\x1b[{self._drawn_lines}A")
                    for ln in final_lines:
                        buf.append(f"\x1b[2K{ln}\n")
                    extra = self._drawn_lines - len(final_lines)
                    if extra > 0:
                        for _ in range(extra):
                            buf.append("\x1b[2K\n")
                        buf.append(f"\x1b[{extra}A")
                    self.stream.write("".join(buf))
                    self.stream.flush()
                finally:
                    if self._cursor_hidden:
                        self.stream.write("\x1b[?25h")
                        self.stream.flush()
                        self._cursor_hidden = False
                    self._drawn_lines = 0
            return

        # Plain / non-TTY fallback: one clean summary line with no ANSI escapes
        with self._lock:
            total_elapsed = max(0.0, now - self._start_t)
            stage_parts: list[str] = []
            for i, (_, label) in enumerate(self.stages):
                short_lbl = label.split(".", 1)[-1]
                dur = self._stage_durations[i]
                if self._statuses[i] == "skipped":
                    stage_parts.append(f"{short_lbl}(跳过)")
                elif dur is not None:
                    stage_parts.append(f"{short_lbl} {format_duration(dur)}")
                else:
                    stage_parts.append(short_lbl)
        sym = "✗" if failed else "✓"
        tail_parts = [f"总耗时 {format_duration(total_elapsed)}"]
        usage_txt = format_token_usage(usage)
        if usage_txt:
            tail_parts.append(usage_txt)
        if backend:
            tail_parts.append(backend)
        line = f"{sym} [{self.title}] {' · '.join(stage_parts)} | {' · '.join(tail_parts)}\n"
        self.stream.write(_strip_ansi(line))
        self.stream.flush()

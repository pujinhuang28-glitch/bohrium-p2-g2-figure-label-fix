#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""g2_core.py - shared library for figure-label-fix-bilingual (G2).

Standard library only. Pillow is optional and only used to widen image pixel
diffing (PNG/JPEG/WebP); every core function degrades gracefully without it.

Main areas
----------
1. case.json / task.md tolerant parsing (labels, glossary, language, fonts,
   layout constraints, output contract);
2. text proofreading helpers (representation of Greek letters, sub/superscripts,
   LaTeX-style markup, unit/language lint -- advisory only, never rewrites the
   case-given text);
3. deterministic line-break / font-scale / placement estimation (an estimate,
   clearly labelled as such; rendered by the image model, not by this library);
4. image header parsing, stdlib PNG decoder and pixel diff;
5. output_contract field mapping and result.json assembly helpers;
6. `python g2_core.py --self-test`.
"""
from __future__ import annotations

import argparse
import csv
import datetime as _dt
import hashlib
import io
import json
import math
import os
import platform
import re
import shutil
import struct
import sys
import tempfile
import unicodedata
import zlib
from pathlib import Path

VERSION = "1.0.0"
SKILL_NAME = "figure-label-fix-bilingual"
DEFAULT_MAX_EM = 30.0
DEFAULT_MIN_SCALE = 0.80
LINE_HEIGHT_EM = 1.22
EPS = 1e-6

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".svg"}
DOC_EXTS = {".md", ".txt", ".json", ".yaml", ".yml", ".csv"}
PNG_SIG = b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def now_utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_key(k) -> str:
    """Normalise a dict key: lower-case, strip spaces / underscores / hyphens."""
    return re.sub(r"[\s_\-]+", "", str(k).strip().lower())


def read_text(path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        try:
            return Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            return None


def write_text(path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def write_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def as_str(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return v
    return None


def safe_float(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def unique(items):
    out = []
    seen = set()
    for x in items:
        k = json.dumps(x, ensure_ascii=False, sort_keys=True) if isinstance(x, (dict, list)) else str(x)
        if k not in seen:
            seen.add(k)
            out.append(x)
    return out


def rel_to(path, base) -> str:
    try:
        return Path(path).resolve().relative_to(Path(base).resolve()).as_posix()
    except Exception:
        return str(path)


# ---------------------------------------------------------------------------
# language handling
# ---------------------------------------------------------------------------

_BILINGUAL_RE = re.compile(
    r"(中英|双语|雙語|bilingual|\bboth\b|zh\s*[-_/+&]\s*en|en\s*[-_/+&]\s*zh|"
    r"chinese\s*(?:and|&|\+|/)\s*english|english\s*(?:and|&|\+|/)\s*chinese|"
    r"中文\s*[+＋/、和与及]\s*英文|英文\s*[+＋/、和与及]\s*中文)",
    re.I,
)
_ZH_RE = re.compile(r"(?<![a-z])(?:zh|zho|chi|cn|chinese|mandarin)(?![a-z])|中文|汉语|漢語", re.I)
_EN_RE = re.compile(r"(?<![a-z])(?:en|eng|english)(?![a-z])|英文|英语|英語", re.I)


def language_set_from_value(v) -> set:
    """Best-effort extraction of {'zh','en'} from an arbitrary JSON value."""
    if v is None or isinstance(v, bool) or isinstance(v, (int, float)):
        return set()
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return set()
        if _BILINGUAL_RE.search(s):
            return {"zh", "en"}
        out = set()
        if _ZH_RE.search(s):
            out.add("zh")
        if _EN_RE.search(s):
            out.add("en")
        return out
    if isinstance(v, dict):
        out = set()
        for k, x in v.items():
            if x is False or x is None:
                continue
            kl = language_set_from_value(str(k))
            if kl:
                out |= kl
                if isinstance(x, (str, list, tuple, dict)):
                    out |= language_set_from_value(x)
            else:
                out |= language_set_from_value(x)
        return out
    if isinstance(v, (list, tuple, set)):
        out = set()
        for x in v:
            out |= language_set_from_value(x)
        return out
    return set()


def mode_from_languages(langs) -> str | None:
    s = set(langs)
    if s == {"zh", "en"}:
        return "bilingual"
    if s == {"zh"}:
        return "zh"
    if s == {"en"}:
        return "en"
    return None


def mode_label(mode: str) -> str:
    return {
        "zh": "Chinese only",
        "en": "English only",
        "bilingual": "Bilingual (Chinese + English)",
        "single": "Single case-given text (keep the existing language version)",
    }.get(mode, "Unresolved")


_LANG_STRONG_LINE_RE = [
    re.compile(r"(?:输出|目标|生成|最终|交付|结果|要求)?\s*语言(?:版本)?\s*[:：]\s*(?P<v>[^\n。；;]+)"),
    re.compile(r"(?:output|target|required|final|result|desired)\s+language(?:\s+version)?\s*[:：]\s*(?P<v>[^\n.;]+)", re.I),
    re.compile(r"(?:language|locale)(?:\s+version)?\s*[:：]\s*(?P<v>[^\n.;]+)", re.I),
    re.compile(r"^\s*[-*]\s*(?:语言|language|locale|输出语言|目标语言)[^\n:：]*[:：]\s*(?P<v>[^\n]+)", re.I | re.M),
]
_LANG_PROSE_RE = [
    re.compile(r"(?:仅|只)(?:需|要)?(?:输出|提供|生成|保留|做|制作)?\s*(英文|英语|中文)(?:版|版本)?"),
    re.compile(r"\b(english|chinese)[- ]only\b", re.I),
    re.compile(r"(?:输出|生成|制作|提供|交付|给出|做成|改为|转为|制成|绘制|采用|使用)[^\n。；;]{0,20}?(中英双语|双语|英文|英语|中文)(?:版本|版)?"),
    re.compile(r"(?:中英双语|双语)(?:版本|版)"),
    re.compile(r"(英文|英语|中文)(?:版本|版)"),
    re.compile(r"\b(?:output|produce|generate|create|deliver|render|provide)\b[^.\n]{0,40}?\b(english|chinese|bilingual)\b(?:\s+(?:only|version))?", re.I),
    re.compile(r"\b(?:english|chinese|bilingual)\s+(?:version|only)\b", re.I),
    re.compile(r"\b(?:must|should|needs?\s+to)\s+be\s+(?:in\s+|rendered\s+in\s+|written\s+in\s+)?(chinese|english|bilingual)\b", re.I),
    re.compile(r"\b(?:in|into)\s+(chinese|english|bilingual)\s+(?:only|version|language)\b", re.I),
    re.compile(r"(?:需|必须|应当|应)\s*(?:为|是|使用|采用)?\s*(中英双语|双语|中文|英文|英语)(?:版|版本)?"),
]
_AMBIG_OPTION_RE = re.compile(
    r"(中文|英文|双语|英语)[、,，/或]\s*(中文|英文|双语|英语)"
    r"|\b(?:chinese|english|bilingual)\b\s*[/、,，&+]\s*\b(?:chinese|english|bilingual)\b"
    r"|\b(?:chinese|english)\s+(?:or|and)\s+(?:chinese|english|bilingual)\b",
    re.I,
)


def detect_language_from_task(text: str | None) -> dict:
    """Detect the required output language from task.md prose.

    Returns {'mode': mode|None, 'evidence': [...], 'conflict': bool, 'source': 'task.md'}.
    Only explicit language statements are used; ambiguous text yields mode=None.
    """
    res = {"mode": None, "evidence": [], "conflict": False, "source": "task.md"}
    if not text:
        return res
    lines = text.splitlines()
    hits = []
    for i, line in enumerate(lines, 1):
        for rx in _LANG_STRONG_LINE_RE:
            for m in rx.finditer(line):
                val = m.group("v").strip()
                langs = language_set_from_value(val)
                mode = mode_from_languages(langs)
                if mode:
                    hits.append({"line": i, "text": line.strip()[:200], "mode": mode, "matched": m.group(0).strip()[:120], "kind": "explicit"})
    if not hits:
        for i, line in enumerate(lines, 1):
            # a line that lists alternatives ("中文、英文或双语") is not a requirement
            if _AMBIG_OPTION_RE.search(line):
                continue
            line_hits = []
            for rx in _LANG_PROSE_RE:
                for m in rx.finditer(line):
                    val = m.group(0)
                    mode = mode_from_languages(language_set_from_value(val))
                    if mode:
                        line_hits.append({"line": i, "text": line.strip()[:200], "mode": mode,
                                          "matched": val.strip()[:120], "kind": "prose"})
            if len({h["mode"] for h in line_hits}) == 1:
                hits.append(line_hits[0])
    hits = unique(hits)
    res["evidence"] = hits
    modes = {h["mode"] for h in hits}
    if len(modes) == 1:
        res["mode"] = next(iter(modes))
    elif len(modes) > 1:
        res["conflict"] = True
    return res


# ---------------------------------------------------------------------------
# rich-text notation (Greek, sub/superscript, simple LaTeX)
# ---------------------------------------------------------------------------

_SUP_MAP = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "−": "⁻", "=": "⁼", "(": "⁽", ")": "⁾",
    "a": "ᵃ", "b": "ᵇ", "c": "ᶜ", "d": "ᵈ", "e": "ᵉ", "f": "ᶠ", "g": "ᵍ", "h": "ʰ", "i": "ⁱ", "j": "ʲ",
    "k": "ᵏ", "l": "ˡ", "m": "ᵐ", "n": "ⁿ", "o": "ᵒ", "p": "ᵖ", "r": "ʳ", "s": "ˢ", "t": "ᵗ", "u": "ᵘ",
    "v": "ᵛ", "w": "ʷ", "x": "ˣ", "y": "ʸ", "z": "ᶻ",
    "A": "ᴬ", "B": "ᴮ", "D": "ᴰ", "E": "ᴱ", "G": "ᴳ", "H": "ᴴ", "I": "ᴵ", "J": "ᴶ", "K": "ᴷ", "L": "ᴸ",
    "M": "ᴹ", "N": "ᴺ", "O": "ᴼ", "P": "ᴾ", "R": "ᴿ", "T": "ᵀ", "U": "ᵁ", "V": "ⱽ", "W": "ᵂ",
}
_SUB_MAP = {
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    "+": "₊", "-": "₋", "−": "₋", "=": "₌", "(": "₍", ")": "₎",
    "a": "ₐ", "e": "ₑ", "h": "ₕ", "i": "ᵢ", "j": "ⱼ", "k": "ₖ", "l": "ₗ", "m": "ₘ", "n": "ₙ",
    "o": "ₒ", "p": "ₚ", "r": "ᵣ", "s": "ₛ", "t": "ₜ", "u": "ᵤ", "v": "ᵥ", "x": "ₓ",
}
_GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ",
    "mu": "μ", "nu": "ν", "xi": "ξ", "omicron": "ο", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ",
    "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
_SYMBOLS = {
    "times": "×", "cdot": "·", "pm": "±", "mp": "∓", "circ": "°", "degree": "°", "approx": "≈",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠", "infty": "∞", "to": "→",
    "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔", "rightleftharpoons": "⇌",
    "sim": "∼", "propto": "∝", "partial": "∂", "nabla": "∇", "sum": "∑", "prod": "∏",
    "int": "∫", "sqrt": "√", "AA": "Å", "angstrom": "Å", "percent": "%", "euro": "€",
}


def _map_script(content: str, sup: bool):
    table = _SUP_MAP if sup else _SUB_MAP
    out = []
    for ch in content:
        if ch in table:
            out.append(table[ch])
        elif ch.isspace():
            out.append(" ")
        else:
            return None
    return "".join(out)


def _convert_latex_segment(seg: str, hints: list):
    """Convert one $...$ LaTeX segment; returns best-effort Unicode text."""
    s = seg
    # spacing commands
    s = s.replace(r"\,", "").replace(r"\!", "").replace(r"\;", " ").replace(r"\ ", " ").replace(r"\quad", " ").replace(r"\qquad", "  ")
    s = s.replace(r"\left", "").replace(r"\right", "")
    # unwrap \mathrm{...} & friends (up to 4 rounds, innermost first)
    unwrap_re = re.compile(r"\\(?:mathrm|mathit|mathbf|mathsf|mathtt|text|textrm|textbf|textit|operatorname|rm|it|bf)\s*\{([^{}]*)\}")
    for _ in range(4):
        new = unwrap_re.sub(r"\1", s)
        if new == s:
            break
        s = new
    # \frac{a}{b} -> a/b
    for _ in range(4):
        new = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"\1/\2", s)
        if new == s:
            break
        s = new
    # \sqrt{x} -> sqrt(x)
    s = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"√(\1)", s)
    # command names
    def cmd_repl(m):
        name = m.group(1)
        if name in _GREEK:
            return _GREEK[name]
        if name in _SYMBOLS:
            return _SYMBOLS[name]
        hints.append("LaTeX command \\%s must be rendered as mathematical notation, not as literal text" % name)
        return m.group(0)
    s = re.sub(r"\\([A-Za-z]+)", cmd_repl, s)
    # ^{...} / _{...}
    def script_repl(m):
        op, content = m.group(1), m.group(2)
        mapped = _map_script(content, op == "^")
        if mapped is not None:
            hints.append(("superscript" if op == "^" else "subscript") + " '%s'" % content)
            return mapped
        hints.append(("superscript" if op == "^" else "subscript") + " '%s' (render as typography, not literal characters)" % content)
        return m.group(0)
    s = re.sub(r"([_^])\{([^{}]*)\}", script_repl, s)
    # unbraced ^x / _x (single alphanumeric or sign)
    def small_script_repl(m):
        op, content = m.group(1), m.group(2)
        mapped = _map_script(content, op == "^")
        if mapped is not None:
            hints.append(("superscript" if op == "^" else "subscript") + " '%s'" % content)
            return mapped
        return m.group(0)
    s = re.sub(r"([_^])([A-Za-z0-9+\-−])", small_script_repl, s)
    s = s.replace("{", "").replace("}", "")
    return s


def convert_markup(text: str | None) -> dict:
    """Best-effort conversion of explicit markup to renderable Unicode.

    The case-given string is never modified in place; this returns a derived
    'display' string plus hints. Sub/superscripts are converted only when every
    character has a Unicode equivalent; otherwise the fragment is left as
    markup and a hint tells the image model how to render it.
    """
    out = {"display": text, "changed": False, "hints": [], "notation": []}
    if text is None:
        return out
    original = text
    s = text
    hints = []
    notation = []

    # 1. $...$ LaTeX segments
    if "$" in s:
        parts = []
        pos = 0
        for m in re.finditer(r"\$([^$]+)\$", s):
            parts.append(s[pos:m.start()])
            parts.append(_convert_latex_segment(m.group(1), hints))
            pos = m.end()
        parts.append(s[pos:])
        s = "".join(parts)
        notation.append("latex")

    # 2. HTML <sub>/<sup>
    def tag_repl(m):
        tag, content = m.group(1), m.group(2)
        mapped = _map_script(content, tag == "sup")
        if mapped is not None:
            hints.append(("superscript" if tag == "sup" else "subscript") + " '%s'" % content)
            notation.append("superscript" if tag == "sup" else "subscript")
            return mapped
        hints.append(("superscript" if tag == "sup" else "subscript") + " '%s' (render as typography, not literal characters)" % content)
        return m.group(0)
    s = re.sub(r"<(sub|sup)>(.*?)</\1>", tag_repl, s, flags=re.I | re.S)

    # 3. braced _{...} / ^{...}
    def brace_repl(m):
        op, content = m.group(1), m.group(2)
        mapped = _map_script(content, op == "^")
        if mapped is not None:
            hints.append(("superscript" if op == "^" else "subscript") + " '%s'" % content)
            notation.append("superscript" if op == "^" else "subscript")
            return mapped
        hints.append(("superscript" if op == "^" else "subscript") + " '%s' (render as typography, not literal characters)" % content)
        return m.group(0)
    s = re.sub(r"([_^])\{([^{}]*)\}", brace_repl, s)

    # 4. unbraced x_2 / cm^-1 etc. (digits or sign only, to avoid identifiers)
    def simple_repl(m):
        op, content = m.group(1), m.group(2)
        mapped = _map_script(content, op == "^")
        if mapped is not None:
            hints.append(("superscript" if op == "^" else "subscript") + " '%s'" % content)
            notation.append("superscript" if op == "^" else "subscript")
            return mapped
        return m.group(0)
    s = re.sub(r"([_^])((?:\d+)|(?:[+\-−]))", simple_repl, s)

    if "$" in s:
        hints.append("LaTeX delimiters could not be fully converted; render the mathematical notation, never print '$', '_{...}' or '^{...}' literally")
    if re.search(r"</?(?:sub|sup)>", s, re.I):
        hints.append("HTML sub/sup tags remain; render them as typography, never print the tags")
    if re.search(r"[_^]\{", s):
        hints.append("braced sub/superscript markup remains; render it as typography, never print '_', '^', '{', '}' literally")

    hints = unique(hints)
    notation = unique(notation)
    out.update({"display": s, "changed": s != original, "hints": hints, "notation": notation})
    return out


# ---------------------------------------------------------------------------
# lint (advisory only -- never alters case-given text)
# ---------------------------------------------------------------------------

_UNIT_ADVISORY_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d+(?:\.\d+)?)"
    r"(mg|kg|µg|μg|ng|mL|ml|µL|μL|L|mmol|µmol|μmol|mol|nmol|nm|µm|μm|mm|cm|km|min|sec|rpm|kPa|MPa|Pa|kHz|MHz|GHz|Hz|eV|keV|MeV|kDa|Da|mM|µM|μM)"
    r"(?![A-Za-z0-9])"
)
_UG_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?\s?ug(?![A-Za-z0-9])")
_BRACKET_PAIRS = [("(", ")"), ("[", "]"), ("{", "}"), ("（", "）"), ("【", "】"), ("「", "」"), ("《", "》")]
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def has_cjk(s: str | None) -> bool:
    if not s:
        return False
    for ch in s:
        o = ord(ch)
        if (0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF
                or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF):
            return True
    return False


def cjk_ideograph_count(s: str | None) -> int:
    if not s:
        return 0
    n = 0
    for ch in s:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF:
            n += 1
    return n


def lint_target(raw: str | None, display: str | None, *, lang: str | None = None, markup=None) -> list:
    issues = []

    def add(code, severity, message):
        issues.append({"code": code, "severity": severity, "message": message})

    if raw is None or not str(raw).strip():
        add("empty_target", "error", "required target text is missing/empty")
        return issues
    s = str(raw)
    if _CTRL_RE.search(s):
        add("control_char", "error", "target text contains control characters (U+0000-U+001F); the input is malformed")
    if "\ufffd" in s:
        add("replacement_char", "error", "target text contains U+FFFD (encoding replacement character)")
    if s != s.strip():
        add("edge_whitespace", "warn", "target text has leading/trailing whitespace; it was kept verbatim and is not counted as printable text")
    if "\n" in s:
        add("explicit_newline", "info", "target text contains an explicit line break; it is treated as the author's line break")
    if re.search(r"\S {2,}\S", s.replace("\n", " ")):
        add("double_space", "warn", "target text contains repeated spaces")
    d = display if display is not None else s
    for o, c in _BRACKET_PAIRS:
        if d.count(o) != d.count(c):
            add("bracket_unbalanced", "warn", "bracket counts differ: '%s'=%d, '%s'=%d" % (o, d.count(o), c, d.count(c)))
    if markup and markup.get("hints"):
        add("markup_converted", "info", "; ".join(markup["hints"]))
    if lang == "en" and has_cjk(d):
        add("cjk_in_english", "warn", "target text for the English version contains CJK characters; verify the case intends this")
    m = _UNIT_ADVISORY_RE.search(d)
    if m:
        add("unit_space_advisory", "info", "unit '%s' directly follows number '%s'; if the case-given text allows, a space is the usual SI style (advisory only, text not changed)" % (m.group(2), m.group(1)))
    if _UG_RE.search(d):
        add("micro_sign_advisory", "info", "'ug' may be a typo for 'μg' (U+03BC); advisory only, text not changed")
    return issues


def max_issue_severity(issues) -> str:
    order = {"info": 0, "warn": 1, "error": 2}
    sev = -1
    for it in issues:
        sev = max(sev, order.get(it.get("severity"), 0))
    return {0: "info", 1: "warn", 2: "error"}.get(sev, "none")


# ---------------------------------------------------------------------------
# width estimation & line breaking
# ---------------------------------------------------------------------------

def char_width_em(ch: str) -> float:
    if not ch:
        return 0.0
    o = ord(ch)
    if ch in "\u200b\u200c\u200d\u2060\ufeff":
        return 0.0
    if (0x2E80 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFFEF
            or 0x3000 <= o <= 0x303F or 0xAC00 <= o <= 0xD7AF):
        return 1.0
    if 0x2070 <= o <= 0x209F or ch in "²³¹⁰⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ":
        return 0.50
    if ch.isspace():
        return 0.28
    if ch in "ilI.,:;'|!`":
        return 0.30
    if ch in "mwMW@#%&":
        return 0.78
    if ch.isdigit():
        return 0.56
    if ch.isupper():
        return 0.68
    if ch.islower():
        return 0.52
    if ch in "()[]{}":
        return 0.36
    if ch in "-–—+=<>~×÷±≤≥≈·°/\\_^":
        return 0.55
    return 0.56


def text_width_em(text: str) -> float:
    return sum(char_width_em(c) for c in text)


# unit tokens glued to a preceding number so that "25 °C" is never split
_UNIT_TOKENS = sorted([
    "°C", "°F", "°", "%", "‰", "Pa", "kPa", "MPa", "GPa", "hPa", "mbar", "bar", "atm", "Torr",
    "mm", "cm", "m", "km", "nm", "μm", "µm", "µM", "μM", "mM", "M", "mol", "mmol", "μmol", "µmol",
    "nmol", "mL", "ml", "L", "μL", "µL", "mg", "g", "kg", "μg", "µg", "ng", "s", "ms", "min", "h",
    "hr", "Hz", "kHz", "MHz", "GHz", "eV", "keV", "MeV", "V", "mV", "kV", "A", "mA", "W", "kW",
    "mW", "J", "kJ", "cal", "kcal", "Wh", "kWh", "rpm", "Da", "kDa", "ps", "fs", "ns", "Ω", "kΩ",
    "MΩ", "S", "F", "N", "C", "T", "B", "Bq", "Gy", "Sv", "ppm", "ppb", "wt%", "vol%", "at%",
    "mol%", "cm⁻¹", "nm⁻¹", "m⁻¹", "m²", "cm²", "mm²", "m³", "cm³", "g⁻¹", "kg⁻¹", "mL⁻¹", "L⁻¹",
], key=len, reverse=True)
_UNIT_ALT = "|".join(re.escape(u) for u in _UNIT_TOKENS)
_GLUE_PATTERNS = [
    re.compile(r"(?<=\d)[ \t]+(?=(?:%s)(?=$|[\s,;.)/\]，。；）]))" % _UNIT_ALT),
    re.compile(r"(?<=\d)[ \t]+(?=±)"),
    re.compile(r"(?<=±)[ \t]+(?=\d)"),
]
_WJ = "\u2060"


def _protect_units(text: str) -> str:
    for rx in _GLUE_PATTERNS:
        text = rx.sub(_WJ, text)
    return text


_CJK_CLASS = "\u2E80-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF\u3000-\u303F"
_TOKEN_RE = re.compile(r"[%s]|[^\s%s]+|\s+" % (_CJK_CLASS, _CJK_CLASS))
_NO_BREAK_BEFORE = set("，。；：、！？）》】」』”’％‰℃°…,.!?;:%)]}")
_NO_BREAK_AFTER = set("（《【「『“‘([{")
_SECONDARY_BREAK = set("/-–—_,;")


def _is_cjk_token(tok: str) -> bool:
    return len(tok) == 1 and bool(re.match(r"[%s]" % _CJK_CLASS, tok))


def _token_is_wide(tok: str) -> bool:
    return len(tok) > 1 and any(bool(re.match(r"[%s]" % _CJK_CLASS, c)) for c in tok)


def _split_long_token(tok: str, max_em: float) -> list:
    """Split an over-wide non-CJK token at secondary punctuation (last resort)."""
    tok = tok.replace(_WJ, " ")
    if text_width_em(tok) <= max_em + EPS:
        return [tok]
    pieces, cur = [], ""
    for ch in tok:
        cur += ch
        if ch in _SECONDARY_BREAK and cur and text_width_em(cur) > 0.0:
            pieces.append(cur)
            cur = ""
    if cur:
        pieces.append(cur)
    # merge pieces greedily into <= max_em chunks
    out, line = [], ""
    for p in pieces:
        if line and text_width_em(line + p) > max_em + EPS:
            out.append(line)
            line = p
        else:
            line += p
    if line:
        out.append(line)
    return out or [tok]


def wrap_text(text: str, max_em: float | None = DEFAULT_MAX_EM) -> dict:
    """Greedy line breaking with scientific-figure rules.

    * never breaks inside a number/unit pair or a Latin word (unless a single
      token is wider than max_em, then breaks after / - – — _ , ; only);
    * CJK may break between characters, but never before closing punctuation or
      after opening punctuation;
    * explicit newlines in the input are preserved as hard breaks;
    * line widths are estimated in em (1 em = current font size).
    """
    res = {"lines": [], "widths_em": [], "max_em": max_em, "overflow": False, "hard_breaks": 0}
    if text is None:
        return res
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if max_em is None or max_em <= 0:
        max_em = DEFAULT_MAX_EM
    paragraphs = s.split("\n")
    if len(paragraphs) > 1:
        res["hard_breaks"] = len(paragraphs) - 1
    lines = []
    for para in paragraphs:
        if para.strip() == "":
            if para != "":
                lines.append("")
            continue
        p = _protect_units(para.strip())
        tokens = _TOKEN_RE.findall(p)
        # build segments: {text, width, space_before, allow_break_before, is_cjk}
        segments = []
        pending_space = None
        prev_seg = None
        for tok in tokens:
            if tok.isspace() or tok == "":
                pending_space = (pending_space or "") + tok
                continue
            kind_cjk = _is_cjk_token(tok)
            allow = True
            if pending_space is None and prev_seg is not None:
                if kind_cjk or prev_seg["is_cjk"]:
                    if tok[0] in _NO_BREAK_BEFORE or prev_seg["text"][-1] in _NO_BREAK_AFTER:
                        allow = False
                    else:
                        allow = True
                else:
                    allow = False
            space_before = pending_space if pending_space is not None else ""
            pending_space = None
            parts = [tok]
            if not kind_cjk and text_width_em(tok.replace(_WJ, " ")) > max_em + EPS:
                parts = _split_long_token(tok, max_em)
            for j, part in enumerate(parts):
                ptext = part.replace(_WJ, " ")
                seg = {
                    "text": ptext,
                    "width": text_width_em(ptext),
                    "space_before": space_before if j == 0 else "",
                    "allow_break_before": allow if j == 0 else True,
                    "is_cjk": kind_cjk,
                }
                segments.append(seg)
                prev_seg = seg
        if not segments:
            continue
        cur_line, cur_w = [], 0.0
        for seg in segments:
            if not cur_line:
                cur_line, cur_w = [seg], seg["width"]
                continue
            space_w = text_width_em(seg["space_before"]) if seg["space_before"] else 0.0
            cand = cur_w + space_w + seg["width"]
            if cand <= max_em + EPS or seg["width"] > max_em + EPS:
                cur_line.append(seg)
                cur_w = cand
            else:
                lines.append(cur_line)
                cur_line, cur_w = [seg], seg["width"]
        if cur_line:
            lines.append(cur_line)

    # orphan control: if the last line is very short, pull one segment down
    # (never across explicit hard line breaks)
    if len(lines) >= 2 and res["hard_breaks"] == 0:
        def line_text(segs):
            out, first = "", True
            for sgm in segs:
                out += ("" if first else sgm["space_before"]) + sgm["text"]
                first = False
            return out
        last_w = sum(sg["width"] for sg in lines[-1]) + sum(text_width_em(sg["space_before"]) for sg in lines[-1][1:])
        prev = lines[-2]
        if len(prev) > 1 and last_w < 0.30 * max_em:
            moved = prev[-1]
            cand_last = [moved] + lines[-1]
            last_w2 = moved["width"] + sum(sg["width"] for sg in lines[-1]) + sum(text_width_em(sg["space_before"]) for sg in cand_last[1:])
            prev_w2 = sum(sg["width"] for sg in prev[:-1]) + sum(text_width_em(sg["space_before"]) for sg in prev[1:-1])
            if last_w2 <= max_em + EPS:
                lines[-2] = prev[:-1]
                lines[-1] = cand_last

    out_lines, out_widths = [], []
    for segs in lines:
        txt, first = "", True
        for sgm in segs:
            txt += ("" if first else sgm["space_before"]) + sgm["text"]
            first = False
        txt = txt.rstrip()
        out_lines.append(txt)
        out_widths.append(text_width_em(txt))
    res["lines"] = out_lines
    res["widths_em"] = out_widths
    res["overflow"] = any(w > max_em + 0.02 for w in out_widths)
    return res


# ---------------------------------------------------------------------------
# bounding boxes / placement
# ---------------------------------------------------------------------------

def parse_bbox(value, canvas=None):
    """Normalise a bbox-like value to [x0, y0, x1, y1] (pixels) or None.

    Dicts may use x/y/w/h, x/y/width/height, x0/y0/x1/y1, left/top/right/bottom.
    Lists/strings of four numbers are treated as [x, y, w, h] unless the key
    context says otherwise (documented in references/labels-schema.md).
    """
    if value is None:
        return None
    vals = None
    if isinstance(value, dict):
        nd = {norm_key(k): v for k, v in value.items()}
        for k in ("xyxy", "corners", "bboxxyxy"):
            if k in nd and isinstance(nd[k], (list, tuple)) and len(nd[k]) == 4:
                nums = [safe_float(x) for x in nd[k]]
                if None not in nums:
                    return sorted_box(nums)
        def pick(*names):
            for n in names:
                if n in nd and nd[n] is not None:
                    return nd[n]
            return None
        x0 = pick("x0", "xmin", "left")
        y0 = pick("y0", "ymin", "top")
        x1 = pick("x1", "xmax", "right")
        y1 = pick("y1", "ymax", "bottom")
        if all(v is not None for v in (x0, y0, x1, y1)):
            vals = (safe_float(x0), safe_float(y0), safe_float(x1), safe_float(y1))
            if all(v is not None for v in vals):
                return sorted_box(vals)
        x = pick("x", "cx", "centerx")
        y = pick("y", "cy", "centery")
        w = pick("w", "width", "boxwidth")
        h = pick("h", "height", "boxheight")
        if all(v is not None for v in (x, y, w, h)):
            x, y, w, h = safe_float(x), safe_float(y), safe_float(w), safe_float(h)
            if None not in (x, y, w, h) and w > 0 and h > 0:
                return [x, y, x + w, y + h]
        return None
    if isinstance(value, (list, tuple)):
        if len(value) == 4 and all(isinstance(v, (int, float, str)) for v in value):
            nums = [safe_float(v) for v in value]
            if None not in nums:
                vals = tuple(nums)
    elif isinstance(value, str):
        nums = [safe_float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", value)]
        if len(nums) == 4:
            vals = tuple(nums)
    if vals is None:
        return None
    x, y, a, b = vals
    # Lists / strings of four numbers are interpreted as [x, y, w, h].
    if a > 0 and b > 0:
        return [x, y, x + a, y + b]
    return None


def sorted_box(vals) -> list:
    x0, y0, x1, y1 = [float(v) for v in vals]
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    return [x0, y0, x1, y1]


def boxes_overlap(a, b, pad: float = 0.0) -> bool:
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def inside_canvas(box, canvas, margin: float = 1.0) -> bool:
    if canvas is None:
        return True
    return box[0] >= margin and box[1] >= margin and box[2] <= canvas[0] - margin and box[3] <= canvas[1] - margin


def place_text_block(orig_box, block_w: float, block_h: float, canvas=None, obstacles=None, gap: float = 3.0) -> dict:
    """Estimate a safe placement for the new text block around the original label.

    Returns {'box': [x0,y0,x1,y1] or None, 'mode': ..., 'collision': bool}.
    Only uses explicit geometry; with no original bbox nothing is invented.
    """
    res = {"box": None, "mode": "no_geometry", "collision": False, "candidates_tried": 0}
    if orig_box is None or block_w <= 0 or block_h <= 0:
        return res
    obstacles = obstacles or []
    x0, y0, x1, y1 = orig_box
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    step_y = block_h * 0.65 + gap
    step_x = max(block_w * 0.30, 4.0) + gap
    cands = [(cx, cy, "original_center")]
    for k in range(1, 5):
        cands.append((cx, cy - k * step_y, "shift_up_%d" % k))
        cands.append((cx, cy + k * step_y, "shift_down_%d" % k))
        cands.append((cx + k * step_x, cy, "shift_right_%d" % k))
        cands.append((cx - k * step_x, cy, "shift_left_%d" % k))
    found_collision = False
    for ccx, ccy, mode in cands:
        box = [ccx - block_w / 2.0, ccy - block_h / 2.0, ccx + block_w / 2.0, ccy + block_h / 2.0]
        if canvas is not None and not inside_canvas(box, canvas, margin=1.0):
            continue
        if any(boxes_overlap(box, ob, 1.0) for ob in obstacles):
            found_collision = True
            continue
        res.update({"box": [round(v, 1) for v in box], "mode": mode, "collision": False})
        res["candidates_tried"] = cands.index((ccx, ccy, mode)) + 1
        return res
    # no free candidate: keep the original centre and report the collision
    box = [cx - block_w / 2.0, cy - block_h / 2.0, cx + block_w / 2.0, cy + block_h / 2.0]
    if canvas is not None:
        box[0] = max(1.0, min(box[0], canvas[0] - block_w - 1.0))
        box[1] = max(1.0, min(box[1], canvas[1] - block_h - 1.0))
        box[2] = box[0] + block_w
        box[3] = box[1] + block_h
    res.update({"box": [round(v, 1) for v in box], "mode": "unresolved_collision", "collision": True})
    return res


# ---------------------------------------------------------------------------
# image handling (stdlib; Pillow optional)
# ---------------------------------------------------------------------------

def sniff_format(head: bytes) -> str:
    if head.startswith(PNG_SIG):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:2] == b"BM":
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    low = head[:800].lstrip().lower()
    if low.startswith(b"<svg") or b"<svg" in low:
        return "svg"
    return "unknown"


def _jpeg_size(data: bytes):
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if i + 4 > n:
            break
        seglen = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if i + 9 <= n:
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
        i += 2 + seglen
    return None, None


def _webp_size(data: bytes):
    if len(data) < 30:
        return None, None
    kind = data[12:16]
    if kind == b"VP8X":
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    if kind == b"VP8 " and len(data) >= 30:
        if data[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return w, h
    if kind == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        b = int.from_bytes(data[21:25], "little")
        w = (b & 0x3FFF) + 1
        h = ((b >> 14) & 0x3FFF) + 1
        return w, h
    return None, None


def image_info(path) -> dict:
    p = Path(path)
    info = {"path": str(p), "exists": p.is_file(), "size_bytes": None, "format": None,
            "width": None, "height": None, "sha256": None, "header_only": False}
    if not p.is_file():
        return info
    try:
        data = p.read_bytes()
    except OSError as exc:
        info["error"] = str(exc)
        return info
    info["size_bytes"] = len(data)
    info["sha256"] = sha256_bytes(data)
    fmt = sniff_format(data[:1024])
    info["format"] = fmt
    w = h = None
    try:
        if fmt == "png" and len(data) >= 24:
            w, h = struct.unpack(">II", data[16:24])
        elif fmt == "jpeg":
            w, h = _jpeg_size(data)
        elif fmt == "gif" and len(data) >= 10:
            w, h = struct.unpack("<HH", data[6:10])
        elif fmt == "bmp" and len(data) >= 26:
            w, h = struct.unpack("<ii", data[18:26])
            h = abs(h)
        elif fmt == "webp":
            w, h = _webp_size(data)
        elif fmt == "svg":
            txt = data[:4096].decode("utf-8", "ignore")
            m = re.search(r"<svg[^>]*\bwidth=['\"]?(\d+(?:\.\d+)?)", txt)
            m2 = re.search(r"<svg[^>]*\bheight=['\"]?(\d+(?:\.\d+)?)", txt)
            if m and m2:
                w, h = int(float(m.group(1))), int(float(m2.group(1)))
            else:
                vb = re.search(r"viewBox=['\"]\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)", txt)
                if vb:
                    w, h = int(float(vb.group(1))), int(float(vb.group(2)))
    except Exception:
        pass
    info["width"], info["height"] = w, h
    return info


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(path) -> dict:
    """Decode a non-interlaced 8-bit PNG (gray/gray+alpha/RGB/RGBA/palette) to RGB bytes."""
    data = Path(path).read_bytes()
    if not data.startswith(PNG_SIG):
        raise ValueError("not a PNG file")
    pos, idat, plte = 8, [], None
    ihdr = None
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", chunk[:13])
        elif ctype == b"PLTE":
            plte = chunk
        elif ctype == b"IDAT":
            idat.append(chunk)
        elif ctype == b"IEND":
            break
    if ihdr is None:
        raise ValueError("PNG has no IHDR")
    w, h, bd, ct, comp, filt, inter = ihdr
    if inter != 0 or bd not in (8,) or ct not in (0, 2, 3, 4, 6):
        raise ValueError("unsupported PNG layout (bit_depth=%s color_type=%s interlace=%s)" % (bd, ct, inter))
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    raw = zlib.decompress(b"".join(idat))
    stride = w * ch
    if len(raw) < h * (stride + 1):
        raise ValueError("truncated PNG data")
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        ft = raw[p]
        p += 1
        row = bytearray(raw[p:p + stride])
        p += stride
        if ft == 1:
            for i in range(ch, stride):
                row[i] = (row[i] + row[i - ch]) & 255
        elif ft == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif ft == 3:
            for i in range(stride):
                a = row[i - ch] if i >= ch else 0
                row[i] = (row[i] + ((a + prev[i]) >> 1)) & 255
        elif ft == 4:
            for i in range(stride):
                a = row[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                row[i] = (row[i] + _paeth(a, b, c)) & 255
        elif ft != 0:
            raise ValueError("unsupported PNG filter %s" % ft)
        out[y * stride:(y + 1) * stride] = row
        prev = row

    # convert to RGB
    if ct == 2:
        rgb = bytes(out)
    elif ct == 6:
        rgb = bytearray(w * h * 3)
        for i in range(w * h):
            rgb[i * 3:i * 3 + 3] = out[i * 4:i * 4 + 3]
        rgb = bytes(rgb)
    elif ct == 0:
        rgb = bytearray(w * h * 3)
        for i in range(w * h):
            v = out[i]
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = v
        rgb = bytes(rgb)
    elif ct == 4:
        rgb = bytearray(w * h * 3)
        for i in range(w * h):
            v = out[i * 2]
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = v
        rgb = bytes(rgb)
    else:  # palette
        if plte is None:
            raise ValueError("palette PNG without PLTE")
        rgb = bytearray(w * h * 3)
        for i in range(w * h):
            idx = out[i] * 3
            if idx + 3 <= len(plte):
                rgb[i * 3:i * 3 + 3] = plte[idx:idx + 3]
        rgb = bytes(rgb)
    return {"width": w, "height": h, "channels": 3, "rgb": rgb}


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """Write a minimal non-interlaced 8-bit RGB PNG (used by self-tests)."""
    if len(rgb) != width * height * 3:
        raise ValueError("rgb size mismatch")
    raw = b"".join(b"\x00" + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return PNG_SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def make_test_png(path, width=64, height=48, base=(255, 255, 255), patch=None) -> None:
    buf = bytearray(bytes(base) * (width * height))
    if patch:
        x0, y0, x1, y1, color = patch
        c = bytes(color)
        for y in range(max(0, y0), min(height, y1)):
            for x in range(max(0, x0), min(width, x1)):
                i = (y * width + x) * 3
                buf[i:i + 3] = c
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(encode_png(width, height, bytes(buf)))


def pillow_version():
    try:
        import PIL
        return getattr(PIL, "__version__", "unknown")
    except Exception:
        return None


def environment_info() -> dict:
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "pillow": pillow_version(),
        "png_decoder": "stdlib (zlib)",
        "network_used": False,
    }


def image_diff(src, dst, threshold: int = 24, roi_boxes=None) -> dict:
    """Compare two images pixel-wise. Returns measured metrics, never a verdict."""
    res = {"available": False, "method": None, "reason": None, "width": None, "height": None,
           "threshold": threshold, "changed_pixels": None, "material_changed_pixels": None,
           "changed_ratio": None, "material_changed_ratio": None, "mean_abs_diff": None,
           "max_abs_diff": None, "roi": {"available": False}}
    a = image_info(src)
    b = image_info(dst)
    if not a.get("exists") or not b.get("exists"):
        res["reason"] = "missing_file"
        return res
    if a.get("width") is None or b.get("width") is None:
        res["reason"] = "unknown_dimensions"
        return res
    if (a["width"], a["height"]) != (b["width"], b["height"]):
        res["reason"] = "size_mismatch"
        res["width"], res["height"] = a["width"], a["height"]
        res["dst_size"] = [b["width"], b["height"]]
        return res
    w, h = a["width"], a["height"]
    rgb1 = rgb2 = None
    if pillow_version():
        try:
            from PIL import Image
            with Image.open(src) as im1:
                rgb1 = im1.convert("RGB").tobytes()
            with Image.open(dst) as im2:
                rgb2 = im2.convert("RGB").tobytes()
            res["method"] = "pillow"
        except Exception as exc:
            res["pillow_error"] = str(exc)
            rgb1 = rgb2 = None
    if rgb1 is None or rgb2 is None:
        try:
            rgb1 = decode_png(src)["rgb"]
            rgb2 = decode_png(dst)["rgb"]
            res["method"] = "stdlib-png"
        except Exception as exc:
            res["reason"] = "decode_unavailable: %s" % exc
            return res
    total = w * h
    changed = material = 0
    sum_abs = max_abs = 0
    row_bytes = w * 3
    for y in range(h):
        off = y * row_bytes
        r1 = rgb1[off:off + row_bytes]
        r2 = rgb2[off:off + row_bytes]
        if r1 == r2:
            continue
        for x in range(w):
            i = x * 3
            d0 = abs(r1[i] - r2[i])
            d1 = abs(r1[i + 1] - r2[i + 1])
            d2 = abs(r1[i + 2] - r2[i + 2])
            m = max(d0, d1, d2)
            if m:
                changed += 1
                if m > threshold:
                    material += 1
                sum_abs += d0 + d1 + d2
                if m > max_abs:
                    max_abs = m
    res.update({
        "available": True, "width": w, "height": h,
        "changed_pixels": changed, "material_changed_pixels": material,
        "changed_ratio": round(changed / total, 6) if total else None,
        "material_changed_ratio": round(material / total, 6) if total else None,
        "mean_abs_diff": round(sum_abs / (total * 3), 4) if total else None,
        "max_abs_diff": max_abs,
    })
    if roi_boxes:
        inside_px = 0
        inside_mat = 0
        for box in roi_boxes:
            x0 = max(0, min(w, int(math.floor(box[0]))))
            y0 = max(0, min(h, int(math.floor(box[1]))))
            x1 = max(0, min(w, int(math.ceil(box[2]))))
            y1 = max(0, min(h, int(math.ceil(box[3]))))
            if x1 <= x0 or y1 <= y0:
                continue
            inside_px += (x1 - x0) * (y1 - y0)
            for y in range(y0, y1):
                off = y * row_bytes
                for x in range(x0, x1):
                    i = off + x * 3
                    m = max(abs(rgb1[i] - rgb2[i]), abs(rgb1[i + 1] - rgb2[i + 1]), abs(rgb1[i + 2] - rgb2[i + 2]))
                    if m > threshold:
                        inside_mat += 1
        inside_px = min(inside_px, total)
        outside_px = max(total - inside_px, 1)
        res["roi"] = {
            "available": True, "inside_pixels": inside_px,
            "inside_material_changed_ratio": round(inside_mat / inside_px, 6) if inside_px else None,
            "outside_material_changed_ratio": round((material - inside_mat) / outside_px, 6),
        }
    return res


# ---------------------------------------------------------------------------
# output_contract normalisation
# ---------------------------------------------------------------------------

_TYPE_NAMES = {"string", "array", "object", "boolean", "number", "integer", "null"}


def _make_contract_spec(name, spec) -> dict:
    out = {"name": str(name), "type": None, "required": True, "description": None, "raw": spec}
    if isinstance(spec, str):
        if spec.strip().lower() in _TYPE_NAMES:
            out["type"] = spec.strip().lower()
        else:
            out["description"] = spec
    elif isinstance(spec, dict):
        nd = {norm_key(k): v for k, v in spec.items()}
        for k in ("type", "datatype", "kind", "dtype"):
            if k in nd and isinstance(nd[k], str) and nd[k].strip().lower() in _TYPE_NAMES:
                out["type"] = nd[k].strip().lower()
                break
        for k in ("required", "mandatory"):
            if k in nd and isinstance(nd[k], bool):
                out["required"] = nd[k]
        for k in ("description", "desc", "说明", "note", "comment"):
            if k in nd and isinstance(nd[k], str):
                out["description"] = nd[k]
                break
        if "items" in nd:
            it = nd["items"]
            if isinstance(it, str):
                out["items"] = it
            elif isinstance(it, dict):
                out["items"] = it.get("type") or it.get("dtype")
        if "enum" in nd:
            out["enum"] = nd["enum"]
    return out


def _specs_from_mapping(mapping) -> list:
    specs = []
    if isinstance(mapping, dict):
        for name, spec in mapping.items():
            specs.append(_make_contract_spec(name, spec))
    elif isinstance(mapping, list):
        for entry in mapping:
            if isinstance(entry, str):
                specs.append(_make_contract_spec(entry, None))
            elif isinstance(entry, dict):
                nd = {norm_key(k): v for k, v in entry.items()}
                name = None
                for k in ("name", "field", "key", "path", "id"):
                    if k in nd and isinstance(nd[k], str):
                        name = nd[k]
                        break
                if name:
                    specs.append(_make_contract_spec(name, entry))
                else:
                    for k, v in entry.items():
                        specs.append(_make_contract_spec(k, v))
    return specs


def normalize_contract(raw) -> dict:
    """Return {'fields': [spec...], 'file_patterns': [...], 'raw': raw}."""
    res = {"fields": [], "file_patterns": [], "raw": raw}
    if raw is None:
        return res
    if isinstance(raw, list):
        res["fields"] = _specs_from_mapping(raw)
    elif isinstance(raw, dict):
        nd = {norm_key(k): (k, v) for k, v in raw.items()}
        wrapper_keys = {"fields", "requiredfields", "properties", "outputs"}
        if any(k in nd for k in wrapper_keys):
            fields = []
            for k in ("fields", "requiredfields", "properties", "outputs"):
                if k in nd:
                    fields += _specs_from_mapping(nd[k][1])
                    break
            if "outputs" in nd and nd["outputs"][1] is not None and not isinstance(nd["outputs"][1], (dict, list)):
                pass
            # 'required' names not already defined
            names = {s["name"] for s in fields}
            for key in ("required",):
                if key in nd and isinstance(nd[key][1], list):
                    for n in nd[key][1]:
                        if isinstance(n, str) and n not in names:
                            fields.append(_make_contract_spec(n, None))
                            names.add(n)
            # remaining keys (except metadata like required_files, description) as fields only if not meta
            meta = {"fields", "requiredfields", "properties", "outputs", "required", "requiredfiles", "files",
                    "description", "desc", "notes", "note"}
            for nk, (orig, v) in nd.items():
                if nk in meta:
                    continue
                if nk in ("type", "additionalproperties"):
                    continue
                fields.append(_make_contract_spec(orig, v))
            res["fields"] = fields
        elif "type" in nd and ("properties" in nd or "required" in nd):
            # JSON-schema-like object
            props = nd.get("properties", (None, {}))[1]
            specs = _specs_from_mapping(props)
            req = nd.get("required", (None, []))[1] if isinstance(nd.get("required", (None, []))[1], list) else []
            for s in specs:
                if s["name"] in req:
                    s["required"] = True
            res["fields"] = specs
        else:
            res["fields"] = _specs_from_mapping(raw)
    # file patterns: only under file/path/pattern-like keys (never prose descriptions)
    pats = []

    def walk(v, key_hint=""):
        if isinstance(v, str):
            s = v.strip()
            nk = norm_key(key_hint)
            if (s and len(s) <= 120 and any(w in nk for w in ("file", "path", "pattern", "filename", "deliverable", "output"))
                    and re.match(r"^[\w./*\-]+\.(?:png|jpe?g|webp|bmp|gif|svg|md|json|csv|txt)$", s, re.I)):
                pats.append(s)
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key_hint)

    walk(raw, "output")
    res["file_patterns"] = sorted(set(pats))
    return res


def contract_field_truthy(spec) -> bool:
    t = (spec.get("type") or "").lower()
    if t in ("array",):
        return True
    return True


# ---------------------------------------------------------------------------
# key aliases for tolerant case parsing
# ---------------------------------------------------------------------------

CASEID_KEYS = {"caseid", "id", "case", "casekey", "编号", "案例编号", "案例id"}
LANG_KEYS = {
    "language", "targetlanguage", "outputlanguage", "languages", "requiredlanguages",
    "languageversion", "outputlanguageversion", "targetlanguages", "requiredlanguage",
    "lang", "locale", "locales", "targetlocale", "输出语言", "目标语言", "语言", "语言版本",
    "输出语言版本", "目标语言版本", "语言要求",
}
LABEL_CONTAINER_KEYS = {
    "labels", "targetlabels", "labelcorrections", "labeltable", "labelmap", "corrections",
    "textcorrections", "textitems", "textlabels", "edits", "items", "annotations", "labelitems",
    "标签", "标签列表", "标签修正", "目标标签", "文字标签", "标签表", "修正列表",
}
GLOSSARY_KEYS = {
    "glossary", "termtable", "translations", "bilingualtable", "terms", "terminology",
    "dictionary", "textmap", "mapping", "pairs", "terminologytable", "namepairs",
    "术语表", "中英对照表", "对照表", "词汇表", "翻译表", "术语",
}
CONTRACT_KEYS = {"outputcontract", "outputcontracts", "contract", "outputscontract", "输出契约", "输出约定", "输出要求"}
FONT_KEYS = {"font", "fonts", "fontfamily", "fontrequirements", "fontrequirement", "typography", "fontspec", "字体", "字体要求", "字体字号", "字形"}
OBSTACLE_KEYS = {"obstacles", "avoid", "avoidregions", "excludedregions", "obstaclerects", "obstaclesboxes", "避让区域", "遮挡区域", "避让"}
MAXCHARS_KEYS = {"maxchars", "maxcharsperline", "maxlinechars", "maxlinecharacters", " charsperline", "每行字数", "每行字符数", "行字数"}
MAXWIDTH_KEYS = {"maxwidth", "maxwidthpx", "maxlinewidth", "maxlinewidthpx", "wrapwidth", "wrapwidthpx", "maxem", "最大宽度", "行宽", "最大行宽"}
BILINGUAL_ORDER_KEYS = {"bilingualorder", "languageorder", "langorder", "order", "双语顺序", "语言顺序"}
BILINGUAL_STYLE_KEYS = {"bilingualstyle", "bilingualformat", "bilingualseparator", "separator", "joiner", "双语样式", "双语格式", "分隔符"}

ID_KEYS = {"id", "labelid", "labelno", "no", "index", "idx", "编号", "序号"}
FIG_KEYS = {"figure", "image", "figureid", "figurename", "figurepath", "imagepath", "targetfigure", "图", "图片", "图稿", "所在图"}
ORIG_KEYS = {
    "original", "originaltext", "old", "oldtext", "before", "from", "current", "currenttext",
    "wrong", "wrongtext", "error", "errortext", "asis", "inimage", "textinimage", "currentlabel",
    "originallabel", "oldlabel", "wronglabel", "originallabeltext",
    "原文", "原文字", "原标签", "错误", "错误文字", "现文字", "现有文字", "图中文字", "原内容",
}
DIRECT_KEYS = {
    "replacement", "replace", "replacewith", "correct", "corrected", "correction", "correcttext",
    "correctedtext", "replacementtext", "new", "newtext", "to", "target", "targettext", "fixed",
    "fixedtext", "right", "expected", "expectedtext", "targetlabel", "correctlabel", "newlabel",
    "translation", "改为", "正确", "正确文字", "正确写法", "替换", "替换为", "替换文字", "修正",
    "修正为", "修改为", "应改为", "目标文字", "改后", "修正文字", "改为文字", "改后文字", "正确标签",
}
TEXT_AMBIG = {"text", "label", "value", "content", "name", "term", "string", "文字", "标签", "内容", "名称"}
ZH_KEYS = {"zh", "zhcn", "cn", "chinese", "zhtext", "zhlabel", "中文", "中文文字", "中文写法", "中文版", "中文标签", "汉语"}
EN_KEYS = {"en", "eng", "english", "entext", "enlabel", "英文", "英文文字", "英文写法", "英文版", "英文标签", "英语"}
PAIR_KEYS = {"bilingual", "bilingualtext", "translations", "translation", "texts", "langs", "languages", "textbylang", "perlanguage", "双语", "中英", "对照", "多语言"}
COMBINED_KEYS = {"combined", "combinedtext", "both", "双语文字", "中英文", "合并文字"}
BASIS_KEYS = {
    "basis", "reason", "rationale", "source", "evidence", "rule", "note", "explanation", "comment",
    "justification", "依据", "原因", "理由", "来源", "说明", "规则", "校正依据",
}
POS_KEYS = {
    "position", "pos", "location", "loc", "region", "area", "coordinates", "coord", "coords", "xy",
    "positiondescription", "placement", "位置", "坐标", "区域", "位置说明", "所在位置",
}
BBOX_KEYS = {"bbox", "box", "rect", "bounds", "rectangle", "bboxxyxy", "labelbbox", "坐标", "矩形", "外框", "边框"}
OBJ_KEYS = {
    "object", "objectname", "attachedto", "near", "refers", "refers to", "points", "points to",
    "targetobject", "element", "axis", "anchor", "objectref", "points_to", "指向", "对象", "对应",
    "对应对象", "所在对象", "附着对象", "所属", "指示对象",
}
FONT_ITEM_KEYS = {"font", "fontfamily", "fontsize", "size", "字号", "字体"}
MAXW_ITEM_KEYS = {"maxwidth", "maxwidthpx", "maxlinewidth", "availablewidth", "wrapwidth", "最大宽度"}
MAXC_ITEM_KEYS = {"maxchars", "maxcharsperline", "maxlinechars", "maxlinecharacters", "每行字数", "每行字符数"}
MINFONT_ITEM_KEYS = {"minfont", "minfontsize", "minimumfontsize", "最小字号"}
ACTION_KEYS = {"action", "operation", "op", "type", "操作", "类型"}
BBOX_XYXY_KEYS = {"bboxxyxy", "xyxy", "corners"}
SKIP_GLOBAL = {"labels", "targetlabels", "labelcorrections", "labeltable", "items", "corrections", "annotations", "labels_zh", "labels_en"}


def _ptr_escape(key) -> str:
    return str(key).replace("~", "~0").replace("/", "~1")


def _walk_json(obj, path="$", depth=0, max_depth=6):
    yield path, obj
    if depth >= max_depth:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_json(v, path + "/" + _ptr_escape(k), depth + 1, max_depth)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_json(v, path + "/" + str(i), depth + 1, max_depth)


def _find_value(obj, aliases, max_depth=3, skip_norm_keys=None, path="$", depth=0):
    """Depth-first search for the first dict key whose normalised name is in aliases."""
    skip_norm_keys = skip_norm_keys or set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if norm_key(k) in aliases and v not in (None, "", [], {}):
                return path + "/" + _ptr_escape(k), k, v
        if depth < max_depth:
            for k, v in obj.items():
                if norm_key(k) in skip_norm_keys:
                    continue
                if isinstance(v, (dict, list)):
                    r = _find_value(v, aliases, max_depth, skip_norm_keys, path + "/" + _ptr_escape(k), depth + 1)
                    if r:
                        return r
    elif isinstance(obj, list) and depth < max_depth:
        for i, v in enumerate(obj):
            if isinstance(v, (dict, list)):
                r = _find_value(v, aliases, max_depth, skip_norm_keys, path + "/" + str(i), depth + 1)
                if r:
                    return r
    return None


def _dict_first(d: dict, aliases):
    if not isinstance(d, dict):
        return None, None
    for k, v in d.items():
        if norm_key(k) in aliases and v not in (None, "", [], {}):
            return k, v
    return None, None


def _clean_orig(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip().casefold()


def _lang_key(k):
    nk = norm_key(k)
    if nk in ZH_KEYS:
        return "zh"
    if nk in EN_KEYS:
        return "en"
    # composite keys such as en_us / label_en / zh-CN / 英文版
    tokens = re.split(r"[^a-z0-9\u4e00-\u9fff]+", str(k).strip().lower())
    for t in tokens:
        if t in {"zh", "cn", "zho", "chi", "chinese", "中文", "汉语", "漢語"}:
            return "zh"
        if t in {"en", "eng", "english", "英文", "英语", "英語"}:
            return "en"
    ls = language_set_from_value(str(k))
    if len(ls) == 1:
        return next(iter(ls))
    return None


def extract_lang_map(value) -> dict:
    """Extract {'zh': text, 'en': text} from a nested mapping or [zh, en] pair."""
    out = {}
    if isinstance(value, dict):
        for k, v in value.items():
            lang = _lang_key(k)
            if lang and isinstance(v, (str, int, float)) and not isinstance(v, bool):
                out.setdefault(lang, str(v))
            elif isinstance(v, dict):
                sub = extract_lang_map(v)
                if sub:
                    if lang and len(sub) >= 1 and not any(x in out for x in sub):
                        # e.g. {"zh": {"text": "..."}} -- use the first scalar under the language key
                        first = next((str(x) for x in v.values() if isinstance(x, (str, int, float)) and not isinstance(x, bool)), None)
                        if first is not None:
                            out.setdefault(lang, first)
                        else:
                            for kk, vv in sub.items():
                                out.setdefault(kk, vv)
                    else:
                        for kk, vv in sub.items():
                            out.setdefault(kk, vv)
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        a, b = as_str(value[0]), as_str(value[1])
        if a is not None and b is not None:
            ca, cb = cjk_ideograph_count(a) > 0, cjk_ideograph_count(b) > 0
            if ca and not cb:
                out = {"zh": a, "en": b}
            elif cb and not ca:
                out = {"en": a, "zh": b}
            else:
                out = {"zh": a, "en": b}
    return out


def _constraint_number(v):
    """Parse a width/char constraint given as a number or '240px'."""
    if isinstance(v, dict):
        nd = {norm_key(k): x for k, x in v.items()}
        for k in ("value", "px", "width", "max", "number"):
            if k in nd:
                return _constraint_number(nd[k])
        return None
    return safe_float(v)


def parse_label_item(item, ptr, index) -> dict:
    """Normalise one label entry (dict/str) into a raw item."""
    raw = {"id": None, "figure": None, "original": None, "explicit": {}, "direct": None, "combined": None,
           "basis": None, "position": None, "object": None, "bbox": None, "font": None,
           "max_width": None, "max_chars": None, "min_font": None, "action": None, "figure_ref": None,
           "explicit_src": {}, "direct_src": None, "combined_src": None, "original_src": None,
           "refs": [ptr], "notes": [], "extra": {}}
    if isinstance(item, str):
        raw["direct"] = item
        return raw
    if not isinstance(item, dict):
        raw["notes"].append("label entry is neither object nor string; ignored")
        return raw
    k, v = _dict_first(item, ID_KEYS)
    if v is not None:
        raw["id"] = str(v)
    k, v = _dict_first(item, FIG_KEYS)
    if v is not None and not isinstance(v, (dict, list)):
        raw["figure"] = str(v)
    k, v = _dict_first(item, ORIG_KEYS)
    if v is not None:
        raw["original"] = as_str(v) if not isinstance(v, (dict, list)) else None
    # per-language direct fields
    for k, v in item.items():
        nk = norm_key(k)
        lang = _lang_key(k)
        if lang:
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                raw["explicit"].setdefault(lang, str(v))
                raw["explicit_src"].setdefault(lang, ptr + "/" + _ptr_escape(k))
            elif isinstance(v, (dict, list)):
                sub = extract_lang_map(v)
                if sub:
                    for kk, vv in sub.items():
                        raw["explicit"].setdefault(kk, vv)
                        raw["explicit_src"].setdefault(kk, ptr + "/" + _ptr_escape(k))
    # nested language maps under pair keys, or any key whose value is a language map
    for k, v in item.items():
        nk = norm_key(k)
        if isinstance(v, (dict, list)):
            sub = extract_lang_map(v)
            if sub and (nk in PAIR_KEYS or len(sub) >= 1):
                for kk, vv in sub.items():
                    if kk not in ("zh", "en"):
                        continue
                    # Do not steal the original/target dict that is the whole label object
                    if nk in ORIG_KEYS or nk in DIRECT_KEYS:
                        continue
                    raw["explicit"].setdefault(kk, vv)
                    raw["explicit_src"].setdefault(kk, ptr + "/" + _ptr_escape(k))
    # direct replacement fields
    for k, v in item.items():
        nk = norm_key(k)
        if nk in DIRECT_KEYS:
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                if raw["direct"] is None:
                    raw["direct"] = str(v)
                    raw["direct_src"] = ptr + "/" + _ptr_escape(k)
            elif isinstance(v, (dict, list)):
                sub = extract_lang_map(v)
                for kk, vv in sub.items():
                    raw["explicit"].setdefault(kk, vv)
                    raw["explicit_src"].setdefault(kk, ptr + "/" + _ptr_escape(k))
            elif isinstance(v, str):
                raw["direct"] = v
                raw["direct_src"] = ptr + "/" + _ptr_escape(k)
    # combined bilingual scalar
    for k, v in item.items():
        if norm_key(k) in COMBINED_KEYS and isinstance(v, str):
            raw["combined"] = v
            raw["combined_src"] = ptr + "/" + _ptr_escape(k)
    # ambiguous keys
    for k, v in item.items():
        nk = norm_key(k)
        if nk not in TEXT_AMBIG:
            continue
        if isinstance(v, (str, int, float)) and not isinstance(v, bool):
            s = str(v)
            if raw["original"] is None and (raw["direct"] is not None or raw["explicit"]):
                raw["original"] = s
                raw["original_src"] = ptr + "/" + _ptr_escape(k)
                raw["refs"].append(ptr + "/" + _ptr_escape(k))
            elif raw["direct"] is None and not raw["explicit"]:
                raw["direct"] = s
                raw["direct_src"] = ptr + "/" + _ptr_escape(k)
                raw["notes"].append("single '%s' field was treated as the target text" % k)
        elif isinstance(v, (dict, list)):
            sub = extract_lang_map(v)
            if sub:
                if raw["direct"] is None and not raw["explicit"]:
                    for kk, vv in sub.items():
                        raw["explicit"].setdefault(kk, vv)
                        raw["explicit_src"].setdefault(kk, ptr + "/" + _ptr_escape(k))
                    raw["notes"].append("label text map under '%s' was treated as target text" % k)
                elif raw["original"] is None:
                    # language map cannot be the original; ignore
                    pass
    # basis / position / object
    k, v = _dict_first(item, BASIS_KEYS)
    if v is not None:
        raw["basis"] = " ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else (json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v))
    k, v = _dict_first(item, POS_KEYS)
    if v is not None:
        raw["position"] = v
        if isinstance(v, (dict, list)):
            bb = parse_bbox(v)
            if bb:
                raw["bbox"] = bb
    k, v = _dict_first(item, BBOX_KEYS | {"bboxxyxy", "xyxy", "corners"})
    if v is not None:
        if norm_key(k) in {"bboxxyxy", "xyxy", "corners"} and isinstance(v, (list, tuple)) and len(v) == 4:
            nums = [safe_float(x) for x in v]
            bb = sorted_box(nums) if None not in nums else None
        else:
            bb = parse_bbox(v)
        if bb:
            raw["bbox"] = bb
        elif raw["bbox"] is None:
            raw["notes"].append("bbox value could not be parsed as four numbers")
    k, v = _dict_first(item, OBJ_KEYS)
    if v is not None:
        raw["object"] = " ".join(str(x) for x in v) if isinstance(v, (list, tuple)) else (json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v))
    # constraints / font
    k, v = _dict_first(item, MAXW_ITEM_KEYS)
    if v is not None:
        raw["max_width"] = _constraint_number(v)
    k, v = _dict_first(item, MAXC_ITEM_KEYS)
    if v is not None:
        raw["max_chars"] = _constraint_number(v)
    k, v = _dict_first(item, MINFONT_ITEM_KEYS)
    if v is not None:
        raw["min_font"] = v
    for k, v in item.items():
        if norm_key(k) in FONT_ITEM_KEYS:
            raw["font"] = raw["font"] or {}
            raw["font"][k] = v
    k, v = _dict_first(item, ACTION_KEYS)
    if v is not None:
        raw["action"] = str(v)
    # unknown extra keys
    known = (ID_KEYS | FIG_KEYS | ORIG_KEYS | DIRECT_KEYS | TEXT_AMBIG | ZH_KEYS | EN_KEYS | PAIR_KEYS |
             COMBINED_KEYS | BASIS_KEYS | POS_KEYS | BBOX_KEYS | OBJ_KEYS | FONT_ITEM_KEYS | MAXW_ITEM_KEYS |
             MAXC_ITEM_KEYS | MINFONT_ITEM_KEYS | ACTION_KEYS)
    for k, v in item.items():
        if norm_key(k) not in known:
            raw["extra"][k] = v
    return raw


def parse_labels_container(container, ptr) -> list:
    """Return a list of raw items from various container shapes."""
    items = []
    if container is None:
        return items
    if isinstance(container, list):
        for i, entry in enumerate(container):
            items.append(parse_label_item(entry, ptr + "/" + str(i), i))
        return items
    if isinstance(container, dict):
        # columnar shape: {"original": [...], "en": [...], "zh": [...]}
        col_keys = ORIG_KEYS | DIRECT_KEYS | ZH_KEYS | EN_KEYS | ID_KEYS | POS_KEYS | OBJ_KEYS | BASIS_KEYS | FIG_KEYS
        if container and all(isinstance(v, (list, tuple)) for v in container.values()) and any(norm_key(k) in col_keys for k in container) and any(norm_key(k) in (ORIG_KEYS | DIRECT_KEYS | ZH_KEYS | EN_KEYS) for k in container):
            n = max(len(v) for v in container.values())
            for i in range(n):
                row = {}
                for k, v in container.items():
                    if i < len(v):
                        row[k] = v[i]
                items.append(parse_label_item(row, ptr + "/" + str(i), i))
            return items
        # single label item?
        itemish = {ORIG_KEYS | DIRECT_KEYS | ZH_KEYS | EN_KEYS | POS_KEYS | OBJ_KEYS | BASIS_KEYS | TEXT_AMBIG | ID_KEYS}
        scalars = sum(1 for k, v in container.items() if norm_key(k) in itemish and not isinstance(v, (dict, list)))
        dict_lang = any(norm_key(k) in (PAIR_KEYS | ZH_KEYS | EN_KEYS) for k, v in container.items() if isinstance(v, dict))
        if scalars >= 2 or dict_lang or (scalars >= 1 and len(container) <= 4 and not any(isinstance(v, (list, tuple)) for v in container.values())):
            return [parse_label_item(container, ptr, 0)]
        # mapping: id/original -> item
        for k, v in container.items():
            if isinstance(v, dict):
                raw = parse_label_item(v, ptr + "/" + _ptr_escape(k), len(items))
                if not raw["id"]:
                    raw["id"] = str(k)
                items.append(raw)
            elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
                raw = parse_label_item(v, ptr + "/" + _ptr_escape(k), len(items))
                raw["original"] = raw["original"] or str(k)
                raw["refs"].append(ptr + "/" + _ptr_escape(k))
                items.append(raw)
            elif isinstance(v, (list, tuple)):
                lm = extract_lang_map(v)
                raw = parse_label_item({"original": str(k), "translations": v}, ptr + "/" + _ptr_escape(k), len(items))
                raw["original"] = str(k)
                items.append(raw)
        return items
    return items


def parse_glossary(container, ptr) -> list:
    entries = []
    if container is None:
        return entries
    if isinstance(container, dict):
        # mapping term -> translation(s)
        # skip a lone language-map dict without a term (nothing to attach to)
        for k, v in container.items():
            ref = ptr + "/" + _ptr_escape(k)
            entry = {"original": str(k), "targets": {}, "direct": None, "ref": ref}
            if isinstance(v, dict):
                lm = extract_lang_map(v)
                if lm:
                    entry["targets"] = lm
                else:
                    t = _dict_first(v, {"translation", "target", "correct", "text", "value", "en", "zh"})
                    if t[1] is not None and isinstance(t[1], str):
                        entry["direct"] = t[1]
            elif isinstance(v, (list, tuple)):
                entry["targets"] = extract_lang_map(v)
            elif isinstance(v, str):
                entry["direct"] = v
            entries.append(entry)
        return entries
    if isinstance(container, list):
        for i, item in enumerate(container):
            ref = ptr + "/" + str(i)
            entry = {"original": None, "targets": {}, "direct": None, "ref": ref}
            if isinstance(item, dict):
                k, v = _dict_first(item, {"term", "original", "source", "wrong", "key", "from", "词", "术语", "原文"})
                if v is not None and not isinstance(v, (dict, list)):
                    entry["original"] = str(v)
                lm = extract_lang_map(item)
                if lm:
                    entry["targets"] = lm
                else:
                    k2, v2 = _dict_first(item, DIRECT_KEYS)
                    if isinstance(v2, str):
                        entry["direct"] = v2
                if entry["original"]:
                    entries.append(entry)
            elif isinstance(item, (list, tuple)) and len(item) == 2 and all(isinstance(x, str) for x in item):
                entry["original"] = item[0]
                lm = extract_lang_map(item)
                entry["targets"] = {k: v for k, v in lm.items() if v != item[0]}
                if not entry["targets"]:
                    entry["direct"] = item[1]
                entries.append(entry)
            elif isinstance(item, str) and "=" in item:
                a, b = item.split("=", 1)
                entry["original"], entry["direct"] = a.strip(), b.strip()
                entries.append(entry)
        return entries
    return entries


# --- markdown tables in task.md ------------------------------------------------

def split_md_row(line: str) -> list:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    parts = re.split(r"(?<!\\)\|", s)
    return [p.replace("\\|", "|").strip() for p in parts]


_MD_COL_MAP = [
    ("id", {"id", "编号", "序号", "no", "#", "labelid"}),
    ("original", {"原文", "原文字", "原标签", "original", "错误", "错误文字", "current", "old", "现文字"}),
    ("zh", {"中文", "中文写法", "中文版", "中文标签", "zh", "chinese", "汉语"}),
    ("en", {"英文", "英文写法", "英文版", "英文标签", "en", "english", "英语"}),
    ("direct", {"改为", "正确文字", "正确", "替换为", "替换文字", "修正为", "correct", "corrected", "replacement", "fixed"}),
    ("position", {"位置", "坐标", "区域", "position", "location", "bbox", "坐标位置"}),
    ("object", {"对象", "对应对象", "指向", "object", "attachedto", "所在对象"}),
    ("basis", {"依据", "原因", "来源", "说明", "rule", "basis", "reason", "source"}),
    ("font", {"字体", "字号", "font", "fontsize"}),
]


def _md_col_kind(header: str):
    nk = norm_key(header)
    for kind, names in _MD_COL_MAP:
        if nk in {norm_key(n) for n in names}:
            return kind
    if nk in ("术语", "term", "词", "terminology"):
        return "term"
    return None


def parse_md_tables(text: str | None) -> list:
    tables = []
    if not text:
        return tables
    lines = text.splitlines()
    i = 0
    while i < len(lines) - 1:
        line = lines[i].strip()
        sep = lines[i + 1].strip()
        if line.startswith("|") and re.match(r"^\|?\s*:?-{2,}", sep):
            headers = split_md_row(lines[i])
            kinds = [_md_col_kind(h) for h in headers]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                cells = split_md_row(lines[j])
                if len(cells) < len(headers):
                    cells += [""] * (len(headers) - len(cells))
                rows.append({"cells": cells, "line": j + 1})
                j += 1
            tables.append({"line": i + 1, "headers": headers, "kinds": kinds, "rows": rows})
            i = j
        else:
            i += 1
    return tables


def labels_from_task_tables(text: str | None) -> tuple:
    """Parse markdown tables that look like label correction tables.

    Returns (label_items, glossary_entries, notes).
    """
    labels, gloss, notes = [], [], []
    for t in parse_md_tables(text):
        kinds = t["kinds"]
        if not any(kinds):
            continue
        kind_set = {k for k in kinds if k}
        has_text_col = bool(kind_set & {"original", "direct", "zh", "en"})
        if not has_text_col or len(kind_set) < 2:
            continue
        is_glossary = ("term" in kind_set or ({"zh", "en"} <= kind_set and not (kind_set & {"original", "position", "object", "id", "direct"})))
        if is_glossary:
            for r in t["rows"]:
                row = dict(zip(kinds, r["cells"]))
                term = row.get("term") or row.get("original")
                if not term:
                    continue
                targets = {}
                if row.get("zh"):
                    targets["zh"] = row["zh"]
                if row.get("en"):
                    targets["en"] = row["en"]
                if targets:
                    gloss.append({"original": term, "targets": targets, "direct": None, "ref": "task.md#L%d" % r["line"]})
                elif row.get("direct"):
                    gloss.append({"original": term, "targets": {}, "direct": row["direct"], "ref": "task.md#L%d" % r["line"]})
            continue
        # label table
        for r in t["rows"]:
            row = {}
            for kind, cell in zip(kinds, r["cells"]):
                if kind and cell != "":
                    row.setdefault(kind, cell)
            if not (row.get("original") or row.get("zh") or row.get("en") or row.get("direct")):
                continue
            item = {"_line": r["line"]}
            if row.get("id"):
                item["id"] = row["id"]
            if row.get("original"):
                item["original"] = row["original"]
            if row.get("zh"):
                item["zh"] = row["zh"]
            if row.get("en"):
                item["en"] = row["en"]
            if row.get("direct"):
                item["correct"] = row["direct"]
            if row.get("position"):
                item["position"] = row["position"]
            if row.get("object"):
                item["object"] = row["object"]
            if row.get("basis"):
                item["basis"] = row["basis"]
            if row.get("font"):
                item["font"] = row["font"]
            raw = parse_label_item(item, "task.md#L%d" % r["line"], len(labels))
            raw["refs"] = ["task.md#L%d" % r["line"]]
            labels.append(raw)
    if labels:
        notes.append("parsed %d label row(s) from markdown tables in task.md" % len(labels))
    if gloss:
        notes.append("parsed %d glossary row(s) from markdown tables in task.md" % len(gloss))
    return labels, gloss, notes


# --- font / layout config -------------------------------------------------------

def parse_size_px(v):
    """Return (px_estimate, raw) from 14, '14 pt', '18px', {'size': 14, 'unit': 'pt'}."""
    if v is None or isinstance(v, bool):
        return None, v
    if isinstance(v, (int, float)):
        return float(v), v
    if isinstance(v, dict):
        nd = {norm_key(k): x for k, x in v.items()}
        val = None
        unit = None
        for k in ("size", "value", "fontsize", "pt", "px", "字号"):
            if k in nd and isinstance(nd[k], (int, float, str)):
                val = nd[k]
                break
        for k in ("unit", "units", "单位"):
            if k in nd and isinstance(nd[k], str):
                unit = nd[k]
                break
        if val is None:
            return None, v
        px, _ = parse_size_px(val)
        if px is None:
            return None, v
        if unit and unit.lower() in ("pt", "point", "points"):
            px = px * 96.0 / 72.0
        return px, v
    if isinstance(v, str):
        m = re.search(r"(-?\d+(?:\.\d+)?)\s*(pt|px|点|像素)?", v, re.I)
        if not m:
            return None, v
        num = float(m.group(1))
        unit = (m.group(2) or "").lower()
        if unit in ("pt", "点"):
            return num * 96.0 / 72.0, v
        return num, v
    return None, v


def parse_font_requirements(case_obj, task_text, warnings) -> dict:
    font = {"family": None, "size": None, "size_px": None, "min_size": None, "min_size_px": None,
            "raw": [], "source": None, "requirement_text": None}
    found = _find_value(case_obj, FONT_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        path, key, val = found
        font["raw"].append(val)
        font["source"] = path
        if isinstance(val, str):
            # "Arial 12 pt" or "字体：Arial"
            m = re.search(r"(?:font\s*(?:family)?|字体)\s*[:：]\s*([^,，;；]+)", val, re.I)
            fam = m.group(1).strip() if m else val.strip()
            # if the whole string looks like only a size, do not call it family
            if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:pt|px)?", fam, re.I):
                font["size"] = fam
            else:
                # split trailing size from family string
                ms = re.search(r"(\d+(?:\.\d+)?\s*(?:pt|px))\s*$", fam, re.I)
                if ms:
                    font["size"] = ms.group(1)
                    fam = fam[:ms.start()].strip(" ,，;；")
                font["family"] = fam or None
        elif isinstance(val, (list, tuple)):
            # prefer first string as family; dict entries parsed recursively
            for entry in val:
                if isinstance(entry, str) and font["family"] is None:
                    font["family"] = entry.strip()
                elif isinstance(entry, dict):
                    sub = parse_font_requirements({"font": entry}, "", warnings)
                    for k in ("family", "size", "size_px"):
                        if font[k] is None and sub.get(k) is not None:
                            font[k] = sub.get(k)
            font["raw"] = [val]
        elif isinstance(val, dict):
            nd = {norm_key(k): v for k, v in val.items()}
            for k in ("family", "fontfamily", "font", "name", "字体", "fontname"):
                if k in nd and isinstance(nd[k], str):
                    font["family"] = nd[k]
                    break
            unit = None
            for k in ("unit", "units", "单位"):
                if k in nd and isinstance(nd[k], str):
                    unit = nd[k]
                    break
            for k in ("size", "fontsize", "字号", "pt", "px"):
                if k in nd and nd[k] is not None:
                    font["size"] = nd[k]
                    if k in ("pt", "px") and unit is None:
                        unit = k
                    break
            if unit and font["size"] is not None and isinstance(font["size"], (int, float)):
                font["size"] = "%s %s" % (font["size"], unit)
            elif unit and isinstance(font["size"], str) and not re.search(r"(pt|px|点|像素)", font["size"], re.I):
                font["size"] = "%s %s" % (font["size"], unit)
            for k in ("minsize", "minfontsize", "minimum", "最小字号"):
                if k in nd and nd[k] is not None:
                    font["min_size"] = nd[k]
                    break
            req = None
            for k in ("requirements", "requirement", "description", "desc", "说明", "要求"):
                if k in nd and isinstance(nd[k], str):
                    req = nd[k]
                    break
            if req:
                font["requirement_text"] = req
    # task.md explicit lines
    if task_text:
        for i, line in enumerate(task_text.splitlines(), 1):
            m = re.search(r"(?:字体|font(?:\s+family)?)\s*[:：]\s*([^\n。；;]+)", line, re.I)
            if m and font["family"] is None:
                font["family"] = m.group(1).strip(" *`")
                if font["source"] is None:
                    font["source"] = "task.md#L%d" % i
            m2 = re.search(r"(?:字号|font[\s-]*size|字号大小)\s*[:：]\s*(\d+(?:\.\d+)?\s*(?:pt|px)?)", line, re.I)
            if m2 and font["size"] is None:
                font["size"] = m2.group(1)
                if font["source"] is None:
                    font["source"] = "task.md#L%d" % i
    font["size_px"], _ = parse_size_px(font["size"]) if font["size"] is not None else (None, None)
    font["min_size_px"], _ = parse_size_px(font["min_size"]) if font["min_size"] is not None else (None, None)
    # typography requirement text: keep raw JSON short
    if font["raw"] and not font["requirement_text"]:
        try:
            font["requirement_text"] = json.dumps(font["raw"][0], ensure_ascii=False)
        except Exception:
            font["requirement_text"] = str(font["raw"][0])
    return font


def parse_layout_config(case_obj, task_text, warnings) -> dict:
    cfg = {"default_max_em": DEFAULT_MAX_EM, "max_chars": None, "max_width_px": None,
           "max_chars_source": None, "max_width_source": None,
           "bilingual_order": ["zh", "en"], "bilingual_order_source": "default (zh above en)",
           "bilingual_style": "two_line", "bilingual_separator": " / ", "bilingual_style_source": "default (two lines)",
           "obstacles": [], "obstacles_source": None}
    found = _find_value(case_obj, MAXCHARS_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        val = _constraint_number(found[2])
        if val and val > 0:
            cfg["max_chars"] = val
            cfg["max_chars_source"] = found[0]
    found = _find_value(case_obj, MAXWIDTH_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        val = _constraint_number(found[2])
        if val and val > 0:
            cfg["max_width_px"] = val
            cfg["max_width_source"] = found[0]
    found = _find_value(case_obj, BILINGUAL_ORDER_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        ls = language_set_from_value(found[2])
        txt = str(found[2])
        if ls == {"zh", "en"}:
            zpos = min([i for i in (txt.find("zh"), txt.find("中文"), txt.find("chinese")) if i >= 0] or [10 ** 6])
            epos = min([i for i in (txt.find("en"), txt.find("英文"), txt.find("english")) if i >= 0] or [10 ** 6])
            if isinstance(found[2], dict):
                keys = [k for k in found[2].keys()]
                zpos = min([i for i, k in enumerate(keys) if language_set_from_value(str(k)) == {"zh"}] or [10 ** 6])
                epos = min([i for i, k in enumerate(keys) if language_set_from_value(str(k)) == {"en"}] or [10 ** 6])
            cfg["bilingual_order"] = ["zh", "en"] if zpos <= epos else ["en", "zh"]
            cfg["bilingual_order_source"] = found[0]
    else:
        # prose in task.md
        if task_text:
            for i, line in enumerate(task_text.splitlines(), 1):
                low = line.lower()
                if re.search(r"(中文|chinese)[^\n]{0,8}(在上|在前|on top|first|above)|(英文|english)[^\n]{0,8}(在下|在后|below|second)", line, re.I):
                    cfg["bilingual_order"] = ["zh", "en"]
                    cfg["bilingual_order_source"] = "task.md#L%d" % i
                    break
                if re.search(r"(英文|english)[^\n]{0,8}(在上|在前|on top|first|above)|(中文|chinese)[^\n]{0,8}(在下|在后|below|second)", line, re.I):
                    cfg["bilingual_order"] = ["en", "zh"]
                    cfg["bilingual_order_source"] = "task.md#L%d" % i
                    break
    found = _find_value(case_obj, BILINGUAL_STYLE_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        txt = str(found[2]).strip()
        low = txt.lower()
        if re.search(r"(inline|single.?line|one.?line|same.?line|一行|同一行|同行)", low):
            cfg["bilingual_style"] = "inline"
            cfg["bilingual_style_source"] = found[0]
        elif re.search(r"(two.?line|multi.?line|stack|newline|两行|上下|换行)", low):
            cfg["bilingual_style"] = "two_line"
            cfg["bilingual_style_source"] = found[0]
        if norm_key(found[1]) in {"bilingualseparator", "separator", "joiner", "分隔符"} and txt:
            cfg["bilingual_separator"] = txt
            if norm_key(found[1]) != "bilingualstyle":
                cfg["bilingual_style"] = "inline" if "\n" not in txt else "two_line"
    elif task_text:
        for i, line in enumerate(task_text.splitlines(), 1):
            if re.search(r"(中英双语|双语|bilingual)", line, re.I) and re.search(r"(同一行|同行|一行|same line|inline|one line)", line, re.I):
                cfg["bilingual_style"] = "inline"
                cfg["bilingual_style_source"] = "task.md#L%d" % i
                break
    found = _find_value(case_obj, OBSTACLE_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found:
        val = found[2]
        boxes = []
        if isinstance(val, list) and len(val) == 4 and all(isinstance(x, (int, float, str)) for x in val):
            seq = [val]
        else:
            seq = val if isinstance(val, list) else [val]
        for entry in seq:
            if isinstance(entry, dict) and ("bbox" in {norm_key(k) for k in entry} or "box" in {norm_key(k) for k in entry}):
                bb = parse_bbox(entry.get("bbox") or entry.get("box"))
            else:
                bb = parse_bbox(entry)
            if bb:
                boxes.append(bb)
        if boxes:
            cfg["obstacles"] = boxes
            cfg["obstacles_source"] = found[0]
    return cfg


# ---------------------------------------------------------------------------
# case model construction
# ---------------------------------------------------------------------------

def inventory_files(root) -> list:
    root = Path(root)
    out = []
    if not root.is_dir():
        return out
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(part.startswith(".") for part in Path(rel).parts):
            continue
        ext = p.suffix.lower()
        name = p.name.lower()
        if ext in IMAGE_EXTS:
            kind = "image"
        elif name == "case.json":
            kind = "case"
        elif name == "task.md":
            kind = "task"
        elif ext == ".json":
            kind = "json"
        elif ext in (".md", ".txt", ".yaml", ".yml"):
            kind = "doc"
        else:
            kind = "other"
        entry = {"rel": rel, "path": str(p.resolve()), "size": p.stat().st_size, "ext": ext, "kind": kind,
                 "format": None, "width": None, "height": None, "sha256": None}
        if kind in ("image", "case", "task", "json", "doc") and p.stat().st_size <= 64 * 1024 * 1024:
            try:
                entry["sha256"] = sha256_file(p)
            except Exception:
                pass
        if kind == "image":
            info = image_info(p)
            entry.update({k: info.get(k) for k in ("format", "width", "height")})
        out.append(entry)
    return out


def choose_primary_figure(case_obj, task_text, files, warnings):
    imgs = [f for f in files if f.get("kind") == "image"]
    if not imgs:
        return None, []
    refs = []
    for _, val in _walk_json(case_obj, max_depth=5):
        if isinstance(val, str):
            v = val.strip()
            if len(v) <= 200 and re.search(r"\.(png|jpe?g|webp|bmp|gif|tiff?|svg)$", v, re.I):
                refs.append(v.replace("\\", "/"))
    text_refs = []
    if task_text:
        text_refs = [m.group(0) for m in re.finditer(r"[\w\-./]+\.(?:png|jpe?g|webp|bmp)", task_text, re.I)]

    def score(f):
        rel = f["rel"]
        base = os.path.basename(rel)
        low = rel.lower()
        sc = 0.0
        if any(r == rel or r.endswith("/" + rel) or os.path.basename(r) == base for r in refs):
            sc += 10
        if any(os.path.basename(r) == base for r in text_refs):
            sc += 6
        if re.search(r"(figure|fig|image|plot|chart|original|input|raw|source|原图|图片|图稿)", low):
            sc += 3
        if re.search(r"(icon|logo|legend|thumb|preview|output|edited|结果|输出)", low):
            sc -= 2
        if f.get("format") in ("png", "jpeg"):
            sc += 2
        if f.get("width") and f.get("height"):
            sc += 1
        sc -= 0.5 * rel.count("/")
        return sc

    ranked = sorted(imgs, key=lambda f: (-score(f), f["rel"]))
    primary, others = ranked[0], ranked[1:]
    if others:
        warnings.append("multiple input images found; only primary '%s' is processed, others are listed but not edited: %s"
                        % (primary["rel"], ", ".join(o["rel"] for o in others)))
    return primary, others


def merge_raw_items(base_list, extra_list, override=False) -> list:
    by_id = {r["id"]: r for r in base_list if r.get("id")}
    by_orig = {_clean_orig(r["original"]): r for r in base_list if r.get("original") is not None}
    for ex in extra_list:
        tgt = None
        if ex.get("id") and ex["id"] in by_id:
            tgt = by_id[ex["id"]]
        elif ex.get("original") is not None and _clean_orig(ex["original"]) in by_orig:
            tgt = by_orig[_clean_orig(ex["original"])]
        if tgt is None:
            if override or not base_list:
                base_list.append(ex)
            continue
        for k in ("original", "direct", "combined", "basis", "position", "object", "font",
                  "max_width", "max_chars", "min_font", "bbox", "figure", "action",
                  "direct_src", "combined_src"):
            if ex.get(k) not in (None, "", {}):
                if override or tgt.get(k) in (None, "", {}):
                    tgt[k] = ex[k]
        for lang, val in (ex.get("explicit") or {}).items():
            if override or lang not in tgt["explicit"]:
                tgt["explicit"][lang] = val
                if ex.get("explicit_src", {}).get(lang):
                    tgt.setdefault("explicit_src", {})[lang] = ex["explicit_src"][lang]
        tgt["refs"] = list(tgt.get("refs", [])) + list(ex.get("refs", []))
    return base_list


def _target_sources_ref(raw, kind, lang=None):
    if kind == "explicit":
        return raw.get("explicit_src", {}).get(lang) or (raw.get("refs") or ["$"])[0]
    if kind == "direct":
        return raw.get("direct_src") or (raw.get("refs") or ["$"])[0]
    if kind == "combined":
        return raw.get("combined_src") or (raw.get("refs") or ["$"])[0]
    return (raw.get("refs") or ["$"])[0]


def resolve_label_core(raw, mode, gloss_map) -> dict:
    rec = {
        "id": raw["id"], "figure": raw.get("figure"), "original": raw.get("original"),
        "explicit": dict(raw.get("explicit") or {}), "direct": raw.get("direct"), "combined": raw.get("combined"),
        "targets": {}, "given": {}, "display": {}, "target_sources": {}, "markup": {},
        "combined_raw": None, "combined_display": None,
        "basis": raw.get("basis"), "position": raw.get("position"), "object": raw.get("object"),
        "bbox": raw.get("bbox"), "font_raw": raw.get("font"), "max_width": raw.get("max_width"),
        "max_chars": raw.get("max_chars"), "min_font": raw.get("min_font"), "action": raw.get("action"),
        "source_refs": list(raw.get("refs") or []), "notes": list(raw.get("notes") or []),
        "extra": raw.get("extra") or {}, "issues": [], "status": "ok", "mode": mode, "layout": None,
    }
    explicit = rec["explicit"]
    direct = rec["direct"]
    combined = rec["combined"]
    # glossary fill (exact original match only; never fuzzy translation)
    if rec["original"] is not None and gloss_map:
        g = gloss_map.get(_clean_orig(rec["original"]))
        if g:
            rec["source_refs"].append(g["ref"])
            for lang, val in (g.get("targets") or {}).items():
                if lang in ("zh", "en") and not explicit.get(lang):
                    explicit[lang] = val
                    rec["target_sources"][lang] = g["ref"] + "/" + lang
            if g.get("direct") and direct is None and not explicit and mode == "single":
                direct = g["direct"]
                rec["target_sources"]["direct"] = g["ref"]
            rec["notes"].append("target text filled from glossary entry '%s' (%s)" % (g["original"], g["ref"]))
    req_langs = {"zh": ["zh"], "en": ["en"], "bilingual": ["zh", "en"], "single": ["single"]}[mode]

    def source_for(lang):
        if lang in rec["target_sources"]:
            return rec["target_sources"][lang]
        if lang in explicit:
            return _target_sources_ref(raw, "explicit", lang)
        if direct is not None:
            return _target_sources_ref(raw, "direct")
        return _target_sources_ref(raw, "combined")

    if mode == "bilingual":
        if combined is None and not explicit and direct is not None and "\n" in direct:
            combined = direct
        if combined is None and direct is not None and len(explicit) == 1:
            # one language given explicitly + one generic replacement: the replacement fills the missing language
            missing = "en" if "zh" in explicit else "zh"
            explicit[missing] = direct
            rec["target_sources"][missing] = _target_sources_ref(raw, "direct")
            rec["notes"].append("generic replacement text was used for the missing '%s' side (explicit %s text was given)" % (missing, "zh" if missing == "en" else "en"))
        if combined is not None:
            rec["combined_raw"] = combined
            rec["target_sources"]["bilingual"] = source_for("bilingual")
            rec["given"]["bilingual"] = combined
        else:
            for lang in req_langs:
                val = explicit.get(lang)
                if val is not None:
                    rec["targets"][lang] = val
                    rec["given"][lang] = val
                    rec["target_sources"][lang] = source_for(lang)
    elif mode in ("zh", "en"):
        val = explicit.get(mode)
        if val is not None:
            rec["targets"][mode] = val
            rec["given"][mode] = val
            rec["target_sources"][mode] = source_for(mode)
        elif direct is not None:
            rec["targets"][mode] = direct
            rec["given"][mode] = direct
            rec["target_sources"][mode] = _target_sources_ref(raw, "direct")
        elif combined is not None and mode == "single":
            pass
    else:  # single
        if combined is not None:
            rec["combined_raw"] = combined
            rec["combined_display"] = combined
            rec["given"]["single"] = combined
            rec["target_sources"]["single"] = source_for("single")
        elif direct is not None:
            rec["targets"]["single"] = direct
            rec["given"]["single"] = direct
            rec["target_sources"]["single"] = source_for("single")
        elif explicit:
            pick = "zh" if "zh" in explicit else next(iter(explicit))
            rec["targets"]["single"] = explicit[pick]
            rec["given"]["single"] = explicit[pick]
            rec["target_sources"]["single"] = source_for(pick)
            rec["notes"].append("single-text mode picked the '%s' field as the case-given text" % pick)

    # markup conversion + lint
    for lang, val in rec["targets"].items():
        mk = convert_markup(val)
        rec["display"][lang] = mk["display"]
        rec["markup"][lang] = mk
        issues = lint_target(val, mk["display"], lang=("en" if lang == "en" else None), markup=mk)
        for it in issues:
            it["language"] = lang
        rec["issues"].extend(issues)
    if rec["combined_raw"] is not None:
        mk = convert_markup(rec["combined_raw"])
        rec["combined_display"] = mk["display"]
        rec["markup"]["bilingual"] = mk
        issues = lint_target(rec["combined_raw"], mk["display"], lang=None, markup=mk)
        for it in issues:
            it["language"] = "bilingual"
        rec["issues"].extend(issues)

    # missing target checks
    if mode == "bilingual" and rec["combined_raw"] is None:
        for lang in req_langs:
            if lang not in rec["targets"]:
                rec["issues"].append({"code": "missing_target_%s" % lang, "severity": "error",
                                      "language": lang,
                                      "message": "required %s target text is missing from the case input; the label is left unchanged (no translation is invented)" % lang})
    elif mode in ("zh", "en", "single"):
        if mode == "single":
            if "single" not in rec["targets"] and rec["combined_raw"] is None:
                rec["issues"].append({"code": "missing_target", "severity": "error", "language": "single",
                                      "message": "no case-given target text for this label; the label is left unchanged"})
        elif mode not in rec["targets"]:
            rec["issues"].append({"code": "missing_target_%s" % mode, "severity": "error", "language": mode,
                                  "message": "required %s target text is missing from the case input; the label is left unchanged (no translation is invented)" % mode})
    if rec["original"] is None:
        rec["issues"].append({"code": "original_missing", "severity": "info", "language": None,
                              "message": "the case does not give the previous text; read it from the input image if an 'original -> corrected' record is required"})
    sev = max_issue_severity(rec["issues"])
    rec["status"] = "unresolved" if sev == "error" else ("warning" if sev == "warn" else "ok")
    if not rec["basis"]:
        srcs = sorted(set(rec["target_sources"].values()))
        if srcs:
            rec["basis"] = "输入给定文字（%s）；输入未提供额外文字依据" % "; ".join(srcs)
        else:
            rec["basis"] = "输入未提供依据/目标文字"
    return rec


def finalize_label_layout(rec, font_cfg, layout_cfg, canvas, other_boxes) -> None:
    """Compute line breaks, estimated font scale and placement for one label."""
    mode = rec["mode"]
    fam = font_cfg.get("family")
    size_raw = font_cfg.get("size")
    size_px = font_cfg.get("size_px")
    min_size_px = font_cfg.get("min_size_px")
    if rec.get("font_raw"):
        lf = parse_font_requirements({"font": rec["font_raw"]}, "", [])
        if lf.get("family"):
            fam = lf["family"]
        if lf.get("size_px") is not None:
            size_px = lf["size_px"]
            size_raw = lf["size"]
        if lf.get("min_size_px") is not None:
            min_size_px = lf["min_size_px"]
    min_scale = DEFAULT_MIN_SCALE
    if min_size_px and size_px and size_px > 0:
        min_scale = max(0.5, min(1.0, min_size_px / size_px))
    if rec.get("min_font") is not None:
        mpx, _ = parse_size_px(rec["min_font"])
        if mpx and size_px and size_px > 0:
            min_scale = max(0.5, min(1.0, mpx / size_px))
        elif mpx and not size_px:
            min_size_px = mpx

    max_w_px = rec.get("max_width") if rec.get("max_width") else layout_cfg.get("max_width_px")
    max_w_src = "label.max_width" if rec.get("max_width") else layout_cfg.get("max_width_source")
    max_chars = rec.get("max_chars") if rec.get("max_chars") else layout_cfg.get("max_chars")
    max_chars_src = "label.max_chars" if rec.get("max_chars") else layout_cfg.get("max_chars_source")
    bbox = rec.get("bbox")
    if bbox and canvas:
        bbox = [max(0.0, min(float(bbox[0]), canvas[0])), max(0.0, min(float(bbox[1]), canvas[1])),
                max(0.0, min(float(bbox[2]), canvas[0])), max(0.0, min(float(bbox[3]), canvas[1]))]
    rec["bbox"] = bbox

    # effective max line width in em (per language: CJK and Latin differ)
    max_w_em = None
    max_w_em_src = None
    if max_w_px and size_px:
        max_w_em = max_w_px / size_px
        max_w_em_src = "max_width_px=%s / font_size_px=%.1f (%s)" % (max_w_px, size_px, max_w_src)
    elif max_w_px and not size_px:
        rec["notes"].append("max_width was given but font size is unknown; default em limit is used for wrapping")

    def _lang_limit(text):
        ems, srcs = [], []
        if max_chars:
            ideo = cjk_ideograph_count(text)
            non_space = len(re.sub(r"\s", "", text))
            cjk_heavy = ideo > 0 and ideo >= max(1, non_space) * 0.3
            ems.append(max_chars * (1.0 if cjk_heavy else 0.56))
            srcs.append("max_chars=%s x %s (%s)" % (max_chars, "1.0 em/CJK" if cjk_heavy else "0.56 em/Latin", max_chars_src))
        if max_w_em is not None:
            ems.append(max_w_em)
            srcs.append(max_w_em_src)
        if ems:
            return min(ems), "; ".join(srcs)
        d = layout_cfg.get("default_max_em", DEFAULT_MAX_EM)
        return d, "default %.0f em (no explicit width/char constraint)" % d

    order = layout_cfg.get("bilingual_order", ["zh", "en"])
    lines_by_lang = {}
    combined_lines = None
    inline_text = None
    limits = {}  # key -> (em limit, source)
    if rec.get("combined_raw") is not None:
        lim, src = _lang_limit(rec.get("combined_display") or "")
        limits["combined"] = (lim, src)
        w = wrap_text(rec.get("combined_display"), lim)
        combined_lines = w["lines"]
        full_lines = combined_lines
    elif mode == "bilingual":
        if layout_cfg.get("bilingual_style") == "inline":
            sep = layout_cfg.get("bilingual_separator", " / ")
            inline_text = sep.join(rec["display"][l] for l in order if l in rec["display"])
            lim, src = _lang_limit(inline_text)
            limits["combined"] = (lim, src)
            w = wrap_text(inline_text, lim)
            combined_lines = w["lines"]
            full_lines = combined_lines
        else:
            full_lines = []
            for lang in order:
                if lang in rec["display"]:
                    lim, src = _lang_limit(rec["display"][lang])
                    limits[lang] = (lim, src)
                    w = wrap_text(rec["display"][lang], lim)
                    lines_by_lang[lang] = w["lines"]
                    full_lines.extend(w["lines"])
    elif mode == "single":
        if "single" in rec["display"]:
            lim, src = _lang_limit(rec["display"]["single"])
            limits["single"] = (lim, src)
            w = wrap_text(rec["display"]["single"], lim)
            lines_by_lang["single"] = w["lines"]
            full_lines = w["lines"]
        else:
            full_lines = []
    else:
        if mode in rec["display"]:
            lim, src = _lang_limit(rec["display"][mode])
            limits[mode] = (lim, src)
            w = wrap_text(rec["display"][mode], lim)
            lines_by_lang[mode] = w["lines"]
            full_lines = w["lines"]
        else:
            full_lines = []

    max_line_em = max([text_width_em(l) for l in full_lines] or [0.0])
    need_scale = 1.0
    if combined_lines is not None:
        lim = limits.get("combined", (layout_cfg.get("default_max_em", DEFAULT_MAX_EM), ""))[0]
        if max_line_em > lim + 0.02:
            need_scale = min(need_scale, lim / max_line_em)
    else:
        for lang, lines_l in lines_by_lang.items():
            lim = limits.get(lang, (layout_cfg.get("default_max_em", DEFAULT_MAX_EM), ""))[0]
            lw = max([text_width_em(x) for x in lines_l] or [0.0])
            if lw > lim + 0.02:
                need_scale = min(need_scale, lim / lw)
    scale = max(min_scale, min(1.0, need_scale)) if need_scale < 1.0 else 1.0
    fits = max_line_em > 0
    if fits:
        if combined_lines is not None:
            lim = limits.get("combined", (DEFAULT_MAX_EM, ""))[0]
            fits = max_line_em * scale <= lim + 0.05
        else:
            for lang, lines_l in lines_by_lang.items():
                lim = limits.get(lang, (DEFAULT_MAX_EM, ""))[0]
                lw = max([text_width_em(x) for x in lines_l] or [0.0])
                if lw * scale > lim + 0.05:
                    fits = False
                    break
    if limits:
        max_em = min(l[0] for l in limits.values())
        max_em_source = "; ".join(src for _, src in limits.values())
        max_em_by_lang = {k: round(v[0], 2) for k, v in limits.items()}
    else:
        max_em = layout_cfg.get("default_max_em", DEFAULT_MAX_EM)
        max_em_source = "default %.0f em (no explicit width/char constraint)" % max_em
        max_em_by_lang = {}

    est_w = est_h = None
    if size_px:
        est_w = max_line_em * size_px * scale
        est_h = len(full_lines) * LINE_HEIGHT_EM * size_px * scale
    placement = {"box": None, "mode": "not_estimated", "collision": False}
    if bbox is not None:
        if est_w and est_h:
            placement = place_text_block(bbox, est_w, est_h, canvas, obstacles=other_boxes,
                                         gap=max(2.0, 0.15 * size_px * scale))
        else:
            placement = {"box": None, "mode": "bbox_without_font_size", "collision": False}

    if not fits:
        rec["issues"].append({"code": "layout_overflow", "severity": "warn", "language": None,
                              "message": "even at %.0f%% of the font size an unbreakable token exceeds the estimated line limit (%.1f em > %.1f em)"
                                         % (min_scale * 100, max_line_em * scale, max_em)})
    if placement.get("collision"):
        rec["issues"].append({"code": "layout_collision", "severity": "warn", "language": None,
                              "message": "estimated text block still overlaps an explicit obstacle or another label box after trying shifts"})
    elif str(placement.get("mode", "")).startswith("shift_"):
        rec["issues"].append({"code": "layout_shift", "severity": "info", "language": None,
                              "message": "estimated text block shifted away from the original centre to avoid an obstacle (%s)" % placement.get("mode")})

    rec["layout"] = {
        "mode": mode,
        "lines": full_lines,
        "lines_by_lang": lines_by_lang,
        "combined": combined_lines is not None or inline_text is not None,
        "inline": inline_text,
        "line_count": len(full_lines),
        "max_line_em": round(max_line_em, 3),
        "max_em": round(max_em, 2),
        "max_em_by_lang": max_em_by_lang,
        "max_em_source": max_em_source,
        "bilingual_order": order if mode == "bilingual" else None,
        "font": {"family": fam, "size_raw": size_raw, "size_px": size_px, "min_size_px": min_size_px},
        "font_scale": round(scale, 4),
        "min_scale": round(min_scale, 3),
        "estimated_width_px": round(est_w, 1) if est_w is not None else None,
        "estimated_height_px": round(est_h, 1) if est_h is not None else None,
        "fits": bool(fits),
        "placement": placement,
        "constraints": {"max_width_px": max_w_px, "max_width_source": max_w_src,
                         "max_chars": max_chars, "max_chars_source": max_chars_src,
                         "bbox": bbox},
    }
    sev = max_issue_severity(rec["issues"])
    rec["status"] = "unresolved" if sev == "error" else ("warning" if sev == "warn" else "ok")


def collect_output_candidates(case_obj, task_text, contract) -> list:
    cands = []
    for pat in (contract or {}).get("file_patterns", []):
        if re.search(r"\.(png|jpe?g|webp|bmp|gif)$", pat, re.I) and "*" not in pat:
            cands.append((pat, "output_contract"))
    for path, val in _walk_json(case_obj, max_depth=4):
        if isinstance(val, str) and len(val) <= 160 and re.search(r"\.(png|jpe?g|webp|bmp|gif)$", val.strip(), re.I):
            if re.search(r"(output|save|result|edited|corrected|输出|保存)", path, re.I):
                cands.append((val.strip(), "case.json:" + path))
    if task_text:
        rx = re.compile(r"(?:输出|保存为|保存到|保存|生成|写入|导出|output|save(?:\s+as|\s+to)?|write(?:\s+to)?|deliver)[^\n]{0,60}?([\w\-./]+\.(?:png|jpe?g|webp|bmp))", re.I)
        for m in rx.finditer(task_text):
            cands.append((m.group(1), "task.md"))
    seen, out = set(), []
    for name, src in cands:
        key = name.replace("\\", "/").lower()
        if key not in seen:
            seen.add(key)
            out.append((name, src))
    return out


def mode_of_filename(name: str):
    base = os.path.basename(str(name)).lower()
    if re.search(r"(bilingual|zh[-_]?en|en[-_]?zh|双语|中英|both)", base):
        return "bilingual"
    if re.search(r"(^|[_\-.])zh([_\-.@]|$)|chinese|中文", base):
        return "zh"
    if re.search(r"(^|[_\-.])en([_\-.@]|$)|english|英文", base):
        return "en"
    if re.search(r"(^|[_\-.])single([_\-.@]|$)|edited|corrected|fixed|修正|改", base):
        return "single"
    return None


def choose_output_filename(case_obj, task_text, contract, primary, mode, output_dir):
    if primary and primary.get("rel"):
        src_name = primary["rel"]
        stem = Path(src_name).stem
        ext = Path(src_name).suffix.lower() or ".png"
    elif primary and primary.get("format"):
        stem, ext = "figure", ".png"
    else:
        stem, ext = "figure", ".png"
    default = "%s_%s%s" % (stem, "edited" if mode == "single" else mode, ext)
    cands = collect_output_candidates(case_obj, task_text, contract)
    hint = [c for c in cands if mode_of_filename(c[0]) == mode]
    neutral = [c for c in cands if mode_of_filename(c[0]) is None]
    chosen, src = None, "default"
    if hint:
        chosen, src = hint[0]
    elif len(cands) == 1 and len(neutral) == 1:
        chosen, src = neutral[0]
    elif len(neutral) == 1 and not any(mode_of_filename(c[0]) for c in cands):
        chosen, src = neutral[0]
    if chosen:
        name = chosen.replace("\\", "/").strip()
        if re.match(r"^[A-Za-z]:", name) or name.startswith("/"):
            try:
                name = Path(name).resolve().relative_to(Path(output_dir).resolve()).as_posix()
            except Exception:
                name = os.path.basename(name)
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts) or not parts:
            name = os.path.basename(name)
        else:
            name = "/".join(parts)
        if re.search(r"\.(png|jpe?g|webp|bmp|gif)$", name, re.I):
            return name, src
    return default, "default"


def build_case_model(*, input_dir, work_dir, output_dir, case_obj, task_text, files,
                     labels_override=None, language_override="auto", case_text=None) -> dict:
    """Parse everything available into one normalised, JSON-serialisable model."""
    warnings, notes = [], []
    if not isinstance(case_obj, dict):
        if case_obj is not None:
            warnings.append("case.json root is not a JSON object; its content is ignored")
        case_obj = {}
    # ---- case_id
    found = _find_value(case_obj, CASEID_KEYS, max_depth=2, skip_norm_keys=SKIP_GLOBAL, path="$")
    case_id = None
    case_id_source = None
    if found and not isinstance(found[2], (dict, list)):
        case_id = str(found[2])
        case_id_source = found[0]
    if not case_id:
        case_id = "unspecified-case"
        warnings.append("case_id not found in case.json; using 'unspecified-case'")
    # ---- labels from case.json
    found_l = _find_value(case_obj, LABEL_CONTAINER_KEYS, max_depth=3,
                          skip_norm_keys={"glossary", "terms", "translations", "termtable", "bilingualtable",
                                          "dictionary", "mapping", "pairs", "glossarytable", "contract",
                                          "outputcontract"}, path="$")
    raw_items = []
    if found_l:
        raw_items = parse_labels_container(found_l[2], found_l[0])
    else:
        warnings.append("no labels container found in case.json; falling back to task.md tables / labels override")
    # ---- task.md tables
    task_labels, task_gloss, tnotes = labels_from_task_tables(task_text)
    notes.extend(tnotes)
    if raw_items:
        raw_items = merge_raw_items(raw_items, task_labels, override=False)
    else:
        raw_items = task_labels
    # ---- glossary
    glossary = []
    found_g = _find_value(case_obj, GLOSSARY_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    if found_g:
        glossary += parse_glossary(found_g[2], found_g[0])
    glossary += task_gloss
    gloss_map = {}
    for g in glossary:
        if g.get("original") is not None:
            key = _clean_orig(g["original"])
            if key and key not in gloss_map:
                gloss_map[key] = g
    # ---- labels override
    ov_lang_mode = None
    if labels_override is not None:
        ov_obj = labels_override
        ov_items = []
        ov_ptr = "labels_override.json"
        if isinstance(ov_obj, dict):
            lf = _find_value(ov_obj, LANG_KEYS, max_depth=1, skip_norm_keys=SKIP_GLOBAL, path="$")
            if lf:
                ov_lang_mode = mode_from_languages(language_set_from_value(lf[2]))
            lc = _find_value(ov_obj, LABEL_CONTAINER_KEYS, max_depth=1, skip_norm_keys=set(), path="$")
            if lc:
                ov_items = parse_labels_container(lc[2], ov_ptr + lc[0][1:])
            else:
                ov_items = parse_labels_container(ov_obj, ov_ptr)
        elif isinstance(ov_obj, list):
            ov_items = parse_labels_container(ov_obj, ov_ptr)
        for it in ov_items:
            it["refs"] = [ov_ptr + ":" + r for r in it.get("refs", [])]
            it["direct_src"] = (ov_ptr + ":" + it["direct_src"]) if it.get("direct_src") else None
            it["combined_src"] = (ov_ptr + ":" + it["combined_src"]) if it.get("combined_src") else None
            it["explicit_src"] = {k: ov_ptr + ":" + v for k, v in (it.get("explicit_src") or {}).items()}
        raw_items = merge_raw_items(raw_items, ov_items, override=True)
    # ---- drop empty labels + assign unique ids
    raw_items = [r for r in raw_items if any([r.get("original"), r.get("direct"), r.get("explicit"),
                                              r.get("combined"), r.get("position"), r.get("object")])]
    used = set()
    for i, r in enumerate(raw_items):
        if not r.get("id"):
            r["id"] = "L%02d" % (i + 1)
        base = str(r["id"])
        k = 2
        while r["id"] in used:
            r["id"] = "%s_%d" % (base, k)
            k += 1
        used.add(r["id"])
    # ---- language requirement
    override_mode = None
    if language_override and language_override != "auto":
        override_mode = language_override
    task_lang = detect_language_from_task(task_text)
    case_lang_found = _find_value(case_obj, LANG_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    case_mode = None
    if case_lang_found:
        case_mode = mode_from_languages(language_set_from_value(case_lang_found[2]))
    if task_lang.get("conflict"):
        warnings.append("task.md mentions more than one output language; the language requirement is ambiguous")
    if case_mode and task_lang.get("mode") and task_lang["mode"] != case_mode:
        warnings.append("task.md language statement (%s) differs from the case.json language field (%s); case.json wins"
                        % (task_lang["mode"], case_mode))
    mode, lang_source = None, None
    if override_mode:
        mode, lang_source = override_mode, "command line --language"
    elif case_mode:
        mode, lang_source = case_mode, case_lang_found[0]
    elif ov_lang_mode:
        mode, lang_source = ov_lang_mode, "labels_override.json"
    elif task_lang.get("mode"):
        mode = task_lang["mode"]
        lang_source = "task.md#L%d" % task_lang["evidence"][0]["line"]
    else:
        lang_fields = set()
        any_direct = any(r.get("direct") is not None for r in raw_items)
        any_combined = any(r.get("combined") is not None for r in raw_items)
        for r in raw_items:
            for l in (r.get("explicit") or {}):
                if l in ("zh", "en"):
                    lang_fields.add(l)
        inferred = None
        if lang_fields == {"zh", "en"}:
            inferred = "bilingual"
        elif len(lang_fields) == 1:
            inferred = next(iter(lang_fields))
        elif any_combined:
            inferred = "bilingual"
        elif any_direct:
            inferred = "single"
        if inferred:
            mode = inferred
            lang_source = "inferred-from-label-fields"
            warnings.append("language requirement not stated in case.json/task.md; inferred '%s' from label fields" % inferred)
        else:
            mode = "single"
            lang_source = "fallback-single"
            warnings.append("language requirement not found; falling back to single case-given text without adding a language version")
    if mode not in ("zh", "en", "bilingual", "single"):
        mode, lang_source = "single", "fallback-single"
    languages = ["zh", "en"] if mode == "bilingual" else (["single"] if mode == "single" else [mode])
    lang_evidence = task_lang.get("evidence", [])
    if case_lang_found:
        lang_evidence = [{"source": case_lang_found[0], "value": case_lang_found[2], "mode": case_mode}] + lang_evidence
    # ---- figure + contract + font/layout
    primary, others = choose_primary_figure(case_obj, task_text, files, warnings)
    if primary is None:
        warnings.append("no input image found under the input directory; image prompts still describe the edit but finalize cannot validate an output image")
    canvas = [primary["width"], primary["height"]] if primary and primary.get("width") and primary.get("height") else None

    contract_found = _find_value(case_obj, CONTRACT_KEYS, max_depth=3, skip_norm_keys=SKIP_GLOBAL, path="$")
    contract_raw = contract_found[2] if contract_found else None
    contract = normalize_contract(contract_raw)
    contract["source"] = contract_found[0] if contract_found else None
    contract["raw"] = contract_raw
    if contract_raw is None:
        notes.append("no output_contract found in case.json; result.json will still carry case_id/status/artifacts")

    font_cfg = parse_font_requirements(case_obj, task_text, warnings)
    layout_cfg = parse_layout_config(case_obj, task_text, warnings)
    # ---- resolve labels
    labels = [resolve_label_core(r, mode, gloss_map) for r in raw_items]
    if not labels:
        warnings.append("no labels could be parsed from case.json/task.md; provide labels_override.json via --labels-file")
    # geometry: label boxes were already normalised to [x0, y0, x1, y1] when parsed;
    # clamp them to the canvas here (never parse them a second time as xywh)
    for rec in labels:
        bb = rec.get("bbox")
        if bb is not None:
            if canvas and isinstance(bb, (list, tuple)) and len(bb) == 4:
                rec["bbox"] = [max(0.0, min(float(bb[0]), canvas[0])), max(0.0, min(float(bb[1]), canvas[1])),
                               max(0.0, min(float(bb[2]), canvas[0])), max(0.0, min(float(bb[3]), canvas[1]))]
            else:
                rec["bbox"] = parse_bbox(bb, canvas)
    all_boxes = [tuple(r["bbox"]) for r in labels if r.get("bbox")]
    for rec in labels:
        other_boxes = [list(b) for b in all_boxes if rec.get("bbox") is None or tuple(b) != tuple(rec["bbox"])]
        other_boxes += [list(b) for b in layout_cfg.get("obstacles", [])]
        finalize_label_layout(rec, font_cfg, layout_cfg, canvas, other_boxes)
    # ---- output plan / jobs (one image for the single required language version)
    jobs = []
    editable = [r for r in labels if r.get("status") != "unresolved"]
    label_ids = [r["id"] for r in editable]
    if editable:
        out_name, out_src = choose_output_filename(case_obj, task_text, contract, primary, mode, output_dir)
        job = {
            "job_id": mode,
            "language_mode": mode,
            "language_label": mode_label(mode),
            "languages": languages,
            "input_image": primary["path"] if primary else None,
            "input_image_rel": primary["rel"] if primary else None,
            "output_image": str((Path(output_dir) / out_name).resolve()),
            "output_filename": out_name,
            "output_source": out_src,
            "prompt_file": str((Path(work_dir) / "prompts" / (mode + ".md")).resolve()),
            "prompt_filename": "prompts/%s.md" % mode,
            "canvas": {"width": primary.get("width"), "height": primary.get("height")} if primary else None,
            "label_ids": label_ids,
            "unresolved_label_ids": [r["id"] for r in labels if r.get("status") == "unresolved"],
            "figure_format": primary.get("format") if primary else None,
            "other_images": [o["rel"] for o in others],
        }
        jobs.append(job)
    model = {
        "skill": {"name": SKILL_NAME, "version": VERSION},
        "generated_at": now_utc(),
        "case_id": case_id,
        "case_id_source": case_id_source,
        "language_mode": mode,
        "languages": languages,
        "language_source": lang_source,
        "language_evidence": lang_evidence,
        "labels": labels,
        "glossary": glossary,
        "font": font_cfg,
        "layout": layout_cfg,
        "contract": contract,
        "figures": {
            "primary": primary,
            "others": others,
            "canvas": {"width": primary.get("width"), "height": primary.get("height")} if primary else None,
            "input_images": [f["rel"] for f in files if f.get("kind") == "image"],
        },
        "input_files": files,
        "jobs": jobs,
        "warnings": unique(warnings),
        "notes": unique(notes),
        "input_dir": str(Path(input_dir).resolve()),
        "work_dir": str(Path(work_dir).resolve()),
        "output_dir": str(Path(output_dir).resolve()),
        "text_language_evidence": task_lang,
        "override": {"language": language_override, "labels_file": labels_override is not None},
    }
    return model


# ---------------------------------------------------------------------------
# prompt and brief rendering
# ---------------------------------------------------------------------------

def _text_of(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _placement_sentence(rec):
    lay = rec.get("layout") or {}
    pl = lay.get("placement") or {}
    bbox = (lay.get("constraints") or {}).get("bbox")
    if pl.get("box"):
        x0, y0, x1, y1 = pl["box"]
        return ("keep the text block inside the approximate box x=%g..%g, y=%g..%g px (estimated from the original label; "
                "shift minimally if needed, keep it associated with the same object)" % (x0, x1, y0, y1))
    if bbox:
        return ("keep the text block centred on the original label position (original label box x=%g..%g, y=%g..%g px); "
                "expand away from the indicated object" % (bbox[0], bbox[2], bbox[1], bbox[3]))
    return ("keep the label's original anchor/centre and grow away from the object it labels; "
            "never move it to the opposite side of the object")


def _font_sentence(lay):
    f = lay.get("font", {})
    parts = []
    parts.append("font family: %s" % (f.get("family") or "same family/weight as the original label text"))
    if f.get("size_raw") is not None:
        parts.append("case font size: %s (use the case's typographic unit; match the original label's relative size)" % f.get("size_raw"))
    else:
        parts.append("font size: same as the original label text (do not enlarge)")
    if lay.get("font_scale", 1.0) < 0.999:
        parts.append("estimated fit scale: about %d%% of that size (never below %d%%)"
                     % (round(lay["font_scale"] * 100), round(lay.get("min_scale", DEFAULT_MIN_SCALE) * 100)))
    return "; ".join(parts)


def build_prompt(model, job) -> str:
    mode = model["language_mode"]
    lang_names = {"zh": "Chinese", "en": "English"}
    lines = []
    ap = lines.append
    ap("# Image-edit brief: scientific figure label correction — %s version" % mode_label(mode))
    ap("")
    ap("You are editing an existing scientific figure image. Change ONLY the text labels listed in "
       "**Label edits** below. Everything else in the image (geometry, colours, arrows, leader lines, "
       "legends, untouched text) must remain unchanged.")
    ap("")
    ap("## Case and files")
    ap("- case_id: `%s`" % model["case_id"])
    ap("- Input image (attach this exact image to the image-edit model): `%s`" % (job.get("input_image") or "NOT FOUND under the input directory"))
    ap("- Save the edited image to: `%s`" % job["output_image"])
    if job.get("canvas") and job["canvas"].get("width"):
        ap("- Canvas: keep exactly %s x %s px, same aspect ratio, no cropping, no upscaling/downscaling, no added border."
           % (job["canvas"]["width"], job["canvas"]["height"]))
    if mode == "zh":
        ap("- Required language version: **Chinese only**. Render exactly the case-given Chinese strings below. "
           "Do not add an English translation and do not produce any other language version.")
    elif mode == "en":
        ap("- Required language version: **English only**. Render exactly the case-given English strings below. "
           "Do not add a Chinese translation and do not produce any other language version.")
    elif mode == "bilingual":
        order = (model.get("labels") and next((r["layout"]["bilingual_order"] for r in model["labels"]
                  if r.get("layout") and r["layout"].get("bilingual_order")), ["zh", "en"])) or ["zh", "en"]
        order_txt = " then ".join("Chinese" if l == "zh" else "English" for l in order)
        ap("- Required language version: **Bilingual (Chinese + English)**, rendered in this order: %s. "
           "Every listed label must show both languages exactly as specified; do not add any third language." % order_txt)
    else:
        ap("- Required language version: keep the figure's existing language version. Each new text below is the "
           "case-given replacement; do not add another language version.")
    ap("")
    ap("## Typography (follow the case requirements)")
    sample_lay = next((r["layout"] for r in model["labels"] if r.get("layout")), None) or {}
    ap("- " + _font_sentence(sample_lay))
    if model["font"].get("requirement_text"):
        ap("- Case typography requirement (verbatim): %s" % str(model["font"]["requirement_text"])[:1200])
    ap("- Preserve Greek letters, subscripts/superscripts, degree signs, µ/μ, ±, ×, −, ≤/≥, %, and punctuation "
       "exactly. Never substitute look-alike characters (α→a, β→B, µ→u, °→o, −→-, ×→x, ≤→<=, O→0).")
    ap("- If the specified font cannot render a character, switch to the closest available font that covers it "
       "(CJK-capable for Chinese, a Greek/math-capable font for symbols) at the same size and weight; never leave tofu boxes.")
    ap("- Use the same font size on every line of one label; bilingual labels use one size for both languages unless the case says otherwise.")
    ap("")
    ap("## Label edits — apply exactly; these strings are case-given, never correct, translate or shorten them")
    edits = [r for r in model["labels"] if r["id"] in set(job.get("label_ids", []))]
    for n, rec in enumerate(edits, 1):
        lay = rec.get("layout") or {}
        ap("")
        ap("### %d. Label `%s`" % (n, rec["id"]))
        loc = []
        if rec.get("position"):
            loc.append("position: %s" % _text_of(rec["position"]))
        if rec.get("object"):
            loc.append("object/attached to: %s" % _text_of(rec["object"]))
        ap("- Location in the figure: %s" % ("; ".join(loc) if loc else "match the label by its previous text below (and by its position in the image)"))
        if rec.get("original") is not None:
            ap("- Previous text currently drawn in the image: %s" % json.dumps(rec["original"], ensure_ascii=False))
        else:
            ap("- Previous text: not given by the case — locate the label at the stated position/object.")
        def _emit_target(label, g, d):
            lab = (" " + label) if label else ""
            if d is not None and g is not None and d != g:
                ap("- New%s text (exact, render this): %s" % (lab, json.dumps(d, ensure_ascii=False)))
                ap("  - case input notation (typographic markup; never print it literally): %s" % json.dumps(g, ensure_ascii=False))
            else:
                v = d if d is not None else g
                if v is not None:
                    ap("- New%s text (exact): %s" % (lab, json.dumps(v, ensure_ascii=False)))

        if rec.get("combined_raw") is not None:
            _emit_target("combined bilingual block", rec.get("combined_raw"), rec.get("combined_display"))
        elif mode == "bilingual":
            for l in lay.get("bilingual_order") or ["zh", "en"]:
                if l in rec.get("given", {}):
                    _emit_target(lang_names[l], rec["given"].get(l), (rec.get("display") or {}).get(l))
        else:
            key = "single" if mode == "single" else mode
            _emit_target("", (rec.get("given") or {}).get(key), (rec.get("display") or {}).get(key))
        # line breaks
        ap("- Render as exactly these lines (do not add, remove or move line breaks):")
        line_no = 0
        if lay.get("lines_by_lang"):
            for l in (lay.get("bilingual_order") or list(lay["lines_by_lang"].keys())):
                if l not in lay["lines_by_lang"]:
                    continue
                for ln in lay["lines_by_lang"][l]:
                    line_no += 1
                    tag = (" [%s]" % lang_names.get(l, l)) if mode == "bilingual" else ""
                    ap("    %d.%s %s" % (line_no, tag, json.dumps(ln, ensure_ascii=False)))
        else:
            for ln in lay.get("lines", []):
                line_no += 1
                ap("    %d. %s" % (line_no, json.dumps(ln, ensure_ascii=False)))
        typ = []
        typ.append(_font_sentence(lay))
        marks = rec.get("markup") or {}
        for l, mk in marks.items():
            for hint in (mk or {}).get("hints", []):
                typ.append(hint)
        ap("- Typography: %s" % "; ".join(typ))
        c = lay.get("constraints") or {}
        if c.get("max_width_px"):
            ap("- Width limit: keep every line within about %s px (estimated) — shrink only as described above, never truncate." % c["max_width_px"])
        elif lay.get("max_em"):
            by_lang = lay.get("max_em_by_lang") or {}
            if len(by_lang) > 1:
                ap("- Max line width estimate (per language): %s em (line breaks above already respect it)."
                   % ", ".join("%s=%.1f" % (k, v) for k, v in by_lang.items()))
            else:
                ap("- Max line width estimate: about %.1f em (line breaks above already respect it)." % lay["max_em"])
        ap("- Placement: %s." % _placement_sentence(rec))
    unresolved = [r for r in model["labels"] if r["id"] in set(job.get("unresolved_label_ids", []))]
    if unresolved:
        ap("")
        ap("## Unresolved input labels — do NOT guess")
        for rec in unresolved:
            ap("- `%s`: %s. Leave its existing text in the image unchanged; do not translate or invent text."
               % (rec["id"], "; ".join(i["message"] for i in rec.get("issues", []) if i.get("severity") == "error") or "target text is unresolved"))
    ap("")
    ap("## Global preservation constraints (hard)")
    ap("- Do not add, delete, translate, re-word or restyle any text that is not listed above. Untouched labels and numbers stay identical.")
    ap("- Do not change geometry or styling: axes, ticks, tick labels, gridlines, curves, lines, bars, points, error bars, shading, panel borders, legends, symbols, arrows, leader lines, scale bars, colour bars, colormaps, colours, line widths, background, resolution or overall layout.")
    ap("- Keep every arrow/leader line attachment: the endpoint stays on the same object; if a label moves, extend the line; never delete or re-route it.")
    ap("- Never abbreviate, omit, or add scientific qualifiers, units, numbers, signs, sub/superscripts or Greek letters. If text is long, use the line breaks above — do not shorten.")
    ap("- No overlaps, no crowding, no clipping: the new text must not cover data, other labels, arrows, legend text or the canvas edge.")
    ap("- Keep all untouched text legible; clean up only the pixels of the replaced words, restoring the background (white/axes/etc.) underneath.")
    ap("- If constraints conflict, resolve in this priority: (1) exact text accuracy, (2) required language version, (3) no overlap/occlusion, (4) everything else unchanged.")
    ap("")
    ap("## Output")
    ap("- Save exactly ONE edited image to `%s` with the same format and canvas size as the input." % job["output_image"])
    ap("- Do not output a second language version, a preview grid, a watermark, or any explanatory text inside the image.")
    return "\n".join(lines) + "\n"


def build_brief(model) -> str:
    labels = model["labels"]
    n_unres = sum(1 for r in labels if r["status"] == "unresolved")
    n_warn = sum(1 for r in labels if r["status"] == "warning")
    n_ok = len(labels) - n_unres - n_warn
    lines = []
    ap = lines.append
    ap("# G2 case brief — %s %s" % (SKILL_NAME, VERSION))
    ap("")
    ap("- case_id: `%s` (source: `%s`)" % (model["case_id"], model["case_id_source"]))
    ap("- language version: **%s** (mode `%s`, source: %s)" % (mode_label(model["language_mode"]), model["language_mode"], model["language_source"]))
    if model.get("language_evidence"):
        ap("  - evidence: " + "; ".join("%s (%s)" % (str(e.get("text", e.get("value", "")))[:80], e.get("source", "task.md"))
                                        for e in model["language_evidence"][:3]))
    primary = model["figures"].get("primary")
    if primary:
        ap("- primary figure: `%s` (%s x %s, %s; sha256 %s)" % (primary["rel"], primary.get("width"), primary.get("height"), primary.get("format"), (primary.get("sha256") or "")[:12]))
    else:
        ap("- primary figure: **NOT FOUND** — check the input directory listing below")
    others = [o["rel"] for o in model["figures"].get("others", [])]
    if others:
        ap("- other input images (not processed): " + ", ".join(others))
    ap("- labels: %d total (%d editable, %d with warnings, %d unresolved)" % (len(labels), n_ok + n_warn, n_warn, n_unres))
    font = model["font"]
    ap("- font requirement: family=%s, size=%s, min=%s (source: %s)" % (font.get("family"), font.get("size"), font.get("min_size"), font.get("source")))
    lay = model["layout"]
    ap("- layout defaults: max %s em unless the case gives width/chars; bilingual order %s (%s); style %s" % (lay.get("default_max_em"), lay.get("bilingual_order"), lay.get("bilingual_order_source"), lay.get("bilingual_style")))
    c = model["contract"]
    ap("- output_contract: %d field(s)%s; file patterns: %s" % (
        len(c.get("fields", [])), (" from `%s`" % c.get("source") if c.get("source") else " (none found)"),
        ", ".join(c.get("file_patterns", [])) or "—"))
    ap("")
    ap("## Labels")
    ap("")
    ap("| # | id | original | corrected (language) | lines | font scale | status | issues |")
    ap("|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(labels, 1):
        layr = r.get("layout") or {}
        if r.get("combined_raw") is not None:
            corrected = r.get("combined_display") or ""
        elif model["language_mode"] == "bilingual":
            corrected = " / ".join("%s: %s" % (l, r.get("display", {}).get(l) or "—") for l in ("zh", "en"))
        else:
            key = "single" if model["language_mode"] == "single" else model["language_mode"]
            corrected = r.get("display", {}).get(key) or "—"
        lines_txt = " / ".join(layr.get("lines", [])) or "—"
        iss = "; ".join("%s:%s" % (it["code"], it["severity"]) for it in r.get("issues", [])) or "—"
        ap("| %d | %s | %s | %s | %s | %s | %s | %s |" % (
            i, r["id"], (r.get("original") or "—").replace("|", "\\|"), corrected.replace("|", "\\|").replace("\n", " "),
            lines_txt.replace("|", "\\|"), layr.get("font_scale"), r.get("status"), iss.replace("|", "\\|")))
    ap("")
    ap("## Generation jobs")
    if model.get("jobs"):
        for job in model["jobs"]:
            ap("- job `%s` (%s): `%s` → `%s`" % (job["job_id"], job["language_label"], job.get("input_image"), job["output_image"]))
            ap("  - prompt: `%s`" % job["prompt_file"])
            ap("  - editable labels: %s" % ", ".join(job.get("label_ids", [])))
            if job.get("unresolved_label_ids"):
                ap("  - unresolved labels (leave unchanged): %s" % ", ".join(job["unresolved_label_ids"]))
            ap("  - output filename source: %s" % job.get("output_source"))
    else:
        ap("- **no job generated** (no editable labels). Follow the fallback in SKILL.md: read task.md and the image, write labels_override.json, then rerun prepare with --labels-file.")
    missing_orig = [l["id"] for l in labels if l.get("original") is None]
    if missing_orig:
        ap("")
        ap("## Missing previous text (original)")
        ap("- Label(s) %s have no `original` in the input. If you can read the previous text from the image and the label check needs it, add it in labels_override.json and rerun prepare with --labels-file (see SKILL.md 4.2)."
           % ", ".join(missing_orig))
    if model.get("warnings"):
        ap("")
        ap("## Warnings / limitations")
        for w in model["warnings"]:
            ap("- " + w)
    if model.get("notes"):
        ap("")
        ap("## Notes")
        for n in model["notes"]:
            ap("- " + n)
    ap("")
    ap("## Input files")
    for f in model["input_files"]:
        ap("- `%s` (%s, %s bytes%s)" % (f["rel"], f["kind"], f["size"], (", %sx%s" % (f.get("width"), f.get("height"))) if f.get("width") else ""))
    ap("")
    ap("## Next steps")
    ap("1. Read `%s` and call the image-edit/generation model for each job with the **full prompt file** and the input image; save to the listed output path." % (model["work_dir"] + "/generation_plan.json"))
    ap("2. Visually check every label in each generated image (characters, language version, line breaks, overlap, untouched graphics).")
    ap("3. Run `finalize` (see SKILL.md default path) to validate images and write label_check.*, changes.json, verify_report.json and result.json.")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# label-check rows, changes and verify helpers
# ---------------------------------------------------------------------------

_LANG_HUMAN = {"zh": "中文", "en": "English", "bilingual": "中英双语", "single": "按输入给定文字（不改语言）"}


def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


_SCRIPT_FOLD = {}
for _i, _ch in enumerate("⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉"):
    _SCRIPT_FOLD[ord(_ch)] = str(_i % 10)
_SCRIPT_FOLD.update({ord("⁻"): "-", ord("⁺"): "+", ord("⁼"): "=", ord("₋"): "-", ord("₊"): "+", ord("₌"): "="})


def _script_fold(s: str) -> str:
    return s.translate(_SCRIPT_FOLD)


def classify_change(original, corrected) -> str:
    """Heuristic description of the edit (clearly a derived classification)."""
    if corrected is None:
        return "未解析（缺少目标文字）"
    if original is None:
        return "原文缺失，无法比较"
    o = re.sub(r"\s+", " ", str(original)).strip()
    c = re.sub(r"\s+", " ", str(corrected)).strip()
    if o == c:
        return "未改动（原样保留）"
    if re.sub(r"\s+", "", o).casefold() == re.sub(r"\s+", "", c).casefold():
        return "大小写/空白/全半角规范化"
    if _script_fold(o) == c or _script_fold(c) == o or _script_fold(o) == _script_fold(c):
        return "上下标/符号写法修正（按案例给定）"
    nums_o = re.findall(r"\d+(?:\.\d+)?", _script_fold(o))
    nums_c = re.findall(r"\d+(?:\.\d+)?", _script_fold(c))
    if nums_o != nums_c:
        return "数字/编号变更（按案例给定）"
    if (cjk_ideograph_count(o) > 0) != (cjk_ideograph_count(c) > 0):
        return "语言版本转换"
    lev = levenshtein(o, c)
    if lev <= max(2, int(len(o) * 0.25)):
        return "拼写/符号局部修正（编辑距离 %d）" % lev
    strip_o = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]", "", o)
    strip_c = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]", "", c)
    if strip_o == strip_c and strip_o:
        return "单位/符号写法修正"
    return "整条改写（按案例给定）"


def build_label_rows(labels, mode, images_by_mode=None) -> list:
    images_by_mode = images_by_mode or {}
    rows = []
    for rec in labels:
        lay = rec.get("layout") or {}
        if mode == "bilingual":
            if rec.get("combined_raw") is not None or lay.get("inline"):
                row_langs = ["bilingual"]
            else:
                row_langs = lay.get("bilingual_order") or ["zh", "en"]
        else:
            row_langs = [mode]
        for lang in row_langs:
            if lang == "bilingual":
                if lay.get("inline"):
                    corrected = lay.get("inline")
                    given = lay.get("inline")
                else:
                    corrected = rec.get("combined_display")
                    given = rec.get("combined_raw")
                lines = lay.get("lines", [])
                issues = list(rec.get("issues", []))
                shown_orig = rec.get("original")
            else:
                corrected = (rec.get("display") or {}).get(lang)
                given = (rec.get("given") or {}).get(lang)
                lines = (lay.get("lines_by_lang") or {}).get(lang, [])
                if not lines and rec.get("combined_display") is not None:
                    lines = lay.get("lines", [])
                issues = [it for it in rec.get("issues", []) if it.get("language") in (None, lang)]
                shown_orig = rec.get("original")
            if corrected is not None and str(corrected).strip() == "":
                corrected = None
            if corrected is None or rec.get("status") == "unresolved":
                # an unresolved label is left unchanged as a whole, so every row
                # of it is marked unresolved (even the language side that exists)
                status = "unresolved"
            elif any(it.get("severity") == "warn" for it in issues):
                status = "warning"
            else:
                status = "ok"
            if shown_orig is not None and corrected is not None:
                changed = re.sub(r"\s+", " ", str(shown_orig)).strip() != re.sub(r"\s+", " ", str(corrected)).strip()
            else:
                changed = None
            gen = images_by_mode.get(lang) or images_by_mode.get(mode)
            rows.append({
                "id": rec["id"],
                "language": lang,
                "language_label": _LANG_HUMAN.get(lang, lang),
                "original": shown_orig,
                "given": given,
                "corrected": corrected,
                "corrected_lines": lines,
                "basis": rec.get("basis"),
                "position": _text_of(rec.get("position")) or None,
                "object": _text_of(rec.get("object")) or None,
                "changed": changed,
                "change_type": classify_change(shown_orig, corrected),
                "status": status,
                "issues": issues,
                "source_refs": rec.get("source_refs", []),
                "font": lay.get("font"),
                "font_scale": lay.get("font_scale"),
                "max_em": lay.get("max_em"),
                "fits": lay.get("fits"),
                "placement": lay.get("placement"),
                "estimated_width_px": lay.get("estimated_width_px"),
                "estimated_height_px": lay.get("estimated_height_px"),
                "generated_in": gen,
            })
    return rows


def summarize_label_rows(rows, labels) -> dict:
    return {
        "labels": len(labels),
        "rows": len(rows),
        "languages": sorted({r["language"] for r in rows}),
        "changed": sum(1 for r in rows if r["changed"] is True),
        "unchanged": sum(1 for r in rows if r["changed"] is False),
        "change_unknown": sum(1 for r in rows if r["changed"] is None),
        "unresolved_rows": sum(1 for r in rows if r["corrected"] is None),
        "warning_rows": sum(1 for r in rows if r["status"] == "warning"),
        "error_issues": sum(1 for l in labels for i in l.get("issues", []) if i.get("severity") == "error"),
        "warn_issues": sum(1 for l in labels for i in l.get("issues", []) if i.get("severity") == "warn"),
        "layout_overflow": sum(1 for l in labels if (l.get("layout") or {}).get("fits") is False),
        "layout_collisions": sum(1 for l in labels if ((l.get("layout") or {}).get("placement") or {}).get("collision")),
    }


def _md_cell(v) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, (list, tuple)):
        s = " / ".join(str(x) for x in v)
    elif isinstance(v, dict):
        s = json.dumps(v, ensure_ascii=False)
    else:
        s = str(v)
    return s.replace("|", "\\|").replace("\n", "<br>").replace("\r", " ")


def _font_cell(row) -> str:
    f = row.get("font") or {}
    parts = []
    if f.get("family"):
        parts.append(str(f["family"]))
    if f.get("size_raw") is not None:
        parts.append("字号 %s" % f["size_raw"])
    if row.get("font_scale") is not None:
        parts.append("缩放 %.0f%%" % (float(row["font_scale"]) * 100))
    return "；".join(parts) or "保持原字号"


def render_label_check_md(model, rows, summary, extra_notes=None) -> str:
    lines = []
    ap = lines.append
    ap("# 标签核对结果（label check）— %s" % model["case_id"])
    ap("")
    ap("- 语言版本：**%s**（`%s`，来源：%s）" % (mode_label(model["language_mode"]), model["language_mode"], model["language_source"]))
    if model.get("figures", {}).get("primary"):
        p = model["figures"]["primary"]
        ap("- 原图：`%s`（%s×%s）" % (p["rel"], p.get("width"), p.get("height")))
    imgs = sorted({r.get("generated_in") for r in rows if r.get("generated_in")})
    ap("- 输出图：%s" % (", ".join("`%s`" % i for i in imgs) if imgs else "（未找到有效输出图，见 verify_report.json）"))
    ap("- 摘要：%d 条标签 / %d 行；改动 %d，未改动 %d，未解析 %d，警告行 %d" % (
        summary["labels"], summary["rows"], summary["changed"], summary["unchanged"],
        summary["unresolved_rows"], summary["warning_rows"]))
    ap("")
    ap("> 说明：下表“改为”列是案例输入给定的应渲染文字（经显式标记转为可视形式）；“依据”列优先采用输入给出的依据，否则注明目标文字在输入中的出处，绝不编造理由。"
       "脚本不做 OCR：生成图中文字是否逐字呈现，请按 SKILL.md 的目检步骤核对；图像文件与像素差异的自动检查见 `verify_report.json`。")
    ap("")
    ap("## 逐条核对（原文 → 改为 → 依据）")
    ap("")
    ap("| # | ID | 语言 | 原文 | 改为 | 依据 | 位置 / 对象 | 换行 / 字号 | 状态与问题 |")
    ap("|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        corrected = r["corrected"] if r["corrected"] is not None else "**未解析**（保留原样，不猜测）"
        orig = r["original"] if r["original"] is not None else "（输入未给出原文）"
        loc = "；".join(x for x in [r.get("position"), r.get("object")] if x) or "—"
        lines_txt = "<br>".join("`%s`" % _md_cell(x) for x in (r.get("corrected_lines") or [])) or "—"
        font_txt = _font_cell(r)
        codes = "; ".join("%s[%s]" % (it.get("code"), it.get("severity")) for it in r.get("issues", [])) or "—"
        ap("| %d | %s | %s | %s | %s | %s | %s | %s / %s | %s |" % (
            i, _md_cell(r["id"]), _md_cell(r["language_label"]), _md_cell(orig), _md_cell(corrected),
            _md_cell(r.get("basis")), _md_cell(loc), lines_txt, _md_cell(font_txt),
            "%s；%s；%s" % (r["status"], r.get("change_type"), codes)))
    ap("")
    ap("## 排版计划（估算，不是渲染结果）")
    ap("")
    ap("| ID | 行数 | 估算最大行宽 (em) | 上限 (em) | 估算尺寸 (px) | 字号缩放 | 放得下 | 放置 |")
    ap("|---|---|---|---|---|---|---|---|")
    for l in model["labels"]:
        lay = l.get("layout") or {}
        pl = lay.get("placement") or {}
        ap("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            _md_cell(l["id"]), _md_cell(lay.get("line_count")), _md_cell(lay.get("max_line_em")),
            _md_cell(lay.get("max_em")), _md_cell("%s × %s" % (lay.get("estimated_width_px"), lay.get("estimated_height_px"))),
            _md_cell("%.0f%%" % ((lay.get("font_scale") or 0) * 100) if lay.get("font_scale") is not None else None),
            _md_cell(lay.get("fits")), _md_cell(pl.get("mode"))))
    ap("")
    ap("## 问题与限制")
    ap("")
    notable = False
    for l in model["labels"]:
        for it in l.get("issues", []):
            if it.get("severity") in ("warn", "error"):
                notable = True
                ap("- `%s` [%s/%s] %s" % (l["id"], it.get("code"), it.get("severity"), it.get("message")))
    for w in model.get("warnings", []):
        notable = True
        ap("- " + w)
    for n in (extra_notes or []):
        notable = True
        ap("- " + n)
    if not notable:
        ap("- 无")
    ap("")
    ap("## 改动类型（自动归类，启发式，仅作说明）")
    ap("")
    seen = set()
    for r in rows:
        key = (r["id"], r["change_type"])
        if key in seen:
            continue
        seen.add(key)
        ap("- `%s` (%s): %s" % (r["id"], r["language"], r["change_type"]))
    ap("")
    return "\n".join(lines)


def render_label_check_csv(rows) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["id", "language", "original", "corrected", "given", "basis", "position", "object",
                "lines", "font_family", "font_size", "font_scale", "changed", "change_type", "status",
                "issues", "source_refs", "generated_in"])
    for r in rows:
        f = r.get("font") or {}
        w.writerow([
            r["id"], r["language"], "" if r["original"] is None else r["original"],
            "" if r["corrected"] is None else r["corrected"],
            "" if r.get("given") is None else r["given"],
            r.get("basis") or "", r.get("position") or "", r.get("object") or "",
            " | ".join(r.get("corrected_lines") or []),
            f.get("family") or "", f.get("size_raw") if f.get("size_raw") is not None else "",
            r.get("font_scale") if r.get("font_scale") is not None else "",
            "" if r.get("changed") is None else str(bool(r["changed"])).lower(),
            r.get("change_type") or "", r.get("status") or "",
            "; ".join("%s:%s" % (it.get("code"), it.get("severity")) for it in r.get("issues", [])),
            "; ".join(r.get("source_refs") or []), r.get("generated_in") or "",
        ])
    return buf.getvalue()


def build_label_check_json(model, rows, summary, notes=None) -> dict:
    return {
        "case_id": model["case_id"],
        "language_mode": model["language_mode"],
        "languages": model["languages"],
        "language_source": model["language_source"],
        "generated_at": now_utc(),
        "items": rows,
        "summary": summary,
        "notes": list(notes or []),
        "legend": {
            "original": "text currently drawn in the original figure (null when the case does not give it)",
            "corrected": "text that must be rendered in the output (null when a required target is missing)",
            "given": "verbatim case-given target string",
            "basis": "reason/source from the case input, or an explicit note that only the target source is known",
            "status": "ok | warning | unresolved",
            "changed": "true/false when original and corrected are both known; null otherwise",
        },
    }


def build_changes(model, rows, images) -> dict:
    primary = model["figures"].get("primary") or {}
    per_label = {}
    for l in model["labels"]:
        lay = l.get("layout") or {}
        per_label[l["id"]] = {
            "original": l.get("original"),
            "targets": l.get("given"),
            "display": l.get("display") if l.get("combined_display") is None else {"bilingual": l.get("combined_display")},
            "basis": l.get("basis"),
            "position": _text_of(l.get("position")) or None,
            "object": _text_of(l.get("object")) or None,
            "original_bbox": (lay.get("constraints") or {}).get("bbox"),
            "lines": lay.get("lines", []),
            "font_scale": lay.get("font_scale"),
            "status": l.get("status"),
        }
    changes = []
    for r in rows:
        changes.append({
            "label_id": r["id"],
            "language": r["language"],
            "original": r["original"],
            "given": r.get("given"),
            "corrected": r.get("corrected"),
            "changed": r.get("changed"),
            "change_type": r.get("change_type"),
            "basis": r.get("basis"),
            "source_refs": r.get("source_refs", []),
            "lines": r.get("corrected_lines", []),
            "position": r.get("position"),
            "object": r.get("object"),
            "font": r.get("font"),
            "font_scale": r.get("font_scale"),
            "status": r.get("status"),
            "generated_in": r.get("generated_in"),
            "issues": [{"code": it.get("code"), "severity": it.get("severity")} for it in r.get("issues", [])],
        })
    return {
        "case_id": model["case_id"],
        "generated_at": now_utc(),
        "languages": model["languages"],
        "language_mode": model["language_mode"],
        "changes_scope": "only the labels listed below; all other text/graphics are out of scope and must remain unchanged",
        "source_figures": [{
            "path": primary.get("path"), "rel": primary.get("rel"),
            "sha256": primary.get("sha256"), "width": primary.get("width"), "height": primary.get("height"),
        }] if primary else [],
        "image_outputs": [{"language": im.get("language"), "path": im.get("path"), "filename": im.get("filename"),
                           "exists": im.get("exists"), "sha256": im.get("sha256")} for im in images],
        "changes": changes,
        "per_label": per_label,
        "rollback": {
            "source_images_untouched": True,
            "source_image_sha256": {primary.get("rel") or "figure": primary.get("sha256")} if primary else {},
            "method": "输入图只读，输出图另存为独立文件，从不覆盖原图。整体回滚：丢弃/删除输出图即可回到原图；单标签回滚：用 original 文字在原图相同位置重新生成，不要改动原图，也不要改动其他标签。",
            "original_texts": {l["id"]: l.get("original") for l in model["labels"]},
            "original_layout": {l["id"]: {"position": _text_of(l.get("position")) or None,
                                          "object": _text_of(l.get("object")) or None,
                                          "bbox": ((l.get("layout") or {}).get("constraints") or {}).get("bbox")}
                                for l in model["labels"]},
            "why_changed": {l["id"]: l.get("basis") for l in model["labels"]},
        },
    }


def summarize_checks(checks) -> dict:
    counts = {}
    for c in checks:
        counts[c.get("status", "info")] = counts.get(c.get("status", "info"), 0) + 1
    return {
        "total": len(checks),
        "pass": counts.get("pass", 0), "warn": counts.get("warn", 0), "fail": counts.get("fail", 0),
        "info": counts.get("info", 0), "skipped": counts.get("skipped", 0),
        "manual_required": counts.get("manual_required", 0),
        "failed_ids": [c["id"] for c in checks if c.get("status") == "fail"],
    }


# ---------------------------------------------------------------------------
# output_contract -> result.json field mapping
# ---------------------------------------------------------------------------

def _rows_value(spec, ctx):
    typ = (spec.get("type") or "").lower()
    if typ == "array":
        return ctx["label_rows"]
    if typ == "object":
        return {"case_id": ctx["case_id"], "languages": ctx["languages"],
                "items": ctx["label_rows"], "summary": ctx["label_summary"]}
    if typ in ("number", "integer"):
        return len(ctx["label_rows"])
    if typ == "boolean":
        return True
    return ctx["label_check_md"]


def contract_value(name, spec, ctx):
    """Return (value, source_description) for one output_contract field."""
    nk = norm_key(name)
    typ = (spec.get("type") or "").lower()

    def is_multi():
        return typ in ("array", "object") or nk.endswith("s")

    if nk in ("caseid", "id", "case", "casekey", "编号"):
        return ctx["case_id"], "case_id"
    if nk in ("status", "state", "状态"):
        return ctx["status"], "status"
    if "count" in nk or "numberof" in nk or nk.startswith("num"):
        if "label" in nk:
            return ctx["label_summary"]["rows"], "label row count"
        if "image" in nk or "figure" in nk:
            return len(ctx["image_paths"]), "image count"
        if "change" in nk:
            return len(ctx["changes_obj"]["changes"]), "change count"
        if "language" in nk:
            return len(ctx["languages"]), "language count"
    if "language" in nk or "locale" in nk:
        if "mode" in nk or "target" in nk or "required" in nk:
            return ctx["language_mode"], "language_mode"
        if typ == "array" or nk.endswith("s"):
            return ctx["languages"], "languages"
        return ctx["language_mode"], "language_mode"
    if any(w in nk for w in ("limitation", "uncertaint", "caveat", "risk", "assumption")):
        return ctx["limitations"], "limitations"
    if any(w in nk for w in ("note", "remark", "comment", "memo")):
        return ctx["notes"], "notes"
    if "prompt" in nk:
        return ctx["prompt_paths"], "prompt files"
    labelish = any(w in nk for w in ("label", "text", "annotation", "term", "标签"))
    checkish = any(w in nk for w in ("check", "audit", "proof", "verify", "verification", "table", "list",
                                     "record", "review", "correction", "corrections", "对照", "核对", "清单"))
    if any(w in nk for w in ("labelcheck", "textcheck", "labelaudit", "labeltable", "checkedlabels",
                             "labelcorrection", "标签核对", "标签清单")):
        return _rows_value(spec, ctx), "label rows/path"
    if labelish and (checkish or nk in ("labels", "label", "labelresults")):
        return _rows_value(spec, ctx), "label rows/path"
    if any(w in nk for w in ("change", "diff", "modif", "rollback", "改动", "修改")):
        if typ == "array":
            return ctx["changes_obj"]["changes"], "changes.json changes"
        if typ == "object":
            return ctx["changes_obj"], "changes.json"
        if typ in ("number", "integer"):
            return len(ctx["changes_obj"]["changes"]), "change count"
        return ctx["changes_path"], "changes.json"
    if "prompt" not in nk and any(w in nk for w in ("image", "figure", "fig", "picture", "plot", "artwork", "img", "photo", "图")):
        if "count" in nk or nk.startswith("num"):
            return len(ctx["image_paths"]), "image count"
        if typ == "object" or "bylanguage" in nk or "bylang" in nk:
            return ctx["images_by_language"], "images by language"
        if typ == "array" or nk.endswith("s") or "paths" in nk or "files" in nk:
            return ctx["image_paths"], "image file names"
        return (ctx["image_paths"][0] if len(ctx["image_paths"]) == 1 else (ctx["image_paths"] or None)), "image file name(s)"
    if nk in ("outputfilename", "outputfile", "outputpath", "resultfilename", "outputfilenamepath",
              "filepath", "file", "filename", "path", "outputfilepath"):
        if "result" in nk:
            return "result.json", "result.json"
        if ctx["image_paths"]:
            return ctx["image_paths"][0], "image file name"
        return None, "no output image"
    if any(w in nk for w in ("verify", "verification", "qa", "report", "audit", "preflight")) and "label" not in nk:
        if typ in ("array", "object"):
            return ctx["verify_report_obj"], "verify_report.json"
        return ctx["verify_report_path"], "verify_report.json"
    if nk in ("code", "script", "scripts", "codepaths", "codefiles"):
        return [], "no extra code files are generated at runtime"
    if "environment" in nk or "runtime" in nk or nk == "env" or "python" in nk:
        return ctx["environment"], "environment"
    if any(w in nk for w in ("timestamp", "time", "date", "generated", "created")):
        return ctx["timestamp"], "timestamp"
    if any(w in nk for w in ("skill", "tool", "generator", "model")):
        return "%s %s" % (SKILL_NAME, VERSION), "skill"
    if any(w in nk for w in ("summary", "description", "abstract", "caption", "概述", "摘要")):
        return ctx["summary"], "summary"
    if "title" in nk or "标题" in nk:
        return ctx["title"], "title"
    if any(w in nk for w in ("font", "typography", "字体")):
        return ctx["font"], "font requirements"
    if any(w in nk for w in ("layout", "wrap", "placement", "排版", "布局")):
        return ctx["layout"], "layout plan"
    if nk in ("result", "resultpath", "resultfile", "resultfilepath"):
        return "result.json", "result.json"
    if any(w in nk for w in ("output", "artifact", "deliverable", "file", "path")):
        if typ == "array" or nk.endswith("s"):
            return ctx["artifacts"], "output artifacts"
        if typ == "object":
            return {"artifacts": ctx["artifacts"], "result": "result.json"}, "output artifacts"
        return "result.json", "result.json"
    fallback = {"array": [], "object": {"note": "unrecognized contract field; see artifacts", "artifacts": ctx["artifacts"]},
                "string": ctx["summary"], "boolean": False, "number": 0, "integer": 0, "null": None}
    if typ in fallback:
        return fallback[typ], "fallback:%s" % typ
    return None, "unrecognized:no-type"


def fill_contract_fields(contract, ctx, overrides=None):
    overrides = overrides or {}
    values, fill, missing = {}, {}, []
    for spec in (contract or {}).get("fields", []):
        name = spec["name"]
        if name in overrides:
            values[name] = overrides[name]
            fill[name] = {"type": spec.get("type"), "required": spec.get("required", True), "source": "contract_values override"}
            continue
        val, src = contract_value(name, spec, ctx)
        values[name] = val
        fill[name] = {"type": spec.get("type"), "required": spec.get("required", True), "source": src}
        # only a declared-type field that is still null counts as missing; an
        # untyped, unrecognised field is left null and reported as a warning
        if val is None and spec.get("required", True) and spec.get("type"):
            missing.append(name)
    for k, v in overrides.items():
        if k not in values:
            values[k] = v
            fill[k] = {"type": None, "required": False, "source": "contract_values override"}
    return values, fill, missing


def contract_file_patterns_present(contract, output_dir) -> dict:
    """Check literal/glob file patterns declared in the contract against the output dir."""
    import glob as _glob
    patterns = list((contract or {}).get("file_patterns", []))
    present, missing = [], []
    for pat in patterns:
        # only check output-like patterns, never input names
        if re.search(r"(input|source|原图)", pat, re.I):
            continue
        full = str(Path(output_dir) / pat)
        hits = _glob.glob(full)
        if hits:
            present.append(pat)
        else:
            missing.append(pat)
    return {"checked": len(present) + len(missing), "present": present, "missing": missing}


def assemble_result(*, model, status, rows, summary, images, verify_report, limitations, notes,
                    contract_values, contract_fill, contract_missing, environment, artifacts, timestamp) -> dict:
    changes_obj = build_changes(model, rows, images)
    available_images = [im for im in images if im.get("exists")]
    image_paths = [im["filename"] for im in available_images]
    images_by_lang = {im["language"]: im["filename"] for im in available_images}
    summary_text = ("Figure label correction for case %s: language mode %s; %d label rows; %d output image(s)%s; status %s."
                    % (model["case_id"], model["language_mode"], len(rows), len(image_paths),
                       (" (" + ", ".join(image_paths) + ")") if image_paths else " (none found)",
                       status))
    ctx = {
        "case_id": model["case_id"], "status": status, "language_mode": model["language_mode"],
        "languages": model["languages"], "limitations": limitations, "notes": notes,
        "summary": summary_text, "title": "Figure label correction report — %s" % model["case_id"],
        "image_paths": image_paths, "images_by_language": images_by_lang,
        "label_rows": rows, "label_summary": summary,
        "label_check_md": "label_check.md", "label_check_json": "label_check.json", "label_check_csv": "label_check.csv",
        "changes_path": "changes.json", "changes_obj": changes_obj,
        "verify_report_path": "verify_report.json", "verify_report_obj": verify_report,
        "prompt_paths": [j.get("prompt_file") for j in model.get("jobs", [])],
        "artifacts": artifacts, "font": model["font"], "layout": model["layout"],
        "environment": environment, "timestamp": timestamp,
    }
    result = {
        "case_id": model["case_id"],
        "status": status,
        "status_note": "Artifact completeness only. This script does not OCR rendered text; verify each label visually per SKILL.md before treating the figure as final.",
        "skill": model["skill"],
        "language_mode": model["language_mode"],
        "languages": model["languages"],
        "language_source": model["language_source"],
        "generated_at": timestamp,
        "outputs": {
            "images": [{"language": im.get("language"), "path": im.get("filename"), "format": im.get("format"),
                        "width": im.get("width"), "height": im.get("height"), "sha256": im.get("sha256")}
                       for im in available_images],
            "label_check": "label_check.md",
            "label_check_json": "label_check.json",
            "label_check_csv": "label_check.csv",
            "changes": "changes.json",
            "verify_report": "verify_report.json",
            "prompt_files": [j.get("prompt_file") for j in model.get("jobs", [])],
        },
        "label_summary": summary,
        "checks": summarize_checks(verify_report.get("checks", [])),
        "limitations": limitations,
        "uncertainty": limitations,
        "notes": notes,
        "contract_values": contract_values,
        "contract_fill": contract_fill,
        "contract_missing": contract_missing,
        "source_figures": [{"rel": p.get("rel"), "sha256": p.get("sha256"), "width": p.get("width"),
                            "height": p.get("height")} for p in ([model["figures"].get("primary")] if model["figures"].get("primary") else [])],
        "artifacts": artifacts,
        "environment": environment,
    }
    reserved_protected = {"case_id", "status", "skill", "outputs", "label_summary", "checks", "limitations",
                          "uncertainty", "notes", "contract_values", "contract_fill", "contract_missing",
                          "status_note", "caseid", "languagemode"}
    for name, val in contract_values.items():
        if norm_key(name) in protected_norm():
            continue
        result[name] = val
    return result


def protected_norm() -> set:
    return {"caseid", "status", "skill", "outputs", "labelsummary", "checks", "limitations", "uncertainty",
            "notes", "contractvalues", "contractfill", "contractmissing", "statusnote", "languagemode"}


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

def _self_test_core() -> int:
    checks = []

    def ok(name, cond):
        checks.append((name, bool(cond)))

    # language helpers
    ok("bilingual phrase", mode_from_languages(language_set_from_value("中英双语版")) == "bilingual")
    ok("english only", mode_from_languages(language_set_from_value("English only")) == "en")
    ok("zh dict", mode_from_languages(language_set_from_value({"zh": "x"})) == "zh")
    ok("list of langs", mode_from_languages(language_set_from_value(["zh", "en"])) == "bilingual")
    ok("task en", detect_language_from_task("# T\n输出语言：英文\n")["mode"] == "en")
    ok("task bilingual prose", detect_language_from_task("请输出中英双语版本；中文在上、英文在下。")["mode"] == "bilingual")
    ok("task ambiguous skipped", detect_language_from_task("按案例要求输出中文、英文或双语版本")["mode"] is None)
    ok("task conflict", detect_language_from_task("输出语言：英文\n输出语言：中文\n")["conflict"] is True)

    # markup
    r = convert_markup("CO_2")
    ok("sub CO_2", r["display"] == "CO₂")
    r = convert_markup("Raman shift (cm^{-1})")
    ok("sup cm^-1", r["display"] == "Raman shift (cm⁻¹)")
    r = convert_markup("$\\alpha$-Fe and $\\mu$m")
    ok("latex greek", r["display"] == "α-Fe and μm")
    r = convert_markup("E<sub>g</sub>")
    ok("html sub", r["display"] == "Eg" or r["display"] == "E_g" or "subscript" in ";".join(r["hints"]))
    r = convert_markup("X_{max}")
    ok("mappable multi-letter sub", r["display"] == "Xₘₐₓ" and any("subscript" in h for h in r["hints"]))
    r = convert_markup("X_{AB}")
    ok("unmappable sub keeps markup + hint", "_" in r["display"] and any("subscript" in h for h in r["hints"]))
    ok("plain text unchanged", convert_markup("Temperature (°C)")["display"] == "Temperature (°C)")

    # lint
    iss = lint_target("Yield (mol%", "Yield (mol%", lang="en")
    ok("unbalanced bracket warn", any(i["code"] == "bracket_unbalanced" and i["severity"] == "warn" for i in iss))
    ok("empty target error", lint_target("", "")[0]["severity"] == "error")
    ok("cjk in en warn", any(i["code"] == "cjk_in_english" for i in lint_target("温度", "温度", lang="en")))
    ok("control char error", any(i["code"] == "control_char" for i in lint_target("a\x07b", "a\x07b")))
    ok("unit space advisory info", any(i["code"] == "unit_space_advisory" for i in lint_target("5mg", "5mg")))
    ok("no issue for clean target", not [i for i in lint_target("Temperature (°C)", "Temperature (°C)", lang="en") if i["severity"] in ("warn", "error")])

    # wrapping
    w = wrap_text("Temperature (°C)", 30)
    ok("short label one line", w["lines"] == ["Temperature (°C)"])
    w = wrap_text("The temperature was kept at 25 °C for 30 min under air flow", 14)
    ok("wrap respects width", all(text_width_em(l) <= 14.05 for l in w["lines"]))
    ok("25 °C not split", any("25 °C" in l for l in w["lines"]))
    ok("30 min not split", any("30 min" in l for l in w["lines"]))
    ok("wrap loses no characters", "".join(w["lines"]).replace(" ", "") == "Thetemperaturewaskeptat25°Cfor30minunderairflow")
    w = wrap_text("归一化光电流密度随激发波长的变化曲线", 8)
    ok("cjk wrap width", len(w["lines"]) >= 2 and all(text_width_em(l) <= 8.05 for l in w["lines"]))
    ok("cjk closing punctuation not at line start", all(not l or l[0] not in "，。；：、）" for l in w["lines"]))
    w = wrap_text("第一行\n第二行", 30)
    ok("explicit newline kept", w["lines"] == ["第一行", "第二行"])
    w = wrap_text("Chlorophyll fluorescence (a.u.)", 30)
    ok("long token no split at 30em", w["lines"] == ["Chlorophyll fluorescence (a.u.)"])

    # bbox
    ok("bbox xywh", parse_bbox([10, 20, 30, 40]) == [10.0, 20.0, 40.0, 60.0])
    ok("bbox dict xywh", parse_bbox({"x": 5, "y": 6, "w": 7, "h": 8}) == [5.0, 6.0, 12.0, 14.0])
    ok("bbox dict x0y0x1y1", parse_bbox({"x0": 1, "y0": 2, "x1": 11, "y1": 22}) == [1.0, 2.0, 11.0, 22.0])
    ok("bbox invalid", parse_bbox("nope") is None)
    pl = place_text_block([0, 0, 10, 10], 20, 10, canvas=[100, 100], obstacles=[[20, 40, 60, 80]])
    ok("placement returns box", pl["box"] is not None and len(pl["box"]) == 4)

    # contract
    raw_contract = {
        "updated_images": {"type": "array"},
        "label_check": {"type": "string"},
        "changes_path": {"type": "string"},
        "status": {"type": "string"},
        "uncertainty": {"type": "array"},
        "notes": {"type": "array"},
        "zorp": {"type": "bogus"},
        "count_images": {"type": "number"},
    }
    c = normalize_contract(raw_contract)
    ok("contract fields count", len(c["fields"]) == 8)
    ok("contract field names", [f["name"] for f in c["fields"]][:2] == ["updated_images", "label_check"])
    fake_rows = [{"id": "L01", "language": "en", "original": "A", "corrected": "B", "basis": "x"}]
    fake_model = {"case_id": "t1", "language_mode": "en", "languages": ["en"], "skill": {"name": SKILL_NAME, "version": VERSION},
                  "labels": [], "figures": {}, "jobs": [], "font": {}, "layout": {}}
    ctx_tmp = {
        "case_id": "t1", "status": "complete", "language_mode": "en", "languages": ["en"],
        "limitations": ["lim"], "notes": ["note"], "summary": "sum", "title": "title",
        "image_paths": ["figure_en.png"], "images_by_language": {"en": "figure_en.png"},
        "label_rows": fake_rows, "label_summary": {"rows": 1},
        "label_check_md": "label_check.md", "label_check_json": "label_check.json", "label_check_csv": "label_check.csv",
        "changes_path": "changes.json", "changes_obj": {"changes": [{"label_id": "L01"}]},
        "verify_report_path": "verify_report.json", "verify_report_obj": {"checks": []},
        "prompt_paths": ["/w/prompts/en.md"], "artifacts": ["figure_en.png", "label_check.md"],
        "font": {}, "layout": {}, "environment": {}, "timestamp": "2026-01-01T00:00:00Z",
    }
    vals, fill, missing = fill_contract_fields(c, ctx_tmp)
    ok("contract images array", vals["updated_images"] == ["figure_en.png"])
    ok("contract label_check string", vals["label_check"] == "label_check.md")
    ok("contract changes_path", vals["changes_path"] == "changes.json")
    ok("contract status", vals["status"] == "complete")
    ok("contract uncertainty", vals["uncertainty"] == ["lim"])
    ok("contract unknown no-type -> None + not missing", vals["zorp"] is None and "zorp" not in missing
       and fill["zorp"]["source"].startswith("unrecognized"))
    ok("contract count_images", vals["count_images"] == 1)
    vals2, _, _ = fill_contract_fields(c, ctx_tmp, {"label_check": "override.md"})
    ok("contract override", vals2["label_check"] == "override.md")
    cw = normalize_contract({"required_fields": ["output_images", "status"], "required_files": ["figure_en.png"]})
    ok("contract wrapper fields", [f["name"] for f in cw["fields"]] == ["output_images", "status"])
    ok("contract wrapper file pattern", "figure_en.png" in cw["file_patterns"])
    cn_items = parse_labels_container(
        [{"编号": "L1", "原文": "温度", "中文": "温度", "英文": "Temperature", "位置": "标题", "依据": "术语表"}],
        "$/labels")
    ok("chinese key aliases", cn_items[0]["original"] == "温度" and cn_items[0]["explicit"].get("zh") == "温度"
       and cn_items[0]["explicit"].get("en") == "Temperature" and cn_items[0]["basis"] == "术语表"
       and cn_items[0]["position"] == "标题")
    gl = parse_glossary({"温度": {"zh": "温度", "en": "Temperature"}}, "$/glossary")
    ok("glossary pair parse", len(gl) == 1 and gl[0]["targets"].get("en") == "Temperature")
    ok("task bilingual english prose", detect_language_from_task("Produce a bilingual version of the figure.")["mode"] == "bilingual")
    ok("task english only prose", detect_language_from_task("Return an English-only version.")["mode"] == "en")

    # classification
    ok("classify unchanged", classify_change("Yield (%)", "Yield (%)").startswith("未改动"))
    ok("classify typo", "拼写" in classify_change("Temprature", "Temperature"))
    ok("classify symbol", "符号" in classify_change("Yield (mol%", "Yield (mol%)") or "拼写" in classify_change("Yield (mol%", "Yield (mol%)"))
    ok("classify number", "数字" in classify_change("25 °C", "30 °C"))
    ok("classify language", "语言" in classify_change("温度", "Temperature"))

    # task.md tables
    ttext = "| 编号 | 原文 | 中文 | 英文 | 位置 | 依据 |\n|---|---|---|---|---|---|\n| L1 | Temprature | 温度 | Temperature | y 轴标题 | 拼写 |\n"
    tl, tg, _ = labels_from_task_tables(ttext)
    ok("md table labels", len(tl) == 1 and tl[0]["original"] == "Temprature" and tl[0]["explicit"].get("en") == "Temperature")
    ok("md table zh/en", tl[0]["explicit"].get("zh") == "温度" and tl[0]["basis"] == "拼写")
    gtext = "| 术语 | 中文 | 英文 |\n|---|---|---|\n| yield | 产率 | Yield |\n"
    tl2, tg2, _ = labels_from_task_tables(gtext)
    ok("md table glossary", len(tl2) == 0 and len(tg2) == 1 and tg2[0]["targets"].get("en") == "Yield")

    # image round trip
    with tempfile.TemporaryDirectory() as td:
        p1 = Path(td) / "a.png"
        p2 = Path(td) / "b.png"
        make_test_png(p1, 40, 30, base=(250, 250, 250), patch=(5, 5, 15, 12, (0, 100, 200)))
        make_test_png(p2, 40, 30, base=(250, 250, 250), patch=(5, 5, 15, 12, (0, 100, 200)))
        info = image_info(p1)
        ok("png dimensions", info["format"] == "png" and info["width"] == 40 and info["height"] == 30)
        ok("png decode", decode_png(p1)["width"] == 40 and len(decode_png(p1)["rgb"]) == 40 * 30 * 3)
        d0 = image_diff(p1, p2)
        ok("diff identical", d0["available"] and d0["material_changed_pixels"] == 0)
        p3 = Path(td) / "c.png"
        make_test_png(p3, 40, 30, base=(250, 250, 250), patch=(20, 12, 28, 20, (255, 0, 0)))
        d1 = image_diff(p1, p3, threshold=24, roi_boxes=[[0, 0, 40, 30]])
        ok("diff detects changes", d1["available"] and d1["material_changed_pixels"] > 0 and d1["material_changed_ratio"] > 0)
        d2 = image_diff(p1, p3, roi_boxes=[[5, 5, 15, 12]])
        ok("diff roi inside detected", d2["roi"]["available"] and d2["roi"]["inside_material_changed_ratio"] == 1.0)
        ok("diff roi outside detected", d2["roi"]["outside_material_changed_ratio"] > 0)
        p4 = Path(td) / "d.png"
        make_test_png(p4, 41, 30)
        d3 = image_diff(p1, p4)
        ok("diff size mismatch", not d3["available"] and d3["reason"] == "size_mismatch")

        # mini case model
        case = {
            "case_id": "selftest-core",
            "language": "en",
            "labels": [
                {"id": "L1", "original": "Temprature (°C)", "correct": "Temperature (°C)", "position": "y-axis title", "basis": "spelling"},
                {"id": "L2", "original": "cm-1", "en": "cm^{-1}", "position": "x-axis", "max_chars": 18},
            ],
            "font": {"family": "Arial", "size": 14},
            "output_contract": {"updated_images": {"type": "array"}, "label_check": {"type": "string"}, "status": {"type": "string"}},
        }
        in_dir = Path(td) / "input"
        in_dir.mkdir()
        make_test_png(in_dir / "figure.png", 120, 80)
        (in_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False), encoding="utf-8")
        (in_dir / "task.md").write_text("# task\nOutput language: English.\n", encoding="utf-8")
        files = inventory_files(in_dir)
        model = build_case_model(input_dir=in_dir, work_dir=Path(td) / "work", output_dir=Path(td) / "out",
                                 case_obj=case, task_text="# task\nOutput language: English.\n", files=files)
        ok("model case id", model["case_id"] == "selftest-core")
        ok("model mode en", model["language_mode"] == "en")
        ok("model labels", len(model["labels"]) == 2)
        ok("model markup display", model["labels"][1]["display"].get("en") == "cm⁻¹")
        ok("model job", len(model["jobs"]) == 1 and model["jobs"][0]["output_filename"] == "figure_en.png")
        prompt = build_prompt(model, model["jobs"][0])
        ok("prompt contains target", '"Temperature (°C)"' in prompt and '"cm⁻¹"' in prompt)
        ok("prompt no other language", "English only" in prompt)
        ok("prompt mentions preservation", "Do not change geometry" in prompt)
        rows = build_label_rows(model["labels"], "en", {"en": "figure_en.png"})
        ok("rows count", len(rows) == 2 and all(r["generated_in"] == "figure_en.png" for r in rows))
        ok("rows basis", rows[0]["basis"] == "spelling")
        ok("prompt lines list", "Temperature (°C)" in prompt)
        # contract result assembly
        fake_verify = {"checks": [{"id": "C01", "status": "pass"}]}
        res = assemble_result(model=model, status="complete", rows=rows, summary=summarize_label_rows(rows, model["labels"]),
                              images=[{"language": "en", "filename": "figure_en.png", "exists": True, "path": str(Path(td) / "out" / "figure_en.png"),
                                       "format": "png", "width": 120, "height": 80, "sha256": "x"}],
                              verify_report=fake_verify, limitations=["lim"], notes=["n"], contract_values={"updated_images": ["figure_en.png"], "label_check": "label_check.md", "status": "complete"},
                              contract_fill={}, contract_missing=[], environment={"python": "3"}, artifacts=["figure_en.png", "result.json"],
                              timestamp="2026-01-01T00:00:00Z")
        ok("result case id", res["case_id"] == "selftest-core")
        ok("result status", res["status"] == "complete")
        ok("result contract field", res.get("updated_images") == ["figure_en.png"])
        ok("result uncertainty mirrors limitations", res["uncertainty"] == ["lim"])
        md = render_label_check_md(model, rows, summarize_label_rows(rows, model["labels"]))
        ok("label check md has rows", "Temperature (°C)" in md and "cm⁻¹" in md)
        csv_text = render_label_check_csv(rows)
        ok("label check csv", csv_text.splitlines()[0].startswith("id,language,original"))
        changes = build_changes(model, rows, [])
        ok("changes rollback original", changes["rollback"]["original_texts"].get("L1") == "Temprature (°C)")
        ok("changes count", len(changes["changes"]) == 2)

    passed = sum(1 for _, c in checks if c)
    for name, c in checks:
        if not c:
            print("SELFTEST FAIL: %s" % name)
    print("SELF-TEST %s g2_core %s (%d/%d checks passed)" % ("OK" if passed == len(checks) else "FAILED", VERSION, passed, len(checks)))
    return 0 if passed == len(checks) else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="g2_core.py — shared library for figure-label-fix-bilingual (G2), with self-test.")
    ap.add_argument("--version", action="store_true", help="print the version and exit")
    ap.add_argument("--self-test", action="store_true", help="run the library self-test and exit")
    args = ap.parse_args(argv)
    if args.version:
        print("%s %s" % (SKILL_NAME, VERSION))
        return 0
    if args.self_test:
        return _self_test_core()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

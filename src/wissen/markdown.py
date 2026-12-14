"""Markdown lesen wie Obsidian – ohne Zusatzpaket und ohne Tk.

Umfang (bewusst das, was echte Vaults verwenden):

* YAML-Frontmatter als Teilmenge: ``schlüssel: wert``, Listen (Block und ``[a, b]``),
  Zeichenketten mit/ohne Anführungszeichen, Wahrheitswerte, Zahlen, einstufige
  Unterstrukturen, Blocktext (``|``/``>``). Was darüber hinausgeht, wird als
  „nicht lesbar“ gemeldet und NIE verändert.
* Wikilinks ``[[Ziel]]``, ``[[Ziel|Alias]]``, ``[[Ziel#Abschnitt]]``, Einbettungen
  ``![[bild.png]]`` sowie Markdown-Links ``[Text](pfad.md)``.
* Tags ``#tag`` und ``#bereich/unterbereich`` im Text und in ``tags:``.
* Überschriften, Aufgaben (``- [ ]``), Wortzahl.
* Code (```` ``` ````, `` ` ``) und Kommentare (``%% %%``, ``<!-- -->``) zählen nicht:
  Ein ``[[Link]]`` in einem Codeblock ist kein Link.

``rendern`` zerlegt ein Dokument in Blöcke und Textstücke mit Stilen. Die
Oberfläche zeichnet daraus die Vorschau; die Zerlegung selbst ist testbar.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import quote, unquote

# =============================================================================== Datentypen
WIKILINK, EINBETTUNG, MD_LINK, MD_BILD = "wikilink", "einbettung", "markdown", "bild"


@dataclass(frozen=True, slots=True)
class Verweis:
    ziel: str                    # Dokumentname oder Pfad, ohne Abschnitt und Alias
    alias: str = ""
    abschnitt: str = ""          # Text nach '#', z. B. Überschrift oder ^block
    art: str = WIKILINK
    start: int = 0               # Position des gesamten Verweises im Dokument
    ende: int = 0
    ziel_start: int = 0          # Position des Zieltextes (zum Umschreiben beim Umbenennen)
    ziel_ende: int = 0
    zeile: int = 0
    kontext: str = ""            # die Zeile, in der der Verweis steht


@dataclass(slots=True)
class Dokumentinfo:
    frontmatter: dict[str, Any] = field(default_factory=dict)
    frontmatter_vorhanden: bool = False
    frontmatter_lesbar: bool = True
    text: str = ""                                   # Inhalt ohne Frontmatter
    verweise: list[Verweis] = field(default_factory=list)
    externe_links: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)   # ohne '#', klein, ohne Duplikate
    ueberschriften: list[tuple[int, str, int]] = field(default_factory=list)   # (Ebene, Text, Zeile)
    aufgaben_offen: list[str] = field(default_factory=list)
    aufgaben_erledigt: int = 0
    woerter: int = 0
    aliase: list[str] = field(default_factory=list)
    typ: str = ""                                    # aus typ:/type:/art:/kategorie:
    beziehungen: list[tuple[str, str]] = field(default_factory=list)          # (Eigenschaft, Ziel)

    @property
    def titel_h1(self) -> str:
        return next((text for ebene, text, _ in self.ueberschriften if ebene == 1), "")


class FrontmatterFehler(ValueError):
    """Die Eigenschaften des Dokuments verwenden YAML, das DLive nicht sicher bearbeiten kann."""


# =============================================================================== Maskieren
_ZAUN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)([^\n]+?)(?<!`)\1(?!`)")
_KOMMENTAR = re.compile(r"%%.*?%%|<!--.*?-->", re.S)


def _leeren(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def maskieren(text: str) -> str:
    """Gleich langer Text, in dem Code und Kommentare durch Leerzeichen ersetzt sind."""
    zeilen = text.split("\n")
    offen: tuple[str, int] | None = None
    for nummer, zeile in enumerate(zeilen):
        treffer = _ZAUN.match(zeile)
        if offen is None:
            if treffer:
                offen = (treffer.group(1)[0], len(treffer.group(1)))
                zeilen[nummer] = " " * len(zeile)
        else:
            zeilen[nummer] = " " * len(zeile)
            if treffer and treffer.group(1)[0] == offen[0] and len(treffer.group(1)) >= offen[1] \
                    and not treffer.group(2).strip():
                offen = None
    maskiert = "\n".join(zeilen)
    maskiert = _KOMMENTAR.sub(lambda m: _leeren(m.group(0)), maskiert)
    return _INLINE_CODE.sub(lambda m: _leeren(m.group(0)), maskiert)


# =============================================================================== Frontmatter
_FM_ANFANG = re.compile(r"\A\ufeff?---[ \t]*\r?\n")
_FM_ENDE = re.compile(r"^(?:---|\.\.\.)[ \t]*\r?$", re.M)
_FM_SCHLUESSEL = re.compile(r"^([^\s:#\-\[\]{}\"'][^:]*?)[ \t]*:(?:[ \t]+(.*))?$")
_FM_LISTENPUNKT = re.compile(r"^[ \t]*-(?:[ \t]+(.*))?$")
_WIKILINK_IM_WERT = re.compile(r"\[\[([^\[\]|#\n]+)(?:#[^\[\]|\n]*)?(?:\|[^\[\]\n]*)?\]\]")


def frontmatter_trennen(text: str) -> tuple[str | None, str, int]:
    """``(Frontmatter-Rohtext | None, Inhalt, Position des Inhalts im Gesamttext)``."""
    anfang = _FM_ANFANG.match(text)
    if not anfang:
        return None, text, 0
    ende = _FM_ENDE.search(text, anfang.end())
    if not ende:
        return None, text, 0
    inhalt_ab = ende.end()
    if text[inhalt_ab:inhalt_ab + 2] == "\r\n":
        inhalt_ab += 2
    elif text[inhalt_ab:inhalt_ab + 1] == "\n":
        inhalt_ab += 1
    return text[anfang.end():ende.start()], text[inhalt_ab:], inhalt_ab


def _skalar(roh: str) -> Any:
    wert = roh.strip()
    if not wert:
        return None
    if wert[0] == '"' and wert.endswith('"') and len(wert) >= 2:
        return re.sub(r'\\(["\\nt])', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), wert[1:-1])
    if wert[0] == "'" and wert.endswith("'") and len(wert) >= 2:
        return wert[1:-1].replace("''", "'")
    kommentar = re.search(r"\s#", wert)
    if kommentar:
        wert = wert[:kommentar.start()].rstrip()
    klein = wert.lower()
    if klein in ("null", "~"):
        return None
    if klein in ("true", "false"):
        return klein == "true"
    if re.fullmatch(r"[+-]?\d+", wert):
        return int(wert)
    if re.fullmatch(r"[+-]?\d+\.\d+", wert):
        return float(wert)
    return wert


def _inline_liste(roh: str) -> list[Any]:
    """``[a, "b, c", [[Link]]]`` → Elemente; Kommas in Anführungszeichen und Wikilinks bleiben erhalten."""
    inhalt = roh.strip()[1:-1]
    teile, aktuell, tiefe, quote_zeichen = [], [], 0, ""
    for zeichen in inhalt:
        if quote_zeichen:
            aktuell.append(zeichen)
            if zeichen == quote_zeichen:
                quote_zeichen = ""
        elif zeichen in "\"'":
            quote_zeichen = zeichen
            aktuell.append(zeichen)
        elif zeichen == "[":
            tiefe += 1
            aktuell.append(zeichen)
        elif zeichen == "]":
            tiefe -= 1
            aktuell.append(zeichen)
        elif zeichen == "," and tiefe == 0:
            teile.append("".join(aktuell))
            aktuell = []
        else:
            aktuell.append(zeichen)
    if quote_zeichen or tiefe != 0:
        raise FrontmatterFehler("Liste in den Eigenschaften ist nicht abgeschlossen")
    teile.append("".join(aktuell))
    return [_skalar(teil) for teil in teile if teil.strip()]


def _wert(roh: str) -> Any:
    wert = roh.strip()
    if wert.startswith("[[") and wert.endswith("]]"):
        return wert                                    # unzitierter Wikilink: als Text behandeln
    if wert.startswith("[") and wert.endswith("]"):
        return _inline_liste(wert)
    if wert.startswith("{"):
        raise FrontmatterFehler("Inline-Objekte ({…}) in den Eigenschaften werden nicht unterstützt")
    if wert[:1] in ("&", "*", "!") and not wert.startswith("!["):
        raise FrontmatterFehler("YAML-Anker und -Typangaben werden nicht unterstützt")
    return _skalar(wert)


def frontmatter_lesen(roh: str) -> tuple[dict[str, Any], dict[str, tuple[int, int]]]:
    """Liest die YAML-Teilmenge. Rückgabe: (Werte, Zeilenbereich je Schlüssel [von, bis))."""
    zeilen = roh.replace("\r\n", "\n").split("\n")
    werte: dict[str, Any] = {}
    bereiche: dict[str, tuple[int, int]] = {}
    nummer = 0
    while nummer < len(zeilen):
        zeile = zeilen[nummer]
        if not zeile.strip() or zeile.lstrip().startswith("#"):
            nummer += 1
            continue
        if zeile[:1] in (" ", "\t"):
            raise FrontmatterFehler(f"Unerwartete Einrückung in den Eigenschaften (Zeile {nummer + 1})")
        treffer = _FM_SCHLUESSEL.match(zeile)
        if not treffer:
            raise FrontmatterFehler(f"Eigenschaften nicht lesbar (Zeile {nummer + 1})")
        schluessel, rest = treffer.group(1).strip(), (treffer.group(2) or "").strip()
        beginn = nummer
        nummer += 1
        if rest and rest[0] in "|>" and re.fullmatch(r"[|>][+-]?\d*", rest):
            block = []
            while nummer < len(zeilen) and (not zeilen[nummer].strip() or zeilen[nummer][:1] in (" ", "\t")):
                block.append(zeilen[nummer].strip())
                nummer += 1
            while block and not block[-1]:
                block.pop()
            werte[schluessel] = ("\n" if rest[0] == "|" else " ").join(block)
        elif rest:
            werte[schluessel] = _wert(rest)
        else:
            liste: list[Any] = []
            unterwerte: dict[str, Any] = {}
            while nummer < len(zeilen):
                folge = zeilen[nummer]
                if not folge.strip():
                    nummer += 1
                    continue
                punkt = _FM_LISTENPUNKT.match(folge)
                if punkt and not unterwerte:
                    liste.append(_wert(punkt.group(1) or ""))
                    nummer += 1
                elif folge[:1] in (" ", "\t") and not liste:
                    unter = _FM_SCHLUESSEL.match(folge.strip())
                    if not unter:
                        raise FrontmatterFehler(f"Eigenschaften nicht lesbar (Zeile {nummer + 1})")
                    unterwerte[unter.group(1).strip()] = _wert(unter.group(2) or "") if unter.group(2) else None
                    nummer += 1
                else:
                    break
            while nummer > beginn + 1 and not zeilen[nummer - 1].strip():
                nummer -= 1                              # Leerzeilen am Ende gehören nicht zum Schlüssel
            werte[schluessel] = liste if liste else (unterwerte if unterwerte else None)
        bereiche[schluessel] = (beginn, nummer)
    return werte, bereiche


def _als_liste(wert: Any) -> list[str]:
    if wert is None:
        return []
    if isinstance(wert, (list, tuple)):
        return [str(element).strip() for element in wert if element is not None and str(element).strip()]
    return [str(wert).strip()] if str(wert).strip() else []


def tag_bereinigen(roh: str) -> str:
    tag = re.sub(r"[^\w\-/]", "", str(roh).strip().lstrip("#"), flags=re.UNICODE).strip("/-").lower()
    return "" if not tag or tag.isdigit() else tag


def _yaml_text(wert: Any) -> str:
    if isinstance(wert, bool):
        return "true" if wert else "false"
    if wert is None:
        return ""
    if isinstance(wert, (int, float)):
        return str(wert)
    text = str(wert)
    unkritisch = re.fullmatch(r"[^\s\"'#\[\]{}>|*&!%@`,?:\-][^\"\n#:]*[^\s\"\n#:]|[^\s\"'#\[\]{}>|*&!%@`,?:\-]", text)
    if unkritisch and text.lower() not in ("true", "false", "null", "~", "yes", "no") \
            and not re.fullmatch(r"[+-]?\d+(\.\d+)?", text):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _yaml_zeilen(schluessel: str, wert: Any) -> list[str]:
    if isinstance(wert, (list, tuple)):
        if not wert:
            return [f"{schluessel}: []"]
        return [f"{schluessel}:"] + [f"  - {_yaml_text(element)}" for element in wert]
    text = _yaml_text(wert)
    return [f"{schluessel}: {text}" if text else f"{schluessel}:"]


def frontmatter_setzen(text: str, aenderungen: dict[str, Any]) -> str:
    """Setzt/entfernt (``None``) einzelne Eigenschaften und lässt alles andere zeichengenau stehen.

    Wirft ``FrontmatterFehler``, wenn vorhandene Eigenschaften nicht sicher lesbar sind –
    dann wird das Dokument nicht angefasst.
    """
    roh, inhalt, _ = frontmatter_trennen(text)
    if roh is None:
        neu = [zeile for schluessel, wert in aenderungen.items() if wert is not None
               for zeile in _yaml_zeilen(schluessel, wert)]
        if not neu:
            return text
        return "---\n" + "\n".join(neu) + "\n---\n" + (text.lstrip("\ufeff"))
    _, bereiche = frontmatter_lesen(roh)
    zeilen = roh.replace("\r\n", "\n").split("\n")
    if zeilen and zeilen[-1] == "":
        zeilen.pop()                                     # der Zeilenumbruch vor dem schließenden ---
    ersetzungen = sorted(
        ((bereiche[schluessel], schluessel, wert) for schluessel, wert in aenderungen.items() if schluessel in bereiche),
        key=lambda eintrag: eintrag[0][0], reverse=True,
    )
    for (von, bis), schluessel, wert in ersetzungen:
        bis = min(bis, len(zeilen))
        zeilen[von:bis] = [] if wert is None else _yaml_zeilen(schluessel, wert)
    for schluessel, wert in aenderungen.items():
        if schluessel not in bereiche and wert is not None:
            zeilen.extend(_yaml_zeilen(schluessel, wert))
    if not any(zeile.strip() for zeile in zeilen):
        return inhalt                                    # letzte Eigenschaft entfernt: Block entfällt
    return "---\n" + "\n".join(zeilen) + "\n---\n" + inhalt


# =============================================================================== Verweise, Tags, Struktur
_WIKILINK = re.compile(r"(!?)\[\[([^\[\]\n|#]*)(#[^\[\]\n|]*)?(?:\|([^\[\]\n]*))?\]\]")
_MD_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(\s*(<[^>\n]+>|[^)\s]+)(?:\s+\"[^\"\n]*\")?\s*\)")
_SCHEMA = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.\-]*:")
_TAG = re.compile(r"(?<![\w/#&])#([\w\-/]+)", re.UNICODE)
_UEBERSCHRIFT = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_AUFGABE = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[([ xX])\][ \t]+(.*)$")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_BEZIEHUNG_AUSGENOMMEN = {"tags", "tag", "aliases", "alias", "cssclasses", "cssclass"}
_TYP_SCHLUESSEL = ("typ", "type", "art", "kategorie", "category")


def _zeile_zu(text: str, position: int) -> tuple[int, str]:
    beginn = text.rfind("\n", 0, position) + 1
    ende = text.find("\n", position)
    return text.count("\n", 0, position), text[beginn:ende if ende != -1 else len(text)].strip()[:200]


def analysieren(text: str) -> Dokumentinfo:
    """Zerlegt ein Markdown-Dokument in seine für DLive relevanten Bestandteile."""
    info = Dokumentinfo()
    roh, inhalt, versatz = frontmatter_trennen(text)
    info.text = inhalt
    tags: list[str] = []
    if roh is not None:
        info.frontmatter_vorhanden = True
        try:
            info.frontmatter, _ = frontmatter_lesen(roh)
        except FrontmatterFehler:
            info.frontmatter_lesbar = False
        for schluessel in ("tags", "tag"):
            for eintrag in _als_liste(info.frontmatter.get(schluessel)):
                tags.extend(re.split(r"[,\s]+", eintrag))
        for schluessel in ("aliases", "alias"):
            info.aliase.extend(_als_liste(info.frontmatter.get(schluessel)))
        info.typ = next((str(info.frontmatter[s]).strip() for s in _TYP_SCHLUESSEL
                         if isinstance(info.frontmatter.get(s), (str, int, float)) and str(info.frontmatter[s]).strip()), "")
        for schluessel, wert in info.frontmatter.items():
            if schluessel.lower() in _BEZIEHUNG_AUSGENOMMEN:
                continue
            for eintrag in _als_liste(wert):
                for treffer in _WIKILINK_IM_WERT.finditer(eintrag):
                    info.beziehungen.append((schluessel, treffer.group(1).strip()))

    maske = maskieren(inhalt)
    ohne_verweise = list(maske)

    for treffer in _WIKILINK.finditer(maske):
        ziel = treffer.group(2).strip()
        zeile, kontext = _zeile_zu(inhalt, treffer.start())
        info.verweise.append(Verweis(
            ziel=ziel, alias=(treffer.group(4) or "").strip(), abschnitt=(treffer.group(3) or "")[1:].strip(),
            art=EINBETTUNG if treffer.group(1) else WIKILINK,
            start=versatz + treffer.start(), ende=versatz + treffer.end(),
            ziel_start=versatz + treffer.start(2), ziel_ende=versatz + treffer.end(2),
            zeile=zeile, kontext=kontext,
        ))
        ohne_verweise[treffer.start():treffer.end()] = " " * (treffer.end() - treffer.start())

    for treffer in _MD_LINK.finditer(maske):
        roh_ziel = treffer.group(3)
        ziel = roh_ziel[1:-1] if roh_ziel.startswith("<") else roh_ziel
        ohne_verweise[treffer.start(3):treffer.end(3)] = " " * (treffer.end(3) - treffer.start(3))
        if _SCHEMA.match(ziel):
            info.externe_links.append(ziel)
            continue
        if ziel.startswith("#"):
            continue                                     # Sprungmarke im selben Dokument
        pfad, _, abschnitt = unquote(ziel).partition("#")
        zeile, kontext = _zeile_zu(inhalt, treffer.start())
        innen_start = treffer.start(3) + (1 if roh_ziel.startswith("<") else 0)
        innen_ende = treffer.end(3) - (1 if roh_ziel.startswith("<") else 0)
        ziel_ende = innen_start + (ziel.find("#") if "#" in ziel else innen_ende - innen_start)
        info.verweise.append(Verweis(
            ziel=pfad.strip(), alias=treffer.group(2).strip(), abschnitt=abschnitt.strip(),
            art=MD_BILD if treffer.group(1) else MD_LINK,
            start=versatz + treffer.start(), ende=versatz + treffer.end(),
            ziel_start=versatz + innen_start, ziel_ende=versatz + ziel_ende,
            zeile=zeile, kontext=kontext,
        ))
    info.verweise.sort(key=lambda verweis: verweis.start)

    for url in _URL.findall(maske):
        if url not in info.externe_links:
            info.externe_links.append(url.rstrip(".,;"))

    tags.extend(treffer.group(1) for treffer in _TAG.finditer("".join(ohne_verweise)))
    for tag in tags:
        sauber = tag_bereinigen(tag)
        if sauber and sauber not in info.tags:
            info.tags.append(sauber)

    for nummer, zeile in enumerate(maske.split("\n")):
        kopf = _UEBERSCHRIFT.match(zeile)
        if kopf:
            titel = inhalt.split("\n")[nummer]
            echt = _UEBERSCHRIFT.match(titel)
            info.ueberschriften.append((len(kopf.group(1)), (echt.group(2) if echt else kopf.group(2)).strip(), nummer))
            continue
        aufgabe = _AUFGABE.match(zeile)
        if aufgabe:
            if aufgabe.group(1) == " ":
                original = _AUFGABE.match(inhalt.split("\n")[nummer])
                info.aufgaben_offen.append((original.group(2) if original else aufgabe.group(2)).strip())
            else:
                info.aufgaben_erledigt += 1

    info.woerter = len(re.findall(r"\w+", inhalt, flags=re.UNICODE))
    return info


def verweise_umschreiben(text: str, neues_ziel: Callable[[Verweis], str | None]) -> tuple[str, int]:
    """Ersetzt Ziele von Verweisen. ``neues_ziel`` liefert das neue Ziel oder ``None`` (unverändert).

    Alias, Abschnitt und Einbettungszeichen bleiben erhalten. Rückgabe: (neuer Text, Anzahl Änderungen).
    """
    geaendert = 0
    for verweis in sorted(analysieren(text).verweise, key=lambda v: v.ziel_start, reverse=True):
        ziel = neues_ziel(verweis)
        if ziel is None or ziel == verweis.ziel:
            continue
        if verweis.art in (MD_LINK, MD_BILD):
            eingeklammert = text[verweis.ziel_start - 1:verweis.ziel_start] == "<"
            ziel = ziel if eingeklammert else quote(ziel, safe="/#.-_~()äöüÄÖÜß")
        text = text[:verweis.ziel_start] + ziel + text[verweis.ziel_ende:]
        geaendert += 1
    return text, geaendert


# =============================================================================== Darstellung
@dataclass(frozen=True, slots=True)
class Stueck:
    text: str
    stile: frozenset[str] = frozenset()       # fett, kursiv, code, durchgestrichen, markiert, link, tag
    ziel: str = ""                            # Dokumentname, Tag oder URL
    art: str = ""                             # wikilink | einbettung | url | tag


@dataclass(frozen=True, slots=True)
class Block:
    art: str                                  # h1…h6, absatz, liste, aufgabe, zitat, code, linie, tabelle
    stuecke: tuple[Stueck, ...] = ()
    ebene: int = 0                            # Einrücktiefe von Listen
    marke: str = ""                           # "•", "1.", Hinweis-Titel
    erledigt: bool | None = None
    zeilen: tuple[tuple[str, ...], ...] = ()  # Tabellenzellen
    quellzeile: int = 0                       # Zeile im Dokument (für Aufgaben-Umschalter)

    @property
    def text(self) -> str:
        return "".join(stueck.text for stueck in self.stuecke)


_INLINE_MUSTER: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code", re.compile(r"(`+)(.+?)\1")),
    ("wikilink", re.compile(r"(!?)\[\[([^\[\]\n]+?)\]\]")),
    ("bild", re.compile(r"!\[([^\]\n]*)\]\(([^)\n]+)\)")),
    ("link", re.compile(r"\[([^\]\n]+)\]\(([^)\n]+)\)")),
    ("fett", re.compile(r"\*\*(?!\s)(.+?)(?<!\s)\*\*|__(?!\s)(.+?)(?<!\s)__")),
    ("kursiv", re.compile(r"(?<![\*\w])\*(?![\s\*])(.+?)(?<![\s\*])\*(?!\*)|(?<![\w_])_(?![\s_])(.+?)(?<![\s_])_(?![\w_])")),
    ("durchgestrichen", re.compile(r"~~(?!\s)(.+?)(?<!\s)~~")),
    ("markiert", re.compile(r"==(?!\s)(.+?)(?<!\s)==")),
    ("url", re.compile(r"https?://[^\s<>\"')\]]+")),
    ("tag", re.compile(r"(?<![\w/#&])#([\w\-/]*[^\W\d][\w\-/]*)", re.UNICODE)),
)


def inline(text: str, stile: frozenset[str] = frozenset()) -> list[Stueck]:
    """Zerlegt eine Zeile in Stücke mit Stilen (verschachtelt: ``**fett mit [[Link]]**``)."""
    ergebnis: list[Stueck] = []
    position = 0
    while position < len(text):
        bester: tuple[int, str, re.Match[str]] | None = None
        for name, muster in _INLINE_MUSTER:
            treffer = muster.search(text, position)
            if treffer and (bester is None or treffer.start() < bester[0]):
                bester = (treffer.start(), name, treffer)
        if bester is None:
            ergebnis.append(Stueck(text[position:], stile))
            break
        start, name, treffer = bester
        if start > position:
            ergebnis.append(Stueck(text[position:start], stile))
        if name == "code":
            ergebnis.append(Stueck(treffer.group(2), stile | {"code"}))
        elif name == "wikilink":
            ziel, _, alias = treffer.group(2).partition("|")
            name_ziel, _, abschnitt = ziel.partition("#")
            anzeige = alias.strip() or (ziel.strip() if name_ziel.strip() else abschnitt.strip())
            art = EINBETTUNG if treffer.group(1) else WIKILINK
            ergebnis.append(Stueck(anzeige, stile | {"link"}, ziel=name_ziel.strip(), art=art))
        elif name == "bild":
            ziel = treffer.group(2).strip().strip("<>").split(" ")[0]
            art = "url" if _SCHEMA.match(ziel) else EINBETTUNG
            ergebnis.append(Stueck(treffer.group(1) or ziel, stile | {"link"}, ziel=unquote(ziel), art=art))
        elif name == "link":
            ziel = treffer.group(2).strip().strip("<>").split(' "')[0].strip()
            if _SCHEMA.match(ziel):
                ergebnis.extend(Stueck(s.text, s.stile | {"link"}, ziel=ziel, art="url") for s in inline(treffer.group(1), stile))
            else:
                ergebnis.extend(Stueck(s.text, s.stile | {"link"}, ziel=unquote(ziel).partition("#")[0], art=WIKILINK)
                                for s in inline(treffer.group(1), stile))
        elif name == "url":
            url = treffer.group(0).rstrip(".,;")
            ergebnis.append(Stueck(url, stile | {"link"}, ziel=url, art="url"))
            position = start + len(url)
            continue
        elif name == "tag":
            ergebnis.append(Stueck(treffer.group(0), stile | {"tag"}, ziel=tag_bereinigen(treffer.group(1)), art="tag"))
        else:
            innen = next(gruppe for gruppe in treffer.groups() if gruppe is not None)
            ergebnis.extend(inline(innen, stile | {name}))
        position = treffer.end()
    return [stueck for stueck in ergebnis if stueck.text]


_LISTE = re.compile(r"^([ \t]*)([-*+]|\d+[.)])[ \t]+(.*)$")
_LINIE = re.compile(r"^ {0,3}(?:-{3,}|\*{3,}|_{3,})[ \t]*$")
_TABELLENTRENNER = re.compile(r"^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*$")
_HINWEIS = re.compile(r"^\[!(\w+)\][+-]?[ \t]*(.*)$")


def _zellen(zeile: str) -> tuple[str, ...]:
    kern = zeile.strip()
    kern = kern[1:] if kern.startswith("|") else kern
    kern = kern[:-1] if kern.endswith("|") and not kern.endswith("\\|") else kern
    return tuple(zelle.strip().replace("\\|", "|") for zelle in re.split(r"(?<!\\)\|", kern))


def rendern(text: str) -> list[Block]:
    """Zerlegt ein Dokument (ohne Frontmatter) in darstellbare Blöcke."""
    _, inhalt, versatz = frontmatter_trennen(text)
    basis = text.count("\n", 0, versatz)
    zeilen = inhalt.replace("\r\n", "\n").split("\n")
    bloecke: list[Block] = []
    absatz: list[str] = []
    absatz_ab = 0

    def absatz_abschliessen() -> None:
        if absatz:
            bloecke.append(Block("absatz", tuple(inline("\n".join(absatz))), quellzeile=basis + absatz_ab))
            absatz.clear()

    nummer = 0
    while nummer < len(zeilen):
        zeile = zeilen[nummer]
        zaun = _ZAUN.match(zeile)
        if zaun:
            absatz_abschliessen()
            beginn, code = nummer, []
            nummer += 1
            while nummer < len(zeilen):
                schluss = _ZAUN.match(zeilen[nummer])
                if schluss and schluss.group(1)[0] == zaun.group(1)[0] and len(schluss.group(1)) >= len(zaun.group(1)) \
                        and not schluss.group(2).strip():
                    break
                code.append(zeilen[nummer])
                nummer += 1
            bloecke.append(Block("code", (Stueck("\n".join(code), frozenset({"code"})),),
                                 marke=zaun.group(2).strip(), quellzeile=basis + beginn))
            nummer += 1
            continue
        if not zeile.strip():
            absatz_abschliessen()
            nummer += 1
            continue
        kopf = _UEBERSCHRIFT.match(zeile)
        if kopf:
            absatz_abschliessen()
            bloecke.append(Block(f"h{len(kopf.group(1))}", tuple(inline(kopf.group(2).strip())), quellzeile=basis + nummer))
            nummer += 1
            continue
        if _LINIE.match(zeile):
            absatz_abschliessen()
            bloecke.append(Block("linie", quellzeile=basis + nummer))
            nummer += 1
            continue
        if zeile.lstrip().startswith(">"):
            absatz_abschliessen()
            beginn, zitat = nummer, []
            while nummer < len(zeilen) and zeilen[nummer].lstrip().startswith(">"):
                zitat.append(re.sub(r"^[ \t]*>[ \t]?", "", zeilen[nummer]))
                nummer += 1
            marke = ""
            hinweis = _HINWEIS.match(zitat[0]) if zitat else None
            if hinweis:                                   # Obsidian-Callout: > [!note] Titel
                marke = hinweis.group(2).strip() or hinweis.group(1).capitalize()
                zitat = zitat[1:]
            bloecke.append(Block("zitat", tuple(inline("\n".join(zitat))), marke=marke, quellzeile=basis + beginn))
            continue
        if "|" in zeile and nummer + 1 < len(zeilen) and _TABELLENTRENNER.match(zeilen[nummer + 1]) \
                and "-" in zeilen[nummer + 1]:
            absatz_abschliessen()
            beginn, reihen = nummer, [_zellen(zeile)]
            nummer += 2
            while nummer < len(zeilen) and "|" in zeilen[nummer] and zeilen[nummer].strip():
                reihen.append(_zellen(zeilen[nummer]))
                nummer += 1
            bloecke.append(Block("tabelle", zeilen=tuple(reihen), quellzeile=basis + beginn))
            continue
        punkt = _LISTE.match(zeile)
        if punkt:
            absatz_abschliessen()
            ebene = len(punkt.group(1).replace("\t", "    ")) // 2
            aufgabe = re.match(r"^\[([ xX])\][ \t]+(.*)$", punkt.group(3))
            if aufgabe:
                bloecke.append(Block("aufgabe", tuple(inline(aufgabe.group(2))), ebene=ebene,
                                     erledigt=aufgabe.group(1) != " ", quellzeile=basis + nummer))
            else:
                marke = "•" if punkt.group(2) in "-*+" else punkt.group(2).rstrip(")") .rstrip(".") + "."
                bloecke.append(Block("liste", tuple(inline(punkt.group(3))), ebene=ebene, marke=marke,
                                     quellzeile=basis + nummer))
            nummer += 1
            continue
        if not absatz:
            absatz_ab = nummer
        absatz.append(zeile.strip())
        nummer += 1
    absatz_abschliessen()
    return bloecke


def klartext(text: str, max_zeichen: int = 0) -> str:
    """Lesbarer Text ohne Markdown-Zeichen (für Vorschauzeilen und Zusammenfassungen)."""
    teile = []
    for block in rendern(text):
        if block.art == "tabelle":
            teile.append(" ".join(" ".join(reihe) for reihe in block.zeilen))
        elif block.art != "linie":
            teile.append(block.text)
    ergebnis = re.sub(r"\s+", " ", " ".join(teile)).strip()
    return ergebnis[:max_zeichen].rstrip() + "…" if max_zeichen and len(ergebnis) > max_zeichen else ergebnis


def aufgabe_umschalten(text: str, quellzeile: int) -> str:
    """Hakt die Aufgabe in ``quellzeile`` ab bzw. öffnet sie wieder. Andere Zeilen bleiben unberührt."""
    zeilen = text.split("\n")
    if not 0 <= quellzeile < len(zeilen):
        return text
    treffer = re.match(r"^([ \t]*(?:[-*+]|\d+[.)])[ \t]+\[)([ xX])(\].*)$", zeilen[quellzeile])
    if not treffer:
        return text
    zeilen[quellzeile] = treffer.group(1) + ("x" if treffer.group(2) == " " else " ") + treffer.group(3)
    return "\n".join(zeilen)

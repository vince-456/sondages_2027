#!/usr/bin/env python3
"""Reconstitue le CSV des sondages du premier tour depuis Wikipédia.

Source unique : l'article Wikipédia consacré aux sondages de la présidentielle
française de 2027. Le script lit le HTML rendu par l'API MediaWiki, ne parcourt
que la section « Sondages concernant le premier tour » et reconstruit le CSV
complet depuis le 25 octobre 2022.

Convention demandée : les valeurs censurées (<1, <0,5, <=1, ≤1, etc.) sont
converties en 0. Les tirets et les cellules sans valeur restent vides.
"""

from __future__ import annotations

import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from bs4 import BeautifulSoup
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "sondages_1er_tour_2027.csv"
CANDIDATE_MAP_PATH = ROOT / "scripts" / "candidate_columns.json"

WIKIPEDIA_API = "https://fr.wikipedia.org/w/api.php"
WIKIPEDIA_PAGE = "Liste_de_sondages_sur_l'élection_présidentielle_française_de_2027"
EARLIEST_EXPECTED_DATE = date(2022, 10, 25)

# Ces trois hypothèses Harris utilisent des candidats génériques non comparables
# aux personnalités suivies par le site : elles sont volontairement exclues du CSV.
EXCLUDED_POLL_SIGNATURES = {
    ("harris", "24 25 avril 2025"),
}

MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
}
MONTHS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril",
    5: "mai", 6: "juin", 7: "juillet", 8: "août",
    9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}

# Variantes de noms fréquentes dans les tableaux Wikipédia vers les colonnes
# déjà utilisées par le site. Les autres candidats sont ajoutés automatiquement.
CANDIDATE_ALIASES = {
    "nathalie arthaud": "Arthaud",
    "jean luc melenchon": "Mélenchon",
    "eric zemmour": "Zemmour",
    "fabien roussel": "Roussel",
    "nicolas dupont aignan": "Dupont-Aignan",
    "marine tondelier": "Tondelier",
    "bruno retailleau": "Retailleau",
    "marine le pen": "Le Pen",
    "raphael glucksmann": "Glucksmann",
    "edouard philippe": "Philippe",
    "gabriel attal": "Attal",
    "jordan bardella": "Bardella",
    "dominique de villepin": "Villepin",
    "philippe poutou": "Poutou",
    "david lisnard": "Lisnard",
    "laurent wauquiez": "Wauquiez",
    "olivier faure": "Faure",
    "francois hollande": "Hollande",
    "bruno le maire": "Le Maire",
    "jean lassalle": "Lassalle",
    "francois ruffin": "Ruffin",
    "teddy riner": "Riner",
    "yannick jadot": "Jadot",
    "bernard cazeneuve": "Cazeneuve",
    "karim bouamrane": "Bouamrane",
    "gerald darmanin": "Darmanin",
    "natacha polony": "Polony",
    "sarah knafo": "Knafo",
    "sandrine rousseau": "Rousseau",
    "xavier bertrand": "Bertrand",
    "francois bayrou": "Bayrou",
    "francois asselineau": "Asselineau",
    "segolene royal": "Royal",
    "sebastien lecornu": "Lecornu",
    "jerome guedj": "Guedj",
    "emmanuel maurel": "Maurel",
    "sebastien bonnal": "Bonnal",
    "bonnal": "Bonnal",
    "philippe de villiers": "Villiers",
    "michel barnier": "Barnier",
    "elisabeth borne": "Borne",
    "jean castex": "Castex",
    "yael braun pivet": "Braun-Pivet",
    "carole delga": "Delga",
    "anne hidalgo": "Hidalgo",
    "valerie pecresse": "Pécresse",
    "emmanuel macron": "Macron",
    "autres": "Candidat divers",
    "autre": "Candidat divers",
    "candidat divers": "Candidat divers",
    "candidat ps pp": "Candidat PS / PP",
    "candidat epr": "Candidat EPR",
    "candidat lr": "Candidat LR",
    "candidat rn": "Candidat RN",
    "candidat re": "Candidat EPR",
    "candidat de gauche hors ps pp": "Candidat de gauche hors PS / PP",
    "candidat de gauche hors lfi": "Candidat de gauche hors LFI",
    "candidat de la gauche unie": "Candidat de la gauche unie",
}

SURNAME_PARTICLES = {
    "de", "du", "des", "la", "le", "van", "von", "der", "den",
    "da", "do", "dos", "di", "del", "della",
}


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.lower().replace("’", "'")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def fetch_wikipedia_html() -> tuple[str, int]:
    """Récupère le HTML rendu par MediaWiki et l'identifiant de révision.

    Le HTML est préféré au wikitexte brut : le navigateur MediaWiki a déjà
    interprété les modèles, liens, retours à la ligne et cellules fusionnées.
    Le parseur HTML ci-dessous reconstruit ensuite explicitement la grille
    logique des tableaux (rowspan/colspan).
    """
    params = urlencode({
        "action": "parse",
        "page": WIKIPEDIA_PAGE,
        "prop": "text|revid",
        "format": "json",
        "formatversion": 2,
    })
    request = Request(
        f"{WIKIPEDIA_API}?{params}",
        headers={
            "User-Agent": "Sondages2027-WikipediaImporter/2.0 (GitHub Actions)",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=90) as response:
        payload = json.loads(response.read().decode("utf-8"))

    parsed = payload.get("parse")
    if not isinstance(parsed, dict):
        raise RuntimeError("L'API Wikipédia n'a pas renvoyé de bloc 'parse'.")

    rendered_html = parsed.get("text")
    if isinstance(rendered_html, dict):
        rendered_html = rendered_html.get("*")
    if not isinstance(rendered_html, str) or not rendered_html.strip():
        raise RuntimeError("Le HTML rendu par Wikipédia est vide ou illisible.")

    revision_id = parsed.get("revid")
    if not isinstance(revision_id, int):
        raise RuntimeError("L'API Wikipédia n'a pas fourni d'identifiant de révision valide.")
    return rendered_html, revision_id

def clean_wiki_text(value: str) -> str:
    value = re.sub(r"<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*/\s*>", "", value, flags=re.I | re.S)
    value = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", value)
    value = re.sub(r"\[\[([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"\{\{\s*(?:abrd|blanc)\s*\|([^{}]+)\}\}", r"\1", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("'''", "").replace("''", "")
    value = value.replace("\u00a0", " ").replace("\u202f", " ")
    return " ".join(value.split()).strip(" |\t\n")


def parse_wiki_date_range(value: str, default_year: int | None) -> tuple[date, date] | None:
    """Parse « 30-31 mars 2023 », « 31 août - 2 septembre », etc."""
    text = str(value or "")
    text = re.sub(r"<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*/\s*>", "", text, flags=re.I | re.S)
    text = re.sub(r"\{\{\s*1er\s*\}\}", "1", text, flags=re.I)
    text = re.sub(r"\b1er\b", "1", text, flags=re.I)
    text = re.sub(r"\{\{\s*date\s*\|([^{}]+)\}\}", r"\1", text, flags=re.I)
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("–", "-").replace("—", "-").replace("−", "-")
    text = text.replace("\u00a0", " ").replace("\u202f", " ")

    explicit_years = re.findall(r"\b(20\d{2})\b", text)
    year = int(explicit_years[-1]) if explicit_years else default_year
    if year is None:
        return None
    text = re.sub(r"\b20\d{2}\b", " ", text)
    text = re.sub(r"\{\{[^{}]*\}\}", " ", text)

    month_pattern = "|".join(sorted(MONTHS.keys(), key=len, reverse=True))
    month_matches = list(re.finditer(rf"\b({month_pattern})\b", normalize(text)))
    if not month_matches:
        return None

    def last_day(fragment: str) -> int | None:
        numbers = re.findall(r"\b(\d{1,2})\b", fragment)
        return int(numbers[-1]) if numbers else None

    normalized_text = normalize(text)
    month_matches = list(re.finditer(rf"\b({month_pattern})\b", normalized_text))
    first_month = MONTHS[month_matches[0].group(1)]

    if len(month_matches) >= 2:
        second_month = MONTHS[month_matches[1].group(1)]
        start_day = last_day(normalized_text[:month_matches[0].start()])
        end_day = last_day(normalized_text[month_matches[0].end():month_matches[1].start()])
        if start_day is None or end_day is None:
            return None
        start_year = year
        end_year = year + 1 if second_month < first_month else year
    else:
        numbers = re.findall(r"\b(\d{1,2})\b", normalized_text[:month_matches[0].start()])
        if not numbers:
            return None
        if len(numbers) >= 2:
            start_day, end_day = int(numbers[-2]), int(numbers[-1])
        else:
            start_day = end_day = int(numbers[-1])
        second_month = first_month
        start_year = end_year = year

    try:
        start = date(start_year, first_month, start_day)
        end = date(end_year, second_month, end_day)
    except ValueError:
        return None
    if start > end:
        return None
    return start, end


def format_french_date_range(start: date, end: date) -> str:
    if start == end:
        return f"{start.day} {MONTHS_FR[start.month]} {end.year}"
    if start.year == end.year and start.month == end.month:
        return f"{start.day}-{end.day} {MONTHS_FR[end.month]} {end.year}"
    return f"{start.day} {MONTHS_FR[start.month]} - {end.day} {MONTHS_FR[end.month]} {end.year}"


def normalize_score(value: str) -> tuple[str, bool]:
    """Retourne (score CSV français, valeur censurée convertie en zéro)."""
    raw = str(value or "").strip()
    raw = raw.replace("−", "-").replace("，", ",")
    raw = re.sub(r"<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*/\s*>", "", raw, flags=re.I | re.S)
    raw = re.sub(r"\{\{\s*blanc\s*\|\s*([^{}|]+)\s*\}\}", r"\1", raw, flags=re.I)
    raw = re.sub(r"\{\{\s*formatnum\s*[:|]\s*([^{}|]+).*?\}\}", r"\1", raw, flags=re.I)
    raw = re.sub(r"\{\{\s*Infobox[^{}]*\}\}\s*\|?", "", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = raw.replace("'''", "").replace("''", "")
    raw = raw.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    raw = raw.replace(",", ".")

    if not raw or raw in {"—", "–", "-", "?", "nd", "n.d."}:
        return "", False

    censored = re.fullmatch(r"(?:<|<=|≤)\s*(\d+(?:\.\d+)?)", raw)
    if censored:
        return "0", True

    try:
        number = Decimal(raw)
    except InvalidOperation:
        # Certaines cellules contiennent une annotation après le chiffre.
        numeric_prefix = re.match(r"^(-?\d+(?:\.\d+)?)", raw)
        if not numeric_prefix:
            return "", False
        try:
            number = Decimal(numeric_prefix.group(1))
        except InvalidOperation:
            return "", False

    text = format(number.normalize(), "f")
    return text.replace(".", ","), False


def clean_sample(value: str) -> str:
    # Ne récupérer un effectif que si toute la cellule est réellement numérique.
    # Extraire simplement les chiffres d'une cellule quelconque est dangereux :
    # une URL peut contenir « 2027 » et être prise pour un faux échantillon.
    raw = str(value or "").strip()
    raw = re.sub(
        r"<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*/\s*>",
        "",
        raw,
        flags=re.I | re.S,
    )

    # Formats Wikipédia usuels : {{formatnum:12005}}, {{formatnum|12005}},
    # et {{nombre|12005}}.
    template = re.fullmatch(
        r"\s*\{\{\s*(?:formatnum|nombre)\s*[:|]\s*([^{}]+?)\s*\}\}\s*",
        raw,
        flags=re.I,
    )
    if template:
        raw = template.group(1)
    else:
        raw = re.sub(r"<[^>]+>", "", raw)
        raw = raw.replace("'", "").strip()

    raw = raw.replace("\u00a0", " ").replace("\u202f", " ").strip()

    # Entier seul, éventuellement avec séparateurs de milliers.
    # Les décimales, URL et textes contenant des chiffres sont refusés.
    if re.fullmatch(r"\d+", raw):
        return raw
    if re.fullmatch(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+", raw):
        return re.sub(r"[ \u00a0\u202f]", "", raw)
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
        return re.sub(r"[.,]", "", raw)
    return ""


def map_institute(value: str) -> str:
    """Ramène les libellés de commande/partenaires au nom de l'institut."""
    name = clean_wiki_text(value)
    key = normalize(name)
    if "harris" in key:
        return "Harris"
    if "cluster 17" in key or "cluster17" in key:
        return "Cluster17"
    if "ipsos" in key:
        return "Ipsos"
    if "opinionway" in key:
        return "OpinionWay"
    if key.startswith("ifop"):
        return "Ifop"
    if key.startswith("elabe"):
        return "Elabe"
    if key.startswith("odoxa"):
        return "Odoxa"
    if key.startswith("yougov"):
        return "YouGov"
    if key.startswith("verian"):
        return "Verian"
    if key.startswith("kantar"):
        return "Kantar"
    if key == "toluna harris interactive":
        return "Harris"
    return name


def load_candidate_mapping() -> dict[str, dict[str, str]]:
    if not CANDIDATE_MAP_PATH.exists():
        return {"by_id": {}, "by_name": {}}
    data = json.loads(CANDIDATE_MAP_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RuntimeError("candidate_columns.json doit contenir un objet JSON.")
    by_id = data.get("by_id", {})
    by_name = data.get("by_name", {})
    if not isinstance(by_id, dict) or not isinstance(by_name, dict):
        raise RuntimeError("Les clés by_id et by_name doivent être des objets JSON.")
    return {
        "by_id": {normalize(k): str(v) for k, v in by_id.items()},
        "by_name": {normalize(k): str(v) for k, v in by_name.items()},
    }


def save_candidate_mapping(mapping: dict[str, dict[str, str]]) -> None:
    CANDIDATE_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = CANDIDATE_MAP_PATH.with_suffix(".json.tmp")
    payload = {
        "by_id": dict(sorted(mapping["by_id"].items())),
        "by_name": dict(sorted(mapping["by_name"].items())),
    }
    try:
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp_path.replace(CANDIDATE_MAP_PATH)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def surname_from_name(full_name: str) -> str:
    cleaned = re.sub(r"\s*\([^)]*\)", "", str(full_name or "")).strip()
    tokens = cleaned.split()
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    start = len(tokens) - 1
    while start > 0 and normalize(tokens[start - 1]) in SURNAME_PARTICLES:
        start -= 1
    return " ".join(tokens[start:])


def map_candidate(
    value: str,
    headers: list[str],
    mapping: dict[str, dict[str, str]],
) -> str:
    """Associe un nom Wikipédia à une colonne CSV, ou crée une colonne."""
    name = clean_wiki_text(str(value or ""))
    name = re.sub(r"\s*\([^)]*\)", "", name).strip()
    if not name:
        return ""

    name_key = normalize(name)
    if name_key in mapping["by_name"]:
        return mapping["by_name"][name_key]
    if name_key in CANDIDATE_ALIASES:
        column = CANDIDATE_ALIASES[name_key]
        mapping["by_name"][name_key] = column
        return column

    known_headers = {normalize(header): header for header in headers[4:]}
    # Certaines périodes utilisent des intitulés génériques différents
    # (par exemple « Candidat PS / DVG »). On conserve cet intitulé plutôt
    # que de le transformer à tort en nom de famille (« DVG »).
    if name_key.startswith("candidat "):
        column = known_headers.get(name_key, name)
        mapping["by_name"][name_key] = column
        return column
    if name_key in known_headers:
        column = known_headers[name_key]
        mapping["by_name"][name_key] = column
        return column

    surname = surname_from_name(name)
    surname_key = normalize(surname)
    if surname_key in known_headers:
        column = known_headers[surname_key]
    else:
        column = surname or name
        used = {normalize(header) for header in headers[4:]}
        used.update(normalize(value) for value in mapping["by_name"].values())
        if normalize(column) in used:
            first_name = name.split()[0] if name.split() else "candidat"
            column = f"{column} ({first_name})"

    mapping["by_name"][name_key] = column
    return column


def read_csv_headers() -> list[str]:
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"CSV introuvable : {CSV_PATH}")
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise RuntimeError("Le CSV actuel ne contient pas d'en-tête.")
        headers = list(reader.fieldnames)
    required = ["Année", "Date", "Sondeur", "Échantillon"]
    missing = [name for name in required if name not in headers]
    if missing:
        raise RuntimeError("Colonnes de base absentes du CSV actuel : " + ", ".join(missing))
    return headers


def html_cell_text(cell) -> str:
    """Extrait le texte visible d'une cellule HTML sans ses notes de référence."""
    if cell is None:
        return ""
    fragment = BeautifulSoup(str(cell), "lxml")
    for ignored in fragment.select("sup.reference, .mw-editsection, script, style"):
        ignored.decompose()
    value = fragment.get_text(" ", strip=True)
    value = value.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2009", " ")
    return " ".join(value.split())


def html_cell_values(cell) -> list[tuple[str, str | None]]:
    """Extrait le score et le candidat alternatif éventuel d'une cellule HTML."""
    if cell is None:
        return [("", None)]

    inner_html = "".join(str(child) for child in cell.contents)
    fragments = re.split(r"<hr\b[^>]*>", inner_html, flags=re.I)
    results: list[tuple[str, str | None]] = []

    for fragment in fragments:
        parts = re.split(r"<br\b[^>]*>", fragment, maxsplit=1, flags=re.I)
        candidate = None

        if len(parts) > 1:
            # Cas habituel : score suivi d'un <br> et du candidat.
            score_part = html_cell_text(parts[0])

            candidate_soup = BeautifulSoup(parts[1], "lxml")
            for ignored in candidate_soup.select(
                "sup.reference, .mw-editsection, script, style"
            ):
                ignored.decompose()

            links = candidate_soup.find_all("a")
            if links:
                candidate = " ".join(links[0].get_text(" ", strip=True).split())
            else:
                plain = html_cell_text(candidate_soup)
                if plain and len(plain) <= 60:
                    candidate = plain

        else:
            # Nouveau cas : candidat dans <small>, sans <br> préalable.
            fragment_soup = BeautifulSoup(fragment, "lxml")

            for ignored in fragment_soup.select(
                "sup.reference, .mw-editsection, script, style"
            ):
                ignored.decompose()

            small = fragment_soup.find("small")

            if small:
                links = small.find_all("a")
                if links:
                    candidate = " ".join(
                        links[0].get_text(" ", strip=True).split()
                    )
                    small.decompose()

            score_part = html_cell_text(fragment_soup)

        results.append((score_part, candidate))

    return results or [("", None)]


def expand_html_table(table):
    """Reconstruit la grille d'un tableau HTML en respectant rowspan et colspan.

    Chaque case contient (balise HTML, index de la ligne où la cellule commence).
    Les cellules fusionnées sont donc présentes à toutes les positions qu'elles
    occupent visuellement, sans perdre leur origine.
    """
    trs = [
        tr for tr in table.find_all("tr")
        if tr.find_parent("table") is table
    ]
    active: dict[int, tuple[object, int, int]] = {}
    expanded: list[dict[int, tuple[object, int]]] = []

    for row_index, tr in enumerate(trs):
        grid: dict[int, tuple[object, int]] = {}
        next_active: dict[int, tuple[object, int, int]] = {}

        # Cellules commencées sur une ligne précédente.
        for column, (cell, origin_row, remaining) in active.items():
            grid[column] = (cell, origin_row)
            if remaining > 1:
                next_active[column] = (cell, origin_row, remaining - 1)

        column = 0
        for cell in tr.find_all(["th", "td"], recursive=False):
            while column in grid:
                column += 1

            try:
                colspan = max(1, int(cell.get("colspan", 1)))
            except (TypeError, ValueError):
                colspan = 1
            try:
                rowspan = max(1, int(cell.get("rowspan", 1)))
            except (TypeError, ValueError):
                rowspan = 1

            for offset in range(colspan):
                target = column + offset
                grid[target] = (cell, row_index)
                if rowspan > 1:
                    next_active[target] = (cell, row_index, rowspan - 1)

            column += colspan

        expanded.append(grid)
        active = next_active

    return trs, expanded


def html_header_kind(value: str) -> str:
    key = normalize(value)
    if key in {"sondeur", "institut", "institut de sondage"}:
        return "institute"
    if key in {"date", "dates", "periode", "période"}:
        return "date"
    if key.startswith("echantillon") or key.startswith("échantillon"):
        return "sample"
    return ""


def find_html_table_header(rows, expanded):
    """Trouve l'en-tête logique et les colonnes de candidats d'un tableau."""
    choices = []

    for row_index, tr in enumerate(rows):
        direct_headers = tr.find_all("th", recursive=False)
        if not direct_headers:
            continue

        grid = expanded[row_index]
        fixed: dict[str, int] = {}
        labels: dict[int, str] = {}

        for column, (cell, _origin) in grid.items():
            if getattr(cell, "name", None) != "th":
                continue
            label = html_cell_text(cell)
            if not label:
                continue
            labels[column] = label
            kind = html_header_kind(label)
            if kind and kind not in fixed:
                fixed[kind] = column

        if not all(name in fixed for name in ("institute", "date", "sample")):
            continue

        candidate_columns = []
        for column, label in sorted(labels.items()):
            if column in fixed.values():
                continue
            if normalize(label) in {"vote blanc", "blanc", "suffrages exprimes", "suffrages exprimés"}:
                continue
            candidate_columns.append((column, label))

        if candidate_columns:
            choices.append((len(candidate_columns), row_index, fixed, candidate_columns))

    if not choices:
        return None

    # Le dernier en-tête complet est généralement le plus précis. En cas
    # d'égalité, il permet de privilégier le niveau inférieur des en-têtes.
    _count, row_index, fixed, candidate_columns = max(
        choices, key=lambda item: (item[0], item[1])
    )
    return row_index, fixed, candidate_columns


def iter_first_tour_html_tables(rendered_html: str):
    """Énumère les tableaux du premier tour avec l'année de leur sous-section."""
    soup = BeautifulSoup(rendered_html, "lxml")
    first_tour_heading = None

    for heading in soup.find_all("h2"):
        headline = heading.find(class_="mw-headline")
        title = headline.get_text(" ", strip=True) if headline else heading.get_text(" ", strip=True)
        if normalize(title) == "sondages concernant le premier tour":
            first_tour_heading = heading
            break

    if first_tour_heading is None:
        raise RuntimeError("La section Wikipédia du premier tour est introuvable.")

    current_year: int | None = None
    for element in first_tour_heading.find_all_next():
        if element.name == "h2":
            break

        if element.name in {"h3", "h4", "h5"}:
            headline = element.find(class_="mw-headline")
            title = headline.get_text(" ", strip=True) if headline else element.get_text(" ", strip=True)
            year_match = re.search(r"\bAnnée\s+(20\d{2})\b", title, flags=re.I)
            if year_match:
                current_year = int(year_match.group(1))
            elif normalize(title) == "autres":
                current_year = None

        if element.name == "table" and element.find_parent("table") is None:
            yield current_year, element


def parse_html_table(
    table,
    default_year: int | None,
    headers: list[str],
    candidate_mapping: dict[str, dict[str, str]],
    stats: Counter,
    table_number: int,
) -> tuple[list[dict[str, str]], bool]:
    """Convertit un tableau HTML du premier tour en hypothèses au format CSV."""
    trs, expanded = expand_html_table(table)
    header = find_html_table_header(trs, expanded)
    if header is None:
        stats["tableaux_sans_en_tete_reconnu"] += 1
        return [], False

    header_row, fixed_columns, candidate_columns = header
    institute_col = fixed_columns["institute"]
    date_col = fixed_columns["date"]
    sample_col = fixed_columns["sample"]
    total_columns = max((max(row.keys()) + 1 for row in expanded if row), default=0)

    output: list[dict[str, str]] = []
    active_poll: dict | None = None
    table_polls = 0

    for row_index in range(header_row + 1, len(trs)):
        tr = trs[row_index]
        grid = expanded[row_index]
        direct_cells = tr.find_all(["th", "td"], recursive=False)

        # Les lignes éditoriales (annonces de candidature, retraits, etc.)
        # occupent toute la largeur du tableau et ne sont pas des hypothèses.
        if len(direct_cells) == 1:
            try:
                editorial_colspan = max(1, int(direct_cells[0].get("colspan", 1)))
            except (TypeError, ValueError):
                editorial_colspan = 1
            if editorial_colspan > 1:
                # Wikipédia insère parfois une annonce (candidature, retrait,
                # événement politique) sur une cellule fusionnée sur toute la
                # largeur du tableau. Ce n'est pas une ligne de sondage.
                active_poll = None
                continue

        date_entry = grid.get(date_col)
        parsed_dates = None
        starts_new_poll = False

        if date_entry is not None:
            date_cell, date_origin = date_entry
            date_text = html_cell_text(date_cell)
            try:
                date_colspan = max(1, int(date_cell.get("colspan", 1)))
            except (TypeError, ValueError):
                date_colspan = 1
            # Une cellule éditoriale fusionnée peut traverser visuellement
            # la colonne Date. Seule une vraie cellule Date isolée démarre
            # un nouveau sondage.
            if date_colspan == 1 and date_origin == row_index:
                parsed_dates = parse_wiki_date_range(date_text, default_year)
                starts_new_poll = parsed_dates is not None

        if starts_new_poll:
            date_cell, _ = date_entry
            start_date, end_date = parsed_dates

            # Le CSV du projet commence volontairement le 25 octobre 2022.
            # On ignore les sondages antérieurs, comme dans l'ancien importeur.
            if end_date < EARLIEST_EXPECTED_DATE or start_date < EARLIEST_EXPECTED_DATE:
                stats["sondages_avant_periode_ignores"] += 1
                active_poll = None
                continue

            sample_entry = grid.get(sample_col)
            sample_text = html_cell_text(sample_entry[0]) if sample_entry else ""
            sample = clean_sample(sample_text)
            if not sample or int(sample) < 100:
                stats["echantillons_illisibles"] += 1
                raise RuntimeError(
                    "Import annulé : échantillon introuvable ou invalide pour "
                    f"le tableau {table_number}, date {html_cell_text(date_cell)!r} "
                    f"(valeur lue : {sample_text!r}). Le CSV existant n'a pas été modifié."
                )

            institute_entry = grid.get(institute_col)
            institute_text = html_cell_text(institute_entry[0]) if institute_entry else ""
            institute = map_institute(institute_text or "Institut inconnu")

            if active_poll is not None and active_poll["hypotheses"] == 0:
                raise RuntimeError(
                    "Import annulé : aucune hypothèse exploitable pour "
                    f"{active_poll['institute']} / "
                    f"{format_french_date_range(active_poll['start'], active_poll['end'])}. "
                    "Le CSV existant n'a pas été modifié."
                )

            active_poll = {
                "institute": institute,
                "start": start_date,
                "end": end_date,
                "sample": sample,
                "hypotheses": 0,
            }
            table_polls += 1
            stats["sondages_lus"] += 1

        if active_poll is None:
            continue

        context = (
            f"{active_poll['institute']} / "
            f"{format_french_date_range(active_poll['start'], active_poll['end'])} / "
            f"échantillon {active_poll['sample']}"
        )
        scores: dict[str, str] = {}
        # expand_html_table() répète une cellule à chaque colonne couverte par
        # son colspan. Un score ne doit être lu qu'une fois, sur sa première
        # colonne candidate, sans quoi il serait dupliqué dans plusieurs
        # candidats.
        seen_candidate_cells: set[int] = set()

        for column, header_name in candidate_columns:
            cell_entry = grid.get(column)
            if cell_entry is None:
                continue
            cell = cell_entry[0]
            if getattr(cell, "name", None) != "td":
                continue
            cell_identity = id(cell)
            if cell_identity in seen_candidate_cells:
                continue
            seen_candidate_cells.add(cell_identity)

            for raw_score, substituted_candidate in html_cell_values(cell):
                candidate_name = substituted_candidate or header_name
                if "vote blanc" in normalize(candidate_name):
                    continue

                score, was_censored = normalize_score(raw_score)
                if was_censored:
                    stats["scores_censures_convertis_en_zero"] += 1
                if not score:
                    continue

                try:
                    numeric_score = Decimal(score.replace(",", "."))
                except InvalidOperation as exc:
                    raise RuntimeError(
                        f"Score non numérique après normalisation ({context}, {candidate_name}): {score!r}"
                    ) from exc
                if numeric_score < 0 or numeric_score > Decimal("100"):
                    raise RuntimeError(
                        "Import annulé : score candidat hors de l'intervalle 0–100. "
                        f"{context}, candidat {candidate_name!r}, score {score!r}. "
                        "Le CSV existant n'a pas été modifié."
                    )

                candidate_column = map_candidate(candidate_name, headers, candidate_mapping)
                if candidate_column:
                    scores[candidate_column] = score

        if scores:
            row = {
                "Année": str(active_poll["end"].year),
                "Date": format_french_date_range(active_poll["start"], active_poll["end"]),
                "Sondeur": active_poll["institute"],
                "Échantillon": active_poll["sample"],
            }
            row.update(scores)
            output.append(row)
            active_poll["hypotheses"] += 1
            stats["lignes_hypotheses_lues"] += 1
        else:
            stats["hypotheses_sans_score"] += 1

    if active_poll is not None and active_poll["hypotheses"] == 0:
        raise RuntimeError(
            "Import annulé : aucune hypothèse exploitable pour "
            f"{active_poll['institute']} / "
            f"{format_french_date_range(active_poll['start'], active_poll['end'])}. "
            "Le CSV existant n'a pas été modifié."
        )

    if table_polls == 0:
        raise RuntimeError(
            f"Tableau du premier tour reconnu (n° {table_number}) mais aucun sondage n'a été lu. "
            "Le format HTML de Wikipédia a peut-être changé."
        )

    stats["tableaux_reconnus"] += 1
    return output, True


def parse_all_first_tour_polls(
    rendered_html: str,
    headers: list[str],
    mapping: dict[str, dict[str, str]],
):
    """Extrait toutes les hypothèses des tableaux HTML du premier tour."""
    stats: Counter = Counter()
    records: list[dict[str, str]] = []
    recognized_tables = 0
    inspected_tables = 0

    for table_number, (year, table) in enumerate(iter_first_tour_html_tables(rendered_html), start=1):
        inspected_tables += 1
        parsed, recognized = parse_html_table(
            table, year, headers, mapping, stats, table_number
        )
        if not recognized:
            continue

        # Exclure les sondages identifiés avant d'ajouter leurs lignes ou
        # leurs éventuelles nouvelles colonnes au CSV final.
        kept_rows = []
        for row in parsed:
            signature = (normalize(row.get("Sondeur", "")), normalize(row.get("Date", "")))
            if signature in EXCLUDED_POLL_SIGNATURES:
                stats["hypotheses_exclues_regle_projet"] += 1
            else:
                kept_rows.append(row)
        parsed = kept_rows

        recognized_tables += 1
        records.extend(parsed)
        for row in parsed:
            for candidate in list(row.keys())[4:]:
                if candidate not in headers:
                    headers.append(candidate)

    if recognized_tables == 0:
        raise RuntimeError(
            "Aucun tableau de sondages du premier tour n'a été reconnu dans le HTML Wikipédia."
        )

    # Compléter toutes les lignes avec toutes les colonnes candidates présentes.
    for row in records:
        for column in headers:
            row.setdefault(column, "")

    # Suppression des seuls doublons parfaitement identiques.
    unique: dict[tuple, dict[str, str]] = {}
    for row in records:
        score_signature = tuple((column, row.get(column, "")) for column in headers[4:])
        key = (row["Date"], normalize(row["Sondeur"]), row["Échantillon"], score_signature)
        if key in unique:
            stats["doublons_strictement_identiques_ignores"] += 1
        else:
            unique[key] = row

    result = list(unique.values())
    # Ordre chronologique du graphique (ancien vers récent).
    # Le tri est stable : les sondages ayant la même date gardent leur ordre
    # d'apparition dans les tableaux Wikipédia, sans tri alphabétique du sondeur.
    result.sort(
        key=lambda row: parse_csv_date_end(row["Date"], int(row["Année"])) or date.min
    )

    starts = []
    years = set()
    for row in result:
        dates = parse_wiki_date_range(row["Date"], int(row["Année"]))
        if dates:
            starts.append(dates[0])
            years.add(dates[1].year)

    if len(result) < 100:
        raise RuntimeError(
            f"Extraction anormalement petite : {len(result)} hypothèses trouvées "
            "(minimum de sécurité : 100). Le CSV existant n'a pas été modifié."
        )
    if not starts or min(starts) != EARLIEST_EXPECTED_DATE:
        earliest = min(starts).isoformat() if starts else "aucune date"
        raise RuntimeError(
            f"La première date attendue est le 25 octobre 2022, mais l'extraction commence le {earliest}. "
            "Le CSV n'a pas été modifié."
        )
    missing_years = {2023, 2024, 2025, 2026} - years
    if missing_years:
        raise RuntimeError(
            "Il manque des années dans l'extraction Wikipédia : "
            + ", ".join(map(str, sorted(missing_years)))
            + ". Le CSV n'a pas été modifié."
        )

    # Tests de non-régression sur les deux sondages dont l'absence/la date
    # erronée avaient été signalées. Ils évitent qu'une extraction partielle
    # soit publiée silencieusement à l'avenir.
    required_polls = {
        ("Cluster17", "2-5 avril 2024"),
        ("Harris", "1-4 septembre 2023"),
    }
    found_polls = {(row["Sondeur"], row["Date"]) for row in result}
    missing_polls = required_polls - found_polls
    if missing_polls:
        details = "; ".join(f"{institute} / {poll_date}" for institute, poll_date in sorted(missing_polls))
        raise RuntimeError(
            "Import annulé : sondage(s) historique(s) attendu(s) absent(s) : "
            + details
            + ". Vérifie la structure des tableaux Wikipédia. Le CSV existant n'a pas été modifié."
        )

    return result, stats, [None] * recognized_tables

def parse_csv_date_end(label: str, year: int) -> date | None:
    parsed = parse_wiki_date_range(label, year)
    return parsed[1] if parsed else None


CHART_DATA_PAGE = "Data:Poll_list_for_2027_French_presidential_election_(First_round).tab"
CHART_FIELD_TO_CSV_HEADER = {
    "ArthaudLO": "Arthaud",
    "PoutouNPAA": "Poutou",
    "MlenchonLFI": "Mélenchon",
    "RousselPCF": "Roussel",
    "RuffinD": "Ruffin",
    "TondelierLE": "Tondelier",
    "FaurePS": "Faure",
    "HollandePS": "Hollande",
    "GlucksmannPP": "Glucksmann",
    "AttalRE": "Attal",
    "DarmaninDVC": "Darmanin",
    "LecornuRE": "Lecornu",
    "PhilippeHOR": "Philippe",
    "VillepinLFH": "Villepin",
    "RetailleauLR": "Retailleau",
    "LisnardNE": "Lisnard",
    "WauquiezLR": "Wauquiez",
    "DupontAignanDLF": "Dupont-Aignan",
    "BardellaRN": "Bardella",
    "LePenRN": "Le Pen",
    "KnafoREC": "Knafo",
    "ZemmourREC": "Zemmour",
    "BertrandNF": "Bertrand",
    "VilliersDSV": "Villiers",
    "BayrouMoDem": "Bayrou",
    "LeMaireRE": "Le Maire",
    "BouamranePS": "Bouamrane",
    "RoyalPS": "Royal",
    "BonnalSE": "Bonnal",
    "LassalleRES": "Lassalle",
    "RousseauLE": "Rousseau",
    "BarnierLR": "Barnier",
    "GuedjPS": "Guedj",
    "MaurelGRS": "Maurel",
    "PolonyDIV": "Polony",
    "LagardeDVD": "Lagarde",
    "RinerDIV": "Riner",
    "AsselineauUPR": "Asselineau",
}


def fetch_chart_dataset() -> tuple[list[str], list]:
    """Récupère les lignes dans l'ordre exact utilisé par le SVG de Wikimedia Commons."""
    params = urlencode({
        "action": "query",
        "prop": "revisions",
        "titles": CHART_DATA_PAGE,
        "rvslots": "main",
        "rvprop": "content",
        "format": "json",
        "formatversion": 2,
    })
    request = Request(
        f"https://commons.wikimedia.org/w/api.php?{params}",
        headers={
            "User-Agent": "Sondages2027-ChartOrder/1.0 (GitHub Actions)",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=60) as response:
        payload = json.loads(response.read().decode("utf-8"))

    pages = payload.get("query", {}).get("pages", [])
    if not pages or not pages[0].get("revisions"):
        raise RuntimeError("Impossible de récupérer le tableau de données du graphique Wikipédia.")
    revision = pages[0]["revisions"][0]
    content = revision.get("slots", {}).get("main", {}).get("content") or revision.get("*")
    if not content:
        raise RuntimeError("Le contenu JSON du tableau de données Wikipédia est vide.")
    dataset = json.loads(content)
    fields = [field["name"] for field in dataset["schema"]["fields"]]
    data_rows = dataset["data"]
    if not fields or not data_rows:
        raise RuntimeError("Le tableau de données du graphique Wikipédia est vide ou invalide.")
    return fields, data_rows


def chart_row_signature(row: dict[str, str], headers: list[str], chart_fields: list[str]) -> tuple:
    """Construit une signature date + scores, limitée aux candidats du graphique."""
    header_set = set(headers)
    scores = []
    for field in chart_fields:
        csv_header = CHART_FIELD_TO_CSV_HEADER.get(field)
        if not csv_header or csv_header not in header_set:
            continue
        raw = str(row.get(csv_header, "") or "").strip().replace(",", ".")
        if not raw:
            scores.append("")
            continue
        try:
            scores.append(format(Decimal(raw).normalize(), "f"))
        except InvalidOperation:
            scores.append(raw)
    end_date = parse_csv_date_end(row["Date"], int(row["Année"]))
    return (end_date.isoformat() if end_date else "", tuple(scores))


def reorder_rows_like_chart(
    rows: list[dict[str, str]],
    headers: list[str],
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """Réordonne les sondages selon les lignes du tableau réellement utilisé par le SVG."""
    fields, chart_rows = fetch_chart_dataset()
    mapped_fields = [
        (field, CHART_FIELD_TO_CSV_HEADER[field])
        for field in fields
        if field in CHART_FIELD_TO_CSV_HEADER
        and CHART_FIELD_TO_CSV_HEADER[field] in headers
    ]

    csv_by_date: dict[str, list[tuple[int, tuple[str, ...]]]] = {}
    row_dates: list[str] = []
    for index, row in enumerate(rows):
        date_key, scores = chart_row_signature(row, headers, fields)
        row_dates.append(date_key)
        csv_by_date.setdefault(date_key, []).append((index, scores))

    chart_dates: set[str] = set()
    ordered_indices: list[int] = []
    used_indices: set[int] = set()
    matched_exact = 0
    matched_fuzzy = 0
    unmatched_chart = 0
    blank_chart_dates = 0
    chart_date_order: list[str] = []

    for values in chart_rows:
        record = values if isinstance(values, dict) else dict(zip(fields, values))
        chart_date = str(record.get("polldate", "") or "").strip()
        if not chart_date:
            blank_chart_dates += 1
            continue

        chart_dates.add(chart_date)
        chart_date_order.append(chart_date)
        expected_scores = []
        for field, _csv_header in mapped_fields:
            value = record.get(field)
            if value is None or value == "":
                expected_scores.append("")
            else:
                try:
                    expected_scores.append(format(Decimal(str(value)).normalize(), "f"))
                except InvalidOperation:
                    expected_scores.append(str(value))

        candidates = [
            (index, scores)
            for index, scores in csv_by_date.get(chart_date, [])
            if index not in used_indices
        ]
        if not candidates:
            unmatched_chart += 1
            continue

        ranked = []
        for index, actual_scores in candidates:
            differences = 0
            for expected, actual in zip(expected_scores, actual_scores):
                if expected == actual:
                    continue
                # Le CSV transforme les valeurs censurées (<x) en 0,
                # alors que la table du graphique reprend la borne x.
                if actual == "0" and expected in {"0.5", "1", "1.5"}:
                    continue
                differences += 1
            ranked.append((differences, index))

        best_distance, best_index = min(ranked, key=lambda item: (item[0], item[1]))
        # Les différences restantes viennent de quelques corrections manuelles
        # dans la table Commons (par ex. candidat explicitement attribué ou score).
        # On ne force pas de correspondance lorsque l'écart est trop important.
        if best_distance > 3:
            unmatched_chart += 1
            continue

        used_indices.add(best_index)
        ordered_indices.append(best_index)
        if best_distance == 0:
            matched_exact += 1
        else:
            matched_fuzzy += 1

    # Les sondages antérieurs au début du tableau du graphique ne figurent pas
    # dans le SVG : ils restent donc en tête, dans leur ordre actuel.
    first_chart_date = min(chart_dates) if chart_dates else ""
    pre_chart_indices = [
        index for index, date_key in enumerate(row_dates)
        if date_key and first_chart_date and date_key < first_chart_date
    ]

    # Les sondages du CSV absents du SVG sont conservés. Quand une date existe
    # dans le tableau du SVG, les lignes supplémentaires sont placées après le
    # dernier sondage correspondant à cette même date.
    extras_by_date: dict[str, list[int]] = {}
    tail_extras: list[int] = []
    for index, date_key in enumerate(row_dates):
        if index in used_indices or index in pre_chart_indices:
            continue
        if date_key in chart_dates:
            extras_by_date.setdefault(date_key, []).append(index)
        else:
            tail_extras.append(index)

    last_position_by_date: dict[str, int] = {}
    for position, row_index in enumerate(ordered_indices):
        last_position_by_date[row_dates[row_index]] = position

    final_indices: list[int] = list(pre_chart_indices)
    extras_inserted: set[int] = set()
    for position, row_index in enumerate(ordered_indices):
        final_indices.append(row_index)
        date_key = row_dates[row_index]
        if last_position_by_date.get(date_key) == position:
            extras = extras_by_date.get(date_key, [])
            final_indices.extend(extras)
            extras_inserted.update(extras)

    # Les sondages plus récents que la dernière date du tableau SVG, ou dont
    # aucune date n'y figure, restent à la fin, triés chronologiquement.
    remaining = [
        index for index in tail_extras
        if index not in extras_inserted
    ]
    remaining.sort(key=lambda index: (
        parse_csv_date_end(rows[index]["Date"], int(rows[index]["Année"])) or date.min,
        index,
    ))
    final_indices.extend(remaining)

    if len(final_indices) != len(rows) or len(set(final_indices)) != len(rows):
        raise RuntimeError(
            "Le réordonnancement selon le SVG n'a pas conservé exactement toutes les lignes du CSV."
        )

    stats = {
        "lignes_svg": len(chart_rows),
        "lignes_svg_date_vide": blank_chart_dates,
        "lignes_alignees_exactement": matched_exact,
        "lignes_alignees_avec_ecart": matched_fuzzy,
        "lignes_svg_sans_correspondance_csv": unmatched_chart,
        "lignes_csv_conservees_hors_svg": len(rows) - len(used_indices),
    }
    return [rows[index] for index in final_indices], stats


def validate_scores_before_write(rows: list[dict[str, str]], headers: list[str]) -> None:
    """Dernière barrière : refuse tout score candidat hors de l'intervalle 0–100."""
    for row_number, row in enumerate(rows, start=2):
        for column in headers[4:]:
            raw = str(row.get(column, "")).strip()
            if not raw:
                continue
            try:
                value = Decimal(raw.replace(",", "."))
            except InvalidOperation as exc:
                raise RuntimeError(
                    f"Score illisible avant écriture, ligne {row_number}, colonne {column!r}: {raw!r}. "
                    "Le CSV existant n'a pas été modifié."
                ) from exc
            if value < 0 or value > 100:
                raise RuntimeError(
                    f"Score interdit avant écriture, ligne {row_number}, colonne {column!r}: {raw!r}. "
                    "Un score candidat doit être compris entre 0 et 100. Le CSV existant n'a pas été modifié."
                )


def write_csv(headers: list[str], rows: list[dict[str, str]]) -> None:
    temp_path = CSV_PATH.with_suffix(CSV_PATH.suffix + ".tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=headers,
                extrasaction="ignore",
                quoting=csv.QUOTE_MINIMAL,
            )
            writer.writeheader()
            writer.writerows(rows)
        temp_path.replace(CSV_PATH)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def main() -> int:
    print("Récupération du HTML Wikipédia...")
    rendered_html, revision_id = fetch_wikipedia_html()
    print(f"Révision Wikipédia : {revision_id}")

    headers = read_csv_headers()
    candidate_mapping = load_candidate_mapping()
    rows, stats, tables = parse_all_first_tour_polls(rendered_html, headers, candidate_mapping)

    if not rows:
        raise RuntimeError("Aucune hypothèse du premier tour exploitable : CSV inchangé.")

    rows, chart_order_stats = reorder_rows_like_chart(rows, headers)
    print("\\n=== ORDRE DES LIGNES ALIGNÉ SUR LE SVG WIKIPÉDIA ===")
    for key, value in chart_order_stats.items():
        print(f"{key} : {value}")
    validate_scores_before_write(rows, headers)
    write_csv(headers, rows)
    save_candidate_mapping(candidate_mapping)

    years = sorted({int(row["Année"]) for row in rows})
    print("\n=== BILAN DE L'IMPORT WIKIPÉDIA ===")
    print(f"Révision Wikipédia utilisée : {revision_id}")
    print(f"Tableaux du premier tour reconnus : {len(tables)}")
    print(f"Hypothèses du premier tour écrites : {len(rows)}")
    print(f"Hypothèses Harris génériques exclues : {stats['hypotheses_exclues_regle_projet']}")
    print(f"Période : {rows[0]['Date']} → {rows[-1]['Date']} (ancien → récent)")
    print(f"Années présentes : {', '.join(map(str, years))}")
    print(f"Scores censurés convertis en 0 : {stats['scores_censures_convertis_en_zero']}")
    print(f"Sondages ignorés avant le 25 octobre 2022 : {stats['sondages_avant_periode_ignores']}")
    print(f"Doublons strictement identiques ignorés : {stats['doublons_strictement_identiques_ignores']}")
    print(f"Colonnes candidates dans le CSV : {len(headers) - 4}")
    for key, value in sorted(stats.items()):
        if value and key not in {
            "scores_censures_convertis_en_zero",
            "sondages_avant_periode_ignores",
            "doublons_strictement_identiques_ignores",
            "hypotheses_exclues_regle_projet",
        }:
            print(f"{key} : {value}")
    print(f"\nCSV actualisé : {CSV_PATH}")
    print(f"Référentiel candidats actualisé : {CANDIDATE_MAP_PATH}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - affichage lisible dans GitHub Actions
        print(f"ERREUR : {exc}", file=sys.stderr)
        raise

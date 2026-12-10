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
    "eric ciotti": "Ciotti",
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

def extract_first_tour_section(wikitext: str) -> str:
    """Isole strictement la section du premier tour, sans le second tour."""
    headings = list(re.finditer(r"^==\s*(.*?)\s*==\s*$", wikitext, flags=re.M))
    first_start = None
    for match in headings:
        if normalize(match.group(1)) == "sondages concernant le premier tour":
            first_start = match.end()
            break
    if first_start is None:
        raise RuntimeError("La section Wikipédia du premier tour est introuvable.")

    next_heading = re.search(r"^==\s*(?!\=).*?\s*==\s*$", wikitext[first_start:], flags=re.M)
    end = first_start + next_heading.start() if next_heading else len(wikitext)
    section = wikitext[first_start:end]
    if "{|" not in section:
        raise RuntimeError("Aucun tableau n'a été trouvé dans la section du premier tour.")
    return section


def iter_year_tables(first_tour_text: str):
    """Énumère les tableaux des années 2023–2026 puis ceux de la section Autres.

    Les tableaux de « Autres » portent normalement leur année dans la cellule
    de date ; on ne leur attribue donc pas une année par défaut.
    """
    headings = list(re.finditer(r"^===[ \t]+(.+?)[ \t]+===[ \t]*$", first_tour_text, flags=re.M))
    if not headings:
        raise RuntimeError("Aucune sous-section annuelle n'a été trouvée sur Wikipédia.")

    table_pattern = re.compile(r"^\{\|[\s\S]*?^\|\}\s*$", flags=re.M)
    for index, heading in enumerate(headings):
        title = heading.group(1).strip()
        next_start = headings[index + 1].start() if index + 1 < len(headings) else len(first_tour_text)
        segment = first_tour_text[heading.end():next_start]

        year_match = re.fullmatch(r"Année\s+(20\d{2})", title, flags=re.I)
        is_other = normalize(title) == "autres"
        if year_match:
            year = int(year_match.group(1))
            if year < 2023 or year > 2026:
                continue
        elif is_other:
            year = None
        else:
            continue

        for table_match in table_pattern.finditer(segment):
            yield year, table_match.group(0)


def split_wiki_cell(line: str) -> tuple[str, str]:
    """Sépare attributs et contenu au premier | hors liens et modèles wiki."""
    value = line[1:] if line.startswith(("|", "!")) else line
    depth = 0
    index = 0
    while index < len(value):
        pair = value[index:index + 2]
        if pair in ("{{", "[["):
            depth += 1
            index += 2
            continue
        if pair in ("}}", "]]" ):
            depth = max(0, depth - 1)
            index += 2
            continue
        if value[index] == "|" and depth == 0:
            return value[:index].strip(), value[index + 1:].strip()
        index += 1
    return "", value.strip()


def colspan_of(attributes: str) -> int:
    match = re.search(r"\bcolspan\s*=\s*[\"']?(\d+)", attributes, flags=re.I)
    return int(match.group(1)) if match else 1


def rowspan_of(attributes: str) -> int:
    match = re.search(r"\browspan\s*=\s*[\"']?(\d+)", attributes, flags=re.I)
    return int(match.group(1)) if match else 1


def remove_wiki_images(value: str) -> str:
    return re.sub(r"\[\[(?:Fichier|File|Image)\s*:[^\]]*\]\]", "", value, flags=re.I)


def wiki_links(value: str) -> list[tuple[str, str]]:
    """Retourne les liens wiki (cible, libellé), en ignorant les fichiers."""
    found = []
    for match in re.finditer(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value):
        target = match.group(1).strip()
        label = (match.group(2) or target).strip()
        if normalize(target.split(":", 1)[0]) in {"fichier", "file", "image"}:
            continue
        found.append((target, label))
    return found


def clean_wiki_text(value: str) -> str:
    value = re.sub(r"<ref\b[^>]*>.*?</ref\s*>|<ref\b[^>]*/\s*>", "", value, flags=re.I | re.S)
    value = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", value)
    value = re.sub(r"\[\[([^\]]+)\]\]", r"\1", value)
    value = re.sub(r"\{\{\s*(?:abrd|blanc)\s*\|([^{}]+)\}\}", r"\1", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("'''", "").replace("''", "")
    value = value.replace("\u00a0", " ").replace("\u202f", " ")
    return " ".join(value.split()).strip(" |\t\n")


def header_cell_name(line: str) -> str:
    _, content = split_wiki_cell("|" + line[1:])
    content = remove_wiki_images(content)
    # Conserver tout le libellé visible : certains en-têtes sont génériques,
    # par exemple « Candidat PS / DVG », et le premier lien n'est que le sigle.
    return clean_wiki_text(content)


def extract_candidate_headers(table_text: str) -> list[str]:
    """Lit la dernière ligne d'en-tête et les colonnes avec rowspan (ex. Vote blanc)."""
    lines = table_text.splitlines()
    blocks: list[list[str]] = []
    current: list[str] = []

    for line in lines:
        if line.startswith("!"):
            current.append(line)
            continue
        if current:
            blocks.append(current)
            current = []
        if "couleurs|" in line.lower():
            break
    if current:
        blocks.append(current)

    if not blocks:
        return []

    fixed = {"sondeur", "date", "dates", "echantillon", "echantillons"}
    candidate_headers: list[str] = []
    for line in blocks[-1]:
        attributes, _ = split_wiki_cell("|" + line[1:])
        name = header_cell_name(line)
        if normalize(name) in fixed or not name:
            continue
        candidate_headers.extend([name] * colspan_of(attributes))

    # Certaines tables (notamment « vote blanc ») ont une colonne en rowspan
    # dans la première ligne d'en-tête, absente de la dernière ligne.
    for block in blocks[:-1]:
        for line in block:
            attributes, _ = split_wiki_cell("|" + line[1:])
            if rowspan_of(attributes) < 2:
                continue
            name = header_cell_name(line)
            if normalize(name) in fixed or not name:
                continue
            if normalize(name) not in {normalize(x) for x in candidate_headers}:
                candidate_headers.extend([name] * colspan_of(attributes))

    return candidate_headers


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


def institute_from_cell(attributes: str, content: str) -> str:
    match = re.search(r"\{\{\s*Sondeur\s*\|\s*([^|}]+)", attributes, flags=re.I)
    if match:
        return clean_wiki_text(match.group(1))
    match = re.search(r"\[https?://\S+\s+([^\]]+)\]", content, flags=re.I)
    if match:
        return clean_wiki_text(match.group(1))
    return clean_wiki_text(content) or "Institut inconnu"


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


def parse_cell_values(content: str) -> list[tuple[str, str | None]]:
    """Extrait les mesures d'une cellule, y compris les valeurs séparées par <hr>."""
    results: list[tuple[str, str | None]] = []
    fragments = re.split(r"<hr\s*/?>", content, flags=re.I)
    for fragment in fragments:
        score_part = re.split(r"<br\s*/?>", fragment, maxsplit=1, flags=re.I)[0]
        score_part = re.sub(r"^\s*\|\s*", "", score_part)
        candidate = None
        remainder = re.split(r"<br\s*/?>", fragment, maxsplit=1, flags=re.I)
        if len(remainder) > 1:
            links = wiki_links(remainder[1])
            if links:
                candidate = links[0][0]
            else:
                plain = clean_wiki_text(remainder[1])
                # Les annotations courtes non liées sont également utilisables.
                if plain and len(plain) <= 45:
                    candidate = plain
        results.append((score_part.strip(), candidate))
    return results or [("", None)]


def is_institute_cell(attributes: str, content: str) -> bool:
    """Vrai pour la cellule de l'institut (même si elle couvre plusieurs enquêtes)."""
    return bool(
        re.search(r"\{\{\s*Sondeur\s*\|", attributes, flags=re.I)
        or re.search(r"\{\{\s*Sondeur\s*\|", content, flags=re.I)
    )


def split_top_level_double_pipe(value: str) -> list[str]:
    """Sépare les cellules écrites sur une même ligne avec ||.

    Les doubles pipes à l'intérieur de modèles {{...}} ou de liens [[...]] ne
    sont pas considérés comme des séparateurs de cellules.
    """
    parts: list[str] = []
    curly_depth = 0
    link_depth = 0
    start = 0
    i = 0
    while i < len(value):
        pair = value[i:i + 2]
        if pair == "{{":
            curly_depth += 1
            i += 2
            continue
        if pair == "}}":
            curly_depth = max(0, curly_depth - 1)
            i += 2
            continue
        if pair == "[[":
            link_depth += 1
            i += 2
            continue
        if pair == "]]":
            link_depth = max(0, link_depth - 1)
            i += 2
            continue
        if pair == "||" and curly_depth == 0 and link_depth == 0:
            parts.append(value[start:i].strip())
            start = i + 2
            i += 2
            continue
        i += 1
    parts.append(value[start:].strip())
    return parts


def parse_data_row_cells(line: str) -> list[tuple[str, str]]:
    """Transforme une ligne de tableau en cellules (attributs, contenu)."""
    if not line.startswith("|") or line.startswith("|}"):
        return []
    body = line[1:]
    cells = []
    for part in split_top_level_double_pipe(body):
        if not part:
            continue
        attributes, content = split_wiki_cell("|" + part)
        cells.append((attributes, content))
    return cells


def is_date_cell(content: str, default_year: int | None) -> bool:
    """Détecte une cellule de date, sans confondre un score ou un échantillon."""
    normalized = normalize(clean_wiki_text(content))
    if not any(month in normalized.split() for month in MONTHS):
        return False
    return parse_wiki_date_range(content, default_year) is not None


def is_numeric_sample(content: str) -> bool:
    return bool(clean_sample(content))


def find_sample_cell_index(
    row_cells: list[tuple[str, str]],
    date_index: int,
) -> int | None:
    """Repère la cellule d'échantillon sans supposer qu'elle suit Date.

    Certains tableaux Wikipédia ont une cellule supplémentaire ou une
    disposition particulière entre Date et Échantillon. On identifie donc
    l'échantillon par sa valeur : un effectif de sondage est un entier
    supérieur à 100, alors qu'un score candidat ne peut pas dépasser 100.
    La cellule peut être située avant ou après la Date dans le wikitexte.
    """
    candidates: list[tuple[int, int, int]] = []
    for index, (_, content) in enumerate(row_cells):
        if index == date_index:
            continue
        raw = clean_sample(content)
        if not raw:
            continue
        value = int(raw)
        # Un échantillon doit être un effectif entier d'au moins 100 personnes.
        # La cellule immédiatement après Date est la position habituelle ; elle
        # est prioritaire lorsqu'elle contient un effectif valide.
        if 100 <= value <= 1_000_000:
            candidates.append((0 if index == date_index + 1 else 1,
                               abs(index - date_index), index))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def parse_candidate_row(
    cells: list[tuple[str, str]],
    candidate_columns: list[str],
    headers: list[str],
    candidate_mapping: dict[str, dict[str, str]],
    stats: Counter,
    context: str,
) -> dict[str, str]:
    """Convertit les cellules des candidats d'une hypothèse en scores."""
    expanded: list[tuple[str, str]] = []
    for attributes, content in cells:
        colspan = max(1, colspan_of(attributes))
        expanded.append((attributes, content))
        expanded.extend([("", "")] * (colspan - 1))

    if len(expanded) < len(candidate_columns):
        expanded.extend([("", "")] * (len(candidate_columns) - len(expanded)))
        stats["lignes_completees_colonnes_manquantes"] += 1
    elif len(expanded) > len(candidate_columns):
        expanded = expanded[:len(candidate_columns)]
        stats["lignes_tronquees_colonnes_excedentaires"] += 1

    scores: dict[str, str] = {}
    for column_name, (_, content) in zip(candidate_columns, expanded):
        for raw_score, substituted_candidate in parse_cell_values(content):
            candidate_name = substituted_candidate or column_name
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
            if numeric_score > Decimal("100"):
                raise RuntimeError(
                    "Import annulé : score supérieur à 100 détecté. "
                    f"{context}, candidat {candidate_name!r}, score {score!r}. "
                    "Le CSV existant n'a pas été modifié."
                )

            candidate_column = map_candidate(candidate_name, headers, candidate_mapping)
            if candidate_column:
                scores[candidate_column] = score
    return scores


def parse_wiki_table(
    table_text: str,
    default_year: int | None,
    stats: Counter,
    headers: list[str],
    candidate_mapping: dict[str, dict[str, str]],
) -> list[dict[str, str]]:
    """Convertit un tableau du premier tour en lignes au format large du site.

    Important : les limites d'une enquête sont données par le rowspan de la
    cellule Date, et non par celui de la cellule Sondeur. Un même institut peut
    couvrir plusieurs enquêtes successives avec une seule cellule rowspan.
    """
    lines = [line.rstrip() for line in table_text.splitlines()]
    candidate_columns = extract_candidate_headers(table_text)
    if not candidate_columns:
        return []

    header_end = next((i for i, line in enumerate(lines) if "couleurs|" in line.lower()), None)
    if header_end is None:
        return []

    # Reconstituer les lignes physiques du tableau. Une ligne peut contenir
    # plusieurs cellules séparées par || ; chaque cellule peut aussi avoir son
    # propre rowspan/colspan.
    physical_rows: list[list[tuple[str, str]]] = []
    current_row: list[tuple[str, str]] = []
    for line in lines[header_end + 1:]:
        if line.startswith("|}"):
            if current_row:
                physical_rows.append(current_row)
            break
        if line.startswith("|-"):
            if current_row:
                physical_rows.append(current_row)
                current_row = []
            continue
        if line.startswith("|") and not line.startswith("|+"):
            current_row.extend(parse_data_row_cells(line))
    else:
        if current_row:
            physical_rows.append(current_row)

    output: list[dict[str, str]] = []
    current_institute = "Institut inconnu"
    active_poll: dict | None = None

    for row_cells in physical_rows:
        if not row_cells:
            continue

        # Une cellule d'événement (annonce de candidature, retrait, etc.) prend
        # toute la largeur du tableau : elle ne constitue pas une hypothèse.
        if len(row_cells) == 1 and colspan_of(row_cells[0][0]) >= len(candidate_columns) + 2:
            active_poll = None
            continue

        # Le sondeur peut être omis sur les lignes suivantes lorsque sa cellule
        # rowspan couvre plusieurs enquêtes. On conserve alors l'institut courant.
        for attributes, content in row_cells:
            if is_institute_cell(attributes, content):
                current_institute = map_institute(institute_from_cell(attributes, content))
                break

        date_index = next(
            (index for index, (_, content) in enumerate(row_cells)
             if is_date_cell(content, default_year)),
            None,
        )

        if date_index is not None:
            # Une nouvelle cellule Date marque une nouvelle enquête même si la
            # cellule Sondeur est encore fusionnée avec le sondage précédent.
            if date_index + 1 >= len(row_cells):
                stats["groupes_incomplets"] += 1
                active_poll = None
                continue

            date_attributes, date_content = row_cells[date_index]
            parsed_dates = parse_wiki_date_range(date_content, default_year)
            if parsed_dates is None:
                stats["dates_illisibles"] += 1
                active_poll = None
                continue

            start_date, end_date = parsed_dates
            if end_date < EARLIEST_EXPECTED_DATE:
                stats["sondages_avant_periode_ignores"] += 1
                active_poll = None
                continue
            if start_date < EARLIEST_EXPECTED_DATE:
                stats["sondages_commencant_avant_periode_ignores"] += 1
                active_poll = None
                continue

            sample_index = find_sample_cell_index(row_cells, date_index)
            if sample_index is None:
                stats["echantillons_illisibles"] += 1
                raise RuntimeError(
                    "Import annulé : aucun échantillon entier supérieur ou égal à 100 "
                    f"n'a été trouvé pour {current_institute} / "
                    f"{clean_wiki_text(date_content)!r}. "
                    "Le CSV existant n'a pas été modifié."
                )
            sample_attributes, sample_content = row_cells[sample_index]
            sample = clean_sample(sample_content)
            if not sample or int(sample) < 100:
                stats["echantillons_illisibles"] += 1
                raise RuntimeError(
                    "Import annulé : échantillon invalide (minimum 100) pour "
                    f"{current_institute} / {clean_wiki_text(date_content)!r} : "
                    f"{sample_content!r}. Le CSV existant n'a pas été modifié."
                )

            active_poll = {
                "institute": current_institute,
                "start": start_date,
                "end": end_date,
                "sample": sample,
                # C'est le rowspan de Date qui donne le nombre de lignes
                # d'hypothèses pour CETTE enquête. Le rowspan de Sondeur peut
                # englober plusieurs enquêtes et ne doit jamais être utilisé.
                "remaining": max(
                    1,
                    rowspan_of(date_attributes),
                    rowspan_of(sample_attributes),
                ),
                "sample_remaining": max(0, rowspan_of(sample_attributes) - 1),
            }
            stats["sondages_lus"] += 1
            # Toutes les cellules après Date sont candidates, à l'exception
            # de la cellule d'échantillon identifiée par son effectif. Cela
            # gère aussi les tables où une cellule de score apparaît avant N.
            candidate_cells = [
                cell for index, cell in enumerate(row_cells)
                if index > date_index and index != sample_index
            ]
        elif active_poll and active_poll["remaining"] > 0:
            # Les lignes suivantes d'une même hypothèse n'ont plus Date ni
            # Échantillon lorsque ces cellules ont rowspan. On suit aussi le
            # rowspan de l'échantillon séparément : il peut théoriquement se
            # terminer avant celui de la date.
            if active_poll["sample_remaining"] > 0:
                # La cellule Échantillon est toujours fusionnée : aucune cellule
                # de ce type n'apparaît dans cette ligne.
                active_poll["sample_remaining"] -= 1
                candidate_cells = row_cells
            else:
                # Si le rowspan de l'échantillon est plus court que celui de la
                # date, Wikipédia réécrit l'échantillon au début de la ligne.
                # On le retire avant de lire les colonnes des candidats.
                if not row_cells:
                    continue
                repeated_sample_attributes, repeated_sample_content = row_cells[0]
                repeated_sample = clean_sample(repeated_sample_content)
                if repeated_sample and int(repeated_sample) >= 100:
                    # Une nouvelle cellule N n'est retirée que si elle contient
                    # bien un effectif valide. Une première valeur candidate
                    # (ex. 1, 14 ou 35) doit rester dans les scores.
                    active_poll["sample"] = repeated_sample
                    active_poll["sample_remaining"] = max(
                        0, rowspan_of(repeated_sample_attributes) - 1
                    )
                    candidate_cells = row_cells[1:]
                else:
                    active_poll["sample_remaining"] = 0
                    candidate_cells = row_cells
        else:
            continue

        # Une ligne d'annonce peut apparaître à l'intérieur d'un groupe rowspan.
        if len(candidate_cells) == 1 and colspan_of(candidate_cells[0][0]) >= len(candidate_columns) + 2:
            active_poll = None
            continue

        context = (
            f"{active_poll['institute']} / "
            f"{format_french_date_range(active_poll['start'], active_poll['end'])} / "
            f"échantillon {active_poll['sample']}"
        )
        scores = parse_candidate_row(
            candidate_cells,
            candidate_columns,
            headers,
            candidate_mapping,
            stats,
            context,
        )
        if scores:
            row = {
                "Année": str(active_poll["end"].year),
                "Date": format_french_date_range(active_poll["start"], active_poll["end"]),
                "Sondeur": active_poll["institute"],
                "Échantillon": active_poll["sample"],
            }
            row.update(scores)
            output.append(row)
        else:
            stats["hypotheses_sans_score"] += 1

        active_poll["remaining"] -= 1
        if active_poll["remaining"] <= 0:
            active_poll = None
        stats["lignes_hypotheses_lues"] += 1

    return output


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
    """Extrait le score de chaque ligne d'une cellule et son candidat éventuel.

    Dans Wikipédia, une cellule peut contenir :
        score du candidat de l'en-tête
        <br> nom du candidat alternatif + score alternatif

    Le score alternatif est placé après le nom lié. Il ne faut donc surtout
    pas associer le premier score de la cellule au nom alternatif.
    """
    if cell is None:
        return [("", None)]

    inner_html = "".join(str(child) for child in cell.contents)
    fragments = re.split(r"<hr\b[^>]*>", inner_html, flags=re.I)
    results: list[tuple[str, str | None]] = []

    score_pattern = re.compile(r"(?:<=|≤|<)\s*\d+(?:[,.]\d+)?|-?\d+(?:[,.]\d+)?")

    for fragment in fragments:
        chunks = re.split(r"<br\b[^>]*>", fragment, flags=re.I)
        for chunk in chunks:
            chunk_soup = BeautifulSoup(chunk, "lxml")
            for ignored in chunk_soup.select("sup.reference, .mw-editsection, script, style"):
                ignored.decompose()

            links = [
                link for link in chunk_soup.find_all("a")
                if link.get_text(" ", strip=True)
                and not link.find_parent("sup", class_="reference")
            ]
            candidate = None
            if links:
                candidate = " ".join(links[0].get_text(" ", strip=True).split())
                # Le nom du candidat est un libellé, pas une partie du score.
                for link in links:
                    link.decompose()

            plain = chunk_soup.get_text(" ", strip=True)
            plain = plain.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2009", " ")
            plain = " ".join(plain.split())
            match = score_pattern.search(plain)

            if match:
                results.append((match.group(0).replace(" ", ""), candidate))
            elif not candidate and plain:
                # Conserver les cellules vides, tirets et valeurs censurées
                # telles quelles afin que normalize_score applique la règle
                # habituelle (<1 => 0 ; tiret => vide).
                results.append((plain, None))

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
        if active_poll["start"] == date(2024, 4, 2):
            print(f"DEBUG AVRIL row={row_index} table={table_number}")
            for debug_column, debug_header in candidate_columns:
                debug_entry = grid.get(debug_column)
                if debug_entry is not None:
                    debug_cell = debug_entry[0]
                    print(
                        "DEBUG_CELL",
                        debug_column,
                        repr(debug_header),
                        "origin=",
                        debug_entry[1],
                        "colspan=",
                        debug_cell.get("colspan", "1"),
                        "rowspan=",
                        debug_cell.get("rowspan", "1"),
                        "text=",
                        repr(html_cell_text(debug_cell)),
                        "html=",
                        str(debug_cell),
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
    result.sort(key=lambda row: (
        parse_csv_date_end(row["Date"], int(row["Année"])) or date.min,
        row["Sondeur"],
    ))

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

    validate_scores_before_write(rows, headers)
    write_csv(headers, rows)
    save_candidate_mapping(candidate_mapping)

    years = sorted({int(row["Année"]) for row in rows})
    print("\n=== BILAN DE L'IMPORT WIKIPÉDIA ===")
    print(f"Révision Wikipédia utilisée : {revision_id}")
    print(f"Tableaux du premier tour reconnus : {len(tables)}")
    print(f"Hypothèses du premier tour écrites : {len(rows)}")
    print(f"Période : {rows[0]['Date']} → {rows[-1]['Date']}")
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

#!/usr/bin/env python3
"""Reconstitue le CSV des sondages du premier tour depuis Wikipédia.

Source unique : l'article Wikipédia consacré aux sondages de la présidentielle
française de 2027. Le script lit le wikitexte via l'API MediaWiki, ne parcourt
que la section « Sondages concernant le premier tour » et reconstruit le CSV
complet depuis 2023.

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
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "sondages_1er_tour_2027.csv"
CANDIDATE_MAP_PATH = ROOT / "scripts" / "candidate_columns.json"

WIKIPEDIA_API = "https://fr.wikipedia.org/w/api.php"
WIKIPEDIA_PAGE = "Liste_de_sondages_sur_l'élection_présidentielle_française_de_2027"
EARLIEST_EXPECTED_DATE = date(2023, 3, 30)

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


def fetch_wikitext() -> tuple[str, int]:
    """Récupère le wikitexte et l'identifiant de révision de Wikipédia."""
    params = urlencode({
        "action": "parse",
        "page": WIKIPEDIA_PAGE,
        "prop": "wikitext|revid",
        "format": "json",
    })
    request = Request(
        f"{WIKIPEDIA_API}?{params}",
        headers={
            "User-Agent": "Sondages2027-WikipediaImporter/1.0 (GitHub Actions)",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=90) as response:
        payload = json.loads(response.read().decode("utf-8"))

    parsed = payload.get("parse")
    if not isinstance(parsed, dict):
        raise RuntimeError("L'API Wikipédia n'a pas renvoyé de bloc 'parse'.")

    raw_wikitext = parsed.get("wikitext")
    if isinstance(raw_wikitext, dict):
        raw_wikitext = raw_wikitext.get("*")
    if not isinstance(raw_wikitext, str) or not raw_wikitext.strip():
        raise RuntimeError("Le wikitexte renvoyé par Wikipédia est vide ou illisible.")

    revision_id = parsed.get("revid")
    if not isinstance(revision_id, int):
        raise RuntimeError("L'API Wikipédia n'a pas fourni d'identifiant de révision valide.")
    return raw_wikitext, revision_id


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
    raw = str(value or "")
    raw = re.sub(r"\{\{\s*formatnum\s*[:|]\s*([^{}|]+).*?\}\}", r"\1", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = raw.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    raw = re.sub(r"[^0-9]", "", raw)
    return raw


def institute_from_cell(attributes: str, content: str) -> str:
    match = re.search(r"\{\{\s*Sondeur\s*\|\s*([^|}]+)", attributes, flags=re.I)
    if match:
        return clean_wiki_text(match.group(1))
    match = re.search(r"\[https?://\S+\s+([^\]]+)\]", content, flags=re.I)
    if match:
        return clean_wiki_text(match.group(1))
    return clean_wiki_text(content) or "Institut inconnu"


def map_institute(value: str) -> str:
    name = clean_wiki_text(value)
    key = normalize(name)
    if "harris" in key:
        return "Harris"
    if "cluster 17" in key or key == "cluster17":
        return "Cluster17"
    if "ipsos" in key:
        return "Ipsos"
    if "opinionway" in key:
        return "OpinionWay"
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


def is_poll_start(line: str) -> bool:
    if not line.startswith("|"):
        return False
    attributes, content = split_wiki_cell(line)
    return bool(
        re.search(r"\{\{\s*Sondeur\s*\|", attributes, flags=re.I)
        or re.search(r"\{\{\s*Sondeur\s*\|", content, flags=re.I)
    )


def parse_wiki_table(
    table_text: str,
    default_year: int | None,
    stats: Counter,
    headers: list[str],
    candidate_mapping: dict[str, dict[str, str]],
) -> list[dict[str, str]]:
    """Convertit un tableau du premier tour en lignes au format large du site."""
    lines = [line.rstrip() for line in table_text.splitlines()]
    candidate_columns = extract_candidate_headers(table_text)
    if not candidate_columns:
        return []

    header_end = next((i for i, line in enumerate(lines) if "couleurs|" in line.lower()), None)
    if header_end is None:
        return []

    # La colonne « Vote blanc » doit rester dans la liste pour conserver
    # l'alignement des cellules ; elle sera ignorée au moment d'importer les scores.
    if not candidate_columns:
        return []

    output: list[dict[str, str]] = []
    i = header_end + 1
    while i < len(lines):
        line = lines[i]
        if line.startswith("|}"):
            break
        if not is_poll_start(line):
            i += 1
            continue

        attributes, content = split_wiki_cell(line)
        hypothesis_count = max(1, rowspan_of(attributes))
        institute = map_institute(institute_from_cell(attributes, content))

        if i + 2 >= len(lines):
            stats["groupes_incomplets"] += 1
            break
        _, date_content = split_wiki_cell(lines[i + 1])
        _, sample_content = split_wiki_cell(lines[i + 2])
        parsed_dates = parse_wiki_date_range(date_content, default_year)
        sample = clean_sample(sample_content)
        i += 3

        if parsed_dates is None:
            stats["dates_illisibles"] += 1
            # Ne pas associer les lignes suivantes au mauvais sondage.
            while i < len(lines) and not is_poll_start(lines[i]) and not lines[i].startswith("|}"):
                i += 1
            continue

        start, end = parsed_dates
        hypotheses: list[list[list[tuple[str, str | None]]]] = []
        current_cells: list[list[tuple[str, str | None]]] = []

        while i < len(lines) and len(hypotheses) < hypothesis_count:
            current_line = lines[i]
            if current_line.startswith("|}"):
                break
            if current_line.startswith("|-"):
                if current_cells:
                    hypotheses.append(current_cells)
                    current_cells = []
                    if len(hypotheses) >= hypothesis_count:
                        i += 1
                        break
                i += 1
                if i < len(lines) and is_poll_start(lines[i]):
                    break
                continue
            if not current_line.startswith("|"):
                i += 1
                continue

            cell_attributes, cell_content = split_wiki_cell(current_line)
            colspan = colspan_of(cell_attributes)
            # Les lignes d'annonce (candidature, retrait, etc.) traversent
            # normalement toutes les colonnes du tableau : elles ne sont pas
            # des hypothèses de sondage.
            if colspan >= len(candidate_columns):
                i += 1
                continue

            current_cells.append(parse_cell_values(cell_content))
            for _ in range(colspan - 1):
                current_cells.append([("", None)])
            i += 1

        if current_cells and len(hypotheses) < hypothesis_count:
            hypotheses.append(current_cells)

        if end < EARLIEST_EXPECTED_DATE:
            stats["sondages_avant_periode_ignores"] += 1
            continue
        if start < EARLIEST_EXPECTED_DATE:
            stats["sondages_commencant_avant_periode_ignores"] += 1
            continue

        for hypothesis in hypotheses:
            if len(hypothesis) < len(candidate_columns):
                hypothesis.extend([[('', None)]] * (len(candidate_columns) - len(hypothesis)))
                stats["lignes_completees_colonnes_manquantes"] += 1
            elif len(hypothesis) > len(candidate_columns):
                hypothesis = hypothesis[:len(candidate_columns)]
                stats["lignes_tronquees_colonnes_excedentaires"] += 1

            scores: dict[str, str] = {}
            for column_name, measures in zip(candidate_columns, hypothesis):
                for raw_score, substituted_candidate in measures:
                    candidate_name = substituted_candidate or column_name
                    if "vote blanc" in normalize(candidate_name):
                        continue
                    score, was_censored = normalize_score(raw_score)
                    if was_censored:
                        stats["scores_censures_convertis_en_zero"] += 1
                    if not score:
                        continue
                    candidate_column = map_candidate(candidate_name, headers, candidate_mapping)
                    if candidate_column:
                        scores[candidate_column] = score

            if not scores:
                stats["hypotheses_sans_score"] += 1
                continue

            row = {
                "Année": str(end.year),
                "Date": format_french_date_range(start, end),
                "Sondeur": institute,
                "Échantillon": sample,
            }
            row.update(scores)
            output.append(row)

        stats["sondages_lus"] += 1
        i = max(i, header_end + 1)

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


def parse_all_first_tour_polls(wikitext: str, headers: list[str], mapping: dict[str, dict[str, str]]):
    section = extract_first_tour_section(wikitext)
    raw_tables = list(iter_year_tables(section))
    if not raw_tables:
        raise RuntimeError("Aucun tableau annuel du premier tour n'a été trouvé.")

    stats: Counter = Counter()
    records: list[dict[str, str]] = []
    for year, table in raw_tables:
        parsed = parse_wiki_table(table, year, stats, headers, mapping)
        for row in parsed:
            for candidate in list(row.keys())[4:]:
                if candidate not in headers:
                    headers.append(candidate)
            records.append(row)

    # Compléter toutes les lignes avec toutes les colonnes candidates présentes.
    for row in records:
        for column in headers:
            row.setdefault(column, "")

    # Une même hypothèse peut être répétée dans une table spéciale. On supprime
    # uniquement les doublons strictement identiques, jamais les configurations
    # différentes d'un même sondage.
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

    # Contrôles bloquants : éviter d'écraser le CSV par une extraction partielle.
    starts = []
    years = set()
    for row in result:
        dates = parse_wiki_date_range(row["Date"], int(row["Année"]))
        if dates:
            starts.append(dates[0])
            years.add(dates[1].year)

    if len(result) < 100:
        raise RuntimeError(
            f"Extraction anormalement petite : {len(result)} hypothèses trouvées (minimum de sécurité : 100)."
        )
    if not starts or min(starts) != EARLIEST_EXPECTED_DATE:
        earliest = min(starts).isoformat() if starts else "aucune date"
        raise RuntimeError(
            f"La première date attendue est le 30 mars 2023, mais l'extraction commence le {earliest}. "
            "Le CSV n'a pas été modifié."
        )
    missing_years = {2023, 2024, 2025, 2026} - years
    if missing_years:
        raise RuntimeError(
            "Il manque des années dans l'extraction Wikipédia : "
            + ", ".join(map(str, sorted(missing_years)))
        )

    return result, stats, raw_tables


def parse_csv_date_end(label: str, year: int) -> date | None:
    parsed = parse_wiki_date_range(label, year)
    return parsed[1] if parsed else None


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
    print("Récupération du wikitexte Wikipédia...")
    wikitext, revision_id = fetch_wikitext()
    print(f"Révision Wikipédia : {revision_id}")

    headers = read_csv_headers()
    candidate_mapping = load_candidate_mapping()
    rows, stats, tables = parse_all_first_tour_polls(wikitext, headers, candidate_mapping)

    if not rows:
        raise RuntimeError("Aucune hypothèse du premier tour exploitable : CSV inchangé.")

    write_csv(headers, rows)
    save_candidate_mapping(candidate_mapping)

    years = sorted({int(row["Année"]) for row in rows})
    print("\n=== BILAN DE L'IMPORT WIKIPÉDIA ===")
    print(f"Révision Wikipédia utilisée : {revision_id}")
    print(f"Tableaux du premier tour examinés : {len(tables)}")
    print(f"Hypothèses du premier tour écrites : {len(rows)}")
    print(f"Période : {rows[0]['Date']} → {rows[-1]['Date']}")
    print(f"Années présentes : {', '.join(map(str, years))}")
    print(f"Scores censurés convertis en 0 : {stats['scores_censures_convertis_en_zero']}")
    print(f"Sondages ignorés avant le 30 mars 2023 : {stats['sondages_avant_periode_ignores']}")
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

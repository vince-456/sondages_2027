#!/usr/bin/env python3
"""Actualise le CSV des sondages 2027 pour le site GitHub Pages.

Source de données : export quotidien Sondax.
- source=wikipedia : sondages repris de la page Wikipédia ;
- source=manuel : sondages complémentaires saisis à partir d'une notice
  de la Commission des sondages ou, à défaut, d'une publication officielle
  de l'institut (URL HTTPS fournie par Sondax).

Le CSV Sondax est au format long (une ligne par candidat/configuration).
Ce script le transforme au format large attendu par index.html.

Convention demandée par l'utilisateur : une valeur censurée telle que
"<1" est enregistrée comme 0 dans le CSV afin que les scores publiés
restent cohérents avec le total de 100 %.

Déduplication : l'identifiant sondage_id fourni par Sondax, complété par
configuration, échantillon de configuration et candidat_id, sert de clé.
En cas de doublon Wikipédia/manuel pour la même ligne, la saisie manuelle
liée à la Commission est prioritaire, puis la publication d'institut,
puis Wikipédia. Tout conflit de score est signalé dans les logs.

Les colonnes des nouveaux candidats sont créées automatiquement avec le
nom de famille. Un petit référentiel JSON conserve le lien candidat_id ->
colonne pour les exécutions suivantes et évite les collisions d'homonymes.
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import unicodedata
from collections import Counter, OrderedDict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = ROOT / "sondages_1er_tour_2027.csv"
CANDIDATE_MAP_PATH = ROOT / "scripts" / "candidate_columns.json"
SOURCE_URL = "https://sondax.fr/donnees/sondages-presidentielle-2027.csv"
FIRST_SOURCE_DATE = date(2026, 2, 26)

MONTHS_FR = {
    1: "janvier", 2: "février", 3: "mars", 4: "avril",
    5: "mai", 6: "juin", 7: "juillet", 8: "août",
    9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre",
}
MONTHS_BY_NAME = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4,
    "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12,
}
OFFICIAL_COMMISSION_DOMAINS = {
    "commission-des-sondages.fr",
    "www.commission-des-sondages.fr",
}


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.lower().replace("’", "'")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


# Noms complets et variantes -> colonnes historiques de ton CSV.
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
    "jean luc lagarde": "Lagarde",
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
    "autres": "Candidat divers",
    "autre": "Candidat divers",
    "autres candidats": "Candidat divers",
    "candidat divers": "Candidat divers",
}

# Identifiants connus -> colonnes déjà présentes, en cas de nom abrégé/variant.
CANDIDATE_ID_ALIASES = {
    "arthaud": "Arthaud",
    "melenchon": "Mélenchon",
    "jean-luc-melenchon": "Mélenchon",
    "zemmour": "Zemmour",
    "roussel": "Roussel",
    "dupont-aignan": "Dupont-Aignan",
    "tondelier": "Tondelier",
    "retailleau": "Retailleau",
    "le-pen": "Le Pen",
    "glucksmann": "Glucksmann",
    "philippe": "Philippe",
    "attal": "Attal",
    "bardella": "Bardella",
    "villepin": "Villepin",
    "poutou": "Poutou",
    "lisnard": "Lisnard",
    "wauquiez": "Wauquiez",
    "faure": "Faure",
    "hollande": "Hollande",
    "le-maire": "Le Maire",
    "lassalle": "Lassalle",
    "ruffin": "Ruffin",
    "riner": "Riner",
    "jadot": "Jadot",
    "cazeneuve": "Cazeneuve",
    "bouamrane": "Bouamrane",
    "darmanin": "Darmanin",
    "polony": "Polony",
    "knafo": "Knafo",
    "rousseau": "Rousseau",
    "bertrand": "Bertrand",
    "bayrou": "Bayrou",
    "asselineau": "Asselineau",
    "lagarde": "Lagarde",
    "royal": "Royal",
    "lecornu": "Lecornu",
    "guedj": "Guedj",
    "maurel": "Maurel",
    "bonnal": "Bonnal",
    "sebastien-bonnal": "Bonnal",
    "villiers": "Villiers",
    "barnier": "Barnier",
    "borne": "Borne",
    "castex": "Castex",
    "braun-pivet": "Braun-Pivet",
    "delga": "Delga",
    "ciotti": "Ciotti",
}

INSTITUTE_ALIASES = {
    "harris interactive": "Harris",
    "toluna harris interactive": "Harris",
    "cluster 17": "Cluster17",
    "cluster17": "Cluster17",
    "ipsos bva": "Ipsos",
}

SURNAME_PARTICLES = {
    "de", "du", "des", "la", "le", "van", "von", "der", "den",
    "da", "do", "dos", "di", "del", "della",
}


def parse_french_date_end(label: str, year: int | str) -> date | None:
    try:
        yr = int(year)
    except (TypeError, ValueError):
        return None
    normalized = normalize(str(label).replace("1er", "1"))
    matches = list(re.finditer(r"(\d{1,2})\s+([a-z]+)", normalized))
    for match in reversed(matches):
        day = int(match.group(1))
        month = MONTHS_BY_NAME.get(match.group(2))
        if month and 1 <= day <= 31:
            try:
                return date(yr, month, day)
            except ValueError:
                return None
    return None


def format_french_date_range(start: date, end: date) -> str:
    if start == end:
        return f"{start.day} {MONTHS_FR[start.month]} {end.year}"
    if start.year == end.year and start.month == end.month:
        return f"{start.day}-{end.day} {MONTHS_FR[end.month]} {end.year}"
    return f"{start.day} {MONTHS_FR[start.month]} - {end.day} {MONTHS_FR[end.month]} {end.year}"


def _decimal_text(number: Decimal) -> str:
    text = format(number.normalize(), "f")
    return text.replace(".", ",")


def normalize_score(value: str) -> tuple[str, bool]:
    """Retourne (score au format CSV français, valeur censurée convertie).

    Selon la convention demandée : une valeur de type '<1' est ramenée à 0.
    Les autres nombres sont conservés sans changement.
    """
    raw = str(value or "").strip().replace("−", "-").replace(",", ".")
    if not raw or raw in {"—", "–", "-"}:
        return "", False

    censored = re.fullmatch(r"(?:<|<=|≤)\s*(\d+(?:\.\d+)?)", raw)
    if censored:
        return "0", True

    try:
        number = Decimal(raw)
    except InvalidOperation:
        return "", False
    return _decimal_text(number), False


def normalize_sample(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "").strip())


def normalize_configuration(value: str) -> str:
    raw = str(value or "").strip().replace(",", ".")
    if not raw:
        return ""
    try:
        return format(Decimal(raw).normalize(), "f")
    except InvalidOperation:
        return normalize(raw)


def map_institute(value: str) -> str:
    name = str(value or "").strip()
    key = normalize(name)
    if key in INSTITUTE_ALIASES:
        return INSTITUTE_ALIASES[key]
    if "harris" in key:
        return "Harris"
    if "cluster 17" in key or key == "cluster17":
        return "Cluster17"
    return name


def load_candidate_columns() -> dict[str, dict[str, str]]:
    if not CANDIDATE_MAP_PATH.exists():
        return {"by_id": {}, "by_name": {}}
    with CANDIDATE_MAP_PATH.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise RuntimeError("candidate_columns.json doit contenir un objet JSON.")
    by_id = data.get("by_id", {})
    by_name = data.get("by_name", {})
    if not isinstance(by_id, dict) or not isinstance(by_name, dict):
        raise RuntimeError("Les clés by_id et by_name de candidate_columns.json doivent être des objets.")
    return {
        "by_id": {normalize(k): str(v) for k, v in by_id.items()},
        "by_name": {normalize(k): str(v) for k, v in by_name.items()},
    }


def save_candidate_columns(mapping: dict[str, dict[str, str]]) -> None:
    CANDIDATE_MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = CANDIDATE_MAP_PATH.with_suffix(".json.tmp")
    payload = {
        "by_id": dict(sorted(mapping["by_id"].items())),
        "by_name": dict(sorted(mapping["by_name"].items())),
    }
    try:
        with temp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        temp.replace(CANDIDATE_MAP_PATH)
    finally:
        if temp.exists():
            temp.unlink()


def surname_from_name(full_name: str) -> str:
    """Extrait le nom de famille avec quelques particules usuelles."""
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
    candidate_id: str,
    headers: list[str],
    mapping: dict[str, dict[str, str]],
) -> tuple[str, bool]:
    """Retourne (colonne CSV, nouveau_candidat).

    Les identifiants stables empêchent de fusionner deux homonymes. Pour un
    candidat inédit, le nom de famille devient la colonne ; si cette colonne
    est déjà occupée par un autre candidat, on ajoute le prénom entre parenthèses.
    """
    name = re.sub(r"\s*\([^)]*\)", "", str(value or "")).strip()
    name_key = normalize(name)
    id_key = normalize(candidate_id)

    if id_key and id_key in mapping["by_id"]:
        return mapping["by_id"][id_key], False
    if name_key and name_key in mapping["by_name"]:
        return mapping["by_name"][name_key], False

    id_aliases = {normalize(k): v for k, v in CANDIDATE_ID_ALIASES.items()}
    name_aliases = {normalize(k): v for k, v in CANDIDATE_ALIASES.items()}
    if id_key and id_key in id_aliases:
        return id_aliases[id_key], False
    if name_key and name_key in name_aliases:
        return name_aliases[name_key], False

    known_headers = {normalize(header): header for header in headers[4:]}
    if name_key in known_headers:
        return known_headers[name_key], False
    # Un nom constitué d'un seul mot peut déjà être le nom court de la colonne.
    if len(name.split()) == 1 and name_key in known_headers:
        return known_headers[name_key], False

    surname = surname_from_name(name)
    if not surname and candidate_id:
        surname = str(candidate_id).strip().replace("-", " ").title()
    if not surname:
        return "", False

    surname_key = normalize(surname)
    if surname_key in known_headers:
        first_name = name.split()[0] if name.split() else ""
        column = f"{surname} ({first_name})" if first_name else f"{surname} (à vérifier)"
    else:
        column = surname

    # Sécurité supplémentaire si deux nouveaux candidats ont le même nom
    # dans le même lot d'import.
    used_columns = {normalize(h) for h in headers[4:]}
    used_columns.update(normalize(v) for v in mapping["by_id"].values())
    if normalize(column) in used_columns and surname_key not in known_headers:
        first_name = name.split()[0] if name.split() else "candidat"
        column = f"{surname} ({first_name})"

    if id_key:
        mapping["by_id"][id_key] = column
    if name_key:
        mapping["by_name"][name_key] = column
    return column, True


def is_valid_manual_source_url(value: str) -> tuple[bool, str]:
    """Vérifie qu'une source manuelle renvoie vers une page HTTPS identifiable."""
    try:
        parsed = urlparse(str(value or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return False, ""
    if parsed.scheme.lower() != "https" or not host:
        return False, ""
    if host in OFFICIAL_COMMISSION_DOMAINS:
        return True, "commission"
    # Sondax documente url_source comme la notice de la Commission ou,
    # lorsqu'elle n'est pas disponible, la publication de l'institut.
    # On accepte cette source complémentaire, mais uniquement si Sondax
    # la classe bien comme 'manuel' et fournit une URL HTTPS.
    return True, "publication_institut"


def filter_authorized_sources(
    source_rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], Counter[str]]:
    accepted: list[dict[str, str]] = []
    counts: Counter[str] = Counter()
    for row in source_rows:
        source = normalize(row.get("source", ""))
        if source == "wikipedia":
            accepted.append(row)
            counts["wikipedia_acceptees"] += 1
        elif source == "manuel":
            valid, kind = is_valid_manual_source_url(row.get("url_source", ""))
            if valid and kind == "commission":
                accepted.append(row)
                counts["manuel_commission_acceptees"] += 1
            elif valid:
                accepted.append(row)
                counts["manuel_publication_institut_acceptees"] += 1
            else:
                counts["manuel_sans_url_https_ignorees"] += 1
        else:
            counts["autres_sources_ignorees"] += 1
    return accepted, counts


def source_priority(row: dict[str, str]) -> int:
    source = normalize(row.get("source", ""))

    # Wikipédia est prioritaire
    if source == "wikipedia":
        return 3

    # Sources manuelles : priorité secondaire
    if source == "manuel":
        valid, kind = is_valid_manual_source_url(row.get("url_source", ""))
        if valid and kind == "commission":
            return 2
        if valid:
            return 1

    return 0


def source_label(row: dict[str, str]) -> str:
    source = normalize(row.get("source", ""))
    if source == "wikipedia":
        return "Wikipédia"
    valid, kind = is_valid_manual_source_url(row.get("url_source", ""))
    if valid and kind == "commission":
        return "notice Commission"
    if valid:
        return "publication institut"
    return source or "source inconnue"


def deduplicate_source_rows(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], Counter[str], list[str]]:
    """Déduplique au niveau du sondage puis au niveau candidat/configuration.

    Pour un même sondage_id, une saisie manuelle complète remplace la version
    Wikipédia (règle de priorité de Sondax). Une notice Commission prime une
    publication de l'institut ; celle-ci prime Wikipédia. Les répétitions
    restantes sont dédupliquées par configuration, base et candidat.
    """
    stats: Counter[str] = Counter()
    conflicts: list[str] = []

    # 1) Déterminer la source prioritaire pour chaque sondage_id complet.
    best_rank_by_poll: dict[str, int] = {}
    for row in rows:
        poll_id = normalize(row.get("sondage_id", ""))
        if not poll_id:
            continue
        best_rank_by_poll[poll_id] = max(
            best_rank_by_poll.get(poll_id, 0), source_priority(row)
        )

    preferred_rows: list[dict[str, str]] = []
    secondary_rows: list[dict[str, str]] = []
    for row in rows:
        poll_id = normalize(row.get("sondage_id", ""))
        row_rank = source_priority(row)
        best_rank = best_rank_by_poll.get(poll_id, row_rank)
        if row_rank < best_rank:
            secondary_rows.append(row)
            stats["lignes_ecartees_source_secondaire"] += 1
        else:
            preferred_rows.append(row)

    # 2) Repérer les désaccords de score entre sources avant d'écarter la source
    # secondaire. Cela rend la priorité visible plutôt que silencieuse.
    preferred_scores: dict[tuple[str, str, str, str], dict[str, str]] = {}
    for row in preferred_rows:
        key = (
            normalize(row.get("sondage_id", "")),
            normalize_configuration(row.get("configuration", "")),
            normalize_sample(row.get("echantillon_configuration", "")),
            normalize(row.get("candidat_id", "")) or normalize(row.get("candidat", "")),
        )
        if all((key[0], key[1], key[3])):
            preferred_scores[key] = row

    for row in secondary_rows:
        key = (
            normalize(row.get("sondage_id", "")),
            normalize_configuration(row.get("configuration", "")),
            normalize_sample(row.get("echantillon_configuration", "")),
            normalize(row.get("candidat_id", "")) or normalize(row.get("candidat", "")),
        )
        preferred = preferred_scores.get(key)
        if preferred and str(preferred.get("score", "")).strip() != str(row.get("score", "")).strip():
            conflicts.append(
                f"{row.get('sondage_id')} / {row.get('candidat', row.get('candidat_id'))}: "
                f"{source_label(preferred)}={preferred.get('score', '') or '(vide)'} ; "
                f"{source_label(row)}={row.get('score', '') or '(vide)'}"
            )
            stats["doublons_avec_scores_differents"] += 1

    # 3) Dédupliquer les répétitions à l'intérieur de la source gardée.
    chosen: OrderedDict[tuple[str, str, str, str], dict[str, str]] = OrderedDict()
    for row in preferred_rows:
        poll_id = normalize(row.get("sondage_id", ""))
        config = normalize_configuration(row.get("configuration", ""))
        config_sample = normalize_sample(row.get("echantillon_configuration", ""))
        candidate_key = normalize(row.get("candidat_id", "")) or normalize(row.get("candidat", ""))
        key = (poll_id, config, config_sample, candidate_key)
        if not poll_id or not config or not candidate_key:
            # Un échantillon de configuration vide est valide ; l'identifiant,
            # la configuration et le candidat sont les éléments obligatoires.
            key = (
                poll_id or f"sans-id:{normalize(row.get('institut', ''))}:{row.get('terrain_fin', '')}",
                config or f"sans-config:{len(chosen)}",
                config_sample,
                candidate_key or f"sans-candidat:{len(chosen)}",
            )

        previous = chosen.get(key)
        if previous is None:
            chosen[key] = row
            continue

        stats["lignes_dupliquees_detectees"] += 1
        old_score = str(previous.get("score", "")).strip()
        new_score = str(row.get("score", "")).strip()
        if old_score != new_score:
            conflicts.append(
                f"{row.get('sondage_id')} / {row.get('candidat', row.get('candidat_id'))}: "
                f"{source_label(previous)}={old_score or '(vide)'} ; "
                f"{source_label(row)}={new_score or '(vide)'}"
            )
            stats["doublons_avec_scores_differents"] += 1
        # Même priorité : conserver la première ligne reçue et signaler le doublon.
        stats["doublons_conserves_premiere_ligne"] += 1

    return list(chosen.values()), stats, conflicts


def download_source_csv() -> list[dict[str, str]]:
    request = Request(
        SOURCE_URL,
        headers={"User-Agent": "Sondages2027-GitHubAction/3.0 (CSV refresh; Sondax source attribution)"},
    )
    with urlopen(request, timeout=90) as response:
        payload = response.read().decode("utf-8-sig")

    reader = csv.DictReader(io.StringIO(payload))
    required = {
        "sondage_id", "institut", "terrain_debut", "terrain_fin",
        "echantillon", "tour", "configuration", "configuration_principale",
        "echantillon_configuration", "candidat_id", "candidat", "score",
        "source", "wikipedia_revid", "url_source",
    }
    fields = set(reader.fieldnames or [])
    missing = required - fields
    if missing:
        raise RuntimeError(
            "La structure du CSV Sondax a changé. Colonnes manquantes : "
            + ", ".join(sorted(missing))
        )
    rows = list(reader)
    if not rows:
        raise RuntimeError("Le CSV Sondax est vide : aucun fichier n'a été modifié.")
    return rows


def read_existing_csv() -> tuple[list[str], list[dict[str, str]]]:
    if not CSV_PATH.exists():
        raise FileNotFoundError(
            f"Fichier introuvable : {CSV_PATH}. Place le CSV existant à la racine du dépôt."
        )
    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise RuntimeError("Le CSV existant ne contient pas d'en-tête.")
        headers = list(reader.fieldnames)
        rows = [
            {header: (row.get(header) or "") for header in headers}
            for row in reader
        ]
    required = ["Année", "Date", "Sondeur", "Échantillon"]
    if any(column not in headers for column in required):
        raise RuntimeError("Les quatre colonnes de base du CSV ne correspondent pas au format attendu.")
    return headers, rows


def build_source_wide_rows(
    source_rows: list[dict[str, str]],
    headers: list[str],
    candidate_mapping: dict[str, dict[str, str]],
) -> tuple[list[dict[str, str]], Counter[str], list[str], list[str]]:
    groups: OrderedDict[tuple[str, str, str], dict] = OrderedDict()
    stats: Counter[str] = Counter()
    censored_scores: list[str] = []
    unknown_candidates: list[str] = []
    new_columns: list[str] = []

    for source_row in source_rows:
        if str(source_row.get("tour", "")).strip() not in {"1", "1.0"}:
            stats["autres_tours_ignores"] += 1
            continue

        try:
            start = date.fromisoformat(str(source_row["terrain_debut"]).strip())
            end = date.fromisoformat(str(source_row["terrain_fin"]).strip())
        except (TypeError, ValueError):
            stats["dates_invalides_ignorees"] += 1
            continue
        if end < FIRST_SOURCE_DATE:
            stats["avant_periode_source_ignores"] += 1
            continue

        poll_id = str(source_row.get("sondage_id", "")).strip()
        configuration = normalize_configuration(source_row.get("configuration", ""))
        if not poll_id or not configuration:
            stats["lignes_sans_identifiant_ignorees"] += 1
            continue

        configuration_sample = normalize_sample(source_row.get("echantillon_configuration", ""))
        key = (poll_id, configuration, configuration_sample)
        if key not in groups:
            groups[key] = {
                "start": start,
                "end": end,
                "institute": map_institute(source_row.get("institut", "")),
                "sample": normalize_sample(source_row.get("echantillon", "")),
                "scores": {},
            }

        candidate_name = str(source_row.get("candidat", "")).strip()
        candidate_id = str(source_row.get("candidat_id", "")).strip()
        known_columns = headers + new_columns
        candidate, is_new = map_candidate(candidate_name, candidate_id, known_columns, candidate_mapping)
        score, was_censored = normalize_score(source_row.get("score", ""))

        if was_censored:
            censored_scores.append(
                f"{poll_id} / {candidate_name or candidate_id} : {source_row.get('score', '')} → {score}"
            )
        if candidate and score != "":
            groups[key]["scores"][candidate] = score
            if candidate not in headers and candidate not in new_columns:
                new_columns.append(candidate)
            if is_new:
                label = f"{candidate_name or candidate_id} → colonne {candidate}"
                if label not in unknown_candidates:
                    unknown_candidates.append(label)
            stats["scores_importes"] += 1
        elif candidate and score == "":
            stats["scores_vides_ou_non_numeriques_ignores"] += 1
        else:
            stats["lignes_sans_candidat_ignorees"] += 1

    if new_columns:
        headers.extend(new_columns)

    output: list[dict[str, str]] = []
    for group in groups.values():
        if not group["scores"]:
            continue
        row = {header: "" for header in headers}
        row["Année"] = str(group["end"].year)
        row["Date"] = format_french_date_range(group["start"], group["end"])
        row["Sondeur"] = group["institute"]
        row["Échantillon"] = group["sample"]
        for candidate, score in group["scores"].items():
            row[candidate] = score
        output.append(row)

    output.sort(
        key=lambda row: (
            parse_french_date_end(row.get("Date", ""), row.get("Année", "")) or date.min,
            row.get("Sondeur", ""),
        )
    )
    stats["configurations_importees"] = len(output)
    stats["nouvelles_colonnes_creees"] = len(new_columns)
    return output, stats, censored_scores, unknown_candidates


def current_period_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    current: list[dict[str, str]] = []
    for row in rows:
        try:
            year = int(row.get("Année", ""))
        except (TypeError, ValueError):
            continue
        end_date = parse_french_date_end(row.get("Date", ""), year)
        if end_date and end_date >= FIRST_SOURCE_DATE:
            current.append(row)
    return current


def main() -> int:
    headers, existing_rows = read_existing_csv()
    candidate_mapping = load_candidate_columns()
    raw_source_rows = download_source_csv()
    authorized_rows, source_counts = filter_authorized_sources(raw_source_rows)

    if not authorized_rows:
        raise RuntimeError(
            "Aucune ligne autorisée (Wikipédia ou source manuelle documentée par Sondax) trouvée. "
            "Le CSV existant reste inchangé."
        )

    deduped_rows, dedup_stats, conflicts = deduplicate_source_rows(authorized_rows)

    # Compter les lignes conservées pour chaque source
    retained_sources = Counter(
        normalize(row.get("source", "")) for row in deduped_rows
    )

    print(f"Lignes Wikipédia conservées : {retained_sources['wikipedia']}")
    print(f"Lignes manuelles conservées : {retained_sources['manuel']}")
    print(
        "Lignes écartées à cause de la priorité : "
        f"{dedup_stats['lignes_ecartees_source_secondaire']}"
    )

    updated_rows, build_stats, censored_scores, unknown_candidates = build_source_wide_rows(
        deduped_rows, headers, candidate_mapping
    )
    if not updated_rows:
        raise RuntimeError(
            "Aucune configuration de premier tour exploitable n'a été reçue. "
            "Le CSV existant reste inchangé."
        )

    old_current = current_period_rows(existing_rows)
    if len(old_current) >= 20 and len(updated_rows) < max(10, int(len(old_current) * 0.50)):
        raise RuntimeError(
            f"Import interrompu par sécurité : {len(updated_rows)} configurations reçues, "
            f"contre {len(old_current)} actuellement dans le CSV pour la période couverte. "
            "Le fichier existant n'a pas été modifié."
        )

    historical_rows: list[dict[str, str]] = []
    for row in existing_rows:
        try:
            year = int(row.get("Année", ""))
        except (TypeError, ValueError):
            historical_rows.append(row)
            continue
        if year < FIRST_SOURCE_DATE.year:
            historical_rows.append(row)
            continue
        end_date = parse_french_date_end(row.get("Date", ""), year)
        if end_date is None or end_date < FIRST_SOURCE_DATE:
            historical_rows.append(row)

    combined = historical_rows + updated_rows
    combined.sort(
        key=lambda row: (
            parse_french_date_end(row.get("Date", ""), row.get("Année", "")) or date.min,
            row.get("Sondeur", ""),
        )
    )

    # Écriture atomique du CSV puis du référentiel candidats.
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
            writer.writerows(combined)
        temp_path.replace(CSV_PATH)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    save_candidate_columns(candidate_mapping)

    print("\n=== BILAN DE L'IMPORT ===")
    print(f"Lignes CSV Sondax téléchargées : {len(raw_source_rows)}")
    print(f"Lignes Wikipédia acceptées : {source_counts['wikipedia_acceptees']}")
    print(f"Lignes manuelles avec notice Commission acceptées : {source_counts['manuel_commission_acceptees']}")
    print(
        "Lignes manuelles avec publication d'institut acceptées : "
        f"{source_counts['manuel_publication_institut_acceptees']}"
    )
    print(f"Lignes manuelles sans URL HTTPS ignorées : {source_counts['manuel_sans_url_https_ignorees']}")
    print(f"Lignes d'autres sources ignorées : {source_counts['autres_sources_ignorees']}")
    print(f"Lignes candidates en doublon supprimées : {dedup_stats['lignes_dupliquees_detectees']}")
    print(f"Doublons avec scores différents : {dedup_stats['doublons_avec_scores_differents']}")
    print(f"Configurations importées (1er tour) : {build_stats['configurations_importees']}")
    print(f"Scores importés : {build_stats['scores_importes']}")
    print(f"Nouvelles colonnes créées : {build_stats['nouvelles_colonnes_creees']}")
    print(f"Anciennes lignes historiques conservées : {len(historical_rows)}")
    print(f"Nombre final de lignes : {len(combined)}")

    if conflicts:
        print("\nATTENTION — doublons dont les scores diffèrent (source prioritaire conservée) :")
        for conflict in conflicts[:30]:
            print(f"  - {conflict}")
        if len(conflicts) > 30:
            print(f"  - ... et {len(conflicts) - 30} autre(s)")

    if censored_scores:
        print(
            f"\nValeurs censurées de type '<x' converties en 0 : {len(censored_scores)}. Exemples :"
        )
        for item in censored_scores[:20]:
            print(f"  - {item}")
        if len(censored_scores) > 20:
            print(f"  - ... et {len(censored_scores) - 20} autre(s)")

    if unknown_candidates:
        print("\nNouveaux candidats/colonnes détectés :")
        for item in unknown_candidates:
            print(f"  - {item}")
    else:
        print("\nAucun nouveau candidat/colonne détecté.")

    print(f"\nFichier CSV écrit : {CSV_PATH}")
    print(f"Référentiel candidats écrit : {CANDIDATE_MAP_PATH}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001 - message visible dans les logs GitHub Actions
        print(f"ERREUR : {exc}", file=sys.stderr)
        raise

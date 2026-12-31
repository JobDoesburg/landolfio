"""The numbers of the assets: finding them, and choosing the next one."""

import re
from itertools import pairwise

from inventory.models.asset import Asset

MAX_WORDS_IN_ASSET_NAME = 4
MAX_RECENT_NUMBERS = 40
MAX_GAP_IN_SERIES = 100
NUMBER = re.compile(r"(.*?)(\d+)(\D*)")
REGISTRATION_PREFIX = "R"
REGISTRATION = re.compile(r"R(\d+)(-\S+)?", re.IGNORECASE)
OLD_REGISTRATION = re.compile(r"\bregistratie[\s-]*(?=\d)", re.IGNORECASE)
WITHOUT_SERIES = re.compile(r"R\d|PLACEHOLDER", re.IGNORECASE)


def shorten_registration(text: str) -> str:
    """Registrations used to be called REGISTRATIE127, which is R127 now."""
    return OLD_REGISTRATION.sub(REGISTRATION_PREFIX, text)


def normalize_asset_name(name: str) -> str:
    name = shorten_registration(name).replace("/", "x")
    return re.sub(r"[\W_]+", "", name).lower()


def format_asset_name(name: str) -> str:
    """The way in which we write a number, whatever somebody typed."""
    return shorten_registration(" ".join(name.split())).upper()


def get_asset_numbers(assets=None) -> dict[str, list]:
    """The assets by number, where R92 is enough to find the registration R92-VJ09."""
    assets = Asset.objects if assets is None else assets
    numbers = {}
    for pk, name in assets.order_by("name").values_list("pk", "name"):
        numbers.setdefault(normalize_asset_name(name), []).append(pk)
        registration = REGISTRATION.fullmatch(name)
        if registration and registration[2]:
            short_name = f"{REGISTRATION_PREFIX}{registration[1]}"
            numbers.setdefault(normalize_asset_name(short_name), []).append(pk)
    return numbers


def find_assets_by_number(text: str, numbers=None) -> tuple[list[Asset], list[str]]:
    """
    Find the assets whose numbers somebody typed, whatever the case and the spaces.

    Returns the assets in the order in which they were typed, and the words that look
    like a number but do not belong to an asset. Text without numbers is ignored.
    """
    if not text or not re.search(r"\w", text):
        return [], []

    numbers = get_asset_numbers() if numbers is None else numbers
    found, unknown = match_numbers(text, numbers)
    assets = Asset.objects.select_related("category", "size").in_bulk(set(found))
    return [assets[pk] for pk in dict.fromkeys(found)], list(dict.fromkeys(unknown))


def find_asset_by_number(number: str):
    """The asset with this number, or the only one that can be meant with it."""
    name = format_asset_name(number)
    asset = Asset.objects.filter(name__iexact=name).first()
    if asset or not normalize_asset_name(name):
        return asset
    matches = get_asset_numbers().get(normalize_asset_name(name), [])
    return Asset.objects.get(pk=matches[0]) if len(matches) == 1 else None


def match_numbers(text: str, numbers) -> tuple[list, list[str]]:
    """The keys of the assets in a text, and the words that only look like a number."""
    found, unknown = [], []
    for part in re.split(r"[,;:\r\n]+", shorten_registration(text)):
        whole = part.strip()
        if REGISTRATION.fullmatch(whole) and normalize_asset_name(whole) in numbers:
            found += numbers[normalize_asset_name(whole)]
            continue
        words = re.findall(r"[^\W_][\w/]*", part)
        while words:
            size = _count_words_of_number(words, numbers)
            if size:
                found += numbers[normalize_asset_name("".join(words[:size]))]
            elif re.search(r"\d", words[0]) and not re.fullmatch(r"\d/\d", words[0]):
                unknown.append(words[0])
            del words[: size or 1]
    return found, unknown


def _count_words_of_number(words, numbers):
    """How many of the first words are together the number of an asset, such as V 12."""
    for size in range(min(len(words), MAX_WORDS_IN_ASSET_NAME), 0, -1):
        number = words[:size]
        if size > 1 and (
            all(normalize_asset_name(word) in numbers for word in number)
            or any(a[-1].isdigit() and b[0].isdigit() for a, b in pairwise(number))
        ):
            continue
        if normalize_asset_name("".join(number)) in numbers:
            return size
    return 0


def split_number(name: str):
    """The text before the number, the digits and the text after it, or None."""
    match = NUMBER.fullmatch(name.strip().upper())
    return match.groups() if match else None


def get_next_numbers(start: str, count: int, taken=None) -> list[str]:
    """The numbers from this one onwards that are not in use yet, such as V101, V102."""
    parts = split_number(start)
    if not parts:
        return []
    prefix, digits, suffix = parts
    taken = get_asset_numbers() if taken is None else taken
    numbers, number = [], int(digits)
    while len(numbers) < count:
        name = f"{prefix}{number:0{len(digits)}d}{suffix}"
        if normalize_asset_name(name) not in taken:
            numbers.append(name)
        number += 1
    return numbers


def suggest_numbers(category, size=None, collection=None, taken=None, limit=3):
    """
    The numbers that probably come next for a kind of asset, the most likely one first.

    There are several series, such as V437 and P92 for bows, which differ by size and by
    collection. Every series continues after the number that was given out last.
    Without a size or a collection, the series of all of them count.
    """
    assets = Asset.objects.filter(category=category)
    if size:
        assets = assets.filter(size=size)
    if collection:
        assets = assets.filter(collection=collection)
    names = assets.order_by("-created_at").values_list("name", flat=True)
    series = []
    for name in names[:MAX_RECENT_NUMBERS]:
        parts = split_number(name)
        if not parts or WITHOUT_SERIES.match(name):
            continue
        prefix, digits, suffix = parts
        for item in series:
            if (
                item["affixes"] == (prefix, suffix)
                and abs(item["number"] - int(digits)) <= MAX_GAP_IN_SERIES
            ):
                item["count"] += 1
                break
        else:
            series.append(
                {
                    "affixes": (prefix, suffix),
                    "number": int(digits),
                    "last": name,
                    "count": 1,
                }
            )
    series.sort(key=lambda item: -item["count"])
    usual = [item for item in series if item["count"] > 1] or series[:1]
    taken = get_asset_numbers() if taken is None else taken
    suggestions = {}
    for item in usual:
        for number in get_next_numbers(item["last"], 1, taken):
            suggestions.setdefault(number, {"number": number, "last": item["last"]})
    return list(suggestions.values())[:limit]


def get_next_registration_number():
    """The number for an instrument of somebody else that has no number of its own."""
    names = Asset.objects.filter(name__istartswith=REGISTRATION_PREFIX)
    numbers = [
        int(match[1])
        for name in names.values_list("name", flat=True)
        if (match := REGISTRATION.fullmatch(name))
    ]
    return get_next_numbers(f"{REGISTRATION_PREFIX}{max(numbers, default=0) + 1}", 1)[0]

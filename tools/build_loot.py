"""Build data/loot.js (Crucible loot per board space) from the FFXIV Console Games Wiki.

Usage:  python tools/build_loot.py

The board pages list each move's spaces as "Left / Middle / Right path" sections, which
line up with our board nodes for that move sorted left to right. Item details (type,
effect text, Maximum HP %) come from the wiki's Beast Gear, Crucible Items and Beast Feed
tables; icons are saved to assets/icons/loot/.
"""
import html
import json
import os
import re
import subprocess
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "tools", ".cache", "wiki")
ICONS = os.path.join(ROOT, "assets", "icons", "loot")
UA = {"User-Agent": "bst-fansite-assets/1.0"}
WIKI = "https://ffxiv.consolegameswiki.com"

BOARDS = {1: "First Board of the Unbroken", 2: "Second Board of the Unbroken", 3: "Third Board of the Unbroken",
          4: "First Master's Board", 5: "Second Master's Board"}
ITEM_PAGES = {"gear": "Beast Gear", "item": "Crucible Items", "feed": "Beast Feed"}
ICON_KIND = {"enemy": "enemy", "elite enemy": "elite", "boss": "boss", "shop": "shop",
             "treasure": "treasure", "campsite": "camp", "unknown": "enemy"}
WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def fetch(url, name):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, name)
    if not os.path.exists(path):
        data = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        open(path, "wb").write(data)
    return open(path, encoding="utf-8").read()


def page(title, raw=False):
    slug = urllib.parse.quote(title.replace(" ", "_"))
    if raw:
        return fetch(f"{WIKI}/mediawiki/index.php?title={slug}&action=raw", slug + ".wiki")
    return fetch(f"{WIKI}/wiki/{slug}", slug + ".html")


def strip(s):
    s = re.sub(r"<br\s*/?>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")
    return "\n".join(line.strip() for line in s.split("\n") if line.strip())


def items():
    """Item title -> {name, type, desc, hp, icon} from the wiki's item tables."""
    out = {}
    for kind, title in ITEM_PAGES.items():
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page(title), re.S):
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            if len(cells) < 2:
                continue
            link = re.search(r'<a href="/wiki/[^"]+" title="([^"]+)">', cells[0])
            img = re.search(r'<img[^>]+src="([^"]+)"', cells[0])
            if not link:
                continue
            key = html.unescape(link.group(1))
            desc = strip(cells[1])
            hp = sum(int(m) for m in re.findall(r"Maximum HP ([+-]\d+)%", desc))
            out[key] = {"name": re.sub(r"\s*\(.*\)$", "", key), "type": kind, "desc": desc, "hp": hp,
                        "src": img.group(1) if img else None}
    return out


def parse_path(text):
    """Loot sources for one space: [{kind, groups: [{label, pick, items}]}]."""
    sources, cur = [], None
    for line in text.split("\n"):
        icon = re.search(r"File:Crucible ([a-z ]+?) icon", line)
        if icon:
            kind = ICON_KIND[icon.group(1)]
            if icon.group(1) == "unknown" and "Random Elite" in line:
                kind = "elite"
            cur = {"kind": kind, "groups": []}
            sources.append(cur)
            continue
        head = re.search(r"'''(([A-Za-z ]+?)(?: of the following)?)'''\s*:?", line)
        if head and cur is not None:
            label = head.group(1)
            words = head.group(2).lower().split(" to ")
            pick = WORDS.get(words[-1], None) if label != "Guaranteed" else None
            cur["groups"].append({"label": label, "pick": pick, "items": []})
        for item in re.findall(r"\{\{i\|([^}|]+)", line):
            if cur and cur["groups"]:
                cur["groups"][-1]["items"].append(item.strip())
    for s in sources:
        s["groups"] = [g for g in s["groups"] if g["items"]]
    return [s for s in sources if s["groups"] or s["kind"] == "treasure"]


def parse_board(text):
    """Move number -> list of paths (left to right), each a list of loot sources."""
    body = text.split("==Moves==", 1)[1]
    body = re.split(r"\n==[^=]", body, maxsplit=1)[0]
    moves = {}
    for m in re.finditer(r"===Move (\d+)===\n(.*?)(?=\n===Move |\Z)", body, re.S):
        paths = re.split(r"\n====[^=]+ path====\n", "\n" + m.group(2))
        paths = paths[1:] if len(paths) > 1 else paths  # text before the first path header is prose
        moves[int(m.group(1))] = [parse_path(p) for p in paths]
    return moves


def main():
    crucible = json.loads(re.search(r"=\s*(\{.*\});?\s*$",
                                    open(os.path.join(ROOT, "data", "crucible.js"), encoding="utf-8").read(), re.S).group(1))
    info = items()
    loot, used, missing = {}, set(), set()
    for b in crucible["boards"]:
        moves = parse_board(page(BOARDS[b["id"]], raw=True))
        by_move = {}
        for n in b["nodes"]:
            by_move.setdefault(n["move"], []).append(n)
        board = {}
        for move, nodes in by_move.items():
            if move == 0:
                continue
            nodes.sort(key=lambda n: n["x"])
            paths = moves.get(move, [])
            if len(paths) != len(nodes):
                print(f"board {b['id']} move {move}: {len(nodes)} spaces but wiki has {len(paths)} paths")
                continue
            for n, sources in zip(nodes, paths):
                kinds = {s["kind"] for s in sources}
                want = {o["type"] for o in n.get("options", [])} or {n["type"]}
                if sources and not kinds & want:
                    print(f"board {b['id']} move {move}: space is {sorted(want)}, wiki has {sorted(kinds)}")
                for s in sources:
                    for g in s["groups"]:
                        g["items"] = [i if i in info or f"{i} (Beast Gear)" not in info else f"{i} (Beast Gear)"
                                      for i in g["items"]]
                        used.update(g["items"])
                        missing.update(i for i in g["items"] if i not in info)
                board[n["id"]] = sources
        loot[b["id"]] = board

    os.makedirs(ICONS, exist_ok=True)
    out_items = {}
    for key in sorted(used):
        it = info.get(key) or {"name": re.sub(r"\s*\(.*\)$", "", key), "type": "other", "desc": "", "hp": 0, "src": None}
        icon = None
        if it["src"]:
            icon = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-") + ".png"
            dest = os.path.join(ICONS, icon)
            if not os.path.exists(dest):
                data = urllib.request.urlopen(urllib.request.Request(WIKI + it["src"], headers=UA), timeout=60).read()
                open(dest, "wb").write(data)
        out_items[key] = {k: v for k, v in {"name": it["name"], "type": it["type"], "desc": it["desc"],
                                            "hp": it["hp"], "icon": icon}.items() if v}
    if missing:
        print("not in the item tables:", ", ".join(sorted(missing)))

    js = "// Generated by tools/build_loot.py from the FFXIV Console Games Wiki. Do not edit by hand.\n"
    js += "window.LOOT = " + json.dumps({"items": out_items, "boards": loot}, ensure_ascii=False, separators=(",", ":")) + ";\n"
    open(os.path.join(ROOT, "data", "loot.js"), "w", encoding="utf-8", newline="\n").write(js)
    print(f"wrote data/loot.js: {len(out_items)} items, {sum(len(v) for v in loot.values())} spaces")


if __name__ == "__main__":
    main()

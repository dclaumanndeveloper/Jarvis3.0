"""A read-only map of how the user's own memory items relate, computed on demand.

Two items are linked when they share distinctive words (rare in the rest of the memory), and every
link says which words it comes from. This is word overlap, not understanding: it can link items that
have nothing to do with each other and miss items that do. It reads only the entries the memory
index already holds (notes, tasks, conversation excerpts and the notebook, minus what the user
excluded), calls no model, uses no network, stores nothing and changes nothing.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import defaultdict
from itertools import combinations

MAX_NODES = 100
MAX_EDGES = 300
MAX_NEIGHBORS = 4
MAX_TERMS = 3
MIN_TOKEN = 4
MAX_TOKEN = 24
COMMON_SHARE = 0.4  # a word in more than this share of the items says little
PAIR_BUDGET = 200_000
TITLE_WEIGHT = 1.5


def fold(text):
    """Lower-case text without accents."""
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", str(text).casefold())
        if not unicodedata.combining(c)
    )


STOPWORDS = frozenset(
    fold(word)
    for word in (
        """
    para como mais muito sobre entre depois antes ainda também quando porque então
    onde qual quais esta este estes estas isso isto essa esse esses essas aquele
    aquela seus suas dele dela deles delas você voce vocês tem têm tinha foram será
    serão pode podem deve devem fazer feito fazendo vamos sido ser estar está estão
    estou uma uns umas dos das nos nas pelo pela pelos pelas com sem por que nao não
    sim with this that from have will your about there their what when which would
    could should been were they them than then also into over just like more some
    such only other these those after before tarefa nota notas tarefas conversa
    resposta pergunta
    """.split()
    )
)
WORD = re.compile(r"[^\W_]+")


def tokens(text, forms=None):
    """Distinctive words of a text, without accents: no stop words or numbers, bounded length.

    ``forms`` (optional dict) remembers the first spelling seen of each word, with accents."""
    found = set()
    if not isinstance(text, str):
        return found
    for original in WORD.findall(text.casefold()):
        word = fold(original)
        if MIN_TOKEN <= len(word) <= MAX_TOKEN and not word.isdigit() and word not in STOPWORDS:
            found.add(word)
            if forms is not None:
                forms.setdefault(word, original)
    return found


def build_graph(entries):
    """Nodes, explained links and groups for up to ``MAX_NODES`` memory entries.

    Entries are objects with id, source, title and excerpt. The same entries give the same graph."""
    items = list(entries)[:MAX_NODES]
    count = len(items)
    forms = {}
    title_terms = [tokens(item.title, forms) for item in items]
    terms = [title_terms[i] | tokens(item.excerpt, forms) for i, item in enumerate(items)]
    postings = defaultdict(list)
    for index, found in enumerate(terms):
        for word in found:
            postings[word].append(index)
    if count >= 10:
        limit = max(2, math.floor(count * COMMON_SHARE))
    else:
        limit = (
            count - 1 if count >= 3 else count
        )  # a word in every item links nothing in particular
    usable = {word: ids for word, ids in postings.items() if 2 <= len(ids) <= limit}
    weight = {word: math.log(1 + count / len(ids)) for word, ids in usable.items()}
    shared = defaultdict(list)
    budget = PAIR_BUDGET
    for word in sorted(usable):
        for a, b in combinations(usable[word], 2):
            budget -= 1
            if budget < 0:
                break
            shared[(a, b)].append(word)
        if budget < 0:
            break
    scored = []
    for (a, b), words in shared.items():
        if len(words) < 2 and not (len(usable[words[0]]) == 2 and len(words[0]) >= 5):
            continue  # one shared word links two items only when that word is rare enough
        score = sum(
            weight[w] * (TITLE_WEIGHT if w in title_terms[a] or w in title_terms[b] else 1.0)
            for w in words
        )
        scored.append((score, a, b, sorted(words, key=lambda w: (-weight[w], w))))
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))
    degree, edges = defaultdict(int), []
    for score, a, b, words in scored:
        if len(edges) >= MAX_EDGES:
            break
        if degree[a] >= MAX_NEIGHBORS or degree[b] >= MAX_NEIGHBORS:
            continue
        degree[a] += 1
        degree[b] += 1
        edges.append(
            {
                "a": items[a].id,
                "b": items[b].id,
                "score": round(score, 2),
                "terms": [forms[w] for w in words[:MAX_TERMS]],
            }
        )
    parent = list(range(count))

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    position = {item.id: index for index, item in enumerate(items)}
    for edge in edges:
        parent[find(position[edge["a"]])] = find(position[edge["b"]])
    order, groups = {}, []
    for index in range(count):
        root = find(index)
        if root not in order:
            order[root] = len(groups)
            groups.append(0)
        groups[order[root]] += 1
    nodes = [
        {
            "id": item.id,
            "source": item.source,
            "title": "".join(c for c in str(item.title) if c.isprintable())[:120] or "(sem título)",
            "degree": degree[index],
            "group": order[find(index)],
        }
        for index, item in enumerate(items)
    ]
    linked = sum(1 for node in nodes if node["degree"])
    return {
        "nodes": nodes,
        "edges": edges,
        "groups": groups,
        "stats": {
            "nodes": count,
            "edges": len(edges),
            "linked": linked,
            "isolated": count - linked,
        },
        "limits": {"nodes": MAX_NODES, "edges": MAX_EDGES, "neighbors": MAX_NEIGHBORS},
        "note": (
            "Ligações por palavras em comum, não por significado: o mapa pode ligar itens sem "
            "relação e deixar de ligar itens relacionados. Cada ligação mostra as palavras que a "
            "originaram. Nada é gravado, enviado a um modelo ou alterado."
        ),
    }

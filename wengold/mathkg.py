"""A mathematical knowledge graph from papers, LaTeX and PDFs.

The question this answers is **"what does this body of mathematics actually say,
and what does it rest on"** — not "is it true". Those are different questions, and
conflating them is how a tool ends up claiming a proof it never checked.

What is extracted:

  * **statements** — theorem, lemma, definition, proposition, corollary, remark
  * **proofs** — a proof environment, recorded as *present*, never as *valid*
  * **equations** — numbered and display equations
  * **labels and references** — ``\\label``/``\\ref`` become edges, and a reference
    to a label that does not exist is reported as unresolved rather than dropped
  * **citations** — ``\\cite`` keys become paper nodes
  * **variables** — identifiers appearing in math mode, with the statements that
    use them

Three things are deliberately never claimed:

  1. **A proof environment is not a proof.** `theorem` followed by `proof` means a
     proof *was written down*. Whether it is correct is a different tool's job.
  2. **A reference that resolves is not a result that holds.** The graph records
     that §2 cites Lemma 3, not that Lemma 3 is true.
  3. **A PDF with no text layer is not an empty paper.** Scanned pages are counted
     and reported; silently extracting nothing from them would look like a paper
     with no content.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["MathGraph", "MathNode", "MathEdge", "STATEMENT_KINDS",
           "extract_text", "extract_equations", "extract_theorems",
           "extract_definitions", "link_mathematical_relationships",
           "build_graph"]

# The environments that state something. `proof` is handled separately because a
# proof is evidence a proof exists, not a statement to be graphed as a claim.
STATEMENT_KINDS = {
    "theorem": "theorem",
    "thm": "theorem",
    "lemma": "lemma",
    "lem": "lemma",
    "definition": "definition",
    "defn": "definition",
    "proposition": "proposition",
    "prop": "proposition",
    "corollary": "corollary",
    "cor": "corollary",
    "conjecture": "conjecture",
    "remark": "remark",
    "example": "example",
}

_ENV = re.compile(
    r"\\begin\{(?P<env>" + "|".join(STATEMENT_KINDS) + r"|proof)\}"
    r"(?P<body>.*?)"
    r"\\end\{(?P=env)\}",
    re.DOTALL)

_LABEL = re.compile(r"\\label\{([^}]+)\}")
_REF = re.compile(r"\\(?:ref|eqref|autoref|cref|Cref)\{([^}]+)\}")
_CITE = re.compile(r"\\cite[a-z]*\{([^}]+)\}")
_NEWTHEOREM = re.compile(r"\\newtheorem\{([^}]+)\}(?:\[[^\]]*\])?\{([^}]+)\}")
_DISPLAY_EQ = re.compile(r"\\begin\{(equation|align|gather|eqnarray)\*?\}"
                         r"(.*?)\\end\{\1\*?\}", re.DOTALL)
_INLINE_MATH = re.compile(r"\$([^$]{1,400})\$")
_TEX_CMD = re.compile(r"\\[a-zA-Z]+")
# an identifier: a letter followed by letters/digits/subscripts, not a command
_IDENT = re.compile(r"\b([a-zA-Z][a-zA-Z0-9]*)\b")


@dataclass
class MathNode:
    id: str
    kind: str                 # theorem | lemma | definition | equation | paper | variable
    label: str = ""
    text: str = ""
    source: str = ""
    line: int = 0
    has_proof: bool = False   # a proof environment followed the statement
    raw: str = ""             # the body as written; `text` is display-only


@dataclass
class MathEdge:
    src: str
    dst: str
    kind: str                 # refers_to | cites | uses_variable | proves


@dataclass
class MathGraph:
    nodes: dict[str, MathNode] = field(default_factory=dict)
    edges: list[MathEdge] = field(default_factory=list)
    # honest accounting, not decoration
    unresolved_refs: list[tuple[str, str, str]] = field(default_factory=list)
    scanned_pages: int = 0
    total_pages: int = 0
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def add(self, node: MathNode) -> MathNode:
        self.nodes[node.id] = node
        return node

    def link(self, src: str, dst: str, kind: str) -> None:
        if not any(e.src == src and e.dst == dst and e.kind == kind
                   for e in self.edges):
            self.edges.append(MathEdge(src, dst, kind))

    def summary(self) -> dict:
        kinds: dict[str, int] = {}
        for n in self.nodes.values():
            kinds[n.kind] = kinds.get(n.kind, 0) + 1
        return {
            "sources": len(self.sources),
            "nodes": len(self.nodes),
            "edges": len(self.edges),
            "by_kind": kinds,
            "unresolved_refs": len(self.unresolved_refs),
            "statements_with_proof": sum(1 for n in self.nodes.values()
                                         if n.has_proof),
            "scanned_pages": self.scanned_pages,
            "total_pages": self.total_pages,
        }

    def to_json(self) -> str:
        return json.dumps({
            "summary": self.summary(),
            "nodes": [vars(n) for n in self.nodes.values()],
            "edges": [vars(e) for e in self.edges],
            "unresolved_refs": [
                {"from": a, "label": b, "why": c}
                for a, b, c in self.unresolved_refs],
            "notes": self.notes,
            "sources": self.sources,
        }, indent=2)


# Words that appear in prose but are not symbols. Without this list the
# "variables" of every paper are "the", "for" and "function" — a graph of English.
_NOT_SYMBOLS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "which", "then",
    "there", "every", "lies", "has", "its", "all", "any", "not", "but", "are",
    "was", "were", "been", "such", "when", "where", "whose", "will", "can",
    "may", "must", "shall", "should", "would", "could", "set", "function",
    "plane", "strip", "zero", "zeros", "sum", "term", "terms", "real", "part",
    "by", "of", "in", "on", "at", "to", "is", "it", "as", "be", "or", "an", "a",
}


def _symbols(body: str) -> set[str]:
    """Identifiers that are plausibly mathematical symbols.

    Taken from math mode only, and filtered: a single letter, or a letter with a
    digit/subscript, is a symbol. A word is not, unless it is Greek.
    """
    greek = ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta",
             "iota", "kappa", "lambda", "mu", "nu", "xi", "pi", "rho", "sigma",
             "tau", "upsilon", "phi", "chi", "psi", "omega", "Gamma", "Delta",
             "Theta", "Lambda", "Xi", "Pi", "Sigma", "Phi", "Psi", "Omega")
    out: set[str] = set()
    for m in _INLINE_MATH.finditer(body):
        clean = _TEX_CMD.sub(" ", m.group(1))
        for ident in _IDENT.findall(clean):
            low = ident.lower()
            if low in _NOT_SYMBOLS:
                continue
            if len(ident) == 1 or ident in greek or low in greek:
                out.add(ident)
            elif re.fullmatch(r"[a-zA-Z][0-9]+", ident):
                out.add(ident)
    return out


def _display(body: str) -> str:
    """Text for a human: commands and label markers removed, words kept."""
    s = _LABEL.sub(" ", body)
    s = _REF.sub(" ", s)
    s = _TEX_CMD.sub("", s)
    return " ".join(s.split())


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def extract_latex(text: str, source: str, graph: MathGraph,
                  counter: dict | None = None) -> None:
    """Pull statements, references and variables out of one LaTeX document."""
    counter = counter if counter is not None else {}
    graph.sources.append(source)

    for m in _NEWTHEOREM.finditer(text):
        graph.notes.append(
            f"{source}: declares theorem environment '{m.group(1)}' "
            f"printed as '{m.group(2)}'")

    # -- statements ---------------------------------------------------------
    for m in _ENV.finditer(text):
        env = m.group("env")
        body = m.group("body").strip()
        line = _line_of(text, m.start())
        labels = _LABEL.findall(body)

        if env == "proof":
            # a proof is attached to whatever precedes it; record it as present
            graph.notes.append(f"{source}:{line}: proof environment")
            continue

        kind = STATEMENT_KINDS[env]
        if labels:
            node_id = f"{source}:{labels[0]}"
        else:
            counter[kind] = counter.get(kind, 0) + 1
            node_id = f"{source}:{kind}#{counter[kind]}"

        node = MathNode(id=node_id, kind=kind,
                        label=labels[0] if labels else "",
                        text=_TEX_CMD.sub("", body)[:400].strip(),
                        source=source, line=line)
        graph.add(node)

        for ref in _REF.findall(body):
            graph.link(node_id, f"{source}:{ref}", "refers_to")
        for cite in _CITE.findall(body):
            for key in cite.split(","):
                key = key.strip()
                if key:
                    graph.link(node_id, f"paper:{key}", "cites")
                    if f"paper:{key}" not in graph.nodes:
                        graph.add(MathNode(id=f"paper:{key}", kind="paper",
                                           label=key, source=source))

    # -- equations ----------------------------------------------------------
    for i, m in enumerate(_DISPLAY_EQ.finditer(text), 1):
        body = m.group(2)
        labels = _LABEL.findall(body)
        node_id = (f"{source}:{labels[0]}" if labels
                   else f"{source}:equation#{i}")
        graph.add(MathNode(id=node_id, kind="equation",
                           label=labels[0] if labels else "",
                           text=body.strip()[:300], source=source,
                           line=_line_of(text, m.start())))

    # -- variables ----------------------------------------------------------
    # identifiers inside math mode only: a word in prose is not a variable
    seen: dict[str, list[str]] = {}
    for m in _INLINE_MATH.finditer(text):
        for ident in _IDENT.findall(_TEX_CMD.sub(" ", m.group(1))):
            if len(ident) > 1 or ident.islower():
                seen.setdefault(ident, []).append(
                    f"{source}:{_line_of(text, m.start())}")
    for name, where in seen.items():
        node_id = f"var:{name}"
        if node_id not in graph.nodes:
            graph.add(MathNode(id=node_id, kind="variable", label=name,
                               source=source, line=0))
        for ref in where[:20]:
            graph.link(node_id, ref, "uses_variable")

    # -- resolve references -------------------------------------------------
    local = {n.label: n.id for n in graph.nodes.values()
             if n.label and n.source == source}
    for e in list(graph.edges):
        if e.kind != "refers_to" or not e.dst.startswith(f"{source}:"):
            continue
        target_label = e.dst.split(":", 1)[1]
        if target_label in local:
            e.dst = local[target_label]
        elif e.dst not in graph.nodes:
            graph.unresolved_refs.append(
                (e.src, target_label,
                 "no \\label with that name in this document"))


def extract_pdf(path: Path, graph: MathGraph) -> None:
    """Text-layer extraction. A page with no text layer is counted, not skipped.

    A scanned page yields nothing, and reporting nothing for it would read as a
    paper with no content. The count is surfaced so the number can be trusted.
    """
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            graph.notes.append(
                f"{path.name}: no PDF reader installed (pip install pymupdf); "
                f"this file was NOT read")
            return

    try:
        doc = fitz.open(str(path))
    except Exception as exc:                                     # noqa: BLE001
        graph.notes.append(f"{path.name}: could not open ({exc})")
        return

    graph.sources.append(path.name)
    text_parts = []
    try:
        for page in doc:
            graph.total_pages += 1
            page_text = page.get_text() or ""
            if len(page_text.strip()) < 40:
                graph.scanned_pages += 1
                continue
            text_parts.append(page_text)
    finally:
        doc.close()

    if graph.scanned_pages:
        graph.notes.append(
            f"{path.name}: {graph.scanned_pages} of {graph.total_pages} page(s) "
            f"had no text layer (scanned or image-only) and contributed nothing")

    text = "\n".join(text_parts)
    if not text.strip():
        graph.notes.append(f"{path.name}: no extractable text at all")
        return

    # LaTeX environments do not survive PDF extraction, so statements are found
    # by their printed headings: "Theorem 1.2.", "Lemma 3.", "Definition 2.1."
    heading = re.compile(
        r"^\s*(Theorem|Lemma|Definition|Proposition|Corollary|Conjecture)\s+"
        r"([0-9]+(?:\.[0-9]+)*)\.?\s*(.{0,300})",
        re.MULTILINE)
    counter = 0
    for m in heading.finditer(text):
        counter += 1
        kind = m.group(1).lower()
        num = m.group(2)
        graph.add(MathNode(
            id=f"{path.name}:{kind}{num}",
            kind=kind, label=f"{kind}{num}",
            text=m.group(3).strip(), source=path.name,
            line=_line_of(text, m.start())))
    if counter:
        graph.notes.append(
            f"{path.name}: {counter} statement heading(s) found by their printed "
            f"number — a heading is not a proof")


# ---------------------------------------------------------------------------
# The four extractors, one per thing being extracted.
#
# They are separate functions rather than one pass because a caller usually wants
# one of them: "show me every theorem in this folder" should not have to build a
# graph, and a failure in equation parsing should not silently take theorems with
# it.
# ---------------------------------------------------------------------------
def extract_text(paper: Path | str) -> str:
    """The readable text of one paper. Empty string means it yielded nothing —
    which the caller must treat as "not read", never as "empty paper"."""
    p = Path(paper)
    suffix = p.suffix.lower()
    if suffix in (".tex", ".ltx", ".md", ".txt"):
        return p.read_text(errors="replace")
    if suffix == ".pdf":
        try:
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz
            except ImportError:
                return ""
        doc = fitz.open(str(p))
        try:
            return "\n".join(page.get_text() or "" for page in doc)
        finally:
            doc.close()
    return ""


def extract_theorems(text: str, source: str = "") -> list[MathNode]:
    """Theorem-like statements, including lemmas, propositions and corollaries."""
    out: list[MathNode] = []
    counter: dict = {}
    for m in _ENV.finditer(text):
        env = m.group("env")
        if env == "proof":
            # a proof attaches to the statement immediately before it. It is
            # recorded as *present*, never as *valid* — whether it is correct is
            # not something a text scan can know.
            if out:
                out[-1].has_proof = True
            continue
        body = m.group("body").strip()
        labels = _LABEL.findall(body)
        kind = STATEMENT_KINDS[env]
        counter[kind] = counter.get(kind, 0) + 1
        node_id = (f"{source}:{labels[0]}" if labels
                   else f"{source}:{kind}#{counter[kind]}")
        out.append(MathNode(id=node_id, kind=kind,
                            label=labels[0] if labels else "",
                            # display text has commands stripped; `raw` keeps them,
                            # because \ref{...} lives in the raw body and stripping
                            # it first is how every reference became unresolved=0
                            text=_display(body)[:400].strip(),
                            source=source, line=_line_of(text, m.start()),
                            raw=body))
    # a PDF has no environments; its statements survive as printed headings
    heading = re.compile(
        r"^\s*(Theorem|Lemma|Definition|Proposition|Corollary|Conjecture)\s+"
        r"([0-9]+(?:\.[0-9]+)*)\.?\s*(.{0,300})", re.MULTILINE)
    for m in heading.finditer(text):
        kind = m.group(1).lower()
        num = m.group(2)
        out.append(MathNode(id=f"{source}:{kind}{num}", kind=kind,
                            label=f"{kind}{num}", text=m.group(3).strip(),
                            source=source, line=_line_of(text, m.start()),
                            raw=m.group(3)))
    return out


def extract_definitions(text: str, source: str = "") -> list[MathNode]:
    """Definitions only — the vocabulary the rest of the paper is written in."""
    return [n for n in extract_theorems(text, source) if n.kind == "definition"]


def extract_equations(text: str, source: str = "") -> list[MathNode]:
    """Display equations, with their labels where they have one."""
    out: list[MathNode] = []
    for i, m in enumerate(_DISPLAY_EQ.finditer(text), 1):
        body = m.group(2)
        labels = _LABEL.findall(body)
        out.append(MathNode(
            id=(f"{source}:{labels[0]}" if labels else f"{source}:equation#{i}"),
            kind="equation", label=labels[0] if labels else "",
            text=body.strip()[:300], source=source,
            line=_line_of(text, m.start())))
    return out


def link_mathematical_relationships(graph: MathGraph,
                                   definitions: list[MathNode],
                                   equations: list[MathNode],
                                   theorems: list[MathNode],
                                   text: str = "",
                                   source: str = "") -> None:
    """Wire the extracted pieces together.

    Three link kinds, each with a precise meaning:

      * ``refers_to``    — a statement names a label; the target may not exist
      * ``uses_variable``— a symbol appears in this statement's math mode
      * ``defined_by``   — a statement uses vocabulary a definition introduced

    A link is recorded even when its target is missing. Dropping it would make the
    graph look complete, and an unresolved reference is a fact about the paper.
    """
    for node in [*definitions, *equations, *theorems]:
        for ref in _REF.findall(node.raw or node.text):
            graph.link(node.id, f"{source}:{ref}", "refers_to")

    # vocabulary: a theorem that uses a defined term depends on that definition
    defined_terms = {}
    for d in definitions:
        for word in re.findall(r"\b([A-Za-z][A-Za-z-]{3,})\b", d.text):
            defined_terms.setdefault(word.lower(), d.id)
    for node in theorems:
        for word in set(re.findall(r"\b([A-Za-z][A-Za-z-]{3,})\b", node.text)):
            target = defined_terms.get(word.lower())
            if target and target != node.id:
                graph.link(node.id, target, "defined_by")

    if text:
        for node in [*theorems, *equations]:
            for ident in _symbols(node.raw or node.text):
                # the variable node must exist before an edge points at it, or the
                # graph has edges into nothing and every count is a lie
                if f"var:{ident}" not in graph.nodes:
                    graph.add(MathNode(id=f"var:{ident}", kind="variable",
                                       label=ident, source=source))
                graph.link(node.id, f"var:{ident}", "uses_variable")


def build_graph(paths: list[Path]) -> MathGraph:
    """One graph over every input. Unknown extensions are reported, not guessed."""
    graph = MathGraph()
    for p in paths:
        p = Path(p)
        if not p.exists():
            graph.notes.append(f"{p}: does not exist")
            continue
        if p.suffix.lower() not in (".tex", ".ltx", ".md", ".txt", ".pdf"):
            graph.notes.append(
                f"{p.name}: {p.suffix or '(no extension)'} is not a format this "
                f"reads (.tex .ltx .pdf .md .txt)")
            continue

        text = extract_text(p)
        if not text.strip():
            # an empty extraction is "not read", never "empty paper"
            graph.notes.append(
                f"{p.name}: extracted no text (scanned, encrypted, or no text "
                f"layer) — this file contributed nothing")
            continue

        graph.sources.append(p.name)
        definitions = extract_definitions(text, p.name)
        equations = extract_equations(text, p.name)
        theorems = extract_theorems(text, p.name)

        for node in [*definitions, *equations, *theorems]:
            graph.add(node)
        for m in _CITE.finditer(text):
            for key in m.group(1).split(","):
                key = key.strip()
                if key and f"paper:{key}" not in graph.nodes:
                    graph.add(MathNode(id=f"paper:{key}", kind="paper",
                                       label=key, source=p.name))

        link_mathematical_relationships(graph, definitions, equations,
                                        theorems, text=text, source=p.name)
        _resolve(graph, p.name)

        found = len(definitions) + len(equations) + len(theorems)
        if found == 0:
            # Read a file, produced nothing, said nothing: that is the worst
            # outcome, because it is indistinguishable from "the file is empty".
            graph.notes.append(
                f"{p.name}: read {len(text)} characters but found no theorem, "
                f"definition or equation. Either it is not a mathematical "
                f"document, or its statements are not in a form this recognises "
                f"(LaTeX environments, or printed headings like 'Theorem 2.1.'). "
                f"It contributed no nodes.")

        if p.suffix.lower() == ".pdf":
            _count_scanned(p, graph)
    return graph


def _resolve(graph: MathGraph, source: str) -> None:
    """Point references at their targets, and record the ones that miss."""
    local = {n.label: n.id for n in graph.nodes.values()
             if n.label and n.source == source}
    for e in list(graph.edges):
        if e.kind != "refers_to" or not e.dst.startswith(f"{source}:"):
            continue
        target = e.dst.split(":", 1)[1]
        if target in local:
            e.dst = local[target]
        elif e.dst not in graph.nodes:
            if not any(a == e.src and b == target for a, b, _ in
                       graph.unresolved_refs):
                graph.unresolved_refs.append(
                    (e.src, target,
                     "no label with that name in this document"))


def _count_scanned(path: Path, graph: MathGraph) -> None:
    """A page with no text layer contributed nothing; say so with a number."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return
    try:
        doc = fitz.open(str(path))
    except Exception:                                            # noqa: BLE001
        return
    try:
        blank = 0
        for page in doc:
            graph.total_pages += 1
            if len((page.get_text() or "").strip()) < 40:
                blank += 1
        graph.scanned_pages += blank
        if blank:
            graph.notes.append(
                f"{path.name}: {blank} page(s) had no text layer and "
                f"contributed nothing")
    finally:
        doc.close()

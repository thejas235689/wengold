"""WENGOLD command line — terminal-native, alongside Git, Tcl and your EDA tools."""
from __future__ import annotations

import argparse
import json
import os
import sys
from subprocess import TimeoutExpired
from pathlib import Path

SRC_EXT = {".sv", ".svh", ".v", ".vh", ".rdl", ".f", ".vhd", ".vhdl"}


def _collect(path: str) -> dict[str, str]:
    """Collect HDL and filelists without recursively indexing build/cache trees.

    Source files are keyed relative to the supplied root. File collections are
    bounded so opening a huge project does not consume unlimited memory.
    """
    import os
    from .project_scan import SKIP_DIRS, MAX_FILES
    p = Path(path)
    if p.is_file():
        return {p.name: p.read_text(errors="replace")}
    if not p.is_dir():
        raise FileNotFoundError(f"project directory does not exist: {path}")
    files: dict[str, str] = {}
    for dirname, dirs, names in os.walk(p, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS
                         and not (Path(dirname) / d).is_symlink())
        for name in sorted(names):
            current = Path(dirname) / name
            if current.is_symlink() or not current.is_file():
                continue
            if current.suffix.lower() not in SRC_EXT:
                continue
            if len(files) >= MAX_FILES:
                raise ValueError(
                    f"more than {MAX_FILES} HDL/filelist files; choose a smaller "
                    "design folder or a filtered project filelist")
            files[current.relative_to(p).as_posix()] = current.read_text(errors="replace")
    return files

def _read(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"wengold: no such file: {path}")
    return p.read_text(errors="replace")


def _build(args):
    from .graph.builder import GraphBuilder
    files = _collect(args.path)
    incdirs = list(args.include or [])
    # include directories are searched *and* added to the file set, the way a real
    # flow passes +incdir+ together with its file list — otherwise every
    # `include in the project is reported unresolved.
    for d in incdirs:
        p = Path(d)
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in SRC_EXT:
                    files.setdefault(str(f), f.read_text(errors="replace"))
    incdirs += [str(Path(args.path) / d) for d in ("include", "inc", "rtl/include")]
    defines = {}
    for d in (getattr(args, "define", None) or []):
        name, _, value = d.partition("=")
        defines[name] = value or "1"
    backend = getattr(args, "backend", "auto")
    return (GraphBuilder().build_from_files(files, include_dirs=incdirs,
                                            defines=defines, backend=backend), files)


def cmd_index(args) -> int:
    graph, files = _build(args)
    report = graph.completeness()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "files": sorted(files),
        "nodes": {n.id: {"kind": n.kind.value, "resolved": n.resolved} for n in graph.nodes.values()},
        "edges": [{"src": e.src, "dst": e.dst, "kind": e.kind.value} for e in graph.edges],
        "completeness": report,
    }, indent=2))
    print(f"indexed {len(files)} file(s), {len(graph.nodes)} nodes, "
          f"{len(graph.edges)} edges -> {out}")
    print(f"complete: {report['complete']}  unresolved: {len(report['unresolved'])}")
    for issue in report["issues"][:10]:
        print(f"  ! {issue}")
    # graph notes carry the things that change how the numbers should be read —
    # a silent fallback to the weak front-end, above all
    for note in list(dict.fromkeys(graph.notes))[:5]:
        # deduplicated: the same missing include is recorded once per unit that
        # fails to resolve it, and this printed it six times in a row
        print(f"  !! {note}")
    return 0


def cmd_completeness(args) -> int:
    graph, _files = _build(args)
    report = graph.completeness()
    print(json.dumps(report, indent=2))
    return 0 if report["complete"] else 1


def cmd_classify(args) -> int:
    from .kernel.minimize import minimum_new_evidence
    from .kernel.validity import Result, classify_all
    graph, _files = _build(args)
    if Path(args.results).is_dir():
        # a directory where a results file was expected is a user error, not a crash
        print(f"  --results expects a JSON file of results, not a directory: "
              f"{args.results}")
        return 2
    payload = json.loads(Path(args.results).read_text())
    results = [Result(id=r["id"], kind=r.get("kind", "sim"),
                      depends_on=set(r.get("depends_on", [])),
                      depends_on_results=set(r.get("depends_on_results", [])))
               for r in payload]
    changed = set(args.changed.split(","))
    classes = classify_all(graph, results, changed)
    for c in classes:
        print(f"  {c.verdict.value:>12}  {c.result.id:<20} {c.reason}")
    todo = minimum_new_evidence(graph, classes)
    print(f"\nminimum new evidence: {todo}")
    return 0


def cmd_formal(args) -> int:
    from .formal import Property, prove
    if args.engine in {"yosys-slang", "yosys-slang-bmc"}:
        from .formal.package_sat import prove_package, SequentialConfig
        from .formal.rtl_model import UnsupportedConstruct
        sequential = None
        if args.sva:
            print("  cannot prove: external package SAT checks state predicates, not generated SVA")
            return 2
        if args.engine == "yosys-slang-bmc":
            sequential = SequentialConfig(args.clock, args.reset, getattr(args, "reset_active", None), args.depth)
        elif args.clock or args.reset or getattr(args, "reset_active", None):
            print("  cannot prove: yosys-slang is combinational only; use yosys-slang-bmc for explicit clock/reset")
            return 2
        try:
            results = prove_package(args.file, getattr(args, "source", []) or [],
                                    args.property, timeout=getattr(args, "timeout", 30),
                                    sequential=sequential)
        except (OSError, UnsupportedConstruct) as exc:
            print(f"  cannot prove: {exc}")
            return 2
        for i, result in enumerate(results):
            print(f"  {result.status:>8}  p{i}  {args.engine}  {result.detail}")
            if result.status == "fail":
                print(result.evidence)
        return 0 if all(result.status in {"proof", "bounded"} for result in results) else 1
    if getattr(args, "source", None) or getattr(args, "reset_active", None):
        print("  --source/--reset-active require an explicit external yosys-slang package SAT engine")
        return 2
    text = _read(args.file)
    # The bounded in-process RTL model has no package resolution. Returning an
    # ordinary "unknown" for this known unsupported construct hides the actual
    # blocker in CI and wastes a verification engineer's debug time.
    import re as _re
    uncommented = _re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=_re.S)
    if _re.search(r"\b[A-Za-z_]\w*\s*::", uncommented + "\n" + "\n".join(args.property)):
        print("  cannot prove: this formal frontend does not resolve "
              "SystemVerilog package imports (pkg::*) or scoped references.")
        print("  Use a package-aware, externally elaborated formal flow; opt in with "
              "--engine yosys-slang or yosys-slang-bmc and --source pkg.sv. Do not treat UNKNOWN as a proof or failure.")
        return 2
    props = [Property.safety(f"p{i}", expr, clock=args.clock or "clk", reset=args.reset)
             for i, expr in enumerate(args.property)]
    from .formal.rtl_model import UnsupportedConstruct
    try:
        out = prove(text, props, engine=args.engine, depth=args.depth,
                    budget=args.budget)
    except UnsupportedConstruct as exc:
        # A property that names a signal the file does not define is a user error,
        # not a crash. It used to surface as a Python traceback.
        # The advice has to match the cause. It said "check the signal name" for
        # every refusal, so an unsupported system function sent the user to
        # inspect a signal that exists and is spelled correctly.
        msg = str(exc)
        print(f"  cannot prove: {msg}")
        if "unsupported primary" in msg and "$" in msg:
            print("  that is a SystemVerilog system function, which the formal "
                  "front-end does not model. It is not a missing signal.")
        elif "unsupported primary" in msg:
            print("  that token is outside the formal subset.")
        elif "needs the operand width" in msg:
            print("  this is a limitation of the chosen engine, not of the "
                  "property. Re-run with --engine z3.")
        elif "not supported by the formal front-end" in msg:
            print("  the property uses a construct outside the formal subset.")
        else:
            print(f"  the property refers to something this file does not define; "
                  f"check the signal name against {args.file}")
        return 2
    for r in out["results"]:
        print(f"  {r.status:>8}  {r.property:<10} {r.engine:<8} {r.detail}")
    for c in out["contracts"]:
        print(f"  contract: {c.claim}  [{c.method.kind.value}"
              f"{', ' + ', '.join(c.limits.gaps) if c.limits.gaps else ''}]")
    if out["counterexamples"]:
        print(f"  counterexamples: {out['counterexamples']}")
    if args.sva:
        print(out["sva"])
    return 0 if out["proved"] else 1


def cmd_regmap(args) -> int:
    from .graph.regmap import parse_ipxact, parse_rdl
    suffix = Path(args.file).suffix.lower()
    if suffix not in (".rdl", ".xml"):
        print("  regmap expects a SystemRDL .rdl or IP-XACT .xml file; "
              f"got {suffix or 'no extension'}. RTL .sv belongs in the RTL analyzer.")
        return 2
    try:
        text = _read(args.file)
        amap = parse_ipxact(text) if suffix == ".xml" else parse_rdl(text)
    except (OSError, ValueError, SyntaxError) as exc:
        print(f"  regmap input error: {exc}")
        return 2
    print(f"{amap.name}: {len(amap.registers)} register(s)")
    for r in amap.registers:
        fields = ", ".join(f"{f.name}[{f.msb}:{f.lsb}]{f.sw}" for f in r.fields)
        print(f"  {hex(r.address):>10}  {r.name:<16} {fields}")
    for issue in amap.check():
        print(f"  ! {issue}")
    return 0 if not amap.check() else 1


def cmd_cdc(args) -> int:  # noqa: C901
    from .graph.cdc import analyse
    text = _read(args.file)

    if args.from_ipxact:
        # Clause 7 -> Clause 6: read the IP-XACT form back as Tcl.
        from .cdc_ipxact import check_scr, from_ipxact, to_tcl
        xml = _read(args.from_ipxact)
        scr = check_scr(xml)
        print(scr.render())
        if not scr.ok:
            return 1
        out = to_tcl(from_ipxact(xml))
        if args.out:
            Path(args.out).write_text(out)
            print(f"  wrote {args.out}")
        else:
            print(out)
        return 0

    if args.standard:
        # Accellera CDC/RDC Interface Standard v1.0: check the IP's collateral
        # against itself and against this file's ports. It says whether the two
        # agree, never whether a crossing is safe.
        import re as _re
        from .cdc_standard import check, parse
        col = parse(_read(args.standard))

        if args.sva:
            # Clause 8: emit the closed-box assertions the collateral justifies.
            from .cdc_sva import emit as emit_sva
            sv = emit_sva(col)
            Path(args.sva).write_text(sv)
            n = sv.count("assert property")
            print(f"  wrote {args.sva} ({len(sv)} bytes, {n} assertion(s))")
            print("  these check declared data stability, not that a crossing is safe")
            return 0

        if args.to_ipxact:
            # Clause 6 -> Clause 7: package the collateral as an IP-XACT component.
            from .cdc_ipxact import check_scr, to_ipxact
            xml = to_ipxact(col)
            Path(args.to_ipxact).write_text(xml)
            scr = check_scr(xml)
            print(f"  wrote {args.to_ipxact} ({len(xml)} bytes)")
            print(scr.render())
            return 0 if scr.ok else 1
        rtl_ports = set(_re.findall(
            r"\b(?:input|output|inout)\b[^;\n]*?\b([A-Za-z_]\w*)\s*(?:,|;|\))",
            text))
        rep_conf = check(col, rtl_ports)
        print(f"  standard: {args.standard}")
        print(rep_conf.render())
        return 0 if not rep_conf.errors else 1

    rep = analyse(text, Path(args.file).stem)
    print(f"domains: {rep.domains}")

    if args.classify:
        # The detector above finds the crossings; this says whether each is
        # synchronised, which the report alone cannot answer.
        from .cdc_analysis import analyse_text, classify
        a = analyse_text(text, args.file)
        classified = classify(rep, a)
        for c in classified:
            warn = ""
            if c.verdict == "synchronised" and c.multi_bit:
                warn = "  [multi-bit: 2FF does not make a bus coherent]"
            print(f"  {c.signal} [{c.width}]: {c.from_clock} -> {c.to_clock}"
                  f"   {c.verdict}{warn}")
            if c.detail:
                print(f"    {c.detail}")
        bad = [c for c in classified if c.verdict != "synchronised"]
        if rep.unresolved:
            print(f"  unresolved (no determinable domain): {rep.unresolved}")
        if not classified:
            print("  no crossings found — that is not the same as clean")
        print()
        print("  this reads syntax, not elaboration: a generate block or a macro "
              "that changes connectivity is invisible to it, and a synchronised "
              "verdict is not a sign-off")
        return 0 if not bad and not rep.unresolved else 1

    for c in rep.crossings:
        print(f"  crossing {c.signal}: {c.from_domain} -> {c.to_domain} ({c.kind})")
    if rep.unresolved:
        print(f"  unresolved (no determinable domain): {rep.unresolved}")
    if getattr(args, "scenarios", False):
        from .cdc_scenarios import check_scenarios, render as render_scen
        from .cdc_standard import parse as parse_collateral
        print()
        print(render_scen(check_scenarios(parse_collateral(text))))

    return 0 if not rep.crossings else 1

def cmd_singularity(args) -> int:
    """Singular configurations: which blocks a change propagates furthest from."""
    from .graph.singularity import conditioning, damping, singular_nodes

    graph, _files = _build(args)
    c = conditioning(graph)
    print(f"blocks: {c['blocks']}   condition number: {c['condition_number']:.2f}")
    print(f"verdict: {c['verdict']}")
    if c["worst"]:
        print(f"worst: {c['worst']} — a change there reaches {c['worst_radius']} "
              f"block(s); median is {c['median']:.0f}")
    nodes = singular_nodes(graph, threshold=args.threshold)
    if nodes:
        print(f"\nsingular configurations (>={args.threshold:.0%} of the design):")
        for s in nodes[: args.top]:
            print(s.render())
    else:
        print(f"\nno block reaches >={args.threshold:.0%} of the design")
    if args.damp and c["worst"]:
        d = damping(graph, c["worst"])
        print(f"\ndamping '{c['worst']}': {d['before']} -> {d['after']} block(s) "
              f"({d['fraction_before']:.1%} -> {d['fraction_after']:.1%})")
        print(f"  cost: {d['cost']}")
    return 0


def cmd_repro(args) -> int:
    """Capture a result's inputs, or replay a bundle against the current tree."""
    from .repro import capture, load, replay, save

    if args.action == "replay":
        rep = replay(load(args.bundle), args.root)
        print(rep.render())
        return 0 if rep.reproduced else 1

    from .kernel.validity import Result

    graph, _files = _build(args)
    if not args.result:
        print("  capture needs --result <id>")
        return 2
    r = Result(args.result, args.kind or "sim")
    r.status = args.status or "fail"
    b = capture(args.path, r, verdict=args.verdict or "", detail=args.detail or "",
                tool=args.tool or "", tool_version=args.tool_version or "")
    out = args.out or f"{args.result}.repro.json"
    p = save(b, out)
    print(f"  captured {b.result_id} ({b.kind}) status={b.status}")
    print(f"  {len(b.files)} file(s) pinned -> {p}")
    return 0


def cmd_propose(args) -> int:
    """Show the edits the kernel can justify. Never applies without --apply."""
    from .agent.propose import propose_all

    graph, _files = _build(args)
    props = propose_all(graph, graph.completeness(), args.path)
    if not props:
        print("  no proposals: the kernel has nothing to justify an edit with")
        return 0
    print(f"  {len(props)} proposal(s)\n")
    for p in props:
        print(p.render())
        print()
    if not args.apply:
        print("  nothing applied. re-run with --apply <id> to write one.")
        return 0
    chosen = [p for p in props if p.id == args.apply]
    if not chosen:
        print(f"  no proposal with id {args.apply!r}; ids: "
              f"{', '.join(p.id for p in props)}")
        return 2
    out = chosen[0].apply(args.path)
    print(f"  applied {chosen[0].id} -> {out}")
    return 0


def cmd_desktop(args) -> int:
    """Open the WENGOLD app: the native window if it can be, a browser if not."""
    from .desktop import find_app_browser, install_shortcut, serve

    if args.install_shortcut:
        target = install_shortcut(args.port, args.path)
        if target:
            print(f"  shortcut installed: {target}")
        return 0

    # Native first. A Qt window is the real thing; a Chrome --app window is a
    # browser without its toolbars, which is not what "desktop app" means. The
    # browser path stays as the fallback for a machine without PyQt6, because an
    # app that refuses to start over a packaging detail is worse than a tab.
    want_native = args.native if args.native is not None else True
    if want_native:
        try:
            from . import native
            return native.main(args.path)
        except Exception as exc:
            if args.native:
                print(f"  the native app could not start: {exc}")
                return 1
            print(f"  native app unavailable ({type(exc).__name__}); "
                  f"using a browser window")

    if not args.no_app and not find_app_browser():
        print("  no Chrome/Edge found for app mode; falling back to a browser tab")
    serve(args.path, port=args.port, open_browser=not args.no_browser,
          app_mode=not args.no_app, window_size=args.window_size)
    return 0


def cmd_fsl(args) -> int:
    """Check an Accellera Functional Safety Language (FSL) file."""
    from .fsl import analyse

    text = _read(args.file)
    rep = analyse(text, design=args.design)
    print(f"  FSL: {args.file}")
    print(rep.render())
    if args.design:
        print(f"  cross-checked against {args.design}")
    if args.metrics:
        from .fsl_metrics import collect, render as render_metrics
        print()
        print(render_metrics(collect(rep), proof_test_hours=args.proof_test))
    return 0 if rep.ok else 1


def cmd_doctor(args) -> int:
    """Check the environment: the front-end, the cache, and any local model."""
    if args.presets:
        from .agent.llm import PRESETS
        print("  local model presets")
        for name, p in PRESETS.items():
            tuned = "instruction-tuned" if p.instruction_tuned else "completion only"
            print(f"    {name:<10} {p.params:<5} {p.licence:<24} {tuned}")
            print(f"      {p.hf}")
            print(f"      {p.serve}")
            print(f"      {p.note}")
        return 0

    from .graph.cache import cache_dir, disabled, stats
    from .graph.slang_backend import available

    print("  front-end")
    print(f"    pyslang            {'installed' if available() else 'MISSING — regex fallback in use'}")
    print("  parse cache")
    print(f"    enabled            {not disabled()}")
    print(f"    directory          {cache_dir()}")
    print(f"    this process       {stats()['hit_rate']:.0%} hit rate")
    rc = 0

    if args.llm:
        from .agent.llm import LLMUnavailable, from_env, probe, preset
        print("  local model")
        client = from_env()
        if client is None:
            print("    configured         no — set WENGOLD_LLM_MODEL to enable")
            print("    the agent works without one; a model adds RTL drafting")
            print("    and prose explanation, not speed.")
            return rc
        print(f"    configured         {client.backend}/{client.model}")
        p = preset(client.model)
        if p is not None:
            print(f"    preset             {p.hf} — {p.params}, {p.licence}")
            tuning = "yes" if p.instruction_tuned else "NO — draft_rtl and explain will refuse"
            print(f"    instruction-tuned  {tuning}")
            if not p.instruction_tuned:
                print(f"    serve with         {p.serve}")
        try:
            info = probe(client.endpoint, client.backend, timeout=args.timeout)
            print(f"    server             up — {len(info.models)} model(s)")
            if client.model not in info.models:
                print(f"    WARNING            {client.model!r} is not among them: "
                      f"{info.models[:4]}")
                rc = 1
        except LLMUnavailable as e:
            print(f"    server             DOWN — {e}")
            return 1
        # the only end-to-end proof that matters: does it answer?
        try:
            out = client.ask("Reply with the single word: ready")
            print(f"    round trip         ok — {out.strip()[:40]!r}")
        except LLMUnavailable as e:
            print(f"    round trip         FAILED — {e}")
            rc = 1
    return rc


def cmd_agentic(args) -> int:
    """Agentic coding: decide what to do from kernel facts, act, re-perceive."""
    from .agent.coding import code

    run = code(args.goal, args.design or ".", tools=args.tools,
               apply=args.apply, max_steps=args.max_steps,
               draft=args.draft)
    print(run.render())
    return 0 if (run.done or not run.changed) else 1


def cmd_review(args) -> int:
    """Suggest better code — only from checks that ran."""
    from .review import render, review

    rep = review(args.path, tools=args.tools)
    print(render(rep))
    if args.apply:
        want = args.apply
        hit = [s for s in rep["suggestions"] if s.id == want]
        if not hit:
            print(f"\n  no suggestion with id {want!r}")
            return 2
        s = hit[0]
        if not s.new_text:
            print(f"\n  {want} has no mechanical fix — read the note above")
            return 2
        import pathlib
        target = pathlib.Path(args.path) / s.path
        target.write_text(s.new_text)
        print(f"\n  applied {want} to {target}")
        print("  re-run `wengold review` to see whether the check now passes")
        return 0
    return 0 if not rep["suggestions"] else 1


def cmd_vibe(args) -> int:
    """Describe it, get RTL, and see it simulated before you trust it."""
    from .vibe import render, vibe

    rec = vibe(args.text_or_spec, args.out, tools=args.tools)
    print(render(rec))
    if not rec.get("ok"):
        return 1
    print()
    print("  The block was simulated, not just generated. A pass means the")
    print("  testbench's checks held — reset values, writes and read-backs —")
    print("  not that the design does everything you meant.")
    return 0


def cmd_generate(args) -> int:
    """Spec in, SystemVerilog out — and then check the code against the spec."""
    from .generate.emit import emit_map, emit_props, emit_rtl
    from .generate.spec import SpecError, load_spec

    try:
        spec = load_spec(args.spec)
    except SpecError as exc:
        print(f"wengold: {exc}", file=sys.stderr)
        return 2

    rtl = emit_rtl(spec)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    rtl_path = outdir / f"{spec.name}.sv"
    rtl_path.write_text(rtl)
    written = [str(rtl_path)]

    props = emit_props(spec)
    if props:
        props_path = outdir / f"{spec.name}_props.sv"
        props_path.write_text(props)
        written.append(str(props_path))

    (outdir / f"{spec.name}.map.json").write_text(
        json.dumps(emit_map(spec), indent=2) + "\n")
    written.append(str(outdir / f"{spec.name}.map.json"))

    print(f"generated {spec.name}: "
          f"{len(spec.registers)} register(s), "
          f"{sum(len(r.fields) for r in spec.registers)} field(s), "
          f"{len(spec.all_ports)} port(s)")
    for w in written:
        print(f"  {w}")

    if args.no_check:
        return 0

    from .generate.conform import check
    report = check(rtl, spec)
    print()
    print(report.summary())
    return 0 if report.ok else 1


def cmd_rootcause(args) -> int:
    """Explain why something is unknown, unresolved or invalidated."""
    from .rootcause import diagnose_node, diagnose_verdict

    graph, _files = _build(args)
    root = Path(args.path)
    if root.is_file():
        root = root.parent
    status = 0

    nodes = list(args.node)
    if args.all_unresolved:
        nodes += sorted(graph.unresolved_nodes())

    for name in nodes:
        diag = diagnose_node(graph, name, root)
        print(diag.render())
        print()
        if diag.status == "unresolved":
            status = 1

    if args.result:
        diag = diagnose_verdict(graph, args.result, args.depends, args.change)
        print(diag.render())
        if diag.status in ("unknown", "invalidated"):
            status = status or 1

    if not nodes and not args.result:
        print("nothing asked: pass --node NAME, --all-unresolved, or --result ID")
        return 2
    return status


def cmd_xezim(args) -> int:
    from .tools.adapters.xezim import XezimAdapter
    from .tools.outcome import ToolOutcome

    root = Path(args.project).resolve()
    try:
        log_path = None
        if args.log:
            rel = Path(args.log)
            log_path = (root / rel).resolve()
            if (rel.is_absolute() or not log_path.is_relative_to(root)
                    or log_path.suffix.lower() != ".log"):
                raise ValueError("--log must be a project-relative .log file")
        result = XezimAdapter(args.binary).run(
            top=args.top, files=args.files, cwd=root, include_dirs=args.include,
            defines=args.define, seed=args.seed, timeout=args.timeout,
            pass_marker=args.pass_marker, uvm_dir=args.uvm_dir, uvm_test=args.uvm_test)
        if log_path is not None:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(result.log, encoding="utf-8")
    except (ValueError, OSError) as exc:
        print(f"wengold xezim: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({**result.as_dict(), "log": result.log}, indent=2))
    return {ToolOutcome.PASS: 0, ToolOutcome.FAIL: 1,
            ToolOutcome.ERROR: 2, ToolOutcome.TOOL_MISSING: 2,
            ToolOutcome.INCONCLUSIVE: 3, ToolOutcome.TIMEOUT: 3}[result.outcome]


def cmd_mathdiscover(args) -> int:
    """Find exact low-degree polynomial patterns with held-out validation."""
    import json as _json
    from .mathdiscover import analyse_sequence

    try:
        values = [int(item.strip()) for item in args.values.split(",")
                  if item.strip()]
        report = analyse_sequence(values, max_degree=args.max_degree)
    except (ValueError, TypeError) as exc:
        print(f"  mathdiscover: {exc}")
        return 2

    print(f"  status: {report['status']}")
    print(f"  terms: {len(values)}  max degree searched: {args.max_degree}")
    for candidate in report["candidates"]:
        print(f"  degree {candidate['degree']}: {candidate['formula']}")
        print(f"  held-out validation: "
              f"{candidate['validation_predictions']} == "
              f"{candidate['validation_actuals']}")
    if not report["candidates"]:
        print("  no exact candidate found in the searched polynomial family")
    print("  limitation: a finite sequence match is not an infinite-sequence proof")
    if args.out:
        from pathlib import Path as _Path
        _Path(args.out).write_text(_json.dumps(report, indent=2), encoding="utf-8")
        print(f"  wrote {args.out}")
    return 0


def cmd_ellipticff(args) -> int:
    """Explore a short Weierstrass curve over a bounded prime field."""
    from .ellipticff import analyse_elliptic_curve

    try:
        report = analyse_elliptic_curve(
            args.p, args.a, args.b, sample_points=args.sample_points)
    except (ValueError, TypeError) as exc:
        print(f"  ellipticff: {exc}")
        return 2

    curve = report["curve"]
    print(f"  E(F_{args.p}): y^2 = x^3 + {curve['a']}*x + {curve['b']}")
    print(f"  affine points: {report['affine_point_count']}")
    print(f"  group order (including infinity): "
          f"{report['group_order_including_infinity']}")
    print(f"  integer Hasse interval: {report['hasse_integer_interval']}")
    print(f"  status: {report['status']}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"  wrote {out}")
    return 0


def cmd_primepatterns(args) -> int:
    """Explore primes and prime gaps within an explicit finite bound."""
    from .primepatterns import analyse_primes

    try:
        report = analyse_primes(args.limit)
    except (ValueError, TypeError) as exc:
        print(f"  primepatterns: {exc}")
        return 2

    print(f"  primes <= {args.limit:,}: {report['prime_count']:,}")
    print(f"  maximum observed consecutive-prime gap: "
          f"{report['prime_gaps']['maximum_observed_gap']}")
    print(f"  twin-prime pairs: "
          f"{len(report['constellations']['twin_prime_pairs']):,}")
    print(f"  Sophie Germain primes (both p and 2p+1 <= limit): "
          f"{len(report['constellations']['sophie_germain_primes']):,}")
    print(f"  status: {report['status']}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"  wrote {out}")
    return 0



def cmd_groebner(args) -> int:
    """Compute a bounded Groebner basis over a prime field."""
    from .groebner import groebner_basis
    try:
        names = [name.strip() for name in args.variables.split(",") if name.strip()]
        raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        # Canonical JSON representation: each polynomial is a list of terms.
        generators = []
        for polynomial in raw:
            if not isinstance(polynomial, list):
                raise ValueError("each polynomial must be a list of sparse terms")
            terms = {}
            for term in polynomial:
                monomial = tuple(term["exponents"])
                if monomial in terms:
                    raise ValueError("duplicate exponent vector in sparse polynomial")
                terms[monomial] = term["coefficient"]
            generators.append(terms)
        report = groebner_basis(generators, names, args.modulus,
                                max_terms=args.max_terms, max_pairs=args.max_pairs)
    except (OSError, KeyError, json.JSONDecodeError, ValueError, TypeError) as exc:
        print(f"  groebner: {exc}")
        return 2
    print(f"  field: {report['field']}  variables: {', '.join(names)}")
    print(f"  order: {report['monomial_order']}  basis polynomials: {len(report['basis'])}")
    print(f"  Buchberger pairs processed: {report['processed_pairs']}")
    print(f"  status: {report['status']}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"  wrote {out}")
    return 0



def cmd_lean_check(args) -> int:
    """Check a user-authored Lean 4 source file with Lean or Lake."""
    from .lean_bridge import check_lean_file
    try:
        report = check_lean_file(
            args.file, project_root=args.project_root, timeout=args.timeout)
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        print(f"  lean-check: {exc}")
        return 2
    print(f"  status: {report['status']}")
    print(f"  accepted: {report['accepted']}  sorry present: {report['has_sorry']}")
    if report.get("stdout"):
        print(report["stdout"].rstrip())
    if report.get("stderr"):
        print(report["stderr"].rstrip())
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"  wrote {out}")
    return 0 if report["accepted"] and not report["has_sorry"] else 1


def cmd_mathkg(args) -> int:
    """Build a knowledge graph of what a body of mathematics says.

    This reports what the documents *state* and what those statements rest on. It
    does not report that anything is true — a proof environment means a proof was
    written down, not that it is correct.
    """
    from pathlib import Path as _P

    from .mathkg import build_graph

    graph = build_graph([_P(p) for p in args.paths])
    s = graph.summary()

    print(f"  sources  {s['sources']}   nodes  {s['nodes']}   "
          f"edges  {s['edges']}")
    if s["by_kind"]:
        print("  " + "  ".join(f"{k} {v}" for k, v in sorted(s["by_kind"].items())))
    if s["total_pages"]:
        print(f"  pages {s['total_pages']}  "
              f"without a text layer {s['scanned_pages']}")

    if args.show and graph.nodes:
        print()
        for n in graph.nodes.values():
            if n.kind == "variable":
                continue
            mark = " (proof present)" if n.has_proof else ""
            print(f"    {n.kind:<11} {n.label or n.id.split(':')[-1]:<20}"
                  f"{n.text[:50]}{mark}")

    if graph.unresolved_refs:
        print(f"\n  {len(graph.unresolved_refs)} unresolved reference(s):")
        for src, label, why in graph.unresolved_refs[:8]:
            print(f"    {src} -> {label}: {why}")

    if graph.notes:
        print()
        for n in graph.notes[:8]:
            print(f"  note: {n}")

    if s["nodes"] == 0:
        print("\n  Nothing was extracted. That is a result, not a crash: the "
              "documents contain no statements this recognises.")
        return 1

    if args.conjectures:
        from .mathconj import PATTERNS, generate_conjectures_report
        rep = generate_conjectures_report(PATTERNS, graph)
        print(f"\n  CONJECTURES — proposed {rep['proposed']}, "
              f"kept {len(rep['conjectures'])}, "
              f"rejected as already in the corpus "
              f"{len(rep['rejected_as_known'])}")
        print("  " + "-" * 62)
        for c in rep["conjectures"][:12]:
            print(f"    [{c.pattern}] {c.statement[:100]}")
            print(f"        from {', '.join(p.split(':')[-1] for p in c.premises)}"
                  f"   {c.note[:60]}")
        if rep["rejected_as_known"]:
            print(f"\n  {len(rep['rejected_as_known'])} candidate(s) already in "
                  f"the corpus:")
            for pat, stmt, why in rep["rejected_as_known"][:5]:
                print(f"    [{pat}] {stmt[:70]}")
                print(f"        {why}")
        if rep["patterns_with_no_input"]:
            print(f"\n  patterns that fired on nothing: "
                  f"{', '.join(rep['patterns_with_no_input'])}")
        if args.falsify:
            from .mathce import (CANNOT_SEARCH, REFUTED, search_counterexamples,
                                 summarise)
            res = search_counterexamples(rep["conjectures"], graph)
            sm = summarise(res)
            print(f"\n  FALSIFICATION — checked {sm['checked']} case(s): "
                  f"{sm[REFUTED]} refuted, "
                  f"{sm['NO_COUNTEREXAMPLE_FOUND']} unrefuted, "
                  f"{sm[CANNOT_SEARCH]} untestable")
            for r in res:
                if r.refuted:
                    print(f"    REFUTED [{r.conjecture.pattern}] {r.witness[:80]}")
                elif r.verdict == CANNOT_SEARCH:
                    print(f"    UNTESTED [{r.conjecture.pattern}] {r.reason[:80]}")
            if sm["NO_COUNTEREXAMPLE_FOUND"]:
                print(f"\n  {sm['NO_COUNTEREXAMPLE_FOUND']} conjecture(s) survived "
                      f"the search. 'No counterexample found' is not 'true': it "
                      f"means not refuted by the {sm['checked']} case(s) searched.")

        print("\n  These are unproven statements generated from structure, not "
              "from mathematics.")
        print("  'Not already known' means 'not in the corpus read here' — it "
              "does not mean unknown.")
        if args.out:
            import json as _json
            _P(args.out).write_text(_json.dumps({
                "conjectures": [vars(c) for c in rep["conjectures"]],
                "proposed": rep["proposed"],
                "rejected_as_known": rep["rejected_as_known"],
                "per_pattern": rep["per_pattern"],
            }, indent=2), encoding="utf-8")
            print(f"  wrote {args.out}")

    if args.out:
        _P(args.out).write_text(graph.to_json(), encoding="utf-8")
        print(f"\n  wrote {args.out}")

    print("\n  A proof environment means a proof was written down. This graph "
          "does not say any statement is true.")
    return 0


def cmd_tools(args) -> int:
    """Report the open-source toolchain, and install it when asked.

    The verification run that motivated this reported "simulator-backed
    verification: blocked because the external simulators weren't installed" and
    called its own checks inconclusive. That was honest and useless. This command
    is the answer to "so what do I do".
    """
    from .tools.install import OSS_SUITE_VERSION, detect, install_suite, path_line

    if args.install:
        try:
            r = install_suite(version=args.version or OSS_SUITE_VERSION)
        except RuntimeError as e:
            print(f"  could not install: {e}")
            return 1
        print(f"\n  installed {r['version']} — {r['working']}/{r['total']} "
              f"binaries run")
        for p in r["probe"]:
            mark = "ok  " if p["ok"] else "MISS"
            detail = (p.get("version") or p.get("why", "")).strip()
            print(f"    {mark} {p['tool']:<10} {detail[:52]}")
        print(f"\n  to use it in this shell:\n    {path_line(r['dir'])}")
        print("  WENGOLD finds it without PATH; the line is for other tools.")
        return 0

    d = detect()
    if args.where:
        if d.get("dir"):
            print(path_line(d["dir"]))
            return 0
        print("  no WENGOLD-managed toolchain; run: wengold tools --install")
        return 1

    print(f"  {'installed' if d['installed'] else 'not installed'}"
          + (f" ({d['source']}: {d['dir']})" if d.get("dir") else ""))
    for p in d["probe"]:
        mark = "ok  " if p["ok"] else "--  "
        detail = (p.get("version") or "missing").strip()[:34]
        print(f"    {mark} {p['tool']:<10} {detail:<34} {p['what']}")
    if not d["installed"]:
        print("\n  install them: wengold tools --install")
        print("  without them, simulation and formal checks are reported "
              "inconclusive rather than passed — a missing tool is not a pass.")
    return 0 if d["installed"] else 1


def cmd_ide(args) -> int:
    """Write a self-contained IDE for a project: files, RTL, change, pending."""
    from . import __version__
    from .graph.model import EdgeKind, NodeKind
    from .ide import build
    from .kernel.validity import Result

    graph, _files = _build(args)
    root = Path(args.path)
    if root.is_file():
        root = root.parent

    def _rel(p) -> str:
        """Paths in the graph may be absolute while --change is relative. Compare
        in one space, or a changed block is silently never matched."""
        path = Path(str(p))
        try:
            path = path.relative_to(root)
        except ValueError:
            pass
        return str(path).replace("\\", "/")

    changed_files = {_rel(c) for c in (args.change or [])}
    befores: dict[str, str] = {}
    for spec in (args.before or []):
        rel, _, src = spec.partition("=")
        try:
            befores[_rel(rel)] = Path(src).read_text(errors="replace")
        except OSError as exc:
            print(f"wengold: cannot read --before {src}: {exc}", file=sys.stderr)
            return 2

    # which blocks changed: the modules defined in the changed files, unless the
    # caller names them explicitly
    changes = set(args.change_block or [])
    if not changes:
        for nid, node in graph.nodes.items():
            if node.kind is NodeKind.RTL and node.path \
                    and _rel(node.path) in changed_files:
                changes.add(nid)

    # a suite to reason over: one unit result per block, plus an integration
    # result on the top of the hierarchy — a block nothing instantiates, with the
    # deepest subtree under it
    mods = sorted(n for n, d in graph.nodes.items() if d.kind is NodeKind.RTL)
    roots = [m for m in mods
             if not [e for e in graph.out_edges(m)
                     if e.kind is EdgeKind.INSTANTIATES]]
    top = max(roots, key=lambda m: len(graph.ancestors(m)), default=None)
    results = [Result(f"unit_{m}", "sim", depends_on={m}) for m in mods]
    if top:
        results += [Result(f"integration_{top}", "sim", depends_on={top}),
                    Result("signoff", "coverage", depends_on={top},
                           depends_on_results={f"integration_{top}"})]

    # a waveform, from a real source: a simulator's VCD, or the counterexample
    # the formal engine already computes for a property that fails
    wave = None
    if args.vcd:
        from .wave import from_vcd
        try:
            wave = from_vcd(args.vcd)
            print(f"  waveform: {args.vcd} "
                  f"({wave['cycles']} cycle(s), {len(wave['signals'])} signal(s))")
        except OSError as exc:
            print(f"wengold: cannot read --vcd {args.vcd}: {exc}", file=sys.stderr)
            return 2
    if args.property and args.wave_file:
        from .wave import from_formal
        wf = root / args.wave_file
        try:
            text = wf.read_text(errors="replace")
        except OSError as exc:
            print(f"wengold: cannot read --wave-file {args.wave_file}: {exc}",
                  file=sys.stderr)
            return 2
        wave = from_formal(text, args.property, reset=args.reset,
                           clock=args.clock, engine=args.wave_engine)
        if wave is None:
            print(f"  waveform: `{args.property}` did not fail on "
                  f"{args.wave_file} — nothing to draw")
        else:
            print(f"  waveform: counterexample of `{args.property}` "
                  f"({wave['cycles']} cycle(s))")

    html = build(root, graph, changed_files, befores, results, changes,
                 project=root.name, revision=args.revision, version=__version__,
                 wave=wave)
    if args.serve:
        # Serve instead of writing: the page needs a backend to edit, save and
        # build. The static file stays available and stays read-only.
        from .ide_server import serve
        return serve(root, lambda: html, port=args.port,
                     open_browser=not args.no_browser)

    out = Path(args.out)
    # `--out some-dir/` is what a person types; writing a file at a path that is
    # already a directory raised IsADirectoryError.
    if out.is_dir() or str(args.out).endswith(("/", "\\")):
        out = out / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")

    s = build.__globals__  # noqa: F841  (kept for clarity; summary printed below)
    from .ide import collect
    data = collect(root, graph, changed_files, befores, results, changes)
    sm = data["summary"]
    print(f"wrote {out}  ({out.stat().st_size // 1024} KB)")
    print(f"  {sm['files']} file(s), {sm['blocks']} block(s), "
          f"{sm['changed']} changed, {sm['pending']} pending, "
          f"{sm['unresolved']} unresolved")
    print(f"  suite: {len(results)} result(s) — one unit per block"
          f"{f', plus integration on {top}' if top else ''}")
    return 0


def cmd_spec_from_text(args) -> int:
    """Text -> spec, with the spec checked before anyone trusts it."""
    from .spec_frontend import (check_pipeline, draft_spec, load_or_train,
                                validate)

    path = args.model or f".wengold/spec-model-{args.arch}.json"
    model, vocab_list = load_or_train(path, verbose=True, arch=args.arch)
    d = draft_spec(args.text, model, vocab_list)
    print(f"model: {args.arch}")
    print(f"in   : {args.text}")
    if not d.ok:
        print(f"draft: unreadable — {d.error}")
        print("\n  The model could not read that sentence. It knows the grammar it")
        print("  was trained on and nothing else; a sentence outside it is refused")
        print("  rather than guessed at.")
        return 1

    spec = dict(d.spec)
    print(f"draft: register {spec['register']} @ 0x{spec['addr']:02x}, field "
          f"{spec['name']} bits {spec['hi']}:{spec['lo']}, {spec['access']}, "
          f"reset {spec['reset']}")

    problems = validate(spec)
    if problems:
        print("\nvalidation: REFUSED")
        for p in problems:
            print(f"  ! {p}")
        return 1
    print("validation: accepted — access mode, bit range, alignment and reset "
          "all check out")

    out = check_pipeline(spec, module=args.module)
    print(f"\nrtl       : {out['conformance']}")
    print(f"properties: {'emitted' if out['properties_emitted'] else 'none'}")
    f = out["formal"]
    print(f"formal    : `{f['property']}` -> {f['status']}  ({f['detail']})")
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out["rtl"])
        print(f"\nwrote {args.out}")
    print("\n  The model drafted this; the checker decided. The formal run verifies")
    print("  that this spec yields correct RTL — it cannot verify that the spec is")
    print("  what the sentence meant. That is the model's job, and it is measured")
    print("  by held-out accuracy, not by the prover.")
    return 0


def cmd_learn(args) -> int:
    """Methods, and the jobs the exact code cannot do on its own."""
    from .graph.model import NodeKind

    if args.task in ("beal", "fermat", "poincare"):
        from .learn.verification_ml import describe, run, systemverilog
        try:
            if args.save:
                raise ValueError("the demo fits in memory. Use --json or --emit-sv to export results")
            if args.path != ".":
                raise ValueError("the demo uses built-in data and takes no project path")
            report = run(args.task, seed=args.seed, depth=args.depth, episodes=args.episodes,
                         width=args.width, requirement=args.requirement)
        except ValueError as exc:
            print(f"wengold learn {args.task}: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        elif args.emit_sv:
            code = systemverilog(report)
            if not code or report.get("success") is False:
                print("No matching assertion or successful trace to emit.", file=sys.stderr)
                return 1
            print(code)
        else:
            print(describe(report))
        return 0

    # Waveform clients may pass a Namespace with only task, path and show.
    if getattr(args, "emit_sv", False) or any(
            getattr(args, key, None) is not None for key in ("depth", "width", "requirement")):
        print("These options require learn beal, fermat or poincare.", file=sys.stderr)
        return 2

    if args.task == "rh":
        from .learn.rh_agent import run
        try:
            values = None
            if args.path != ".":
                with Path(args.path).open("rb") as stream:
                    raw = stream.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise ValueError("ordinate file exceeds 1 MB")
                values = json.loads(raw)
                if not isinstance(values, list):
                    raise ValueError("expected a JSON number array")
            report = run(values)
        except (OSError, ValueError, RecursionError) as exc:
            print(f"wengold learn rh: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(report, indent=2, allow_nan=False))
        else:
            print(f"RH research · {report['rh_status']} · {report['source']}")
            print(f"{report['train_size']} training and {report['test_size']} held-out forecasts")
            print(f"{'Method':<18} {'MAE':>11} {'RMSE':>11}")
            for method, metrics in report["metrics"].items():
                print(f"{method:<18} {metrics['mae']:>11.6f} {metrics['rmse']:>11.6f}")
            print(report["summary"])
            print(report["scope"])
        return 0

    if args.task == "waveform":
        # `learn waveform <dump.vcd>` — the features the README describes. It reads
        # a simulator dump rather than a project.
        import os
        from .learn.waveform_features import (activity_summary, waveform_dataset)
        from .wave import from_fst, from_vcd
        if not os.path.exists(args.path):
            print(f"  no such file: {args.path}")
            return 2
        if not args.path.lower().endswith((".vcd", ".fst")):
            print(f"  waveform expects a .vcd or .fst dump, got: {args.path}")
            return 2
        try:
            reader = from_fst if args.path.lower().endswith(".fst") else from_vcd
            wave = reader(args.path)
        except (OSError, ValueError) as exc:
            print(f"  waveform decode error: {exc}")
            return 2
        names, X = waveform_dataset(wave)
        print(f"  {len(names)} signal(s) × {len(X[0]) if X else 0} feature(s)")
        print(f"  {activity_summary(wave)['verdict']}\n")
        print(f"  {'signal':<28}{'toggles':>9}{'rate':>8}{'duty':>8}{'x':>7}{'entropy':>9}")
        print("  " + "-" * 69)
        from .learn.waveform_features import waveform_features
        feats = waveform_features(wave)
        for n in names[:args.show]:
            f = feats[n]
            print(f"  {n:<28}{f['toggles']:>9.0f}{f['toggle_rate']:>8.2f}"
                  f"{f['duty']:>8.2f}{f['x_fraction']:>7.2f}{f['entropy']:>9.2f}")
        return 0

    if args.task == "generative":
        from .learn.coverage import benchmark
        print("generative stimulus — three families, one yardstick\n")
        print("  The design is a passcode chain. The corpus reaches stage 2 and")
        print("  never stage 3, and the symbol that would finish it appears")
        print("  nowhere in the data. Ground truth is the engine's own reachable")
        print("  set, so 'did the model help?' has a number, not an impression.\n")
        res = benchmark(samples=args.instances, epochs=args.epochs,
                        seed=args.seed)
        print(f"\n  {'model':<24}{'states':>9}{'stage2':>9}{'unlock':>8}")
        print("  " + "-" * 48)
        for r in res["rows"]:
            print(f"  {r['model']:<24}"
                  f"{str(r['states_reached']) + '/' + str(r['of_states']):>9}"
                  f"{r['stage2_rate']:>8.0%}{r['unlock_rate']:>8.0%}")
        by = {r["model"]: r for r in res["rows"]}
        base = by.get("random", {}).get("stage2_rate", 0.0)
        best = max((r for r in res["rows"]
                    if r["model"] not in ("random", "corpus (partial only)")),
                   key=lambda r: r["stage2_rate"], default=None)
        if best:
            print(f"\n  best generator: {best['model']}")
            if base and best["stage2_rate"] > base:
                print(f"  It reaches the deep state {best['stage2_rate'] / base:.1f}x "
                      f"as often as random sampling ({best['stage2_rate']:.0%} vs "
                      f"{base:.0%}) — a real coverage gain from the corpus.")
            else:
                print("  It does not beat random sampling here. Nothing in the")
                print("  corpus teaches it the structure; the honest answer is to")
                print("  use constrained-random, not the model.")
            print(f"  No model reproduces the corpus itself "
                  f"({by['corpus (partial only)']['stage2_rate']:.0%}); they are all")
            print("  far weaker than the data they were shown.")
        return 0

    if args.task == "supervised":
        from .learn.supervised import (FEATURE_KEYS, build_dataset,
                                       majority_baseline, precision_at_k,
                                       train_eval)
        ex = build_dataset(n_designs=args.designs, seed=args.seed,
                           verbose=args.verbose)
        if not ex:
            print("wengold: no labelled examples could be produced")
            return 1
        pos = sum(e.label for e in ex)
        print(f"examples: {len(ex)}  fail: {pos}  hold: {len(ex) - pos} "
              f"({pos / len(ex):.0%} fail)")
        print("labels: the formal engine, run on each generated design")
        # The path argument is accepted and ignored: this trains on designs it
        # generates, not on the project named. Saying so is the difference between
        # a demo and a claim about the user's design.
        if args.path and args.path not in (".", ""):
            print(f"  !! this trains on {args.designs} generated register designs — "
                  f"it does NOT read {args.path}. Its features describe generated "
                  f"spec fields and do not apply to a real core.")
        model, tr, te = train_eval(ex, seed=args.seed)
        base = majority_baseline(ex)
        print(f"  majority-class baseline : {base:.3f}")
        print(f"  train                   : {tr.render()}")
        print(f"  held out (by design)    : {te.render()}")
        k = max(1, len(ex) // 10)
        print(f"  precision@{k} (triage)     : "
              f"{precision_at_k(model, ex, k):.3f}")
        print("  note: the features make this close to a rule — the score says the"
              "\n        rule is learnable, not that the model is clever.")
        if args.save:
            model.save(args.save)
            print(f"  saved model -> {args.save}  ({len(FEATURE_KEYS)} features)")
        return 0

    if args.task == "regress":
        from .kernel.validity import Result
        from .learn import regression as R
        from .learn.trees import (DecisionTreeRegressor,
                                  GradientBoostingRegressor,
                                  RandomForestRegressor)
        graph, _files = _build(args)
        mods = sorted(n for n, d in graph.nodes.items()
                      if d.kind is NodeKind.RTL)
        if len(mods) < 8:
            print("wengold: need a project with more blocks")
            return 1
        suite = [Result(f"unit_{m}", "sim", depends_on={m}) for m in mods]
        for target in ("doubtful", "unknown"):
            X, y, _blocks = R.build_dataset(graph, suite,
                                            max_blocks=args.blocks,
                                            target=target)
            if len(set(y)) < 2:
                print(f"\ntarget {target}: constant ({y[0]:.0f}) — nothing to learn")
                continue
            print(f"\ntarget {target}: {len(X)} blocks, values "
                  f"{min(y):.0f}-{max(y):.0f}")
            print(f"  {'model':<18}{'test MAE':>10}{'test R2':>10}")
            print("  " + "-" * 38)
            _, _, _tb, base = R.evaluate(lambda: R.LinearRegression(), X, y,
                                         seed=args.seed)
            print(f"  {'predict the mean':<18}{base.mae:>10.2f}{base.r2:>+10.3f}")
            for name, fac in (
                    ("linear regression", lambda: R.LinearRegression()),
                    ("decision tree", lambda: DecisionTreeRegressor(max_depth=3)),
                    ("random forest", lambda: RandomForestRegressor(
                        n_trees=25, max_depth=5)),
                    ("gradient boosting", lambda: GradientBoostingRegressor(
                        n_estimators=40, max_depth=3))):
                _m, _tr, te, _b = R.evaluate(fac, X, y, seed=args.seed)
                print(f"  {name:<18}{te.mae:>10.2f}{te.r2:>+10.3f}")
        print("\n  The label is exact — the kernel computes it. This is a surrogate for")
        print("  it, and after the edge-index fix the kernel walks a real graph in")
        print("  milliseconds, so the honest reading is that the methods work on")
        print("  this data rather than that they are needed.")
        return 0

    if args.task == "dbscan":
        from .learn.dbscan import cluster_blocks_dbscan
        graph, _files = _build(args)
        res, blocks, outliers = cluster_blocks_dbscan(graph, eps=args.eps,
                                                      min_pts=args.min_pts)
        if not blocks:
            print("wengold: no RTL blocks in the graph")
            return 1
        sizes: dict[int, int] = {}
        for lab in res.labels:
            if lab >= 0:
                sizes[lab] = sizes.get(lab, 0) + 1
        print(f"blocks: {len(blocks)}   eps: {res.eps:.3f}   min_pts: {res.min_pts}")
        print(f"clusters: {res.clusters}   unassigned (outliers): {len(outliers)} "
              f"({len(outliers) / len(blocks):.0%})")
        print(f"  cluster sizes: "
              f"{sorted(sizes.values(), reverse=True)[:12]}")
        print("\nblocks whose dependency signature resembles nothing else in the")
        print("design — worth a look, either genuinely special or a modelling slip:")
        for b in outliers[:args.show]:
            print(f"  {b}")
        if len(outliers) > 20:
            print(f"  ({len(outliers)} is a lot — lower --eps to widen the"
                  f" neighbourhood, or raise --min-pts)")
        return 0

    if args.task == "assumptions":
        from .learn.assumptions import KNOWN_ASSUMPTIONS
        print(f"  {'name':<10}{'status':<12}statement")
        print("  " + "-" * 74)
        for a in KNOWN_ASSUMPTIONS.values():
            print(f"  {a.id:<10}{a.status:<12}{a.statement[:56]}")
            if a.note:
                print(f"  {'':<22}{a.note[:70]}")
        print("\n  An assumption is UNPROVEN or REFUTED; there is no PROVED, "
              "because an")
        print("  assumption is the thing you did not prove. A result citing one "
              "is CONDITIONAL.")
        return 0

    if args.task == "rl":
        from .kernel.validity import Result
        from .learn import rl
        graph, _files = _build(args)
        mods = sorted(n for n, d in graph.nodes.items()
                      if d.kind is NodeKind.RTL)
        if len(mods) < 3:
            print("wengold: need a project with several blocks")
            return 1
        top = max(mods, key=lambda m: len(graph.ancestors(m)))
        suite = [Result(f"unit_{m}", "sim", depends_on={m}) for m in mods]
        suite.append(Result("integration", "sim", depends_on={top}))
        insts = [i for i in (rl.instance_from_graph(graph, suite, {m}, seed=k,
                                                   max_results=args.max_pending)
                             for k, m in enumerate(mods[:args.instances]))
                 if i.all_results >= 3]
        if len(insts) < 3:
            print("wengold: not enough pending sets to learn from")
            return 1
        cut = len(insts) * 2 // 3
        train_set, test_set = insts[:cut], insts[cut:]
        print(f"instances: {len(insts)}  (train {len(train_set)}, test "
              f"{len(test_set)})")
        print(f"  {insts[0].note}")
        from .learn.rl_deep import compare
        algos = ["linear", "dqn", "ppo"] if args.algo == "all" else [args.algo]
        rows = compare(train_set, test_set, episodes=args.episodes,
                       seed=args.seed, algos=algos)
        print(f"\n  {'policy':<38}{'mean cost':>11}{'settled':>10}")
        print("  " + "-" * 59)
        for name, res in rows:
            if "error" in res:
                print(f"  {name:<38}{'failed':>11}{'':>10}")
                print(f"      {res['error'][:100]}")
                continue
            print(f"  {name:<38}{res['mean_cost']:>11.2f}"
                  f"{res['mean_settled']:>9.0%}")
        scored = [(n, r) for n, r in rows if "error" not in r]
        best = max(scored, key=lambda t: (t[1]["mean_settled"],
                                          -t[1]["mean_cost"]))
        if args.assume:
            from .learn.assumptions import conditional_result
            try:
                s = conditional_result("learn rl", *args.assume)
            except KeyError as e:
                print(f"\n  cannot cite that assumption: {e}")
                return 1
            print(f"\n  {s.describe()}")
            if s.status != "VALID":
                print("  These numbers are conditional on a premise nobody has "
                      "proved. Quote them with the premise, or not at all.")

        print(f"\n  best on this problem: {best[0]}")
        if best[0] in ("random", "cheapest first", "greedy ratio"):
            print("  No learned policy beats the simple heuristic here.")
            print("  Greedy-by-ratio is already near-optimal for this reward, so")
            print("  the honest recommendation is to use it, not the model.")
        return 0

    # cluster (default)
    from .learn.unsupervised import cluster_blocks, near_duplicates
    graph, _files = _build(args)
    clusters, c = cluster_blocks(graph, k=args.k)
    if not clusters:
        print("wengold: no RTL blocks in the graph")
        return 1
    blocks = sum(len(cl.members) for cl in clusters)
    print(f"blocks: {blocks}   k: {c.k}   silhouette: {c.silhouette:.3f}")
    print("  silhouette is the separation of the clusters; 0 means the split is")
    print("  arbitrary, so anything near it should not be believed.\n")
    for cl in clusters:
        print(f"  cluster {cl.label}  ({len(cl.members)} blocks)  "
              f"distinctive: {', '.join(cl.distinctive)}")
        print(f"      {cl.note}")
        print(f"      {', '.join(cl.members[:6])}"
              f"{' …' if len(cl.members) > 6 else ''}")
    from .learn.unsupervised import dependency_signature
    dups = near_duplicates(graph, min_neighbours=args.min_neighbours)
    print(f"\nreuse candidates ({len(dups)} pairs, each block with at least "
          f"{args.min_neighbours} neighbour(s)):")
    for a, b, s in dups[:args.show]:
        na, nb = len(dependency_signature(graph, a)), len(dependency_signature(graph, b))
        print(f"  {a}  ~  {b}   jaccard {s:.3f}   "
              f"({min(na, nb)} deps each)")
    if not dups:
        print("  none above the threshold")
    elif len(dups) > 20 * args.show:
        print(f"  {len(dups)} pairs is a lot — raise --min-neighbours to keep "
              f"only the pairs that rest on more than one edge")
    return 0


def cmd_serve(args) -> int:
    """MCP over stdio. A project is required: an empty graph answers `count: 0`,
    which reads as "no blocks" — a wrong answer, not an absent one."""
    from .mcp.server import WengoldServer
    if not args.path:
        print("  serve needs a project: wengold serve ./rtl", file=__import__("sys").stderr)
        return 2
    WengoldServer(root=args.path, ledger_path=args.ledger).serve(
        __import__("sys").stdin, __import__("sys").stdout)
    return 0


def cmd_agent(args) -> int:
    """Perceive → reason → plan → act → reflect → adapt, over the real kernel."""
    from .agent import Agent, Bandit
    from .agent.loop import SimulatedRunner
    from .agent.perception import perceive
    from .graph.model import NodeKind
    from .kernel.validity import Result

    graph, _files = _build(args)
    blocks = sorted(n for n, d in graph.nodes.items()
                    if d.kind is NodeKind.RTL)
    if not blocks:
        print("wengold: no RTL blocks in the graph")
        return 1
    # one simulation per block, and a coverage result summarising each third of
    # them — enough structure that the ordering question is real
    results = [Result(f"{b}_sim", "sim", depends_on={b}) for b in blocks]
    third = max(1, len(blocks) // 3)
    for i in range(0, len(blocks), third):
        group = blocks[i:i + third]
        results.append(Result(
            f"cov_{i}", "coverage", depends_on=set(group),
            depends_on_results={f"{b}_sim" for b in group}))

    changed = set(args.change or []) or {blocks[0]}
    print(f"agent over {len(blocks)} blocks, {len(results)} results")
    print(f"changed: {', '.join(sorted(changed))}\n")

    if args.mode == "react":
        from .agent.react import react
        ctx = perceive(graph, results, changed)
        run = react(ctx, SimulatedRunner())
        print(run.render())
        return 0
    if args.mode == "search":
        from .agent.search import best_of_k, score_order, scaling_curve, single
        ctx = perceive(graph, results, changed)
        print("  test-time scaling under a 15% per-check failure rate\n")
        print("     k   settled   (mean over 100 rollouts)")
        for row in scaling_curve(ctx, ks=(1, 2, 4, 8, 16), failure_p=0.15,
                                 trials=100, seed=args.seed):
            print(f"  {row['k']:>4}   {row['settled']:>7.2f}")
        print("\n  'k' is how many orders were tried; k=1 is the plain greedy order.")
        print("  If the settled count does not rise with k, the search found nothing")
        print("  — which is the honest answer when one check settles everything.")
        return 0
    if args.mode == "orchestrate":
        from .agent.orchestra import Orchestra
        ctx = perceive(graph, results, changed)
        result = Orchestra().run(ctx, SimulatedRunner())
        print(Orchestra.render(result))
        if not result["executed"]:
            print("\n  The reviewer refused to execute. That is the point of having")
            print("  one: a plan that relies on a tool the machine does not have is")
            print("  stopped before a check is spent, not discovered at run time.")
        return 0

    if getattr(args, "real", False):
        from .agent.runners import ToolRunner, Toolchain
        from .graph.model import NodeKind as _NK
        _files_by_id = {}
        for n, d in graph.nodes.items():
            if d.kind is _NK.RTL and getattr(d, "path", None):
                _files_by_id[n] = d.path
        tc = Toolchain(getattr(args, "tools", None))
        runner = ToolRunner(graph, {r.id: r for r in results}, args.path,
                            toolchain=tc)
        print(f"runner: real tools — {tc.describe()}")
        missing = tc.missing()
        if missing:
            print(f"  not installed: {', '.join(missing)} — those checks report "
                  f"tool_missing, never a pass")
        print()
    else:
        runner = SimulatedRunner()

    bandit = Bandit(seed=args.seed)
    agent = Agent(graph, results, bandit=bandit, seed=args.seed)
    for ep in range(max(1, args.episodes)):
        run = agent.run(changed, runner, strategy=args.strategy,
                        adaptive=(args.strategy is None), budget=args.budget)
        if ep == 0:
            print(run.render())
            print()
    print("adaptation:" if args.strategy is None else "adaptation (one arm):")
    print(bandit.render())
    print("\n  Five stages are wired to real data: the graph, the kernel's verdicts,"
          "\n  the tool probes and the ledger. Two honest limits are printed rather"
          "\n  than hidden:")
    print("  - whether a check *settles* a result is modelled, because no"
          "\n    simulator or prover is installed here")
    print("  - planning order buys nothing on this structure: the kernel's minimum"
          "\n    evidence is already minimal and settling the base cascades")
    return 0


def cmd_demo(args) -> int:
    from .demo import main as demo
    demo()
    return 0


def cmd_multi_rag(args) -> int:
    from .multi_rag import MultiRAG
    try:
        result = MultiRAG.load(args.path, args.manifest).retrieve(args.query, limit=args.limit)
    except (ValueError, OSError, RuntimeError, TimeoutExpired) as exc:
        print(f"wengold: Multi-RAG: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_sv_agent(args) -> int:
    from .agent.llm import DEFAULT_OLLAMA, DEFAULT_OPENAI, from_env, preset
    from .ide_server import Refused
    from .qwen_cloud import QWEN_BACKEND, QWEN_MODEL, qwen_endpoint
    from .sv_agents import run
    try:
        if args.backend == QWEN_BACKEND:
            backend = QWEN_BACKEND
            model = args.model or QWEN_MODEL
            endpoint = args.endpoint or qwen_endpoint()
        else:
            configured = from_env()
            model = args.model or (configured.model if configured else "dhir-2b")
            if model == QWEN_MODEL or (configured and configured.backend == QWEN_BACKEND
                                       and not args.model and not args.backend):
                raise ValueError("Qwen4-Max requires explicit --backend qwencloud")
            known = preset(model)
            backend = (args.backend or (configured.backend if configured and not args.model else None)
                       or (known.backend if known else "ollama"))
            endpoint = args.endpoint or (
                configured.endpoint if configured and not (args.model or args.backend)
                else DEFAULT_OPENAI if backend == "openai" else DEFAULT_OLLAMA)
        result = run(args.path, args.role, args.rtl, args.spec, args.evidence,
                     args.task, backend, endpoint, model)
    except (OSError, ValueError, RuntimeError, Refused) as exc:
        print(f"wengold: sv-agent: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_satya(args) -> int:
    from .ai_workbench import satya_run

    if args.operation not in ("demo", "backends") and not args.model:
        print("wengold: satya: a project-relative model is required", file=sys.stderr)
        return 2
    try:
        report = satya_run(args.root, args.model, args.operation, backend=args.backend,
                           action=args.action, seed=args.seed, axes=args.axis,
                           skews=tuple(args.skew_us or [0]), tries=args.tries)
    except (OSError, ValueError) as exc:
        print(f"wengold: satya: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    if report["status"] in ("generated_inconclusive", "runtime_inconclusive", "campaign_inconclusive"):
        return 3
    return 0 if report["ok"] else 1


def main(argv=None) -> int:
    from . import __version__ as _version
    parser = argparse.ArgumentParser(prog="wengold",
                                     description="WENGOLD — open silicon verification.")
    # `--version` is what every installer and every user reaches for first, and
    # linux/install.sh uses it to verify its own result. Without it the install
    # looked successful while the launcher was opening a GUI.
    parser.add_argument("--version", action="version",
                        version=f"wengold {_version}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("satya", help="run local Satya PSS and report bounded evidence")
    p.add_argument("operation", choices=("parse", "check", "solve", "gen", "backends", "demo", "run", "campaign"))
    p.add_argument("model", nargs="?", default="", help="project-relative .pss, .psf or .json")
    p.add_argument("--root", default=".", help="project root")
    p.add_argument("--backend", choices=("uvm", "c", "fw", "bench", "json", "trace"), default="uvm")
    p.add_argument("--action", default="", help="root action for solve, generate or demo")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--axis", action="append", default=[], help="campaign: action.field=integer[,integer]")
    p.add_argument("--skew-us", type=int, action="append", default=None,
                   help="campaign: one timing skew in us (repeatable)")
    p.add_argument("--tries", type=int, default=4, help="campaign: bounded solving tries (1..8)")
    p.set_defaults(func=cmd_satya)

    p = sub.add_parser("multi-rag", help="inspect project-local retrieval context without a model")
    p.add_argument("path", nargs="?", default=".", help="project root")
    p.add_argument("--manifest", default="multi-rag.json", help="project-relative source manifest")
    p.add_argument("--query", required=True, help="RTL, DV, specification, or assertion question")
    p.add_argument("--limit", type=int, default=8, help="maximum number of excerpts (1–12)")
    p.set_defaults(func=cmd_multi_rag)

    from .sv_agents import ROLES
    p = sub.add_parser("sv-agent", help="run one independent SystemVerilog agent")
    p.add_argument("role", choices=tuple(ROLES))
    p.add_argument("path", nargs="?", default=".", help="project root")
    p.add_argument("--rtl", required=True, help="project-relative RTL file")
    p.add_argument("--spec", default="", help="optional project-relative text specification")
    p.add_argument("--evidence", default="", help="project-relative log or report")
    p.add_argument("--task", default="", help="optional question for this run")
    p.add_argument("--model", help="model ID (defaults to Dhīr 2B when unconfigured)")
    p.add_argument("--backend", choices=("openai", "ollama", "qwencloud"),
                   help="qwencloud sends selected inputs to Alibaba Cloud and requires opt-in")
    p.add_argument("--endpoint", help="HTTP loopback model URL or HTTPS Model Studio base URL")
    p.set_defaults(func=cmd_sv_agent)

    p = sub.add_parser("index", help="index a project into a dependency graph")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[],
                   help="a preprocessor define, NAME or NAME=VALUE (repeatable)")
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--out", default=".tof/index.json")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("completeness", help="report the graph's completeness")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.set_defaults(func=cmd_completeness)

    p = sub.add_parser("classify", help="classify prior results against a change set")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--changed", required=True)
    p.add_argument("--results", required=True)
    p.add_argument("--include", action="append", default=[])
    p.set_defaults(func=cmd_classify)

    p = sub.add_parser("formal", help="prove properties against an RTL file")
    p.add_argument("file")
    p.add_argument("--property", action="append", required=True,
                   help="an expression to prove (repeatable)")
    p.add_argument("--clock", default=None, help="clock name (default clk for in-process engines)")
    p.add_argument("--reset", default=None)
    p.add_argument("--reset-active", choices=["low", "high"], default=None,
                   help="explicit polarity for external synchronous bounded check")
    p.add_argument("--engine", default="auto", choices=["auto", "explicit", "z3", "yosys-slang", "yosys-slang-bmc"])
    p.add_argument("--source", action="append", default=[],
                   help="package source file in dependency order (external engines only)")
    p.add_argument("--timeout", type=int, default=30,
                   help="per-expression timeout in seconds (external engines only)")
    p.add_argument("--depth", type=int, default=12)
    p.add_argument("--budget", type=int, default=3)
    p.add_argument("--sva", action="store_true", help="also print the generated SVA")
    p.set_defaults(func=cmd_formal)

    p = sub.add_parser("regmap", help="parse a SystemRDL or IP-XACT register map")
    p.add_argument("file", help="SystemRDL .rdl or IP-XACT .xml (not RTL .sv)")
    p.set_defaults(func=cmd_regmap)

    p = sub.add_parser("cdc", help="report clock-domain crossings in an RTL file")
    p.add_argument("file")
    p.add_argument("--standard", default=None, metavar="TCL",
                   help="check an Accellera CDC/RDC collateral file (v1.0) against "
                        "this RTL instead of analysing crossings")
    p.add_argument("--to-ipxact", dest="to_ipxact", default=None, metavar="XML",
                   help="with --standard: also write the IP-XACT form (Clause 7)")
    p.add_argument("--scenarios", action="store_true",
                   help="report which Clause 5 RDC scenarios this collateral "
                        "supports")
    p.add_argument("--classify", action="store_true",
                   help="say whether each crossing is synchronised (2-FF) — this is "
                        "the analysis, not just the detection")
    p.add_argument("--from-ipxact", dest="from_ipxact", default=None, metavar="XML",
                   help="read an IP-XACT CDC component and print the Tcl form")
    p.add_argument("--out", default=None, help="write the converted form here")
    p.add_argument("--sva", default=None, metavar="SV",
                   help="with --standard: emit Clause 8 CDC assertions here")
    p.set_defaults(func=cmd_cdc)

    p = sub.add_parser("singularity",
                       help="find blocks whose change voids the most evidence")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--threshold", type=float, default=0.25,
                   help="fraction of the design that counts as singular")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--damp", action="store_true",
                   help="report what isolating the worst block would buy")
    p.set_defaults(func=cmd_singularity)

    p = sub.add_parser("repro",
                       help="capture a result's inputs, or replay a bundle")
    p.add_argument("action", choices=["capture", "replay"])
    p.add_argument("path", nargs="?", default=".",
                   help="design root (capture) or bundle file (replay)")
    p.add_argument("--result", help="the result id being captured")
    p.add_argument("--kind", default="sim")
    p.add_argument("--status", default="fail")
    p.add_argument("--verdict", default="")
    p.add_argument("--detail", default="")
    p.add_argument("--tool", default="")
    p.add_argument("--tool-version", dest="tool_version", default="")
    p.add_argument("--out", default="")
    p.add_argument("--root", default=".", help="tree to replay against")
    p.add_argument("--bundle", default="", help="bundle file for replay")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.set_defaults(func=cmd_repro)

    p = sub.add_parser("propose",
                       help="show edits the kernel can justify; apply only on request")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--apply", default="", metavar="ID",
                   help="write the proposal with this id")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.set_defaults(func=cmd_propose)

    p = sub.add_parser("desktop",
                       help="serve the local WENGOLD app and open a browser")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", dest="no_browser", action="store_true")
    p.add_argument("--no-app", dest="no_app", action="store_true",
                   help="open a normal browser tab instead of an app window")
    p.add_argument("--app", dest="no_app", action="store_false",
                   help=argparse.SUPPRESS)
    p.add_argument("--native", dest="native", action="store_true",
                   help="open the native Qt window instead of a browser")
    p.add_argument("--browser", dest="native", action="store_false",
                   help="force the browser window")
    p.set_defaults(native=None)
    p.add_argument("--window-size", dest="window_size", default="1280,860")
    p.add_argument("--install-shortcut", dest="install_shortcut",
                   action="store_true",
                   help="write a desktop launcher for this project")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.set_defaults(func=cmd_desktop)

    p = sub.add_parser("fsl",
                       help="check an Accellera Functional Safety Language file")
    p.add_argument("file")
    p.add_argument("--design", default=None, metavar="PATH",
                   help="cross-check the elements the FMEDA names against this "
                        "design's blocks")
    p.add_argument("--metrics", action="store_true",
                   help="compute SPFM, LFM, PMHF, SFF, PFH and PFD from the "
                        "declared failure rates")
    p.add_argument("--proof-test", type=float, default=None, metavar="HOURS",
                   help="proof-test interval for PFD (IEC 61508 low demand); "
                        "without it PFD is reported as not computable")
    p.set_defaults(func=cmd_fsl)

    p = sub.add_parser("doctor",
                       help="check the front-end, the cache and any local model")
    p.add_argument("--llm", action="store_true",
                   help="also probe the local model and round-trip one request")
    p.add_argument("--timeout", type=float, default=30.0)
    p.add_argument("--presets", action="store_true",
                   help="list the local models this project knows how to run")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("agentic",
                       help="agentic coding loop: act only on kernel-justified facts")
    p.add_argument("--goal", default="make this design verify")
    p.add_argument("--design", default=None, metavar="PATH")
    p.add_argument("--tools", default=None, metavar="PATH")
    p.add_argument("--apply", action="store_true",
                   help="write the diffs; without this nothing is changed")
    p.add_argument("--max-steps", type=int, default=6)
    p.add_argument("--draft", action="store_true",
                   help="let a configured local model draft RTL when the kernel "
                        "has nothing left; the result is compiled, never verified")
    p.set_defaults(func=cmd_agentic)

    p = sub.add_parser("review",
                       help="suggest better code — only from checks that ran")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--tools", default=None, metavar="DIR",
                   help="directory holding iverilog/vvp")
    p.add_argument("--apply", default=None, metavar="ID",
                   help="write one suggestion's diff to the file")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("vibe",
                       help="describe a block in words or a spec, generate it, "
                            "and simulate it before you see it")
    p.add_argument("text_or_spec",
                   help="a spec file, or a sentence in the register-block grammar")
    p.add_argument("--out", default="./vibe-out")
    p.add_argument("--tools", default=None, metavar="DIR",
                   help="directory holding iverilog/vvp (e.g. an OSS CAD Suite bin)")
    p.set_defaults(func=cmd_vibe)

    p = sub.add_parser("generate",
                       help="generate SystemVerilog from a spec, then check it")
    p.add_argument("spec", help="the spec (YAML or JSON)")
    p.add_argument("--out", default="build", help="output directory")
    p.add_argument("--no-check", action="store_true",
                   help="skip the conformance check (not recommended)")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("rootcause",
                       help="explain why something is unknown, unresolved or invalidated")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--node", action="append", default=[],
                   help="explain this node (repeatable)")
    p.add_argument("--all-unresolved", action="store_true",
                   help="explain every unresolved node")
    p.add_argument("--result", help="a result id to explain")
    p.add_argument("--depends", action="append", default=[],
                   help="a dependency of that result (repeatable)")
    p.add_argument("--change", action="append", default=[],
                   help="a node that changed (repeatable)")
    p.set_defaults(func=cmd_rootcause)

    p = sub.add_parser("xezim", help="run RTL or UVM simulation with Xezim")
    p.add_argument("files", nargs="+", help="ordered project-relative Verilog/SV files")
    p.add_argument("--project", default=".", help="project root (default: current directory)")
    p.add_argument("--top", required=True, help="testbench top module")
    p.add_argument("-I", "--include", action="append", default=[], help="project-relative include directory")
    p.add_argument("-D", "--define", action="append", default=[], help="macro NAME or NAME=VALUE")
    p.add_argument("--uvm-dir", help="optional local Accellera UVM release root or src directory")
    p.add_argument("--uvm-test", help="optional UVM_TESTNAME override")
    p.add_argument("--pass-marker", help="exact successful self-check line, required for an RTL pass")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--timeout", type=int, default=120, help="wall-time limit in seconds")
    p.add_argument("--binary", default="xezim", help="Xezim executable name or path")
    p.add_argument("--log", help="also write raw simulator output to a project-relative .log")
    p.set_defaults(func=cmd_xezim)

    p = sub.add_parser("mathdiscover",
                       help="discover exact polynomial patterns in integer sequences")
    p.add_argument("values",
                   help="comma-separated integer sequence, e.g. 1,4,9,16,25,36")
    p.add_argument("--max-degree", type=int, default=5,
                   help="maximum polynomial degree to search (default: 5)")
    p.add_argument("--out", help="write the auditable JSON report")
    p.set_defaults(func=cmd_mathdiscover)

    p = sub.add_parser("ellipticff",
                       help="count points and explore group arithmetic over a prime field")
    p.add_argument("p", type=int, help="prime field modulus (maximum 10,000)")
    p.add_argument("a", type=int, help="coefficient a in y^2 = x^3 + ax + b")
    p.add_argument("b", type=int, help="coefficient b in y^2 = x^3 + ax + b")
    p.add_argument("--sample-points", type=int, default=8,
                   help="number of initial points whose group orders are computed")
    p.add_argument("--out", help="write the auditable JSON report")
    p.set_defaults(func=cmd_ellipticff)

    p = sub.add_parser("primepatterns",
                       help="analyse primes, prime gaps and finite constellations")
    p.add_argument("limit", type=int,
                   help="inclusive upper bound (maximum 5,000,000)")
    p.add_argument("--out", help="write the auditable JSON report")
    p.set_defaults(func=cmd_primepatterns)

    p = sub.add_parser("groebner",
                       help="compute a sparse Groebner basis over a prime field")
    p.add_argument("input", help="JSON list of sparse polynomial term lists")
    p.add_argument("--variables", required=True, help="comma-separated variable order, e.g. x,y")
    p.add_argument("--modulus", type=int, required=True, help="prime field modulus")
    p.add_argument("--max-terms", type=int, default=20000)
    p.add_argument("--max-pairs", type=int, default=20000)
    p.add_argument("--out", help="write the auditable JSON report")
    p.set_defaults(func=cmd_groebner)

    p = sub.add_parser("lean-check",
                       help="check a Lean 4 proof file using Lean or a Lake project")
    p.add_argument("file", help="user-authored .lean file")
    p.add_argument("--project-root", help="run through 'lake env lean' in this project")
    p.add_argument("--timeout", type=int, default=60, help="compiler timeout in seconds")
    p.add_argument("--out", help="write the compiler result and audit flags as JSON")
    p.set_defaults(func=cmd_lean_check)

    p = sub.add_parser("mathkg", help="build a mathematical knowledge graph "
                                      "from papers, LaTeX and PDFs")
    p.add_argument("paths", nargs="+", help=".tex .ltx .pdf .md .txt files")
    p.add_argument("--out", default=None, help="write the graph as JSON here")
    p.add_argument("--show", action="store_true",
                   help="print the statements found")
    p.add_argument("--conjectures", action="store_true",
                   help="propose statements the corpus does not already contain")
    p.add_argument("--falsify", action="store_true",
                   help="with --conjectures: try to refute each one")
    p.set_defaults(func=cmd_mathkg)

    p = sub.add_parser("tools", help="what is installed, and install the "
                                     "open-source toolchain")
    p.add_argument("--install", action="store_true",
                   help="download the OSS CAD Suite (iverilog, verilator, yosys, "
                        "ghdl) into ~/.local/share/wengold/tools")
    p.add_argument("--version", default=None,
                   help="with --install: the suite release to fetch")
    p.add_argument("--where", action="store_true",
                   help="print the PATH line for an existing install")
    p.set_defaults(func=cmd_tools)

    p = sub.add_parser("ide", help="write a self-contained IDE for a project, "
                                   "or serve one you can edit in")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--change", action="append", default=[],
                   help="a file that changed, relative to the project (repeatable)")
    p.add_argument("--before", action="append", default=[],
                   help="REL=PATH giving the pre-change content of a file")
    p.add_argument("--change-block", action="append", default=[],
                   help="name a changed block explicitly (repeatable)")
    p.add_argument("--revision", default="working copy")
    p.add_argument("--vcd", help="draw a waveform from a simulator VCD dump")
    p.add_argument("--wave-file",
                   help="RTL file to run --property on for a counterexample wave")
    p.add_argument("--property", help="the property to check for a waveform")
    p.add_argument("--reset", default=None, help="reset signal for --property")
    p.add_argument("--clock", default=None, help="clock signal for --property")
    p.add_argument("--wave-engine", default="explicit",
                   choices=["explicit", "z3"], help="engine for --property")
    p.add_argument("--out", default="wengold-ide.html")
    p.add_argument("--serve", action="store_true",
                   help="serve the IDE on 127.0.0.1 so it can edit, save and build")
    p.add_argument("--port", type=int, default=0,
                   help="with --serve: bind this port (0 picks a free one)")
    p.add_argument("--no-browser", action="store_true",
                   help="with --serve: do not open a browser")
    p.set_defaults(func=cmd_ide)

    p = sub.add_parser("spec-from-text",
                       help="draft a register spec from a sentence, and check it")
    p.add_argument("text", help="the sentence to read")
    p.add_argument("--module", default="drafted")
    p.add_argument("--arch", default="transformer",
                   choices=["transformer", "lstm"],
                   help="which seq2seq model reads the sentence")
    p.add_argument("--model", default=None,
                   help="model file (default: .wengold/spec-model-<arch>.json)")
    p.add_argument("--out", help="write the emitted RTL here")
    p.set_defaults(func=cmd_spec_from_text)

    p = sub.add_parser("learn", help="machine learning and research agents",
                       epilog="rh predicts zeta gaps. beal scores overflow. poincare searches FIFO "
                              "states. fermat drafts FIFO assertions. See docs/VERIFICATION_ML.md.")
    p.add_argument("task", nargs="?", default="cluster",
                   choices=["cluster", "supervised", "rl", "regress", "dbscan",
                            "generative", "waveform", "assumptions", "rh",
                            "beal", "poincare", "fermat"])
    output = p.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true",
                        help="rh, beal, poincare, fermat: output metrics and results as JSON")
    output.add_argument("--emit-sv", action="store_true",
                        help="beal, poincare, fermat: print a demo SystemVerilog fragment")
    p.add_argument("--width", type=int, help="beal: unsigned width (8, 12, 16, 24 or 32)")
    p.add_argument("--depth", type=int, help="poincare: FIFO depth (2, 4, 8 or 16)")
    p.add_argument("--requirement", help="fermat: one English FIFO flag requirement")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--k", type=int, default=None, help="cluster count (default: by silhouette)")
    p.add_argument("--show", type=int, default=8, help="reuse candidates to print")
    p.add_argument("--min-neighbours", type=int, default=2,
                   help="a reuse candidate must have at least this many "
                        "neighbours (1 floods on a big design)")
    p.add_argument("--designs", type=int, default=16, help="designs to generate")
    p.add_argument("--episodes", type=int, default=2000)
    p.add_argument("--assume", action="append", default=[], metavar="NAME",
                   help="an unproven premise this run rests on (e.g. GRH). The "
                        "result is reported CONDITIONAL, never VALID")
    p.add_argument("--algo", default="linear",
                   choices=["linear", "dqn", "ppo", "all"],
                   help="with --task rl: which learner to train. 'all' trains each "
                        "and reports them side by side")
    p.add_argument("--instances", type=int, default=30)
    p.add_argument("--blocks", type=int, default=120,
                   help="blocks to build the regression dataset from")
    p.add_argument("--eps", type=float, default=None,
                   help="DBSCAN neighbourhood radius (default: the 90th-percentile "
                        "k-distance)")
    p.add_argument("--min-pts", type=int, default=3, help="DBSCAN minimum points")
    p.add_argument("--max-pending", type=int, default=40,
                   help="sample the pending set down to this many checks "
                        "(one change can put hundreds in doubt)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--save", help="write the trained model to this path")
    p.add_argument("--epochs", type=int, default=150,
                   help="training epochs for the generative models")
    p.add_argument("--verbose", action="store_true")
    p.set_defaults(func=cmd_learn)

    p = sub.add_parser("serve", help="run the MCP server over stdio")
    p.add_argument("path", nargs="?", default=None,
                   help="the project to serve (required)")
    p.add_argument("--ledger", default=None,
                   help="ledger file (default <path>/.tof/ledger.tof)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("agent", help="perceive, reason, plan, act, reflect, adapt")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--include", action="append", default=[])
    p.add_argument("--define", action="append", default=[])
    p.add_argument("--backend", default="auto", choices=["auto", "slang", "regex"])
    p.add_argument("--change", action="append", default=[],
                   help="a node that changed (default: the first block)")
    p.add_argument("--strategy", default=None,
                   choices=["cheapest", "greedy", "best_first"],
                   help="fix a planning strategy instead of learning one")
    p.add_argument("--budget", type=int, default=None,
                   help="cap the number of checks")
    p.add_argument("--real", action="store_true",
                   help="act with the installed tools instead of a simulated runner")
    p.add_argument("--tools", default=None, metavar="DIR",
                   help="directory holding verilator/iverilog/yosys (e.g. an OSS "
                        "CAD Suite bin)")
    p.add_argument("--mode", default="stages",
                   choices=["stages", "react", "search", "orchestrate"],
                   help="stages: perceive→reason→plan→act→reflect→adapt; "
                        "react: thought/action/observation loop; "
                        "search: test-time scaling; orchestrate: planner/reviewer/executor")
    p.add_argument("--episodes", type=int, default=6,
                   help="runs to let the bandit adapt over")
    p.add_argument("--seed", type=int, default=0)
    p.set_defaults(func=cmd_agent)

    p = sub.add_parser("demo", help="run the bundled SoC walkthrough")
    p.set_defaults(func=cmd_demo)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

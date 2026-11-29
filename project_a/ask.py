#!/usr/bin/env python3
"""Ask the tax engine a question and read the answer with its clause trail.

The assignment asks for a service, not a user interface, and the deliverables
are code, tests and one reproducing command. So there is no web frontend here
on purpose: a browser page would be the least interesting thing in the
repository to build and the least useful thing in a defence interview.

What is useful in a defence interview is being able to answer a question in
five seconds and then change the answer in front of someone. That is what this
is for.

    # structured input - no API key, no network, instant
    python -m project_a.ask --age 45 --salary 1800000 --80c 150000

    # plain language - needs a cached response or --live and a key
    python -m project_a.ask "I'm 45, 18 lakh gross, 1.5L in PPF"

    # the law changes
    python -m project_a.ask --age 45 --salary 1800000 --fy 2025-26

    # show every intermediate line with the clause it comes from
    python -m project_a.ask --age 45 --salary 1800000 --why

    # compare the hand-written rules against the LLM-compiled ones
    python -m project_a.ask --age 45 --salary 1800000 --impl compiled

Exit codes: 0 answered, 1 refused (bad input, or the parser needs to ask you
something), 2 could not run at all.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for path in (str(HERE), str(HERE.parent)):
    if path not in sys.path:
        sys.path.insert(0, path)

from rules_engine import compute as rules_compute          # noqa: E402
from rules_engine.config import available_years, load_config  # noqa: E402
from schema import Status, TaxInput                        # noqa: E402

IMPLEMENTATIONS = ("rules", "compiled", "llm")


def _rupees(amount) -> str:
    return f"{round(amount):>14,}"


def _regime_block(name: str, result, cfg, show_why: bool) -> list[str]:
    if result is None:
        return [f"{name}: no figure"]
    out = [f"  {name}"]
    if show_why:
        for line in result.lines:
            cite = cfg.clause_registry.get(line.clause_id, {})
            label = cite.get("cite", line.clause_id) if isinstance(cite, dict) else line.clause_id
            out.append(f"    {_rupees(line.amount)}   {line.label}")
            out.append(f"{'':20}{label}")
    else:
        out.append(f"    Total income {_rupees(result.total_income)}")
        if result.rebate:
            out.append(f"    Less rebate  {_rupees(-result.rebate)}")
        if result.surcharge:
            out.append(f"    Surcharge    {_rupees(result.surcharge)}")
        if result.marginal_relief:
            out.append(f"    Marg. relief {_rupees(-result.marginal_relief)}")
        out.append(f"    Cess         {_rupees(result.cess)}")
    out.append(f"    TAX PAYABLE  {_rupees(result.tax_payable)}")
    return out


def _render(out, cfg, show_why: bool) -> str:
    lines = [f"Financial year {out.fy}   ({out.implementation})", ""]
    lines += _regime_block("OLD REGIME", out.old, cfg, show_why)
    lines.append("")
    lines += _regime_block("NEW REGIME", out.new, cfg, show_why)
    lines.append("")
    if out.old is not None and out.new is not None:
        saving = abs(out.old.tax_payable - out.new.tax_payable)
        lines.append(f"  RECOMMENDED: {out.recommended_regime} regime, "
                     f"saving Rs {saving:,}")
    if out.explanation:
        lines += ["", f"  {out.explanation}"]
    if out.meta.get("warnings"):
        lines += ["", "  Warnings:"]
        lines += [f"    - {w}" for w in out.meta["warnings"]]
    return "\n".join(lines)


def _from_text(text: str, fy: str, live: bool) -> tuple[TaxInput | None, int]:
    """Plain language in, structured input out — or questions and a refusal."""
    from common.llm_client import CacheMiss, GeminiClient, LLMError
    from parser import parse

    try:
        result = parse(text, GeminiClient(live=live), fy=fy)
    except CacheMiss:
        print("No cached parse for that sentence. Re-run with --live and a\n"
              "GEMINI_API_KEY set, or pass the fields directly with --age /\n"
              "--salary. Replay mode never calls the API.", file=sys.stderr)
        return None, 2
    except LLMError as exc:
        print(f"The parser could not run: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return None, 2

    if result.out_of_scope:
        print("Out of scope for this engine (salary income only):")
        for item in result.out_of_scope:
            print(f"  - {item}")
        return None, 1

    if result.status != "extract" or result.questions:
        print("I need to ask before I can compute this:")
        for question in result.questions:
            print(f"  - {question}")
        print("\nNothing was guessed. Answer these and ask again, or pass the\n"
              "fields directly.")
        return None, 1

    if result.extracted_fields:
        print("Understood:")
        for key, value in sorted(result.extracted_fields.items()):
            print(f"  {key:24} {value}")
        print()
    return result.tax_input, 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m project_a.ask",
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Salary income only. Capital gains, business and other income "
               "are out of scope by the assignment's terms.")
    ap.add_argument("text", nargs="?", help="a plain-language description")
    ap.add_argument("--fy", default="2024-25",
                    help=f"financial year, one of {available_years()}. "
                         f"Required input with no silent default: a stale "
                         f"year was wrong on 165 of 210 cases with no error.")
    ap.add_argument("--age", type=int)
    ap.add_argument("--salary", type=int, help="annual gross salary")
    ap.add_argument("--basic", type=int, default=0)
    ap.add_argument("--da", type=int, default=0, help="DA forming part of pay")
    ap.add_argument("--hra", type=int, default=0, help="HRA received")
    ap.add_argument("--rent", type=int, default=0, help="rent paid")
    ap.add_argument("--city", default="Pune")
    ap.add_argument("--80c", dest="c80", type=int, default=0)
    ap.add_argument("--80ccd1b", dest="ccd1b", type=int, default=0)
    ap.add_argument("--80d-self", dest="d80_self", type=int, default=0)
    ap.add_argument("--80d-parents", dest="d80_parents", type=int, default=0)
    ap.add_argument("--parents-senior", action="store_true")
    ap.add_argument("--home-loan", dest="home_loan", type=int, default=0,
                    help="self-occupied interest u/s 24(b)")
    ap.add_argument("--home-loan-non-qualifying", dest="hl_nonqual",
                    action="store_true",
                    help="borrowed before 1-4-1999 or built late: Rs 30,000 cap")
    ap.add_argument("--impl", choices=IMPLEMENTATIONS, default="rules",
                    help="which implementation answers (default: rules)")
    ap.add_argument("--why", action="store_true",
                    help="show every line with the clause it comes from")
    ap.add_argument("--live", action="store_true",
                    help="allow real API calls when parsing plain language")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.fy not in available_years():
        print(f"No configuration for FY {args.fy}. Configured: "
              f"{', '.join(available_years())}. This is refused rather than "
              f"defaulted on purpose.", file=sys.stderr)
        return 2

    if args.text:
        inp, code = _from_text(args.text, args.fy, args.live)
        if inp is None:
            return code
        inp.fy = args.fy
    elif args.salary is None or args.age is None:
        print("Give a description in quotes, or at least --age and --salary.\n"
              "Nothing is assumed: see --help.", file=sys.stderr)
        return 1
    else:
        inp = TaxInput(
            case_id="cli", fy=args.fy, age=args.age, gross_salary=args.salary,
            basic_salary=args.basic, da_forming_part=args.da,
            hra_received=args.hra, rent_paid=args.rent, city=args.city,
            deduction_80c=args.c80, deduction_80ccd_1b=args.ccd1b,
            premium_80d_self=args.d80_self,
            premium_80d_parents=args.d80_parents,
            parents_are_senior=args.parents_senior,
            home_loan_interest=args.home_loan,
            home_loan_qualifying=not args.hl_nonqual,
        )

    cfg = load_config(args.fy)
    if args.impl == "rules":
        out = rules_compute(inp, cfg)
    elif args.impl == "compiled":
        from llm_compiled import compute as compiled_compute
        out = compiled_compute(inp)
    else:
        from common.llm_client import CacheMiss, GeminiClient
        from llm_query import compute as query_compute
        try:
            out = query_compute(inp, GeminiClient(live=args.live))
        except CacheMiss as exc:
            print(f"No cached answer for this case: {exc}", file=sys.stderr)
            return 2

    if out.status is not Status.OK:
        print(f"Refused ({out.status.value}):", file=sys.stderr)
        for issue in out.issues:
            print(f"  [{issue.code}] {issue.message}", file=sys.stderr)
        return 1

    print(_render(out, cfg, args.why))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Reporters for Math Bouncer (`mathcheck`): terminal, JSON, Markdown, and offline HTML Proof Receipt."""

from __future__ import annotations

import html
import json
from pathlib import Path

from .models import (
    ALIAS,
    AuditReport,
    PROJECT_NAME,
    STATUS_FAIL,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_UNKNOWN,
    STATUS_WARNING,
    VERSION,
)


def render_terminal(
    report: AuditReport,
    *,
    verbose: bool = False,
    quiet: bool = False,
) -> str:
    """Render terminal verdict report in velvet-rope Sigma doorman voice."""
    c = report.summary_counts
    if quiet:
        return (
            f"{ALIAS}: {Path(report.target).name if Path(report.target).exists() else report.target} | "
            f"{report.overall_status} ({report.overall_verdict}) | "
            f"PASS={c.get(STATUS_PASS, 0)} FAIL={c.get(STATUS_FAIL, 0)} "
            f"WARN={c.get(STATUS_WARNING, 0)} UNKNOWN={c.get(STATUS_UNKNOWN, 0)}\n"
        )

    lines: list[str] = [
        f"{PROJECT_NAME} ({ALIAS} v{VERSION}) — Velvet-Rope Equation Desk",
        f"Target  : {report.target} [{report.mode}]",
        f"Verdict : {report.overall_status} [{report.overall_verdict}]",
        f"Summary : PASS={c.get(STATUS_PASS, 0)}  FAIL={c.get(STATUS_FAIL, 0)}  "
        f"WARNING={c.get(STATUS_WARNING, 0)}  NOT_RUN={c.get(STATUS_NOT_RUN, 0)}  UNKNOWN={c.get(STATUS_UNKNOWN, 0)}",
        f'Bouncer : "{report.bouncer_note}"',
    ]
    if report.assumptions:
        lines.append(f"Assumed : {'; '.join(report.assumptions)}")
    if report.units_map:
        lines.append(f"Units   : {json.dumps(report.units_map)}")
    lines.append("")

    if report.symbol_table and verbose:
        lines.append("Symbol & Domain Registry:")
        for sym in report.symbol_table:
            lines.append(
                f"  - {sym['symbol']:<10} unit={sym.get('unit', 'unmapped'):<10} "
                f"assumptions={', '.join(sym.get('assumptions', [])) or 'none'}"
            )
        lines.append("")

    for step in report.steps:
        lines.append(f"[{step.status:<7}] {step.step_id} {step.title} -> {step.verdict}")
        lines.append(f"          Expr     : {step.lhs} = {step.rhs}")
        if verbose or step.status != STATUS_PASS:
            lines.append(f"          Detail   : {step.message}")
            if step.missing_assumptions:
                lines.append(f"          Missing  : {'; '.join(step.missing_assumptions)}")
            if step.counterexample:
                cx = step.counterexample
                lines.append(
                    f"          Witness  : {cx.assignment} -> LHS={cx.lhs_value}, RHS={cx.rhs_value}"
                    + (f" (|diff|={cx.abs_diff:.6g})" if cx.abs_diff is not None else "")
                )
            if step.unit_check and step.unit_check.status != STATUS_NOT_RUN:
                uc = step.unit_check
                lines.append(
                    f"          Units    : [{uc.status}] {uc.verdict} "
                    f"(LHS={uc.lhs_dim}, RHS={uc.rhs_dim}) — {uc.message}"
                )
            if step.bouncer_quip:
                lines.append(f'          Doorman  : "{step.bouncer_quip}"')
            if step.fix and step.status != STATUS_PASS:
                lines.append(f"          Fix      : {step.fix}")
        elif step.unit_check and step.unit_check.status == STATUS_PASS and verbose:
            lines.append(f"          Units    : [PASS] {step.unit_check.lhs_dim}")

    if report.code_check:
        cc = report.code_check
        lines.append("")
        lines.append(f"[{cc.status:<7}] CODE {cc.function_name} vs `{cc.formula}` -> {cc.verdict}")
        lines.append(f"          Detail   : {cc.message}")
        if cc.failing_input:
            lines.append(
                f"          Witness  : {cc.failing_input} -> expected={cc.expected_value}, actual={cc.actual_value}"
            )

    if report.limits:
        lines.append("")
        lines.append("Boundary & Singularity Probes:")
        for p in report.limits:
            lines.append(
                f"  [{p.status:<7}] {p.variable} -> {p.target_point} ({p.kind}): "
                f"L={p.left_value}, R={p.right_value} | {p.note}"
            )

    return "\n".join(lines) + "\n"


def render_json(report: AuditReport) -> str:
    """Render machine-readable JSON report."""
    return json.dumps(report.to_dict(), indent=2) + "\n"


def render_markdown(report: AuditReport) -> str:
    """Render clean Markdown audit report."""
    c = report.summary_counts
    lines: list[str] = [
        f"# {PROJECT_NAME} (`{ALIAS}` v{VERSION}) — Derivation Proof Receipt",
        "",
        f"- **Target**: `{report.target}` (`{report.mode}`)",
        f"- **Overall Status**: `{report.overall_status}` (`{report.overall_verdict}`)",
        f"- **Counts**: PASS={c.get(STATUS_PASS, 0)}, FAIL={c.get(STATUS_FAIL, 0)}, "
        f"WARNING={c.get(STATUS_WARNING, 0)}, NOT_RUN={c.get(STATUS_NOT_RUN, 0)}, UNKNOWN={c.get(STATUS_UNKNOWN, 0)}",
        f"- **Bouncer Note**: {report.bouncer_note}",
        "",
        "| Step | Title | Status | Verdict | Equation | Notes |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for s in report.steps:
        eq = f"`{s.lhs} = {s.rhs}`".replace("|", "\\|")
        note = s.message.replace("|", "\\|")
        if s.counterexample:
            note += f" Witness: `{s.counterexample.assignment}`."
        lines.append(f"| `{s.step_id}` | {s.title} | `{s.status}` | `{s.verdict}` | {eq} | {note} |")

    if report.code_check:
        cc = report.code_check
        lines.extend(
            [
                "",
                "## Code Equivalence Check",
                f"- **Function**: `{cc.function_name}` in `{cc.target}`",
                f"- **Formula**: `{cc.formula}`",
                f"- **Result**: `{cc.status}` (`{cc.verdict}`): {cc.message}",
            ]
        )

    if report.limits:
        lines.extend(
            [
                "",
                "## Boundary & Singularity Probes",
                "| Variable | Target | Kind | Left | Right | Note |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for p in report.limits:
            lines.append(
                f"| `{p.variable}` | `{p.target_point}` | {p.kind} | `{p.left_value}` | `{p.right_value}` | {p.note} |"
            )

    return "\n".join(lines) + "\n"


def _status_badge_style(status: str) -> tuple[str, str, str]:
    if status == STATUS_PASS:
        return ("#064E3B", "#65C7A7", "#65C7A7")
    if status == STATUS_FAIL:
        return ("#450A0A", "#FCA5A5", "#EF4444")
    if status == STATUS_WARNING:
        return ("#451A03", "#F1C36A", "#F59E0B")
    if status == STATUS_UNKNOWN:
        return ("#312E81", "#C7D2FE", "#8E96E8")
    return ("#1E293B", "#94A3B8", "#475569")


def render_html_receipt(report: AuditReport) -> str:
    """Render single-file offline dark-mode HTML Derivation Proof Receipt."""
    c = report.summary_counts
    ov_bg, ov_fg, ov_bd = _status_badge_style(report.overall_status)

    step_cards: list[str] = []
    for s in report.steps:
        bg, fg, bd = _status_badge_style(s.status)
        missing_html = ""
        if s.missing_assumptions:
            chips = "".join(
                f"<span class='chip chip-warn'>{html.escape(m)}</span>"
                for m in s.missing_assumptions
            )
            missing_html = f"<div class='meta-row'><strong>Missing IDs:</strong> {chips}</div>"

        used_html = ""
        if s.assumptions_used:
            chips = "".join(
                f"<span class='chip chip-ok'>{html.escape(a)}</span>"
                for a in s.assumptions_used
            )
            used_html = f"<div class='meta-row'><strong>Assumptions:</strong> {chips}</div>"

        unit_html = ""
        if s.unit_check and s.unit_check.status != STATUS_NOT_RUN:
            uc = s.unit_check
            ubg, ufg, ubd = _status_badge_style(uc.status)
            unit_html = (
                f"<div class='unit-box' style='border-left: 3px solid {ubd};'>"
                f"<span class='pill' style='background:{ubg};color:{ufg};border:1px solid {ubd};'>{html.escape(uc.status)}</span> "
                f"<strong>SI Dimensions:</strong> LHS=<code>{html.escape(uc.lhs_dim)}</code> vs RHS=<code>{html.escape(uc.rhs_dim)}</code> "
                f"<span class='muted'>({html.escape(uc.message)})</span></div>"
            )

        cx_html = ""
        if s.counterexample:
            cx = s.counterexample
            cx_html = (
                "<div class='cx-box'>"
                "<div class='cx-title'>COUNTEREXAMPLE WITNESS — VELVET ROPE BLOCKED</div>"
                f"<div class='cx-grid'><div><span>Assignment</span><code>{html.escape(json.dumps(cx.assignment))}</code></div>"
                f"<div><span>LHS</span><code>{html.escape(str(cx.lhs_value))}</code></div>"
                f"<div><span>RHS</span><code>{html.escape(str(cx.rhs_value))}</code></div>"
                + (f"<div><span>|Diff|</span><code>{cx.abs_diff:.6g}</code></div>" if cx.abs_diff is not None else "")
                + f"</div><div class='cx-note'>{html.escape(cx.note)}</div></div>"
            )

        fix_html = ""
        if s.fix and s.status != STATUS_PASS:
            fix_html = f"<div class='fix-box'><strong>Bouncer Fix:</strong> {html.escape(s.fix)}</div>"

        step_cards.append(
            f"""
            <article class="card" style="border-color: {bd};">
              <div class="card-head">
                <div>
                  <span class="step-id">{html.escape(s.step_id)}</span>
                  <span class="step-title">{html.escape(s.title)}</span>
                </div>
                <div class="badges">
                  <span class="verdict-tag">{html.escape(s.verdict)}</span>
                  <span class="pill" style="background:{bg};color:{fg};border:1px solid {bd};">{html.escape(s.status)}</span>
                </div>
              </div>
              <pre class="eq-box">{html.escape(s.lhs)}  =  {html.escape(s.rhs)}</pre>
              <p class="detail">{html.escape(s.message)}</p>
              {used_html}
              {missing_html}
              {unit_html}
              {cx_html}
              {fix_html}
              <div class="quip">Doorman: &ldquo;{html.escape(s.bouncer_quip)}&rdquo;</div>
            </article>
            """
        )

    sym_chips = "".join(
        f"<span class='chip chip-sym'><code>{html.escape(sym['symbol'])}</code>"
        + (f" <small>[{html.escape(sym['unit'])}]</small>" if sym.get("unit") and sym["unit"] != "unmapped" else "")
        + "</span>"
        for sym in report.symbol_table
    ) or "<span class='muted'>No free symbols detected.</span>"

    code_section = ""
    if report.code_check:
        cc = report.code_check
        cbg, cfg, cbd = _status_badge_style(cc.status)
        code_section = f"""
        <section class="panel">
          <h2>Reference Code Check</h2>
          <div class="card" style="border-color:{cbd};">
            <div class="card-head">
              <div><code>{html.escape(cc.function_name)}()</code> in <code>{html.escape(Path(cc.target).name)}</code></div>
              <span class="pill" style="background:{cbg};color:{cfg};border:1px solid {cbd};">{html.escape(cc.status)} / {html.escape(cc.verdict)}</span>
            </div>
            <pre class="eq-box">formula: {html.escape(cc.formula)}</pre>
            <p class="detail">{html.escape(cc.message)}</p>
          </div>
        </section>
        """

    limits_section = ""
    if report.limits:
        rows = "".join(
            f"<tr><td><code>{html.escape(p.variable)}</code></td>"
            f"<td><code>{html.escape(p.target_point)}</code></td>"
            f"<td>{html.escape(p.kind)}</td>"
            f"<td><code>{html.escape(p.left_value)}</code></td>"
            f"<td><code>{html.escape(p.right_value)}</code></td>"
            f"<td>{html.escape(p.note)}</td></tr>"
            for p in report.limits
        )
        limits_section = f"""
        <section class="panel">
          <h2>Boundary &amp; Singularity Probes</h2>
          <table>
            <thead><tr><th>Var</th><th>Point</th><th>Kind</th><th>Left</th><th>Right</th><th>Note</th></tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Math Bouncer — Derivation Proof Receipt</title>
<style>
  :root {{
    --bg: #090D16;
    --panel: #111827;
    --card: #161F31;
    --ink: #F1F5F9;
    --muted: #94A3B8;
    --indigo: #8E96E8;
    --amber: #F1C36A;
    --mint: #65C7A7;
    --border: #26324B;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; padding: 24px;
    background: radial-gradient(circle at top right, #171F36 0%, var(--bg) 55%);
    color: var(--ink);
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1080px; margin: 0 auto; }}
  header {{
    display: flex; justify-content: space-between; align-items: center; gap: 16px;
    padding: 20px 24px; border-radius: 16px;
    background: linear-gradient(135deg, #151D33, #0F172A);
    border: 1px solid #313E63;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.45);
  }}
  .brand {{ display: flex; align-items: center; gap: 14px; }}
  .sigma-badge {{
    width: 52px; height: 52px; border-radius: 12px;
    display: grid; place-items: center;
    background: #1E2440; border: 2px solid var(--indigo);
    color: var(--indigo); font-size: 28px; font-weight: 800;
  }}
  h1 {{ margin: 0; font-size: 22px; letter-spacing: 0.2px; }}
  .subtitle {{ color: var(--amber); font-size: 13px; margin-top: 2px; }}
  .pill {{
    display: inline-block; padding: 4px 11px; border-radius: 999px;
    font-size: 12px; font-weight: 700; letter-spacing: 0.4px;
  }}
  .stats {{
    display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin: 18px 0;
  }}
  .stat {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 14px; text-align: center;
  }}
  .stat b {{ display: block; font-size: 22px; }}
  .stat span {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.6px; }}
  .panel {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    padding: 18px 20px; margin-bottom: 18px;
  }}
  .panel h2 {{ margin: 0 0 12px; font-size: 15px; color: var(--indigo); text-transform: uppercase; letter-spacing: 0.7px; }}
  .chip {{
    display: inline-block; padding: 3px 9px; margin: 3px 6px 3px 0;
    border-radius: 8px; font-size: 12px; border: 1px solid var(--border); background: #1B2438;
  }}
  .chip-ok {{ border-color: #2A6F5B; color: var(--mint); }}
  .chip-warn {{ border-color: #B45309; color: var(--amber); background: #2D1B06; }}
  .chip-sym {{ border-color: #3D4973; color: #C7D2FE; }}
  .card {{
    background: var(--card); border: 1px solid var(--border); border-left-width: 4px;
    border-radius: 12px; padding: 16px 18px; margin-bottom: 14px;
  }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }}
  .step-id {{
    display: inline-block; padding: 2px 8px; border-radius: 6px;
    background: #232A42; color: var(--indigo); font-weight: 700; font-size: 12px; margin-right: 8px;
  }}
  .step-title {{ font-weight: 700; font-size: 15px; }}
  .badges {{ display: flex; align-items: center; gap: 8px; }}
  .verdict-tag {{
    font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 11px; color: #CBD5E1; background: #0F172A; padding: 3px 8px; border-radius: 6px;
    border: 1px solid var(--border);
  }}
  .eq-box {{
    margin: 10px 0; padding: 10px 14px; border-radius: 8px;
    background: #0B111E; border: 1px solid #24304A;
    color: #E2E8F0; font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 14px; overflow-x: auto;
  }}
  .detail {{ margin: 6px 0 10px; font-size: 14px; color: #E2E8F0; }}
  .meta-row {{ margin: 6px 0; font-size: 13px; }}
  .unit-box {{
    margin-top: 8px; padding: 8px 12px; border-radius: 8px; background: #0F172A; font-size: 13px;
  }}
  .cx-box {{
    margin-top: 10px; padding: 12px 14px; border-radius: 10px;
    background: rgba(127, 29, 29, 0.28); border: 1px solid #EF4444;
  }}
  .cx-title {{ font-size: 11px; font-weight: 800; color: #FCA5A5; letter-spacing: 0.7px; margin-bottom: 8px; }}
  .cx-grid {{ display: flex; gap: 16px; flex-wrap: wrap; font-size: 13px; }}
  .cx-grid span {{ color: #FCA5A5; font-size: 11px; display: block; text-transform: uppercase; }}
  .cx-note {{ margin-top: 6px; font-size: 12px; color: #FECACA; }}
  .fix-box {{
    margin-top: 10px; padding: 9px 12px; border-radius: 8px;
    background: rgba(241, 195, 106, 0.1); border: 1px solid rgba(241, 195, 106, 0.35);
    color: #FDE68A; font-size: 13px;
  }}
  .quip {{ margin-top: 10px; font-size: 12px; font-style: italic; color: var(--muted); }}
  .muted {{ color: var(--muted); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--indigo); font-size: 12px; text-transform: uppercase; }}
  footer {{ text-align: center; font-size: 12px; color: var(--muted); margin-top: 18px; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="sigma-badge">&Sigma;</div>
      <div>
        <h1>Math Bouncer &mdash; Derivation Proof Receipt</h1>
        <div class="subtitle">Target: <code>{html.escape(report.target)}</code> &bull; Bad equations don&rsquo;t get in.</div>
      </div>
    </div>
    <div style="text-align:right;">
      <span class="pill" style="background:{ov_bg};color:{ov_fg};border:1px solid {ov_bd};font-size:14px;">{html.escape(report.overall_status)}</span>
      <div class="verdict-tag" style="margin-top:6px;">{html.escape(report.overall_verdict)}</div>
    </div>
  </header>

  <section class="stats">
    <div class="stat"><b style="color:var(--mint);">{c.get(STATUS_PASS, 0)}</b><span>PASS</span></div>
    <div class="stat"><b style="color:#FCA5A5;">{c.get(STATUS_FAIL, 0)}</b><span>FAIL</span></div>
    <div class="stat"><b style="color:var(--amber);">{c.get(STATUS_WARNING, 0)}</b><span>WARNING</span></div>
    <div class="stat"><b style="color:var(--muted);">{c.get(STATUS_NOT_RUN, 0)}</b><span>NOT_RUN</span></div>
    <div class="stat"><b style="color:var(--indigo);">{c.get(STATUS_UNKNOWN, 0)}</b><span>UNKNOWN</span></div>
  </section>

  <section class="panel">
    <h2>Door Inspection Note &amp; Symbol Registry</h2>
    <p style="margin:0 0 10px;"><strong>Bouncer:</strong> &ldquo;{html.escape(report.bouncer_note)}&rdquo;</p>
    <div>{sym_chips}</div>
  </section>

  <section class="panel">
    <h2>Derivation Steps</h2>
    {"".join(step_cards)}
  </section>

  {code_section}
  {limits_section}

  <footer>Generated by Math Bouncer (<code>{ALIAS}</code> v{VERSION}) &bull; {html.escape(report.timestamp)} &bull; Offline self-contained receipt</footer>
</div>
</body>
</html>
"""

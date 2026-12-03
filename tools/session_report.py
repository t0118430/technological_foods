#!/usr/bin/env python3
"""
Claude Code Session Report Generator
=====================================
Scans Claude Code session history from the past N days, extracts messages
related to hydroponics and electronics, and produces a progress report.

Usage:
    python session_report.py [--days 30] [--output report.md]
"""

import json
import os
import re
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections import defaultdict


# ── Keywords for topic matching ──────────────────────────────────────────────

HYDRO_KEYWORDS = [
    r"\bhydropon",    r"\blettuce",      r"\brosso",        r"\bcurly",
    r"\barugula",     r"\bbasil",        r"\bmint\b",       r"\btomato",
    r"\bcrop",        r"\bharvest",      r"\bgermina",      r"\bseedling",
    r"\btransplant",  r"\bvegetative",   r"\bflowering",    r"\bfruiting",
    r"\bmaturity",    r"\bgrowth.stage", r"\bnutrient",     r"\bph\b",
    r"\bec\b",        r"\bppm\b",        r"\bvpd\b",        r"\bhumidity",
    r"\btemperature", r"\blight.level",  r"\bgrow",         r"\bplant",
    r"\bvariet",      r"\bzone\b",       r"\bsensor.read",  r"\bcalibrat",
    r"\breservoir",   r"\bwater.temp",   r"\bfertiliz",
]

ELECTRONICS_KEYWORDS = [
    r"\barduino",     r"\besp32",        r"\besp8266",      r"\braspberry",
    r"\bsensor\b",   r"\bdht\w*",       r"\bi2c\b",        r"\bspi\b",
    r"\buart\b",     r"\bserial\b",     r"\bgpio\b",       r"\bpwm\b",
    r"\bwifi\b",     r"\bmqtt\b",       r"\binflux",       r"\bfirmware",
    r"\bflash",      r"\bbaud",         r"\bmicrocontrol",  r"\bpcb\b",
    r"\bcircuit",    r"\bwiring",       r"\bvoltage",       r"\bcurrent\b",
    r"\bamp\b",      r"\bresist",       r"\bcapacit",       r"\bled\b",
    r"\brelay\b",    r"\bmotor\b",      r"\bpump\b",        r"\bsolenoid",
    r"\banalog",     r"\bdigital.pin",  r"\bplatformio",    r"\bota\b",
]

INFRA_KEYWORDS = [
    r"\bdocker",      r"\bgrafana",      r"\binfluxdb",     r"\bnode.red",
    r"\bpostgres",    r"\bsqlite",       r"\bnginx",        r"\bapi.endpoint",
    r"\bntfy\b",      r"\bnotificat",    r"\balert",        r"\bdeploy",
    r"\bci.?cd",      r"\bgithub.action", r"\bsonar",       r"\bpipeline",
    r"\braspberry.pi.server", r"\bubuntu.server",
]

HYDRO_RE   = re.compile("|".join(HYDRO_KEYWORDS),   re.IGNORECASE)
ELEC_RE    = re.compile("|".join(ELECTRONICS_KEYWORDS), re.IGNORECASE)
INFRA_RE   = re.compile("|".join(INFRA_KEYWORDS),    re.IGNORECASE)


# ── Claude Code paths ────────────────────────────────────────────────────────

def get_claude_dir():
    return Path(os.path.expanduser("~")) / ".claude"


def get_all_project_dirs():
    """Return all project directories under ~/.claude/projects/"""
    projects_dir = get_claude_dir() / "projects"
    if not projects_dir.exists():
        return []
    return [d for d in projects_dir.iterdir() if d.is_dir()]


# ── Parsing ──────────────────────────────────────────────────────────────────

def extract_text_from_content(content):
    """Extract plain text from a message content field (str or list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif block.get("type") == "tool_result":
                    # Recurse into tool_result content
                    inner = block.get("content", "")
                    parts.append(extract_text_from_content(inner))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content)


def parse_timestamp(ts):
    """Parse ISO timestamp or epoch ms into datetime."""
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
    if isinstance(ts, str):
        # Handle ISO format
        ts = ts.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(ts)
        except ValueError:
            return None
    return None


def load_session(jsonl_path, cutoff_dt):
    """
    Load a session JSONL and return structured messages if the session
    falls within our date range.
    """
    messages = []
    session_meta = {
        "id": jsonl_path.stem,
        "project": "",
        "branch": "",
        "slug": "",
        "first_ts": None,
        "last_ts": None,
    }

    try:
        with open(jsonl_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue

                msg_type = obj.get("type", "")
                if msg_type not in ("user", "assistant"):
                    continue

                ts = parse_timestamp(obj.get("timestamp"))
                if ts is None:
                    continue

                # Track session time range
                if session_meta["first_ts"] is None or ts < session_meta["first_ts"]:
                    session_meta["first_ts"] = ts
                if session_meta["last_ts"] is None or ts > session_meta["last_ts"]:
                    session_meta["last_ts"] = ts

                # Capture metadata from first message
                if not session_meta["project"]:
                    session_meta["project"] = obj.get("cwd", "")
                if not session_meta["branch"]:
                    session_meta["branch"] = obj.get("gitBranch", "")
                if not session_meta["slug"]:
                    session_meta["slug"] = obj.get("slug", "")

                # Extract text content
                msg = obj.get("message", {})
                if isinstance(msg, dict):
                    content = msg.get("content", "")
                else:
                    content = str(msg)

                text = extract_text_from_content(content)
                if text.strip():
                    messages.append({
                        "type": msg_type,
                        "timestamp": ts,
                        "text": text,
                    })
    except Exception as e:
        return None, None

    # Filter: skip sessions entirely outside cutoff
    if session_meta["last_ts"] is None or session_meta["last_ts"] < cutoff_dt:
        return None, None

    return session_meta, messages


def classify_text(text):
    """Return set of topic tags found in the text."""
    tags = set()
    if HYDRO_RE.search(text):
        tags.add("hydroponics")
    if ELEC_RE.search(text):
        tags.add("electronics")
    if INFRA_RE.search(text):
        tags.add("infrastructure")
    return tags


def is_tool_output(text):
    """Heuristic: detect if text is raw tool output rather than a human/assistant message."""
    lines = text.strip().splitlines()
    if not lines:
        return True
    first = lines[0].strip()
    # Lines starting with line numbers (Read tool output)
    if re.match(r'^\d+→', first) or re.match(r'^\s+\d+→', first):
        return True
    # Code-like starts
    if first.startswith(('import ', 'from ', '#include', 'def ', 'class ', '{', '[')):
        return True
    # Command output patterns
    if first.startswith(('Exit code', 'NAME ', 'CONTAINER', 'ts=', 'C:\\', '/c/')):
        return True
    # Pure file listings
    if all(re.match(r'^[\w./-]+/?$', l.strip()) for l in lines[:5] if l.strip()):
        return True
    # Large blocks of structured text (reports, analysis) — likely assistant output echoed back
    if len(lines) > 20 and any(l.strip().startswith('##') for l in lines[:10]):
        return True
    return False


def is_system_or_tool_message(text):
    """Detect messages that are tool results, system feedback, or automated output."""
    t = text.strip()
    if not t:
        return True
    # Tool result patterns
    tool_patterns = [
        r"^<tool_use_error>",
        r"^File created successfully",
        r"^The file .* has been updated",
        r"^Updated task #",
        r"^Exit code \d+",
        r"^=+ test session starts =+",
        r"^PASSED",
        r"^FAILED",
        r"^No files found",
        r"^Python \d+\.\d+",
        r"^Types: \{",
        r"^<ide_",
        r"^<command-name>",
        r"^Tool ran without output",
    ]
    for pat in tool_patterns:
        if re.match(pat, t):
            return True
    return False


def clean_user_message(text):
    """Clean a user message for report inclusion."""
    clean = text.strip()
    # Remove system-reminder tags
    clean = re.sub(r"<system-reminder>.*?</system-reminder>", "", clean, flags=re.DOTALL)
    # Remove plan/implementation boilerplate — keep only the title/context
    plan_match = re.match(r"Implement the following plan:\s*\n+#\s*(.*?)(?:\n|$)", clean, re.DOTALL)
    if plan_match:
        clean = f"[Plan implementation: {plan_match.group(1).strip()}]"
    # Remove pasted text markers
    clean = re.sub(r"\[Pasted text #\d+ \+\d+ lines\]", "[pasted content]", clean)
    # Remove [Request interrupted by user...] lines
    clean = re.sub(r"\[Request interrupted by user.*?\]", "", clean)
    # Remove XML-like tags (ide markers, etc.)
    clean = re.sub(r"<[a-z_]+>.*?</[a-z_]+>", "", clean, flags=re.DOTALL)
    return clean.strip()


def summarize_session(messages, max_user_msgs=8):
    """
    Build a brief summary of the session from user messages (what was asked)
    and key assistant conclusions.
    """
    user_msgs = [m for m in messages if m["type"] == "user"]
    asst_msgs = [m for m in messages if m["type"] == "assistant"]

    # Take first N user messages that are actual human prompts (not tool output)
    user_summary = []
    for m in user_msgs:
        if len(user_summary) >= max_user_msgs:
            break
        raw = m["text"]
        if is_system_or_tool_message(raw):
            continue
        clean = clean_user_message(raw)
        if not clean or len(clean) < 10 or is_tool_output(clean):
            continue
        # Truncate long messages
        if len(clean) > 200:
            clean = clean[:200] + "..."
        user_summary.append(clean)

    # Extract the last assistant text as the "conclusion"
    conclusion = ""
    for m in reversed(asst_msgs):
        clean = m["text"].strip()
        clean = re.sub(r"<system-reminder>.*?</system-reminder>", "", clean, flags=re.DOTALL)
        if is_tool_output(clean):
            continue
        if len(clean) > 50:
            conclusion = clean[:300] + ("..." if len(clean) > 300 else "")
            break

    return user_summary, conclusion


# ── Global history (for project-less quick context) ──────────────────────────

def load_global_history(cutoff_dt):
    """Load the global history.jsonl to get session -> first user prompt mapping."""
    history_path = get_claude_dir() / "history.jsonl"
    if not history_path.exists():
        return {}

    sessions = {}
    with open(history_path, "r", encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = obj.get("timestamp", 0)
            dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
            if dt < cutoff_dt:
                continue
            sid = obj.get("sessionId", "")
            display = obj.get("display", "")
            project = obj.get("project", "")
            if sid not in sessions:
                sessions[sid] = {
                    "first_prompt": display,
                    "project": project,
                    "msg_count": 0,
                    "first_ts": dt,
                    "last_ts": dt,
                }
            sessions[sid]["msg_count"] += 1
            if dt > sessions[sid]["last_ts"]:
                sessions[sid]["last_ts"] = dt
    return sessions


# ── Report generation ────────────────────────────────────────────────────────

def generate_report(days=30, output_path=None):
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)

    print(f"Scanning Claude Code sessions from the last {days} days...")
    print(f"Cutoff: {cutoff_dt.strftime('%Y-%m-%d %H:%M UTC')}")

    # 1) Load global history for quick lookup
    global_history = load_global_history(cutoff_dt)
    print(f"Found {len(global_history)} sessions in global history since cutoff")

    # 2) Scan all project directories for session JSONL files
    project_dirs = get_all_project_dirs()
    print(f"Scanning {len(project_dirs)} project directories...")

    all_sessions = []

    for proj_dir in project_dirs:
        jsonl_files = list(proj_dir.glob("*.jsonl"))
        for jf in jsonl_files:
            meta, messages = load_session(jf, cutoff_dt)
            if meta is None:
                continue

            # Classify all messages combined
            all_text = " ".join(m["text"] for m in messages)
            topics = classify_text(all_text)

            # Only keep sessions relevant to hydroponics or electronics
            if not topics.intersection({"hydroponics", "electronics", "infrastructure"}):
                continue

            user_summary, conclusion = summarize_session(messages)

            # Enrich from global history
            gh = global_history.get(meta["id"], {})

            all_sessions.append({
                "meta": meta,
                "topics": topics,
                "user_summary": user_summary,
                "conclusion": conclusion,
                "message_count": len(messages),
                "global_first_prompt": gh.get("first_prompt", ""),
                "project_name": proj_dir.name,
            })

    # Sort by date descending
    all_sessions.sort(key=lambda s: s["meta"]["last_ts"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    print(f"Found {len(all_sessions)} relevant sessions\n")

    # 3) Build the report
    report = []
    report.append(f"# Claude Code Session Report — Hydroponics & Electronics")
    report.append(f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    report.append(f"**Period:** Last {days} days (since {cutoff_dt.strftime('%Y-%m-%d')})")
    report.append(f"**Relevant sessions found:** {len(all_sessions)}")
    report.append("")

    # ── High-level summary ───────────────────────────────────────────────
    topic_counts = defaultdict(int)
    branches_seen = set()
    for s in all_sessions:
        for t in s["topics"]:
            topic_counts[t] += 1
        if s["meta"]["branch"]:
            branches_seen.add(s["meta"]["branch"])

    report.append("## Overview")
    report.append("")
    report.append("| Topic | Sessions |")
    report.append("|-------|----------|")
    for topic, count in sorted(topic_counts.items(), key=lambda x: -x[1]):
        report.append(f"| {topic.title()} | {count} |")
    report.append("")

    if branches_seen:
        report.append(f"**Git branches touched:** {', '.join(sorted(branches_seen))}")
        report.append("")

    # ── Timeline grouped by week ─────────────────────────────────────────
    report.append("## Timeline")
    report.append("")

    weekly = defaultdict(list)
    for s in all_sessions:
        ts = s["meta"]["last_ts"]
        week_start = (ts - timedelta(days=ts.weekday())).strftime("%Y-%m-%d")
        weekly[week_start].append(s)

    for week, sessions in sorted(weekly.items(), reverse=True):
        week_end = (datetime.strptime(week, "%Y-%m-%d") + timedelta(days=6)).strftime("%Y-%m-%d")
        report.append(f"### Week of {week} to {week_end}")
        report.append("")

        for s in sessions:
            ts = s["meta"]["last_ts"].strftime("%Y-%m-%d %H:%M")
            topics_str = ", ".join(sorted(s["topics"]))
            branch = s["meta"]["branch"] or "—"
            project = s["project_name"]

            # Session header
            first_prompt = s["global_first_prompt"] or (s["user_summary"][0] if s["user_summary"] else "—")
            if len(first_prompt) > 100:
                first_prompt = first_prompt[:100] + "..."
            report.append(f"**{ts}** | `{branch}` | [{topics_str}]")
            report.append(f"> {first_prompt}")
            report.append("")

            # Key user queries (compact, skip long multi-line entries)
            compact_msgs = []
            for msg in s["user_summary"][1:]:  # skip first (already shown as header)
                # Skip entries that are multi-line reports/analysis
                if msg.count("\n") > 3 or len(msg) > 200:
                    short = msg.split("\n")[0][:120]
                    if len(short) > 20:
                        compact_msgs.append(short + "...")
                else:
                    compact_msgs.append(msg)
            if compact_msgs:
                report.append("<details><summary>Session dialog trail</summary>")
                report.append("")
                for i, msg in enumerate(compact_msgs, 1):
                    report.append(f"{i}. {msg}")
                report.append("")
                report.append("</details>")
                report.append("")

    # ── Current State Assessment ─────────────────────────────────────────
    report.append("## Current State Assessment")
    report.append("")
    report.append("*Synthesized from the most recent relevant sessions.*")
    report.append("")

    # Collect unique user intents per topic (deduplicated, cleaned)
    recent_intents = defaultdict(list)
    for s in all_sessions[:20]:  # last 20 relevant sessions
        first_prompt = s["global_first_prompt"] or (s["user_summary"][0] if s["user_summary"] else "")
        if not first_prompt or len(first_prompt) < 15:
            continue
        # Clean up the prompt
        prompt_clean = re.sub(r"\[pasted content\]", "", first_prompt).strip()
        if is_tool_output(prompt_clean) or len(prompt_clean) < 15:
            continue
        if len(prompt_clean) > 120:
            prompt_clean = prompt_clean[:120] + "..."
        tags = classify_text(first_prompt + " " + " ".join(s["user_summary"][:3]))
        date_str = s["meta"]["last_ts"].strftime("%m/%d")
        branch = s["meta"]["branch"] or "?"
        entry = f"({date_str}, `{branch}`) {prompt_clean}"
        for t in tags:
            recent_intents[t].append(entry)

    for topic, label in [("hydroponics", "Hydroponics / Crop Management"),
                          ("electronics", "Electronics / Hardware"),
                          ("infrastructure", "Infrastructure / DevOps")]:
        entries = recent_intents.get(topic, [])
        if not entries:
            continue
        report.append(f"### {label}")
        report.append("")
        seen_clean = set()
        for entry in entries:
            # Deduplicate by content after the date prefix
            content_part = entry.split(") ", 1)[-1] if ") " in entry else entry
            if content_part in seen_clean:
                continue
            seen_clean.add(content_part)
            report.append(f"- {entry}")
        report.append("")

    # ── Active branches summary ──────────────────────────────────────────
    report.append("## Branch Activity")
    report.append("")
    branch_sessions = defaultdict(list)
    for s in all_sessions:
        br = s["meta"]["branch"]
        if br:
            first_prompt = s["global_first_prompt"] or (s["user_summary"][0] if s["user_summary"] else "—")
            if len(first_prompt) > 80:
                first_prompt = first_prompt[:80] + "..."
            branch_sessions[br].append({
                "date": s["meta"]["last_ts"].strftime("%Y-%m-%d"),
                "prompt": first_prompt,
            })

    for br, entries in sorted(branch_sessions.items(), key=lambda x: x[1][-1]["date"] if x[1] else "", reverse=True):
        dates = sorted(set(e["date"] for e in entries))
        report.append(f"**`{br}`** ({len(entries)} sessions, {dates[0]} to {dates[-1]})")
        # Show up to 3 representative prompts
        seen = set()
        for e in entries[:5]:
            if e["prompt"] not in seen and e["prompt"] != "—":
                seen.add(e["prompt"])
                report.append(f"  - {e['prompt']}")
            if len(seen) >= 3:
                break
        report.append("")

    # Write output
    report_text = "\n".join(report)

    if output_path:
        out = Path(output_path)
        out.write_text(report_text, encoding="utf-8")
        print(f"Report written to: {out.resolve()}")
    else:
        print(report_text)

    return report_text


# ── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Claude Code Session Report Generator")
    parser.add_argument("--days", type=int, default=30, help="How many days back to scan (default: 30)")
    parser.add_argument("--output", "-o", type=str, default=None,
                        help="Output file path (default: print to stdout)")
    args = parser.parse_args()

    generate_report(days=args.days, output_path=args.output)

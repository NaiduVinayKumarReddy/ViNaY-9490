#!/usr/bin/env python3
"""
Generate lightweight, theme-aware GitHub stats & top languages SVGs for VinayOS.
Uses only Python standard library. No third-party stats servers required.
Reads GITHUB_TOKEN (automatic in GitHub Actions) and GITHUB_USERNAME from env.
Can also run locally with --from-json <path> for deterministic preview seeding.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

LANG_COLORS = {
    "TypeScript": "#38BDF8",
    "JavaScript": "#FACC15",
    "Python": "#A78BFA",
    "HTML": "#FB923C",
    "CSS": "#60A5FA",
    "Jupyter Notebook": "#F472B6",
    "Shell": "#34D399",
    "PowerShell": "#38BDF8",
    "Batchfile": "#94A3B8",
}

THEMES = {
    "dark": {
        "bg": "#0B1120",
        "card": "#0F172A",
        "border": "#1E293B",
        "text": "#F1F5F9",
        "sub": "#CBD5E1",
        "muted": "#94A3B8",
        "cyan": "#38BDF8",
        "violet": "#A78BFA",
        "track": "#1E293B",
        "green": "#34D399",
        "grid": "#1E293B",
    },
    "light": {
        "bg": "#FFFFFF",
        "card": "#F8FAFC",
        "border": "#CBD5E1",
        "text": "#0F172A",
        "sub": "#334155",
        "muted": "#475569",
        "cyan": "#0284C7",
        "violet": "#7C3AED",
        "track": "#E2E8F0",
        "green": "#059669",
        "grid": "#E2E8F0",
    },
}

FONT_MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', monospace"
FONT_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"


def api_get_json(url: str, token: str | None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "vinayos-stats-generator",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def graphql_contributions(username: str, token: str) -> dict[str, int] | None:
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          totalCommitContributions
          totalPullRequestContributions
          totalIssueContributions
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    payload = json.dumps({"query": query, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "vinayos-stats-generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        coll = body["data"]["user"]["contributionsCollection"]
        cal = coll["contributionCalendar"]
        days = [
            (d["date"], int(d["contributionCount"]))
            for w in cal["weeks"]
            for d in w["contributionDays"]
        ]
        days.sort(key=lambda x: x[0])
        longest, cur, active, prev = 0, 0, 0, None
        for ds, cnt in days:
            if cnt > 0:
                active += 1
                dt = date.fromisoformat(ds)
                cur = cur + 1 if (prev and (dt - prev).days == 1) else 1
                longest = max(longest, cur)
                prev = dt
            else:
                prev, cur = None, 0
        streak = 0
        for ds, cnt in reversed(days):
            if cnt > 0:
                streak += 1
            elif streak == 0 and days and ds == days[-1][0]:
                continue
            else:
                break
        return {
            "contributions_last_year": int(cal["totalContributions"]),
            "active_days_last_year": active,
            "longest_streak": longest,
            "current_streak": streak,
        }
    except Exception as exc:
        print(f"GraphQL fallback notice: {exc}", file=sys.stderr)
        return None


def html_contributions(username: str) -> dict[str, int]:
    req = urllib.request.Request(
        f"https://github.com/users/{username}/contributions",
        headers={"User-Agent": "Mozilla/5.0"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        page = resp.read().decode("utf-8", errors="replace")
    m = re.search(r"([\d,]+)\s+contributions?\s+in\s+the\s+last\s+year", page)
    total = int(m.group(1).replace(",", "")) if m else 0
    cells = re.findall(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', page)
    if not cells:
        for tag in re.findall(r"<td[^>]*ContributionCalendar-day[^>]*>", page):
            dm = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
            lm = re.search(r'data-level="(\d)"', tag)
            if dm and lm:
                cells.append((dm.group(1), lm.group(1)))
    cells.sort(key=lambda x: x[0])
    longest, cur, active, prev = 0, 0, 0, None
    for ds, lv in cells:
        if int(lv) > 0:
            active += 1
            dt = date.fromisoformat(ds)
            cur = cur + 1 if (prev and (dt - prev).days == 1) else 1
            longest = max(longest, cur)
            prev = dt
        else:
            prev, cur = None, 0
    streak = 0
    for ds, lv in reversed(cells):
        if int(lv) > 0:
            streak += 1
        elif streak == 0 and cells and ds == cells[-1][0]:
            continue
        else:
            break
    return {
        "contributions_last_year": total,
        "active_days_last_year": active,
        "longest_streak": longest,
        "current_streak": streak,
    }


def fetch_live_stats(username: str, token: str | None) -> dict[str, Any]:
    user = api_get_json(f"https://api.github.com/users/{username}", token)
    repos: list[dict[str, Any]] = []
    page = 1
    while True:
        batch = api_get_json(
            f"https://api.github.com/users/{username}/repos?per_page=100&page={page}&type=owner",
            token,
        )
        if not batch:
            break
        repos.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    own = [r for r in repos if not r.get("fork")]
    lang_totals: dict[str, int] = {}
    for r in own:
        try:
            ldata = api_get_json(
                f"https://api.github.com/repos/{username}/{r['name']}/languages", token
            )
            for k, v in ldata.items():
                lang_totals[k] = lang_totals.get(k, 0) + int(v)
        except Exception as exc:
            print(f"Skipping languages for {r['name']}: {exc}", file=sys.stderr)

    contrib = graphql_contributions(username, token) if token else None
    if contrib is None:
        contrib = html_contributions(username)

    return {
        "username": username,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d UTC"),
        "public_repos": len(own),
        "followers": int(user.get("followers", 0)),
        "stars": sum(int(r.get("stargazers_count", 0)) for r in own),
        "forks": sum(int(r.get("forks_count", 0)) for r in own),
        **contrib,
        "languages": dict(sorted(lang_totals.items(), key=lambda x: x[1], reverse=True)),
    }


def esc(val: Any) -> str:
    return html.escape(str(val), quote=True)


def fmt_num(n: int) -> str:
    return f"{n:,}"


def render_stats_svg(data: dict[str, Any], theme_name: str) -> str:
    t = THEMES[theme_name]
    gid = f"statsGrad_{theme_name}"
    metrics = [
        ("CONTRIBUTIONS (1Y)", fmt_num(int(data.get("contributions_last_year", 0))), t["cyan"]),
        ("ORIGINAL REPOS", fmt_num(int(data.get("public_repos", 0))), t["violet"]),
        ("ACTIVE DAYS (1Y)", fmt_num(int(data.get("active_days_last_year", 0))), t["cyan"]),
        ("LONGEST STREAK", f"{int(data.get('longest_streak', 0))}d", t["violet"]),
        ("STARS EARNED", fmt_num(int(data.get("stars", 0))), t["cyan"]),
        ("CURRENT STREAK", f"{int(data.get('current_streak', 0))}d", t["violet"]),
    ]

    cells_svg = []
    for idx, (label, value, color) in enumerate(metrics):
        col = idx % 2
        row = idx // 2
        x = 20 + col * 204
        y = 54 + row * 50
        cells_svg.append(
            f'<rect x="{x}" y="{y}" width="192" height="42" rx="8" fill="{t["card"]}" stroke="{t["border"]}" stroke-width="1"/>'
            f'<rect x="{x}" y="{y+9}" width="3" height="24" rx="1.5" fill="{color}"/>'
            f'<text x="{x+13}" y="{y+16}" fill="{t["muted"]}" font-family="{FONT_MONO}" font-size="9" letter-spacing="0.6">{esc(label)}</text>'
            f'<text x="{x+13}" y="{y+34}" fill="{t["text"]}" font-family="{FONT_SANS}" font-size="16" font-weight="700">{esc(value)}</text>'
        )

    updated = esc(data.get("generated_at", "")).replace(" UTC", "")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="436" height="222" viewBox="0 0 436 222" role="img" aria-label="GitHub telemetry statistics for {esc(data.get('username', 'ViNaY-9490'))}">
  <defs>
    <linearGradient id="{gid}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['cyan']}"/>
      <stop offset="100%" stop-color="{t['violet']}"/>
    </linearGradient>
  </defs>
  <rect x="0.75" y="0.75" width="434.5" height="220.5" rx="12" fill="{t['bg']}" stroke="{t['border']}" stroke-width="1.5"/>
  <rect x="1" y="1" width="434" height="3" rx="2" fill="url(#{gid})"/>
  <circle cx="22" cy="28" r="4" fill="{t['green']}"/>
  <text x="34" y="32" fill="{t['text']}" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" letter-spacing="0.8">SYS // GITHUB TELEMETRY</text>
  <text x="416" y="32" text-anchor="end" fill="{t['muted']}" font-family="{FONT_MONO}" font-size="9.5">{esc(updated)}</text>
  <line x1="20" y1="43" x2="416" y2="43" stroke="{t['border']}" stroke-width="1"/>
  {''.join(cells_svg)}
  <text x="20" y="210" fill="{t['muted']}" font-family="{FONT_MONO}" font-size="9">SOURCE: github-actions · @{esc(data.get('username', 'ViNaY-9490'))}</text>
  <text x="416" y="210" text-anchor="end" fill="{t['muted']}" font-family="{FONT_MONO}" font-size="9">FORKS: {fmt_num(int(data.get('forks', 0)))} · FOLLOWERS: {fmt_num(int(data.get('followers', 0)))}</text>
</svg>
"""


def render_langs_svg(data: dict[str, Any], theme_name: str) -> str:
    t = THEMES[theme_name]
    gid = f"langsGrad_{theme_name}"
    raw_langs: dict[str, int] = data.get("languages", {})
    # Exclude non-source metadata scripts if minuscule? Keep top 5 real languages cleanly
    items = [(k, int(v)) for k, v in raw_langs.items() if int(v) > 0]
    items.sort(key=lambda x: x[1], reverse=True)
    top = items[:5]
    total = sum(v for _, v in top) or 1

    # Stacked progress bar segments
    bar_x, bar_y, bar_w, bar_h = 20, 56, 396, 12
    segs = []
    cx = bar_x
    for idx, (lang, val) in enumerate(top):
        w = (val / total) * bar_w
        if idx == len(top) - 1:
            w = max(0.0, (bar_x + bar_w) - cx)
        color = LANG_COLORS.get(lang, t["cyan"] if idx % 2 == 0 else t["violet"])
        segs.append(f'<rect x="{cx:.2f}" y="{bar_y}" width="{w:.2f}" height="{bar_h}" fill="{color}"/>')
        cx += w

    rows_svg = []
    for idx, (lang, val) in enumerate(top):
        pct = (val / total) * 100.0
        y = 88 + idx * 24
        color = LANG_COLORS.get(lang, t["cyan"] if idx % 2 == 0 else t["violet"])
        mini_w = max(3.0, (pct / 100.0) * 165.0)
        display_name = "Jupyter" if lang == "Jupyter Notebook" else lang
        rows_svg.append(
            f'<circle cx="26" cy="{y-4}" r="4.2" fill="{color}"/>'
            f'<text x="38" y="{y}" fill="{t["text"]}" font-family="{FONT_SANS}" font-size="12" font-weight="600">{esc(display_name)}</text>'
            f'<rect x="190" y="{y-8}" width="165" height="7" rx="3.5" fill="{t["track"]}"/>'
            f'<rect x="190" y="{y-8}" width="{mini_w:.2f}" height="7" rx="3.5" fill="{color}"/>'
            f'<text x="416" y="{y}" text-anchor="end" fill="{t["sub"]}" font-family="{FONT_MONO}" font-size="11">{pct:.1f}%</text>'
        )

    clip_id = f"barClip_{theme_name}"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="436" height="222" viewBox="0 0 436 222" role="img" aria-label="Top programming languages by repository bytes for {esc(data.get('username', 'ViNaY-9490'))}">
  <defs>
    <linearGradient id="{gid}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['violet']}"/>
      <stop offset="100%" stop-color="{t['cyan']}"/>
    </linearGradient>
    <clipPath id="{clip_id}">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="6"/>
    </clipPath>
  </defs>
  <rect x="0.75" y="0.75" width="434.5" height="220.5" rx="12" fill="{t['bg']}" stroke="{t['border']}" stroke-width="1.5"/>
  <rect x="1" y="1" width="434" height="3" rx="2" fill="url(#{gid})"/>
  <circle cx="22" cy="28" r="4" fill="{t['violet']}"/>
  <text x="34" y="32" fill="{t['text']}" font-family="{FONT_MONO}" font-size="11.5" font-weight="700" letter-spacing="0.8">SYS // LANGUAGE TELEMETRY</text>
  <text x="416" y="32" text-anchor="end" fill="{t['muted']}" font-family="{FONT_MONO}" font-size="9.5">OWN REPOS</text>
  <line x1="20" y1="43" x2="416" y2="43" stroke="{t['border']}" stroke-width="1"/>
  <g clip-path="url(#{clip_id})">{''.join(segs)}</g>
  {''.join(rows_svg)}
  <text x="20" y="210" fill="{t['muted']}" font-family="{FONT_MONO}" font-size="9">TOP 5 BY BYTE SHARE · EXCLUDES FORKS</text>
</svg>
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-json", help="Read stats from a local JSON file instead of API")
    parser.add_argument("--out", default=os.environ.get("OUTPUT_DIR", "assets"))
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.from_json:
        data = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
    else:
        username = os.environ.get("GITHUB_USERNAME", "ViNaY-9490")
        token = os.environ.get("GITHUB_TOKEN") or None
        data = fetch_live_stats(username, token)

    for theme in ("dark", "light"):
        (out_dir / f"stats-{theme}.svg").write_text(
            render_stats_svg(data, theme), encoding="utf-8"
        )
        (out_dir / f"langs-{theme}.svg").write_text(
            render_langs_svg(data, theme), encoding="utf-8"
        )
    print(f"Generated stats and language SVGs in {out_dir}")


if __name__ == "__main__":
    main()

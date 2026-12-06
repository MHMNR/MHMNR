#!/usr/bin/env python3
"""Dynamic GitHub Profile README & Animated SVG Generator for @MHMNR.

Zero third-party dependencies (pure Python 3 stdlib) so GitHub Actions runs in
seconds without pip install. Fetches live GitHub profile data, avatar (inlined
as base64), recent commit messages, repositories, language breakdown, streaks,
and real contribution calendar via the GitHub GraphQL API.

Usage:
  GITHUB_TOKEN=... python3 scripts/generate.py          # Live GitHub API mode
  python3 scripts/generate.py --offline                 # Offline snapshot mode
"""

from __future__ import annotations

import base64
import html
import json
import math
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

# Flat matte dark-mode palette (zero card borders, zero unnecessary gradients)
C_CANVAS = "#0D1117"
C_SURFACE = "#151B23"
C_SURFACE_2 = "#1D2430"
C_TRACK = "#232B38"
C_ORBIT = "#2A3342"
C_TEXT = "#F0F6FC"
C_MUTED = "#9198A1"
C_SUBTLE = "#7D8590"

C_WARM = "#E5A93B"
C_WOOD = "#5C3D2E"
C_WOOD_DARK = "#3D271D"
C_WALL = "#1A2230"
C_WALL_STRIPE = "#1E2736"

FONT_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Helvetica, Arial, sans-serif"
FONT_MONO = "'JetBrains Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', Menlo, monospace"

# Fallback GitHub language colors
LANG_COLORS: dict[str, str] = {
    "QML": "#41CD52",
    "C++": "#F34B7D",
    "Python": "#4B8BBE",
    "Shell": "#89E051",
    "JavaScript": "#F1E05A",
    "TypeScript": "#3178C6",
    "Rust": "#DEA584",
    "Go": "#00ADD8",
    "C": "#555555",
    "CSS": "#563D7C",
    "HTML": "#E34C26",
    "Nix": "#7E7EFF",
    "CMake": "#DA3434",
}

LANG_SHORT: dict[str, str] = {
    "QML": "QML",
    "C++": "C++",
    "Python": "Py",
    "Shell": "Sh",
    "JavaScript": "JS",
    "TypeScript": "TS",
    "Rust": "Rs",
    "Go": "Go",
    "CSS": "CSS",
    "HTML": "HTM",
}

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    name
    login
    bio
    avatarUrl(size: 160)
    followers { totalCount }
    pullRequests { totalCount }
    contributionsCollection {
      totalCommitContributions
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
    pinnedItems(first: 4, types: REPOSITORY) {
      nodes {
        ... on Repository {
          name
        }
      }
    }
    repositories(
      first: 100
      ownerAffiliations: OWNER
      isFork: false
      privacy: PUBLIC
      orderBy: { field: PUSHED_AT, direction: DESC }
    ) {
      totalCount
      nodes {
        name
        description
        url
        stargazerCount
        pushedAt
        primaryLanguage {
          name
          color
        }
        repositoryTopics(first: 4) {
          nodes {
            topic { name }
          }
        }
        languages(first: 6, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
        defaultBranchRef {
          target {
            ... on Commit {
              history(first: 8) {
                nodes {
                  oid
                  messageHeadline
                  committedDate
                }
              }
            }
          }
        }
      }
    }
  }
}
"""


def load_config() -> dict[str, Any]:
    defaults = {
        "username": "MHMNR",
        "display_name_override": "",
        "bio_override": "Hyprland & Qt 6 / QML Developer — Currently building Olvex.",
        "status_label": "WORKING ON OLVEX",
        "tech_subtitle": "Qt 6 QML · Quickshell · Hyprland · Arch Linux",
        "transmission_note": "Open to QML, Wayland & Linux Systems",
        "max_featured_repos": 0,
        "exclude_repos": [],
        "max_commits_on_monitor": 10,
        "accent_color": "#41CD52",
    }
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            defaults.update(json.load(f))
    return defaults


def esc(text: str) -> str:
    return html.escape(str(text or ""), quote=True)


def truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: max(1, limit - 1)].rstrip(" ,;:-")
    # Prefer breaking cleanly on a word boundary if it doesn't lose too much text
    if " " in cut and len(cut.rsplit(" ", 1)[0]) >= int(limit * 0.65):
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut + "…"


def wrap_two_lines(text: str, max_chars: int = 33) -> tuple[str, str]:
    words = (text or "").split()
    if not words:
        return ("", "")
    line1: list[str] = []
    line2: list[str] = []
    cur = 0
    on_first = True
    for w in words:
        add = len(w) + (1 if (line1 if on_first else line2) else 0)
        if on_first and cur + add <= max_chars:
            line1.append(w)
            cur += add
        else:
            on_first = False
            line2.append(w)
    l1 = " ".join(line1) if line1 else truncate(words[0], max_chars)
    l2 = truncate(" ".join(line2), max_chars) if line2 else ""
    return (l1, l2)


def lang_color(name: str, api_color: str | None = None) -> str:
    if name in LANG_COLORS:
        return LANG_COLORS[name]
    if api_color:
        return api_color
    return "#8B949E"


def lang_short(name: str) -> str:
    if name in LANG_SHORT:
        return LANG_SHORT[name]
    return name[:3]


def fetch_avatar_data_uri(url: str) -> str:
    """Downloads avatar URL and returns an inline base64 data URI for GitHub SVG."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "mhmnr-profile-readme-generator"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "image/png").split(";")[0]
            b64 = base64.b64encode(raw).decode("ascii")
            return f"data:{ctype};base64,{b64}"
    except Exception:
        return ""


def compute_streaks(days: list[dict[str, Any]]) -> tuple[int, int]:
    """Computes (current_streak, longest_streak) from ordered contribution days."""
    longest = 0
    run = 0
    for d in days:
        if d["contributionCount"] > 0:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 0

    current = 0
    idx = len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        current += 1
        idx -= 1
    return current, longest


def fetch_live_profile(username: str, token: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Fetches live GitHub profile, repos, commits, languages, and heatmap."""
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "mhmnr-profile-readme-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    if "errors" in body:
        raise RuntimeError(f"GitHub GraphQL error: {body['errors']}")

    user = body["data"]["user"]
    repos_raw = user["repositories"]["nodes"] or []
    pinned_names = {
        n["name"] for n in (user.get("pinnedItems", {}).get("nodes") or []) if n and n.get("name")
    }

    lang_bytes: dict[str, int] = {}
    lang_api_colors: dict[str, str] = {}
    total_stars = 0
    all_commits: list[dict[str, str]] = []
    parsed_repos: list[dict[str, Any]] = []

    excluded = {x.lower() for x in (cfg.get("exclude_repos") or [])}
    excluded.add(username.lower())

    for r in repos_raw:
        total_stars += int(r.get("stargazerCount") or 0)
        edges = (r.get("languages") or {}).get("edges") or []
        repo_total_bytes = sum(e["size"] for e in edges) or 1
        repo_langs = []
        for e in edges:
            lname = e["node"]["name"]
            lcol = lang_color(lname, e["node"].get("color"))
            lang_bytes[lname] = lang_bytes.get(lname, 0) + e["size"]
            lang_api_colors[lname] = lcol
            pct = max(1, round(100 * e["size"] / repo_total_bytes))
            repo_langs.append({"name": lname, "pct": pct, "color": lcol})

        topics = [
            t["topic"]["name"]
            for t in ((r.get("repositoryTopics") or {}).get("nodes") or [])
            if t and t.get("topic")
        ]
        prim = r.get("primaryLanguage") or {}
        prim_name = prim.get("name") or (repo_langs[0]["name"] if repo_langs else "Code")
        prim_color = lang_color(prim_name, prim.get("color"))

        if r["name"].lower() not in excluded:
            parsed_repos.append({
                "name": r["name"],
                "description": r.get("description") or f"{prim_name} project maintained by @{username}.",
                "url": r.get("url") or f"https://github.com/{username}/{r['name']}",
                "stars": int(r.get("stargazerCount") or 0),
                "primary_lang": prim_name,
                "primary_color": prim_color,
                "topics": topics[:3] if topics else [prim_name.lower()],
                "languages": repo_langs[:4] if repo_langs else [{"name": prim_name, "pct": 100, "color": prim_color}],
                "pinned": r["name"] in pinned_names,
                "pushed_at": r.get("pushedAt") or "",
            })

        branch = r.get("defaultBranchRef") or {}
        target = branch.get("target") or {}
        hist = (target.get("history") or {}).get("nodes") or []
        for c in hist:
            msg = (c.get("messageHeadline") or "").strip()
            if not msg or "[skip ci]" in msg:
                continue
            all_commits.append({
                "sha": (c.get("oid") or "0000000")[:7],
                "repo": r["name"],
                "message": msg,
                "date": c.get("committedDate") or "",
            })

    all_commits.sort(key=lambda c: c["date"], reverse=True)
    max_commits = int(cfg.get("max_commits_on_monitor", 10))
    recent_commits = all_commits[:max_commits]
    if not recent_commits:
        recent_commits = [
            {"sha": "main", "repo": username, "message": "init: dynamic profile studio ready", "date": ""}
        ]

    parsed_repos.sort(key=lambda r: (r["pinned"], r["stars"], r["pushed_at"]), reverse=True)
    max_featured = int(cfg.get("max_featured_repos", 0))
    featured_repos = parsed_repos if max_featured <= 0 else parsed_repos[:max_featured]

    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = sorted(lang_bytes.items(), key=lambda kv: kv[1], reverse=True)[:5]
    languages = []
    for lname, sz in sorted_langs:
        pct = max(1, round(100 * sz / total_bytes))
        languages.append({
            "name": lname,
            "short": lang_short(lname),
            "pct": pct,
            "color": lang_api_colors.get(lname, lang_color(lname)),
        })

    cal = user["contributionsCollection"]["contributionCalendar"]
    weeks = cal["weeks"] or []
    flat_days = [d for w in weeks for d in (w.get("contributionDays") or [])]
    current_streak, longest_streak = compute_streaks(flat_days)
    recent_weeks = weeks[-28:] if len(weeks) >= 28 else weeks
    heatmap_cols = [
        [int(d["contributionCount"]) for d in (w.get("contributionDays") or [])]
        for w in recent_weeks
    ]

    avatar_uri = fetch_avatar_data_uri(user.get("avatarUrl") or f"https://github.com/{username}.png?size=160")

    return {
        "username": user["login"],
        "display_name": cfg.get("display_name_override") or user.get("name") or user["login"],
        "bio": cfg.get("bio_override") or user.get("bio") or "Software developer building open-source tools.",
        "avatar_uri": avatar_uri,
        "followers": int(user["followers"]["totalCount"]),
        "total_repos": int(user["repositories"]["totalCount"]),
        "total_stars": total_stars,
        "total_contributions": int(cal["totalContributions"]),
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "featured_repos": featured_repos,
        "languages": languages,
        "heatmap_cols": heatmap_cols,
        "recent_commits": recent_commits,
    }


def load_offline_snapshot(cfg: dict[str, Any]) -> dict[str, Any]:
    """Offline fallback snapshot (used for local testing without GITHUB_TOKEN)."""
    avatar_uri = ""
    local_av = ROOT / "assets" / ".initial_avatar.png"
    if local_av.exists():
        b64 = base64.b64encode(local_av.read_bytes()).decode("ascii")
        avatar_uri = f"data:image/png;base64,{b64}"

    heatmap_cols: list[list[int]] = []
    for c in range(28):
        col = []
        for r in range(7):
            h = ((c + 3) * 2654435761 ^ (r + 7) * 2246822519) & 0xFFFFFFFF
            h = ((h >> 13) ^ h) * 1274126177 & 0xFFFFFFFF
            s = (h >> 16) % 100
            if c < 6:
                cnt = 0 if s < 86 else 1
            elif c < 13:
                cnt = 0 if s < 46 else (2 if s < 74 else (5 if s < 90 else 8))
            else:
                cnt = 0 if s < 28 else (2 if s < 54 else (5 if s < 76 else (9 if s < 91 else 14)))
            col.append(cnt)
        heatmap_cols.append(col)

    return {
        "username": cfg["username"],
        "display_name": cfg.get("display_name_override") or "Muhimenur",
        "bio": cfg.get("bio_override") or "Hyprland & Qt 6 / QML Developer — Currently building Olvex.",
        "avatar_uri": avatar_uri,
        "followers": 3,
        "total_repos": 2,
        "total_stars": 2,
        "total_contributions": 406,
        "current_streak": 0,
        "longest_streak": 7,
        "featured_repos": [
            {
                "name": "Olvex",
                "description": "Hyprland desktop shell blending Material 3 Expressive with glassmorphism on Quickshell (Qt6/QML) + C++.",
                "url": f"https://github.com/{cfg['username']}/Olvex",
                "stars": 2,
                "primary_lang": "QML",
                "primary_color": "#41CD52",
                "topics": ["qml", "quickshell", "wayland"],
                "languages": [
                    {"name": "QML", "pct": 78, "color": "#41CD52"},
                    {"name": "C++", "pct": 14, "color": "#F34B7D"},
                    {"name": "Shell", "pct": 8, "color": "#89E051"},
                ],
            },
            {
                "name": "Arctyx",
                "description": "Modular terminal-based post-install setup wizard for Arch Linux with Bash scripts and rollback support.",
                "url": f"https://github.com/{cfg['username']}/Arctyx",
                "stars": 0,
                "primary_lang": "Python",
                "primary_color": "#4B8BBE",
                "topics": ["arch-linux", "python", "bash"],
                "languages": [
                    {"name": "Python", "pct": 74, "color": "#4B8BBE"},
                    {"name": "Shell", "pct": 26, "color": "#89E051"},
                ],
            },
        ],
        "languages": [
            {"name": "QML", "short": "QML", "pct": 68, "color": "#41CD52"},
            {"name": "C++", "short": "C++", "pct": 12, "color": "#F34B7D"},
            {"name": "Python", "short": "Py", "pct": 10, "color": "#4B8BBE"},
            {"name": "Shell", "short": "Sh", "pct": 5, "color": "#89E051"},
            {"name": "JavaScript", "short": "JS", "pct": 5, "color": "#F1E05A"},
        ],
        "heatmap_cols": heatmap_cols,
        "recent_commits": [
            {"sha": "151a0b2", "repo": "Olvex", "message": "chore: bump version to 1.5.1 and update changelog"},
            {"sha": "9f2c8d1", "repo": "Olvex", "message": "feat: add dynamic UI scaling support across components"},
            {"sha": "7e4a310", "repo": "Olvex", "message": "refactor: make settings window sizing screen-aware"},
            {"sha": "6b1d904", "repo": "Olvex", "message": "feat: add check for missing bibata-cursor-theme-bin"},
            {"sha": "4c8e221", "repo": "Olvex", "message": "feat: defer shell component loading until setup check"},
            {"sha": "3a5f719", "repo": "Olvex", "message": "refactor: add collapsible sections and animations"},
            {"sha": "2d9b408", "repo": "Olvex", "message": "feat: add Material Color Utilities C++ implementation"},
            {"sha": "8a1c034", "repo": "Arctyx", "message": "Delete setup/state/state.json"},
            {"sha": "5f7e612", "repo": "Arctyx", "message": "TTY Crash fixed."},
            {"sha": "1c4d890", "repo": "Arctyx", "message": "Installer hardening & UI fix. Some major bug fixed."},
        ],
    }


def _hex_brightness(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return 128.0
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.299 * r + 0.587 * g + 0.114 * b


def build_hero_svg(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    """Unified Pixel Studio Room:
    - Left: Large panoramic window looking out at the animated Repo Galaxy
      with the user's actual GitHub profile DP at the center.
    - Right: Wide developer monitor with continuous, silky-smooth linear
      vertical scrolling live commit feed.
    """
    accent = cfg.get("accent_color", "#41CD52")
    status_label = esc(cfg.get("status_label") or "ACTIVE")
    username = esc(data["username"])
    username_lower = esc(data["username"].lower())
    display_upper = esc(data["display_name"].upper())

    wall_stripes = "\n".join(
        f'    <rect x="{x}" y="0" width="22" height="278" fill="{C_WALL_STRIPE}"/>'
        for x in range(22, 880, 44)
    )

    gx_c, gy_c = 232, 148

    win_stars = [
        (64, 82, 1.3, "0.0s"), (104, 62, 1.0, "1.1s"), (154, 58, 1.4, "0.6s"),
        (312, 60, 1.2, "1.8s"), (366, 74, 1.5, "0.3s"), (398, 112, 1.1, "1.5s"),
        (58, 142, 1.2, "2.0s"), (74, 206, 1.5, "0.8s"), (126, 224, 1.1, "1.3s"),
        (344, 218, 1.4, "0.5s"), (394, 196, 1.6, "1.9s"), (404, 152, 1.0, "0.7s"),
        (96, 112, 1.0, "1.6s"), (374, 126, 1.2, "2.2s"), (284, 226, 1.1, "1.0s"),
    ]
    win_stars_svg = "\n".join(
        f'      <circle cx="{x}" cy="{y}" r="{r}" fill="{C_TEXT}" class="twinkle" style="animation-delay:{d}"/>'
        for x, y, r, d in win_stars
    )

    langs = data["languages"] or [{"name": "Code", "short": "Dev", "pct": 100, "color": accent}]
    arm_colors = [langs[i % len(langs)]["color"] for i in range(3)]
    galaxy_dots = []
    for arm_idx, col in enumerate(arm_colors):
        arm_offset = arm_idx * (2 * math.pi / 3)
        for i in range(1, 13):
            t = i * 0.34
            rad = 32 + i * 7.0
            ang = arm_offset + t
            px = gx_c + math.cos(ang) * rad * 1.22
            py = gy_c + math.sin(ang) * rad * 0.60
            r = 1.1 if i % 3 else 1.5
            op = round(max(0.14, 0.48 - i * 0.025), 2)
            galaxy_dots.append(
                f'      <circle cx="{px:.1f}" cy="{py:.1f}" r="{r}" fill="{col}" opacity="{op}"/>'
            )
    galaxy_dots_svg = "\n".join(galaxy_dots)

    planet_specs = [
        (45, 20, False, 15, 10.5),
        (67, 28, True, 185, 9.5),
        (67, 28, True, 315, 9.5),
        (86, 38, False, 245, 8.5),
        (86, 38, False, 55, 8.5),
    ]
    orbit_css = []
    planets_svg = []
    for idx, lg in enumerate(langs[:5]):
        r_orb, dur, rev, deg, p_rad = planet_specs[idx]
        rad_a = math.radians(deg)
        px = gx_c + math.cos(rad_a) * r_orb
        py = gy_c + math.sin(rad_a) * r_orb
        text_col = "#0D1117" if _hex_brightness(lg["color"]) > 130 else C_TEXT
        dir_orb = "reverse" if rev else "normal"
        dir_lbl = "normal" if rev else "reverse"
        orbit_css.append(
            f"    .p-orb-{idx} {{ transform-origin: {gx_c}px {gy_c}px; animation: spin {dur}s linear infinite {dir_orb}; will-change: transform; }}\n"
            f"    .p-lbl-{idx} {{ transform-origin: {px:.1f}px {py:.1f}px; animation: spin {dur}s linear infinite {dir_lbl}; }}"
        )
        planets_svg.append(f'''      <g class="p-orb-{idx}">
        <circle cx="{px:.1f}" cy="{py:.1f}" r="{p_rad}" fill="{lg['color']}"/>
        <text x="{px:.1f}" y="{py + 2.8:.1f}" text-anchor="middle" font-family="{FONT_MONO}" font-size="7.2" font-weight="700" fill="{text_col}" class="p-lbl-{idx}">{esc(lg['short'])}</text>
      </g>''')

    orbit_css_str = "\n".join(orbit_css)
    planets_svg_str = "\n".join(planets_svg)

    if data.get("avatar_uri"):
        avatar_center_svg = f'''      <circle cx="{gx_c}" cy="{gy_c}" r="27" fill="{C_SURFACE_2}"/>
      <image href="{data['avatar_uri']}" x="{gx_c - 24}" y="{gy_c - 24}" width="48" height="48" clip-path="url(#avatarClip)" preserveAspectRatio="xMidYMid slice"/>'''
    else:
        avatar_center_svg = f'''      <circle cx="{gx_c}" cy="{gy_c}" r="25" fill="{C_SURFACE_2}"/>
      <circle cx="{gx_c}" cy="{gy_c}" r="18" fill="{accent}" opacity="0.18"/>
      <text x="{gx_c}" y="{gy_c + 4}" text-anchor="middle" font-family="{FONT_MONO}" font-size="11" font-weight="700" fill="{C_TEXT}">{username}</text>'''

    # Continuous, silky-smooth linear terminal commit scroll
    # Speed tuned to ~16 px/sec + translate3d + text-rendering: geometricPrecision
    # eliminates integer-pixel snapping / choppy stepped motion in browsers.
    commits = data["recent_commits"] or []
    row_h = 18
    total_block_h = max(row_h, len(commits) * row_h)
    scroll_dur = max(6.0, total_block_h / 16.0)
    commit_lines = []
    for copy_idx in range(2):
        y_base = copy_idx * total_block_h
        for i, c in enumerate(commits):
            cy = 126 + y_base + i * row_h
            sha_raw = c["sha"][:7]
            repo_raw = truncate(c["repo"], 11)
            msg_budget = max(18, 56 - len(sha_raw) - len(repo_raw) - 2)
            sha = esc(sha_raw)
            repo_tag = esc(repo_raw)
            msg = esc(truncate(c["message"], msg_budget))
            commit_lines.append(
                f'        <text x="490" y="{cy}" font-family="{FONT_MONO}" font-size="9" text-rendering="geometricPrecision">'
                f'<tspan fill="{accent}">{sha}</tspan>'
                f'<tspan fill="{C_SUBTLE}"> </tspan>'
                f'<tspan fill="#79B8FF">{repo_tag}</tspan>'
                f'<tspan fill="{C_SUBTLE}"> </tspan>'
                f'<tspan fill="{C_TEXT}">{msg}</tspan>'
                f'</text>'
            )
    commit_lines_svg = "\n".join(commit_lines)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 360" width="880" height="360" shape-rendering="geometricPrecision" role="img" aria-label="{esc(data['display_name'])} Developer Studio with Panoramic Repo Galaxy Window and Continuous Live Commit Log">
  <defs>
    <clipPath id="cardClip">
      <rect x="0" y="0" width="880" height="360" rx="16"/>
    </clipPath>
    <clipPath id="windowClip">
      <rect x="42" y="44" width="380" height="198" rx="6"/>
    </clipPath>
    <clipPath id="avatarClip">
      <circle cx="{gx_c}" cy="{gy_c}" r="24"/>
    </clipPath>
    <clipPath id="termClip">
      <rect x="482" y="112" width="324" height="90"/>
    </clipPath>
  </defs>

  <style>
    .twinkle {{ animation: twinkle 3.6s ease-in-out infinite; }}
    .blink {{ animation: blink 1.1s step-end infinite; }}
    .steam-1 {{ animation: steamRise 3.0s ease-in-out infinite; }}
    .steam-2 {{ animation: steamRise 3.0s ease-in-out 1.5s infinite; }}
    .zzz-1 {{ animation: zzzFloat 3.4s ease-in-out infinite; }}
    .zzz-2 {{ animation: zzzFloat 3.4s ease-in-out 1.7s infinite; }}
    .cat-breathe {{ transform-origin: 324px 300px; animation: catBreathe 4.2s ease-in-out infinite; }}
    .clock-sec {{ transform-origin: 816px 49px; animation: spin 60s linear infinite; }}
    .status-pulse {{ animation: statusPulse 2.4s ease-in-out infinite; }}
    .term-scroll {{
      animation: termScroll {scroll_dur:.2f}s linear infinite;
      will-change: transform;
      text-rendering: geometricPrecision;
    }}
{orbit_css_str}

    @keyframes twinkle {{
      0%, 100% {{ opacity: 0.25; }}
      50% {{ opacity: 0.9; }}
    }}
    @keyframes blink {{
      0%, 49% {{ opacity: 1; }}
      50%, 100% {{ opacity: 0; }}
    }}
    @keyframes steamRise {{
      0% {{ transform: translate3d(0, 0, 0); opacity: 0; }}
      30% {{ opacity: 0.6; }}
      100% {{ transform: translate3d(0, -14px, 0); opacity: 0; }}
    }}
    @keyframes zzzFloat {{
      0% {{ transform: translate3d(0, 0, 0); opacity: 0; }}
      25% {{ opacity: 0.85; }}
      100% {{ transform: translate3d(8px, -16px, 0); opacity: 0; }}
    }}
    @keyframes catBreathe {{
      0%, 100% {{ transform: scaleY(1); }}
      50% {{ transform: scaleY(1.05); }}
    }}
    @keyframes spin {{
      from {{ transform: rotate(0deg); }}
      to {{ transform: rotate(360deg); }}
    }}
    @keyframes statusPulse {{
      0%, 100% {{ opacity: 0.45; }}
      50% {{ opacity: 1; }}
    }}
    @keyframes termScroll {{
      0% {{ transform: translate3d(0, 0px, 0); }}
      100% {{ transform: translate3d(0, -{total_block_h}px, 0); }}
    }}
    @media (prefers-reduced-motion: reduce), print {{
      * {{ animation: none !important; }}
    }}
  </style>

  <g clip-path="url(#cardClip)">
    <!-- Unified Full-Width Studio Wall (matte flat surfaces, zero borders/gradients) -->
    <rect x="0" y="0" width="880" height="278" fill="{C_WALL}"/>
{wall_stripes}

    <!-- Wooden Studio Floor -->
    <rect x="0" y="278" width="880" height="82" fill="{C_WOOD_DARK}"/>
    <rect x="0" y="278" width="880" height="6" fill="#4B3024"/>
    <rect x="0" y="304" width="880" height="2" fill="#2F1D15"/>
    <rect x="0" y="330" width="880" height="2" fill="#2F1D15"/>

    <!-- ================================================================ -->
    <!-- PANORAMIC STUDIO WINDOW -> LIVE ANIMATED REPO GALAXY + REAL DP   -->
    <!-- ================================================================ -->
    <rect x="34" y="36" width="396" height="214" rx="10" fill="#263040"/>
    <g clip-path="url(#windowClip)">
      <rect x="42" y="44" width="380" height="198" fill="#0B1018"/>
      <!-- Subtle architectural glass reflection streaks (flat, zero gradients) -->
      <polygon points="72,44 106,44 42,144 42,106" fill="#FFFFFF" opacity="0.025"/>
      <polygon points="122,44 136,44 42,190 42,172" fill="#FFFFFF" opacity="0.018"/>
{win_stars_svg}
{galaxy_dots_svg}

      <!-- Subtle dashed orbital rings -->
      <circle cx="{gx_c}" cy="{gy_c}" r="45" fill="none" stroke="{C_ORBIT}" stroke-width="1" stroke-dasharray="3 4"/>
      <circle cx="{gx_c}" cy="{gy_c}" r="67" fill="none" stroke="{C_ORBIT}" stroke-width="1" stroke-dasharray="3 5"/>
      <circle cx="{gx_c}" cy="{gy_c}" r="86" fill="none" stroke="{C_ORBIT}" stroke-width="1" stroke-dasharray="2 6"/>

      <!-- Center of Galaxy: Actual GitHub Profile DP -->
{avatar_center_svg}

      <!-- Orbiting Language Planets (counter-rotating upright labels) -->
{planets_svg_str}

      <!-- Clean Panoramic Window HUD -->
      <circle cx="58" cy="60" r="3.5" fill="{accent}" class="status-pulse"/>
      <text x="68" y="63.5" font-family="{FONT_MONO}" font-size="9.5" font-weight="600" letter-spacing="0.4" fill="{C_MUTED}">STATUS · {status_label}</text>
      <text x="410" y="232" text-anchor="end" font-family="{FONT_MONO}" font-size="9" fill="{C_SUBTLE}">@{username} · orbital view</text>
    </g>
    <!-- Panoramic window sill -->
    <rect x="28" y="246" width="408" height="9" rx="2" fill="#323F54"/>

    <!-- Cozy Floor Furnishings Below Window -->
    <rect x="64" y="254" width="30" height="32" rx="2" fill="#8C4A32"/>
    <rect x="60" y="250" width="38" height="6" rx="1" fill="#A35A3E"/>
    <rect x="77" y="216" width="4" height="34" fill="{accent}"/>
    <rect x="62" y="224" width="15" height="6" rx="1" fill="{accent}"/>
    <rect x="81" y="218" width="17" height="6" rx="1" fill="#89E051"/>
    <rect x="66" y="208" width="13" height="6" rx="1" fill="#89E051"/>
    <rect x="81" y="234" width="13" height="6" rx="1" fill="{accent}"/>

    <!-- Low Studio Bookshelf (books in language colors) -->
    <rect x="136" y="266" width="112" height="24" rx="3" fill="{C_WOOD}"/>
    <rect x="142" y="270" width="100" height="16" rx="2" fill="#2B1C14"/>
    <rect x="146" y="240" width="11" height="26" rx="1" fill="#41CD52"/>
    <rect x="159" y="244" width="9" height="22" rx="1" fill="#F34B7D"/>
    <rect x="170" y="238" width="12" height="28" rx="1" fill="#4B8BBE"/>
    <rect x="184" y="246" width="9" height="20" rx="1" fill="#F1E05A"/>
    <rect x="195" y="242" width="10" height="24" rx="1" fill="#89E051"/>
    <rect x="207" y="248" width="12" height="18" rx="1" fill="#3B475C"/>
    <rect x="226" y="254" width="14" height="12" rx="2" fill="#9E5B40"/>
    <rect x="230" y="244" width="6" height="10" rx="2" fill="#41CD52"/>

    <!-- Sleeping Orange Pixel Cat on Floor (gentle breathing + floating Zzz) -->
    <g class="cat-breathe">
      <rect x="304" y="284" width="40" height="16" rx="5" fill="#D98A3C"/>
      <rect x="336" y="276" width="16" height="16" rx="3" fill="#E59B4E"/>
      <polygon points="337,276 341,269 345,276" fill="#E59B4E"/>
      <polygon points="345,276 349,269 352,276" fill="#E59B4E"/>
      <rect x="290" y="294" width="16" height="4" rx="2" fill="#C4772E"/>
    </g>
    <text x="358" y="274" font-family="{FONT_MONO}" font-size="10.5" font-weight="700" fill="{C_MUTED}" class="zzz-1">z</text>
    <text x="368" y="264" font-family="{FONT_MONO}" font-size="12" font-weight="700" fill="{C_MUTED}" class="zzz-2">Z</text>

    <!-- ================================================================ -->
    <!-- RIGHT SIDE: WIDE DEVELOPER DESK + CONTINUOUS LIVE COMMIT LOG     -->
    <!-- ================================================================ -->
    <rect x="556" y="34" width="184" height="30" rx="5" fill="#262E3D"/>
    <text x="648" y="54" text-anchor="middle" font-family="{FONT_MONO}" font-size="14" font-weight="700" letter-spacing="2.6" fill="#E6EDF3">{display_upper}</text>

    <!-- Minimal Wall Clock with live sweeping second hand -->
    <circle cx="816" cy="49" r="16" fill="#262E3D"/>
    <circle cx="816" cy="49" r="12" fill="#E6EDF3"/>
    <rect x="815.5" y="39" width="1" height="2.2" fill="#9198A1"/>
    <rect x="815.5" y="56.8" width="1" height="2.2" fill="#9198A1"/>
    <rect x="806" y="48.5" width="2.2" height="1" fill="#9198A1"/>
    <rect x="823.8" y="48.5" width="2.2" height="1" fill="#9198A1"/>
    <rect x="815" y="42" width="2" height="7.5" rx="1" fill="#151B23"/>
    <rect x="815.5" y="48" width="6.5" height="1.8" rx="0.9" fill="#151B23"/>
    <line x1="816" y1="49" x2="816" y2="40" stroke="{accent}" stroke-width="1" stroke-linecap="round" class="clock-sec"/>
    <circle cx="816" cy="49" r="1.5" fill="#151B23"/>

    <!-- Desk Surface & Legs -->
    <rect x="444" y="250" width="408" height="11" rx="2" fill="{C_WOOD}"/>
    <rect x="458" y="261" width="11" height="58" fill="#462D21"/>
    <rect x="827" y="261" width="11" height="58" fill="#462D21"/>

    <!-- Desk Lamp (left edge of desk) -->
    <rect x="448" y="244" width="22" height="6" rx="1" fill="#303A4A"/>
    <rect x="457" y="206" width="4" height="38" fill="#3D495C"/>
    <polygon points="447,208 471,208 467,194 451,194" fill="{C_WARM}"/>

    <!-- Ultrawide Code Monitor (x=474..814, y=80..232) -->
    <rect x="474" y="80" width="340" height="152" rx="8" fill="#2A3342"/>
    <rect x="482" y="88" width="324" height="136" rx="4" fill="#0D1117"/>
    <rect x="638" y="232" width="20" height="14" fill="#303A4A"/>
    <rect x="614" y="244" width="68" height="6" rx="2" fill="#3B475C"/>

    <!-- Minimal Keyboard & Mouse on Desk -->
    <rect x="530" y="246" width="64" height="4" rx="1.5" fill="#3B475C"/>
    <rect x="708" y="246" width="16" height="4" rx="2" fill="#3B475C"/>

    <!-- Terminal Header Bar inside Monitor -->
    <rect x="482" y="88" width="324" height="22" rx="4" fill="#151B23"/>
    <circle cx="496" cy="99" r="3.5" fill="{accent}" class="status-pulse"/>
    <text x="507" y="102.5" font-family="{FONT_MONO}" font-size="9.5" font-weight="600" fill="{C_MUTED}">$ git log --oneline -n {len(commits)}</text>
    <text x="798" y="102.5" text-anchor="end" font-family="{FONT_MONO}" font-size="8.5" font-weight="700" letter-spacing="0.8" fill="{accent}">LIVE</text>

    <!-- Continuous Linear Scrolling Commit Messages -->
    <g clip-path="url(#termClip)">
      <g class="term-scroll">
{commit_lines_svg}
      </g>
    </g>

    <!-- Terminal Bottom Prompt Bar -->
    <rect x="482" y="204" width="324" height="20" rx="2" fill="#11161E"/>
    <text x="490" y="217" font-family="{FONT_MONO}" font-size="9.5" fill="{accent}">{username_lower}@arch:~$</text>
    <rect x="588" y="209" width="6" height="9" fill="{accent}" class="blink"/>

    <!-- Steaming Coffee Mug (right edge of desk) -->
    <rect x="822" y="235" width="15" height="15" rx="2" fill="#E6EDF3"/>
    <rect x="837" y="238" width="4" height="8" rx="1" fill="#E6EDF3"/>
    <rect x="826" y="224" width="2" height="6" rx="1" fill="{C_MUTED}" class="steam-1"/>
    <rect x="831" y="222" width="2" height="6" rx="1" fill="{C_MUTED}" class="steam-2"/>

    <!-- Minimal Desk Chair -->
    <rect x="626" y="274" width="44" height="7" rx="2" fill="#303A4A"/>
    <rect x="662" y="242" width="7" height="38" rx="2" fill="#3B475C"/>
    <rect x="645" y="281" width="6" height="26" fill="#2A3342"/>
    <rect x="630" y="307" width="36" height="6" rx="2" fill="#303A4A"/>
  </g>
</svg>
'''


def build_profile_stats_svg(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    accent = cfg.get("accent_color", "#41CD52")
    kpis = [
        (str(data["total_contributions"]), "CONTRIBUTIONS (1Y)", accent),
        (str(data["total_repos"]), "PUBLIC REPOS", "#4B8BBE"),
        (str(data["total_stars"]), "STARS EARNED", C_WARM),
        (f"{data['longest_streak']}d", "PEAK STREAK", "#F34B7D"),
    ]
    kpi_cards = []
    start_x, card_w, gap = 24, 199, 12
    for idx, (val, label, dot_color) in enumerate(kpis):
        x = start_x + idx * (card_w + gap)
        kpi_cards.append(f'''    <g transform="translate({x}, 148)">
      <rect x="0" y="0" width="{card_w}" height="74" rx="12" fill="{C_SURFACE_2}"/>
      <circle cx="20" cy="24" r="4" fill="{dot_color}"/>
      <text x="32" y="28" font-family="{FONT_MONO}" font-size="10" font-weight="600" letter-spacing="0.7" fill="{C_MUTED}">{label}</text>
      <text x="20" y="58" font-family="{FONT_MONO}" font-size="24" font-weight="700" fill="{C_TEXT}" class="num">{esc(val)}</text>
    </g>''')
    kpi_svg = "\n".join(kpi_cards)

    follower_word = "follower" if data["followers"] == 1 else "followers"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 246" width="880" height="246" role="img" aria-label="{esc(data['display_name'])} Profile Overview and GitHub Statistics">
  <style>
    .cursor {{ animation: blink 1.1s step-end infinite; }}
    .pulse {{ animation: pulse 2.6s ease-in-out infinite; }}
    .num {{ font-variant-numeric: tabular-nums; }}
    @keyframes blink {{ 0%, 49% {{ opacity: 1; }} 50%, 100% {{ opacity: 0; }} }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 0.45; }} 50% {{ opacity: 1; }} }}
    @media (prefers-reduced-motion: reduce), print {{ * {{ animation: none !important; }} }}
  </style>

  <rect x="0" y="0" width="880" height="246" rx="16" fill="{C_SURFACE}"/>

  <text x="28" y="38" font-family="{FONT_MONO}" font-size="12" font-weight="700" letter-spacing="1.2" fill="{accent}">&gt; WHOAMI</text>
  <rect x="96" y="28" width="7" height="12" fill="{accent}" class="cursor"/>

  <text x="28" y="76" font-family="{FONT_SANS}" font-size="28" font-weight="700" fill="{C_TEXT}">{esc(data['display_name'])}</text>
  <text x="28" y="102" font-family="{FONT_SANS}" font-size="14.5" fill="{C_MUTED}">{esc(truncate(data['bio'], 74))}</text>

  <rect x="664" y="28" width="192" height="34" rx="17" fill="{C_SURFACE_2}"/>
  <circle cx="684" cy="45" r="4.5" fill="{accent}" class="pulse"/>
  <text x="698" y="49" font-family="{FONT_MONO}" font-size="11.5" font-weight="600" fill="{C_TEXT}">@{esc(data['username'])} · {data['followers']} {follower_word}</text>

  <g transform="translate(28, 122)">
    <rect x="0" y="-9" width="12" height="10" rx="2" fill="{C_SURFACE_2}"/>
    <path d="M3,-6 L5.5,-4 L3,-2" fill="none" stroke="{accent}" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>
    <text x="18" y="0" font-family="{FONT_MONO}" font-size="11.5" fill="{C_SUBTLE}">{esc(cfg.get('tech_subtitle', ''))}</text>
  </g>

{kpi_svg}
</svg>
'''


def _donut_segments(cx: float, cy: float, r: float, segments: list[dict[str, Any]]) -> str:
    circ = 2 * math.pi * r
    offset = 0.0
    out = []
    for seg in segments:
        length = circ * (seg["pct"] / 100.0)
        vis_len = max(1.0, length - 2.0)
        out.append(
            f'      <circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{seg["color"]}" '
            f'stroke-width="6.5" stroke-dasharray="{vis_len:.2f} {circ - vis_len:.2f}" '
            f'stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 {cx} {cy})"/>'
        )
        offset += length
    return "\n".join(out)


def _pixel_emblem(name: str, color: str) -> str:
    """Generates a deterministic symmetrical 5x5 pixel-art emblem for any repo."""
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(name))
    rects = []
    for row in range(5):
        for col in range(3):
            bit = (seed >> ((row * 3 + col) % 15)) & 1
            if bit or (row == 2 and col == 2):
                x_left = 13 + col * 6
                x_right = 13 + (4 - col) * 6
                y = 13 + row * 6
                rects.append(f'      <rect x="{x_left}" y="{y}" width="5.5" height="5.5" rx="1" fill="{color}"/>')
                if x_right != x_left:
                    rects.append(f'      <rect x="{x_right}" y="{y}" width="5.5" height="5.5" rx="1" fill="{color}"/>')
    return "\n".join(rects)


def build_projects_svg(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    accent = cfg.get("accent_color", "#41CD52")
    repos = data["featured_repos"]
    card_h, row_gap = 196, 16
    num_rows = max(1, math.ceil(len(repos) / 2))
    total_h = 36 + num_rows * card_h + max(0, num_rows - 1) * row_gap + 4
    cards = []
    for idx, repo in enumerate(repos):
        col = idx % 2
        row = idx // 2
        tx = 0 if col == 0 else 448
        ty = 36 + row * (card_h + row_gap)
        l1, l2 = wrap_two_lines(repo["description"], 33)
        donut = _donut_segments(368, 72, 24, repo["languages"])
        emblem = _pixel_emblem(repo["name"], repo["primary_color"])
        star_color = C_WARM if repo["stars"] > 0 else C_SUBTLE
        star_word = "star" if repo["stars"] == 1 else "stars"

        pills = []
        px = 0
        for topic in repo["topics"][:3]:
            t_lbl = truncate(topic, 12)
            pw = max(48, len(t_lbl) * 7 + 22)
            if px + pw > 384:
                break
            pills.append(
                f'      <rect x="{px}" y="0" width="{pw}" height="24" rx="12" fill="{C_SURFACE_2}"/>\n'
                f'      <text x="{px + pw / 2:.1f}" y="16" text-anchor="middle" font-family="{FONT_MONO}" font-size="10.5" fill="{C_MUTED}">{esc(t_lbl)}</text>'
            )
            px += pw + 8
        pills_svg = "\n".join(pills)

        cards.append(f'''  <g transform="translate({tx}, {ty})">
    <rect x="0" y="0" width="432" height="196" rx="16" fill="{C_SURFACE}"/>

    <g transform="translate(24, 24)" class="pixel-pulse">
      <rect x="0" y="0" width="56" height="56" rx="12" fill="{C_SURFACE_2}"/>
{emblem}
    </g>

    <text x="96" y="44" font-family="{FONT_SANS}" font-size="18" font-weight="700" fill="{C_TEXT}">{esc(truncate(repo['name'], 18))}</text>
    <text x="96" y="66" font-family="{FONT_SANS}" font-size="12.5" fill="{C_MUTED}">{esc(l1)}</text>
    <text x="96" y="84" font-family="{FONT_SANS}" font-size="12.5" fill="{C_MUTED}">{esc(l2)}</text>

    <g class="ring-anim">
      <circle cx="368" cy="72" r="24" fill="none" stroke="{C_TRACK}" stroke-width="6.5"/>
{donut}
      <text x="368" y="76" text-anchor="middle" font-family="{FONT_MONO}" font-size="10" font-weight="700" fill="{C_TEXT}">{esc(lang_short(repo['primary_lang']))}</text>
    </g>

    <g transform="translate(24, 114)">
{pills_svg}
    </g>

    <g transform="translate(24, 168)">
      <circle cx="6" cy="-4" r="4.5" fill="{repo['primary_color']}"/>
      <text x="18" y="0" font-family="{FONT_MONO}" font-size="11.5" fill="{C_TEXT}">{esc(repo['primary_lang'])}</text>
      <path d="M108,-10 L110,-5.5 L115,-5 L111.3,-1.8 L112.4,3 L108,0.5 L103.6,3 L104.7,-1.8 L101,-5 L106,-5.5 Z" fill="{star_color}"/>
      <text x="121" y="0" font-family="{FONT_MONO}" font-size="11.5" fill="{C_MUTED}">{repo['stars']} {star_word}</text>
      <text x="384" y="0" text-anchor="end" font-family="{FONT_MONO}" font-size="11" fill="{C_SUBTLE}">{esc(data['username'])}/{esc(truncate(repo['name'], 14))}</text>
    </g>
  </g>''')

    repo_word = "repository" if data["total_repos"] == 1 else "repositories"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 {total_h}" width="880" height="{total_h}" shape-rendering="geometricPrecision" role="img" aria-label="Selected GitHub Repositories">
  <style>
    .ring-anim {{ animation: ringFade 1.1s ease-out both; }}
    .pixel-pulse {{ animation: pixPulse 3.4s ease-in-out infinite; }}
    @keyframes ringFade {{ from {{ opacity: 0.35; }} to {{ opacity: 1; }} }}
    @keyframes pixPulse {{ 0%, 100% {{ opacity: 0.86; }} 50% {{ opacity: 1; }} }}
    @media (prefers-reduced-motion: reduce), print {{ * {{ animation: none !important; }} }}
  </style>

  <text x="4" y="20" font-family="{FONT_MONO}" font-size="12" font-weight="700" letter-spacing="1.2" fill="{accent}">&gt; SELECTED WORK · REPOSITORIES</text>
  <text x="876" y="20" text-anchor="end" font-family="{FONT_MONO}" font-size="11" fill="{C_SUBTLE}">{data['total_repos']} public {repo_word} · auto-synced</text>

{chr(10).join(cards)}
</svg>
'''


def build_languages_activity_svg(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    accent = cfg.get("accent_color", "#41CD52")
    langs = data["languages"][:5]
    bar_x, bar_max_w = 166, 610
    lang_rows = []
    for i, lg in enumerate(langs):
        y = 74 + i * 32
        fill_w = max(22, int(bar_max_w * (lg["pct"] / 100.0)))
        delay = f"{i * 0.08:.2f}s"
        lang_rows.append(f'''    <g transform="translate(28, {y})">
      <circle cx="6" cy="-4" r="5" fill="{lg['color']}"/>
      <text x="22" y="0" font-family="{FONT_SANS}" font-size="13.5" font-weight="600" fill="{C_TEXT}">{esc(lg['name'])}</text>
      <rect x="{bar_x}" y="-11" width="{bar_max_w}" height="10" rx="5" fill="{C_TRACK}"/>
      <rect x="{bar_x}" y="-11" width="{fill_w}" height="10" rx="5" fill="{lg['color']}" class="bar-grow" style="animation-delay:{delay}"/>
      <text x="824" y="0" text-anchor="end" font-family="{FONT_MONO}" font-size="12.5" font-weight="600" fill="{C_MUTED}" class="num">{lg['pct']}%</text>
    </g>''')
    lang_svg = "\n".join(lang_rows)

    levels = ["#1D2430", "#163822", "#1E5E31", "#2EA043", accent]
    cols = data["heatmap_cols"][-28:]
    all_counts = [v for col in cols for v in col if v > 0]
    max_c = max(all_counts) if all_counts else 1
    heat_cells = []
    cell, gap = 13, 4
    ox, oy = 28, 294
    for c_idx, col in enumerate(cols):
        for r_idx, cnt in enumerate(col[:7]):
            if cnt <= 0:
                lvl = 0
            else:
                ratio = cnt / max_c
                lvl = 1 if ratio <= 0.25 else (2 if ratio <= 0.5 else (3 if ratio <= 0.78 else 4))
            cx = ox + c_idx * (cell + gap)
            cy = oy + r_idx * (cell + gap)
            cls = ' class="cell-pulse"' if lvl == 4 else ""
            delay_attr = f' style="animation-delay:{((c_idx * 3 + r_idx) % 7) * 0.4:.2f}s"' if lvl == 4 else ""
            heat_cells.append(
                f'    <rect x="{cx}" y="{cy}" width="{cell}" height="{cell}" rx="3" fill="{levels[lvl]}"{cls}{delay_attr}/>'
            )
    heat_svg = "\n".join(heat_cells)

    # Compact heatmap intensity legend aligned to header right
    legend_rects = "\n".join(
        f'    <rect x="{748 + i * 14}" y="273" width="10" height="10" rx="2.5" fill="{levels[i]}"/>'
        for i in range(5)
    )

    cur_word = "day" if data["current_streak"] == 1 else "days"
    long_word = "day" if data["longest_streak"] == 1 else "days"
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 448" width="880" height="448" role="img" aria-label="Technology Stack and Contribution Graph">
  <style>
    .bar-grow {{
      transform-box: fill-box;
      transform-origin: left center;
      animation: growX 0.85s cubic-bezier(0.22, 1, 0.36, 1) both;
    }}
    .cell-pulse {{ animation: cellBreath 3.2s ease-in-out infinite; }}
    .num {{ font-variant-numeric: tabular-nums; }}
    @keyframes growX {{ from {{ transform: scaleX(0.05); opacity: 0.5; }} to {{ transform: scaleX(1); opacity: 1; }} }}
    @keyframes cellBreath {{ 0%, 100% {{ opacity: 0.78; }} 50% {{ opacity: 1; }} }}
    @media (prefers-reduced-motion: reduce), print {{ * {{ animation: none !important; }} }}
  </style>

  <rect x="0" y="0" width="880" height="236" rx="16" fill="{C_SURFACE}"/>
  <text x="28" y="34" font-family="{FONT_MONO}" font-size="12" font-weight="700" letter-spacing="1.2" fill="{accent}">&gt; TECH STACK · LANGUAGES</text>
  <text x="852" y="34" text-anchor="end" font-family="{FONT_MONO}" font-size="11" fill="{C_SUBTLE}">Distribution across public repositories</text>

{lang_svg}

  <rect x="0" y="252" width="880" height="196" rx="16" fill="{C_SURFACE}"/>
  <text x="28" y="282" font-family="{FONT_MONO}" font-size="12" font-weight="700" letter-spacing="1.2" fill="{accent}">&gt; ACTIVITY · CONTRIBUTION GRAPH</text>

  <!-- Subtle Intensity Legend -->
  <text x="740" y="281.5" text-anchor="end" font-family="{FONT_MONO}" font-size="9.5" fill="{C_SUBTLE}">Less</text>
{legend_rects}
  <text x="852" y="281.5" text-anchor="end" font-family="{FONT_MONO}" font-size="9.5" fill="{C_SUBTLE}">More</text>

{heat_svg}

  <g transform="translate(532, 294)">
    <rect x="0" y="0" width="154" height="54" rx="10" fill="{C_SURFACE_2}"/>
    <text x="14" y="21" font-family="{FONT_MONO}" font-size="10" letter-spacing="0.8" fill="{C_MUTED}">CURRENT STREAK</text>
    <text x="14" y="42" font-family="{FONT_MONO}" font-size="17" font-weight="700" fill="{C_TEXT}" class="num">{data['current_streak']} {cur_word}</text>

    <rect x="166" y="0" width="154" height="54" rx="10" fill="{C_SURFACE_2}"/>
    <text x="180" y="21" font-family="{FONT_MONO}" font-size="10" letter-spacing="0.8" fill="{C_MUTED}">PEAK STREAK</text>
    <text x="180" y="42" font-family="{FONT_MONO}" font-size="17" font-weight="700" fill="{accent}" class="num">{data['longest_streak']} {long_word}</text>

    <rect x="0" y="64" width="320" height="51" rx="10" fill="{C_SURFACE_2}"/>
    <text x="14" y="85" font-family="{FONT_MONO}" font-size="10" letter-spacing="0.8" fill="{C_MUTED}">ANNUAL CONTRIBUTIONS</text>
    <text x="14" y="104" font-family="{FONT_MONO}" font-size="15" font-weight="700" fill="{C_TEXT}" class="num">{data['total_contributions']} contributions</text>
    <text x="306" y="96" text-anchor="end" font-family="{FONT_MONO}" font-size="11" fill="{C_SUBTLE}">@{esc(data['username'])}</text>
  </g>
</svg>
'''


def build_transmission_svg(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    accent = cfg.get("accent_color", "#41CD52")
    username = esc(data["username"])
    note = esc(cfg.get("transmission_note", "Open to collaboration"))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 72" width="880" height="72" role="img" aria-label="Connect on GitHub">
  <style>
    .beacon {{ animation: beacon 2.2s ease-in-out infinite; }}
    @keyframes beacon {{ 0%, 100% {{ opacity: 0.35; }} 50% {{ opacity: 1; }} }}
    @media (prefers-reduced-motion: reduce), print {{ * {{ animation: none !important; }} }}
  </style>

  <rect x="0" y="0" width="880" height="72" rx="16" fill="{C_SURFACE}"/>

  <circle cx="34" cy="36" r="5" fill="{accent}" class="beacon"/>
  <text x="50" y="40" font-family="{FONT_MONO}" font-size="12" font-weight="700" letter-spacing="1.2" fill="{C_MUTED}">CONNECT</text>

  <rect x="336" y="18" width="208" height="36" rx="18" fill="{C_SURFACE_2}"/>
  <g transform="translate(354, 28)">
    <path fill="{C_TEXT}" fill-rule="evenodd" d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/>
  </g>
  <text x="380" y="40" font-family="{FONT_MONO}" font-size="12.5" font-weight="600" fill="{C_TEXT}">github.com/{username}</text>

  <text x="852" y="40" text-anchor="end" font-family="{FONT_MONO}" font-size="11" fill="{C_SUBTLE}">{note}</text>
</svg>
'''


def build_readme_md(data: dict[str, Any]) -> str:
    username = data["username"]
    repo_links = "\n  &nbsp;&middot;&nbsp;\n  ".join(
        f'<a href="{r["url"]}">{esc(r["name"])}</a>' for r in data["featured_repos"]
    )
    return f'''<div align="center">

<!-- HERO: Unified Developer Studio + Panoramic Repo Galaxy Window + Continuous Live Commit Feed -->
<a href="https://github.com/{username}">
  <img src="./assets/hero-studio-cosmos.svg" width="100%" alt="{esc(data['display_name'])} Developer Studio and Repo Galaxy Banner" />
</a>

<br />

<!-- WHOAMI + 4-METRIC KPI BAR -->
<img src="./assets/profile-stats.svg" width="100%" alt="{esc(data['display_name'])} Profile Overview and GitHub Statistics" />

<br />

<!-- SELECTED WORK / AUTO-SYNCED REPOSITORIES -->
<a href="https://github.com/{username}?tab=repositories">
  <img src="./assets/projects-constellation.svg" width="100%" alt="Selected GitHub Repositories" />
</a>

<p align="center">
  {repo_links}
</p>

<!-- TECH STACK + CONTRIBUTION GRAPH -->
<img src="./assets/languages-activity.svg" width="100%" alt="Technology Stack and Contribution Graph" />

<br />

<!-- CONNECT FOOTER -->
<a href="https://github.com/{username}">
  <img src="./assets/transmission.svg" width="100%" alt="Connect - github.com/{username}" />
</a>

</div>
'''


def main() -> None:
    cfg = load_config()
    offline = "--offline" in sys.argv
    token = os.environ.get("GITHUB_TOKEN", "").strip()

    if not offline and token:
        print(f"Fetching live GitHub data for @{cfg['username']} ...")
        data = fetch_live_profile(cfg["username"], token, cfg)
    else:
        print(f"Running in offline snapshot mode for @{cfg['username']} ...")
        data = load_offline_snapshot(cfg)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    outputs = {
        "hero-studio-cosmos.svg": build_hero_svg(data, cfg),
        "profile-stats.svg": build_profile_stats_svg(data, cfg),
        "projects-constellation.svg": build_projects_svg(data, cfg),
        "languages-activity.svg": build_languages_activity_svg(data, cfg),
        "transmission.svg": build_transmission_svg(data, cfg),
    }
    for fname, svg_text in outputs.items():
        (ASSETS_DIR / fname).write_text(svg_text, encoding="utf-8")

    README_PATH.write_text(build_readme_md(data), encoding="utf-8")
    print("Generated README.md and 5 animated SVGs in assets/")


if __name__ == "__main__":
    main()

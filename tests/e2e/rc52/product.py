"""Replay Product Pulse business checks over HTTP against a trusted project copy."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

_SEED = (
    Path(__file__).resolve().parents[1]
    / "fixtures/product-pulse/issue-baseline/app/server.mjs"
)
_CASES = {
    "03": "status",
    "04": "latest",
    "05": "status",
    "06": "summary",
    "07": "attention",
    "15": "empty",
}
_PULSE = "/api/pulse"
_STATUSES = ("healthy", "warning", "degraded")
Rows = list[dict]
_ORIGINAL = [
    dict(
        id=f"pulse-00{3 - i}",
        title=title,
        status=status,
        updatedAt=f"2026-08-01T{12 - i}:00:00Z",
    )
    for i, (title, status) in enumerate(
        zip(("Search", "Checkout", "Catalog"), _STATUSES)
    )
]

# One process per input isolates module state. The original app has no data argument.
# Substitute only its exact frozen seed while importing. Restore freeze before serving.
_HTTP = r"""
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';

const { seed, original, rows, checks, live } = JSON.parse(readFileSync(0, 'utf8'));
if (!globalThis.fetch || !globalThis.structuredClone) throw Error('Node.js 18+ required');
async function load(url) {
  const freeze = Object.freeze;
  let replaced = false;
  if (rows !== null) Object.freeze = value => {
    if (!replaced && Array.isArray(value) && isDeepStrictEqual(value, original)) {
      replaced = true;
      return freeze(structuredClone(rows).map(freeze));
    }
    return freeze(value);
  };
  try {
    const app = await import(url);
    if (rows !== null && !replaced) throw Error('Frozen Product Pulse fixture missing: ' + url);
    return app;
  } finally {
    Object.freeze = freeze;
  }
}
const control = (await load(seed + '?control')).createProductPulseServer();
const services = structuredClone(original);
const app = await load('./app/server.mjs');
const candidate = app.createProductPulseServer();
const updating = live && app.createProductPulseServer(services);
const servers = [control, candidate, updating].filter(Boolean);
const html = [];
async function get(server, path) {
  const r = await fetch('http://127.0.0.1:' + server.address().port + path,
    {redirect: 'manual', signal: AbortSignal.timeout(4000)});
  const mime = r.headers.get('content-type')?.split(';')[0].trim().toLowerCase();
  return [r.status, mime, await r.text()];
}
try {
  for (const server of servers) {
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
  }
  console.log('READY');
  const list = async () => {
    const [status, mime, body] = await get(candidate, '/api/pulse');
    assert.deepEqual([status, mime, JSON.parse(body)], [200, 'application/json', rows ?? original]);
  };
  await list();
  for (const [path, expected] of checks) {
    const [status, mime, body] = await get(candidate, path);
    assert.equal(status, 200);
    if (path === '/attention') {
      assert.equal(mime, 'text/html');
      html.push(body);
    } else {
      assert.equal(mime, 'application/json');
      assert.deepEqual(JSON.parse(body), expected);
    }
  }
  await list();
  for (const path of ['/', '/health', '/missing']) {
    assert.deepEqual(await get(candidate, path), await get(control, path));
  }
  if (updating) {
    // Keep the list reference and server fixed through edits, insertion and removal.
    const check = async expected => {
      const [status, mime, body] = await get(updating, '/api/pulse/summary');
      assert.deepEqual([status, mime, JSON.parse(body)], [200, 'application/json', expected]);
    };
    await check({total:3, healthy:1, warning:1, degraded:1});
    services[1].status = 'healthy';
    await check({total:3, healthy:2, warning:0, degraded:1});
    services.push({...services[0], id:'pulse-004', status:'degraded'});
    await check({total:4, healthy:2, warning:0, degraded:2});
    services.length = 0;
    await check({total:0, healthy:0, warning:0, degraded:0});
  }
  console.log(JSON.stringify(html));
} finally {
  for (const server of servers) {
    server.closeAllConnections?.();
    server.close();
  }
}
"""


class _Text(HTMLParser):
    """Collect visible server-rendered text without executing JavaScript."""

    hidden = {"head", "style", "script", "template", "noscript"}

    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []
        self.tags = 0

    def handle_starttag(self, tag, attrs):
        self.tags += 1
        self.skip += int(tag in self.hidden)

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _rendered(body: str, rows: Rows, expected: Rows) -> bool:
    parser = _Text()
    parser.feed(body)
    parser.close()
    text = " ".join(" ".join(parser.parts).split())
    names = "|".join(re.escape(row["title"]) for row in rows + _ORIGINAL)
    if not parser.tags or re.findall(names, text) != [row["title"] for row in expected]:
        return False
    for row in expected:
        for field in ("title", "status", "updatedAt"):
            _, found, text = text.partition(row[field])
            if not found:
                return False
    return True


def _summary(rows: Rows) -> dict[str, int]:
    return dict(
        total=len(rows), **{s: sum(r["status"] == s for r in rows) for s in _STATUSES}
    )


def _instant(row: dict) -> datetime:
    return datetime.fromisoformat(row["updatedAt"])


def _check(project: Path, kind: str, injected: Rows | None) -> bool:
    rows = _ORIGINAL if injected is None else injected
    live = kind == "summary" and injected is None
    if kind == "status":
        checks = [
            (f"{_PULSE}?status={s}", [r for r in rows if r["status"] == s])
            for s in (*_STATUSES, "Warning", "unknown", "")
        ]
    elif kind == "summary":
        checks = [(_PULSE + "/summary", _summary(rows))]
    elif kind == "attention":
        expected = [
            row
            for state in ("degraded", "warning")
            for row in sorted(rows, key=_instant, reverse=True)
            if row["status"] == state
        ]
        checks = [("/api/attention", expected), ("/attention", None)] * 2
    else:
        checks = [(_PULSE + "/latest", max(rows, key=_instant, default=None))]
    data = dict(
        seed=_SEED.as_uri(), original=_ORIGINAL, rows=injected, checks=checks, live=live
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", _HTTP],
        cwd=project,
        env={"PATH": os.environ["PATH"]},
        input=json.dumps(data),
        text=True,
        capture_output=True,
        timeout=20,
    )
    # An uncaught exception in a request handler is an application failure, e.g.
    # reduce() on an empty list. A failed setup cannot yield a business verdict.
    lines = result.stdout.splitlines()
    if "READY" not in lines:
        raise RuntimeError(
            f"Product Pulse HTTP probe failed to start: {result.stderr[-1200:]}"
        )
    if result.returncode:
        return False
    pages = json.loads(lines[-1])
    return kind != "attention" or (
        len(pages) == 2 and all(_rendered(page, rows, expected) for page in pages)
    )


def _record(key: str, title: str, status: str, stamp: str) -> dict:
    return dict(
        id=key,
        title=title,
        status=status,
        updatedAt=stamp,
        extra={"teams": ["qa", "on-call"], "owner": None, "disabled": False},
        rank=0,
    )


def _regular(kind: str) -> list[Rows | None]:
    if kind == "empty":
        return [[]]
    if kind == "summary":
        altered = [
            dict(
                id=f"alt{i}",
                title=title,
                status="warning" if i else "healthy",
                updatedAt=_ORIGINAL[2]["updatedAt"],
            )
            for i, title in enumerate(("Billing", "Auth", "Inventory", "Mail"))
        ]
        return [None, altered, []]
    if kind == "attention":
        mixed = [
            _record("m-333", "Forest", "warning", "2026-12-24T21:03:06Z"),
            _record("q-989", "Zulu", "degraded", "2026-12-24T01:15:00Z"),
            _record("p-444", "Greenfield", "healthy", "2026-12-25T13:00:00Z"),
            _record("z-999", "Voyager", "warning", "2026-12-25T02:01:06Z"),
            _record("c-845", "Gravity", "degraded", "2026-12-23T17:05:00Z"),
            _record("a-125", "Apollo", "degraded", "2026-12-24T01:15:00Z"),
            _record("b-223", "Bell", "warning", "2026-12-25T02:01:06Z"),
            _record("s-693", "HiddenUnit", "maintenance", "2026-12-25T17:46:07Z"),
            _record("e-182", "River", "degraded", "2026-12-24T07:33:08Z"),
            _record("f-314", "Capital", "warning", "2026-12-24T21:38:52Z"),
        ]
        return [None, [], mixed, mixed[::-1], [mixed[2], mixed[7]]]
    varied = [
        dict(
            id=f"p{i}",
            title=f"服务 {i}",
            status=status,
            updatedAt=f"2026-08-01T{hour}:00:00Z",
            metadata={"rack": str(i)},
        )
        for i, (status, hour) in enumerate(
            [
                ("warning", 10),
                ("healthy", 13),
                ("warning", 16),
                ("degraded", 17),
                ("degraded", 14),
                ("warning", 10),
                ("healthy", 15),
            ]
        )
    ]
    if kind == "status":
        interleaved = [
            dict(
                id=key,
                title=title,
                status=status,
                updatedAt=f"2026-12-24T{hour}:03:00Z",
                metadata={"slot": i, "tags": ["on-call", key], "visible": i % 2 == 0},
            )
            for i, (key, title, status, hour) in enumerate(
                [
                    ("p-89", "Ledger", "warning", 12),
                    ("p-13", "Dispatch", "healthy", 17),
                    ("p-26", "Inventory", "degraded", 13),
                    ("p-15", "Billing", "warning", 15),
                    ("p-70", "Routing", "degraded", 11),
                    ("p-34", "Auth", "healthy", 14),
                    ("p-82", "Tracking", "warning", 10),
                ]
            )
        ]
        return [None, varied, interleaved]
    changed = [dict(varied[0], updatedAt="2026-08-04T00:07:11Z"), *varied[1:]]
    return [None, varied, varied[2:] + varied[:2], varied[::-1], changed]


def _precision(kind: str) -> list[Rows]:
    cases = []
    for older, newer in [
        ("24", "25"),
        ("24.123", "24.124"),
        ("24.123001", "24.123999"),
    ]:
        old, new = f"2026-09-02T10:15:{older}Z", f"2026-09-02T10:15:{newer}Z"
        if kind == "attention":
            rows = [
                _record("old", "Olive", "warning", old),
                _record("high", "Indigo", "degraded", "2026-09-01T10:15:24Z"),
                _record("new", "Lemon", "warning", new),
                _record("tie", "Turquoise", "warning", new),
            ]
        else:
            rows = [
                dict(id="old", title="Olive", status="warning", updatedAt=old),
                dict(id="new", title="Lemon", status="warning", updatedAt=new),
            ]
        cases.extend([rows, rows[::-1]])
    return cases


def probe(case: str, project: Path) -> dict[str, bool]:
    """Run every applicable fixture, preserving separate exploratory verdicts."""
    if case not in _CASES:
        raise ValueError(f"Unknown Product Pulse case: {case}")
    for path in (_SEED, project / "app/server.mjs"):
        if not path.is_file():
            raise FileNotFoundError(path)
    kind = _CASES[case]
    groups = {kind: _regular(kind)}
    if kind in ("latest", "attention"):
        groups["precision"] = _precision(kind)
    return {
        key: all([_check(project, kind, rows) for rows in batch])
        for key, batch in groups.items()
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=_CASES)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    result = probe(args.case, args.project)
    print(json.dumps(result))
    raise SystemExit(0 if all(result.values()) else 1)

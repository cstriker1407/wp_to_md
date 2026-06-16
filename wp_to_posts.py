#!/usr/bin/env python3
"""
wp_to_posts.py  –  WordPress .wpress → Markdown pipeline

Converts a WordPress backup (.wpress from All-in-One WP Migration) into a
directory of clean Markdown files, ready for AI post-processing or publishing.

Pipeline (three stages, all run by default):
  Stage 1 · Extract   .wpress archive  →  <work_dir>/database.sql + uploads/
  Stage 2 · Convert   SQL + images     →  <output_dir>/YYYY/MM/slug/index.md
  Stage 3 · Optimize  index.md         →  <output_dir>/YYYY/MM/slug/index_optimize.md

Output layout:
  <output_dir>/
    YYYY/
      MM/
        post-slug/
          index.md           raw Markdown + YAML frontmatter
          index_optimize.md  rule-cleaned Markdown with archive header block
          image.jpg          images referenced in the post (copied here)

Usage:
  python wp_to_posts.py site.wpress ./wp_posts
  python wp_to_posts.py site.wpress ./wp_posts --site-name "My Blog"
  python wp_to_posts.py site.wpress ./wp_posts --work-dir /tmp/wp_work
  python wp_to_posts.py site.wpress ./wp_posts --skip-extract    # stage 1 already done
  python wp_to_posts.py site.wpress ./wp_posts --only-optimize   # skip stages 1+2
  python wp_to_posts.py site.wpress ./wp_posts --force-optimize  # overwrite existing

Requirements:
  pip install markdownify
"""

import os
import re
import sys
import html as html_lib
import json
import shutil
import logging
import argparse
from datetime import datetime
import markdownify


# ══════════════════════════════════════════════════════════════════════════════
# Logging
# ══════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s  %(levelname)-8s  %(message)s',
    datefmt='%H:%M:%S',
)
log = logging.getLogger('wp_to_posts')


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 1 · EXTRACT .wpress ARCHIVE
# ══════════════════════════════════════════════════════════════════════════════
#
# .wpress format: each entry = 4377-byte header followed by file data.
#
#   header layout:
#     bytes   0-254  : filename      (255 bytes, null-padded)
#     bytes 255-268  : filesize      (14 bytes, ASCII decimal)
#     bytes 269-280  : unix mtime    (12 bytes, ASCII)
#     bytes 281-4376 : directory     (4096 bytes, null-padded)
#
#   full path = directory.rstrip('/') + '/' + filename

_WPRESS_HEADER = 4377


def _parse_wpress_header(raw: bytes) -> tuple[str, int]:
    """Decode one .wpress entry header. Returns (full_path, filesize)."""
    filename  = raw[0:255].rstrip(b'\x00').decode('utf-8', errors='replace')
    size_str  = raw[255:269].rstrip(b'\x00').decode('ascii', errors='replace').strip()
    filesize  = int(size_str) if size_str.isdigit() else 0
    directory = raw[281:4377].rstrip(b'\x00').decode('utf-8', errors='replace').strip()
    full_path = (directory.rstrip('/') + '/' + filename) if (directory and directory != '.') else filename
    return full_path, filesize


def stage_extract(wpress_path: str, work_dir: str) -> int:
    """
    Stage 1: unpack database.sql and uploads/ from a .wpress archive.
    All other files (PHP, themes, plugins) are skipped.
    Returns the number of files extracted.
    """
    os.makedirs(work_dir, exist_ok=True)
    extracted = skipped = 0

    log.info('[Stage 1] Extracting archive')
    log.info('          Input : %s', wpress_path)
    log.info('          Output: %s', work_dir)

    with open(wpress_path, 'rb') as fh:
        while True:
            header = fh.read(_WPRESS_HEADER)
            if not header or len(header) < _WPRESS_HEADER:
                break

            full_path, filesize = _parse_wpress_header(header)
            if not full_path:
                break

            want = (full_path == 'database.sql' or full_path.startswith('uploads/'))
            if want:
                out_path = os.path.join(work_dir, full_path.replace('/', os.sep))
                os.makedirs(os.path.dirname(out_path), exist_ok=True)
                with open(out_path, 'wb') as out:
                    out.write(fh.read(filesize))
                extracted += 1
                if extracted % 500 == 0:
                    log.info('          … %d files extracted', extracted)
            else:
                fh.seek(filesize, 1)
                skipped += 1

    log.info('[Stage 1] Done – %d extracted, %d skipped', extracted, skipped)
    return extracted


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 2 · SQL + UPLOADS → index.md
# ══════════════════════════════════════════════════════════════════════════════

# ── MySQL string / row parsing ────────────────────────────────────────────────

def _unescape_mysql(s: str) -> str:
    return (s.replace("\\'", "'")
             .replace('\\"', '"')
             .replace('\\\\', '\\')
             .replace('\\n', '\n')
             .replace('\\r', '\r')
             .replace('\\t', '\t')
             .replace('\\0', '\0'))


def _parse_mysql_row(row_str: str) -> list:
    """Parse a single MySQL VALUES row string like (1,'hello',NULL,42)."""
    row_str = row_str.strip().lstrip('(').rstrip(')')
    values, i = [], 0
    while i < len(row_str):
        c = row_str[i]
        if c == "'":
            i += 1
            buf = []
            while i < len(row_str):
                ch = row_str[i]
                if ch == '\\' and i + 1 < len(row_str):
                    buf.append(ch); buf.append(row_str[i + 1]); i += 2
                elif ch == "'":
                    i += 1
                    if i < len(row_str) and row_str[i] == "'":
                        buf.append("'"); i += 1
                    else:
                        break
                else:
                    buf.append(ch); i += 1
            values.append(_unescape_mysql(''.join(buf)))
        elif row_str[i:i+4] == 'NULL':
            values.append(None); i += 4
        else:
            j = i
            while j < len(row_str) and row_str[j] != ',':
                j += 1
            token = row_str[i:j].strip()
            try:
                values.append(int(token))
            except ValueError:
                try:
                    values.append(float(token))
                except ValueError:
                    values.append(token)
            i = j
        if i < len(row_str) and row_str[i] == ',':
            i += 1
    return values


def _parse_create_columns(sql: str, table: str) -> list[str]:
    """Extract ordered column names from a CREATE TABLE statement."""
    m = re.search(
        rf'CREATE TABLE `{re.escape(table)}`\s*\((.*?)\)\s*ENGINE',
        sql, re.DOTALL | re.IGNORECASE,
    )
    if not m:
        return []
    cols = []
    for line in m.group(1).split('\n'):
        line = line.strip()
        cm = re.match(r'`(\w+)`', line)
        if cm and not re.match(r'(PRIMARY|KEY|UNIQUE|INDEX)\b', line):
            cols.append(cm.group(1))
    return cols


def _parse_table(sql: str, table: str) -> list[dict]:
    """Return all rows from INSERT INTO `table` as a list of dicts."""
    columns = _parse_create_columns(sql, table)
    if not columns:
        log.warning('No CREATE TABLE found for: %s', table)
        return []

    rows = []
    pattern = rf"INSERT INTO `{re.escape(table)}`\s+VALUES\s+"
    for ins_m in re.finditer(pattern, sql, re.IGNORECASE):
        start = ins_m.end()
        # Walk to the end of this INSERT block (respecting string literals)
        depth, i = 0, start
        while i < len(sql):
            if sql[i] == '(':
                depth += 1
            elif sql[i] == ')':
                depth -= 1
                if depth == 0:
                    break
            elif sql[i] == "'":
                i += 1
                while i < len(sql):
                    if sql[i] == '\\':
                        i += 2
                    elif sql[i] == "'":
                        break
                    else:
                        i += 1
            i += 1
        block = sql[start:i + 1]

        # Extract individual row groups (...)
        j = 0
        while j < len(block):
            mo = re.search(r'\(', block[j:])
            if not mo:
                break
            s = j + mo.start()
            depth2, k = 0, s
            while k < len(block):
                ch = block[k]
                if ch == "'":
                    k += 1
                    while k < len(block):
                        if block[k] == '\\':
                            k += 2
                        elif block[k] == "'":
                            break
                        else:
                            k += 1
                elif ch == '(':
                    depth2 += 1
                elif ch == ')':
                    depth2 -= 1
                    if depth2 == 0:
                        break
                k += 1
            try:
                vals = _parse_mysql_row(block[s:k + 1])
                if vals:
                    rows.append({col: vals[ci] if ci < len(vals) else None
                                 for ci, col in enumerate(columns)})
            except Exception:
                pass
            j = k + 1
    return rows


# ── Helpers: slug, images, shortcodes ────────────────────────────────────────

def _slugify(text: str) -> str:
    text = re.sub(r'[^\w\s-]', '', text.lower())
    return re.sub(r'-+', '-', re.sub(r'[\s_]+', '-', text)).strip('-')[:80]


def _url_to_uploads_rel(url: str) -> str | None:
    m = re.search(r'wp-content/uploads/(.+)', url)
    return ('uploads/' + m.group(1)) if m else None


def _copy_image(rel: str, uploads_dir: str, post_dir: str) -> str | None:
    """Copy an image from uploads/ to the post directory. Returns basename or None."""
    src = os.path.join(uploads_dir, rel[len('uploads/'):].replace('/', os.sep))
    if not os.path.exists(src):
        return None
    dst = os.path.join(post_dir, os.path.basename(src))
    if not os.path.exists(dst):
        shutil.copy2(src, dst)
    return os.path.basename(dst)


def _clean_shortcodes(html: str) -> str:
    html = re.sub(r'\[caption[^\]]*\](.*?)\[/caption\]', r'\1', html, flags=re.DOTALL)
    html = re.sub(r'\[gallery[^\]]*\]', '', html)
    html = re.sub(r'\[\/?(?:embed|video|audio|playlist|wp_caption)[^\]]*\]', '', html)
    html = re.sub(r'\[/?[a-z_]+[^\]]*\]', '', html)
    return html


# ── HTML → Markdown ───────────────────────────────────────────────────────────

def _html_to_markdown(html: str, post_dir: str, uploads_dir: str, site_url: str) -> str:
    def _fix_img(m):
        prefix, url, closing = m.group(1), m.group(2), m.group(3)
        rel = _url_to_uploads_rel(url)
        if rel:
            local = _copy_image(rel, uploads_dir, post_dir)
            if local:
                return prefix + local + closing
        return m.group(0)

    html = re.sub(r'(<img[^>]+src=["\'])([^"\']+)(["\'])', _fix_img, html)
    html = _clean_shortcodes(html)
    md = markdownify.markdownify(
        html,
        heading_style=markdownify.ATX,
        bullets='-',
        code_language='',
        strip=['script', 'style'],
    )
    return re.sub(r'\n{3,}', '\n\n', md).strip()


def _build_frontmatter(title: str, date_str: str, tags: list, categories: list) -> str:
    def _esc(s: str) -> str:
        return html_lib.unescape(s).replace('"', '\\"')
    lines = ['---', f'title: "{_esc(title)}"', f'date: {date_str}']
    if categories:
        lines.append('categories:')
        lines += [f'  - "{_esc(c)}"' for c in categories]
    if tags:
        lines.append('tags:')
        lines += [f'  - "{_esc(t)}"' for t in tags]
    lines.append('---')
    return '\n'.join(lines)


# ── Stage 2 runner ────────────────────────────────────────────────────────────

def stage_convert(work_dir: str, output_dir: str, site_url: str = '') -> tuple[int, int]:
    """
    Stage 2: parse database.sql and write YYYY/MM/slug/index.md for each post.
    Returns (success_count, error_count).
    """
    sql_path    = os.path.join(work_dir, 'database.sql')
    uploads_dir = os.path.join(work_dir, 'uploads')

    log.info('[Stage 2] Converting SQL → Markdown')
    log.info('          SQL : %s  (%.1f MB)', sql_path, os.path.getsize(sql_path) / 1_048_576)

    sql = open(sql_path, encoding='utf-8', errors='replace').read()

    # Auto-detect site URL (All-in-One WP Migration uses SERVMASK_PREFIX_ tables)
    if not site_url:
        m = re.search(r"INSERT INTO `\w+_options` VALUES \(\d+,'siteurl','([^']+)'", sql)
        site_url = m.group(1).rstrip('/') if m else ''
    log.info('          Site URL : %s', site_url or '(not found)')

    # Parse all required tables
    log.info('          Parsing WordPress tables…')
    posts     = _parse_table(sql, 'SERVMASK_PREFIX_posts')
    terms     = {t['term_id']: t for t in _parse_table(sql, 'SERVMASK_PREFIX_terms')}
    tax_by_id = {t['term_taxonomy_id']: t for t in _parse_table(sql, 'SERVMASK_PREFIX_term_taxonomy')}
    rels      = _parse_table(sql, 'SERVMASK_PREFIX_term_relationships')

    # Build post → tags / categories mapping
    post_tags, post_cats = {}, {}
    for rel in rels:
        pid  = rel.get('object_id')
        tax  = tax_by_id.get(rel.get('term_taxonomy_id'))
        term = terms.get(tax['term_id']) if tax else None
        if not term:
            continue
        bucket = post_tags if tax['taxonomy'] == 'post_tag' else (
                 post_cats if tax['taxonomy'] == 'category' else None)
        if bucket is not None:
            bucket.setdefault(pid, []).append(term.get('name', ''))

    published = [p for p in posts
                 if p.get('post_status') == 'publish' and p.get('post_type') == 'post']
    log.info('          Published posts: %d  (total rows: %d)', len(published), len(posts))

    os.makedirs(output_dir, exist_ok=True)
    ok = errors = 0

    for post in published:
        try:
            pid      = post.get('ID') or post.get('id')
            title    = post.get('post_title') or 'Untitled'
            content  = post.get('post_content') or ''
            slug     = post.get('post_name') or _slugify(title)
            date_raw = str(post.get('post_date') or '')
            tags     = post_tags.get(pid, [])
            cats     = post_cats.get(pid, [])

            try:
                dt = datetime.strptime(date_raw.split('.')[0], '%Y-%m-%d %H:%M:%S')
                year, month, date_str = dt.strftime('%Y'), dt.strftime('%m'), dt.strftime('%Y-%m-%d')
            except ValueError:
                year, month, date_str = '0000', '00', date_raw

            safe_slug = _slugify(slug) or _slugify(title) or f'post-{pid}'
            post_dir  = os.path.join(output_dir, year, month, safe_slug)
            os.makedirs(post_dir, exist_ok=True)

            md = _html_to_markdown(content, post_dir, uploads_dir, site_url)
            with open(os.path.join(post_dir, 'index.md'), 'w', encoding='utf-8') as f:
                f.write(_build_frontmatter(title, date_str, tags, cats) + '\n\n' + md + '\n')

            ok += 1
            if ok <= 3 or ok % 100 == 0:
                log.info('  [%d] %s/%s/%s', ok, year, month, safe_slug)

        except Exception as e:
            errors += 1
            log.error('  post %s: %s', post.get('ID'), e)

    log.info('[Stage 2] Done – %d converted, %d errors', ok, errors)
    return ok, errors


# ══════════════════════════════════════════════════════════════════════════════
# STAGE 3 · RULE-BASED MARKDOWN OPTIMIZATION → index_optimize.md
# ══════════════════════════════════════════════════════════════════════════════

# ── Code language auto-detection ──────────────────────────────────────────────

_LANG_SIGNATURES = [
    ('python',     ['#!/usr/bin/python', 'import os', 'import sys', '\ndef ',
                    'if __name__', 'print(', '\nelif ', '\nclass ', 'self.']),
    ('bash',       ['#!/bin/bash', '#!/bin/sh', 'apt-get', 'yum install',
                    'sudo ', 'chmod ', 'wget ', 'curl ', 'systemctl',
                    ' | grep', ' | awk', ' | sed', 'echo $', 'export ']),
    ('cpp',        ['#include ', 'std::', 'nullptr', 'typedef struct',
                    'unsigned int ', '#pragma once', 'template<']),
    ('c',          ['#include <stdio', '#include <stdlib', '#include <string.h',
                    'int main(int argc', 'void *', 'malloc(', 'free(']),
    ('java',       ['public class ', 'import java.', 'System.out.', '@Override',
                    'public static void main', 'android.']),
    ('javascript', ['function(', 'console.log', 'document.', 'window.',
                    '$(function', '=> {', 'require(', 'module.exports']),
    ('html',       ['<!DOCTYPE', '<html', '<head>', '<body>', '<div', '<script']),
    ('sql',        ['SELECT ', 'INSERT INTO', 'CREATE TABLE', 'WHERE ', 'JOIN ']),
    ('makefile',   ['$(CC)', '$(MAKE)', '.PHONY', '\t$(CC)']),
    ('yaml',       ['---\nname:', 'kind: ', 'apiVersion: ']),
    ('lua',        ['function ', 'local ', 'end\n', 'then\n', 'ipairs(']),
    ('go',         ['package main', 'func main(', ':= ', 'fmt.Println']),
    ('rust',       ['fn main()', 'let mut ', 'println!(', 'use std::']),
]


def _detect_language(code: str) -> str:
    if not code.strip():
        return ''
    # Directory tree → no tag
    if sum(1 for l in code.splitlines() if re.search(r'[├│└]', l)) >= 2:
        return ''
    # C++ class heuristic
    if re.search(r'\bpublic:\s*$|\bclass \w[\w:]*\s*(:|{)', code, re.MULTILINE):
        return 'cpp'
    for lang, signs in _LANG_SIGNATURES:
        if any(s in code for s in signs):
            return lang
    # Shell prompt heuristic
    first = code.strip().splitlines()[0] if code.strip() else ''
    if re.match(r'^[\$#%>]\s', first):
        return 'bash'
    # JSON heuristic
    stripped = code.strip()
    if stripped and stripped[0] in '{[':
        try:
            json.loads(stripped)
            return 'json'
        except Exception:
            pass
    return ''


# ── Code block cleanup ────────────────────────────────────────────────────────

_FENCE_RE = re.compile(r'(```[^\n]*)\n(.*?)\n(```[ \t]*)', re.DOTALL)


def _optimize_code_block(fence_line: str, code: str) -> str:
    """Remove blank lines (HTML artefacts) and auto-tag untagged blocks."""
    lang = fence_line.lstrip('`').strip()
    lines = [l for l in code.splitlines() if l.strip()]
    code_body = '\n'.join(lines)
    if not code_body:
        return ''
    if not lang:
        lang = _detect_language(code_body)
    return f'```{lang}\n{code_body}\n```'


# ── List normalization ────────────────────────────────────────────────────────

_NUM_ITEM_RE = re.compile(r'^(?:\*\*)?(\d+)[）)、]\s*\*?\*?(.*?)\*?\*?$')
_BULLET_RE   = re.compile(r'^[·•]\s+(.+)$')


def _convert_lists(text: str) -> str:
    """Convert Chinese-style numbered / bullet items to standard Markdown lists."""
    lines, out, i = text.split('\n'), [], 0
    while i < len(lines):
        line = lines[i]

        # Ordered list
        m = _NUM_ITEM_RE.match(line.strip())
        if m:
            nums, items, j = [int(m.group(1))], [m.group(2).strip()], i + 1
            while j < len(lines):
                nxt = lines[j]
                if not nxt.strip() and j + 1 < len(lines):
                    m2 = _NUM_ITEM_RE.match(lines[j + 1].strip())
                    if m2:
                        j += 1; nums.append(int(m2.group(1))); items.append(m2.group(2).strip()); j += 1; continue
                    break
                m2 = _NUM_ITEM_RE.match(nxt.strip())
                if m2:
                    nums.append(int(m2.group(1))); items.append(m2.group(2).strip()); j += 1
                else:
                    break
            if len(items) >= 2:
                out.extend(f'{n}. {item}' for n, item in zip(nums, items))
                i = j; continue

        # Unordered list
        mb = _BULLET_RE.match(line)
        if mb:
            items, j = [mb.group(1)], i + 1
            while j < len(lines):
                mb2 = _BULLET_RE.match(lines[j])
                if mb2:
                    items.append(mb2.group(1)); j += 1
                else:
                    break
            if len(items) >= 2:
                out.extend(f'- {item}' for item in items)
                i = j; continue

        out.append(line)
        i += 1
    return '\n'.join(out)


# ── Blockquote conversion ─────────────────────────────────────────────────────

_BQ_PREFIX_RE = re.compile(
    r'^(注[意]?[：:]\s*|提示[：:]\s*|警告[：:]\s*|PS[：:]\s*'
    r'|Note[：:]\s*|WARNING[：:]\s*|TIP[：:]\s*)',
    re.IGNORECASE,
)


def _convert_blockquotes(text: str) -> str:
    """Wrap note/warning/tip paragraphs in Markdown blockquotes."""
    return '\n'.join(
        ('> ' + l.strip()) if _BQ_PREFIX_RE.match(l.strip()) and len(l.strip()) > 4 else l
        for l in text.split('\n')
    )


# ── Heading normalization ─────────────────────────────────────────────────────

def _shift_headings(text: str) -> str:
    """Shift all headings down one level (H1→H2 … H5→H6) so body has no H1."""
    return re.sub(
        r'^(#{1,6})( .+)$',
        lambda m: '#' * min(len(m.group(1)) + 1, 6) + m.group(2),
        text, flags=re.MULTILINE,
    )


# ── Text segment processor ────────────────────────────────────────────────────

def _process_text(text: str, shift_headings: bool) -> str:
    text = '\n'.join(l.rstrip() for l in text.split('\n'))
    text = _convert_lists(text)
    text = _convert_blockquotes(text)
    if shift_headings:
        text = _shift_headings(text)
    # Ensure blank line before/after headings
    text = re.sub(r'([^\n])\n(#{1,6} )',  r'\1\n\n\2', text)
    text = re.sub(r'(#{1,6} [^\n]+)\n([^\n#])', r'\1\n\n\2', text)
    # Collapse excess blank lines
    return re.sub(r'\n{3,}', '\n\n', text)


# ── Frontmatter helpers ───────────────────────────────────────────────────────

def _split_frontmatter(raw: str) -> tuple[str, str]:
    m = re.match(r'^(---\n.*?\n---)\n', raw, re.DOTALL)
    return (m.group(1), raw[m.end():]) if m else ('', raw)


def _fm_field(fm: str, pattern: str) -> str:
    m = re.search(pattern, fm, re.MULTILINE)
    return m.group(1).strip() if m else ''


def _fm_list(fm: str, key: str) -> list[str]:
    m = re.search(rf'^{key}:\s*\n((?:  - .+\n?)+)', fm, re.MULTILINE)
    if not m:
        return []
    return [re.sub(r'^  - "?(.+?)"?\s*$', r'\1', l)
            for l in m.group(1).splitlines() if l.strip()]


def _make_header_block(fm: str, site_name: str) -> str:
    """Build the archive-header blockquote that goes at the top of index_optimize.md."""
    date  = _fm_field(fm, r'^date:\s*(\S+)')
    title = _fm_field(fm, r'^title:\s*"?(.+?)"?\s*$')
    cats  = _fm_list(fm, 'categories')
    tags  = _fm_list(fm, 'tags')

    line1 = f'> **[Archive]** Originally published on {site_name}. For reference only.'
    parts = []
    if date:  parts.append(f'**Date:** `{date}`')
    if title: parts.append(f'**Title:** {title}')
    if cats:  parts.append('**Categories:** ' + ' / '.join(cats))
    if tags:  parts.append('**Tags:** ' + ' · '.join(f'`{t}`' for t in tags))
    line2 = '> ' + '  |  '.join(parts)

    return line1 + '  \n' + line2 + '\n\n---'


# ── Single-file optimizer ─────────────────────────────────────────────────────

def _optimize(raw: str, site_name: str) -> str:
    raw = raw.replace('\r\n', '\n').replace('\r', '\n').replace('\xa0', ' ')
    fm, body = _split_frontmatter(raw)

    # Shift headings only if body contains at least one H1
    text_only   = _FENCE_RE.sub('', body)
    need_shift  = bool(re.search(r'^# [^#]', text_only, re.MULTILINE))

    # Interleave text / code segments
    parts, last = [], 0
    for m in _FENCE_RE.finditer(body):
        if m.start() > last:
            parts.append(_process_text(body[last:m.start()], need_shift).strip('\n'))
        block = _optimize_code_block(m.group(1), m.group(2))
        if block:
            parts.append(block)
        last = m.end()
    if last < len(body):
        parts.append(_process_text(body[last:], need_shift).strip('\n'))

    body = re.sub(r'\n{3,}', '\n\n', '\n\n'.join(p for p in parts if p)).strip()

    if fm:
        return _make_header_block(fm, site_name) + '\n\n' + body + '\n'
    return body + '\n'


# ── Stage 3 runner ────────────────────────────────────────────────────────────

def stage_optimize(output_dir: str, site_name: str, force: bool = False) -> tuple[int, int]:
    """
    Stage 3: write index_optimize.md next to each index.md.
    Returns (success_count, error_count).
    """
    log.info('[Stage 3] Optimizing posts in: %s', output_dir)

    post_dirs = []
    for root, dirs, files in os.walk(output_dir):
        dirs.sort()
        if 'index.md' in files:
            post_dirs.append(root)

    total = len(post_dirs)
    log.info('          Found %d posts', total)

    ok = errors = 0
    for root in post_dirs:
        dst = os.path.join(root, 'index_optimize.md')
        if os.path.exists(dst) and not force:
            continue
        try:
            raw    = open(os.path.join(root, 'index.md'), encoding='utf-8').read()
            result = _optimize(raw, site_name)
            open(dst, 'w', encoding='utf-8').write(result)
            ok += 1
            if ok <= 3 or ok % 100 == 0:
                log.info('  [%d/%d] %s', ok, total, os.path.relpath(root, output_dir))
        except Exception as e:
            errors += 1
            log.error('  %s: %s', root, e)

    log.info('[Stage 3] Done – %d optimized, %d errors', ok, errors)
    return ok, errors


# ══════════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════════

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog='wp_to_posts',
        description='Convert a WordPress .wpress backup into organized Markdown files.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument('wpress',
                   help='path to .wpress backup file')
    p.add_argument('output_dir',
                   help='root output directory (will be created if needed)')

    p.add_argument('--work-dir', metavar='DIR',
                   help='temp dir for extracted SQL + uploads (default: <output_dir>/.work)')
    p.add_argument('--site-name', metavar='NAME', default='',
                   help='blog name shown in archive header (auto-detected from SQL if omitted)')
    p.add_argument('--site-url', metavar='URL', default='',
                   help='site URL for image path resolution (auto-detected from SQL if omitted)')

    p.add_argument('--skip-extract', action='store_true',
                   help='skip Stage 1 — work-dir already has database.sql + uploads/')
    p.add_argument('--only-optimize', action='store_true',
                   help='skip Stages 1+2 — only (re)generate index_optimize.md files')
    p.add_argument('--force-optimize', action='store_true',
                   help='overwrite existing index_optimize.md files in Stage 3')
    p.add_argument('--verbose', '-v', action='store_true',
                   help='show DEBUG-level messages')
    return p


def main() -> None:
    args       = _build_parser().parse_args()
    wpress     = args.wpress
    output_dir = args.output_dir
    work_dir   = args.work_dir or os.path.join(output_dir, '.work')
    site_name  = args.site_name
    site_url   = args.site_url

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    if not args.only_optimize and not os.path.isfile(wpress):
        log.error('Input file not found: %s', wpress)
        sys.exit(1)

    log.info('=' * 60)
    log.info('wp_to_posts  –  WordPress → Markdown pipeline')
    log.info('=' * 60)

    # Stage 1 – extract
    if not args.only_optimize and not args.skip_extract:
        stage_extract(wpress, work_dir)

    # Stage 2 – convert
    if not args.only_optimize:
        ok, errors = stage_convert(work_dir, output_dir, site_url)
        if not ok:
            log.error('Stage 2 produced no output – aborting.')
            sys.exit(1)
        # Auto-detect site name from SQL if not provided via CLI
        if not site_name:
            sql_snippet = open(os.path.join(work_dir, 'database.sql'),
                               encoding='utf-8', errors='replace').read(200_000)
            m = re.search(r"'blogname','([^']+)'", sql_snippet)
            if m:
                site_name = m.group(1)
                log.info('Auto-detected site name: %s', site_name)

    # Stage 3 – optimize
    stage_optimize(output_dir, site_name or 'My Blog', force=args.force_optimize)

    log.info('=' * 60)
    log.info('All done.  Output: %s', output_dir)
    log.info('=' * 60)


if __name__ == '__main__':
    main()

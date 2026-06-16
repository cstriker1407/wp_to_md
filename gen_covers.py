#!/usr/bin/env python3
"""
gen_covers.py  –  Generate word-cloud-style cover images from keyword files

Reads cover_keywords.md (one keyword per line) in each post directory and
produces a cover.png suitable for blog thumbnails and social sharing.

Cover layout:
  · Dark background (deterministic per article, seeded by keywords)
  · Keywords scattered across the image in varied sizes and bright colors
  · Site name watermark at the bottom

Usage:
  python gen_covers.py <posts_dir>                  # skip existing covers
  python gen_covers.py <posts_dir> --force          # overwrite all covers
  python gen_covers.py <posts_dir> --one <dir>      # single article (test)
  python gen_covers.py <posts_dir> --site "My Blog" # custom watermark text
  python gen_covers.py <posts_dir> --size 1200x628  # custom image size

Requirements:
  pip install Pillow
"""

import os
import sys
import math
import random
import logging
import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


# ══════════════════════════════════════════════════════════════════════════════
# Logging
# ══════════════════════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s  %(levelname)-8s  %(message)s',
    datefmt='%H:%M:%S',
)
log = logging.getLogger('gen_covers')


# ══════════════════════════════════════════════════════════════════════════════
# Constants & defaults
# ══════════════════════════════════════════════════════════════════════════════

DEFAULT_SIZE = (1200, 628)

# Dark backgrounds – chosen deterministically per article
DARK_BACKGROUNDS = [
    '#0d1b2a', '#1a1a2e', '#16213e', '#0f3460',
    '#1b1b2f', '#2c003e', '#1a0a00', '#003333',
    '#0a0a0a', '#1c1c1c', '#1a2a1a', '#2a1a1a',
    '#0d2137', '#1d1135', '#0a1628', '#162032',
]

# Font search order (Chinese + Latin coverage)
FONT_CANDIDATES = [
    r'C:\Windows\Fonts\msyh.ttc',      # Microsoft YaHei
    r'C:\Windows\Fonts\msyhbd.ttc',    # Microsoft YaHei Bold
    r'C:\Windows\Fonts\simhei.ttf',    # SimHei
    r'C:\Windows\Fonts\simsun.ttc',    # SimSun
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',   # Linux WQY
    '/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc',
]


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════

def _load_font(size: int) -> ImageFont.FreeTypeFont:
    """Return the first available font at the requested size, or the default."""
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    log.debug('No TrueType font found – falling back to PIL default.')
    return ImageFont.load_default()


def _bright_color(seed: object) -> str:
    """Return a bright HSV color (readable on dark background) from the given seed."""
    rng = random.Random(seed)
    h = rng.random()
    s = rng.uniform(0.35, 0.85)
    v = rng.uniform(0.78, 1.0)
    i = int(h * 6)
    f = h * 6 - i
    p, q, t = v * (1 - s), v * (1 - f * s), v * (1 - (1 - f) * s)
    rgb = [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i % 6]
    return '#{:02x}{:02x}{:02x}'.format(int(rgb[0] * 255), int(rgb[1] * 255), int(rgb[2] * 255))


def _parse_size(size_str: str) -> tuple[int, int]:
    """Parse a 'WxH' string into (width, height). Raises ValueError on bad input."""
    parts = size_str.lower().split('x')
    if len(parts) != 2:
        raise ValueError(f'Invalid size format: {size_str!r}  (expected WxH, e.g. 1200x628)')
    return int(parts[0]), int(parts[1])


# ══════════════════════════════════════════════════════════════════════════════
# Cover generator
# ══════════════════════════════════════════════════════════════════════════════

def make_cover(
    keywords_file: str,
    output_path: str,
    size: tuple[int, int] = DEFAULT_SIZE,
    site_name: str = '',
) -> None:
    """
    Generate one cover.png from a cover_keywords.md file.

    keywords_file : path to a text file with one keyword per line
    output_path   : destination PNG path
    size          : (width, height) in pixels
    site_name     : watermark text shown at the bottom of the image
    """
    W, H = size
    lines = Path(keywords_file).read_text(encoding='utf-8').strip().splitlines()
    keywords = [l.strip() for l in lines if l.strip()]
    if not keywords:
        log.warning('  No keywords in %s – skipped', keywords_file)
        return

    # Seed everything from the keyword content so the same article always
    # produces the same cover image.
    seed_str = ''.join(keywords)
    rng      = random.Random(seed_str)
    bg_color = rng.choice(DARK_BACKGROUNDS)

    img  = Image.new('RGB', (W, H), bg_color)
    draw = ImageDraw.Draw(img)

    # ── Keyword layout ────────────────────────────────────────────────────────
    # Up to 8 keywords, arranged in two rows across the full image.
    kws = keywords[:8]
    kw_top    = 40
    kw_bottom = H - 65

    half = math.ceil(len(kws) / 2)
    rows = [kws[:half], kws[half:]]

    for row_idx, row in enumerate(rows):
        if not row:
            continue
        row_h   = (kw_bottom - kw_top) // 2
        row_y   = kw_top + row_idx * row_h
        spacing = W // (len(row) + 1)

        for col_idx, kw in enumerate(row):
            kw_rng   = random.Random(f'{kw}:{row_idx}:{col_idx}')
            kw_size  = kw_rng.randint(36, 58)
            font_kw  = _load_font(kw_size)
            color    = _bright_color(seed=kw)
            kw_w     = draw.textlength(kw, font=font_kw)

            x = spacing * (col_idx + 1) - kw_w // 2
            y = row_y + (row_h - kw_size) // 2 + kw_rng.randint(-15, 15)
            y = max(kw_top, min(y, kw_bottom - kw_size - 5))

            draw.text((x, y), kw, font=font_kw, fill=color)

    # ── Bottom watermark ──────────────────────────────────────────────────────
    if site_name:
        line_color = _bright_color(seed=seed_str + '_line')
        draw.rectangle([30, H - 52, W - 30, H - 50], fill=line_color)
        font_site = _load_font(22)
        draw.text((36, H - 42), site_name, font=font_site, fill=line_color)

    img.save(output_path, 'PNG')


# ══════════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════════

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog='gen_covers',
        description='Generate word-cloud-style cover images for blog posts.',
    )
    p.add_argument('posts_dir',
                   help='root directory that contains the YYYY/MM/slug post tree')
    p.add_argument('--force', action='store_true',
                   help='overwrite existing cover.png files')
    p.add_argument('--one', metavar='DIR',
                   help='generate cover for a single post directory (for testing)')
    p.add_argument('--site', metavar='NAME', default='',
                   help='watermark text shown at the bottom of each cover')
    p.add_argument('--size', metavar='WxH', default='1200x628',
                   help='image dimensions in pixels (default: 1200x628)')
    p.add_argument('--verbose', '-v', action='store_true',
                   help='show DEBUG-level messages')
    return p


def main() -> None:
    args = _build_parser().parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        size = _parse_size(args.size)
    except ValueError as e:
        log.error(e)
        sys.exit(1)

    site_name = args.site

    # ── Single-article mode ───────────────────────────────────────────────────
    if args.one:
        kf  = os.path.join(args.one, 'cover_keywords.md')
        out = os.path.join(args.one, 'cover.png')
        if not os.path.exists(kf):
            log.error('cover_keywords.md not found in: %s', args.one)
            sys.exit(1)
        make_cover(kf, out, size=size, site_name=site_name)
        log.info('Generated: %s', out)
        return

    # ── Batch mode ────────────────────────────────────────────────────────────
    posts_dir = args.posts_dir
    if not os.path.isdir(posts_dir):
        log.error('Posts directory not found: %s', posts_dir)
        sys.exit(1)

    # Collect all post directories that have a keyword file
    post_dirs = []
    for root, dirs, files in os.walk(posts_dir):
        dirs.sort()
        if 'cover_keywords.md' in files:
            post_dirs.append(root)

    total = len(post_dirs)
    mode  = '(force-regenerate)' if args.force else '(skip existing)'
    log.info('Found %d posts with keyword files  %s', total, mode)

    ok = skipped = errors = 0
    for i, post_dir in enumerate(post_dirs, 1):
        cover_path = os.path.join(post_dir, 'cover.png')
        if os.path.exists(cover_path) and not args.force:
            skipped += 1
            continue

        kf = os.path.join(post_dir, 'cover_keywords.md')
        try:
            make_cover(kf, cover_path, size=size, site_name=site_name)
            ok += 1
            # Progress: always show first 3, then every 50
            if ok <= 3 or ok % 50 == 0:
                pct = round(i / total * 100)
                log.info('  [%d/%d  %d%%] %s', i, total, pct, os.path.relpath(post_dir, posts_dir))
        except Exception as e:
            errors += 1
            log.error('  FAIL [%d/%d] %s – %s', i, total,
                      os.path.relpath(post_dir, posts_dir), e)

    log.info('Done – %d generated, %d skipped, %d failed', ok, skipped, errors)


if __name__ == '__main__':
    main()

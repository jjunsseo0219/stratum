/**
 * Single HiDPI 2D Canvas label overlay + O(1) spatial-grid decluttering.
 * Replaces hundreds of DOM <div> elements that caused Chromium compositor churn.
 */

export interface LabelCandidate {
  text: string;
  sx: number;
  sy: number;
  opacity: number;
  pinned: boolean;
  priority: number;
  color: string;
  isTag?: boolean;
}

export interface TickLabelItem {
  text: string;
  sx: number;
  sy: number;
  opacity: number;
}

function packCellKey(gx: number, gy: number): number {
  // Shift coordinates to unsigned 16-bit range to safely handle negative edge positions
  return (((gx + 32768) & 0xffff) << 16) | ((gy + 32768) & 0xffff);
}

/**
 * Declutter projected screen-space labels in O(N log N) sort + O(1) spatial-hash overlap checks.
 */
export function declutterLabels(
  candidates: LabelCandidate[],
  cellW = 96,
  cellH = 20,
  maxLabels = 90,
  forceAll = false
): LabelCandidate[] {
  if (candidates.length === 0) return [];
  const sorted = candidates.slice().sort((a, b) => b.priority - a.priority);
  const effectiveCap = forceAll ? Math.max(maxLabels, 180) : maxLabels;
  const grid = new Map<number, LabelCandidate[]>();
  const placed: LabelCandidate[] = [];

  for (let i = 0; i < sorted.length; i++) {
    const c = sorted[i];
    if (!c.pinned && placed.length >= effectiveCap) continue;

    const gx = Math.floor(c.sx / cellW);
    const gy = Math.floor(c.sy / cellH);

    if (!c.pinned && !forceAll) {
      let overlaps = false;
      for (let ox = -1; ox <= 1 && !overlaps; ox++) {
        for (let oy = -1; oy <= 1; oy++) {
          const bucket = grid.get(packCellKey(gx + ox, gy + oy));
          if (!bucket) continue;
          for (let j = 0; j < bucket.length; j++) {
            const p = bucket[j];
            if (Math.abs(c.sx - p.sx) < cellW && Math.abs(c.sy - p.sy) < cellH) {
              overlaps = true;
              break;
            }
          }
          if (overlaps) break;
        }
      }
      if (overlaps) continue;
    }

    placed.push(c);
    const key = packCellKey(gx, gy);
    let bucket = grid.get(key);
    if (!bucket) {
      bucket = [];
      grid.set(key, bucket);
    }
    bucket.push(c);
  }

  return placed;
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
): void {
  const rad = Math.min(r, w * 0.5, h * 0.5);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

const tickWidthCache = new Map<string, number>();

export function renderGraphLabelsCanvas(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  dpr: number,
  ticks: TickLabelItem[],
  placedLabels: LabelCandidate[]
): void {
  const targetW = Math.max(1, Math.round(width * dpr));
  const targetH = Math.max(1, Math.round(height * dpr));
  if (ctx.canvas.width !== targetW || ctx.canvas.height !== targetH) {
    ctx.canvas.width = targetW;
    ctx.canvas.height = targetH;
  }

  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  if (ticks.length === 0 && placedLabels.length === 0) return;

  const fontSpec = '500 10.5px system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  ctx.font = fontSpec;
  ctx.textBaseline = 'middle';

  // 1) Time-ruler month pill badges (mirrors legacy .g3d-tick-label visual styling)
  if (ticks.length > 0) {
    ctx.textAlign = 'right';
    for (let i = 0; i < ticks.length; i++) {
      const tk = ticks[i];
      if (tk.opacity <= 0.04) continue;
      let textW = tickWidthCache.get(tk.text);
      if (textW === undefined) {
        textW = ctx.measureText(tk.text).width;
        if (tickWidthCache.size >= 256) tickWidthCache.clear();
        tickWidthCache.set(tk.text, textW);
      }
      const pillW = textW + 14;
      const pillH = 17;
      const px = tk.sx - pillW;
      const py = tk.sy - pillH * 0.5;

      ctx.globalAlpha = tk.opacity;
      drawRoundedRect(ctx, px, py, pillW, pillH, 999);
      ctx.fillStyle = 'rgba(23, 23, 23, 0.82)';
      ctx.fill();
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.08)';
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.fillStyle = '#a3a3a3';
      ctx.fillText(tk.text, tk.sx - 7, tk.sy + 0.5);
    }
  }

  // 2) Draw non-pinned labels first so pinned labels always appear crisp on top
  if (placedLabels.length > 0) {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    ctx.lineJoin = 'round';
    ctx.lineWidth = 3;
    ctx.strokeStyle = 'rgba(10, 10, 12, 0.88)';

    for (let pass = 0; pass < 2; pass++) {
      const wantPinned = pass === 1;
      for (let i = 0; i < placedLabels.length; i++) {
        const lbl = placedLabels[i];
        if (lbl.pinned !== wantPinned || lbl.opacity <= 0.03) continue;
        ctx.globalAlpha = lbl.opacity;
        const drawY = lbl.sy + 10;
        ctx.strokeText(lbl.text, lbl.sx, drawY);
        ctx.fillStyle = lbl.color;
        ctx.fillText(lbl.text, lbl.sx, drawY);
      }
    }
  }

  ctx.globalAlpha = 1;
}

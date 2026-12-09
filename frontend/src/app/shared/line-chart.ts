import { Component, computed, input, output, signal } from '@angular/core';

export interface ChartSeries {
  name: string;
  values: (number | null)[];
}

export type ValueFormat = 'int' | 'percent' | 'decimal';

const WIDTH = 600;
const MARGIN = { top: 12, right: 96, bottom: 34, left: 48 };

/** Formats a chart value with Romanian conventions. */
export function formatValue(value: number | null | undefined, format: ValueFormat) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  if (format === 'percent') return (value * 100).toFixed(1).replace('.', ',') + '%';
  if (format === 'decimal') return value.toFixed(2).replace('.', ',');
  return Math.round(value).toLocaleString('ro-RO');
}

function niceStep(span: number, ticks: number) {
  const raw = span / Math.max(1, ticks);
  const power = 10 ** Math.floor(Math.log10(raw || 1));
  const scaled = raw / power;
  return (scaled <= 1 ? 1 : scaled <= 2 ? 2 : scaled <= 2.5 ? 2.5 : scaled <= 5 ? 5 : 10) * power;
}

/**
 * Small SVG line chart: shared x values, one 2px line per series, legend for two or more
 * series, crosshair tooltip on hover and an optional click that reports the x value.
 */
@Component({
  selector: 'app-line-chart',
  template: `
    <figure class="relative m-0">
      @if (series().length > 1) {
        <ul class="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-600 dark:text-neutral-400" aria-label="Legendă">
          @for (item of series(); track item.name; let index = $index) {
            <li class="flex items-center gap-1.5">
              <span class="inline-block h-0.5 w-4 rounded-full" [style.background]="color(index)" aria-hidden="true"></span>
              {{ item.name }}
            </li>
          }
        </ul>
      }
      <svg
        [attr.viewBox]="'0 0 ' + width + ' ' + height()"
        class="block h-auto w-full overflow-visible select-none"
        role="img"
        [attr.aria-label]="ariaLabel()"
      >
        @for (tick of yTicks(); track tick) {
          <line
            [attr.x1]="margin.left"
            [attr.x2]="width - margin.right"
            [attr.y1]="yScale(tick)"
            [attr.y2]="yScale(tick)"
            stroke="var(--chart-grid)"
            stroke-width="1"
          />
          <text
            [attr.x]="margin.left - 6"
            [attr.y]="yScale(tick) + 4"
            text-anchor="end"
            class="fill-neutral-500 text-[11px] tabular-nums dark:fill-neutral-400"
          >
            {{ format(tick) }}
          </text>
        }
        <line
          [attr.x1]="margin.left"
          [attr.x2]="width - margin.right"
          [attr.y1]="height() - margin.bottom"
          [attr.y2]="height() - margin.bottom"
          stroke="var(--chart-axis)"
          stroke-width="1"
        />
        @for (tick of xTicks(); track tick.index) {
          <text
            [attr.x]="xAt(tick.index)"
            [attr.y]="height() - margin.bottom + 15"
            text-anchor="middle"
            class="fill-neutral-500 text-[11px] tabular-nums dark:fill-neutral-400"
          >
            {{ tick.label }}
          </text>
        }
        @if (xLabel()) {
          <text
            [attr.x]="(margin.left + width - margin.right) / 2"
            [attr.y]="height() - 3"
            text-anchor="middle"
            class="fill-neutral-500 text-[11px] dark:fill-neutral-400"
          >
            {{ xLabel() }}
          </text>
        }
        @if (markerIndex() !== null) {
          <line
            [attr.x1]="xAt(markerIndex()!)"
            [attr.x2]="xAt(markerIndex()!)"
            [attr.y1]="margin.top"
            [attr.y2]="height() - margin.bottom"
            stroke="var(--chart-axis)"
            stroke-width="1"
          />
        }
        @for (item of series(); track item.name; let index = $index) {
          <path
            [attr.d]="path(item)"
            fill="none"
            [attr.stroke]="color(index)"
            stroke-width="2"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
        }
        @for (label of endLabels(); track label.name) {
          <circle [attr.cx]="label.x" [attr.cy]="label.y" r="4" [attr.fill]="label.color" stroke="var(--chart-surface)" stroke-width="2" />
          <text [attr.x]="label.x + 8" [attr.y]="label.y + 4" class="fill-neutral-700 text-[11px] dark:fill-neutral-300">
            {{ label.name }} {{ format(label.value) }}
          </text>
        }
        @if (hover() !== null) {
          <line
            [attr.x1]="xAt(hover()!)"
            [attr.x2]="xAt(hover()!)"
            [attr.y1]="margin.top"
            [attr.y2]="height() - margin.bottom"
            stroke="var(--chart-axis)"
            stroke-width="1"
          />
          @for (item of series(); track item.name; let index = $index) {
            @if (item.values[hover()!] !== null && item.values[hover()!] !== undefined) {
              <circle
                [attr.cx]="xAt(hover()!)"
                [attr.cy]="yScale(item.values[hover()!]!)"
                r="4"
                [attr.fill]="color(index)"
                stroke="var(--chart-surface)"
                stroke-width="2"
              />
            }
          }
        }
        <rect
          [attr.x]="margin.left - 8"
          [attr.y]="margin.top"
          [attr.width]="width - margin.left - margin.right + 16"
          [attr.height]="height() - margin.top - margin.bottom"
          fill="transparent"
          [class.cursor-pointer]="clickable()"
          (pointermove)="move($event)"
          (pointerleave)="hover.set(null)"
          (click)="click()"
        />
      </svg>
      @if (hover() !== null) {
        <div
          class="pointer-events-none absolute z-10 min-w-36 rounded-[3px] border border-neutral-300 bg-white px-2.5 py-2 text-xs shadow-sm dark:border-neutral-600 dark:bg-[#2a2a2a]"
          [style.left.%]="tooltipLeft()"
          [style.top.px]="series().length > 1 ? 28 : 4"
          [style.transform]="tooltipLeft() > 60 ? 'translateX(-105%)' : 'translateX(8px)'"
          role="status"
        >
          <div class="mb-1 font-semibold">{{ xLabel() || 'x' }}: {{ x()[hover()!] }}</div>
          @for (item of series(); track item.name; let index = $index) {
            <div class="flex items-center justify-between gap-3 tabular-nums">
              <span class="flex items-center gap-1.5">
                <span class="inline-block size-2 rounded-full" [style.background]="color(index)" aria-hidden="true"></span>
                {{ item.name }}
              </span>
              {{ format(item.values[hover()!]) }}
            </div>
          }
          @if (clickable()) {
            <div class="mt-1 text-neutral-500">Click pentru a deschide</div>
          }
        </div>
      }
    </figure>
  `,
})
export class LineChart {
  readonly x = input.required<number[]>();
  readonly series = input.required<ChartSeries[]>();
  readonly xLabel = input('');
  readonly ariaLabel = input('Grafic');
  readonly yMin = input(0);
  readonly yMax = input<number | null>(null);
  readonly valueFormat = input<ValueFormat>('int');
  readonly categoricalX = input(false);
  readonly marker = input<number | null>(null);
  readonly height = input(200);
  readonly clickable = input(false);
  readonly pick = output<number>();

  protected readonly width = WIDTH;
  protected readonly margin = MARGIN;
  protected readonly hover = signal<number | null>(null);

  private readonly top = computed(() => {
    const explicit = this.yMax();
    if (explicit !== null) return explicit;
    const values = this.series().flatMap((item) => item.values.filter((v): v is number => v !== null));
    const max = Math.max(this.yMin() + 1, ...values);
    const step = niceStep(max - this.yMin(), 4);
    return Math.ceil(max / step) * step;
  });

  protected readonly yTicks = computed(() => {
    const step = niceStep(this.top() - this.yMin(), 4);
    const ticks: number[] = [];
    for (let value = this.yMin(); value <= this.top() + step / 1000; value += step) {
      ticks.push(Number(value.toFixed(10)));
    }
    return ticks;
  });

  protected readonly xTicks = computed(() => {
    const values = this.x();
    if (this.categoricalX() || values.length <= 8) {
      return values.map((value, index) => ({ index, label: String(value) }));
    }
    const step = niceStep(values[values.length - 1] - values[0], 5);
    const ticks: { index: number; label: string }[] = [];
    for (let target = Math.ceil(values[0] / step) * step; target <= values[values.length - 1]; target += step) {
      const index = values.findIndex((value) => value >= target);
      if (index >= 0 && !ticks.some((tick) => tick.index === index)) {
        ticks.push({ index, label: String(values[index]) });
      }
    }
    return ticks;
  });

  protected readonly markerIndex = computed(() => {
    const marker = this.marker();
    if (marker === null) return null;
    const index = this.x().indexOf(marker);
    return index >= 0 ? index : null;
  });

  /** Direct labels at the line ends, only when they do not collide. */
  protected readonly endLabels = computed(() => {
    if (this.series().length > 4) return [];
    const labels = this.series().flatMap((item, index) => {
      let last = item.values.length - 1;
      while (last >= 0 && (item.values[last] === null || item.values[last] === undefined)) last--;
      if (last < 0) return [];
      const value = item.values[last]!;
      return [{ name: item.name, value, x: this.xAt(last), y: this.yScale(value), color: this.color(index) }];
    });
    const ys = labels.map((label) => label.y).sort((a, b) => a - b);
    return ys.some((y, index) => index > 0 && y - ys[index - 1] < 13) ? [] : labels;
  });

  protected readonly tooltipLeft = computed(() => {
    const index = this.hover();
    return index === null ? 0 : (this.xAt(index) / WIDTH) * 100;
  });

  protected color(index: number) {
    return `var(--series-${(index % 4) + 1})`;
  }

  protected format(value: number | null | undefined) {
    return formatValue(value, this.valueFormat());
  }

  protected xAt(index: number) {
    const values = this.x();
    const inner = WIDTH - MARGIN.left - MARGIN.right;
    if (values.length <= 1) return MARGIN.left + inner / 2;
    if (this.categoricalX()) return MARGIN.left + (inner * index) / (values.length - 1);
    const span = values[values.length - 1] - values[0] || 1;
    return MARGIN.left + (inner * (values[index] - values[0])) / span;
  }

  protected yScale(value: number) {
    const inner = this.height() - MARGIN.top - MARGIN.bottom;
    const span = this.top() - this.yMin() || 1;
    return MARGIN.top + inner * (1 - (value - this.yMin()) / span);
  }

  protected path(item: ChartSeries) {
    let path = '';
    let pen = false;
    item.values.forEach((value, index) => {
      if (value === null || value === undefined) {
        pen = false;
        return;
      }
      path += `${pen ? 'L' : 'M'}${this.xAt(index).toFixed(1)},${this.yScale(value).toFixed(1)}`;
      pen = true;
    });
    return path;
  }

  protected move(event: PointerEvent) {
    const svg = (event.target as SVGElement).ownerSVGElement;
    if (!svg || this.x().length === 0) return;
    const box = svg.getBoundingClientRect();
    const position = ((event.clientX - box.left) / box.width) * WIDTH;
    let best = 0;
    for (let index = 1; index < this.x().length; index++) {
      if (Math.abs(this.xAt(index) - position) < Math.abs(this.xAt(best) - position)) best = index;
    }
    this.hover.set(best);
  }

  protected click() {
    const index = this.hover();
    if (this.clickable() && index !== null) this.pick.emit(this.x()[index]);
  }
}

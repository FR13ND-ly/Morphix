import { Component, computed, input, output, signal } from '@angular/core';

export interface PairRow {
  generation: number;
  simulator: number;
  network: number;
}

const WIDTH = 520;
const HEIGHT = 170;
const LEFT = 46;
const RIGHT = 510;
const TOP = 10;
const ZERO = 140;

function niceTop(value: number, parts: number) {
  const raw = Math.max(value, 1e-9) / parts;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((factor) => factor * power).find((step) => step >= raw)!;
  return step * parts;
}

export function shortNumber(value: number, percent = false) {
  const shown = (percent ? value * 100 : value) + 0; // never "-0"
  const digits = shown === 0 || Math.abs(shown) >= 10 ? 0 : Math.abs(shown) >= 1 ? 1 : 3;
  const text = new Intl.NumberFormat('ro-RO', { maximumFractionDigits: digits }).format(shown);
  return percent ? text + '%' : text;
}

@Component({
  selector: 'app-pair-chart',
  template: `
    @let data = chart();
    <figure class="flex min-w-0 flex-col gap-1">
      <figcaption class="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
        <span class="font-semibold">{{ title() }}</span>
        @if (now(); as row) {
          <span class="text-ink-2 tabular-nums"
            >gen. {{ row.generation }}: {{ format(row.simulator) }} /
            {{ format(row.network) }}</span
          >
        }
      </figcaption>
      <div class="relative">
        <svg
          class="block h-auto w-full overflow-visible"
          [attr.viewBox]="'0 0 ' + box.WIDTH + ' ' + box.HEIGHT"
          role="img"
          [attr.aria-label]="title() + ' pe generații, la simulator și la rețea'"
        >
          <g class="fill-ink-3 text-[12px]" text-anchor="end">
            @for (tick of data.yTicks; track tick.value) {
              <text [attr.x]="box.LEFT - 8" [attr.y]="tick.y + 4">{{ format(tick.value) }}</text>
            }
          </g>
          @for (tick of data.yTicks; track tick.value) {
            <line
              [attr.x1]="box.LEFT"
              [attr.x2]="box.RIGHT"
              [attr.y1]="tick.y"
              [attr.y2]="tick.y"
              [attr.stroke]="tick.value === 0 ? 'var(--chart-axis)' : 'var(--chart-grid)'"
            />
          }
          @if (data.marker; as mark) {
            <line
              [attr.x1]="mark"
              [attr.x2]="mark"
              [attr.y1]="box.TOP"
              [attr.y2]="box.ZERO"
              stroke="var(--color-ink)"
              stroke-opacity="0.3"
            />
          }
          @if (tooltip(); as tip) {
            <line
              [attr.x1]="tip.x"
              [attr.x2]="tip.x"
              [attr.y1]="box.TOP"
              [attr.y2]="box.ZERO"
              stroke="var(--color-ink)"
              stroke-opacity="0.45"
              stroke-dasharray="3 3"
            />
          }
          <path
            [attr.d]="data.simulatorPath"
            fill="none"
            stroke="var(--series-1)"
            stroke-width="2.5"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
          <path
            [attr.d]="data.networkPath"
            fill="none"
            stroke="var(--series-2)"
            stroke-width="2"
            stroke-dasharray="6 5"
          />
          <g class="fill-ink-3 text-[12px]" text-anchor="middle">
            @for (tick of data.xTicks; track tick.value) {
              <text [attr.x]="tick.x" [attr.y]="box.HEIGHT - 6">{{ tick.value }}</text>
            }
          </g>
        </svg>
        <!-- Mouse-only hover columns; keyboard users have the table and the generation picker. -->
        <div
          class="absolute top-0 flex"
          [style.left]="data.overlay.left"
          [style.width]="data.overlay.width"
          [style.height]="data.overlay.height"
          (mouseleave)="hovered.set(null)"
        >
          @for (row of rows(); track row.generation; let index = $index) {
            <button
              type="button"
              tabindex="-1"
              aria-hidden="true"
              class="min-w-0 flex-1 cursor-pointer bg-transparent p-0"
              (mouseenter)="hovered.set(index)"
              (click)="pick.emit(row.generation)"
            ></button>
          }
        </div>
        @if (tooltip(); as tip) {
          <div
            class="pointer-events-none absolute top-0 border border-line bg-surface px-2.5 py-1.5 text-[13px] leading-normal whitespace-nowrap tabular-nums shadow-sm"
            [style.left]="tip.left"
            [style.transform]="tip.shift"
          >
            <strong>Generația {{ tip.row.generation }}</strong
            ><br />
            Simulatorul {{ format(tip.row.simulator) }} · Rețeaua {{ format(tip.row.network) }}
          </div>
        }
      </div>
    </figure>
  `,
})
export class PairChart {
  readonly title = input.required<string>();
  readonly rows = input.required<PairRow[]>();
  readonly current = input.required<number>();
  readonly percent = input(false);
  readonly pick = output<number>();

  protected readonly box = { WIDTH, HEIGHT, LEFT, RIGHT, TOP, ZERO };
  protected readonly hovered = signal<number | null>(null);

  protected format(value: number) {
    return shortNumber(value, this.percent());
  }

  protected readonly now = computed(
    () => this.rows().find((row) => row.generation === this.current()) ?? null,
  );

  protected readonly chart = computed(() => {
    const rows = this.rows();
    const last = Math.max(rows.length - 1, 1);
    const values = rows.flatMap((row) => [row.simulator, row.network]);
    const low = Math.min(0, ...values);
    const top = this.percent()
      ? Math.min(1, niceTop(Math.max(...values, 0.01), 4))
      : niceTop(Math.max(...values, 1e-6) - low, 4) + low;
    const x = (index: number) => LEFT + (index * (RIGHT - LEFT)) / last;
    const y = (value: number) => ZERO - ((value - low) * (ZERO - TOP)) / (top - low || 1);
    const path = (pick: (row: PairRow) => number) =>
      rows
        .map(
          (row, index) => `${index ? 'L' : 'M'}${x(index).toFixed(1)} ${y(pick(row)).toFixed(1)}`,
        )
        .join(' ');
    const xStep = niceTop(last / 4, 1);
    const half = (RIGHT - LEFT) / last / 2;
    const currentIndex = rows.findIndex((row) => row.generation === this.current());
    return {
      x,
      last,
      simulatorPath: path((row) => row.simulator),
      networkPath: path((row) => row.network),
      yTicks: [0, 1, 2, 3, 4].map((part) => {
        const value = low + ((top - low) * part) / 4;
        return { value, y: y(value) };
      }),
      xTicks: Array.from({ length: Math.floor(last / xStep) + 1 }, (_, index) => ({
        value: rows[index * xStep]?.generation ?? index * xStep,
        x: x(index * xStep),
      })),
      marker: currentIndex >= 0 ? x(currentIndex) : null,
      overlay: {
        left: ((LEFT - half) / WIDTH) * 100 + '%',
        width: ((RIGHT - LEFT + 2 * half) / WIDTH) * 100 + '%',
        height: (ZERO / HEIGHT) * 100 + '%',
      },
    };
  });

  protected readonly tooltip = computed(() => {
    const index = this.hovered();
    const data = this.chart();
    const row = index === null ? undefined : this.rows()[index];
    if (index === null || !row) return null;
    const x = data.x(index);
    return {
      row,
      x,
      left: (x / WIDTH) * 100 + '%',
      shift:
        index < data.last * 0.15
          ? 'translateX(0)'
          : index > data.last * 0.85
            ? 'translateX(-100%)'
            : 'translateX(-50%)',
    };
  });
}

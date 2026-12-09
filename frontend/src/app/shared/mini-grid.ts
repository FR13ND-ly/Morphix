import { Component, computed, input } from '@angular/core';

/**
 * Compact binary grid drawn as SVG. Rows are strings of 0/1. When `compare` is given, cells
 * that differ from it are marked in the error color, so a prediction can be checked at a glance.
 */
@Component({
  selector: 'app-mini-grid',
  template: `
    <svg
      [attr.viewBox]="'0 0 ' + columns() + ' ' + rows().length"
      class="block h-auto w-full border border-neutral-300 dark:border-neutral-600"
      shape-rendering="crispEdges"
      role="img"
      [attr.aria-label]="label()"
    >
      <rect [attr.width]="columns()" [attr.height]="rows().length" fill="var(--world-empty)" />
      @for (cell of cells(); track $index) {
        <rect
          [attr.x]="cell.x"
          [attr.y]="cell.y"
          width="1"
          height="1"
          [attr.fill]="cell.wrong ? 'var(--error-cell)' : 'var(--world-filled)'"
        />
      }
      @for (cell of missing(); track $index) {
        <rect
          [attr.x]="cell.x + 0.18"
          [attr.y]="cell.y + 0.18"
          width="0.64"
          height="0.64"
          fill="none"
          stroke="var(--error-cell)"
          stroke-width="0.22"
        />
      }
    </svg>
  `,
})
export class MiniGrid {
  readonly rows = input.required<string[]>();
  readonly compare = input<string[] | null>(null);
  readonly label = input('Grilă');

  protected readonly columns = computed(() => this.rows()[0]?.length ?? 0);

  /** Live cells; those absent from `compare` are errors (predicted alive, actually dead). */
  protected readonly cells = computed(() => {
    const compare = this.compare();
    return this.rows().flatMap((row, y) =>
      [...row].flatMap((value, x) =>
        value === '1' ? [{ x, y, wrong: compare !== null && compare[y]?.[x] !== '1' }] : [],
      ),
    );
  });

  /** Cells alive in `compare` but dead here: drawn as an outlined error square. */
  protected readonly missing = computed(() => {
    const compare = this.compare();
    if (!compare) return [];
    return this.rows().flatMap((row, y) =>
      [...row].flatMap((value, x) => (value !== '1' && compare[y]?.[x] === '1' ? [{ x, y }] : [])),
    );
  });
}

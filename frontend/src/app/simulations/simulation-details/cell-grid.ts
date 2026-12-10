import { Component, computed, input } from '@angular/core';
import { ObjectType } from '../simulation.models';

const TYPE_COLORS = [
  'var(--world-empty)',
  'var(--world-filled)',
  'var(--world-type-2)',
  'var(--world-type-3)',
  'var(--world-type-4)',
];

export function typeColorMap(types: ObjectType[]) {
  return new Map(types.map((type, index) => [type.id, TYPE_COLORS[index % TYPE_COLORS.length]]));
}

@Component({
  selector: 'app-cell-grid',
  template: `
    <div
      class="grid w-full gap-px border border-line bg-line"
      [style.grid-template-columns]="'repeat(' + columns() + ', minmax(0, 1fr))'"
      role="img"
      [attr.aria-label]="label()"
    >
      @for (cell of cells(); track $index) {
        <span
          class="block aspect-square"
          [style.background-color]="cell.color"
          [style.box-shadow]="cell.marked ? 'inset 0 0 0 2px var(--error-cell)' : null"
        ></span>
      }
    </div>
  `,
})
export class CellGrid {
  readonly colors = input.required<string[][]>();
  readonly marked = input<boolean[][] | null>(null);
  readonly label = input.required<string>();

  protected readonly columns = computed(() => this.colors()[0]?.length ?? 1);
  protected readonly cells = computed(() => {
    const marked = this.marked();
    return this.colors().flatMap((row, r) =>
      row.map((color, c) => ({ color, marked: marked?.[r]?.[c] ?? false })),
    );
  });
}
